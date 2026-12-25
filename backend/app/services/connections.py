"""用高德核对用户指定的目的地端点，计算市内接驳与可用时间。"""

import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from ..models.journey import HubSelection, JourneyError, ServiceUnavailable
from ..models.schemas import Hotel, Location
from .amap_service import (
    MapUnavailable,
    parse_amap_location,
    same_city,
    search_amap_places,
)
from .trip_routes import for_party, travel_leg, units


def now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None, second=0, microsecond=0)


def stamp(value):
    return value.isoformat(timespec="minutes")


def moment(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}")


def minutes(start, end):
    return int((end - start).total_seconds() // 60)


def plus(t, n):
    return t + timedelta(minutes=n)


def event(start, end, title, basis, **details):
    return dict(start=stamp(start), end=stamp(end), title=title, basis=basis, **details)


@dataclass(frozen=True)
class Point:
    name: str
    location: Location
    poi_id: str
    kind: str
    address: str
    category: str = "其他地点"

    def facts(self):
        data = asdict(self)
        data["location"] = self.location.model_dump()
        return data


def normal(text):
    return re.sub(r"[\s()（）·,，。-]", "", unicodedata.normalize("NFKC", text)).strip()


def hub_query(text):
    text = normal(text)
    text = re.sub(r"^(?:我(?:们)?(?:会|要|将)?|从(?!化)|到达|抵达|到|在|离开|前往)+", "", text)
    text = re.sub(r"(?:下车|出发|上车|到达|抵达|落地|起飞|出站|进站|乘车|离开)$", "", text)
    text = re.sub(r"(?:航站楼)?[Tt](\d+)(?:号?航站楼)?$", r"\1号航站楼", text)
    text = re.sub(
        r"([一二三四五六七八九])号?航站楼$",
        lambda m: str("一二三四五六七八九".index(m[1]) + 1) + "号航站楼",
        text,
    )
    text = re.sub(r"(?<=\d)航站楼$", "号航站楼", text)
    return (
        re.sub(r"(?:火车|高铁|动车|铁路)站$", "站", text)
        if not re.fullmatch("(火车|高铁|动车|铁路)站", text)
        else text
    )


def hub_type(row):
    label = row["name"]
    codes = set(str(row.get("typecode", "")).split("|"))
    if re.search(
        "地铁站|公交站|停车|换乘通道|售票|进站口|出站口|入口|出口|上客点|下客点|到达层|出发层|货运|营业厅|候车室",
        label,
    ):
        return None
    if "150200" in codes:
        return "火车站"
    if codes & {"150100", "150104"}:
        return "机场"
    if "150400" in codes:
        return "长途汽车站"
    if "150301" in codes or ("150300" in codes and re.search("客运|渡口|轮渡|邮轮|客轮", label)):
        return "客运码头"
    return None


def hub_key(text, city, category):
    result = hub_query(text).replace("国际机场", "机场")
    if category == "机场":
        result = re.sub(r"机场(?=\d+号航站楼$)", "", result)
    if category == "火车站":
        result = result.removesuffix("站")
    return result.removeprefix(city) if result != city else result


def locate(city, name, purpose, selected=""):
    city = city.removesuffix("市")
    raw = name.strip()
    hotel = purpose == "酒店"
    query = raw if hotel else hub_query(raw)
    if not query:
        raise JourneyError(f"请补充{purpose}的名称或区域。")
    if not hotel and re.search("地铁站|公交站|停车场|出站口|进站口", query):
        raise JourneyError(
            f"{purpose}请填写火车站、机场、客运码头或长途汽车站，暂不支持站内出入口和市内公交站。"
        )
    wanted_type = (
        None
        if hotel
        else (
            "机场"
            if re.search("机场|航站楼", query)
            else "火车站"
            if re.search("高铁站|火车站|铁路站|动车站", raw)
            else None
        )
    )
    exact = {}
    possible = {}
    generic = re.fullmatch(
        "(?:火车站|车站|高铁站|机场|汽车站|客运站|码头|站|火车|高铁|动车站)", query.removeprefix(city)
    ) is not None and query not in (city + "站", city + "机场")
    # 始终用高德返回的同城 POI 校验。只用词形和别名找匹配，不推断坐标。
    searches = [query]
    if not hotel and not selected:
        if raw != query:
            searches.append(raw)
        if not re.search("站|机场|航站楼|码头|渡口|酒店", query):
            searches.extend([query + "站", query + "机场"])
        elif query.endswith("号航站楼") and "机场" not in query:
            searches.append(re.sub(r"(\d+号航站楼)$", r"机场\1", query))
    for word in dict.fromkeys(searches):
        for row in search_amap_places(word, city, extensions="all"):
            label = row.get("name")
            point = parse_amap_location(row.get("location"))
            if not (
                label and isinstance(label, str) and point and row.get("id") and same_city(row, city)
            ):
                continue
            if re.search("停业|暂停|关闭|在建|施工中|建设中", label):
                continue
            kind = row.get("type") or ""
            category = "酒店" if hotel else hub_type(row)
            if not category or (wanted_type and wanted_type != category):
                continue
            if hotel and ("住宿服务" not in kind or re.search("停车场|入口|接待处", label)):
                continue
            obj = Point(
                label,
                point,
                row["id"],
                kind,
                row["address"] if isinstance(row.get("address"), str) else "",
                category,
            )
            if selected:
                if obj.poi_id == selected and normal(label) == normal(raw):
                    return obj
                continue
            if hotel:
                if normal(raw).removeprefix(city) == normal(label).removeprefix(city):
                    exact[obj.poi_id] = obj
                continue
            key = hub_key(query, city, category)
            official = hub_key(label, city, category)
            alias = row.get("alias")
            aliases = re.split(r"[;|,，、]", alias) if isinstance(alias, str) else []
            forms = {official, *(hub_key(t, city, category) for t in aliases if t)}
            explicit = bool(re.search("站$|机场$|航站楼$|码头$|渡口$|港$", query))
            if key and key in forms and explicit and not generic:
                exact[obj.poi_id] = obj
            elif generic or (len(key) >= 2 and any(key in form for form in forms)):
                possible[obj.poi_id] = obj
        if exact or hotel:
            break
    if selected:
        raise JourneyError(f"高德未能重新确认所选{purpose}，请清空该项后重新选择。")
    if len(exact) == 1:
        return next(iter(exact.values()))
    if hotel:
        raise JourneyError("暂时无法重新确认推荐酒店，请重新规划。")
    candidates = exact or possible
    if candidates:
        raise HubSelection(
            purpose,
            raw,
            [
                dict(id=p.poi_id, name=p.name, category=p.category, address=p.address)
                for p in list(candidates.values())[:8]
            ],
        )
    raise JourneyError(
        f"暂未在{city}核实{purpose}“{raw}”。请检查城市，补充站名、机场或航站楼信息后重试。"
    )


def latest_departure(query, deadline, first):
    """按查询到的路线时长倒推出发时刻，保留最晚一条能按时抵达的实际路线。"""
    best = None
    candidate = plus(deadline, -first[1].minutes) if first else deadline
    seen = set()
    for _ in range(6):
        if candidate in seen:
            break
        seen.add(candidate)
        leg = query(candidate)
        if leg is None:
            # 截止时刻可能已无班次，继续向前查，而不假定还能乘坐。
            candidate = plus(candidate, -30)
            continue
        arrives = plus(candidate, leg.minutes)
        if arrives <= deadline:
            if best is None or candidate > best[0]:
                best = candidate, leg
            if arrives == deadline:
                break
        candidate = plus(deadline, -leg.minutes)
    return best or first


def transfer(city, left, right, time, mode, backwards=False, people=1, taxi_wait=8):
    def query(at):
        try:
            return for_party(
                travel_leg(city, left, right, mode, at.date().isoformat(), at.strftime("%H:%M")),
                people,
                taxi_wait,
            )
        except MapUnavailable:
            raise ServiceUnavailable("高德接驳查询暂时不可用，请稍后重试。") from None
        except ValueError:
            return None

    if backwards:
        result = latest_departure(query, time, None)
        if not result:
            raise JourneyError(
                f"查不到能按时抵达的{left.name}至{right.name}{mode}路线，请调整时刻或市内交通方式。"
            )
        start, leg = result
    else:
        start, leg = time, query(time)
        if not leg:
            raise JourneyError(
                f"查不到{left.name}到{right.name}的{mode}接驳，请核对地点或更换市内交通方式。"
            )
    end = plus(start, leg.minutes)
    return (
        start,
        end,
        leg,
        event(start, end, f"{left.name} → {right.name}", "高德路线估时", leg=leg.model_dump()),
    )


@dataclass
class Choice:
    hotel: Hotel | None
    start: datetime  # 到店或离开抵达点
    end: datetime  # 过夜行程最晚离店时间，同日游为抵离截止时间
    deadline: datetime  # 已扣除进站等缓冲的离开地点截止时间
    before: list
    after: list
    checkin_day: str
    last: str
    nights: int
    score: float
    entry: Point | None
    exit: Point | None
    direct: bool


# 按枢纽类型估算出站及进站到发车或起飞的用时。各运营方的截止时间以公告为准。
HUB_BUFFERS = {
    "火车站": (15, 35, "出站", "进站、安检及候车"),
    "机场": (40, 120, "出站及取行李", "值机、托运、安检及候机"),
    "长途汽车站": (10, 30, "出站", "进站及候车"),
    "客运码头": (20, 60, "下船及出港", "安检及候船"),
}


# 已知大型铁路站的站内步行路程通常更长。机场未明确国内航班时采用通用估算。
_LARGE_RAIL_STATIONS = {
    "北京南站",
    "北京西站",
    "上海虹桥站",
    "广州南站",
    "深圳北站",
    "杭州东站",
    "南京南站",
    "郑州东站",
    "西安北站",
    "成都东站",
    "武汉站",
    "重庆北站",
    "重庆西站",
}


def hub_estimate(hub, req):
    exit_minutes, entry_minutes, exit_label, entry_label = HUB_BUFFERS[hub.category]
    if hub.category == "火车站" and hub.name in _LARGE_RAIL_STATIONS:
        exit_minutes, entry_minutes = 20, 45
    elif hub.category == "机场":
        note = "。".join([req.free_text_input or "", *req.revisions])
        if re.search("国内(?:航班|出发|客运)", note) and not re.search("国际|出境|港澳台", note):
            entry_minutes = 90
    return exit_minutes, entry_minutes, exit_label, entry_label


class LocalAccess:
    def __init__(self, req):
        self.req = req
        j = req.journey
        self.arrival, self.departure = j.bounds(req.start_date, req.end_date)
        self.locate = lru_cache(maxsize=16)(locate)
        self.entry = (
            self.locate(req.city, j.arrival_place, "抵达枢纽", *([j.arrival_id] if j.arrival_id else []))
            if j.arrival_place
            else None
        )
        self.exit = None
        if j.departure_place:
            if j.departure_place == j.arrival_place and j.departure_id == j.arrival_id:
                self.exit = self.entry
            else:
                self.exit = self.locate(
                    req.city, j.departure_place, "离开枢纽", *([j.departure_id] if j.departure_id else [])
                )
        self.before = []
        self.after = []
        self.ready = self.arrival
        self.deadline = self.departure
        if self.entry:
            duration, _, title, _ = hub_estimate(self.entry, req)
            self.ready = plus(self.arrival, duration)
            self.before.append(event(self.arrival, self.ready, title, "规划估算"))
        if self.exit:
            _, duration, _, title = hub_estimate(self.exit, req)
            self.deadline = plus(self.departure, -duration)
            self.after.append(event(self.deadline, self.departure, title, "规划估算"))
        if self.ready >= self.deadline:
            raise JourneyError(
                f"抵离间隔只有 {minutes(self.arrival, self.departure)} 分钟，出站与进站或值机预计至少需 {minutes(self.arrival, self.ready) + minutes(self.deadline, self.departure)} 分钟，尚未计入路程。请提前抵达或推迟离开。"
            )

    def facts(self):
        return dict(
            arrival=stamp(self.arrival),
            departure=stamp(self.departure),
            arrival_place=self.entry.facts() if self.entry else None,
            departure_place=self.exit.facts() if self.exit else None,
            deadline=stamp(self.deadline),
            sightseeing_until=stamp(self.deadline),
        )

    def preview(self):
        # 首轮只使用已核实的枢纽和时间边界，酒店位置及接驳待选店后核算。
        return Choice(
            None,
            self.ready,
            self.deadline,
            self.deadline,
            self.before,
            self.after,
            self.ready.date().isoformat(),
            self.deadline.date().isoformat(),
            0,
            0,
            self.entry,
            self.exit,
            bool(self.exit and self.req.journey.no_stay),
        )

    def option(self, hotel, rank):
        req = self.req
        j = req.journey
        start, end = self.ready, self.deadline
        before, after = self.before.copy(), self.after.copy()
        cost = 0.0
        burden = 0
        direct = bool(self.exit and not hotel)
        if hotel and self.entry and self.entry.poi_id != hotel.poi_id:
            _, start, leg, route = transfer(
                req.city,
                self.entry,
                hotel,
                start,
                req.local_mode,
                people=j.people,
                taxi_wait=req._profile.taxi_wait,
            )
            before.append(route)
            if leg.cost is not None:
                cost += leg.cost * units(leg.mode, j.people)
            burden += leg.minutes
        if hotel and self.exit and self.exit.poi_id != hotel.poi_id:
            # 末日按进站截止时间倒推酒店出发时刻，最后一个景点必须在此之前回店。
            end, _, leg, route = transfer(
                req.city,
                hotel,
                self.exit,
                end,
                req.local_mode,
                True,
                people=j.people,
                taxi_wait=req._profile.taxi_wait,
            )
            after.insert(0, route)
            if leg.cost is not None:
                cost += leg.cost * units(leg.mode, j.people)
            burden += leg.minutes
        if start >= end:
            raise JourneyError("市内接驳已占满停留时间，请调整地点、交通方式或抵离时刻。")
        first, last = start.date(), end.date()
        nights = 0
        access_cost = cost
        if hotel:
            nights = (last - first).days
            if nights < 1:
                raise JourneyError("没有可用的住宿晚数，请核对抵离时间及住宿条件。")
            if hotel.estimated_cost is not None:
                cost += hotel.estimated_cost * j.rooms * nights
        if req.budget_limit and round(cost, 2) > req.budget_limit * j.people:
            breakdown = f"已知接驳约 ¥{access_cost:g}" if access_cost else ""
            if hotel and hotel.estimated_cost is not None:
                breakdown = f"住宿 {j.rooms} 间 × {nights} 晚约 ¥{cost - access_cost:g}" + (
                    f"，{breakdown}" if breakdown else ""
                )
            raise JourneyError(
                f"{breakdown}，人均约 ¥{cost / j.people:.2f}，已超过人均预算 ¥{req.budget_limit}。"
                "请调整住宿、交通方式或预算后再规划。"
            )
        return Choice(
            hotel,
            start,
            end,
            self.deadline,
            before,
            after,
            first.isoformat(),
            last.isoformat(),
            nights,
            rank * 60 + burden,
            self.entry,
            self.exit,
            direct,
        )

    def ordered_choices(self, hotels):
        """接驳用时非负，未查酒店的最低分为序号×60。已确定名次即可排程。"""
        errors = []
        choices = []
        found = False
        for rank, hotel in enumerate(hotels):
            while choices and choices[0].score <= rank * 60:
                yield choices.pop(0)
            try:
                choices.append(self.option(hotel, rank))
                found = True
                choices.sort(key=lambda item: item.score)
            except ServiceUnavailable:
                raise
            except JourneyError as exc:
                errors.append(str(exc))
        if not found:
            raise JourneyError(" ".join(dict.fromkeys(errors))[:420] or "没有可行的酒店与接驳组合。")
        yield from choices

    def choose(self, hotels):
        return list(self.ordered_choices(hotels))
