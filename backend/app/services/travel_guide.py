"""用核对后的地点、行程和预报编写游览提示。"""

import re
from unicodedata import normalize

from .photo_ranking import is_shanghai_bund
from .timetable import needs_verified_hours, weather_level


# 地方文旅和场馆的导览资料限定城市、场馆和分馆，避免把邻近景点的特色套给同名地点。
_GUIDES = {
    # https://www.shanghai.gov.cn/hpfy/index.html
    # https://www.shanghai.gov.cn/nw4411/20260823/dacbace49065437ba5c09d46a26510ef.html
    ("上海", "南京路步行街"): (
        "南京路步行街把上海老百货的历史和今天的商业街景串在一起，东端通向外滩。"
        "走到永安百货一带，可以先退到街对面看建筑的整体轮廓，再沿街比较老字号招牌与现代橱窗。"
    ),
    ("上海", "豫园"): (
        "豫园是上海老城厢的明代园林，亭台、水榭与廊桥把有限的空间分成层层小景。"
        "沿廊慢走，留意门洞如何框住远处的山石与树影，再走到水边回望刚经过的建筑。"
    ),
    ("上海", "上海市历史博物馆"): (
        "这里的基本陈列串起上海六千多年的地方史。可以挑一个熟悉的地名，沿年代线索寻找它在不同时期的面貌，"
        "再把展览里的城市变化与今天看到的街区对照起来。"
    ),
    # https://english.shanghai.gov.cn/en-MuseumsGalleries/20231229/dee5754d64444fe6be0ff96f45597a1e.html
    ("上海", "上海体育博物馆"): (
        "上海体育博物馆位于南京西路的体育大厦，常设展览涵盖上海体育的历史和奥运故事。"
        "可以先从一项喜欢的运动入手，对照老照片与体育实物，看看比赛和日常锻炼的方式如何演变。"
    ),
    # https://www.shanghaimuseum.net/mu/frontend/pg/article/id/I00004625
    ("上海", "上海博物馆东馆"): (
        "上博东馆适合从器物入手了解中国古代艺术。喜欢造型和工艺，可以优先看青铜器与陶瓷，"
        "挑选用途相近的器物，对照它们的轮廓、纹饰和制作材料。到馆后按当日开放展厅取舍。"
    ),
    # https://www.shanghai.gov.cn/nw15343/20260630/09093a8460a349219ff05f5eaad64660.html
    ("上海", "浦东美术馆"): (
        "浦东美术馆由让·努维尔设计，建筑本身也是值得细看的部分。"
        "看展前可以先观察建筑外形，进入展厅后再留意光线与空间尺度的变化，挑一组感兴趣的作品慢慢看。"
    ),
    # https://english.shanghai.gov.cn/en-ShanghaiMust-Visit/20261211/a0abe30a9c7c497ba12a7323ea8836f1.html
    ("上海", "东方明珠广播电视塔"): (
        "东方明珠坐落在陆家嘴的黄浦江畔。登塔观景时，可以顺着江湾寻找对岸的外滩建筑群，"
        "再转向浦东一侧看高楼之间的街道布局。不同票种包含的观光层有区别，购票前先核对想去的楼层。"
    ),
    # https://www.dpm.org.cn/Visit.html
    ("北京", "故宫博物院"): (
        "故宫的中轴线串联起前朝举行典礼的大殿和内廷的生活空间。由午门进入后，"
        "可以先看太和殿前广场的开阔尺度，再向北观察宫门、庭院如何逐渐收紧。参观方向由南向北。"
    ),
    # https://www.njmuseum.com/zh/reviewDetails?id=535
    ("南京", "南京博物院"): (
        "南京博物院的民国馆用复原街景展示当时的城市生活。可以从街边店铺和日常物件看起，"
        "留意建筑、招牌与声光如何共同还原历史氛围。出发前确认当天开放的展馆和预约场次。"
    ),
    # https://dsb.nanjing.gov.cn/yzyj/201311/t20131114_2083939.html
    ("南京", "总统府"): (
        "南京总统府把近代办公建筑和江南园林保留在同一片院落里。可以沿中轴线了解主要机构的布局，"
        "再去西区看孙中山临时大总统办公室和西花园，比较两种空间的用途。"
    ),
    # https://ylj.suzhou.gov.cn/szsylj/ylwh/201903/e4c58ee8bdc846df95bb493cf544727c.shtml
    ("苏州", "拙政园"): (
        "拙政园以水串联不同景区，池岸的曲折让同一片水面在不同位置呈现出不同层次。"
        "可以沿池边慢走，在桥头和廊下分别回望，观察水面、树影和建筑如何构成一幅幅小景。"
    ),
}

# 其余地点按真实类别提供观察和游览方法，避免虚构展品、建筑或开放政策。
_VISIT_IDEAS = (
    ("艺术馆|美术馆|画廊", "先挑一组喜欢的作品，远看构图，再近看材料和笔触。最后回到展厅入口，看看相邻作品之间的呼应。"),
    ("科技馆|科学馆", "进馆时先查当日体验项目和时间，选一两个主题深入体验。可以先猜测实验结果，再对照展项说明寻找原因。"),
    ("博物馆|纪念馆|博物院|陈列馆|展览馆", "建议先看展览导览，选一个感兴趣的主题。遇到有意思的展品，试着把年代、用途与当地生活联系起来，再沿这个线索继续参观。"),
    ("园林|古典园|古迹|古建筑|寺庙|寺$|遗址", "先从整体布局看起，再选一处细看材料与纹样。沿途回望来路，比较不同角度下建筑与周围环境的关系。"),
    ("滨江|河畔|海滨|沙滩|湿地|湖|海岸|江滩", "沿开放的岸线挑一段散步，先看水岸的整体走向，再找视野开阔的位置看远景。拍照时可把近岸植物或步道作为前景。"),
    ("步行街|街区|老街|商圈|古镇|古城|商业街|街巷|夜市", "适合边走边看街巷的格局。先沿主街观察建筑立面与店招，再选一条感兴趣的支路短逛，预留时间走回下一段交通的出发点。"),
    ("公园|植物园|森林|山|峡谷|风景名胜区", "到达后可按导览图选一条适合体力的步道，沿途留意地形和植被的变化。行程过半时核对回程距离，给拍照和休息留些时间。"),
    ("观景|广场|塔|桥|地标", "适合从远近两个角度观看。先在开阔处看整体轮廓，再靠近观察结构细节，拍照时可以把周围的城市景观一同收入画面。"),
)


def describe_place(city: str, poi: dict, category: str) -> str:
    city = city.strip().removesuffix("市")
    name = poi["name"]
    key = re.sub(r"[\s()]", "", normalize("NFKC", name))
    if is_shanghai_bund(city, name):
        # https://www.shanghai.gov.cn/citywalk/20260625/9dfb6f86b9664e018607b5cc9ec9a53c.html
        return (
            "外滩沿黄浦江西岸展开，临江的历史建筑群是这段滨水街区最鲜明的景观。"
            "建议先面向中山东一路，比较不同楼宇的穹顶、立柱和窗饰，再转向江面，"
            "把西岸的建筑轮廓与对岸陆家嘴的天际线放在一起看。"
        )
    guide = _GUIDES.get((city, key)) or _GUIDES.get((city, key.removeprefix(city)))
    if guide:
        return guide
    area = poi.get("adname") or ""
    area = area if isinstance(area, str) and area not in city else ""
    theme = category if category and category not in ("风景名胜", "景点") else "游览点"
    intro = f"{name}位于{city}{area}，属于当地的{theme}。"
    subjects = []
    for child in poi.get("children") or []:
        if not isinstance(child, dict):
            continue
        label = child.get("name")
        if (isinstance(label, str) and label != name and len(label) <= 32
                and re.search("展厅|陈列馆|观景台|纪念馆|博物馆|美术馆|文化遗址|主题园", label)
                and not re.search("停车|出入口|检票|商店|商场|餐厅|酒店|暂停|关闭|游客中心|厕所", label)):
            subjects.append(label)
    if subjects:
        intro += "可以先在导览图上找找" + "、".join(dict.fromkeys(subjects[:2])) + "，按现场开放情况挑选。"
    for pattern, suggestion in _VISIT_IDEAS:
        if re.search(pattern, name) or re.search(pattern, poi.get("type") or ""):
            return intro + suggestion
    return intro + "可先在入口处确认当天的开放范围，选一条经过主要看点的短线。把时间留给最感兴趣的部分，离开前核对下一站的方向。"


def trip_advice(req, plan) -> str:
    stay = plan.journey
    sights = [a for day in plan.days for a in day.attractions]
    tips = []
    if sights:
        first, last = sights[0], sights[-1]
        tips.append(f"游览从{first.name}开始。" + (
            f"最后一站是{last.name}，建议在 {last.visit_end} 前结束参观。" if first != last
            else f"这次为它安排了 {first.visit_duration} 分钟，抵达时可先确认入口与出口的位置。"
        ))
        museums = [a.name for a in sights if needs_verified_hours(a)]
        if museums:
            tips.append("出发前核对" + "、".join(museums[:2]) + "的预约场次、入场证件和停止入场时间。")
    weather = plan.weather_info
    if weather:
        item = max(weather, key=weather_level)
        outlook = f"{item.date[5:]} 白天预报{item.day_weather}"
        if item.day_temp is not None:
            outlook += f"，约 {item.day_temp}℃"
        if re.search("雨|雪|雷", item.day_weather):
            outlook += "。带好雨具，出门前再查一次降水时段"
        elif item.day_temp is not None and item.day_temp >= 30:
            outlook += "。户外游览时注意防晒和补水"
        elif item.night_temp is not None and item.day_temp is not None and item.day_temp - item.night_temp >= 7:
            outlook += f"，夜间约 {item.night_temp}℃，晚归记得带件外套"
        tips.append(outlook + "。")
    if not weather:
        tips.append("这几天暂无对应预报，临近出发时再查天气，尤其留意户外景点的开放情况。")
    elif len(weather) < len(plan.days):
        tips.append("部分日期暂无预报，临近出行时请再查天气，尤其留意户外景点的开放情况。")
    hotel = next((d.hotel for d in plan.days if d.hotel), None)
    if hotel:
        tips.append(f"预计 {stay['hotel_arrival'][11:16]} 到{hotel.name}，请提前确认到店时能否办理入住或寄存行李。")
    if stay.get("departure_place"):
        tips.append(f"建议 {stay['deadline'][5:16].replace('T', ' ')} 前到达{stay['departure_place']['name']}，"
                    "出发前核对入口和安检要求。")
    elif req.local_mode in ("公共交通", "混合"):
        tips.append("乘车前核对线路方向、末班车和换乘站，尤其留意晚间返程。")
    if req._profile.gentle or set(req.travelers) & {"亲子", "有老人"}:
        tips.append("同行有休息需求，经过较长的步行路段前可先找休息处，换乘时留意电梯位置。")
    elif req.journey.people > 1:
        tips.append("多人同行可以先约好集合点，热门餐厅建议提前确认能否同桌。")
    meals = [m for d in plan.days for m in d.meals if m.area and m.area != "自行安排"]
    if meals:
        meal = next((m for m in meals if m.type == "lunch"), meals[0])
        tips.append(f"{meal.name}可在{meal.area}附近就近选店，若需要排队或绕行，请留意下一站的出发时间。")
    costs = stay["costs"]
    price = f"目的地人均已计约 ¥{costs['per_person']:g}"
    if costs["unknown"]:
        price += "，另需核实" + "、".join(costs["unknown"][:2])
    if req.budget_limit:
        price += f"。按人均 ¥{req.budget_limit} 的上限，订房购票前请核对最终金额"
    tips.append(price + "。")
    return "\n".join(tips)
