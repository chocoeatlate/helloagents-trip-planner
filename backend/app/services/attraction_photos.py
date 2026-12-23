"""按城市和景点名称匹配照片，避免用泛化的地标搜索结果代替实景。"""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from math import hypot
from statistics import median
from time import monotonic
from urllib.parse import urlsplit

from ..models.schemas import PhotoCredit
from .amap_service import (
    nearby_places,
    parse_amap_location,
    same_city,
    search_amap_place_detail,
    search_amap_places,
)
from .photo_ranking import (
    bund_photo_candidate,
    is_amap_image,
    is_museum,
    is_shanghai_bund,
    rank_amap_photos,
    rank_entrances,
    rank_unsplash_photos,
)
from .sight_filter import sight_score, transit_name, transport_poi
from .trip_routes import meters
from .unsplash_service import get_unsplash_service


def attraction_photo_revision(city: str, name: str) -> int:
    return 3 if is_shanghai_bund(city, name) else 2


_aliases = {
    ("上海", "东方明珠"): "东方明珠广播电视塔",
    ("上海", "东方明珠塔"): "东方明珠广播电视塔",
    ("上海", "东方明珠电视塔"): "东方明珠广播电视塔",
    ("上海", "徐家汇"): "徐家汇源",
    ("上海", "南京路"): "南京路步行街",
    ("上海", "南京东路步行街"): "南京路步行街",
    ("北京", "故宫"): "故宫博物院",
    ("杭州", "西溪湿地"): "西溪国家湿地公园",
    ("苏州", "虎丘"): "虎丘山风景区",
    ("成都", "大熊猫基地"): "成都大熊猫繁育研究基地",
    ("西安", "兵马俑"): "秦始皇兵马俑博物馆",
    ("重庆", "李子坝"): "李子坝单轨穿楼观景平台",
    ("重庆", "李子坝轻轨穿楼观景平台"): "李子坝单轨穿楼观景平台",
    ("昆明", "石林"): "石林风景区",
    ("南京", "夫子庙与秦淮河"): "夫子庙秦淮风光带",
    ("广州", "陈家祠(陈氏书院)"): "陈家祠堂",
    ("泉州", "开元寺"): "泉州大开元寺",
}
_ancillary = re.compile(
    r"地铁站|公交站|停车场|售票处|检票处|游客服务中心|游客中心|停车点|出入口|[东南西北]门$"
)
_scenic_suffix = re.compile(r"(?:风景名胜区|文化旅游区|风景区|旅游景区|景区)$")
_specific_branch = re.compile(r"馆|校区|园区|院区|门店|店$")


@dataclass(frozen=True)
class PhotoSelection:
    urls: tuple[str, ...] = ()
    source: str | None = None
    credit: PhotoCredit | None = None


def _base_name(name: str) -> str:
    return re.sub(r"\s*\([^()]*\)$", "", unicodedata.normalize("NFKC", name)).strip() or name


def _local_name(name: str, city: str) -> str:
    if city and name.startswith(city):
        short = name[len(city) :].removeprefix("市")
        if len(short) >= 2:
            return short
    return name


def _name_key(name: str, city: str) -> str:
    name = unicodedata.normalize("NFKC", name).strip().casefold()
    return re.sub(r"[\s()·・\-]+", "", _local_name(name, city))


def _match_score(poi: dict, city: str, name: str) -> int:
    if city and not same_city(poi, city):
        return 0
    candidate = poi.get("name") or ""
    if not isinstance(candidate, str) or _ancillary.search(_name_key(candidate, city)):
        return 0

    wanted = _name_key(name, city)
    official = _name_key(candidate, city)
    if transit_name(name) or not sight_score(poi, area=wanted.endswith("商圈"), shopping=True):
        return 0
    # 同名小区、门店与交通站点无法代表商圈，先筛选地点类型再比较名称。
    if wanted.endswith("商圈"):
        area = wanted.removesuffix("商圈")
        kind = poi.get("type") or ""
        if len(area) < 2 or not re.search("热点地名|城市广场|道路名|步行街|特色商业街|商业街区", kind):
            return 0
        if official == wanted:
            return 5
        if official == area:
            return 4
        if official in (area + "步行街", area + "商业街"):
            return 3
        if "热点地名" in kind and official.startswith(area) and len(official) <= len(area) + 2:
            return 2
        return 0
    if official == wanted:
        return 5
    # 地图将部分场馆的通用名称放在全名括号中，如“上海市徐汇区图书馆(徐家汇书院)”。
    if (
        len(wanted) >= 3
        and "科教文化服务" in (poi.get("type") or "")
        and unicodedata.normalize("NFKC", candidate).endswith(f"({name})")
    ):
        return 4
    if (
        len(wanted) >= 3
        and wanted.endswith("祠")
        and official == wanted + "堂"
        and "风景名胜" in (poi.get("type") or "")
    ):
        return 5
    if len(wanted) >= 2 and official in (wanted + "步行街", wanted + "历史文化街区", wanted + "公园"):
        return 3
    alias = poi.get("alias")
    if isinstance(alias, str) and wanted in {_name_key(item, city) for item in alias.split("|")}:
        return 4
    if _scenic_suffix.sub("", official) == _scenic_suffix.sub("", wanted):
        return 3
    short_wanted = _name_key(_base_name(name), city)
    short_official = _name_key(_base_name(candidate), city)
    if short_wanted == short_official:
        if wanted == short_wanted:
            return 1
        qualifier = wanted.removeprefix(short_wanted)
        # 非馆区括注仍需通过实际照片中的目标地标核验。
        if official == short_official and not _specific_branch.search(qualifier):
            return 2
    return 0


@lru_cache(maxsize=256)
def _search_places(city: str, keyword: str) -> list[dict]:
    return search_amap_places(keyword, city, citylimit=bool(city), extensions="all")


def _place_photos(poi: dict) -> list[tuple[str, str]]:
    photos = []
    for photo in poi.get("photos") or []:
        url = photo.get("url") if isinstance(photo, dict) else None
        if not isinstance(url, str):
            continue
        url = url.replace("http://", "https://", 1) if url.startswith("http://") else url
        if is_amap_image(url):
            title = photo.get("title")
            photos.append((url, title if isinstance(title, str) else ""))
    return photos


def _matching_places(city: str, name: str) -> list[tuple[int, dict]]:
    city = city.strip().removesuffix("市")
    name = unicodedata.normalize("NFKC", name).strip()
    if not name or transit_name(name):
        return []
    name = _aliases.get((city, _local_name(name, city)), name)
    area = re.sub(r"\(?商圈\)?$", "", name)
    keywords = dict.fromkeys((name, _base_name(name), area))
    found: dict[str, tuple[int, dict]] = {}
    center = None
    failed = False
    for keyword in keywords:
        try:
            places = _search_places(city, keyword)
        except ValueError:
            failed = True
            continue
        if area != name and keyword == name:
            # 同名道路可跨区，按原商圈搜索结果的地理中位点区分同名路段。
            points = [
                p
                for row in places
                if same_city(row, city) and (p := parse_amap_location(row.get("location")))
            ]
            if points:
                center = (median(p.longitude for p in points), median(p.latitude for p in points))
        for poi in places:
            score = _match_score(poi, city, name)
            if score:
                found.setdefault(poi.get("id") or poi["name"], (score, poi))
        if any(score == 5 and poi.get("photos") for score, poi in found.values()):
            break

    if failed and not found:
        from .amap_service import MapUnavailable

        raise MapUnavailable("高德地点查询暂时不可用，请稍后重试。")

    def priority(match):
        score, place = match
        distance = 0
        if center and "道路名" in (place.get("type") or ""):
            p = parse_amap_location(place.get("location"))
            distance = hypot(p.longitude - center[0], p.latitude - center[1]) if p else float("inf")
        scenic = "风景名胜" in (place.get("type") or "") and area == name
        # 同名湖泊、山体常指向湖心或山顶，优先使用可到访的景区记录。
        quality = sight_score(place, area=area != name, shopping=True)
        return (
            score >= 3 and scenic,
            score >= 3 and quality >= 3,
            score,
            quality,
            -distance,
            bool(place.get("photos")),
        )

    return sorted(found.values(), key=priority, reverse=True)


def find_attraction_place(city: str, name: str) -> dict | None:
    matches = _matching_places(city, name)
    return matches[0][1] if matches else None


def _close_place(anchor: dict, candidate: dict) -> bool:
    left = parse_amap_location(anchor.get("location"))
    right = parse_amap_location(candidate.get("location"))
    return bool(
        left and right and hypot(left.longitude - right.longitude, left.latitude - right.latitude) < 0.02
    )


def _amap_candidates(matches: list[tuple[int, dict]]) -> tuple[tuple[str, str], ...]:
    score, primary = matches[0]
    photos = _place_photos(primary)
    if primary.get("id") and (not photos or is_museum(primary["name"])):
        try:
            photos.extend(_place_photos(search_amap_place_detail(primary["id"])))
        except ValueError:
            pass
    # 高德可能为同一景点维护多条记录。只纳入名字强匹配且紧邻主记录的候选。
    if score >= 4:
        for alt_score, candidate in matches[1:]:
            if alt_score >= 4 and _close_place(primary, candidate):
                photos.extend(_place_photos(candidate))
    deduplicated = {}
    for url, title in photos:
        deduplicated.setdefault(url, title)
    return tuple(deduplicated.items())


def _site_photos(city: str, primary: dict, seen: set[str]) -> tuple[tuple[str, str], ...]:
    """扩展同一景区下的门区与场馆照片，不用周边独立地点的照片代替。"""
    point = parse_amap_location(primary.get("location"))
    if not city or not point or not primary.get("id"):
        return ()
    try:
        rows = nearby_places(city, point, "", 900, _base_name(primary["name"]))
    except ValueError:
        return ()
    # 同一个景点可能另有同址博物馆记录，湖泊也可能挂在同名风景区下。
    site_ids = {primary["id"]}
    key = _name_key(primary["name"], city)
    if "风景名胜" in (primary.get("type") or "") and len(key) >= 3:
        for row in rows:
            other = parse_amap_location(row.get("location"))
            if (
                row.get("id")
                and same_city(row, city)
                and other
                and meters(point, other) <= 120
                and "博物馆" in (row.get("type") or "")
                and _name_key(row["name"], city) == key + "博物馆"
            ):
                site_ids.add(row["id"])
    if "自然地名" in (primary.get("type") or "") and primary.get("parent"):
        try:
            parent = search_amap_place_detail(primary["parent"])
            if (
                same_city(parent, city)
                and _scenic_suffix.sub("", _name_key(parent.get("name", ""), city)) == key
            ):
                site_ids.add(primary["parent"])
                rows = [parent, *rows]
        except ValueError:
            pass
    groups = []
    for row in rows:
        name = row.get("name") or ""
        related = row.get("id") in site_ids or str(row.get("parent")) in site_ids
        if not related:
            location = parse_amap_location(row.get("location"))
            normalized = _name_key(name, city)
            # 部分高德门区记录没有 parent。用完整景点名称、门区后缀和附近坐标筛候选。
            related = bool(
                len(key) >= 3
                and location
                and meters(point, location) <= 240
                and normalized.startswith(key)
                and re.fullmatch(
                    r"(正门|大门|[东西南北]门|主入口|[东西南北]入口|牌坊)", normalized[len(key) :]
                )
            )
        if (
            transport_poi(row)
            or row.get("id") == primary["id"]
            or not same_city(row, city)
            or not related
            or re.search("停车|餐厅|餐饮|咖啡|酒店|商店|厕所|办公|邮局|库房|研究所|暂停", name)
        ):
            continue
        priority = (
            0
            if row.get("id") in site_ids
            or re.search("正门|大门|入口|游客|历史馆|主殿|文物区|售票|牌坊", name)
            else 1
        )
        groups.append((priority, _place_photos(row)))
    result = []
    for _, photos in sorted(groups, key=lambda group: group[0]):
        for url, title in photos:
            if url not in seen:
                result.append((url, title))
                seen.add(url)
    return tuple(result[:16])


# 常见英文译名用于补足图库索引。只有视觉核验通过的照片才能入选。
_english_names = {
    ("上海", "南京路步行街"): "Nanjing Road pedestrian street Shanghai",
    ("上海", "上海博物馆"): "Shanghai Museum People's Square exterior",
    ("上海", "上海博物馆人民广场馆"): "Shanghai Museum People's Square exterior",
    ("上海", "上海博物馆东馆"): "Shanghai Museum East Pudong exterior",
    ("成都", "宽窄巷子景区"): "Kuanzhai Alley Chengdu",
    ("上海", "东方明珠广播电视塔"): "Oriental Pearl Tower Shanghai",
    ("北京", "故宫博物院"): "Forbidden City Beijing",
    ("杭州", "雷峰塔"): "Leifeng Pagoda Hangzhou",
    ("成都", "宽窄巷子"): "Kuanzhai Alley Chengdu",
    ("西安", "秦始皇兵马俑博物馆"): "Terracotta Army Museum Xian",
}


def _photo_key(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return (parts.hostname or "") + parts.path


def _unsplash_selection(
    city: str, official: str, query: str, exclude: str | tuple[str, ...] = ""
) -> PhotoSelection:
    alias = _english_names.get((city, re.sub(r"[\s()（）]", "", official)), "")
    search_terms = (
        alias,
        query,
        official if city in official else f"{official} {city}",
        official + " 地标",
    )
    bund = is_shanghai_bund(city, official)
    if bund:
        search_terms = ("Shanghai Bund historic buildings", "上海 外滩 万国建筑群")
    batch = 5
    seen = {exclude} if isinstance(exclude, str) else set(exclude)
    for term in list(dict.fromkeys(t.strip() for t in search_terms if t.strip()))[:3]:
        rows = get_unsplash_service().search_photos(term, per_page=15)
        by_url = {}
        for photo in rows:
            url = photo.get("url") or ""
            if (
                not url.startswith("https://images.unsplash.com/")
                or (bund and not bund_photo_candidate(photo.get("description") or ""))
                or not photo.get("photographer")
                or not (photo.get("profile_url") or "").startswith("https://unsplash.com/@")
                or (photo.get("width") or 0) < 640
                or (photo.get("height") or 0) < 400
            ):
                continue
            key = _photo_key(url)
            if key not in seen:
                seen.add(key)
                by_url[url] = photo
        # 保留搜索相关度，同时优先检查带明确地点描述的候选。
        ordered = sorted(
            by_url.values(),
            key=lambda p: (official in (p.get("description") or ""), p["width"] >= p["height"]),
            reverse=True,
        )
        candidates = tuple((p["url"], p.get("description") or "") for p in ordered)
        for start in range(0, min(len(candidates), batch if bund else 10), batch):
            approved = rank_unsplash_photos(city, official, candidates[start : start + batch])
            if approved:
                return _credited_photo(by_url[approved[0]])
    return PhotoSelection()


def select_alternative_photo(city: str, name: str, excluded: list[str]) -> PhotoSelection:
    """使用行程已有的地点名称搜索 Unsplash，复用配图的视觉核验。"""
    city = city.strip().removesuffix("市")
    name = name.strip()
    if not name or transit_name(name):
        return PhotoSelection()
    official = _aliases.get((city, _local_name(name, city)), name)
    seen = tuple(_photo_key(url) for url in excluded[:24])
    return _unsplash_selection(city, official, "", seen)


def _credited_photo(photo: dict) -> PhotoSelection:
    profile_url = photo["profile_url"]
    separator = "&" if "?" in profile_url else "?"
    credit = PhotoCredit(
        photographer=photo["photographer"],
        profile_url=f"{profile_url}{separator}utm_source=helloagents_trip_planner&utm_medium=referral",
    )
    return PhotoSelection((photo["url"],), "unsplash", credit)


@lru_cache(maxsize=512)
def _cached_photos(city, name, exclude, bucket):
    return _select_photos(city, name, exclude)


def select_attraction_photos(city: str, name: str, exclude: str = "", *, retry=False) -> PhotoSelection:
    city = city.strip().removesuffix("市")
    name = name.strip()
    excluded = _photo_key(exclude) if exclude else ""
    if retry and not exclude:
        return _select_photos(city, name, excluded)
    return _cached_photos(city, name, excluded, int(monotonic() // 1800))


def _select_photos(city: str, name: str, exclude: str) -> PhotoSelection:
    city = city.strip().removesuffix("市")
    name = name.strip()
    if not name or transit_name(name):
        return PhotoSelection()
    matches = _matching_places(city, name)
    if not matches:
        return PhotoSelection()

    primary = matches[0][1]
    official = primary["name"] if matches[0][0] >= 3 else name
    if name.endswith("商圈") and official != name:
        official = f"{name}（{official}附近）"
    # 简称检索可能只给出一段步行街。按核实过的全名再查同址照片，不改变行程坐标。
    bund = is_shanghai_bund(city, official)
    if official != name and not name.endswith("商圈") and matches[0][0] >= 3 and not bund:
        additional = [
            (score, p)
            for score, p in _matching_places(city, official)
            if p.get("id") != primary.get("id") and score >= 4 and _close_place(primary, p)
        ]
        matches = [(5, primary), *additional, *matches[1:]]
    candidates = tuple((u, t) for u, t in _amap_candidates(matches) if _photo_key(u) != exclude)
    if bund:
        candidates = tuple((url, title) for url, title in candidates if bund_photo_candidate(title))
    featured, query = rank_amap_photos(city, official, candidates[:8])
    if not featured and len(candidates) > 8 and not bund:
        featured, fallback_query = rank_amap_photos(city, official, candidates[8:16])
        query = query or fallback_query
    # 场馆主记录经常只有特展和侧墙。即使高德有候选，也比较图库的完整正面照。
    if featured and not is_museum(official):
        return PhotoSelection(featured, "amap")
    # 同一 POI 下也有展品、菜品和局部照。只有视觉核验合格的图才允许进入前端候选。
    other = _unsplash_selection(city, official, query, exclude)
    if other.urls:
        return other
    if featured:
        return PhotoSelection(featured, "amap")
    if bund:
        return PhotoSelection()
    extra = tuple(
        (u, t)
        for u, t in _site_photos(city, primary, {url for url, _ in candidates})
        if _photo_key(u) != exclude
    )
    for start in range(0, len(extra), 8):
        featured, _ = rank_amap_photos(city, official, extra[start : start + 8])
        if featured:
            return PhotoSelection(featured, "amap")
    entrances = rank_entrances(city, official, (*candidates, *extra))
    if entrances:
        return PhotoSelection(entrances, "amap")
    return PhotoSelection()


def find_attraction_photos(city: str, name: str) -> tuple[list[str], str | None]:
    selection = select_attraction_photos(city, name)
    return list(selection.urls), selection.source
