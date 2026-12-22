"""用本次核对过的地点、常规开放时段和预报筛查候选日期。排定后仍须核对真实路程。"""

from ..models.journey import JourneyError
from ..models.schemas import Attraction
from .connections import minutes, moment
from .schedule_rules import VisitLimit, estimate_visit, required_name, visit_limit
from .timetable import (
    clock,
    hours_for,
    needs_verified_hours,
    published_hours,
    weather_level,
)
from .travel_needs import matches_required, name_key
from .trip_inspector import ReviewError, verified_place


def feasible_time(item, w, weather, limit, index):
    midnight = moment(w.date, "00:00")
    start = max(limit.start, minutes(midnight, w.start))
    end = min(limit.end, minutes(midnight, w.visit_end or w.end))
    slots = hours_for(item, w.date)
    if slots == ():
        return "按常规开放时间当日闭馆"
    if slots is None and needs_verified_hours(item):
        return "未查到可靠开放时间"
    if not w.allow_visits or w.available < min(90, item.visit_duration):
        return "抵离、接驳和休息后没有足够的游览时间"
    if weather_level(weather) == 2 and item.exposure != "室内":
        return (
            f"预报为{weather.day_weather}（{weather.day_temp}℃），仅安排室内活动"
            if weather.day_temp is not None
            else f"预报为{weather.day_weather}，仅安排室内活动"
        )
    if limit.day is not None and limit.day != index + 1:
        return "与指定日期不同"
    if limit.exact and start > limit.start:
        return f"赶不上指定的 {clock(limit.start)}"
    if slots and all(start > c for _, _, c in slots):
        return f"可用时段已过最晚入场时间 {clock(max(c for _, _, c in slots))}"
    if not any(
        max(a, start) <= c
        and max(a, start) + item.visit_duration <= min(end, b)
        and (not limit.exact or max(a, start) == limit.start)
        for a, b, c in slots or [(0, 1440, 1440)]
    ):
        return f"开放时段与可用时间不足以游览 {item.visit_duration} 分钟"
    if item.visit_duration > w.available:
        return f"扣除用餐后不足 {item.visit_duration} 分钟"
    return ""


def alternatives(req, rules, catalog, windows, forecasts, blocked):
    """仅提示有同城地点和时段依据的备选，明确尚未纳入路线。"""
    names = []
    seen = set()
    for row in catalog[:12]:
        label = row["地点"]
        if any(matches_required(n, label) for n in [*rules.required, *rules.excluded, blocked]):
            continue
        try:
            place = verified_place(req.city, label, False)
            item = Attraction(name=label, visit_duration=60, ticket_price=0, description="", **place)
            item.visit_duration, item.duration_basis, item.duration_source = estimate_visit(req, item)
            if item.poi_id in seen or any(
                name_key(k) in name_key(item.official_name + item.poi_type) for k in rules.excluded
            ):
                continue
            for i, w in enumerate(windows):
                if not hours_for(item, w.date) or feasible_time(
                    item, w, forecasts.get(w.date), VisitLimit(), i
                ):
                    continue
                kind = "室内，" if item.exposure == "室内" else ""
                names.append(f"{item.official_name}（{kind}{w.date} 有常规开放时段）")
                seen.add(item.poi_id)
                break
        except (ValueError, TimeoutError, TypeError, KeyError):
            continue
        if len(names) == 2:
            break
    if not names:
        return ""
    return " 可考虑" + "、".join(names) + "。选择后需重新核对路线和费用。"


def include_required(plan):
    """初稿遗漏的必去点也要独立核实，不能只靠重试模型。"""
    for term in plan.constraints.required:
        if not any(
            matches_required(term, n)
            for d in plan.days
            for a in d.attractions
            for n in (a.name, a.official_name)
        ):
            plan.days[0].attractions.append(
                Attraction(name=term, visit_duration=90, ticket_price=0, description="")
            )


def adapt_days(req, plan, windows, catalog, editing):
    forecast = {v.date: v for v in plan.weather_info}
    rules = plan.constraints
    occupied = [[] for _ in windows]
    notes = []
    flexible = []
    for i, day in enumerate(plan.days):
        for item in day.attractions:
            wanted = required_name(item, rules)
            if any(
                name_key(k) in name_key(item.name + item.official_name + item.poi_type)
                for k in rules.excluded
            ):
                if wanted or editing:
                    raise JourneyError(f"{item.name}与排除要求冲突。请核对必去和排除名单。")
                continue
            limit = visit_limit(req, wanted or item.name)
            if limit.duration:
                if editing and item.visit_duration != limit.duration:
                    raise JourneyError(
                        f"{item.name}原要求游览 {limit.duration} 分钟。请先在重新规划中修改此要求。"
                    )
                item.visit_duration = limit.duration
                item.duration_basis, item.duration_source = "按你的要求", None
            else:
                duration, basis, source = estimate_visit(req, item)
                if editing and item.visit_duration != duration:
                    item.duration_basis, item.duration_source = "手动设置", None
                else:
                    item.visit_duration, item.duration_basis, item.duration_source = (
                        duration,
                        basis,
                        source,
                    )
            if limit.day is not None or limit.duration or limit.start or limit.end < 1440 or limit.exact:
                if not wanted and item.name not in rules.required:
                    rules.required.append(item.name)
                wanted = wanted or item.name
            reasons = [
                feasible_time(item, w, forecast.get(w.date), limit, n) for n, w in enumerate(windows)
            ]
            if not reasons[i]:
                occupied[i].append(item)
                continue
            if editing:
                raise JourneyError(f"{day.date} {item.name}{reasons[i]}。请调整时长、顺序或重新规划。")
            dates = [n for n, why in enumerate(reasons) if not why]
            if dates:
                flexible.append((i, item, dates, reasons[i], wanted))
            elif wanted:
                other = [
                    w.date
                    for n, w in enumerate(windows)
                    if not feasible_time(item, w, forecast.get(w.date), VisitLimit(), n)
                ]
                advice = (
                    "可考虑 " + "、".join(other[:3]) + "，请先确认调整指定日期或时段。"
                    if other
                    else "请调整日期或明确修改必去要求后再规划。"
                )
                if all(why == "按常规开放时间当日闭馆" for why in reasons):
                    reason = "旅行期间按常规开放时间均闭馆"
                else:
                    reason = (
                        "；".join(
                            f"{w.date} {why}"
                            for w, why in zip(windows, reasons)
                            if why != "与指定日期不同"
                        )[:190]
                        or "指定日期不在旅行期间"
                    )
                if len(windows) == 1 and not windows[0].allow_visits:
                    advice += " 抵达较晚请优先休息，离开前要预留接驳时间。"
                raise JourneyError(
                    f"{item.name}：{reason}。{advice}"
                    + alternatives(req, rules, catalog, windows, forecast, wanted)
                )
            else:
                notes.append(f"{day.date} {item.name}{reasons[i]}，未安排该可选景点。")
    for old, item, dates, why, wanted in sorted(flexible, key=lambda x: not x[4]):
        target = min(dates, key=lambda n: (len(occupied[n]), abs(n - old)))
        if not occupied[old]:
            # 目标日已有可挪动的景点时优先交换，避免腾空整天。
            for other in occupied[target][:]:
                if required_name(other, rules):
                    continue
                if not feasible_time(
                    other, windows[old], forecast.get(windows[old].date), VisitLimit(), old
                ):
                    occupied[target].remove(other)
                    occupied[old].append(other)
                    break
        occupied[target].append(item)
        notes.append(f"{windows[old].date} {item.name}{why}，改到 {windows[target].date}。")
    for day, items in zip(plan.days, occupied):
        day.attractions = items
        for item in items:
            hours = published_hours(item, day.date)
            if hours:
                item.weekly_hours, item.hours_source = hours
    return notes


def explain(req, plan, choice, windows, events):
    notes = []
    for e in events:
        if e["title"].startswith("等待开放"):
            notes.append(f"{e['title'][7:]}，等到 {e['end'][11:]} 再入场。")
    if any(e["title"] == "休息" for e in events):
        label = "特种兵" if req.pace == "充实" else req.pace
        notes.append(f"按{label}节奏在景点间安排休息，具体时间见下方。")
    if choice.start.hour >= 18 and not plan.days[0].attractions:
        notes.append("抵达较晚，首日留给安顿、用餐和休息。")
    if not plan.days[-1].attractions and len(plan.days) > 1:
        notes.append("离开日未排景点，为回酒店和离开前的安排留出时间。")
    for d in plan.days:
        w = next((w for w in plan.weather_info if w.date == d.date), None)
        if weather_level(w) == 2 and d.attractions:
            notes.append(f"{d.date} 预报为{w.day_weather}，当天只安排室内景点。")
    if not notes and not plan.adjustments:
        if plan.days[0].attractions:
            notes.append(f"首站为{plan.days[0].attractions[0].name}，游览在离开前的预留时段之前结束。")
        else:
            notes.append("扣除离开前的预留时间后，可用时段较短，未安排景点。")
    return list(dict.fromkeys([*notes, *plan.adjustments]))[:8]


def public_reason(exc):
    """只向用户传递程序核对过的原因，不转发复核模型原文或外部异常。"""
    if isinstance(exc, JourneyError):
        return str(exc)
    if isinstance(exc, ReviewError):
        text = str(exc)
        if any(
            k in text
            for k in (
                "超过人均上限",
                "请提前",
                "请调整",
                "请核对",
                "请减少",
                "请缩短",
                "请改选",
                "请更换",
                "请先",
                "请确认",
                "请推迟",
                "请在",
                "请调换",
                "请检查",
                "请改用",
                "请重新",
            )
        ):
            return text
        if "查不到" in text and "路线" in text:
            return text + "。请修改市内交通方式，或稍后重试。"
        if "天气" in text:
            return text + "。建议改选室内场馆或其他日期。"
        if "缺少指定景点" in text or "要求避开" in text:
            return text + "。请保留原要求或在重新规划中明确修改。"
    return "暂时无法确定具体原因。请重试，或调整可用时段、必去景点和住宿条件后再规划。"
