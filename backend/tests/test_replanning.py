"""规划入口只能交付完整且已通过核查的结果。测试地点、交通及模型均在本地模拟。"""
import json
from concurrent.futures import CancelledError
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.trip_planner_agent import MultiAgentTripPlanner
from app.api.routes.trip import router
from app.services.trip_inspector import ReviewError, TripInspector
from app.models.schemas import WeatherInfo, Constraints
from test_trip_inspector import InspectorFixture, draft

ACCEPT = '{"decision":"accept","issues":[]}'
REJECT = '{"decision":"revise","issues":["仅后台可见的退回原因"]}'


class ReplanningTests(InspectorFixture):
    def setUp(self):
        super().setUp()
        self.agent = MultiAgentTripPlanner.__new__(MultiAgentTripPlanner)
        self.agent.intent_agent = Mock()
        self.agent.intent_agent.run.return_value = '{}'
        self.agent.hotel_agent = Mock()
        self.agent.planner_agent = Mock()
        self.agent.reviewer_agent = Mock()
        self.plan, self.req = draft("AB")
        self.agent.planner_agent.run.return_value = draft("ABC")[0].model_dump_json()
        self.agent.reviewer_agent.run.return_value = ACCEPT
        self.catalog = [{"地点": s, "坐标": f"120.0{i},30", "类别": "公园"} for i, s in enumerate("CDE")]
        for name, value in [
            ("app.agents.trip_planner_agent.candidates", Mock(return_value=self.catalog)),
            ("app.agents.trip_planner_agent.get_amap_service", Mock(return_value=Mock(get_weather=lambda _: []))),
            ("app.api.routes.trip.get_trip_planner_agent", Mock(return_value=self.agent)),
        ]:
            change = patch(name, value)
            change.start()
            self.addCleanup(change.stop)
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app)

    def events(self, route="/trip/plan/stream", body=None):
        response = self.client.post(route, json=body or self.req.model_dump())
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/x-ndjson", response.headers["content-type"])
        self.assertNotIn("仅后台可见", response.text)
        self.assertNotIn("检查未通过", response.text)
        events = [json.loads(line) for line in response.text.splitlines() if line]
        self.assertEqual([item["stage"] for item in events[:-1]], ["searching", "planning", "checking"])
        self.assertTrue(all(len(item) == 1 for item in events))
        return events[-1]

    def test_three_rejections_continue_to_verified_map_alternative(self):
        self.agent.reviewer_agent.run.side_effect = [REJECT, REJECT, REJECT, ACCEPT]
        plan = self.events()["result"]["data"]
        self.assertEqual(self.agent.reviewer_agent.run.call_count, 4)
        self.assertEqual(self.agent.planner_agent.run.call_count, 3)
        self.assertIn("仅后台可见", self.agent.planner_agent.run.call_args.args[0])
        self.assertFalse(plan["adjustments"] or plan["review_issues"])
        self.assertEqual(plan["budget_limit"], self.req.budget_limit)
        self.assertLessEqual(plan["budget"]["total"], self.req.budget_limit)
        day = plan["days"][0]
        self.assertEqual(len(day["attractions"]), 3)
        self.assertEqual({a["poi_id"] for a in day["attractions"]}, set("CDE"))
        self.assertEqual(day["legs"][0]["origin"], day["hotel"]["name"])
        self.assertEqual(day["legs"][-1]["destination"], day["hotel"]["name"])
        self.assertEqual(len(day["legs"]), 4)
        self.assertEqual(day["meal_minutes"], 150)
        self.assertLessEqual(day["used_minutes"], day["available_minutes"])

    def test_rejected_map_alternative_also_goes_back_to_planner(self):
        self.agent.reviewer_agent.run.side_effect = [REJECT] * 4 + [ACCEPT]
        plan = self.events()["result"]["data"]
        self.assertEqual(self.agent.planner_agent.run.call_count, 4)
        self.assertEqual(self.agent.reviewer_agent.run.call_count, 5)
        self.assertIn("H → C", self.agent.planner_agent.run.call_args.args[0])
        self.assertFalse(plan["adjustments"] or plan["review_issues"])

    def test_explicit_pair_uses_time_limit_only_in_light_rain(self):
        self.plan.weather_info = [WeatherInfo(date=self.plan.start_date, day_weather="小雨")]
        self.plan.constraints = Constraints(required=["A", "B"], min_places=2)
        for stop in self.plan.days[0].attractions:
            stop.exposure = "户外"
        plan = TripInspector().review(self.plan, self.req)
        self.assertEqual([a.visit_duration for a in plan.days[0].attractions], [45, 45])
        plan.weather_info[0].day_weather = "暴雨"
        with self.assertRaisesRegex(ReviewError, "室内"):
            TripInspector().review(plan, self.req)

    def test_manual_edit_is_not_reordered_or_sent_to_planner(self):
        self.plan.original_request = self.req
        self.plan.constraints.required = ["C"]
        self.plan.days[0].attractions.reverse()
        response = self.client.post("/trip/review", json=self.plan.model_dump())
        self.assertNotIn("缺少指定景点", response.text)
        self.assertFalse(response.json()["success"])
        self.assertEqual(response.json()["data"]["days"][0]["description"], "H → B → A → H")
        self.agent.planner_agent.run.assert_not_called()

    def test_bad_drafts_can_recover_without_relaxing_request(self):
        self.req.half_days = [1]
        self.req.free_text_input = "只去C一个景点"
        self.agent.intent_agent.run.return_value = '{"required":["C"]}'
        self.agent.planner_agent.run.return_value = 'bad json'
        self.assertEqual(self.events()["result"]["data"]["days"][0]["description"], "H → C → H")

    def test_request_and_audit_retry_without_rejecting_valid_route(self):
        self.agent.planner_agent.run.side_effect = [TimeoutError(), draft("ABC")[0].model_dump_json()]
        self.agent.reviewer_agent.run.side_effect = ['bad json', ACCEPT]
        result = self.events()["result"]
        self.assertTrue(result["success"])
        self.assertEqual(self.agent.planner_agent.run.call_count, 2)
        self.assertEqual(self.agent.reviewer_agent.run.call_count, 2)

    def test_regeneration_carries_previous_and_new_budget(self):
        self.plan.original_request = self.req
        self.agent.reviewer_agent.run.side_effect = [REJECT, ACCEPT]
        terminal = self.events("/trip/replan/stream", {
            "plan": self.plan.model_dump(), "changes": "预算调为900元", "budget_limit": 900})
        updated = terminal["result"]["data"]
        self.assertEqual(updated["original_request"]["revisions"], ["预算调为900元"])
        self.assertEqual(updated["budget_limit"], 900)
        self.assertNotEqual(self.req.budget_limit, 900)

    def test_failed_candidate_not_exposed_by_either_api(self):
        with patch("app.agents.trip_planner_agent.TripInspector.review",
                   side_effect=ReviewError("仅后台可见的错误信息")):
            self.assertEqual(set(self.events()), {"error"})
            response = self.client.post("/trip/plan", json=self.req.model_dump())
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("仅后台可见", response.text)
        self.assertNotIn("检查", response.text)
        self.assertNotIn("data", response.json())
        self.agent.reviewer_agent.run.assert_not_called()

    def test_identical_route_and_reworded_rejections_cannot_loop_forever(self):
        self.catalog[:] = [{"地点": "A"}, {"地点": "B"}]
        replies = iter(json.dumps({"decision": "revise", "issues": [f"同一问题描述{i}"]})
                       for i in range(10))
        self.agent.reviewer_agent.run.side_effect = replies
        self.assertEqual(set(self.events()), {"error"})
        self.assertLess(self.agent.reviewer_agent.run.call_count, 10)

    def test_disconnect_stops_further_retries(self):
        def progress(stage):
            if stage == "checking":
                raise CancelledError()
        with self.assertRaises(CancelledError):
            self.agent.plan_trip(self.req, progress=progress)
        self.agent.planner_agent.run.assert_called_once()
        self.agent.reviewer_agent.run.assert_not_called()

    def test_multi_day_fallback_keeps_meals_and_no_duplicate_stops(self):
        _, req = draft("AB", nights=True)
        req.half_days = [2]
        self.req = req
        self.catalog.append({"地点": "F", "坐标": "120.05,30", "类别": "公园"})
        self.agent.planner_agent.run.return_value = "{}"
        plan = self.events()["result"]["data"]
        self.assertEqual(len(plan["days"]), 2)
        self.assertEqual([d["meal_minutes"] for d in plan["days"]], [150, 60])
        stops = [a["poi_id"] for d in plan["days"] for a in d["attractions"]]
        self.assertEqual(len(stops), len(set(stops)))
        self.assertEqual(len({d["hotel"]["name"] for d in plan["days"]}), 1)
