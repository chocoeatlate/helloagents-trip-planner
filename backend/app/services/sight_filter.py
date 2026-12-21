"""只在选取游览点时过滤高德记录。乘车、用餐及住宿查询不使用这些规则。"""
import re
import unicodedata

_TRANSIT = re.compile(
    r"地铁站|轨道交通站|轻轨站|公交(?:车)?站|公交枢纽|公共汽车站|汽车客运站|客运站|火车站|高铁站|"
    r"地铁出入口|公交车场|客运中心|公交总站|火车东站|地铁出站口|地铁口|长途汽车站|轮渡站|停车场|停车点|换乘中心|候车室|检票口|站厅|航站楼|出租车上客点|"
    r"站\(?[A-Za-z\d一二三四五六七八九十]+号?(?:口|出入口|出口|入口)\)?$|"
    r"\([A-Za-z\d]+号?(?:口|出入口|出口|入口)\)$")
_AUXILIARY = re.compile(
    r"出入口|售票处|检票处|售票厅|售票点|游客(?:服务|咨询)?中心|服务台|卫生间|厕所|管理处|"
    r"住宅小区|写字楼|办公楼|暂停(?:开放|营业)|暂时闭馆|已关闭|永久关闭|施工中|"
    r"(?:[东南西北]门|正门|侧门|入口|出口|咨询处|休息室|服务处)$")
_SIGHT = re.compile("风景名胜|旅游景点|公园广场|文物古迹|博物|科技馆|美术馆|展览馆|纪念馆|文化馆|"
                    "图书馆|艺术馆|剧院|游乐园|动物园|植物园|海洋馆|主题乐园|特色商业街|步行街|历史街区")
_LOCAL = re.compile("国家级景点|世界遗产|国家级风景名胜|历史古迹|博物馆|纪念馆|文物古迹|古建筑|特色商业街|步行街")
_PUBLIC = re.compile("步行街|文化街区|历史街区|古街|商业街|老街|夜市|观景平台|观景台")
_STORE = re.compile("便利店|专卖店|旗舰店|药房|药店|银行|超市|售楼|营业厅|快递|加油站|智能生活馆|手机体验店|[（(][^()（）]*店[）)]$")


def transit_name(name):
    if not isinstance(name, str):
        return False
    normalized = unicodedata.normalize("NFKC", name).replace(" ", "")
    return bool(_TRANSIT.search(normalized) or re.search(r"(?:高铁|铁路|城际|公交|地铁|客运|乘车).{0,6}站$", normalized))


def transport_poi(row):
    codes = str(row.get("typecode") or "").split("|")
    return (any(code.startswith("15") for code in codes)
            or "交通设施服务" in str(row.get("type") or "")
            or transit_name(row.get("name")))


def sight_score(row, *, area=False, shopping=False):
    """返回游览价值的排序权重，0 表示无依据作为游览点。商圈允许定位到同名公共区域。"""
    name = row.get("name")
    if not isinstance(name, str) or not name.strip() or transport_poi(row):
        return 0
    # 高德有些记录只写场所类别，无法确定具体游览点。
    if name.strip() in {"步行街", "商业街", "特色商业街", "老街", "美食街", "购物街", "旅游景点", "地铁口",
                        "风景名胜", "风景区", "景区", "公园", "广场", "夜市", "博物馆", "展览馆", "观景台"}:
        return 0
    kind = row.get("type") or ""
    if not isinstance(kind, str) or _AUXILIARY.search(name) or _STORE.search(name):
        return 0
    codes = str(row.get("typecode") or "").split("|")
    scenic = "风景名胜" in kind or any(c.startswith("11") for c in codes)
    if re.search("住宅区|住宅小区|写字楼|办公楼|产业园区|停车场|商务住宅;楼宇", kind):
        return 0
    if not scenic and re.search("餐饮服务|住宿服务|医疗保健|公司企业|金融保险|生活服务|政府机构|汽车服务|科教文化服务;学校", kind):
        return 0
    if _LOCAL.search(kind):
        return 5
    if _SIGHT.search(kind) or kind == "公园" or scenic:
        return 4
    if _PUBLIC.search(name) and re.search("地名地址|购物服务|体育休闲", kind):
        return 3
    if re.search("自然地名;湖泊|自然地名;山|自然地名;岛屿", kind):
        return 2
    if shopping and re.search("商场;购物中心|商场;普通商场|购物服务;商场", kind):
        return 2
    if area and re.search("热点地名|道路名|城市广场", kind):
        return 1
    return 0
