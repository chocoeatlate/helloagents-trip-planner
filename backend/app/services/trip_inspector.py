"""行程检查员。使用真实 POI 和路段复算初稿，无法修复时向规划 Agent 反馈具体原因。"""

import re
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import date, timedelta
from itertools import permutations, combinations
from math import comb

from ..models.schemas import Budget, DayPlan, Hotel, TripPlan, TripRequest
from .amap_service import MapUnavailable, get_amap_service, parse_amap_location, opening_hours
from .attraction_photos import attraction_photo_revision, find_attraction_place, select_attraction_photos
from .trip_routes import meters, travel_leg
from .travel_guide import describe_place
from .ticket_prices import UncertainPrice, check_ticket_prices
from .hotel_selection import proximity, recommend_hotels
from .dining import attach_dining
from .timetable import (
    FULL_DAY, HALF_DAY, MEAL_MINUTES, schedule, exposure, hours_for, weather_level,
    published_hours, needs_verified_hours, light_rain, suitable_evening, full_program,
)
from .travel_needs import check_intent, matches_required, name_key, thematic_coverage
from .sight_filter import sight_score, transit_name



class ReviewError(ValueError):
    """需要修正行程才能交付。"""


def half_days(request: TripRequest) -> set[int]:
    days: set[int] = set()
    text = "。".join([request.free_text_input or "", *request.revisions])
    if re.search(r"(首日|第一天|第1天|到达日|抵达日)[^，。；,]{0,6}半天", text):
        days.add(1)
    if re.search(r"(末日|最后一天|返程日|离开日)[^，。；,]{0,6}半天", text):
        days.add(request.travel_days)
    for index in re.findall(r"第(\d+)天[^，。；,]{0,6}半天", text):
        if 1 <= int(index) <= request.travel_days:
            days.add(int(index))
    if "每天半天" in text:
        days.update(range(1, request.travel_days + 1))
    elif "半天" in text and request.travel_days == 1:
        days.add(1)
    return days


def _fill_hours(places):
    by_id = opening_hours([place["poi_id"] for place in places])
    for place in places:
        info = by_id.get(place["poi_id"])
        if info and info.week:
            place["weekly_hours"] = info.week
        place["daily_hours"] = {info.date: info.today} if info and info.today else {}


def verified_place(city: str, name: str, include_photos: bool, candidate=None, *, defer_hours=False) -> dict:
    if transit_name(name):
        raise ReviewError(f"{name}为交通设施，请改选当地代表性游览点")
    from .attraction_photos import _match_score
    # 只复用本次高德搜索中名称唯一、城市与类别一致的实际地点。别名和分馆仍单独查。
    if (candidate and candidate.get("name") == name and _match_score(candidate, city, name) == 5
            and parse_amap_location(candidate.get("location")) and not name.endswith("商圈")):
        poi = candidate
    else:
        poi = find_attraction_place(city, name)
    if not poi or not poi.get("id"):
        raise ReviewError(f"{name}暂未匹配到当地景点，请核对城市和景点全名，或稍后重试")
    if re.search(r"暂停(?:开放|营业)|暂时闭馆|已关闭|永久关闭", poi.get("name", "")):
        raise ReviewError(f"高德标注{name}暂停开放，请核对场馆公告或更换日期")
    if not sight_score(poi, area=bool(re.search(r"商圈[)）]?$", name.strip())), shopping=True):
        raise ReviewError(f"{name}的高德分类不适合作为景点，请选择有游览价值的地标")
    location = parse_amap_location(poi.get("location"))
    if not location:
        raise ReviewError(f"{name}暂未查到有效坐标，请核对景点全名或稍后重试")
    details = dict(location=location, poi_id=poi["id"], address=poi.get("name") or name)
    if re.search(r"商圈[)）]?$", name.strip()):
        details["category"] = "公共商圈"
    official = poi["name"]
    kind = poi.get("type") or ""
    business = poi.get("biz_ext")
    business = business if isinstance(business, dict) else {}
    rating = business.get("rating")
    # 旧版搜索可能只有当天时刻，只有明确说明周期时才可用于未来日期。
    recurring = business.get("open_time")
    if not isinstance(recurring, str) or not re.search(r"周[一二三四五六日天]|星期|每日|每天|全年", recurring):
        recurring = ""
    details.update(official_name=official, poi_type=kind, weekly_hours=recurring,
                   exposure=exposure(official, kind), rating=float(rating) if re.fullmatch(r"[1-5](?:\.\d+)?", str(rating)) else None)
    if not defer_hours:
        _fill_hours([details])
    if not re.search("商圈[)）]?$", name.strip()):
        details["category"] = kind.split("|")[0].split(";")[-1] or "景点"
    details["description"] = describe_place(city, poi, details["category"])
    address = poi.get("address")
    if isinstance(address, str) and address.strip():
        parts = [part for part in (poi.get("cityname"), poi.get("adname")) if isinstance(part, str)]
        details["address"] = "".join(part for part in parts if part not in address) + address
    if include_photos:
        details.update(photo_details(city, name, official))
    return details


def photo_details(city: str, name: str, official: str) -> dict:
    try:
        selection = select_attraction_photos(city, name)
    except Exception:
        # 图片服务与地点核验独立，图片不可用时不影响行程。
        selection = None
    if selection and selection.urls and selection.source in ("amap", "unsplash"):
        return dict(
            photos=list(selection.urls),
            image_url=selection.urls[0],
            photo_verified=True,
            photo_source=selection.source,
            photo_credit=selection.credit,
            photo_revision=attraction_photo_revision(city, official),
        )
    return dict(photos=[], image_url=None, photo_verified=False, photo_source=None, photo_credit=None)



def hotel_nights(days: int) -> int:
    # 一日游也按一晚预留房费。多日游最后一天回店取行李，不多收一晚。
    return max(1, days - 1)


def calculate_budget(days: list[DayPlan]) -> Budget:
    nights = hotel_nights(len(days))
    hotel = days[0].hotel
    if not hotel or any(d.hotel != hotel for d in days):
        raise ReviewError("请先确定全程同一家酒店")
    budget = Budget(
        total_attractions=sum(a.ticket_price for day in days for a in day.attractions),
        total_meals=sum(m.estimated_cost for day in days for m in day.meals),
        total_hotels=hotel.estimated_cost * nights,
        total_transportation=round(sum(leg.cost for day in days for leg in day.legs), 2),
    )
    budget.total = round(budget.total_attractions + budget.total_hotels + budget.total_meals + budget.total_transportation, 2)
    return budget


def verify_deliverable(plan: TripPlan) -> None:
    """在 Agent 复核前，确认行程有完整的地图和时间证据。"""
    for day in plan.days:
        hotel = day.hotel
        if hotel or not plan.journey:
            if not hotel or not hotel.poi_id or not hotel.location or "住宿服务" not in hotel.poi_type:
                raise ReviewError("缺少可定位的高德住宿记录")
        stops = [hotel, *day.attractions, hotel]
        if plan.journey:
            # 抵离日使用用户指定的起止地点，由 verify_timeline 核对出发和抵达的各段。
            stops = []
        if not plan.journey and len(day.legs) != len(stops) - 1:
            raise ReviewError(f"{day.date}没有完整的酒店往返路线")
        for left, right, leg in zip(stops, stops[1:], day.legs):
            if (leg.origin != left.name or leg.destination != right.name
                    or leg.minutes <= 0 or leg.distance_m < 0 or not leg.cost_basis):
                raise ReviewError(f"{day.date}路线缺少有效的起讫点、时长或费用依据")
            if leg.mode == "公共交通" and (not leg.reference_time or leg.cost <= 0 or not leg.rides
                    or any(not (r.line.strip() and r.departure.strip() and r.arrival.strip()) for r in leg.rides)):
                raise ReviewError(f"{day.date}公交路段缺少出发时刻、线路、站点或票价")
        for sight in day.attractions:
            if not (sight.poi_id and sight.location and sight.official_name and sight.poi_type
                    and sight.ticket_basis
                    and sight.visit_start and sight.visit_end):
                raise ReviewError(f"{sight.name}缺少可核对的地点、时间或费用说明")
            if (sight.image_url or sight.photos) and not (
                sight.photo_verified and sight.image_url in (sight.photos or []) and sight.photo_source in ("amap", "unsplash")
            ):
                sight.photos, sight.image_url, sight.photo_verified = [], None, False
                sight.photo_source = sight.photo_credit = None
        for meal in day.meals:
            if not meal.start_time or not meal.area:
                raise ReviewError(f"{day.date}缺少可定位的用餐安排")
            for shop in meal.restaurants:
                if not (shop.poi_id and shop.name and shop.location and shop.rating
                        and 0 <= shop.distance_m <= 1000):
                    raise ReviewError(f"{shop.name}缺少可靠的周边地点或评分依据")



def check_dates(plan: TripPlan) -> None:
    try:
        start = date.fromisoformat(plan.start_date)
        dates = [(start + timedelta(days=i)).isoformat() for i in range(len(plan.days))]
    except (ValueError, OverflowError):
        raise ReviewError("日期格式无效") from None
    if dates != [d.date for d in plan.days] or dates[-1] != plan.end_date:
        raise ReviewError("每日日期和旅行起止日期不一致")


def prepare_day(day: DayPlan, index: int, request: TripRequest | None, editing=False):
    day.day_index = index
    if request:
        day.available_minutes = HALF_DAY if index + 1 in half_days(request) else FULL_DAY
        day.transportation = request.transportation
    if day.available_minutes not in (HALF_DAY, FULL_DAY):
        raise ReviewError("每日可用时间无效")
    if not day.attractions or len(day.attractions) > day.available_minutes // 10:
        raise ReviewError(f"第{index+1}天景点数量不合理，请重新分配")
    if any(not 10 <= a.visit_duration <= 480 for a in day.attractions):
        raise ReviewError(f"第{index+1}天单个景点游览时长应为 10 至 480 分钟")
    day.start_time = "09:00"
    if request and day.available_minutes == HALF_DAY:
        text = " ".join([request.free_text_input or "", *request.revisions])
        if "下午" in text and (len(half_days(request)) <= 1 or f"第{index+1}天下午" in text):
            day.start_time = "13:00"
    types = {m.type for m in day.meals}
    if (not types.intersection({"lunch", "dinner", "breakfast"}) or not types.issubset(MEAL_MINUTES) or
            day.available_minutes == FULL_DAY and not {"breakfast", "lunch", "dinner"} <= types):
        raise ReviewError(f"第{index+1}天请补全用餐与价格，全天须含早中晚餐")
    if len(types) != len(day.meals):
        raise ReviewError(f"第{index+1}天有重复餐次，请每个时段只预留一笔餐费")
    # 餐饮只计正餐，模型额外列出的小吃不形成第四餐。
    day.meals = [m for m in day.meals if m.type != "snack"]
    day.meals.sort(key=lambda m: ("breakfast", "lunch", "snack", "dinner").index(m.type))
    for meal in day.meals:
        # 旧版可能用选中门店的人均覆盖了费用，编辑时恢复原来的单餐预留。
        if editing and meal.allowance:
            meal.estimated_cost = meal.allowance
        meal.allowance = meal.estimated_cost
    if day.available_minutes == HALF_DAY and not types.intersection({"lunch", "dinner"}):
        raise ReviewError(f"第{index+1}天半天请预留午餐或晚餐")
    if day.available_minutes == HALF_DAY and len(day.meals) > 1:
        # 无指定时段时按午餐核算。若模型只安排了特定时段的一餐，保留该选择。
        day.meals = [next(m for kind in ("lunch", "dinner") for m in day.meals if m.type == kind)]


def day_cost(day: DayPlan) -> int:
    """除住宿以外的当日费用，以分累计，避免小数票价影响预算边界。"""
    return 100 * (sum(a.ticket_price for a in day.attractions) + sum(m.estimated_cost for m in day.meals)) + sum(
        round(leg.cost * 100) for leg in day.legs
    )


def order_key(day: DayPlan, request=None):
    # 超时时优先留下能覆盖更多偏好与同行需求的组合，同组按真实里程排序。
    return (-len(day.attractions), -thematic_coverage(day, request),
            sum(leg.distance_m for leg in day.legs), day.used_minutes)


def fit_budget(options: list[list[DayPlan]], hotel: Hotel, limit: int) -> list[DayPlan]:
    """固定一家酒店，按每天保留的景点数做动态规划，房费只扣一次。"""
    lodging = hotel.estimated_cost * hotel_nights(len(options)) * 100
    states = {0: (lodging, [])}
    for choices in options:
        cheapest = {}
        for day in choices:
            n = len(day.attractions)
            if n not in cheapest or day_cost(day) < day_cost(cheapest[n]):
                cheapest[n] = day
        next_states = {}
        for count, (spent, path) in states.items():
            for n, day in cheapest.items():
                cost = spent + day_cost(day)
                if count+n not in next_states or cost < next_states[count+n][0]:
                    next_states[count+n] = (cost, path + [day])
        states = next_states
    feasible = [n for n, (cost, _) in states.items() if cost <= limit * 100]
    if not feasible:
        minimum = min(cost for cost, _ in states.values()) / 100
        raise ReviewError(f"人均预算 ¥{limit} 不足，入住{hotel.name}的候选方案至少需 ¥{minimum:g}，请改用低价住宿、免费景点或平价餐食")
    spent, selected = states[max(feasible)]
    for i, day in enumerate(selected):
        # 使用剩余额度选择里程更短的同景点路线。
        ids = {a.poi_id for a in day.attractions}
        spent -= day_cost(day)
        selected[i] = next(d for d in options[i] if {a.poi_id for a in d.attractions} == ids
                           and spent + day_cost(d) <= limit * 100)
        spent += day_cost(selected[i])
    return selected


class TripInspector:
    def __init__(self, checkpoint=None):
        self.checkpoint = checkpoint
        self.places = {}
        self.candidates = {}
        self.unavailable = set()  # 仅供本次请求后续组合备选景点使用
        self.legs = {}
        # 仅比较候选顺序，不得作为任何一段的实际公交路线或计费依据。
        self.shortest_observed = {}
        self.required_ids = set()
        self.minimum = 1
        self.maximum = None

    def _verify(self, plan: TripPlan, editing: bool, *, photos=True):
        names = list(dict.fromkeys(a.name for d in plan.days for a in d.attractions))
        pending = [name for name in names if name not in self.places]
        failures = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            lookups = {
                name: pool.submit(copy_context().run, verified_place, plan.city, name,
                                  photos and not editing, self.candidates.get(name), defer_hours=True)
                for name in pending
            }
            for name, lookup in lookups.items():
                try:
                    self.places[name] = lookup.result()
                    self.unavailable.discard(name)
                except ReviewError as error:
                    self.unavailable.add(name)
                    failures.append(str(error))
        if pending:
            _fill_hours([self.places[name] for name in pending if name in self.places])
        if failures:
            raise ReviewError("。".join(failures))
        seen = set()
        for day in plan.days:
            for i, item in enumerate(day.attractions):
                details = self.places[item.name].copy()
                if editing and item.description:
                    details.pop("description", None)
                if not editing and plan.original_request:
                    req = plan.original_request
                    kind = details.get("poi_type", "")
                    if (re.search("购物服务;商场", kind) and not re.search("风景名胜|特色商业街", kind)
                            and "购物" not in req.preferences
                            and not any(k in text for text in [req.free_text_input or "", *req.revisions]
                                        for k in [item.name, "购物", "逛商场"])):
                        raise ReviewError(f"{item.name}是普通商场，请按用户偏好改选有当地特色的景点")
                if details["poi_id"] in seen:
                    raise ReviewError(f"{item.name}与其他景点重复，请换一个景点")
                seen.add(details["poi_id"])
                if editing and item.custom_address:
                    new = get_amap_service().geocode(item.address, plan.city) if item.address.strip() else None
                    if not new or meters(new, details["location"]) > 2000:
                        raise ReviewError(f"{item.name}的新地址无法定位到景点附近，请检查地址")
                    details.update(address=item.address, location=new)
                else:
                    details["custom_address"] = False
                verified = item.model_copy(update=details)
                if (not editing and verified.category != "公共商圈" and verified.official_name
                        and name_key(item.name) in name_key(verified.official_name)):
                    verified.name = verified.official_name
                verified.hours_source = ""
                if not (plan.original_request and plan.original_request.journey):
                    official = published_hours(verified, day.date)
                    if official:
                        verified.weekly_hours, verified.hours_source = official
                day.attractions[i] = verified

    def _leg(self, city, a, b, mode, travel_date, departure=""):
        if mode not in ("公共交通", "混合"):
            departure = ""
        key = (city, mode, travel_date, departure, a.name, str(a.location), b.name, str(b.location))
        if key not in self.legs:
            if self.checkpoint:
                self.checkpoint()
            try:
                self.legs[key] = travel_leg(city, a, b, mode, travel_date, departure) if departure else travel_leg(city, a, b, mode, travel_date)
            except MapUnavailable:
                raise
            except ValueError:
                self.legs[key] = None
            leg = self.legs[key]
            if leg and mode in ("公共交通", "混合"):
                pair = (city, mode, travel_date, a.poi_id, b.poi_id)
                self.shortest_observed[pair] = min(
                    self.shortest_observed.get(pair, leg.minutes), leg.minutes
                )
        return self.legs[key]

    def _schedule(self, city, day, order, precise=False):
        def leg(a, b, departure):
            return self._leg(city, a, b, day.transportation, day.date, departure)
        return schedule(day, order, leg, precise=precise)

    def _groups(self, items, size):
        if comb(len(items), size) <= 70:
            yield from combinations(items, size)
            return
        # 大行程只比较有限的删点方案，避免枚举指数级子集。
        for cost in (lambda a: a.visit_duration, lambda a: a.ticket_price if a.ticket_price is not None else float("inf"), lambda a: 0):
            chosen = sorted(items, key=lambda a: (a.poi_id not in self.required_ids, cost(a)))[:size]
            yield tuple(a for a in items if a in chosen)

    @staticmethod
    def _orders(group):
        if len(group) <= 4:
            yield from permutations(group)
            return
        yield group
        yield tuple(reversed(group))
        # 通过近邻生成候选顺序，最终比较真实路段。
        for start in group[:6]:
            path = [start]
            remaining = [a for a in group if a is not start]
            while remaining:
                nearest = min(remaining, key=lambda a: meters(path[-1].location, a.location))
                path.append(nearest)
                remaining.remove(nearest)
            yield tuple(path)

    def _options(self, city, day, editing):
        items = day.attractions
        minimum = max(3 if day.require_periods else 1, self.minimum, sum(a.poi_id in self.required_ids for a in items))
        maximum = min(len(items), self.maximum or len(items))
        sizes = [len(items)] if editing else range(maximum, minimum - 1, -1)
        for size in sizes:
            feasible = False
            for group in self._groups(items, size):
                if not editing and any(a.poi_id in self.required_ids and a not in group for a in items):
                    continue
                if not editing and sum(a.visit_duration for a in group) + sum(MEAL_MINUTES[m.type] for m in day.meals) > day.available_minutes:
                    continue
                orders = [group] if editing else self._orders(group)
                for order in orders:
                    if not editing and day.require_periods and not suitable_evening(order[-1], day):
                        continue
                    result = self._schedule(city, day, order)
                    if not result or not editing and (result.timing_issues or result.used_minutes > day.available_minutes):
                        continue
                    feasible = True
                    yield result
                    # 优先采用已排好的顺序。酒店接驳使它不可行时，先换顺序再考虑删点。
                    if day.hotel:
                        break
            if feasible and not day.hotel:
                break

    def _order_sights(self, plan):
        ordered = []
        for day in plan.days:
            draft = day.model_copy(update=dict(hotel=None, economy_hotel=None))
            best = min(self._options(plan.city, draft, False), key=lambda d: order_key(d, plan.original_request), default=None)
            if not best:
                if day.require_periods:
                    raise ReviewError(f"第{day.day_index+1}天请重排早上、下午、晚上各一处或更多地标，末站须18点后开放且能按时回酒店")
                raise ReviewError(f"第{day.day_index+1}天景点之间没有可行路线，请核实开放时间、缩短游览或替换地点")
            ordered.append(best)
        return plan.model_copy(update={"days": ordered})

    def _route_days(self, plan, hotel, editing):
        selected, alternatives = [], []
        for i, draft in enumerate(plan.days):
            day = draft.model_copy(update=dict(hotel=hotel, economy_hotel=None, accommodation=hotel.name))
            # 完整顺序只有一条路径。能走完且预算足够时，省去删点方案的高德请求。
            routes = self._options(plan.city, day, editing)
            first = next(routes, None)
            if not first:
                raise ReviewError(f"第{i+1}天无法在可用时间内完成酒店往返，或未查到有效路线和票价，请选择更近的酒店或景点")
            if len(first.attractions) == len(day.attractions):
                selected.append(first)
                alternatives.append(routes)
            else:
                choices = sorted([first, *routes], key=lambda d: order_key(d, plan.original_request))
                selected.append(choices[0])
                alternatives.append(choices[1:])
        if not editing and plan.budget_limit and calculate_budget(selected).total > plan.budget_limit:
            options = [sorted([first, *remaining], key=order_key) for first, remaining in zip(selected, alternatives)]
            selected = fit_budget(options, hotel, plan.budget_limit)
        for i, day in enumerate(selected):
            if any(leg.reference_time for leg in day.legs):
                updated = self._schedule(plan.city, day, day.attractions, precise=True)
                if not updated or not editing and (updated.timing_issues or updated.used_minutes > day.available_minutes):
                    raise ReviewError(f"第{i+1}天按实际出发时刻查询后无法完成往返，请减少行程或更换地点")
                selected[i] = updated
        if not editing and plan.budget_limit and calculate_budget(selected).total > plan.budget_limit:
            raise ReviewError("按实际出发时间重新查询后超出预算，请降低费用")
        return selected

    def _select_hotel(self, plan, choices, editing):
        if not choices:
            raise ReviewError('未找到可用酒店')
        winner = None
        best_count = -1
        for hotel in choices:
            try:
                days = self._route_days(plan, hotel, editing)
            except ReviewError as error:
                reason = str(error)
                continue
            count = sum(len(day.attractions) for day in days)
            if count > best_count:
                winner, best_count = days, count
            if all(len(d.attractions) == len(orig.attractions)
                   for d, orig in zip(days, plan.days)):
                break
        if not winner:
            raise ReviewError(reason)
        return winner

    def review(self, plan: TripPlan, request: TripRequest | None = None, hotel_agent=None) -> TripPlan:
        editing = request is None
        if request:
            plan.original_request = request
        context = plan.original_request
        check_dates(plan)
        if request:
            plan.budget_limit = request.budget_limit
            plan.adjustments = []
        plan.review_issues = []
        for i, day in enumerate(plan.days):
            meal_count = len(day.meals)
            prepare_day(day, i, context, editing)
            if day.available_minutes == HALF_DAY:
                day.require_periods = False
            elif editing:
                day.require_periods = (len(day.attractions) >= 3 and bool(context)
                                       and full_program(context, plan.constraints))
            if day.available_minutes == HALF_DAY and meal_count != len(day.meals):
                plan.adjustments.append(f"第{i+1}天只有半天，按一顿正餐计算时间和费用")
        if not editing:
            self.minimum = plan.constraints.min_places or 1
            self.maximum = plan.constraints.max_places
            for day in plan.days:
                if day.require_periods and len(day.attractions) < 3:
                    raise ReviewError(f"第{day.day_index+1}天缺少游览时段，请为早上、下午和晚上各选真实游览地点")
                if len(day.attractions) < self.minimum:
                    raise ReviewError(f"第{day.day_index+1}天少于要求的{self.minimum}个地点")
        self._verify(plan, editing)
        self.required_ids = {a.poi_id for d in plan.days for a in d.attractions
                             if any(matches_required(t, a.name) or matches_required(t, a.official_name)
                                    for t in plan.constraints.required)}
        for day in plan.days:
            w = next((w for w in plan.weather_info if w.date == day.date), None)
            severity = weather_level(w)
            day.night_indoor = bool(w and weather_level(w.model_copy(update={
                "day_weather": w.night_weather, "day_temp": w.night_temp
            })) == 2)
            day.weather_note = "暂无当天高德预报，出行前请确认天气" if not w else f"高德日间预报 · {w.day_weather}"
            if severity:
                day.weather_note += " · 优先室内，避开露天活动" if severity == 2 else " · 减少户外活动"
            unknown = [a.name for a in day.attractions if needs_verified_hours(a) and hours_for(a, day.date) is None]
            if unknown:
                self.unavailable.update(unknown)
                msg = f"{day.date} {'、'.join(unknown)}缺少可核实的开放时段，请选择其他场馆"
                if not editing:
                    raise ReviewError(msg)
                plan.review_issues.append(msg)
            blocked = [a.name for a in day.attractions if hours_for(a, day.date) == ()]
            if blocked and not editing:
                raise ReviewError(f"{day.date} {'、'.join(blocked)}按常规开放时间闭馆，请换日或替换")
            outside = [a for a in day.attractions if a.exposure == "户外"]
            short_pair = (light_rain(w) and len(outside) == 2
                          and all(a.poi_id in self.required_ids for a in outside))
            if short_pair:
                # 两个点都由用户指定时，用总户外时长约束。只调整自动规划，不覆盖手动编辑。
                if not editing:
                    for a in outside:
                        a.visit_duration = min(a.visit_duration, 45)
                if sum(a.visit_duration for a in outside) <= 90:
                    day.weather_note = f"高德日间预报 · {w.day_weather} · 两处指定户外地点合计不超过90分钟，建议携带雨具"
                    continue
            if severity == 2 and any(a.exposure != "室内" for a in day.attractions):
                msg = f"{day.date}预报{w.day_weather}，请改为有室内依据的场馆"
            elif severity == 1 and len(outside) > 1:
                action = "请将两处指定户外地点缩短到合计90分钟以内" if short_pair else "请将户外景点减少至最多一处"
                msg = f"{day.date}预报{w.day_weather}，{action}"
            else:
                continue
            if not editing:
                raise ReviewError(msg)
            plan.review_issues.append(msg)
        try:
            check_ticket_prices(plan, editing)
            if request:
                ordered = self._order_sights(plan)
                bases = recommend_hotels(ordered, request, hotel_agent)
            else:
                ordered = plan
                hotel = plan.days[0].hotel
                if not hotel or hotel.estimated_cost is None or not hotel.location or not parse_amap_location(
                    f"{hotel.location.longitude},{hotel.location.latitude}"
                ):
                    raise ReviewError("行程缺少有效的酒店起点，请重新规划")
                bases = [hotel]
        except UncertainPrice as error:
            self.unavailable.add(error.name)
            raise ReviewError(str(error)) from None
        except ValueError as error:
            raise ReviewError(str(error)) from None
        selected = self._select_hotel(ordered, bases, editing)
        base = selected[0].hotel
        _, base.distance = proximity(base.location, selected, base.center)
        limit = plan.budget_limit
        if request:
            if base.name != bases[0].name:
                plan.adjustments.append(
                    f"为满足预算和时间限制，全程从{bases[0].name}换至{base.name}，"
                    f"每晚 ¥{bases[0].estimated_cost} → ¥{base.estimated_cost}，已重算每日往返"
                )
            elif base.type and base.type != request.accommodation:
                plan.adjustments.append(f"按预算和位置全程选用{base.type}（{base.name}）")
        for original, day in zip(plan.days, selected):
            prefix = f"第{day.day_index+1}天"
            if day.used_minutes > day.available_minutes:
                plan.review_issues.append(f"{prefix}超时 {day.used_minutes - day.available_minutes} 分钟")
            plan.review_issues.extend(prefix + issue for issue in day.timing_issues)
            if not editing:
                for meal in day.meals:
                    # 初稿可能按旧顺序推荐“某公园附近快餐”，定位交给结果页动态显示。
                    meal.address = None
                    meal.location = None
                    meal.description = None
                removed = [a.name for a in original.attractions if a.poi_id not in {b.poi_id for b in day.attractions}]
                if removed:
                    plan.adjustments.append(f"{prefix}为满足时间、路线和预算限制，移除{'、'.join(removed)}")
                elif [a.poi_id for a in original.attractions] != [a.poi_id for a in day.attractions]:
                    plan.adjustments.append(f"{prefix}按高德里程调整顺序为{day.description}")
        plan.days = selected
        check_intent(plan)
        if not editing and plan.review_issues:
            raise ReviewError("。".join(plan.review_issues))
        attach_dining(plan.city, selected, context, plan.constraints)
        for day in selected:
            for meal in day.meals:
                # 推荐门店基于高德真实记录，模型写的菜名不代表菜单或过敏原已经核实。
                meal.name = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}[meal.type]
        plan.hotel_nights = hotel_nights(len(selected))
        plan.budget = calculate_budget(selected)
        if limit and plan.budget.total > limit:
            plan.review_issues.append(f"预估 ¥{plan.budget.total}，超出预算 ¥{round(plan.budget.total-limit, 2)}")
        if not editing and plan.review_issues:
            raise ReviewError("。".join(plan.review_issues))
        return plan
