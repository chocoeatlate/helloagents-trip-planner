"""真实排程、校验和费用逻辑，地图、天气与模型在测试进程内替换。"""

import json
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from app.agents.trip_planner_agent import MultiAgentTripPlanner, _retry_call
from app.api.routes.trip import _revision
from app.models.journey import JourneyError
from app.models.schemas import (
    DestinationRequest,
    Location,
    ReplanRequest,
    TravelLeg,
    WeatherInfo,
)
from app.services import connections, journey_planner
from app.services.amap_service import MapUnavailable
from app.services.attraction_photos import PhotoSelection

MON, TUE = "2027-01-11", "2027-01-12"
MUSEUM, PARK, ART = "甲博物馆", "乙公园", "丙美术馆"


def request(start="09:00", end="18:00", overnight=False, storage=False, **args):
    stay = (
        dict(name="测试酒店", start=MON, end=TUE, nightly=200, early_storage=storage)
        if overnight
        else None
    )
    journey = dict(arrival_time=start, departure_time=end, no_stay=not overnight, stay=stay)
    journey.update(args)
    return DestinationRequest(
        city="测试市",
        start_date=MON,
        end_date=TUE if overnight else MON,
        travel_days=2 if overnight else 1,
        journey=journey,
        transportation="步行",
        accommodation="经济型酒店",
    )


def leg(city, left, right, *args):
    return TravelLeg(
        origin=left.name,
        destination=right.name,
        minutes=12,
        distance_m=700,
        mode="步行",
        cost=0,
        cost_basis="测试步行",
    )


class DestinationTests(unittest.TestCase):
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)

        def fake(target, **kw):
            return scope.enter_context(patch("app.services." + target, **kw))

        self.owner = object.__new__(MultiAgentTripPlanner)
        self.owner.intent_agent = Mock()
        self.owner.planner_agent = Mock()
        self.owner.reviewer_agent = Mock()
        self.owner.reviewer_agent.run.return_value = '{"decision":"accept","issues":[]}'
        self.hours = {MUSEUM: "09:00-17:00", PARK: "全天开放", ART: "09:00-17:00"}
        self.poi = fake(
            "trip_inspector.find_attraction_place",
            side_effect=lambda city, n: dict(
                id=n,
                name=n,
                location="120.1,30.1",
                type="风景名胜;公园" if n == PARK else "科教文化服务;博物馆",
            ),
        )
        self.photos = fake("trip_inspector.select_attraction_photos", return_value=PhotoSelection())
        fake("trip_inspector.weekly_hours", side_effect=lambda n: self.hours.get(n, ""))
        fake(
            "connections.locate",
            side_effect=lambda city, n, p: connections.Point(
                n,
                Location(longitude=120, latitude=30),
                n,
                "住宿服务" if p == "酒店" else "交通设施服务",
                "",
                "酒店" if p == "酒店" else "机场" if "机场" in n else "火车站",
            ),
        )
        fake("connections.travel_leg", side_effect=leg)
        fake("trip_inspector.travel_leg", side_effect=leg)
        fake("dining.restaurant_choices", return_value=[])
        self.weather = fake("amap_service.get_amap_service").return_value.get_weather
        self.weather.return_value = []
        self.catalog = fake(
            "travel_needs.candidates",
            return_value=[{"地点": n, "类别": "风景名胜", "坐标": "120.1,30.1"} for n in self.hours],
        )
        fake("journey_planner.published_price", return_value=None)

    def generate(self, req, groups, required=()):
        if required and not req.free_text_input:
            req.free_text_input = "必须去" + "、".join(required)
        self.owner.intent_agent.run.return_value = json.dumps(dict(required=required))
        days = [
            dict(
                date=day,
                meals=[],
                attractions=[dict(name=n, visit_duration=60, ticket_price=0) for n in names],
            )
            for day, names in zip((MON, TUE), groups)
        ]
        self.owner.planner_agent.run.return_value = json.dumps(
            dict(city=req.city, start_date=req.start_date, end_date=req.end_date, days=days)
        )
        plan = journey_planner.plan_journey(self.owner, req, None, None, _retry_call)
        events = plan.journey["events"]
        self.assertTrue(
            all(
                plan.journey["arrival"] <= e["start"] < e["end"] <= plan.journey["departure"]
                for e in events
            )
        )
        self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(events, events[1:])))
        self.assertTrue(
            all(e["end"] <= plan.journey["sightseeing_until"] for e in events if e.get("poi_id"))
        )
        self.owner.reviewer_agent.run.assert_called()
        return plan

    def test_morning_wait_vs_confirmed_storage(self):
        for storage in (False, True):
            plan = self.generate(
                request(overnight=True, storage=storage, arrival_place="甲站"), [[PARK], [ART]]
            )
            events = plan.journey["events"]
            self.assertEqual(events[1]["leg"]["destination"], "测试酒店")
            self.assertEqual(
                events[2]["title"], "酒店寄存行李" if storage else "在酒店等候入住 · 行李随身"
            )
            self.assertEqual(plan.days[0].start_time, "09:52" if storage else "14:30")
            self.assertEqual(plan.hotel_nights, 1)

    def test_late_arrival_and_early_departure(self):
        plan = self.generate(request("19:00", "09:30", True, departure_place="乙机场"), [[], []])
        self.assertFalse(any(d.attractions for d in plan.days))
        self.assertEqual(plan.journey["deadline"], TUE + "T07:30")
        self.assertEqual(plan.days[0].meals[0].type, "dinner")
        with self.assertRaisesRegex(JourneyError, "夜间接待"):
            self.generate(request("23:00", "09:00", True), [[], []])

    def test_day_trip_without_hubs_photos_or_weather(self):
        self.weather.side_effect = TimeoutError
        self.photos.side_effect = TimeoutError
        p = self.generate(request(), [[MUSEUM]], [MUSEUM])
        self.assertIsNone(p.days[0].hotel)
        self.assertEqual(p.hotel_nights, 0)
        self.assertFalse(p.days[0].legs)
        self.assertFalse(p.days[0].attractions[0].photo_verified)
        self.assertIn("暂无", p.days[0].weather_note)

    def test_move_closed_required_and_swap(self):
        self.hours[MUSEUM] = "周一闭馆；周二至周日 09:00-17:00"
        p = self.generate(request(overnight=True, storage=True), [[MUSEUM], [PARK]], [MUSEUM])
        self.assertEqual(p.days[1].attractions[0].name, MUSEUM)
        self.assertEqual(p.days[0].attractions[0].name, PARK)
        self.assertIn("闭馆", "".join(p.journey["explanations"]))

    def test_closed_every_day_only_suggests(self):
        self.hours[MUSEUM] = "周一闭馆"
        req = request()
        with self.assertRaisesRegex(JourneyError, "闭馆.*丙美术馆"):
            self.generate(req, [[MUSEUM]], [MUSEUM])
        self.assertEqual(req.free_text_input, "必须去甲博物馆")
        self.owner.reviewer_agent.run.assert_not_called()

    def test_fixed_day_not_silently_changed(self):
        self.hours[MUSEUM] = "周一闭馆；周二 09:00-17:00"
        req = request(overnight=True, storage=True)
        req.free_text_input = "第一天上午必须去甲博物馆"
        with self.assertRaisesRegex(JourneyError, TUE):
            self.generate(req, [[MUSEUM], [PARK]], [MUSEUM])

    def test_open_later_reorder_and_wait(self):
        self.hours[MUSEUM] = "13:00-17:00"
        p = self.generate(request(), [[MUSEUM, PARK]], [MUSEUM])
        self.assertEqual([a.name for a in p.days[0].attractions], [PARK, MUSEUM])
        self.assertGreaterEqual(p.days[0].attractions[1].visit_start, "13:00")
        self.assertIn("调整了游览顺序", "".join(p.journey["explanations"]))

    def test_weather_moves_outdoor(self):
        self.weather.return_value = [
            WeatherInfo(date=MON, day_weather="暴雨"),
            WeatherInfo(date=TUE, day_weather="晴"),
        ]
        p = self.generate(request(overnight=True, storage=True), [[PARK], [MUSEUM]], [PARK])
        self.assertEqual(p.days[1].attractions[0].name, PARK)
        self.assertIn("暴雨", "".join(p.journey["explanations"]))

    def test_budget_overrun_and_unknown_prices(self):
        req = request(overnight=True)
        req.budget_limit = 150
        with self.assertRaisesRegex(JourneyError, "住宿.*200.*150"):
            self.generate(req, [[PARK], [MUSEUM]])
        self.assertEqual(req.budget_limit, 150)
        req.journey.stay.nightly = None
        req.budget_limit = 900
        p = self.generate(req, [[PARK], [MUSEUM]])
        costs = p.journey["costs"]
        self.assertIn("住宿", costs["unknown"])
        self.assertIsNone(next(line for line in costs["lines"] if line["category"] == "hotel")["group"])
        self.assertIn(MUSEUM, "".join(costs["unknown"]))

    def test_no_model_ticket_used_in_budget(self):
        req = request()
        req.budget_limit = 150
        raw = json.dumps(
            dict(
                city=req.city,
                start_date=MON,
                end_date=MON,
                days=[
                    dict(
                        date=MON,
                        meals=[],
                        attractions=[dict(name=MUSEUM, visit_duration=80, ticket_price=9999)],
                    )
                ],
            )
        )
        self.owner.planner_agent.run.side_effect = [raw]
        plan = self.generate(req, [[MUSEUM]], [MUSEUM])
        self.assertIsNone(plan.days[0].attractions[0].ticket_price)
        ticket = next(r for r in plan.journey["costs"]["lines"] if r["category"] == "tickets")
        self.assertIsNone(ticket["group"])
        self.assertIn(MUSEUM, "".join(plan.journey["costs"]["unknown"]))

    def test_appointment_before_lunch(self):
        req = request("11:45", "17:00")
        req.free_text_input = "中午十二点去甲博物馆，参观一小时"
        plan = self.generate(req, [[MUSEUM]], [MUSEUM])
        self.assertEqual(plan.days[0].attractions[0].visit_start, "12:00")
        self.assertEqual(plan.days[0].meals[0].start_time, "13:00")

    def test_brief_requested_visit_fits_short_window(self):
        req = request("10:00", "12:30")
        req.free_text_input = "必须去乙公园，游玩45分钟"
        p = self.generate(req, [[PARK]])
        self.assertEqual(p.days[0].attractions[0].visit_end, "10:45")
        self.assertTrue(p.journey["explanations"])

    def test_no_matches_distinct_from_service_failure(self):
        self.catalog.return_value = []
        with self.assertRaisesRegex(JourneyError, "暂未查到"):
            self.generate(request(), [[]])
        self.catalog.side_effect = MapUnavailable("private")
        with self.assertRaisesRegex(JourneyError, "服务暂时不可用"):
            self.generate(request(), [[]])
        self.owner.intent_agent.run.side_effect = TimeoutError("secret")
        with self.assertRaisesRegex(JourneyError, "规划服务暂时不可用"):
            self.generate(request(), [[]])

    def test_edit_rechecks_must_visit_and_new_deadline(self):
        original = self.generate(request(), [[PARK]], [PARK])
        edited = original.model_copy(deep=True)
        edited.days[0].attractions = []
        with self.assertRaisesRegex(JourneyError, "指定景点"):
            self.owner.review_journey(edited)
        revised = _revision(
            ReplanRequest(plan=original, changes="提前离开", journey=request(end="10:00").journey)
        )
        with self.assertRaisesRegex(JourneyError, "没有足够"):
            self.generate(revised, [[PARK]], [PARK])
        self.assertEqual(original.original_request.journey.departure_time, "18:00")

    def test_clock_duration_and_pace(self):
        req = request("08:00", "21:00")
        req.free_text_input = "每天十点以后出发，晚上七点之前回酒店，必须去甲博物馆，甲博物馆参观两小时"
        req.pace = "轻松"
        p = self.generate(req, [[MUSEUM, PARK, ART]], [MUSEUM])
        self.assertEqual(p.days[0].start_time, "10:00")
        self.assertLessEqual(p.days[0].end_time, "19:00")
        self.assertEqual(next(a.visit_duration for a in p.days[0].attractions if a.name == MUSEUM), 120)
        self.assertLessEqual(len(p.days[0].attractions), 2)
        self.assertTrue(any(e["title"] == "休息" for e in p.journey["events"]))
        edited = p.model_copy(deep=True)
        next(a for a in edited.days[0].attractions if a.name == MUSEUM).visit_duration = 30
        with self.assertRaisesRegex(JourneyError, "120"):
            self.owner.review_journey(edited)

    def test_duration_with_comma_and_decimal(self):
        req = request()
        req.free_text_input = "必须去甲博物馆，参观1.5小时，下午去乙公园"
        plan = self.generate(req, [[PARK, MUSEUM]], [MUSEUM, PARK])
        items = {a.name: a for a in plan.days[0].attractions}
        self.assertEqual(items[MUSEUM].visit_duration, 90)
        self.assertGreaterEqual(items[PARK].visit_start, "12:00")

    def test_excluded_and_missing_mandatory_in_draft(self):
        req = request()
        req.free_text_input = "必须去甲博物馆，不去乙公园"
        p = self.generate(req, [[PARK]])
        self.assertEqual([a.name for a in p.days[0].attractions], [MUSEUM])
        req.free_text_input = "必须去甲博物馆，不去甲博物馆"
        with self.assertRaisesRegex(JourneyError, "必去和排除"):
            self.generate(req, [[ART]])

    def test_only_means_only(self):
        req = request()
        req.free_text_input = "只去甲博物馆"
        p = self.generate(req, [[MUSEUM, PARK, ART]], [MUSEUM])
        self.assertEqual([a.name for a in p.days[0].attractions], [MUSEUM])

    def test_unverified_hours_are_not_closed(self):
        self.hours[MUSEUM] = ""
        with self.assertRaisesRegex(JourneyError, "未查到可靠开放时间") as ctx:
            self.generate(request(), [[MUSEUM]], [MUSEUM])
        self.assertNotIn("均闭馆", str(ctx.exception))

    def test_last_entry_clock(self):
        self.hours[MUSEUM] = "09:00-18:00 最晚入场 14:00"
        with self.assertRaisesRegex(JourneyError, "最晚入场时间 14:00"):
            self.generate(request("15:00", "21:00"), [[MUSEUM]], [MUSEUM])

    def test_no_false_replacement_on_failed_route(self):
        with patch("app.services.trip_inspector.travel_leg", side_effect=ValueError("no route")):
            with self.assertRaisesRegex(JourneyError, "路线"):
                self.generate(request(), [[PARK, ART]], [PARK, ART])

    def test_pace_changes_activity_and_rests(self):
        req = request("08:00", "21:00")
        days = [[MUSEUM, PARK, ART]]
        req.pace = "充实"
        full = self.generate(req, days)
        req.pace = "轻松"
        req.travelers = ["有老人"]
        slow = self.generate(req, days)
        self.assertLess(len(slow.days[0].attractions), len(full.days[0].attractions))

        def rest(p):
            e = next(e for e in p.journey["events"] if e["title"] == "休息")
            return connections.minutes(
                connections.datetime.fromisoformat(e["start"]),
                connections.datetime.fromisoformat(e["end"]),
            )

        self.assertGreater(rest(slow), rest(full))
