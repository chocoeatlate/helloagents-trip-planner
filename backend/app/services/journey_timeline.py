"""以真实到达时刻和逆推的离站时刻限定本地活动。"""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from itertools import chain

from ..models.schemas import Meal
from .amap_service import MapUnavailable
from .forecast import missing_forecast_note
from .connections import event, latest_departure, minutes, moment, plus, stamp
from .meal_settings import (
    LATE_BREAKFAST_END,
    MEAL_WINDOWS,
    MEALS,
    MIN_PARTIAL_MEAL_MINUTES,
)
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
from .planning_time import interactive_plan, remaining_seconds, target_seconds


def meal_bounds(day, kind, *, late_breakfast=False):
    first, last = MEAL_WINDOWS[kind]
    if kind == "breakfast" and late_breakfast:
        last = LATE_BREAKFAST_END
    return moment(day, first), moment(day, last)


def minimum_meal_minutes(kind, last_day):
    return MEALS[kind][1] if last_day and kind == "dinner" else MIN_PARTIAL_MEAL_MINUTES


def can_finish_dinner(date, start, end):
    opens, closes = meal_bounds(date, "dinner")
    return minutes(max(start, opens), min(end, closes)) >= MEALS["dinner"][1]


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
    meal_lengths: dict[str, int] = field(default_factory=dict)
    late_breakfast: bool = False
    last_day: bool = False

    def meal_minutes(self, kind):
        return self.meal_lengths.get(kind, MEALS[kind][1])

    @property
    def capacity(self):
        return max(0, minutes(self.start, self.end))

    @property
    def available(self):
        # 离开前仍可用餐、回酒店和接驳，但不能把这段时间用于游览。
        usable = self.capacity - sum(self.meal_minutes(k) for k in self.meals)
        if self.visit_end:
            usable = min(usable, minutes(self.start, self.visit_end))
        return max(0, min(240, usable) if self.half else usable)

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
    arrival, departure = j.bounds(req.start_date, req.end_date)
    windows = []
    for index in range(req.travel_days):
        date = (moment(req.start_date, "00:00") + timedelta(days=index)).date().isoformat()
        half = index + 1 in half_days(req)
        earliest, latest = daily_bounds(req, index)
        midnight = moment(date, "00:00")
        start, end = moment(date, "08:00"), moment(date, "21:00")
        origin = finish = hotel
        last_visit = end
        last_day = date == choice.last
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
        if last_day:
            limit = choice.end
            if overnight:
                start = plus(midnight, earliest) if earliest is not None else moment(date, "08:00")
                breakfast_start, breakfast_end = meal_bounds(date, "breakfast")
                overlap = minutes(max(breakfast_start, arrival), min(breakfast_end, departure))
                if date != first and earliest is None and overlap >= MIN_PARTIAL_MEAL_MINUTES:
                    breakfast_length = min(overlap, MEALS["breakfast"][1])
                    start = min(start, max(moment(date, "06:30"), plus(limit, -breakfast_length)))
                start = min(limit, start)
            elif choice.direct:
                finish, direct = choice.exit, True
            end = limit if direct and start >= end else min(end, limit)
        # 游览限制不挪动实际抵达、退房或进站时间。
        if earliest is not None:
            start = min(end, max(start, plus(midnight, earliest))) if end >= start else start
        if latest is not None:
            end = min(end, plus(midnight, latest))
        end = max(start, end)
        late = start >= moment(date, "21:00") or end <= moment(date, "07:30")
        normal = date != first and date != choice.last and not half
        meal_lengths = {}
        late_breakfast = False
        for kind, (_, length, _) in MEALS.items():
            if kind == "breakfast" and date == first:
                continue
            begins, closes = meal_bounds(date, kind)
            if min(closes, departure) <= max(begins, arrival):
                continue
            meal_start = max(begins, start, arrival)
            overlap = minutes(meal_start, min(closes, end, departure))
            if kind == "breakfast" and overlap < 30:
                extended_end = min(moment(date, LATE_BREAKFAST_END), end, departure)
                extended = minutes(meal_start, extended_end)
                if extended > overlap and extended >= MIN_PARTIAL_MEAL_MINUTES:
                    overlap = extended
                    late_breakfast = True
            if overlap >= minimum_meal_minutes(kind, last_day):
                meal_lengths[kind] = min(length, overlap)
        windows.append(
            Window(
                date,
                start,
                end,
                origin,
                finish,
                half,
                normal,
                list(meal_lengths),
                direct,
                not late,
                min(end, last_visit),
                meal_lengths,
                late_breakfast,
                last_day=last_day,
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

    def ranked_paths(size):
        seen = set()
        for group in inspector._groups(items, size):
            if (
                any(a not in group for a in required)
                or sum(a.visit_duration for a in group) > window.available
            ):
                continue

            paths = sorted(
                inspector._orders(group), key=lambda path: route_rank(path, req, day, window, limits)
            )[:8]
            for path in paths:
                key = tuple(a.poi_id for a in path)
                if key not in seen:
                    seen.add(key)
                    yield path

    # 公交每换一个出发分钟都需要新查询。用当天同向路段已查到的最短用时
    # 判断尝试顺序。不同分钟的班次可能不同，所以只推迟、不据此判定不可达。
    deferred = []
    smallest = max(minimum, 1)
    start_legs = len(inspector.legs)
    left = max(1, req.travel_days - day.day_index)
    for size in range(max_size, smallest - 1, -1):
        initial = len(inspector.legs)
        paths = ranked_paths(size)
        for path in paths:
            # 临近时限时，先试能满足必去和每日下限的紧凑组合，给复核留时间。
            # 若未找到可行路线，仍可继续尝试推迟的组合。
            spent = len(inspector.legs) - start_legs
            attempts = len(inspector.legs) - initial
            seconds = target_seconds()
            # 每天共享搜索时间，优先为后续日期和复核留出时间。只推迟可选组合。
            allowance = max(2, min(size + 2, (seconds - 7) / left))
            limited = interactive_plan() and (attempts >= allowance or (spent >= max_size + 5 and attempts > 0))
            urgent = attempts >= size + 1 and remaining_seconds() < 30 + 4 * left
            if size > smallest and (limited or urgent):
                deferred.append(chain((path,), paths))
                break
            if size > smallest and inspector.shortest_observed:
                adjusted = meals_for_order(req, day, window, path, rules)
                estimates = _latest_arrivals(
                    req, day, adjusted, path, [limits[a.poi_id] for a in path],
                    hints=inspector.shortest_observed,
                )
                if minutes(moment(day.date, "00:00"), window.start) > estimates[0][-1]:
                    deferred.append((path,))
                    continue
            yield path
    # 没有可行方案时，所有推迟的顺序仍按准确出发时刻复算。
    yield from chain.from_iterable(deferred)
    if minimum == 0:
        yield ()


def meals_for_order(req, day, window, order, rules):
    """预约把餐窗切开时，按还能完整用餐的时段核算。"""
    reservations = []
    for item in order:
        limit = visit_limit(req, required_name(item, rules) or item.name)
        if limit.exact:
            start = plus(moment(day.date, "00:00"), limit.start)
            reservations.append((start, plus(start, item.visit_duration)))
    if not reservations:
        return window
    reservations.sort()

    def longest_gap(first, last):
        cursor, end = max(first, window.start), min(last, window.end)
        longest = 0
        for start, finish in reservations:
            if finish <= cursor or start >= end:
                continue
            longest = max(longest, minutes(cursor, start))
            cursor = max(cursor, finish)
        return max(longest, minutes(cursor, end))

    lengths = {}
    late_breakfast = window.late_breakfast
    for kind in window.meals:
        first, last = meal_bounds(day.date, kind, late_breakfast=late_breakfast)
        available = longest_gap(first, last)
        if kind == "breakfast" and available < 30 and not late_breakfast:
            extended = longest_gap(first, moment(day.date, LATE_BREAKFAST_END))
            if extended > available and extended >= MIN_PARTIAL_MEAL_MINUTES:
                available = extended
                late_breakfast = True
        length = min(window.meal_minutes(kind), available)
        if length >= minimum_meal_minutes(kind, window.last_day):
            lengths[kind] = length
    return replace(window, meals=list(lengths), meal_lengths=lengths, late_breakfast=late_breakfast)


def _latest_arrivals(req, day, window, order, limits, *, hints=None):
    """倒推每个景点允许的最晚到达分钟。

    表中第 i 行、第 j 列表示从第 i 处开始，尚有最后 j 餐未吃。
    允许把饭安排在任意两站之间或等开门时。默认放宽到交通零耗时，
    用于排除必然超时的顺序。传入 hints 的结果仅用于排序。
    """
    midnight = moment(day.date, "00:00")
    end = minutes(midnight, window.end)
    cutoff = minutes(midnight, window.visit_end or window.end)
    rest = rest_minutes(req)
    meals = []
    for kind in reversed(window.meals):
        # 同日游直接去枢纽时，晚餐是否可行要等真实接驳倒推完才能确定。
        if window.direct and kind == "dinner":
            continue
        first, last = meal_bounds(day.date, kind, late_breakfast=window.late_breakfast)
        meals.append((minutes(midnight, first), minutes(midnight, last), window.meal_minutes(kind)))

    n = len(order)
    latest = [[-1] * (len(meals) + 1) for _ in range(n + 1)]
    latest[n][0] = end
    for i in range(n, -1, -1):
        row = latest[i]
        if i < n:
            item, limit = order[i], limits[i]
            slots = hours_for(item, day.date)
            close = min(cutoff, limit.end)
            if (day.night_indoor and item.exposure != "室内") or (
                slots is None and not suitable_evening(item, day)
            ):
                close = min(close, 18 * 60)
            if slots is None:
                slots = ((0, 1440, 1440),)
            gap = rest if i + 1 < n else 0
            if hints and i + 1 < n:
                pair = (req.city, req.local_mode, day.date, item.poi_id, order[i + 1].poi_id)
                gap += hints.get(pair, 0)
            for j, following in enumerate(latest[i + 1]):
                finish = min(close, following - gap)
                for opens, closes, admission in slots:
                    start = min(admission, min(finish, closes) - item.visit_duration)
                    if limit.exact:
                        start = min(start, limit.start)
                    if start >= max(opens, limit.start):
                        row[j] = max(row[j], start)
        # 也可以先用餐，再开始这一站。保留两种安排中允许较晚到达的那种。
        for j, (opens, closes, length) in enumerate(meals, 1):
            start = min(row[j - 1], closes) - length
            if start >= opens:
                row[j] = max(row[j], start)
    return latest


def place_day(req, day, window, order, inspector, rules, *, prune=False):
    current = window.start
    # 未指定抵达点的无住宿行程从第一处实际活动开始，不生成虚拟接驳。
    previous = window.origin or (order[0] if order else window.finish)
    events, legs, meals, sights = [], [], [], []
    waits = 0
    pending = set(window.meals)
    midnight = moment(day.date, "00:00")
    limits = [visit_limit(req, required_name(a, rules) or a.name) for a in order]
    deadlines = _latest_arrivals(req, day, window, order, limits) if prune and len(order) > 1 else None

    def check_remaining(i):
        if deadlines is None:
            return
        left = len(pending) - int(window.direct and "dinner" in pending)
        if minutes(midnight, current) > deadlines[i][left]:
            raise ReviewError(
                f"{day.date} 从{order[i].name}起的剩余景点、休息和用餐无法在可用时段内排完，"
                "请调整顺序或更换游览日期。"
            )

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
        if window.direct and stop is window.finish and pending <= {"dinner"}:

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
            if "dinner" in pending:
                # 离开前先为实际接驳留出时间，只保留能完整吃完的晚餐。
                if can_finish_dinner(day.date, current, leave):
                    eat("dinner", len(sights) - 1, at_latest=leave)
                else:
                    pending.remove("dinner")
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

    def bounds(kind):
        return meal_bounds(day.date, kind, late_breakfast=window.late_breakfast)

    def eat(kind, index, *, at_latest=None):
        nonlocal current
        if kind not in pending:
            return
        label, _, amount = MEALS[kind]
        length = window.meal_minutes(kind)
        begins, closes = bounds(kind)
        if at_latest is not None:
            closes = min(closes, at_latest)
        latest = plus(min(closes, window.end), -length)
        if max(current, begins) > latest:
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
            area=previous.name if previous else "自行安排",
            location=previous.location if previous else None,
            stop_index=index,
            estimated_cost=amount,
            allowance=amount,
        )
        meals.append(meal)
        events.append(
            event(
                current,
                plus(current, length),
                f"{label} · 建议在{previous.name}附近用餐"
                if previous
                else f"{label} · 就近自选用餐地点",
                "时间和餐费预留",
            )
        )
        current = plus(current, length)
        pending.remove(kind)

    if order and pending:
        check_remaining(0)
    fixed_first = order and limits[0]
    for kind in MEALS:
        if current < bounds(kind)[0]:
            continue
        if (
            fixed_first
            and fixed_first.exact
            and plus(current, window.meal_minutes(kind)) > plus(midnight, fixed_first.start)
        ):
            continue
        eat(
            kind,
            -1,
            at_latest=plus(midnight, fixed_first.start) if fixed_first and fixed_first.exact else None,
        )
    for i, item in enumerate(order):
        if i:
            wait(plus(current, rest_minutes(req)), "休息")
        check_remaining(i)
        move(item)
        limit = limits[i]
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
            begins, closes = bounds(kind)
            meal_end = plus(max(current, begins), window.meal_minutes(kind))
            latest = min(closes, window.end)
            visit_start = max(opening, current)
            visit_end = plus(visit_start, item.visit_duration)
            fits_while_waiting = meal_end <= visit_start
            meal_due = visit_end > plus(latest, -window.meal_minutes(kind))
            if meal_end <= latest and (fits_while_waiting or (meal_due and not limit.exact)):
                eat(kind, i, at_latest=visit_start if fits_while_waiting else None)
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
    for kind in window.meals:
        if kind not in pending:
            continue
        if kind == "dinner" and window.direct and previous and previous.poi_id != window.finish.poi_id:
            move(window.finish)
            continue
        # 若原地等到饭点再吃会赶不上离开，先走完末段。餐次仍保留全长，不虚构店铺。
        earliest, _ = bounds(kind)
        if sights and window.finish and current < earliest and previous.poi_id != window.finish.poi_id:
            after_meal = plus(earliest, window.meal_minutes(kind))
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
        eat(kind, -1 if previous is window.finish else len(sights) - 1)
    if window.finish and (
        sights or window.direct or window.origin and window.origin.poi_id != window.finish.poi_id
    ):
        move(window.finish)
    if current > window.end:
        raise ReviewError("来不及完成用餐、游览和接驳，请调整离开时间或减少景点")
    used = minutes(window.start, current)
    meal_time = sum(m.minutes for m in meals)
    if window.half and sum(a.visit_duration for a in sights) + sum(l.minutes for l in legs) > 240:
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
        day.weather_note = (f"{weather.source} 日间预报 · {weather.day_weather}"
                            if weather else missing_forecast_note(day.date))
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
            adjusted = meals_for_order(req, day, w, order, plan.constraints)
            if sum(a.visit_duration for a in order) > adjusted.available:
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
                result, local = place_day(
                    req, day, adjusted, order, inspector, plan.constraints, prune=not editing
                )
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
            raise ReviewError(fault)
    plan.days = selected
    return events
