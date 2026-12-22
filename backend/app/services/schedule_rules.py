"""将文字中的时刻、点名地点和游览时长落实为可重复检查的排程条件。"""

import re
from dataclasses import dataclass
from datetime import date

from ..models.journey import JourneyError
from .travel_needs import matches_required

NUM = r"(?:\d{1,3}|[零一二两三四五六七八九十]{1,3})"
TIME = rf"(凌晨|早上|上午|中午|下午|傍晚|晚上|晚间)?\s*({NUM})(?:[:：]([0-5]?\d)|[点时](半|{NUM}分?)?)"
DAY = re.compile(rf"第({NUM})天|首日|抵达日|离开日|最后一天|末日")
START = re.compile(
    TIME
    + r"\s*(?:以?后|之?后|起|再|才|以后再|之后再)?\s*(?:再|才)?(?:从酒店)?(?:出发|出门|开始(?:游览|游玩|活动))"
)
END = re.compile(
    TIME
    + r"\s*(?:之?前|以前|为止|前要|前必须)?(?:必须|要|就|得)?(?:回到?酒店|返回酒店|回住宿地|结束(?:行程|游览|游玩|活动)?)"
)
PERIODS = {
    "上午": (0, 720),
    "早上": (0, 720),
    "下午": (720, 1080),
    "晚上": (1080, 1440),
    "夜间": (1080, 1440),
}


def number(raw):
    if raw.isdigit():
        return int(raw)
    if "十" in raw:
        left, right = raw.split("十", 1)
        return (number(left) if left else 1) * 10 + (number(right) if right else 0)
    return int("".join(str("零一二三四五六七八九".index(x)) for x in raw.replace("两", "二")))


def clock(match):
    part, h, m, cn = match.groups()[:4]
    h = number(h)
    m = 30 if cn == "半" else number((m or cn or "0").rstrip("分"))
    if part in ("下午", "傍晚", "晚上", "晚间") and 0 < h < 12 or part == "中午" and 1 <= h <= 4:
        h += 12
    if part == "凌晨" and h == 12:
        h = 0
    if h > 23 or m > 59:
        raise JourneyError("补充要求中的时间无法识别，请按 10:00 或 19:00 填写。")
    return h * 60 + m


def clauses(req):
    for raw in [req.free_text_input or "", req.custom.travelers, req.custom.preferences, *req.revisions]:
        raw = re.sub(
            r"[，,]\s*(?=(?:至少|停留|参观|游览|游玩|逛|玩|待|预留|时长|为|约|\s)+(?:\d|[一二三四五六七八九十两半]))",
            "",
            raw,
        )
        for part in re.split(r"[，,；;。\n]", raw):
            if part.strip():
                yield part.strip()


def specified_day(req, line):
    m = DAY.search(line)
    if m:
        return number(m[1]) if m[1] else req.travel_days if m[0] in ("离开日", "最后一天", "末日") else 1
    d = re.search(r"(?:(\d{4})[-年])?(\d{1,2})月(\d{1,2})日|(\d{4}-\d\d-\d\d)", line)
    if not d:
        return None
    first = date.fromisoformat(req.start_date)
    try:
        if d[4]:
            chosen = date.fromisoformat(d[4])
        else:
            year = int(d[1]) if d[1] else first.year + int(first.month == 12 and int(d[2]) == 1)
            chosen = date(year, int(d[2]), int(d[3]))
    except ValueError:
        raise JourneyError("请核对补充要求中的日期。") from None
    return (chosen - first).days + 1


def daily_bounds(req, index):
    start = end = None
    for line in clauses(req):
        if specified_day(req, line) not in (None, index + 1):
            continue
        a, b = START.search(line), END.search(line)
        if a:
            start = clock(a)
        if b:
            end = clock(b)
        elif re.search("不要夜游|不安排夜游|只玩白天|晚上不安排", line):
            end = 1080
    if start is not None and end is not None and start >= end:
        raise JourneyError(f"第{index + 1}天的出发时间不早于结束时间，请修改补充要求。")
    return start, end


@dataclass
class VisitLimit:
    day: int | None = None
    start: int = 0
    end: int = 1440
    duration: int | None = None
    exact: bool = False


def visit_limit(req, wanted):
    limit = VisitLimit()
    for line in clauses(req):
        if wanted not in line or re.search("不去|排除|取消|不用去", line):
            continue
        day = specified_day(req, line)
        if day is not None:
            limit.day = day
        before, _, after = line.partition(wanted)
        # 只解释紧邻景点的时段，避免将全日的出发要求当成预约。
        prefix = re.search(
            r"(上午|早上|下午|晚上|夜间)(?:必须|一定|安排|先|再|要|想|去|参观|游览|到|在|\s)*$", before
        )
        suffix = re.match(r"(?:安排在|改到|在|放在)?(上午|早上|下午|晚上|夜间)", after)
        if prefix or suffix:
            limit.start, limit.end = PERIODS[(prefix or suffix)[1]]
            limit.exact = False
        at = re.search(TIME + r"\s*(?:去|到|到达|入场|参观|游览|逛)?$", before) or re.match(
            r"\s*(?:预约|定在|安排在)?" + TIME + r"(?:入场|开始|参观|游览|到达)", after
        )
        if at and not re.search("小时|分钟", at[0]):
            limit.start = clock(at)
            limit.exact = True
        duration = re.match(
            rf"\s*(?:要|至少|停留|参观|游览|玩|逛|游玩|待|留足|预留|必须|用时|时长|为|约|\s)*(\d+\.\d+|{NUM}|半)(?:个)?(小时|分钟)(半)?",
            after,
        )
        if duration:
            qty = (
                0.5
                if duration[1] == "半"
                else float(duration[1])
                if "." in duration[1]
                else number(duration[1])
            )
            limit.duration = round(qty * (60 if duration[2] == "小时" else 1)) + (
                30 if duration[3] else 0
            )
            if not 10 <= limit.duration <= 480:
                raise JourneyError(f"{wanted}的游览时长超出可安排范围（10 至 480 分钟），请确认后修改。")
    return limit


def required_name(item, rules):
    return next(
        (
            s
            for s in rules.required
            if matches_required(s, item.name) or matches_required(s, item.official_name)
        ),
        None,
    )


def rest_minutes(req):
    return {"轻松": 35, "适中": 10, "充实": 0}[req.pace] + (
        10 if req._profile.gentle or {"亲子", "有老人"}.intersection(req.travelers) else 0
    )


def target_count(req, minutes):
    if minutes < 45:
        return 0
    max_count = {"轻松": 2, "适中": 5, "充实": 9}[req.pace]
    typical_minutes = {"轻松": 200, "适中": 120, "充实": 75}[req.pace]
    return min(max_count, max(1, (minutes + typical_minutes // 2) // typical_minutes))


# 只对已核实的城市和高德正式名称精确匹配，避免将总馆时长用于分馆。
_VISIT_GUIDES = {
    ("北京", "故宫博物院"): (120, "故宫博物院两小时导览路线", "https://www.dpm.org.cn/Visit.html"),
    ("承德", "避暑山庄"): (
        240,
        "北京旅游网建议 4–6 小时，按 4 小时预留",
        "https://english.visitbeijing.com.cn/article/47ONbTbEwz9",
    ),
    ("天津", "周恩来邓颖超纪念馆"): (
        120,
        "北京旅游网建议 2 小时",
        "https://english.visitbeijing.com.cn/article/47OLjTBE0Lk",
    ),
    ("天津", "海昌极地海洋公园"): (
        180,
        "北京旅游网建议 3–4 小时，按 3 小时预留",
        "https://english.visitbeijing.com.cn/article/47OLjIIvqc5",
    ),
}

# 各类参观的排程基准（分钟），不是景区公布的时长。仅使用核对过的名称和类型。
_VISIT_TYPES = (
    ("主题乐园|主题公园|迪士尼乐园|环球影城|欢乐谷|水上乐园", 300, "主题乐园"),
    ("野生动物园|动物园|海洋公园|海洋馆|科技馆|大型游乐场", 180, "大型展馆或园区"),
    ("博物馆|博物院|美术馆|艺术馆|展览馆|纪念馆", 120, "展馆"),
    ("古镇|国家森林公园|国家公园|风景区|名山", 150, "景区"),
    ("园林|植物园|古迹|古建筑|遗址|寺庙|寺$|文化街区", 90, "园林或人文景观"),
    ("步行街|商业街|商圈|老街|夜市|滨江|外滩|公园", 60, "街区或公园"),
    ("广场|观景台|桥$|纪念碑|雕塑", 30, "观景点"),
)


def estimate_visit(req, item):
    city = req.city.strip().removesuffix("市")
    name = item.official_name.strip()
    guide = _VISIT_GUIDES.get((city, name.removeprefix(city)))
    if guide:
        return guide
    # 名称中有明确的场所类别时，优先于地图的上层分类。
    base, group = 75, item.category or "一般景点"
    for text in (name, item.poi_type):
        match = next(
            ((n, group) for pattern, n, group in _VISIT_TYPES if re.search(pattern, text)), None
        )
        if match:
            base, group = match
            break
    relaxed = req.pace == "轻松"
    gentle = req._profile.gentle or bool({"有老人", "亲子"}.intersection(req.travelers))
    extra = (15 if relaxed else 0) + (15 if gentle else 0)
    basis = f"按高德地点类别估算（{group}）"
    if extra:
        basis += f"，结合{'节奏和同行需求' if relaxed and gentle else '轻松节奏' if relaxed else '同行需求'}多留 {extra} 分钟"
    return base + extra, basis, None
