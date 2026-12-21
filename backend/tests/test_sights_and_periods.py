"""不同城市的同名交通设施、景区、昼夜时段及半天活动上限。"""
from unittest import TestCase
from unittest.mock import patch

from app.models.schemas import Constraints, Meal
from app.services.attraction_photos import find_attraction_place, _match_score
from app.services.sight_filter import sight_score
from app.services.timetable import full_program, FULL_DAY, HALF_VISIT
from app.services.travel_needs import candidates
from app.services.trip_inspector import TripInspector, ReviewError, verified_place
from test_trip_inspector import InspectorFixture, draft


class LandmarkTests(TestCase):
    def test_alias_matches_a_place_to_visit_instead_of_the_station(self):
        cases = [
            ("上海", "徐家汇", "上海徐家汇源", "风景名胜;风景名胜;国家级景点"),
            ("成都", "春熙路", "春熙路步行街", "购物服务;特色商业街"),
            ("武汉", "江汉路", "江汉路步行街", "购物服务;特色商业街;步行街"),
            ("重庆", "李子坝", "李子坝单轨穿楼观景平台", "风景名胜;旅游景点"),
            ("杭州", "西湖", "杭州西湖风景名胜区", "风景名胜;国家级景点"),
            ("天津", "五大道", "天津五大道文化旅游区", "风景名胜;国家级景点"),
            ("青岛", "栈桥", "栈桥景区", "风景名胜;公园广场;公园"),
            ("上海", "徐家汇书院", "上海市徐汇区图书馆(徐家汇书院)", "科教文化服务;图书馆"),
        ]
        for city, short, official, kind in cases:
            rows = [dict(cityname=city+"市", id=str(i), name=short, type=t) for i, t in enumerate([
                "地名地址信息;热点地名", "交通设施服务;地铁站", "商务住宅;住宅区;住宅小区",
                "地名地址信息;交通地名;道路名", "地名地址信息;自然地名;湖泊"])]
            rows.append(dict(cityname=city+"市", id="sight", name=official, type=kind))
            with self.subTest(short=short), patch("app.services.attraction_photos._search_places", return_value=rows):
                self.assertEqual(find_attraction_place(city, short)["id"], "sight")

    def test_short_name_uses_same_street_photos_as_full_name(self):
        from app.services import attraction_photos as photos
        base = dict(cityname="武汉市", name="江汉路步行街", type="购物服务;特色商业街;步行街")
        def stretch(key, location):
            return dict(base, id=key, location=location, photos=[{"url": "https://aos-comment.amap.com/"+key}])
        south, north, other = (stretch("A", "114.29,30.58"), stretch("B", "114.29,30.59"),
                               stretch("C", "114.31,30.73"))
        station = dict(north, type="交通设施服务;地铁站", id="stop", photos=[{"url": "https://aos-comment.amap.com/metro"}])
        def rows(city, term):
            return [south] if term == "江汉路" else [south, station, north, other]
        with patch.object(photos, "_search_places", side_effect=rows), patch.object(
                photos, "rank_amap_photos", return_value=(("verified",), "")) as visual:
            photos.select_attraction_photos("武汉", "江汉路")
            short = visual.call_args.args
            photos.select_attraction_photos("武汉", "江汉路步行街")
            self.assertEqual(short, visual.call_args.args)
            self.assertEqual([url.rsplit("/", 1)[-1] for url, _ in short[2]], ["A", "B"])

    def test_blocks_transport_by_code_and_by_name(self):
        for name in ("徐家汇(地铁站)", "徐家汇站(9号口)", "江汉路(A出口)", "夫子庙公交站", "栈桥(轮渡站)"):
            self.assertEqual(sight_score(dict(name=name, type="风景名胜")), 0)
        poi = dict(name="徐家汇", type="风景名胜", cityname="上海市", typecode="150500",
                   id="metro", location="121.4,31.2")
        self.assertEqual(_match_score(poi, "上海", "徐家汇"), 0)
        with patch("app.services.trip_inspector.find_attraction_place", return_value=poi):
            with self.assertRaises(ReviewError):
                verified_place("上海", "徐家汇", False)
        self.assertGreater(sight_score(dict(name="外滩", type="风景名胜", address="近某地铁站")), 0)

    def test_personal_preference_and_named_landmark_affect_ranking(self):
        _, req = draft()
        req.travelers = ["朋友"]
        rows = [dict(name=n, type=k, cityname=req.city, id=n, location="120,30")
                for n, k in [("古城步行街", "购物服务;特色商业街"), ("古城博物馆", "科教文化服务;博物馆"),
                             ("滨江公园", "风景名胜;公园广场;公园")]]
        with patch("app.services.travel_needs.search_amap_places", return_value=rows):
            req.preferences = ["历史文化"]
            self.assertEqual(candidates(req, [], Constraints(), None)[0]["地点"], "古城博物馆")
            req.preferences = ["自然风光"]
            self.assertEqual(candidates(req, [], Constraints(), None)[0]["地点"], "滨江公园")
            named = Constraints(required=["古城步行街"])
            self.assertEqual(candidates(req, [], named, None)[0]["地点"], "古城步行街")

    def test_unrelated_shops_and_buildings_stay_out_of_the_catalog(self):
        _, req = draft()
        rows = [dict(name=n, type=k, cityname=req.city, id=n, location="120,30")
                for n, k in [("公园站", "交通设施服务;公交车站"), ("步行街", "购物服务;特色商业街"),
                             ("某智能生活馆•某地步行街", "购物服务;购物相关场所"), ("楼宇", "商务住宅;楼宇;商务写字楼"),
                             ("长江路历史文化大街(南京1912街区店)", "购物服务;特色商业街"),
                             ("商场", "购物服务;商场;购物中心"), ("城市博物馆", "科教文化服务;博物馆")]]
        with patch("app.services.travel_needs.search_amap_places", return_value=rows):
            self.assertEqual([r["地点"] for r in candidates(req, [], Constraints(), None)], ["城市博物馆"])
            req.preferences = ["购物"]
            self.assertIn("商场", [r["地点"] for r in candidates(req, [], Constraints(), None)])


class AlternativeTests(InspectorFixture):
    def test_failed_site_does_not_discard_verified_peers(self):
        plan, req = draft("ABC")
        inspector = TripInspector()
        def lookup(city, name, photos):
            if name == "B":
                return {"poi_id": "B"}
            raise ReviewError(name + "未核实")
        with patch("app.services.trip_inspector.verified_place", side_effect=lookup):
            with self.assertRaises(ReviewError):
                inspector.review(plan, req)
        self.assertEqual(inspector.unavailable, {"A", "C"})
        self.assertEqual(set(inspector.places), {"B"})

    def test_replanning_skips_failed_optional_stops_and_preserves_must_see(self):
        from app.services.alternative_plans import alternative_plans
        _, req = draft()
        catalog = [{"地点": n, "坐标": f"120.{i},30", "类别": "公园"} for i, n in enumerate("ABCDE")]
        rejected = set()
        options = alternative_plans(req, Constraints(required=["A"]), [], catalog, rejected)
        first = next(options)
        self.assertEqual({a.name for a in first.days[0].attractions}, {"A", "B", "C"})
        rejected.update({"A", "B"})
        second = next(options)
        self.assertEqual({a.name for a in second.days[0].attractions}, {"A", "C", "D"})

    def test_recheck_street_uses_only_visually_accepted_images(self):
        from app.services import photo_ranking as vision
        photo = "https://aos-comment.amap.com/fake-street.jpg"
        with patch.object(vision, "_rank", side_effect=[((), "Street"), ((), "")]) as rank:
            self.assertEqual(vision.rank_amap_photos("测试", "示例步行街", ((photo, ""),)), ((), "Street"))
            self.assertEqual([c.args[-1] for c in rank.call_args_list], ["amap", "amap_bytes"])


class PeriodTests(InspectorFixture):
    def test_night_stop_is_a_visit_not_just_dinner(self):
        plan, req = draft("CAB")
        d = plan.days[0]
        d.require_periods = True
        d.meals.append(Meal(type="snack", name="下午茶", estimated_cost=15))
        for item in d.attractions:
            item.weekly_hours = "18:00-22:00" if item.name == "C" else "09:00-17:00"
        day = TripInspector().review(plan, req).days[0]
        self.assertEqual([a.visit_period for a in day.attractions], ["早上", "下午", "晚上"])
        self.assertEqual(day.attractions[-1].name, "C")
        self.assertGreaterEqual(day.attractions[-1].visit_start, "18:00")
        self.assertEqual(len(day.meals), 3)
        self.assertLessEqual(day.used_minutes, FULL_DAY)
        self.assertLessEqual(day.end_time, "21:00")

    def test_no_daytime_museum_can_fill_evening(self):
        plan, req = draft("ABC")
        plan.days[0].require_periods = True
        for item in plan.days[0].attractions:
            item.weekly_hours = "09:00-17:00"
        with self.assertRaisesRegex(ReviewError, "晚上"):
            TripInspector().review(plan, req)

    def test_four_hours_include_return_and_exclude_just_one_meal(self):
        plan, req = draft("A")
        req.half_days = [1]
        plan.days[0].attractions[0].visit_duration = 170
        day = TripInspector().review(plan, req).days[0]
        self.assertEqual(len(day.meals), 1)
        self.assertEqual(day.meal_minutes, 60)
        self.assertEqual(day.used_minutes - day.meal_minutes, HALF_VISIT)
        day.attractions[0].visit_duration += 1
        self.assertIn("超时 1 分钟", TripInspector().review(plan).review_issues[0])

    def test_explicit_limits_override_default_three_periods(self):
        _, req = draft()
        self.assertTrue(full_program(req, Constraints()))
        self.assertFalse(full_program(req, Constraints(max_places=2)))
        req.free_text_input = "晚上回酒店休息"
        self.assertFalse(full_program(req, Constraints()))
