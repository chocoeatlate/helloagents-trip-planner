"""用高德核对用户指定的目的地端点，计算市内接驳与可用时间。"""

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from ..models.journey import JourneyError
from ..models.schemas import Hotel, Location
from .amap_service import parse_amap_location, same_city, search_amap_places
from .trip_routes import travel_leg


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
    return re.sub(r"[\s()（）·-]", "", text)


def locate(city, name, purpose):
    city = city.removesuffix("市")
    if not name.strip():
        raise JourneyError("缺少" + purpose + "名称。")
    if purpose != "酒店":
        name = re.sub(r"[Tt](\d+)(?:航站楼)?$", r"\1号航站楼", name.strip())
    rows = search_amap_places(name, city, extensions="all")
    matches = {}
    for row in rows:
        pos = parse_amap_location(row.get("location"))
        label, kind = row.get("name"), row.get("type") or ""
        if not (pos and same_city(row, city) and row.get("id") and isinstance(label, str)):
            continue
        if re.search("停业|暂停|关闭|在建|施工中|建设中", label):
            continue
        codes = str(row.get("typecode", "")).split("|")
        category = (
            "火车站"
            if "150200" in codes
            else "机场"
            if {"150100", "150104"}.intersection(codes)
            else "其他地点"
        )
        if purpose == "酒店" and ("住宿服务" not in kind or re.search("停车场|入口|接待处", label)):
            continue
        wanted, official = normal(name), normal(label)
        if category == "火车站":
            wanted, official = wanted.removesuffix("站"), official.removesuffix("站")
        if category == "机场":
            wanted, official = [
                v.replace("国际机场", "机场").removeprefix(city) for v in (wanted, official)
            ]
        if wanted != official and city + wanted != official and wanted != city + official:
            continue
        matches[row["id"]] = Point(
            label,
            pos,
            row["id"],
            kind,
            row["address"] if isinstance(row.get("address"), str) else "",
            category,
        )
    if len(matches) != 1:
        raise JourneyError(
            f"{city}的{purpose}“{name}”无法唯一定位，请使用高德完整名称，含校区、分店或航站楼。"
        )
    return next(iter(matches.values()))


def transfer(city, left, right, time, mode, backwards=False):
    # 逆推时再按实际出发点查公交，保留早到的安全余量。
    def query(at):
        try:
            return travel_leg(city, left, right, mode, at.date().isoformat(), at.strftime("%H:%M"))
        except ValueError:
            raise JourneyError(
                f"查不到{left.name}到{right.name}的{mode}接驳，请核对地点或更换市内交通方式。"
            ) from None

    leg = query(time)
    start = time
    if backwards:
        start = plus(time, -leg.minutes - 10)
        for _ in range(3):
            leg = query(start)
            if plus(start, leg.minutes) <= time:
                break
            start = plus(time, -leg.minutes - 10)
        else:
            raise JourneyError("接驳时间不足，请调整离开时刻。")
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
    end: datetime  # 退房后最晚离店（直达离开点时按实际末段复算）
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


class LocalAccess:
    def __init__(self, req):
        self.req = req
        j = req.journey
        self.arrival, self.departure = j.bounds(req.start_date, req.end_date)
        self.locate = lru_cache(maxsize=16)(locate)
        self.entry = self.locate(req.city, j.arrival_place, "抵达地点") if j.arrival_place else None
        self.exit = self.locate(req.city, j.departure_place, "离开地点") if j.departure_place else None
        self.before = []
        self.after = []
        self.ready = self.arrival
        self.deadline = self.departure
        if self.entry and self.entry.category in ("机场", "火车站"):
            airport = self.entry.category == "机场"
            self.ready = plus(self.arrival, 40 if airport else 20)
            self.before.append(
                event(self.arrival, self.ready, "出站及取行李" if airport else "出站", "规划估算")
            )
        if self.exit and self.exit.category in ("机场", "火车站"):
            airport = self.exit.category == "机场"
            self.deadline = plus(self.departure, -120 if airport else -45)
            self.after.append(
                event(
                    self.deadline,
                    self.departure,
                    "值机、托运、安检及候机" if airport else "进站、安检及候车",
                    "规划估算",
                )
            )
        if self.ready >= self.deadline:
            raise JourneyError("抵离间隔不足以完成进出站或值机，请延长停留时间。")

    def facts(self):
        return dict(
            arrival=stamp(self.arrival),
            departure=stamp(self.departure),
            arrival_place=self.entry.facts() if self.entry else None,
            departure_place=self.exit.facts() if self.exit else None,
            deadline=stamp(self.deadline),
        )

    def option(self, hotel, rank):
        req = self.req
        j = req.journey
        start, end = self.ready, self.deadline
        before, after = self.before.copy(), self.after.copy()
        cost = j.extras
        burden = 0
        direct = bool(self.exit and not hotel)
        if hotel and self.entry and self.entry.poi_id != hotel.poi_id:
            _, start, leg, route = transfer(req.city, self.entry, hotel, start, req.transportation)
            before.append(route)
            cost += leg.cost * (1 if leg.mode == "自驾" else j.people)
            burden += leg.minutes
        if hotel and self.exit:
            # 退房后不寄存且有游览时间时，可以从末站去离开点，不预扣酒店接驳。
            direct = not (j.stay and j.stay.late_storage) and end.hour >= 12
            if not direct and self.exit.poi_id != hotel.poi_id:
                end, arrive, leg, route = transfer(
                    req.city, hotel, self.exit, end, req.transportation, True
                )
                if arrive < self.deadline:
                    after.insert(0, event(arrive, self.deadline, "接驳余量", "规划估算"))
                after.insert(0, route)
                cost += leg.cost * (1 if leg.mode == "自驾" else j.people)
                burden += leg.minutes
        if start >= end:
            raise JourneyError("市内接驳已占满停留时间，请调整地点、交通方式或抵离时刻。")
        first, last = start.date(), end.date()
        nights = 0
        if hotel:
            if start.hour >= 22 or start.hour < 6:
                if not (j.stay and j.stay.night_desk):
                    raise JourneyError(
                        "夜间到店请先确认酒店接待条件并填写预订，凌晨入住需确认前一晚客房。"
                    )
                if start.hour < 6:
                    first -= timedelta(days=1)
            if j.stay and (j.stay.start != first or j.stay.end != last):
                raise JourneyError("已订住宿日期与到店或离店日期冲突，请核对入住、退房日期及凌晨接待。")
            nights = (last - first).days
            if nights < 1:
                raise JourneyError("没有可用的住宿晚数，请核对抵离时间及住宿条件。")
            if hotel.estimated_cost is not None:
                cost += hotel.estimated_cost * j.rooms * nights
        if req.budget_limit and round(cost, 2) > req.budget_limit * j.people:
            raise JourneyError("住宿、已知接驳和其他预留已超人均预算，请调整住宿或预算。")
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
            rank * 15 + burden,
            self.entry,
            self.exit,
            direct,
        )

    def choose(self, hotels):
        errors = []
        choices = []
        for rank, hotel in enumerate(hotels):
            try:
                choices.append(self.option(hotel, rank))
            except JourneyError as exc:
                errors.append(str(exc))
        if not choices:
            raise JourneyError(" ".join(dict.fromkeys(errors))[:420] or "没有可行的酒店与接驳组合。")
        return sorted(choices, key=lambda item: item.score)
