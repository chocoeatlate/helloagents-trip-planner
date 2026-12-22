"""以真实到达时刻和逆推的离站时刻限定本地活动。"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from ..models.schemas import Meal
from .amap_service import MapUnavailable
from .connections import event, latest_departure, minutes, moment, plus, stamp
from .schedule_rules import (
    daily_bounds,
    required_name,
    rest_minutes,
    target_count,
    visit_limit,
)
from .timetable import (
    clock,
    hours_for,
    light_rain,
    needs_verified_hours,
    suitable_evening,
    weather_level,
)
from .travel_needs import matches_required
from .trip_inspector import ReviewError, half_days
from .trip_routes import for_party, meters

MEALS = {"breakfast": ("早餐", 30, 15), "lunch": ("午餐", 60, 35), "dinner": ("晚餐", 60, 50)}
MEAL_WINDOWS = {
    "breakfast": ("07:00", "09:00"),
    "lunch": ("11:00", "13:00"),
    "dinner": ("17:00", "19:00"),
}


def meal_bounds(day, kind):
    return tuple(moment(day, clock) for clock in MEAL_WINDOWS[kind])


@dataclass
class Window:
    date: str
    start: datetime
    end: datetime
    origin: object
    finish: object
    half: bool
    normal: bool
    meals: list
    direct: bool = False
    allow_visits: bool = True
    visit_end: datetime | None = None

    @property
    def capacity(self):
        return max(0, minutes(self.start, self.end))

    @property
    def available(self):
        # 离开前仍可用餐、回酒店和接驳，但不能把这段时间用于游览。
        usable = self.capacity - sum(MEALS[k][1] for k in self.meals)
        if self.visit_end:
            usable = min(usable, minutes(self.start, self.visit_end))
        return max(0, usable)

    def facts(self):
        return dict(
            日期=self.date,
            起点=self.origin.name if self.origin else "首个活动开始",
            终点=self.finish.name if self.finish else "末站结束",
            用餐=self.meals,
            本地开始=stamp(self.start),
            本地截止=stamp(self.end),
            游览截止=stamp(self.visit_end or self.end),
            普通完整日=self.normal,
            游览含市内交通可用分钟=self.available,
            允许景点=self.allow_visits and self.available >= 45,
        )


def build_windows(req, choice):
    j, hotel = req.journey, choice.hotel
    overnight = not j.no_stay
    first = choice.start.date().isoformat()
    windows = []
    for index in range(req.travel_days):
        date = (moment(req.start_date, "00:00") + timedelta(days=index)).date().isoformat()
        half = index + 1 in half_days(req)
        earliest, latest = daily_bounds(req, index)
        midnight = moment(date, "00:00")
        start, end = moment(date, "08:00"), moment(date, "21:00")
        origin = finish = hotel
        if date < first or date > choice.last:
            edge = moment(date, j.arrival_time if date < first else j.departure_time)
            windows.append(Window(date, edge, edge, None, None, False, False, [], allow_visits=False))
            continue
        direct = False
        if date == first:
            start = choice.start
            if not overnight:
                origin, finish = choice.entry, None
            if first != choice.last or choice.end > moment(date, "08:00"):
                start = max(start, moment(date, "08:00"))
        if date == choice.last:
            limit = choice.end
            if overnight:
                # 从酒店出发并在接驳前回到酒店。入住、退房仅为时点，不占用游览时间。
                start = min(
                    limit, plus(midnight, earliest) if earliest is not None else moment(date, "08:00")
                )
            elif choice.direct:
                finish, direct = choice.exit, True
            end = limit if direct and start >= end else min(end, limit)
        # 游览限制不挪动实际抵达、退房或进站时间。
        if earliest is not None:
            start = min(end, max(start, plus(midnight, earliest))) if end >= start else start
        if latest is not None:
            end = min(end, plus(midnight, latest))
        if half:
            if (
                "下午" in " ".join([req.free_text_input or "", *req.revisions])
                and end.hour >= 15
                and start < moment(date, "13:00")
            ):
                start = max(start, moment(date, "13:00"))
            end = min(end, plus(start, 300))
        end = max(start, end)
        late = start >= moment(date, "21:00") or end <= moment(date, "07:30")
        if date == first and choice.start.hour >= 22 and not direct:
            end = start
        normal = date != first and date != choice.last and not half
        meals = []
        for kind, (_, length, _) in MEALS.items():
            begins, closes = meal_bounds(date, kind)
            if (not half or kind != "breakfast") and plus(max(start, begins), length) <= min(
                end, closes
            ):
                meals.append(kind)
                if half:
                    break
        if half and not meals:
            end = min(end, plus(start, 240))
        windows.append(
            Window(
                date,
                start,
                end,
                origin,
                finish,
                half,
                normal,
                meals,
                direct,
                not late,
                end,
            )
        )
    return windows


# 先按地理距离缩小排列集，最终按高德各有向路段排程。
def route_rank(path, req, day, window, limits):
    points = [p for p in [window.origin, *path] if p]
    if window.finish:
        points.append(window.finish)
    travel = sum(meters(a.location, b.location) for a, b in zip(points, points[1:]))
    t = minutes(moment(day.date, "00:00"), window.start)
    delay = 0
    for item in path:
        limit = limits[item.poi_id]
        start = max(t, limit.start)
        slots = hours_for(item, day.date)
        if slots:
            start = next(
                (
                    max(a, start)
                    for a, b, c in slots
                    if max(a, start) <= c and max(a, start) + item.visit_duration <= b
                ),
                2880,
            )
        if (limit.exact and start != limit.start) or start + item.visit_duration > limit.end:
            delay += 2880
        delay += start - t
        t = start + item.visit_duration
    if req._profile.gentle and req.local_mode in ("步行", "混合", "公共交通"):
        return delay + travel / 65, travel
    return delay, travel


def rank_sights(req, plan, windows, inspector):
    """在酒店推荐前按开放窗口、预约及景点间距离排初稿，不删点或假设酒店位置。"""
    for day, window in zip(plan.days, windows):
        items = day.attractions
        if len(items) < 2:
            continue
        limits = {
            a.poi_id: visit_limit(req, required_name(a, plan.constraints) or a.name) for a in items
        }
        path = min(
            inspector._orders(tuple(items)), key=lambda path: route_rank(path, req, day, window, limits)
        )
        if list(path) != items:
            day.attractions = list(path)
            plan.adjustments.append(f"{day.date} 结合开放时间和地点间距离调整了游览顺序。")


def orders(inspector, day, required, editing, req, rules, window):
    items = day.attractions
    if (not window.allow_visits or (window.available < 45 and not required)) and items:
        return
    if editing:
        yield tuple(items)
        return
    if not window.allow_visits:
        yield ()
        return
    limits = {a.poi_id: visit_limit(req, required_name(a, rules) or a.name) for a in items}
    minimum = max(
        len(required),
        1 if items and window.available >= 180 else 0,
        (rules.min_places or 0) if window.available >= 90 else 0,
    )
    desired = max(minimum, target_count(req, window.available))
    max_size = min(len(items), rules.max_places or len(items), desired)
    for size in range(max_size, minimum - 1, -1):
        if not size:
            yield ()
            continue
        for group in inspector._groups(items, size):
            if (
                any(a not in group for a in required)
                or sum(a.visit_duration for a in group) > window.available
            ):
                continue

            yield from sorted(
                inspector._orders(group), key=lambda path: route_rank(path, req, day, window, limits)
            )[:8]


def place_day(req, day, window, order, inspector, rules):
    current = window.start
    # 未指定抵达点的无住宿行程从第一处实际活动开始，不生成虚拟接驳。
    previous = window.origin or (order[0] if order else window.finish)
    events, legs, meals, sights = [], [], [], []
    waits = 0
    pending = set(window.meals)
    midnight = moment(day.date, "00:00")

    def move(stop, latest=None):
        nonlocal current, previous
        if not previous or previous.poi_id == stop.poi_id:
            previous = stop
            return
        mode = req.local_mode
        leg = inspector._leg(req.city, previous, stop, mode, day.date, current.strftime("%H:%M"))
        if not leg and latest:
            return
        if not leg:
            raise ReviewError(f"查不到{previous.name}到{stop.name}的可用路线")
        leg = for_party(leg, req.journey.people, req._profile.taxi_wait)
        if latest and plus(current, leg.minutes) > latest:
            return
        if window.direct and stop is window.finish and not pending:

            def query(at):
                if at < current:
                    return None
                try:
                    route = inspector._leg(
                        req.city, previous, stop, mode, day.date, at.strftime("%H:%M")
                    )
                except MapUnavailable:
                    return None
                if not route:
                    return None
                route = for_party(route, req.journey.people, req._profile.taxi_wait)
                return (
                    route
                    if leg.cost is None or (route.cost is not None and route.cost <= leg.cost)
                    else None
                )

            leave, leg = latest_departure(query, window.end, (current, leg))
            wait(leave, f"{previous.name}附近自由活动")
        legs.append(leg)
        end = plus(current, leg.minutes)
        events.append(
            event(current, end, f"{previous.name} → {stop.name}", "高德路线估时", leg=leg.model_dump())
        )
        current, previous = end, stop

    def wait(target, title="等候或自由活动"):
        nonlocal current, waits
        if current < target:
            waits += minutes(current, target)
            events.append(event(current, target, title, "规划预留"))
            current = target

    def eat(kind, index, *, skip_conflict=False):
        nonlocal current
        if kind not in pending:
            return
        label, length, amount = MEALS[kind]
        begins, closes = meal_bounds(day.date, kind)
        latest = plus(min(closes, window.end), -length)
        if max(current, begins) > latest:
            if skip_conflict:
                pending.remove(kind)
                return
            raise ReviewError(label + "无法在用餐时段完成，请调整游览顺序或留出用餐时间。")
        wait(begins)
        # 餐前先抵达首个景点所在区域，复用原接驳；若赶不上饭点则就地自行安排。
        if index < 0 and order and not sights:
            move(order[0], latest)
            if previous and previous.poi_id == order[0].poi_id:
                index = 0
        meal = Meal(
            name=label,
            type=kind,
            minutes=length,
            start_time=current.strftime("%H:%M"),
            area=previous.name if index >= 0 else "自行安排",
            stop_index=index,
            estimated_cost=amount,
            allowance=amount,
        )
        meals.append(meal)
        events.append(
            event(
                current,
                plus(current, length),
                f"{label} · {previous.name}附近" if index >= 0 else f"{label} · 自行安排",
                "时间和餐费预留",
            )
        )
        current = plus(current, length)
        pending.remove(kind)

    fixed_first = order and visit_limit(req, required_name(order[0], rules) or order[0].name)
    for kind in MEALS:
        if current < meal_bounds(day.date, kind)[0]:
            continue
        if (
            fixed_first
            and fixed_first.exact
            and plus(current, MEALS[kind][1]) > plus(midnight, fixed_first.start)
        ):
            continue
        eat(kind, -1)
    for i, item in enumerate(order):
        if i:
            wait(plus(current, rest_minutes(req)), "休息")
        move(item)
        limit = visit_limit(req, required_name(item, rules) or item.name)
        if limit.day is not None and day.day_index + 1 != limit.day:
            raise ReviewError(f"{item.name}需要按指定日期游览，请调整日期。")
        slots = hours_for(item, day.date)
        if slots is None and needs_verified_hours(item):
            raise ReviewError(f"{item.name}开放时间暂时无法核实，请核对场馆公告或更换日期。")
        if slots == ():
            raise ReviewError(f"{item.name}在{day.date}按常规开放时间闭馆，请调整日期。")
        # 场馆稍后开放时可利用间隔吃饭，避免等到下午才尝试午餐。
        opening = max(plus(midnight, limit.start), current)
        if slots:
            opening = next(
                (
                    max(plus(midnight, a), opening)
                    for a, b, c in slots
                    if max(plus(midnight, a), opening) <= plus(midnight, c)
                    and plus(max(plus(midnight, a), opening), item.visit_duration) <= plus(midnight, b)
                ),
                opening,
            )
        for kind in MEALS:
            if kind not in pending:
                continue
            begins, closes = meal_bounds(day.date, kind)
            meal_end = plus(max(current, begins), MEALS[kind][1])
            latest = min(closes, window.end)
            visit_start = max(opening, current)
            visit_end = plus(visit_start, item.visit_duration)
            fits_while_waiting = meal_end <= visit_start
            meal_due = visit_end > plus(latest, -MEALS[kind][1])
            if meal_end <= latest and (fits_while_waiting or (meal_due and not limit.exact)):
                eat(kind, i)
        wait(plus(midnight, limit.start), "等候指定游览时段")
        note = "开放时段待向景区确认"
        if slots is not None:
            at = minutes(moment(day.date, "00:00"), current)
            slot = next(
                (
                    (max(a, at), b)
                    for a, b, c in slots
                    if max(a, at) <= c and max(a, at) + item.visit_duration <= b
                ),
                None,
            )
            if not slot:
                last = max(c for a, b, c in slots)
                why = (
                    f"已过常规最晚入场时间 {clock(last)}"
                    if at > last
                    else f"开放时段不足以游览 {item.visit_duration} 分钟"
                )
                raise ReviewError(
                    f"{day.date} 预计 {clock(at)} 到达{item.name}，{why}。请提前前往或换一天。"
                )
            wait(plus(midnight, slot[0]), f"等待开放 · {item.name}")
            note = "已匹配常规开放时段"
        end = plus(current, item.visit_duration)
        if limit.exact and current != plus(midnight, limit.start) or end > plus(midnight, limit.end):
            raise ReviewError(f"{item.name}与指定游览时间冲突，请调整顺序或确认新的时段。")
        if window.visit_end and end > window.visit_end:
            raise ReviewError("游览占用了离开前的预留时间，请缩短或提前游览")
        if end > window.end:
            raise ReviewError("游览与交通时间不足，请缩短行程")
        if end > moment(day.date, "18:00") and (
            day.night_indoor
            and item.exposure != "室内"
            or slots is None
            and not suitable_evening(item, day)
        ):
            raise ReviewError(item.name + "不适宜在当晚游览")
        period = "早上" if current.hour < 12 else "下午" if current.hour < 18 else "晚上"
        sights.append(
            item.model_copy(
                update=dict(
                    visit_start=current.strftime("%H:%M"),
                    visit_end=end.strftime("%H:%M"),
                    visit_period=period,
                    hours_note=note,
                )
            )
        )
        events.append(event(current, end, item.name, item.duration_basis, poi_id=item.poi_id))
        current = end
        if limit.exact:
            # 固定预约可能覆盖整段餐窗。后续补排仍须检查实际餐窗。
            for kind in tuple(pending):
                if plus(current, MEALS[kind][1]) > meal_bounds(day.date, kind)[1]:
                    pending.remove(kind)
    for kind in window.meals:
        if kind not in pending:
            continue
        # 若原地等到饭点再吃会赶不上离开，先走完末段。餐次仍保留全长，不虚构店铺。
        earliest, _ = meal_bounds(day.date, kind)
        if sights and window.finish and current < earliest and previous.poi_id != window.finish.poi_id:
            after_meal = plus(earliest, MEALS[kind][1])
            remaining = minutes(after_meal, window.end)
            if remaining <= 0:
                move(window.finish)
            else:
                leg = inspector._leg(
                    req.city,
                    previous,
                    window.finish,
                    req.local_mode,
                    day.date,
                    after_meal.strftime("%H:%M"),
                )
                if (
                    not leg
                    or for_party(leg, req.journey.people, req._profile.taxi_wait).minutes > remaining
                ):
                    move(window.finish)
        eat(
            kind,
            -1 if previous is window.finish else len(sights) - 1,
            skip_conflict=not window.normal or bool(fixed_first and fixed_first.exact),
        )
    if window.finish and (
        sights or window.direct or window.origin and window.origin.poi_id != window.finish.poi_id
    ):
        move(window.finish)
    if current > window.end:
        raise ReviewError("来不及完成用餐、游览和接驳，请调整离开时间或减少景点")
    used = minutes(window.start, current)
    meal_time = sum(m.minutes for m in meals)
    if window.half and used - meal_time > 240:
        raise ReviewError("半天行程超过四小时活动上限")
    route = []
    for point in (window.origin, *sights, window.finish):
        if point and (not route or point.name != route[-1]):
            route.append(point.name)
    description = (
        " → ".join(route) if sights or legs else ("用餐或休息" if day.hotel else "抵离与自由时间")
    )
    result = day.model_copy(
        update=dict(
            legs=legs,
            meals=meals,
            attractions=sights,
            wait_minutes=waits,
            start_time=window.start.strftime("%H:%M"),
            end_time=current.strftime("%H:%M"),
            available_minutes=window.capacity,
            used_minutes=used,
            meal_minutes=meal_time,
            description=description,
        )
    )
    return result, events


def schedule_local(req, plan, windows, inspector, editing):
    selected, events = [], []
    for i, (day, w) in enumerate(zip(plan.days, windows)):
        weather = next((v for v in plan.weather_info if v.date == day.date), None)
        severity = weather_level(weather)
        if (
            req.local_mode in ("骑行", "自带自行车")
            and severity == 2
            and (
                day.attractions
                or (i == 0 and req.journey.arrival_place)
                or (i == len(windows) - 1 and req.journey.departure_place)
            )
        ):
            raise ReviewError(
                f"{day.date} 预报为{weather.day_weather}，不适合骑行，请改用公共交通或打车。"
            )
        day.night_indoor = bool(
            weather
            and weather_level(
                weather.model_copy(
                    update={"day_weather": weather.night_weather, "day_temp": weather.night_temp}
                )
            )
            == 2
        )
        day.weather_note = "高德日间预报 · " + weather.day_weather if weather else "暂无对应日期预报"
        required = [
            a
            for a in day.attractions
            if any(
                matches_required(n, a.name) or matches_required(n, a.official_name)
                for n in plan.constraints.required
            )
        ]
        fault = (
            f"第{i + 1}天可用于游览和交通的时间约 {w.available} 分钟，"
            f"当前景点共需 {sum(a.visit_duration for a in day.attractions)} 分钟。请调换日期或减少可选景点。"
        )
        if not editing and req._profile.sights:
            day.attractions.sort(
                key=lambda a: not any(t in a.official_name + a.poi_type for t in req._profile.sights)
            )
        for order in orders(inspector, day, required, editing, req, plan.constraints, w):
            if sum(a.visit_duration for a in order) > w.available:
                continue
            outdoors = [a for a in order if a.exposure == "户外"]
            short_pair = (
                light_rain(weather) and len(outdoors) == 2 and all(a in required for a in outdoors)
            )
            if (
                severity == 2
                and any(a.exposure != "室内" for a in order)
                or severity == 1
                and len(outdoors) > 1
                and not (short_pair and sum(a.visit_duration for a in outdoors) <= 90)
            ):
                fault = "天气不适宜，请缩减户外活动或改为室内场馆"
                continue
            try:
                preferred = plus(w.end, -90)
                if (
                    req.pace == "轻松"
                    and not editing
                    and not w.direct
                    and not w.half
                    and w.capacity >= 360
                    and order
                ):
                    shorter = replace(w, end=preferred, visit_end=preferred)
                    try:
                        result, local = place_day(req, day, shorter, order, inspector, plan.constraints)
                        if len(result.meals) < len(w.meals):
                            raise ReviewError("缩短的时段无法安排原餐次")
                    except ReviewError:
                        result, local = place_day(req, day, w, order, inspector, plan.constraints)
                else:
                    result, local = place_day(req, day, w, order, inspector, plan.constraints)
            except ReviewError as e:
                fault = str(e)
                continue
            if not editing:
                before_ids = [a.poi_id for a in day.attractions]
                kept = [a.poi_id for a in order]
                if kept != [k for k in before_ids if k in kept]:
                    plan.adjustments.append(f"{day.date} 结合开放时间和地点间距离调整了游览顺序。")
                if len(kept) < len(before_ids):
                    pace_label = "特种兵" if req.pace == "充实" else req.pace
                    plan.adjustments.append(
                        f"{day.date} 按{pace_label}节奏、天气和可用时间调整了可选景点。"
                    )
            selected.append(result)
            events.extend(local)
            break
        else:
            # 极短的停留必须先保证能从抵达点去离开点，不为凑餐次挤掉必要路程。
            if not w.direct or required or (editing and day.attractions) or not w.origin:
                raise ReviewError(fault)
            for keep in range(len(w.meals), -1, -1):
                try:
                    result, local = place_day(
                        req, day, replace(w, meals=w.meals[:keep]), (), inspector, plan.constraints
                    )
                except ReviewError as exc:
                    fault = str(exc)
                    continue
                if w.allow_visits and w.available >= 180 and result.used_minutes + 90 <= w.capacity:
                    raise ReviewError(fault)
                selected.append(result)
                events.extend(local)
                break
            else:
                raise ReviewError(fault)
    plan.days = selected
    return events
