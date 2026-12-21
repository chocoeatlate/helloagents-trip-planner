"""以真实到达时刻和逆推的离站时刻限定本地活动。"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from ..models.schemas import Meal
from .connections import event, plus
from .intercity import DRIVE, JourneyError, minutes, moment, stamp
from .timetable import (
    full_program,
    hours_for,
    needs_verified_hours,
    suitable_evening,
    weather_level,
)
from .travel_needs import matches_required
from .trip_inspector import ReviewError, half_days
from .trip_routes import meters

MEALS = {"breakfast": ("早餐", 30, 15), "lunch": ("午餐", 60, 35), "dinner": ("晚餐", 60, 50)}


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
    before: list
    after: list
    direct: bool = False

    @property
    def capacity(self):
        return max(0, minutes(self.start, self.end))

    @property
    def available(self):
        return self.capacity - sum(MEALS[k][1] for k in self.meals)

    def facts(self):
        return dict(
            日期=self.date,
            起点=self.origin.name if self.origin else "",
            终点=self.finish.name if self.finish else "末站结束",
            用餐=self.meals,
            本地开始=stamp(self.start),
            本地截止=stamp(self.end),
            普通完整日=self.normal,
            游览含市内交通可用分钟=self.available,
            允许景点=self.available >= 90,
        )


def build_windows(req, choice):
    j, out, back, hotel = req.journey, choice.out, choice.back, choice.hotel
    stay = j.stay
    checkin = moment(choice.checkin_day, (stay and stay.checkin) or "14:00")
    checkout = moment(choice.last, (stay and stay.checkout) or "12:00")
    first = out.end.date().isoformat()
    if hotel and out.end.hour < 6 and not (stay and stay.night_desk and choice.checkin_day < first):
        raise JourneyError("凌晨到店需要确认前一晚客房和夜间接待，请填写相应预订或改选白天抵达。")
    windows = []
    for index in range(req.travel_days):
        date = (moment(req.start_date, "00:00") + timedelta(days=index)).date().isoformat()
        half = index + 1 in half_days(req)
        before, after = [], []
        start, end = moment(date, "09:00"), moment(date, "21:00")
        origin = finish = hotel
        if date < first:
            windows.append(Window(date, start, start, None, None, False, False, [], [], []))
            continue
        direct = False
        if date == first:
            start = out.end
            if hotel:
                if start < checkin and stay and stay.early_storage:
                    before.append(
                        event(start, plus(start, 20), "酒店寄存行李", "用户确认可寄存 · 办理时间预留")
                    )
                    start = plus(start, 20)
                    if checkin > end:
                        raise JourneyError("酒店入住时间太晚，请更换酒店或确认夜间接待。")
                    after.append(
                        event(end, plus(end, 25), "回酒店办理入住", "用户确认寄存 · 预留办理时间")
                    )
                else:
                    if start < checkin:
                        before.append(
                            event(
                                start,
                                checkin,
                                "在酒店等候入住 · 行李随身",
                                "用户提供入住时间"
                                if stay and stay.checkin
                                else "暂按14点，须向酒店确认",
                            )
                        )
                        start = checkin
                    before.append(
                        event(
                            start,
                            plus(start, 30),
                            "到店办理入住及安顿行李",
                            "规划预留 · 入住条件以酒店确认为准",
                        )
                    )
                    start = plus(start, 30)
                if out.end.hour < 6:
                    start = max(start, plus(out.end, 480))
                    before.append(
                        event(datetime.fromisoformat(before[-1]["end"]), start, "抵达后休息", "规划预留")
                    )
            else:
                origin = out.point
                finish = None
            start = max(start, moment(date, "08:00"))
        if date == choice.last:
            limit = back.start if back else end
            if hotel:
                # 有寄存时回店领行李。无寄存时退房后随身携带，末站可直达返程枢纽。
                target = moment(date, "09:00")
                if date == first:
                    target = max(target, plus(start, 25))
                leave = min(checkout, limit, target)
                if leave < plus(moment(date, "00:00"), 25):
                    raise JourneyError("退房时间跨越前一天，请改选较晚返程。")
                keep = bool(stay and stay.late_storage and limit > plus(leave, 120))
                before.append(
                    event(
                        plus(leave, -25),
                        leave,
                        "退房并寄存行李" if keep else "退房，行李随身携带",
                        "用户确认可寄存" if keep else "预留25分钟 · 退房截止以酒店为准",
                    )
                )
                if date == first and plus(leave, -25) < start:
                    raise JourneyError("入住休息和退房时间冲突，请改选更晚的返程。")
                start = min(limit, max(leave, moment(date, "08:00")))
                if keep:
                    end = min(end, plus(limit, -20))
                    after.append(
                        event(end, plus(end, 20), "回酒店领取行李", "用户确认可寄存 · 预留20分钟")
                    )
                elif back and back.service["mode"] != DRIVE and limit > plus(start, 120):
                    finish, direct = back.point, True
                elif not back:
                    finish = None
            elif back:
                finish = back.point
                direct = back.service["mode"] != DRIVE
            if direct:
                limit = plus(
                    datetime.fromisoformat(back.service["departure"]), -back.service["advance"] - 10
                )
            end = min(end, limit)
        if half:
            if (
                "下午" in " ".join([req.free_text_input or "", *req.revisions])
                and end.hour >= 15
                and start < moment(date, "13:00")
            ):
                start = max(start, moment(date, "13:00"))
            end = min(end, plus(start, 300))
        end = max(start, end)
        if date == first and out.end.hour >= 22:
            end = start
        normal = date != first and date != choice.last and not half
        meals = []
        for kind, earliest, latest in (
            ("breakfast", "08:00", "09:45"),
            ("lunch", "11:30", "14:30"),
            ("dinner", "17:00", "20:00"),
        ):
            if (
                (not half or kind != "breakfast")
                and start <= moment(date, latest)
                and max(start, moment(date, earliest)) + timedelta(minutes=MEALS[kind][1]) <= end
            ):
                meals.append(kind)
                if half:
                    break
        if half and not meals:
            end = min(end, plus(start, 240))
        windows.append(
            Window(date, start, end, origin, finish, half, normal, meals, before, after, direct)
        )
    return windows


def orders(inspector, day, required, editing, req, rules, window):
    items = day.attractions
    if editing:
        yield tuple(items)
        return
    spread = window.normal and full_program(req, rules)
    minimum = max(
        len(required),
        3 if spread else 1 if window.available >= 180 else 0,
        (rules.min_places or 0) if window.available >= 90 else 0,
    )
    max_size = min(len(items), rules.max_places or len(items))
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

            # 先按地理距离缩小排列集，最终按高德各有向路段排程。
            def estimate(path):
                points = [window.origin, *path]
                if window.finish:
                    points.append(window.finish)
                return sum(meters(a.location, b.location) for a, b in zip(points, points[1:]))

            eligible = [
                p for p in inspector._orders(group) if not spread or suitable_evening(p[-1], day)
            ]
            yield from sorted(eligible, key=estimate)[:6]


def place_day(req, day, window, order, inspector, rules):
    current = window.start
    previous = window.origin
    events, legs, meals, sights = [], [], [], []
    waits = 0
    pending = set(window.meals)
    spread = window.normal and full_program(req, rules)

    def move(stop):
        nonlocal current, previous
        if not previous or previous.poi_id == stop.poi_id:
            previous = stop
            return
        mode = req.transportation
        if mode == "自驾" and (
            (window.direct and stop is window.finish)
            or (
                req.journey.no_stay
                and previous is window.origin
                and hasattr(previous, "kind")
                and not req.journey.parking
            )
        ):
            mode = "混合"
        leg = inspector._leg(req.city, previous, stop, mode, day.date, current.strftime("%H:%M"))
        if not leg:
            raise ReviewError(f"查不到{previous.name}到{stop.name}的可用路线")
        legs.append(leg)
        end = plus(current, leg.minutes)
        events.append(
            event(current, end, f"{previous.name} → {stop.name}", "高德路线估时", leg=leg.model_dump())
        )
        current, previous = end, stop

    def wait(target):
        nonlocal current, waits
        if current < target:
            waits += minutes(current, target)
            events.append(event(current, target, "等候或自由活动", "规划预留"))
            current = target

    def eat(kind, index):
        nonlocal current
        if kind not in pending:
            return
        label, length, amount = MEALS[kind]
        wait(moment(day.date, dict(breakfast="08:00", lunch="11:30", dinner="17:00")[kind]))
        if current > moment(day.date, dict(breakfast="10:30", lunch="14:30", dinner="20:00")[kind]):
            raise ReviewError(label + "过晚，请减少景点或更换顺序")
        meal = Meal(
            name=label,
            type=kind,
            minutes=length,
            start_time=current.strftime("%H:%M"),
            area=previous.name,
            stop_index=index,
            estimated_cost=amount,
            allowance=amount,
        )
        meals.append(meal)
        events.append(
            event(current, plus(current, length), f"{label} · {previous.name}附近", "时间和餐费预留")
        )
        current = plus(current, length)
        pending.remove(kind)

    eat("breakfast", -1)
    if current >= moment(day.date, "11:30"):
        eat("lunch", -1)
    if current >= moment(day.date, "17:00"):
        eat("dinner", -1)
    for i, item in enumerate(order):
        move(item)
        if current >= moment(day.date, "11:30") or plus(current, item.visit_duration) > moment(
            day.date, "14:00"
        ):
            eat("lunch", i)
        if (
            spread
            and i == len(order) - 1
            or current >= moment(day.date, "17:00")
            or plus(current, item.visit_duration) > moment(day.date, "19:30")
        ):
            if "lunch" in pending:
                eat("lunch", i)
            eat("dinner", i)
        slots = hours_for(item, day.date)
        note = "开放时段待向景区确认"
        if slots is None and needs_verified_hours(item):
            raise ReviewError(item.name + "缺少场馆开放时间")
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
                raise ReviewError(item.name + "闭馆或到达时无法完成游览")
            wait(plus(moment(day.date, "00:00"), slot[0]))
            note = "已匹配常规开放时段"
        end = plus(current, item.visit_duration)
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
        events.append(event(current, end, item.name, "高德地点 · 游览时间预留", poi_id=item.poi_id))
        current = end
    if spread and {s.visit_period for s in sights} != {"早上", "下午", "晚上"}:
        raise ReviewError("完整日缺少早、午或晚间活动")
    for kind in window.meals:
        eat(kind, len(sights) - 1)
    if window.finish and (
        sights or window.direct or window.origin and window.origin.poi_id != window.finish.poi_id
    ):
        move(window.finish)
    if current > window.end:
        raise ReviewError("来不及完成用餐、游览和接驳，请改选更晚返程或减少景点")
    used = minutes(window.start, current)
    meal_time = sum(m.minutes for m in meals)
    if window.half and used - meal_time > 240:
        raise ReviewError("半天行程超过四小时活动上限")
    route = [p.name for p in [window.origin, *sights, window.finish] if p]
    description = " → ".join(route) if sights or legs else "交通、酒店手续与休息"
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
        fault = f"第{i + 1}天可用时间与景点数量冲突，请调换日期或减少地点"
        for order in orders(inspector, day, required, editing, req, plan.constraints, w):
            if sum(a.visit_duration for a in order) > w.available:
                continue
            if (
                severity == 2
                and any(a.exposure != "室内" for a in order)
                or severity == 1
                and sum(a.exposure == "户外" for a in order) > 1
            ):
                fault = "天气不适宜，请将户外活动改为室内场馆"
                continue
            try:
                result, local = place_day(req, day, w, order, inspector, plan.constraints)
            except ReviewError as e:
                fault = str(e)
                continue
            selected.append(result)
            after = w.after
            if after and after[0]["title"] == "回酒店办理入住":
                # 提前结束游览时回店即办理，最早仍须等到用户确认的可入住时间。
                available = moment(w.date, req.journey.stay.checkin or "14:00")
                checkin = max(available, moment(w.date, result.end_time))
                after = [event(checkin, plus(checkin, 25), after[0]["title"], after[0]["basis"])]
            events.extend([*w.before, *local, *after])
            break
        else:
            raise ReviewError(fault)
    plan.days = selected
    return events
