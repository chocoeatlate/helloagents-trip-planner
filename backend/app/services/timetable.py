"""以分钟排程。开放信息取高德周营业时间，未提供的数据不推测。"""
import re
from datetime import date
from functools import lru_cache

from ..models.schemas import DayPlan

FULL_DAY = 12 * 60  # 09:00–21:00，含三餐和酒店往返
HALF_VISIT = 4 * 60  # 游览、交通和等候
HALF_DAY = HALF_VISIT + 60

MEAL_MINUTES = {"breakfast": 30, "lunch": 60, "dinner": 60, "snack": 15}
WEEK = "一二三四五六日"
WHEN = r"(\d{1,2}):([0-5]\d)"
WEEKDAYS = re.compile(r"周([一二三四五六日])(?:\s*[-至~]\s*周?([一二三四五六日]))?")
SEASON = re.compile(r"(\d{1,2})月(?:(\d{1,2})日)?\s*[-至~]\s*(\d{1,2})月(?:(\d{1,2})日)?")
CLOSED = re.compile("不开[放门]|闭馆|闭园|关闭|休息|不营业|停业|暂停开放")
ENTRY = re.compile(r"(?:最晚(?:进入|入[场馆园])|停止(?:入[场馆园]|检票))\s*[: ]?\s*" + WHEN
                   + "|" + WHEN + r"\s*停止(?:入[场馆园]|检票)(?!\s*:?\s*\d)")


def clock(minutes):
    return f"{minutes // 60:02}:{minutes % 60:02}"


def _between(value, start, end):
    return start <= value <= end if start <= end else value >= start or value <= end


@lru_cache(maxsize=2048)
def windows(raw: str, when: str):
    """返回当天可用时段（含最晚进场），空元组为按常规周历闭馆，None 表示资料不足。"""
    d = date.fromisoformat(when)
    text = re.sub("[–—－〜～]", "-", raw.replace("星期", "周").replace("周天", "周日").replace("：", ":"))
    if not text:
        return None
    periods = []
    listed, matched = set(), False
    clauses = re.split(r"[;；\n]|[，,](?=(?:旺季|淡季|\d{1,2}月\d+日|周[一二三四五六日]\s*(?:全天)?(?:闭|关|不|休)))", text)
    for clause in clauses:
        if not clause or re.match(r"\s*(节假日|法定|元旦|春节|国庆|清明|端午|中秋|劳动节)", clause):
            continue
        seasons = SEASON.findall(clause)
        if seasons and not any(_between(d.month*100+d.day, int(m)*100+int(a or 1), int(n)*100+int(b or 31))
                               for m, a, n, b in seasons):
            continue
        days = {i for start, end in WEEKDAYS.findall(clause) for i in range(7)
                if _between(i, WEEK.index(start), WEEK.index(end or start))}
        times = re.findall(WHEN + r"\s*[-至~]\s*" + WHEN, clause)
        if days and times:
            listed.update(days)
        if days and d.weekday() not in days:
            continue
        if not times and CLOSED.search(clause):
            return ()
        if "24小时" in clause or "全天开放" in clause:
            periods.append((0, 1440, 1440))
        entry = ENTRY.search(clause)
        cutoff = 1440
        if entry:
            h, m = [int(v) for v in entry.groups() if v is not None]
            cutoff = h*60 + m
        for h, m, eh, em in times:
            start, end = int(h)*60+int(m), int(eh)*60+int(em)
            if start >= 1440 or end > 1440:
                continue
            matched = True
            if end < start:
                periods.extend([(0, end, end), (start, 1440, 1440)])
            elif end > start:
                periods.append((start, end, min(cutoff, end)))
    if periods:
        return tuple(sorted(set(periods)))
    if not matched and listed and d.weekday() not in listed:
        return ()
    return None


def exposure(name, kind):
    if re.search("动物园|植物园|公园|户外|步行街|广场$|海滩|海滨|古街|古城|长城|外滩|山$|湖$|园林|湿地|峡谷|滑雪|登山|漂流|栈道", name):
        return "户外"
    if re.search("博物馆|展览馆|纪念馆|图书馆|美术馆|科技馆|商场|购物中心|艺术馆|海洋馆|室内|博物院", name + kind):
        return "室内"
    if re.search("风景名胜|自然地名|道路名|公园广场|商业街|商圈", name + kind):
        return "户外"
    return "未知"


def weather_level(w):
    if not w:
        return 0
    if re.search("雷|暴|大雨|强阵雨|冰雹|大雪|冻雨|台风|沙尘", w.day_weather) or (w.day_temp is not None and w.day_temp >= 38):
        return 2
    if re.search("雨|雪|霾|雾", w.day_weather) or (w.day_temp is not None and w.day_temp >= 35):
        return 1
    return 0


def light_rain(w):
    """仅限普通小雨，雷暴、大雨及其他高风险情形仍用室内限制。"""
    return bool(w and weather_level(w) == 1 and w.day_weather.strip() in {"小雨", "毛毛雨", "零星小雨", "阵雨"})


def published_hours(item, when):
    """仅给精确匹配的场馆补充有政府或馆方出处的日场时间。"""
    if item.poi_id == "B0GKOS77AU" and item.official_name == "上海四行仓库抗战纪念馆":
        return ("周二至周日 09:00-16:30 最晚入场 16:00；周一闭馆（法定假日除外）",
                "https://whlyj.sh.gov.cn/gqfc/20260506/5fab99c9b7364ab8839d4288fa5db12f.html")
    if item.official_name == "上海博物馆(人民广场馆)" and "2026-07-09" <= when <= "2027-11-14":
        return ("周二至周日 09:00-17:00 最晚入场 15:00；周一闭馆（法定假日除外）",
                "https://www.shanghaimuseum.net/mu/frontend/pg/service/visit-west?scrollTarget=.open-title")
    return None


def hours_for(item, day):
    official = published_hours(item, day)
    return windows(official[0] if official else item.weekly_hours, day)


def needs_verified_hours(item):
    return bool(re.search("博物馆|博物院|纪念馆|美术馆|展览馆|科技馆|图书馆|艺术馆|海洋馆|天文馆|档案馆|历史馆",
                          item.official_name + item.poi_type))


def full_program(request, rules):
    """明确限量或要求提早结束时，尊重用户约束，不用额外景点填时间。"""
    if rules.max_places and rules.max_places < 3:
        return False
    for line in reversed([request.free_text_input or "", *request.revisions]):
        if re.search(r"晚上(?:也要|也安排|想去)|恢复夜游", line):
            return True
        if re.search(r"(?:晚上|夜间|晚饭后)(?:不|休息|回酒店|留空|自由)|不(?:要|安排)?夜游|只玩白天|只去一个", line):
            return False
    return True


def suitable_evening(item, day):
    """有营业时间时还要校验实际入场和离场。没有时只接受公共街区等可辨认的夜游地点。"""
    if day.night_indoor and item.exposure != "室内":
        return False
    slots = hours_for(item, day.date)
    if slots is not None:
        return any(max(18*60, a) <= cutoff and max(18*60, a) + item.visit_duration <= b
                   for a, b, cutoff in slots)
    return bool(re.search("步行街|商业街|历史街区|老街|商圈|夜市|外滩|滨江步道|城市广场|不夜城",
                          item.name + item.poi_type))


def schedule(day: DayPlan, order, route, *, precise=False):
    """route(left, right, departure) 返回真实路段。餐饮不产生停靠点或虚构路段。"""
    start = now = int(day.start_time[:2])*60 + int(day.start_time[3:])
    waits = 0
    issues, legs, sights, meals = [], [], [], []
    previous = day.hotel
    last = len(order) - 1
    half = day.available_minutes == HALF_DAY
    spread = not half and len(order) >= 3 and day.require_periods
    # 完整日的末站留给晚餐后的夜游。按游览时长选择午餐分界，午后至少留一站。
    before_dinner = order[:-1] if spread else order
    midday = 0
    if len(before_dinner) > 1:
        midday = min(range(len(before_dinner) - 1), key=lambda i: abs(
            sum(a.visit_duration for a in before_dinner[:i+1]) + 15*i - 135))
    lunch_first = half and start >= 13*60 and any(m.type == "lunch" for m in day.meals)
    if half:
        midday = last

    def eat(kind, index):
        nonlocal now, waits
        for m in day.meals:
            if m.type == kind:
                # 早到留作自由时间，随同等候开门计入整天上限。下午半天需预留返程。
                earliest = {"lunch": 11*60+30, "dinner": 16*60+30 if half else 17*60}
                gap = max(0, earliest.get(kind, 0) - now)
                now += gap
                waits += gap
                minutes = MEAL_MINUTES[kind]
                meals.append(m.model_copy(update=dict(minutes=minutes, start_time=clock(now), stop_index=index)))
                now += minutes

    def move(a, b):
        nonlocal now
        leg = route(a, b, clock(now) if precise and now < 1440 else "")
        if leg is None:
            return False
        legs.append(leg)
        now += leg.minutes
        return True

    for i, item in enumerate(order):
        if previous and not move(previous, item):
            return None
        if i == 0:
            eat("breakfast", 0)
            if lunch_first:
                eat("lunch", 0)
        if spread and i == last:
            eat("dinner", i)
            if not suitable_evening(item, day):
                issues.append(item.name + "不适合晚间游览，请换成当晚开放的当地特色地点")
        windows_today = hours_for(item, day.date)
        note = "开放时间未核实，请出发前确认"
        if windows_today is not None:
            slot = next(((max(now, a), b, c) for a, b, c in windows_today
                         if max(now, a) <= c and max(now, a)+item.visit_duration <= b), None)
            if slot is None:
                note = "常规闭馆日" if not windows_today else "预计时段不在开放或入场时间内"
                issues.append(item.name + note)
            else:
                arrival, close, cutoff = slot
                waits += arrival - now
                now = arrival
                note = "预计闭馆 " + clock(close) if close < 1440 else "常规时段覆盖本次游览"
                if cutoff < close:
                    note += " · 最晚入场 " + clock(cutoff)
        period = "早上" if now < 12*60 else "下午" if now < 18*60 else "晚上"
        sights.append(item.model_copy(update=dict(visit_period=period, visit_start=clock(now), visit_end=clock(now+item.visit_duration),
                                                  hours_note=note)))
        now += item.visit_duration
        previous = item
        if i == midday and not lunch_first:
            eat("lunch", i)
        if i == max(midday, last-1):
            eat("snack", i)
    if not spread:
        eat("dinner", last)
    if day.require_periods and {a.visit_period for a in sights} != {"早上", "下午", "晚上"}:
        issues.append("全天须在早上、下午和晚上各安排实际游览，不能只留用餐或等候时间")
    if day.hotel and not move(previous, day.hotel):
        return None
    stops = [day.hotel, *sights, day.hotel] if day.hotel else sights
    return day.model_copy(update=dict(
        attractions=sights, meals=meals, legs=legs, wait_minutes=waits, meal_minutes=sum(m.minutes for m in meals),
        used_minutes=now-start, timing_issues=issues, end_time=clock(now),
        description=" → ".join(item.name for item in stops),
    ))
