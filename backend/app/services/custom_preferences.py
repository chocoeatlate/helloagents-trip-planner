"""把需求提取结果限制在可执行的检索、排序和地图能力内。"""

import re

from ..models.journey import JourneyError
from ..models.schemas import PreferenceProfile

TRANSPORT = {
    "打车": r"打车|打的|网约车|出租车|的士|滴滴|快车|专车|叫车|计程车|taxi",
    "包车": r"包车|包一辆|带司机租车|商务包车",
    "骑行": r"自行车|骑行|单车|脚踏车|骑车",
    "公共交通": r"公共交通|公交|地铁|轻轨|公共汽车|轨道交通|巴士",
    "步行": r"步行|走路|徒步",
    "自驾": r"开车|自驾|自己开|租车",
    "混合": r"混合|公交加步行",
}

# 仅将短关键词传给地图。推断出的偏好可以影响搜索，不能用来确认设施或营业状态。
SIGHTS = {
    "摄影|拍照|拍摄|旅拍": ("历史文化街区", "观景台"),
    "看展|展览|艺术": ("美术馆", "展览馆"),
    "建筑|老街|古镇": ("历史文化街区", "古建筑"),
    "研学|学生|同学": ("博物馆", "科技馆"),
    "遛娃|婴儿|幼儿|小孩|儿童|孩子": ("儿童乐园", "科技馆"),
    "老人|长辈|轮椅|行动不便": ("公园", "博物馆"),
    "宠物|遛狗|带狗": ("公园",),
    "徒步|爬山|登山": ("森林公园",),
    "江景|日落|落日": ("滨江公园", "观景台"),
    "非遗|手工": ("非遗",),
    "园林": ("园林",),
    "美食|小吃": ("美食街",),
}
HOTELS = {
    "长辈|老人|轮椅|行动不便": ("酒店",),
    "学生|同学|背包客|青年旅舍|青旅": ("青年旅舍", "快捷"),
    "亲子|带娃|婴儿|小孩|孩子|儿童|多代": ("亲子", "家庭", "公寓"),
    "商旅|出差|商务": ("商务",),
    "温泉": ("温泉",),
    "江景": ("江景",),
    "海景": ("海景",),
    "公寓": ("公寓",),
    "连锁": ("连锁",),
    "民宿|客栈": ("民宿", "客栈"),
}
FOOD = {
    "老人|长辈|孩子|小孩|幼儿": ("家常菜", "粥"),
    "同学|学生|背包客": ("小吃", "快餐"),
    "聚餐|多代": ("中餐", "酒楼"),
    "素食|吃素": ("素食", "素菜"),
    "清真": ("清真",),
    "本地菜|特色菜|美食": ("地方", "老字号"),
}


def mode_for(request):
    if request.transportation != "其他":
        return request.transportation
    text = request.custom.transportation.lower()
    matches = {k for k, pat in TRANSPORT.items() if re.search(pat, text)}
    if "带司机租车" in text:
        matches.discard("自驾")
    if matches and matches <= {"混合", "步行", "公共交通"} and len(matches) > 1:
        matches = {"混合"}
    if len(matches) != 1 or re.search(
        "电动|摩托|轮渡|游船|直升机|不要|不坐|不想|不骑|不打|高铁|城际", text
    ):
        raise JourneyError(
            "暂时无法可靠计算该交通方式的市内路线和费用。请填写单一方式，如出租车、自带自行车，或选择列表中的方式。"
        )
    mode = matches.pop()
    if mode == "骑行" and re.search("自带|自备|自己的|自有", text):
        mode = "自带自行车"
    return mode


def keywords(text, category, extracted, limit, tags):
    mapping = {"sights": SIGHTS, "dining": FOOD, "hotels": HOTELS}[category]
    if not text.strip("， "):
        return []
    suggestions = []
    if isinstance(extracted, list):
        suggestions.extend(
            w
            for w in extracted
            if isinstance(w, str) and re.fullmatch(r"[\u4e00-\u9fffA-Za-z]{2,12}", w) and w in text
        )
    for pat, terms in mapping.items():
        if re.search(pat, text):
            suggestions.extend(terms)
    allowed = {
        "sights": {"博物馆", "科技馆", "剧院", "美术馆", "园林", "古建筑", "观景台", "城市公园"},
        "dining": {"老字号", "素食", "家常菜"},
        "hotels": {"民宿", "亲子", "商务", "快捷", "公寓"},
    }
    suggestions.extend(term for term in tags if term in allowed[category])
    words = []
    for word in suggestions:
        if word in words or re.search(
            r"(?:不住|不去|排除|避免|不要|不吃|不想|不喜欢|远离).{0,3}" + re.escape(word), text
        ):
            continue
        words.append(word)
    return words[:limit]


def profile_for(request, raw):
    custom = request.custom
    travel = "，".join([custom.preferences, custom.travelers])
    stay = (
        "，".join([custom.accommodation, custom.travelers])
        if request.journey and not request.journey.no_stay
        else ""
    )
    data = raw if isinstance(raw, dict) else {}
    mode = mode_for(request)
    tags = data.get("tags")
    tags = [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []
    wait = re.search(r"(?:候车|等车|接驾)(?:时间|预留|约|留|\s)*(\d+)\s*分钟", custom.transportation)
    wait_minutes = int(wait[1]) if mode == "打车" and wait else 8
    if not 1 <= wait_minutes <= 120:
        raise JourneyError("等车时间请填写 1 至 120 分钟。")
    gentle = bool(
        re.search(
            "少走|腿脚|老人|长辈|高龄|幼儿|轮椅|婴儿|小孩|孩子|慢行|行动不便|多休息|无障碍|孕妇", travel
        )
    ) or (bool(travel.strip("， ")) and data.get("gentle") is True)
    return PreferenceProfile(
        transport=mode,
        taxi_wait=wait_minutes,
        sights=keywords(travel, "sights", data.get("sights"), 4, tags),
        hotels=keywords(stay, "hotels", data.get("hotels"), 3, tags),
        dining=keywords(travel, "dining", data.get("dining"), 3, tags),
        gentle=gentle,
        near_metro=bool(stay.strip("， "))
        and bool(re.search("地铁|轨道交通", stay) or "近地铁" in tags or data.get("near_metro") is True)
        and not re.search("不要|远离", stay),
    )
