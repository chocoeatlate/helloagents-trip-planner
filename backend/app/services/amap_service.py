"""高德地图服务封装。"""

import time
from functools import lru_cache
from math import isfinite
from threading import Lock
from typing import Any

import requests
from hello_agents.tools import MCPTool

from ..config import get_settings
from .forecast import travel_forecast
from .planning_time import remaining_seconds
from ..models.schemas import Location, POIInfo, RouteInfo, TransitRide, WeatherInfo


_amap_mcp_tool = None
_amap_service = None
_request_lock = Lock()
_next_request = 0.0


def get_amap_mcp_tool() -> MCPTool:
    global _amap_mcp_tool
    if _amap_mcp_tool is None:
        key = get_settings().amap_api_key
        if not key:
            raise ValueError("缺少高德地图 Web 服务 Key")
        _amap_mcp_tool = MCPTool(
            name="amap",
            description="高德地图服务",
            server_command=["uvx", "amap-mcp-server"],
            env={"AMAP_MAPS_API_KEY": key},
            auto_expand=True,
        )
    return _amap_mcp_tool


class MapUnavailable(ValueError):
    """地图请求失败，与已获得响应但结果为空分开处理。"""


def _amap_query(path: str, **params: str | int) -> dict:
    global _next_request
    # 地图和图片共用一个 Web 服务 Key，集中控制请求频率。
    for attempt in range(3):
        if not remaining_seconds():
            raise MapUnavailable("地图查询超时")
        with _request_lock:
            left = remaining_seconds()
            delay = _next_request - time.monotonic()
            if left <= max(delay, 0):
                raise MapUnavailable("地图查询超时")
            if delay > 0:
                time.sleep(delay)
            left = remaining_seconds()
            if not left:
                raise MapUnavailable("地图查询超时")
            _next_request = time.monotonic() + 0.5
        try:
            response = requests.get(
                f"https://restapi.amap.com/{path if path.startswith('v5/') else 'v3/' + path}",
                params={"key": get_settings().amap_api_key, **params},
                timeout=min(6, left),
            )
            response.raise_for_status()
            data = response.json()
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 0:
                continue
            raise MapUnavailable("无法连接高德服务") from None
        except (requests.RequestException, ValueError):
            raise MapUnavailable("无法读取高德查询结果") from None
        if not isinstance(data, dict):
            raise MapUnavailable("高德返回数据异常")
        if data.get("status") == "1":
            return data
        if "QPS" not in str(data.get("info")):
            raise MapUnavailable("高德查询失败")
        if attempt < 2:
            time.sleep(attempt + 1)
    raise MapUnavailable("高德查询受 QPS 限制")


@lru_cache(maxsize=12)
def static_map(longitude: float, latitude: float, zoom: int) -> tuple[str, bytes]:
    """交互地图无法截图时使用同一坐标系的高德静态底图。"""
    try:
        response = requests.get(
            "https://restapi.amap.com/v3/staticmap",
            params={"key": get_settings().amap_api_key, "location": f"{longitude:.6f},{latitude:.6f}",
                    "zoom": zoom, "size": "900*600", "scale": 1},
            timeout=(3, 8), allow_redirects=False,
        )
        response.raise_for_status()
        mime = response.headers.get("Content-Type", "").partition(";")[0].lower()
        if mime in {"image/png", "image/jpeg"} and response.content:
            return mime, response.content
    except requests.RequestException:
        pass
    raise MapUnavailable("高德静态地图暂时不可用。")


def search_amap_places(
    keywords: str, city: str, *, citylimit: bool = True, extensions: str = "base"
) -> list[dict]:
    # MCP 的关键词搜索省略经纬度，地图接口和实景配图需要完整的 POI 字段。
    data = _amap_query(
        "place/text", keywords=keywords, city=city, citylimit=str(citylimit).lower(),
        offset=10, extensions=extensions,
    )
    return data.get("pois") or []


class _EmptySightSearch(Exception):
    """空结果不缓存，允许后续地点核验重新查询。"""


@lru_cache(maxsize=256)
def _sight_rows(keyword: str, city: str, bucket: int) -> list[dict]:
    rows = search_amap_places(keyword, city, citylimit=bool(city), extensions="all")
    if not rows:
        raise _EmptySightSearch
    return rows


def search_sight_places(keyword: str, city: str) -> list[dict]:
    """候选、核验和配图共用同城同词的只读搜索结果，最多保留五分钟。"""
    try:
        return _sight_rows(keyword, city.strip().removesuffix("市"), int(time.monotonic() // 300))
    except _EmptySightSearch:
        return []


def search_amap_place_detail(poi_id: str) -> dict:
    places = _amap_query("place/detail", id=poi_id, extensions="all").get("pois") or []
    return places[0] if places else {}


def weekly_hours(poi_id: str) -> str:
    try:
        return _hours(poi_id, int(time.monotonic() // 1800))
    except ValueError:
        return ""


@lru_cache(maxsize=512)
def _hours(poi_id: str, bucket: int) -> str:
    rows = _amap_query("v5/place/detail", id=poi_id, show_fields="business").get("pois") or []
    for row in rows:
        if row.get("id") == poi_id and isinstance(row.get("business"), dict):
            hours = row["business"].get("opentime_week")
            if isinstance(hours, str):
                return hours.strip()
    return ""


def same_city(poi: dict, city: str) -> bool:
    return city.strip().removesuffix("市") in {
        value.removesuffix("市") for value in (poi.get("cityname"), poi.get("adname"))
        if isinstance(value, str)
    }


@lru_cache(maxsize=256)
def _district(city: str) -> dict:
    records = _amap_query("config/district", keywords=city, subdistrict=0, extensions="base")
    return next(
        (area for area in records.get("districts") or []
         if area.get("name", "").removesuffix("市") == city),
        {},
    )


def city_center(city: str) -> Location | None:
    return parse_amap_location(_district(city.strip().removesuffix("市")).get("center"))


@lru_cache(maxsize=128)
def _city_forecasts(adcode: str, bucket: int) -> list[dict]:
    return _amap_query("weather/weatherInfo", city=adcode, extensions="all").get("forecasts") or []


def nearby_places(city: str, point: Location, types: str, radius: int, keyword: str = "") -> list[dict]:
    return _nearby(city, f"{point.longitude:.6f},{point.latitude:.6f}", types, radius,
                   keyword, int(time.monotonic() // 1800))


@lru_cache(maxsize=512)
def _nearby(city: str, coordinates: str, types: str, radius: int, keyword: str, bucket: int) -> list[dict]:
    # 高德周边搜索可能跨越行政边界，返回后再核对城市或区县。
    data = _amap_query(
        "place/around", location=coordinates, types=types, radius=radius, extensions="all",
        sortrule="weight", offset=25, **({"keywords": keyword} if keyword else {}),
    )
    return [p for p in data.get("pois") or [] if same_city(p, city)]


def parse_amap_location(value: Any) -> Location | None:
    if not isinstance(value, str) or "," not in value:
        return None
    try:
        longitude, latitude = map(float, value.split(","))
    except ValueError:
        return None
    if -180 <= longitude <= 180 and -90 <= latitude <= 90 and (longitude, latitude) != (0, 0):
        return Location(longitude=longitude, latitude=latitude)
    return None


def _transit_option(option: dict) -> RouteInfo:
    """高德 v3 的 cost 是整条换乘方案的票价，同段 buslines 是可替代线路。"""
    fare = float(option.get("cost") or 0)
    distance = float(option["distance"])
    duration = int(option["duration"])
    if not isfinite(fare) or fare <= 0 or not isfinite(distance) or distance <= 0 or duration <= 0:
        raise ValueError("公交方案缺少有效票价或里程")
    rides = []
    walk = 0
    for part in option.get("segments") or []:
        # 普通公交段的 railway 也会返回一个仅包含空列表的对象。
        if any((part.get("railway") or {}).values()) or part.get("taxi"):
            raise ValueError("跳过包含铁路或出租车的方案")
        walk += int((part.get("walking") or {}).get("distance") or 0)
        lines = (part.get("bus") or {}).get("buslines") or []
        if not lines:
            continue
        line = lines[0]
        name = line["name"]
        departure = line["departure_stop"]["name"]
        arrival = line["arrival_stop"]["name"]
        if not all(isinstance(v, str) and v.strip() for v in (name, departure, arrival)):
            raise ValueError("公交方案缺少线路或站点")
        direction = ""
        if "--" in name and "(" in name:
            name, endpoints = name.split("(", 1)
            direction = endpoints.rsplit("--", 1)[-1].removesuffix(")")
        via = str(line.get("via_num"))
        rides.append(TransitRide(
            line=name, departure=departure, arrival=arrival, direction=direction,
            stops=int(via) + 1 if via.isdigit() else None, walk_before_m=walk,
        ))
        walk = 0
    if not rides:
        raise ValueError("公交方案缺少上下车站")
    return RouteInfo(
        distance=distance, duration=duration, route_type="transit", fare=fare,
        rides=rides, walk_after_m=walk,
        description="，换乘".join(f"{r.line}（{r.departure} → {r.arrival}）" for r in rides),
    )


class AmapService:
    @property
    def mcp_tool(self) -> MCPTool:
        return get_amap_mcp_tool()

    def search_poi(self, keywords: str, city: str, citylimit: bool = True) -> list[POIInfo]:
        pois = []
        for place in search_amap_places(keywords, city, citylimit=citylimit):
            location = parse_amap_location(place.get("location"))
            if not location or not place.get("id") or not place.get("name"):
                continue
            address = place.get("address")
            phone = place.get("tel")
            pois.append(POIInfo(
                id=place["id"],
                name=place["name"],
                type=place.get("type") or "",
                address=address if isinstance(address, str) else "",
                location=location,
                tel=phone if isinstance(phone, str) else None,
            ))
        return pois

    def get_weather(self, city: str, first: str = "", last: str = "") -> list[WeatherInfo]:
        city = city.strip().removesuffix("市")
        code_given = len(city) == 6 and city.isascii() and city.isdecimal()
        district = {} if code_given else _district(city)
        adcode = city if code_given else str(district.get("adcode") or "")
        forecasts = []
        if len(adcode) == 6 and adcode.isascii() and adcode.isdecimal():
            try:
                forecasts = _city_forecasts(adcode, int(time.monotonic() // 1800))
            except MapUnavailable:
                if not (first and last):
                    raise
        results = []
        for row in forecasts:
            if not isinstance(row, dict) or not (
                str(row.get("adcode")) == adcode or same_city({"cityname": row.get("city")}, city)
            ):
                continue
            for forecast in row.get("casts") or []:
                if not isinstance(forecast, dict) or not forecast.get("dayweather"):
                    continue
                try:
                    results.append(WeatherInfo(
                        date=forecast["date"],
                        day_weather=forecast["dayweather"],
                        night_weather=forecast.get("nightweather") or "",
                        day_temp=forecast.get("daytemp"),
                        night_temp=forecast.get("nighttemp"),
                        wind_direction=forecast.get("daywind") or "",
                        wind_power=forecast.get("daypower") or "",
                    ))
                except (KeyError, TypeError, ValueError):
                    continue
        if first and last:
            return travel_forecast(first, last, parse_amap_location(district.get("center")), results)
        return results

    def plan_route(
        self,
        origin_address: str,
        destination_address: str,
        origin_city: str | None = None,
        destination_city: str | None = None,
        route_type: str = "walking",
    ) -> RouteInfo:
        if route_type not in ("walking", "driving", "transit", "bicycling", "taxi"):
            raise ValueError("请选择步行、自驾、公共交通、打车或骑行")

        origin = self.geocode(origin_address, origin_city or destination_city)
        destination = self.geocode(destination_address, destination_city or origin_city)
        if origin is None or destination is None:
            raise ValueError("无法定位路线起点或终点")
        return self.route_between(
            origin, destination, origin_city, destination_city, route_type,
            f"{origin_address} → {destination_address}",
        )

    def route_between(
        self, origin: Location, destination: Location, origin_city: str | None,
        destination_city: str | None, route_type: str, description: str = "",
        *, departure_date: str = "", departure_time: str = "",
    ) -> RouteInfo:
        if route_type not in ("walking", "driving", "transit", "bicycling", "taxi"):
            raise ValueError("不支持的交通方式")
        arguments = {
            "origin": f"{origin.longitude:.6f},{origin.latitude:.6f}",
            "destination": f"{destination.longitude:.6f},{destination.latitude:.6f}",
        }
        path = f"direction/{route_type}"
        if route_type in ("taxi","bicycling"):
            path = "v5/direction/" + ("driving" if route_type=="taxi" else "bicycling")
            arguments["show_fields"]="cost"
        if route_type == "transit":
            city = origin_city or destination_city
            if not city:
                raise ValueError("公交路线需要提供城市")
            arguments.update(city=origin_city or city, cityd=destination_city or city, extensions="all")
            if departure_date and departure_time:
                arguments.update(date=departure_date, time=departure_time)
            path += "/integrated"

        # 公交结果可能较大，直接使用有超时的 Web 服务，避免 Windows MCP 管道写入失败。
        route = _amap_query(path, **arguments).get("route") or {}
        options = route.get("transits" if route_type == "transit" else "paths") or []
        if not options:
            raise ValueError("高德未找到可用路线")
        if route_type == "transit":
            for option in options:
                try:
                    return _transit_option(option)
                except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                    continue
            raise ValueError("高德未提供可核对的公交线路和票价")
        first = options[0]
        cost = first.get("cost")
        cost = cost if isinstance(cost,dict) else {}
        fare = None
        if route_type == "taxi":
            raw = route.get("taxi_cost") or cost.get("taxi")
            try:
                quote = float(raw)
                if isfinite(quote) and quote>0:
                    fare = quote
            except (ValueError,TypeError):
                pass
        instructions = [step["instruction"] for step in first.get("steps", []) if step.get("instruction")]
        return RouteInfo(
            distance=float(first.get("distance") or route["distance"]),
            duration=int(first.get("duration") or cost.get("duration") or 0),
            route_type=route_type,
            description=" → ".join(instructions) or description,
            fare=fare,
            tolls=float(first.get("tolls") or cost.get("tolls") or 0),
        )

    def geocode(self, address: str, city: str | None = None) -> Location | None:
        args = {"address": address}
        if city:
            args["city"] = city
        data = _amap_query("geocode/geo", **args)
        geocodes = data.get("geocodes") or []
        return parse_amap_location(geocodes[0].get("location")) if geocodes else None

    def get_poi_detail(self, poi_id: str) -> dict:
        place = search_amap_place_detail(poi_id)
        if not place:
            raise ValueError("高德未找到该景点")
        return {
            **{key: place.get(key) for key in ("id", "name", "location", "address", "business_area", "type", "alias")},
            "city": place.get("cityname"),
            **(place["biz_ext"] if isinstance(place.get("biz_ext"), dict) else {}),
            "photos": place.get("photos") or [],
        }


def get_amap_service() -> AmapService:
    global _amap_service
    if _amap_service is None:
        _amap_service = AmapService()
    return _amap_service
