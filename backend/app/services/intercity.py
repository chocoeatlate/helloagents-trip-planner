"""直达班次的唯一外部入口。预览和生成分别查询，客户端只传选择标识。"""

import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite

import requests

from ..config import get_settings
from ..models.schemas import TripRequest

CN = timezone(timedelta(hours=8))
RAIL = "https://www.12306.cn/"
AIR = "https://www.csair.com/cn/online/flight_dynamic/"
FAST, SLOW, FLIGHT, DRIVE, SMART = "高铁/动车", "普通火车", "飞机", "自驾", "智能推荐"


class JourneyError(ValueError):
    """可向用户展示的跨城约束或数据缺口。"""


def now():
    return datetime.now(CN).replace(tzinfo=None, second=0, microsecond=0)


def stamp(value):
    return value.isoformat(timespec="minutes")


def moment(day, clock):
    return datetime.fromisoformat(f"{day}T{clock}")


def minutes(start, end):
    return int((end - start).total_seconds() // 60)


@dataclass(frozen=True)
class Service:
    mode: str
    number: str
    origin: str
    destination: str
    departure: datetime
    arrival: datetime
    fare: float | None
    seat: str
    source: str
    status: str
    checked: str
    advance: int
    claim: int

    @property
    def key(self):
        return "|".join(
            (
                self.mode,
                self.number,
                self.origin,
                self.destination,
                stamp(self.departure),
                stamp(self.arrival),
                self.seat,
                str(self.fare),
            )
        )

    def info(self):
        return dict(
            asdict(self),
            id=self.key,
            departure=stamp(self.departure),
            arrival=stamp(self.arrival),
            minutes=minutes(self.departure, self.arrival),
            transfers=0,
        )


def price(value):
    if value is None or value == "":
        return None
    amount = float(value)
    if not isfinite(amount) or amount <= 0:
        return None
    return round(amount, 2)


def decode(row, day, flight, people, checked):
    if flight:
        if int(row["transferNum"]) != 1 or row["departureDate"] != day:
            return None
        number = row["flightNo"].strip().upper()
        if not re.fullmatch("[A-Z0-9]{2}[0-9]{1,4}[A-Z]?", number):
            return None
        dep = moment(day, row["departureTime"])
        arr = moment(row["arrivalDate"], row["arrivalTime"])
        if (
            dep.tzinfo
            or arr.tzinfo
            or dep.second
            or arr.second
            or arr <= dep
            or minutes(dep, arr) > 24 * 60
        ):
            return None
        return Service(
            FLIGHT,
            number,
            row["departureName"],
            row["arrivalName"],
            dep,
            arr,
            price(row.get("ticketPrice")),
            "",
            "聚合数据 818",
            "直飞参考 · 余位待确认",
            checked,
            120,
            40,
        )
    if row.get("enable_booking") != "Y" or row.get("date", day) != day:
        return None
    number = row["train_no"].strip().upper()
    if not re.fullmatch(r"[A-Z]?\d{1,5}", number):
        return None
    mode = FAST if number[0] in "GDC" else SLOW
    dep = moment(day, row["departure_time"])
    h, m = map(int, row["duration"].split(":"))
    arr = dep + timedelta(hours=h, minutes=m)
    if (
        dep.tzinfo
        or dep.second
        or not (0 <= m < 60 and dep < arr and arr.strftime("%H:%M") == row["arrival_time"])
    ):
        return None
    seats = []
    for option in row.get("prices") or []:
        stock = str(option.get("num", ""))
        if stock != "有" and not (stock.isdigit() and int(stock) >= people):
            continue
        fare = price(option.get("price"))
        if fare and option.get("seat_name") and option["seat_name"] != "无座":
            seats.append((fare, option["seat_name"]))
    if row.get("prices") and not seats:
        return None
    fare, seat = min(seats) if seats else (None, "")
    return Service(
        mode,
        number,
        row["departure_station"].removesuffix("站") + "站",
        row["arrival_station"].removesuffix("站") + "站",
        dep,
        arr,
        fare,
        seat,
        "聚合数据 817",
        "按指定日期查询 · 出票待确认",
        checked,
        45,
        20,
    )


def query_provider(params, flight, day, people):
    path = "flight/query" if flight else "fapigw/train/query"
    label = "航班" if flight else "铁路"
    try:
        response = requests.post(
            "https://apis.juhe.cn/" + path, data=params, timeout=(4, 12), allow_redirects=False
        )
        response.raise_for_status()
        payload = response.json()
        if str(payload["error_code"]) != "0":
            return [], f"{label}查询失败，请检查授权、额度和日期，或通过官网核对后填写。"
        rows = payload["result"]["flightInfo"] if flight else payload["result"]
        if not isinstance(rows, list):
            raise ValueError
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return [], f"{label}数据服务暂不可用，请在官网确认后填写。"
    checked = stamp(now())
    services = []
    for row in rows:
        try:
            item = decode(row, day, flight, people, checked)
            if item and all(isinstance(x, str) and x.strip() for x in (item.origin, item.destination)):
                services.append(item)
        except (AttributeError, ValueError, TypeError, KeyError, OverflowError):
            continue
    return services, "" if services else f"{label}未查到满足日期、人数和直达条件的可用记录。"


def search_direction(req: TripRequest, back=False):
    j = req.journey
    day = req.end_date if back else req.start_date
    prefix = "返程" if back else "去程"
    origin, destination = j.origin.removesuffix("市"), req.city.removesuffix("市")
    if origin == destination:
        raise JourneyError("出发地与目的地相同，请选择不同城市或关闭跨城规划。")
    fixed = j.inbound if back else j.outbound
    selected = j.back_id if back else j.out_id
    start = moment(day, (j.back_after if back else j.leave) or "00:00")
    cap = j.back_by if back else j.latest
    limit = datetime.fromisoformat(cap) if cap else None
    if start.date() < now().date():
        raise JourneyError(prefix + "日期已过，请更改旅行日期。")
    messages, pool = [], []
    if fixed:
        d, a = datetime.fromisoformat(fixed.departure), datetime.fromisoformat(fixed.arrival)
        if d.date() != start.date():
            raise JourneyError(prefix + "预订的出发日与行程日期不一致，请修改日期或核对原票。")
        flight = fixed.mode == FLIGHT
        if not re.fullmatch(
            r"[A-Z0-9]{2}\d{1,4}[A-Z]?" if flight else r"[A-Z]?\d{1,5}", fixed.number.upper()
        ):
            raise JourneyError(prefix + "班次号格式无效，请核对原票。")
        if not flight and (fixed.number.upper()[0] in "GDC") != (fixed.mode == FAST):
            raise JourneyError(prefix + "列车类型与车次号不符，请核对。")
        pool.append(
            Service(
                fixed.mode,
                fixed.number,
                fixed.origin,
                fixed.destination,
                d,
                a,
                fixed.fare,
                fixed.seat,
                "用户提供",
                "自报已订" if fixed.booked else "用户已核对 · 未购票",
                "",
                fixed.advance if fixed.advance is not None else (120 if flight else 45),
                fixed.claim if fixed.claim is not None else (40 if flight else 20),
            )
        )
        messages.append("已锁定用户填写的直达安排，班次和票价请以原票或运营方为准。")
    else:
        settings = get_settings()
        stations = [j.from_station or origin, j.to_station or destination]
        codes = [j.from_code.upper(), j.to_code.upper()]
        if back:
            stations.reverse()
            codes.reverse()
        if j.mode in (SMART, FAST, SLOW):
            if (start.date() - now().date()).days >= 15:
                messages.append("已超出铁路通常的15天预售窗口，请关注12306公告或稍后查询。")
            elif not settings.juhe_train_key:
                messages.append("铁路查询未授权，请在12306核对并填写直达班次。")
            else:
                rows, msg = query_provider(
                    dict(
                        key=settings.juhe_train_key,
                        search_type="1",
                        date=day,
                        departure_station=stations[0].removesuffix("站"),
                        arrival_station=stations[1].removesuffix("站"),
                        enable_booking=1,
                    ),
                    False,
                    day,
                    j.people,
                )
                pool += [s for s in rows if j.mode in (SMART, s.mode)]
                if msg:
                    messages.append(msg)
        if j.mode in (SMART, FLIGHT):
            if not settings.juhe_flight_key:
                messages.append("航班查询未授权，请在航司官网确认后填写。")
            elif not all(re.fullmatch("[A-Z]{3}", c) for c in codes):
                messages.append("自动查询航班需要两地的 IATA 城市码或机场码。")
            else:
                rows, msg = query_provider(
                    dict(
                        key=settings.juhe_flight_key,
                        departure=codes[0],
                        arrival=codes[1],
                        departureDate=day,
                        maxSegments=1,
                    ),
                    True,
                    day,
                    j.people,
                )
                pool += rows
                if msg:
                    messages.append(msg)
    valid = [s for s in pool if s.departure >= max(start, now()) and (not limit or s.arrival <= limit)]
    if pool and not valid:
        messages.append("班次与时间限制冲突或已出发，请更改时间。")
    if not fixed and selected:
        valid = [s for s in valid if s.key == selected]
        if not valid:
            raise JourneyError(prefix + "所选班次、席位或票价已变化，请重新查询选择。")
    drive = not fixed and not selected and (j.mode == DRIVE or (j.mode == SMART and j.allow_drive))
    if drive and not j.address:
        messages.append("自驾需要填写具体出发地点，便于按真实起点计算。")
        drive = False
    if drive and j.no_stay and not j.parking:
        messages.append("无住宿自驾请提供目的地停车点。")
        drive = False
    if not valid and not drive and not messages:
        messages.append("未查到所选类型的直达班次，请更换交通方式或填写已确认的安排。")
    return valid, drive, [prefix + " · " + m for m in messages]


def options(req):
    if not req.journey:
        raise JourneyError("请填写出发城市。")
    result = {}
    for back in [False, True] if req.journey.returning else [False]:
        rows, drive, messages = search_direction(req, back)
        result["back" if back else "out"] = dict(
            services=[s.info() for s in rows], drive=drive, messages=messages, checked=stamp(now())
        )
    return result
