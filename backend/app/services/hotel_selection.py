"""在景点顺序确定后，用全程景点分布、每日首尾站和城市中心筛选实际门店。"""

import json
import re
from statistics import median

from ..models.schemas import DayPlan, Hotel, Location, TripPlan, TripRequest
from .amap_service import city_center, nearby_places, parse_amap_location, same_city, search_amap_places
from .trip_routes import meters
from .travel_needs import GROUPS
from .planning_time import interactive_plan


def proximity(point: Location, days: list[DayPlan], center: Location | None) -> tuple[float, str]:
    """直线距离用于门店初筛。真实往返时间、路费仍由路线接口核算。"""
    daily = [[meters(point, a.location) for a in day.attractions] for day in days if day.attractions]
    distances = [distance for day in daily for distance in day]
    ends = [meters(point, a.location) for d in days if d.attractions for a in (d.attractions[0], d.attractions[-1])]
    if not distances:
        if center:
            distance=meters(point,center)
            return 1/(1+distance/3000),f"距高德城市中心点约 {distance/1000:.1f} 公里"
        return 0.0,"按抵离接驳选址"
    close = sum(m <= 3000 for m in distances)
    # 近距离覆盖占主导。使用平滑衰减，避免偏远的单个景区把酒店拉离市区。
    def near(values):
        return sum(1 / (1 + m / 3000) for m in values) / len(values)

    day_coverage = sum(any(m <= 3000 for m in day) for day in daily) / len(daily)
    score = 0.40 * close / len(distances) + 0.16 * day_coverage + 0.10 * near(distances) + 0.08 * near(ends)
    note = f"直线 3 公里内覆盖 {close}/{len(distances)} 个行程景点"
    if center:
        distance = meters(point, center)
        score += 0.26 / (1 + distance / 4000)
        note += f"，距高德城市中心点约 {distance/1000:.1f} 公里"
    return score, note


def _catalog(plan: TripPlan, preference: str, center: Location | None, hubs=()):
    points = [a.location for day in plan.days for a in day.attractions]
    if not points:
        points=list(hubs) or ([center] if center else [])
    if not points:
        raise ValueError("景点周边暂时无法定位")
    middle = Location(longitude=median(p.longitude for p in points), latitude=median(p.latitude for p in points))
    dense = max(points, key=lambda p: proximity(p, plan.days, center)[0])
    anchors = [dense]
    for point in (center, middle):
        if point and all(meters(point, old) > 800 for old in anchors):
            anchors.append(point)

    places = {}
    failed = False
    def collect(rows):
        for row in rows:
            name, kind = row.get("name"), row.get("type") or ""
            if (not row.get("id") or not name or not same_city(row, plan.city) or "住宿服务" not in kind
                    or re.search("停业|暂停|关闭|停车|出入口|前台|接待处|售楼|公厕", name)
                    or not re.search("宾馆酒店|旅馆招待所|酒店|宾馆|民宿|客栈|旅舍|青旅|旅店|公寓", kind + name)):
                continue
            point = parse_amap_location(row.get("location"))
            if not point:
                continue
            score, note = proximity(point, plan.days, center)
            if hubs:
                score+=0.12*sum(1/(1+meters(point,hub)/5000) for hub in hubs)/len(hubs)
            req = plan.original_request
            if req:
                if (req._profile.gentle or "有老人" in req.travelers or "亲子" in req.travelers) and re.search("青旅|青年旅舍|床位|胶囊", name):
                    continue
                if any(re.search(GROUPS[group][1], name) for group in req.travelers):
                    score += 0.09
                if any(t in name+kind for t in req._profile.hotels):
                    score+=0.27
                if req._profile.gentle or "有老人" in req.travelers or "亲子" in req.travelers:
                    first_last = [meters(point, a.location) for d in plan.days if d.attractions for a in (d.attractions[0], d.attractions[-1])]
                    score += 0.20 / (1 + max(first_last,default=0)/1800)
            info = row.get("biz_ext")
            rating = str(info.get("rating") or "") if isinstance(info, dict) else ""
            address = "".join(s for s in (row.get("adname"), row.get("address")) if isinstance(s, str))
            places[row["id"]] = (score, name, kind, point, address, note, rating, row["id"])

    for anchor in anchors:
        try:
            collect(nearby_places(plan.city, anchor, "100100|100200", 4000))
        except ValueError:
            failed = True
            continue
    # 补足指定档次和低价备选，偏远景点周围可能无法取得酒店。
    tags = plan.original_request._profile.hotels if plan.original_request else []
    if preference=="其他":
        preference = tags[0] if tags else "酒店"
    keywords = dict.fromkeys([*tags[:1], preference, "经济型酒店"])
    for keyword in keywords:
        try:
            collect(nearby_places(plan.city, middle, "100000", 7000, keyword))
        except ValueError:
            failed = True
    if len(places) < 5:
        for keyword in [preference, "酒店"]:
            try:
                collect(search_amap_places(keyword, plan.city, extensions="all"))
            except ValueError:
                failed = True
                continue
    if failed and not places:
        from .amap_service import MapUnavailable
        raise MapUnavailable("酒店查询暂时不可用")
    ranked = sorted(places.values(), key=lambda item: -item[0])
    patterns = {
        "豪华酒店": "豪华|五星|度假酒店",
        "舒适型酒店": "四星|三星|舒适|精选|商旅",
        "民宿": "民宿|客栈",
        "经济型酒店": "经济|快捷|连锁",
    }
    def matches(pattern):
        return [row for row in ranked if re.search(pattern, row[1]+row[2])]
    selected = ranked[:5]
    for row in matches(patterns.get(preference, re.escape(preference)))[:3] + matches("经济|快捷|旅舍|青旅")[:3]:
        if row not in selected:
            selected.append(row)
    return selected


def recommend_hotels(plan: TripPlan, request: TripRequest, agent, boundaries=None, *, ask=None) -> list[Hotel]:
    try:
        center = city_center(plan.city)
    except ValueError:
        center = None
    hubs=[Location(**p["location"]) for key in ("arrival_place","departure_place") if (p:=(boundaries or {}).get(key))]
    rows = _catalog(plan, request.accommodation, center,hubs)
    if not rows:
        raise ValueError("景点周边和市区都未找到可定位的住宿，请调整住宿偏好或稍后重试")
    prompt = {
        "城市": plan.city, "日期": [plan.start_date, plan.end_date], "偏好": request.accommodation,
        "其他同行及偏好":request.custom.model_dump(),"优先特征":request._profile.model_dump(),
        "人均预算上限":request.budget_limit,"市内交通":request.local_mode,
        "同行": request.travelers, "补充": request.free_text_input, "追加": request.revisions,
        "每日顺序": [[a.name for a in d.attractions] for d in plan.days],
        "酒店": [{"id": i, "名称": name, "类别": kind, "地址": address, "位置": note}
               for i, (_, name, kind, _, address, note, _, _) in enumerate(rows)],
    }
    if boundaries:
        prompt["抵离地点及时间"] = boundaries
        prompt["住宿人数与间数"] = [request.journey.guests,request.journey.rooms]
    def quote_rooms():
        agent.clear_history()
        raw = agent.run(json.dumps(prompt, ensure_ascii=False), temperature=0.2,
                        response_format={"type": "json_object"}, timeout=9 if interactive_plan() else 60)
        return json.loads(raw[raw.find("{"):raw.rfind("}") + 1])

    # 只重试模型估价，不重复搜索高德酒店和市中心。
    quotes = ask(quote_rooms) if ask else quote_rooms()
    ranked = []
    for i, (score, name, poi_type, point, address, note, rating, uid) in enumerate(rows):
        offer = quotes.get(str(i)) if isinstance(quotes, dict) else None
        if not isinstance(offer, dict):
            continue
        price, kind = offer.get("price"), offer.get("type")
        if type(price) is not int or price <= 0 or kind not in ("经济型酒店", "舒适型酒店", "豪华酒店", "民宿", "青年旅舍"):
            continue
        if kind == "青年旅舍" and (request._profile.gentle or set(request.travelers).intersection({"有老人", "亲子"})):
            continue
        hotel = Hotel(name=name, type=kind, estimated_cost=price, location=point,
                      poi_id=uid, poi_type=poi_type,
                      address=address, distance=note, center=center, rating=rating)
        ranked.append((score + (0.12 if kind == request.accommodation else 0), hotel))
    if not ranked:
        raise ValueError("未获得可用房价，请重新估算候选酒店")
    ranked.sort(key=lambda pair: -pair[0])
    # 不按价格改变地理排序，但保留一间低价门店用于预算约束。
    top = [hotel for _, hotel in ranked[:3]]
    cheapest = min((h for _, h in ranked), key=lambda h: h.estimated_cost)
    if cheapest not in top:
        top.append(cheapest)
    return top
