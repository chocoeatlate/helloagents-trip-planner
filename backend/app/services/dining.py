"""按最终停靠点推荐附近高分餐厅，门店参考价不参与行程计费。"""

import re
from collections import Counter
from math import ceil, isfinite

from ..models.schemas import DayPlan, Hotel, Restaurant
from .amap_service import nearby_places, parse_amap_location, same_city, weekly_hours
from .trip_routes import meters, travel_leg
from .travel_needs import GROUPS, food_conflict
from .timetable import windows as dated_hours

_MEAL_HOUR = {"breakfast": 8, "lunch": 12, "snack": 15, "dinner": 18}
_DRINK_OR_DESSERT = re.compile("冷饮|茶馆|茶楼|奶茶|吃茶|甜品|冰淇淋|饮品|果汁|咖啡厅|酒吧|小酒馆|蛋糕|糕饼|烘焙")


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def _serves(hours: str, meal: str, when="", duration=0, day="") -> bool:
    windows = re.findall(r"(\d{1,2}):(\d\d)\s*[-~至]\s*(\d{1,2}):(\d\d)", hours)
    target = int(when[:2])*60+int(when[3:]) if when else _MEAL_HOUR[meal]*60
    if day:
        slots = dated_hours(hours, day)
        if slots is not None:
            return any(a <= target < b and target <= cutoff and target + duration <= b for a, b, cutoff in slots)
    for sh, sm, eh, em in windows:
        start, end = int(sh)*60 + int(sm), int(eh)*60 + int(em)
        if end <= start:
            end += 1440
        at = target + 1440 if target < start and end > 1440 else target
        if start <= at < end and at + duration <= end:
            return True
    return not windows


def restaurant_choices(city, point, meal, allowance, excluded, request=None, constraints=None, when="", duration=0, day="") -> list[Restaurant]:
    types = "050100|050200|050300|050400"
    searches = [(types, 1200, ""), (types, 3000, "")]
    if meal == "breakfast":
        searches.insert(0, ("050000", 1500, "早餐"))
    elif meal == "snack":
        searches.insert(0, ("050000", 1200, "小吃"))
    else:
        searches.insert(1, ("050100|050300", 1500, ""))
    if request and request._profile.dining and meal in ("lunch","dinner"):
        searches.insert(0,("050000",1200,request._profile.dining[0]))
    candidates = {}
    for category, radius, keyword in searches:
        try:
            rows = nearby_places(city, point, category, radius, keyword)
        except ValueError:
            continue
        for i, row in enumerate(rows):
            uid, name = row.get("id"), row.get("name")
            kind = row.get("type") or ""
            if (not name or not uid or uid in candidates or not same_city(row, city) or "餐饮服务" not in kind
                    or re.search("夜总会|歌舞厅|KTV|洗浴|网吧", kind + name, re.I)
                    or re.search("暂停|歇业|停业|已关闭|停车场|出入口|售票|外卖专营", name)):
                continue
            if constraints and food_conflict(name + kind, constraints.avoid_food):
                continue
            pos = parse_amap_location(row.get("location"))
            if not pos or (distance := round(meters(point, pos))) > radius:
                continue
            if meal in ("lunch", "dinner") and _DRINK_OR_DESSERT.search(name + kind):
                continue
            info = row.get("biz_ext")
            if not isinstance(info, dict):
                info = {}
            hours = info.get("open_time") or ""
            if not isinstance(hours, str) or not _serves(hours, meal, when, duration, day):
                continue
            if meal == "breakfast" and not hours and not re.search("早餐|早点|早茶|包子|粥|豆浆|面馆|面包|馄饨", name):
                continue
            price, rating = _positive(info.get("cost")), _positive(info.get("rating"))
            # 没有评分时不把门店标成高分推荐，排除明显偏离本餐预算的高价店。
            if rating is None or not 4.2 <= rating <= 5 or (price and price > max(allowance * 2, allowance + 25)):
                continue
            area = row.get("business_area")
            area = re.split(r"[|;,，、]", area)[0].strip() if isinstance(area, str) else ""
            cuisine = next(label for label in kind.split("|") if "餐饮服务" in label).split(";")[-1]
            item = Restaurant(
                poi_id=uid, name=name, address=row.get("address") if isinstance(row.get("address"), str) else "",
                location=pos, distance_m=distance, cuisine=cuisine, business_area=area,
                rating=rating, per_person=ceil(price) if price else None, hours=hours,
            )
            # 评分优先，在相近分数下兼顾距离、价格与高德顺序。
            score = rating - distance / 5000 - i / 500
            if request:
                if any(re.search(GROUPS[g][2], name + kind) for g in request.travelers):
                    score += 0.18
                if any(t in name+kind for t in request._profile.dining):
                    score += 0.25
                if request._profile.gentle or set(request.travelers).intersection({"有老人", "亲子"}):
                    score -= distance / 2500
                if "美食" in request.preferences and re.search("地方|特色|老字号|非遗|传统", name + kind):
                    score += 0.12
            if not price:
                score -= 0.08
            elif price > allowance:
                score -= min(0.15, (price / allowance - 1) * 0.08)
            if uid in excluded:
                score -= 0.25
            candidates[uid] = (score, item)
        brands = {re.split(r"[（(]", r.name)[0] for _, r in candidates.values()
                  if r.rating >= 4.4 and r.poi_id not in excluded and r.per_person}
        if len(brands) >= 3 and any(r.per_person and r.per_person <= allowance for _, r in candidates.values()):
            break

    result = []
    brands = set()
    for _, restaurant in sorted(candidates.values(), key=lambda pair: -pair[0])[:12]:
        if when and day:
            # 两个方向均向高德查路，往返包含在现有餐段内，正餐至少保留 35 分钟在店。
            start = Hotel(name="用餐停靠点", location=point, estimated_cost=1)
            end = Hotel(name=restaurant.name, location=restaurant.location, estimated_cost=1)
            if restaurant.distance_m > 950:
                continue
            hours = weekly_hours(restaurant.poi_id) or restaurant.hours
            if dated_hours(hours, day) is None:
                continue
            try:
                there = travel_leg(city, start, end, "步行")
                back = travel_leg(city, end, start, "步行")
            except ValueError:
                continue
            walking = there.minutes + back.minutes
            if duration - walking < (20 if meal == "breakfast" else 35):
                continue
            at = int(when[:2]) * 60 + int(when[3:]) + there.minutes
            arrival = f"{at // 60:02}:{at % 60:02}"
            if not _serves(hours, meal, arrival, duration - walking, day):
                continue
            restaurant.hours = hours
            restaurant.distance_m = there.distance_m
            restaurant.walk_round_trip_minutes = walking
        brand = re.split(r"[（(]", restaurant.name)[0]
        if brand in brands:
            continue
        result.append(restaurant)
        brands.add(brand)
        if len(result) == 3:
            break
    # 推荐不改变餐费，若有同样高分且符合预留金额的门店，为它留出一个位置。
    if not (when and day) and len(result) == 3 and not any(r.per_person and r.per_person <= allowance for r in result):
        affordable = [r for _, r in candidates.values() if r.per_person and r.per_person <= allowance
                      and re.split(r"[（(]", r.name)[0] not in brands]
        if affordable:
            result[-1] = max(affordable, key=lambda r: (r.rating, -r.distance_m))
    return result


def attach_dining(city: str, days: list[DayPlan], request=None, constraints=None, *, anchors=None):
    used = set()
    for i, day in enumerate(days):
        last = len(day.attractions) - 1
        for meal in day.meals:
            index = 0 if meal.type == "breakfast" else last if meal.type == "dinner" else last // 2
            if meal.start_time:
                index = meal.stop_index
            base = anchors[i] if anchors is not None else day.hotel
            stop = base if index < 0 else day.attractions[index]
            if stop is None:
                meal.area = "自行安排"
                meal.restaurants = []
                continue
            meal.area = stop.name
            meal.restaurants = restaurant_choices(city, stop.location, meal.type, meal.estimated_cost, used,
                                                  request, constraints, meal.start_time, meal.minutes, day.date)
            used.update(item.poi_id for item in meal.restaurants)
            # 部分高德商圈覆盖多条街道，须有门店名、地址或景点名佐证。
            areas = Counter(item.business_area for item in meal.restaurants if item.business_area)
            area, count = areas.most_common(1)[0] if areas else ("", 0)
            label = area.removesuffix("商圈")
            supported = any(label in r.name or label in r.address for r in meal.restaurants)
            meal.business_area = label if (count >= 2 and len(label) >= 2 and not stop.name.endswith("商圈")
                                           and (label in stop.name or supported)) else ""
