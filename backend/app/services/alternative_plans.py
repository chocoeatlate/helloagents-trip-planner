"""当模型反复提出不可行的方案时，用同城地点和坐标重新组装待审初稿。"""
from datetime import date, timedelta
import re

from ..models.schemas import Attraction, DayPlan, Meal, TripPlan
from .amap_service import parse_amap_location
from .timetable import exposure, light_rain, weather_level, full_program
from .travel_needs import matches_required, name_key
from .trip_inspector import half_days
from .trip_routes import meters
from .sight_filter import sight_score


def _visit_minutes(label):
    # 只用于候选排程的参观时长估计，不能据此推断开放时间和门票。
    if re.search("博物|科技馆|美术馆|动物园|海洋馆|主题乐园", label):
        return 120
    if re.search("广场|步行街|商业街|桥$|观景台", label):
        return 45
    return 90


def _meals(half):
    # 保留正常餐费，不用虚低的价格使行程通过预算检查。推荐门店在排程后由高德查询。
    reservations = [("breakfast", "早餐", 15), ("lunch", "午餐", 35), ("dinner", "晚餐", 50)]
    return [Meal(type=t, name=name, estimated_cost=price) for t, name, price in reservations
            if not half or t == "lunch"]


def alternative_plans(request, rules, forecast, catalog, unavailable=None, *, windows=None):
    """依次尝试不同地理中心，优先放置必去景点。每一份仍须走同一套验证流程。"""
    if unavailable is None:
        unavailable = set()
    dates = [(date.fromisoformat(request.start_date) + timedelta(days=i)).isoformat()
             for i in range(request.travel_days)]
    half = half_days(request)
    weather = {w.date: weather_level(w) for w in forecast}
    levels = [weather.get(day, 0) for day in dates]
    drizzle = {w.date for w in forecast if light_rain(w)}
    capacity = [150 if i + 1 in half else 390 for i in range(len(dates))]
    if windows is not None:
        # 仅把真实可用的时段分给备选景点，给接驳和等候留余量。
        capacity = [max(0, w.available - 60) if w.allow_visits and w.available >= 90 else 0 for w in windows]
    points, labels, kinds = {}, {}, {}
    for row in catalog:
        name = row.get("地点")
        pos = parse_amap_location(row.get("坐标"))
        if not name or not pos or name in points or not sight_score(
            {"name": name, "type": row.get("类别")}, area=name.endswith("商圈"),
            shopping="购物" in request.preferences or name in rules.required,
        ):
            continue
        label = name + (row.get("类别") or "")
        if (any(name_key(term) in name_key(label) for term in rules.excluded)
                or re.search("办公|公司企业|住宅|售票|出入口|游客中心|服务中心|管理处|培训|停车", label)):
            continue
        points[name], labels[name] = pos, label
        kinds[name] = exposure(name, row.get("类别") or "")

    required = []
    for term in rules.required:
        matches = [s for s in points if matches_required(term, s)]
        if not matches:
            return
        match = min(matches, key=len)
        if match not in required:
            required.append(match)

    targets = [max(rules.min_places or 1, 3 if i+1 not in half and full_program(request, rules) else 1)
               for i in range(len(dates))]
    if windows is not None:
        targets = [max(rules.min_places or 1, 3 if full_program(request,rules) and
                   (w.normal or capacity[i] >= 390) else 1) if capacity[i] else 0
                   for i,w in enumerate(windows)]
    if len(points) < sum(targets):
        return
    seen = set()
    for anchor in points:
        stops = [[] for _ in dates]
        # 每份备选返回后检查员会更新此集合。保留必去地点，其他地点不反复试同一个错误。
        remaining = [s for s in points if s not in unavailable or s in required]
        if len(remaining) < sum(targets):
            return
        free = capacity.copy()

        def allowed(i, name):
            if windows is not None and not capacity[i]:
                return False
            if rules.max_places and len(stops[i]) >= rules.max_places:
                return False
            if levels[i] >= 2:
                return kinds[name] == "室内"
            if levels[i] and kinds[name] == "户外":
                outside = [other for other in stops[i] if kinds[other] == "户外"]
                return not outside or (dates[i] in drizzle and len(outside) == 1 and
                                       name in required and outside[0] in required)
            return True

        def add(i, name):
            stops[i].append(name)
            free[i] -= _visit_minutes(labels[name])
            remaining.remove(name)

        def distance(i, name):
            return min(meters(points[name], points[s]) for s in (stops[i] or [anchor]))

        for name in required:
            suitable = [i for i in range(len(dates)) if allowed(i, name)]
            if not suitable:
                break
            add(min(suitable, key=lambda i: (len(stops[i]), -free[i], distance(i, name))), name)
        if any(n in remaining for n in required):
            continue

        # 完整日优先为晚上保留适合步行游览的街区或夜间场馆，后续再按实际开放时间验证。
        evening_kind = re.compile("步行街|特色商业街|夜市|老街|历史街区|滨江|不夜城|观景台")
        for i, goal in enumerate(targets):
            if i+1 in half or goal < 3 or any(evening_kind.search(labels[s]) for s in stops[i]):
                continue
            evening = [s for s in remaining if allowed(i, s) and evening_kind.search(labels[s])]
            if evening:
                add(i, min(evening, key=lambda s: distance(i, s)))
        # 先保证每一天都有实质活动，再在有余量时补充顺路景点。
        for must_fill in (True, False):
            for i in sorted(range(len(dates)), key=lambda n: -levels[n]):
                while not must_fill or len(stops[i]) < targets[i]:
                    options = [s for s in remaining if allowed(i, s) and (
                        must_fill or (_visit_minutes(labels[s]) <= free[i] and distance(i, s) <= 3000))]
                    if not options:
                        break
                    chosen = min(options, key=lambda s: (distance(i, s), _visit_minutes(labels[s])))
                    add(i, chosen)
        if any(len(group) < goal for group, goal in zip(stops, targets)):
            continue
        signature = tuple(tuple(sorted(group)) for group in stops)
        if signature in seen:
            continue
        seen.add(signature)
        days = []
        for i, group in enumerate(stops):
            # 0 作为待询价输入，在 TripInspector 内必须经公开票价匹配或独立核价。
            sights = [Attraction(name=s, visit_duration=_visit_minutes(labels[s]),
                                 description="", ticket_price=0) for s in group]
            days.append(DayPlan(date=dates[i], day_index=i, transportation=request.transportation,
                                description="", attractions=sights, meals=_meals(i + 1 in half)))
        yield TripPlan(city=request.city, start_date=dates[0], end_date=dates[-1],
                       days=days, overall_suggestions="")
