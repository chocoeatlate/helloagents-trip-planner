"""按高德 POI 坐标查有方向的路线，每一段同时提供排序、时间校验和记账依据。"""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from math import asin, ceil, cos, isfinite, radians, sin, sqrt
from time import monotonic

from ..models.schemas import Attraction, Hotel, Location, TravelLeg
from .amap_service import MapUnavailable, get_amap_service


def meters(a: Location, b: Location) -> float:
    lat1, lat2 = radians(a.latitude), radians(b.latitude)
    h = (
        sin((lat2 - lat1) / 2) ** 2
        + cos(lat1) * cos(lat2) * sin(radians(b.longitude - a.longitude) / 2) ** 2
    )
    return 12_742_000 * asin(sqrt(min(1, h)))


@lru_cache(maxsize=2048)
def _road(city: str, start: tuple, end: tuple, mode: str, time_bucket: int, date: str, at: str):
    # 方向不可互换。编辑或比较不同顺序时，复用同一时间窗口的高德响应。
    route = get_amap_service().route_between(
        Location(longitude=start[0], latitude=start[1]),
        Location(longitude=end[0], latitude=end[1]),
        city,
        city,
        mode,
        departure_date=date,
        departure_time=at,
    )
    route.queried_at = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%dT%H:%M")
    return route


def travel_leg(
    city: str,
    left: Attraction | Hotel,
    right: Attraction | Hotel,
    transport: str,
    date: str = "",
    departure: str = "",
) -> TravelLeg:
    a, b = left.location, right.location
    if not a or not b:
        raise ValueError("行程地点缺少坐标")
    straight = meters(a, b)
    mode = {
        "打车": "taxi",
        "包车": "driving",
        "骑行": "bicycling",
        "自带自行车": "bicycling",
        "步行": "walking",
        "自驾": "driving",
        "公共交通": "transit",
        "混合": "walking" if straight <= 1000 else "transit",
    }.get(transport)
    if not mode:
        raise ValueError("未知交通方式")
    if straight < 5:
        return TravelLeg(
            origin=left.name,
            destination=right.name,
            mode="步行",
            distance_m=ceil(straight),
            minutes=1,
            cost=0,
            cost_basis="同一地点",
        )
    modes = [mode]
    if mode == "transit" and straight <= 2000:
        modes.append("walking")
    elif mode == "walking" and transport == "混合":
        modes.append("transit")
    at = departure or (
        "09:00" if isinstance(left, Hotel) else "17:00" if isinstance(right, Hotel) else "13:00"
    )
    failed = False
    for method in modes:
        try:
            # 高德只有公交接口接收出发日期和时刻。其余方式在原有半小时
            # 缓存窗口内复用同向查询，等车、人数、分摊费用仍按本次请求另算。
            route = _road(
                city,
                (a.longitude, a.latitude),
                (b.longitude, b.latitude),
                method,
                int(monotonic() // 1800),
                date if method == "transit" else "",
                at if method == "transit" else "",
            )
            if not isfinite(route.distance) or route.distance <= 0 or route.duration <= 0:
                continue
            if method == "driving" and (not isfinite(route.tolls) or route.tolls < 0):
                continue
            if method == "transit" and (not route.rides or not route.fare or route.fare <= 0):
                continue
            if method == "walking" and transport == "混合" and route.distance > 1800:
                continue
            break
        except MapUnavailable:
            failed = True
        except (ValueError, KeyError, TypeError, IndexError):
            continue
    else:
        if failed:
            raise MapUnavailable("高德路线服务暂时不可用，请稍后重试。")
        raise ValueError(f"未查到{left.name}到{right.name}的{transport}路线")
    km = route.distance / 1000
    buffer = 0
    if method == "taxi":
        label, cost, buffer = "打车", route.fare, 8
        basis = "高德打车估价" if cost is not None else "打车价待核实"
    elif method == "bicycling":
        label, buffer = "骑行", 5
        own = transport == "自带自行车"
        cost = 0 if own else 1.5 * ceil(route.duration / 1800)
        basis = (
            "自带自行车，不计租车费" if own else "单车按每人每半小时 ¥1.5 预留，不足半小时按半小时计"
        ) + "，取停车预留 5 分钟"
    elif transport == "包车":
        label, cost, buffer = "包车", None, 5
        basis = "全团按用车日计费，上下车预留 5 分钟"
    elif method == "walking":
        label, cost, basis = "步行", 0, "免费"
    elif method == "driving":
        label, cost = "自驾", ceil(km * 0.8 + route.tolls)
        basis = f"按 ¥0.8/公里估算，含过路费 ¥{route.tolls:g}"
    else:
        label, cost, basis = "公共交通", route.fare, "高德全段参考票价（含换乘）"
    return TravelLeg(
        origin=left.name,
        destination=right.name,
        mode=label,
        distance_m=ceil(route.distance),
        minutes=ceil(route.duration / 60) + buffer,
        cost=cost,
        cost_basis=basis,
        queried_at=getattr(route, "queried_at", ""),
        reference_time=at if date and method == "transit" else "",
        rides=route.rides if method == "transit" else [],
        walk_after_m=route.walk_after_m if method == "transit" else 0,
    )


def for_party(leg: TravelLeg, people: int, taxi_wait: int = 8) -> TravelLeg:
    if leg.mode == "打车":
        vehicles = ceil(people / 4)
        return leg.model_copy(
            update={
                "vehicles": vehicles,
                "minutes": leg.minutes + taxi_wait - 8,
                "cost_basis": leg.cost_basis
                + f"，等车预留 {taxi_wait} 分钟，按每车最多 4 人预留 {vehicles} 辆",
            }
        )
    return leg


def units(mode: str, people: int) -> int:
    if mode == "打车":
        return ceil(people / 4)
    return 1 if mode == "自驾" else people
