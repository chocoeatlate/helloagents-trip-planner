"""隔离模型与高德的回归测试。真实请求由本地环境单独验证。"""
import json
from unittest.mock import Mock, patch
from unittest import TestCase

from app.agents.trip_planner_agent import MultiAgentTripPlanner
from app.api.routes.trip import replan_trip
from app.models.schemas import Constraints, WeatherInfo, ReplanRequest
from app.services.dining import restaurant_choices
from app.services.timetable import windows, weather_level, hours_for
from app.services.travel_needs import apply_revisions, parse_intent, search_terms
from app.services.trip_inspector import TripInspector, ReviewError
from test_trip_inspector import InspectorFixture, draft, location, shop


class ScheduleTests(InspectorFixture):
    def test_five_stops_and_no_duplicate_time_on_review(self):
        plan, req = draft("ABCDE")
        result = TripInspector().review(plan, req)
        for _ in range(2):
            day = result.days[0]
            self.assertEqual(len(day.attractions), 5)
            self.assertEqual([m.minutes for m in day.meals], [30, 60, 60])
            self.assertGreaterEqual(day.meals[-1].start_time, "17:00")
            self.assertEqual(len(day.legs), 6)
            self.assertEqual(day.used_minutes, sum(l.minutes for l in day.legs) + 300 + 150 + day.wait_minutes)
            self.assertLessEqual(day.used_minutes, 720)
            result = TripInspector().review(result)

    def test_when_time_is_short_keep_preferred_theme(self):
        plan, req = draft("ABC")
        req.half_days = [1]
        req.preferences = ["艺术"]
        inspector = TripInspector()
        inspector.places["A"] = dict(location=location("A"), poi_id="A", poi_type="美术馆")
        plan.days[0].attractions[0].weekly_hours = "09:00-17:00"
        for a in plan.days[0].attractions:
            a.visit_duration = 90
        day = inspector.review(plan, req).days[0]
        self.assertIn("A", [a.name for a in day.attractions])

    def test_three_short_stops_fit_afternoon(self):
        plan, req = draft("ABC")
        req.half_days, req.revisions = [1], ["第一天下午半天"]
        for a in plan.days[0].attractions:
            a.visit_duration = 40
        day = TripInspector().review(plan, req).days[0]
        self.assertEqual([day.start_time, day.meal_minutes, len(day.attractions)], ["13:00", 60, 3])
        self.assertEqual(day.used_minutes, 250)
        self.assertEqual(day.end_time, "17:10")

    def test_entry_cutoff_and_closed_day(self):
        plan, req = draft("A")
        sight = plan.days[0].attractions[0]
        sight.weekly_hours = "周日闭馆;周一至周六 09:00-17:00"
        with self.assertRaisesRegex(ReviewError, "闭馆"):
            TripInspector().review(plan, req)
        sight = plan.days[0].attractions[0]
        sight.weekly_hours = "09:00-17:00 最晚入馆 10:00"
        with self.assertRaisesRegex(ReviewError, "往返"):
            TripInspector().review(plan, req)
        sight = plan.days[0].attractions[0]
        sight.weekly_hours = "10:30-18:00"
        day = TripInspector().review(plan, req).days[0]
        self.assertEqual(day.attractions[0].visit_start, "10:30")
        self.assertGreaterEqual(day.wait_minutes, 25)

    def test_museum_requires_hours_and_public_notice_has_priority(self):
        plan, req = draft("A")
        a = plan.days[0].attractions[0]
        a.official_name = "上海四行仓库抗战纪念馆"
        a.poi_id = "B0GKOS77AU"
        self.assertEqual(hours_for(a, "2026-12-22"), ((540, 990, 960),))
        self.assertEqual(hours_for(a, "2026-12-21"), ())
        # 不允许同名的另一条 POI 复用公告。
        with self.assertRaisesRegex(ReviewError, "开放时段"):
            TripInspector().review(plan, req)

    def test_rain_and_severe_weather(self):
        plan, req = draft("AB")
        a, b = plan.days[0].attractions
        a.exposure = b.exposure = "户外"
        plan.weather_info = [WeatherInfo(date=plan.start_date, day_weather="阵雨")]
        with self.assertRaisesRegex(ReviewError, "户外"):
            TripInspector().review(plan, req)
        plan.days[0].attractions[1].exposure = "室内"
        plan.weather_info[0].day_weather = "暴雨"
        with self.assertRaisesRegex(ReviewError, "室内"):
            TripInspector().review(plan, req)
        plan.days[0].attractions[0].exposure = "室内"
        self.assertIn("暴雨", TripInspector().review(plan, req).days[0].weather_note)

    def test_edit_cannot_lose_required_sight_or_add_exclusion(self):
        plan, req = draft("AB")
        plan.constraints = Constraints(required=["B"], min_places=2)
        TripInspector().review(plan, req)
        plan.days[0].attractions.pop()
        plan.constraints.excluded = ["A"]
        TripInspector().review(plan)
        self.assertEqual(len(plan.review_issues), 3)

    def test_reviewer_can_force_second_draft(self):
        plan, req = draft("ABC")
        req.travelers = ["情侣"]
        req.preferences = ["艺术"]
        agent = MultiAgentTripPlanner.__new__(MultiAgentTripPlanner)
        agent.hotel_agent, agent.intent_agent = Mock(), Mock()
        agent.planner_agent, agent.reviewer_agent = Mock(), Mock()
        agent.planner_agent.run.return_value = plan.model_dump_json()
        agent.reviewer_agent.run.side_effect = [
            '{"decision":"revise","issues":["重新核对餐食"]}', '{"decision":"accept","issues":[]}']
        with patch("app.agents.trip_planner_agent.candidates", return_value=[{}]), patch(
            "app.agents.trip_planner_agent.get_amap_service"
        ) as amap:
            amap.return_value.get_weather.return_value = []
            agent.plan_trip(req)
        self.assertEqual(agent.reviewer_agent.run.call_count, 2)
        self.assertIn("重新核对餐食", agent.planner_agent.run.call_args.args[0])
        facts = json.loads(agent.reviewer_agent.run.call_args.args[0])
        self.assertEqual(facts["输入"], req.model_dump())
        self.assertGreater(facts["人均费用"]["total"], 0)


class InputTests(TestCase):
    def test_season_weekday_and_latest_admission(self):
        raw = "11月1日-3月31日 周二至周日 09:00-17:00 停止入场16:00;4月1日-10月31日 周二至周日 08:00-18:00"
        self.assertEqual(windows(raw, "2026-12-22"), ((540, 1020, 960),))
        self.assertEqual(windows(raw, "2026-12-21"), ())
        self.assertEqual(windows(raw, "2026-06-13"), ((480, 1080, 1080),))
        self.assertIsNone(windows("", "2026-12-22"))
        self.assertEqual(weather_level(WeatherInfo(date="2026-08-02", day_temp=39)), 2)

    def test_all_terms_and_profiles(self):
        _, req = draft()
        req.travelers = ["亲子", "朋友", "情侣", "有老人"]
        req.preferences = ["历史文化", "自然风光", "美食", "购物", "艺术", "休闲"]
        terms = search_terms(req, [], Constraints(required=["外滩"]))
        self.assertTrue({"外滩", "历史古迹", "风景名胜", "美食街", "购物中心", "美术馆", "公园",
                         "博物馆", "科技馆", "特色商业街"}.issubset(terms))

    def test_revised_mode_and_accommodation_are_not_prompt_only(self):
        _, req = draft()
        req.revisions = ["全程步行，住宿改成民宿", "改用自驾"]
        updated = apply_revisions(req)
        self.assertEqual((updated.transportation, updated.accommodation), ("自驾", "民宿"))
        self.assertEqual(req.transportation, "公共交通")

    def test_count_and_ungrounded_intent(self):
        _, req = draft()
        req.free_text_input = "安排四个顺路的景点，包含外滩，不能吃海鲜"
        agent = Mock()
        agent.run.return_value = '{"required":["外滩","输入未提到"],"avoid_food":["海鲜"]}'
        rules = parse_intent(agent, req)
        self.assertEqual(rules.required, ["外滩"])
        self.assertEqual((rules.min_places, rules.max_places), (4, 4))
        req.revisions = ["改成只保留两个景点"]
        self.assertEqual(parse_intent(agent, req).max_places, 2)

    def test_dining_profile_hours_and_seafood(self):
        _, req = draft()
        req.travelers = ["有老人"]
        rows = [shop("蟹黄面"), shop("午餐店", hours="11:00-12:20"), shop("普通店"), shop("家常菜")]
        with patch("app.services.dining.nearby_places", return_value=rows):
            result = restaurant_choices("测试城", location("A"), "lunch", 35, set(), req,
                                        Constraints(avoid_food=["海鲜"]), "12:00", 60, "2026-12-20")
        self.assertEqual([s.name for s in result], ["家常菜", "普通店"])

    def test_replan_preserves_conditions_without_mutating_previous(self):
        plan, req = draft()
        req.travelers = ["亲子", "有老人"]
        req.preferences = ["艺术", "历史文化"]
        req.free_text_input = "不吃辣"
        req.revisions = ["不去公园"]
        plan.original_request = req
        with patch("app.api.routes.trip.get_trip_planner_agent") as agent:
            agent.return_value.plan_trip.return_value = plan
            replan_trip(ReplanRequest(plan=plan, changes="多参观博物馆", budget_limit=1200))
            sent = agent.return_value.plan_trip.call_args
            self.assertEqual(sent.kwargs["previous"], plan)
            self.assertEqual(sent.args[0].revisions, ["不去公园", "多参观博物馆"])
            self.assertEqual(sent.args[0].budget_limit, 1200)
            self.assertEqual(sent.args[0].travelers, req.travelers)
            self.assertEqual(req.revisions, ["不去公园"])
            self.assertEqual(req.budget_limit, 2000)
