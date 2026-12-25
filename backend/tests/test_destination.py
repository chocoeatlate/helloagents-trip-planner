"""真实排程、校验和费用逻辑，地图、天气与模型在测试进程内替换。"""

import json
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

from app.agents.trip_planner_agent import MultiAgentTripPlanner, _retry_call
from app.api.routes.trip import _revision
from app.models.journey import HubSelection, JourneyError
from app.models.schemas import (
    CustomPreferences,
    DestinationRequest,
    Hotel,
    Location,
    ReplanRequest,
    TravelLeg,
    WeatherInfo,
)
from app.services import connections, journey_planner
from app.services.amap_service import MapUnavailable, OpeningHours
from app.services.attraction_photos import PhotoSelection
from app.services.dining import restaurant_choices
from app.services.travel_needs import candidates, parse_intent

MON, TUE = "2027-01-11", "2027-01-12"
MUSEUM, PARK, ART = "甲博物馆", "乙公园", "丙美术馆"


def request(start="09:00", end="18:00", overnight=False, **args):
    journey = dict(arrival_time=start, departure_time=end, no_stay=not overnight)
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
        self.owner.hotel_agent = Mock()
        self.hotel = Hotel(
            name="测试酒店",
            estimated_cost=200,
            type="经济型酒店",
            poi_type="住宿服务;酒店",
            poi_id="测试酒店",
            location=Location(longitude=120, latitude=30),
        )
        self.recommend = fake("journey_planner.recommend_hotels", return_value=[self.hotel])
        fake("journey_planner.nearby_places", return_value=[])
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
        fake("trip_inspector.opening_hours", side_effect=lambda ids: {
            uid: OpeningHours(self.hours.get(uid, ""), MON, "") for uid in ids
        })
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
        self.assertEqual(events[0]["start"], plan.journey["arrival"])
        self.assertEqual(events[-1]["end"], plan.journey["departure"])
        self.assertTrue(all(a["end"] == b["start"] for a, b in zip(events, events[1:])))
        self.assertTrue(
            all(e["end"] <= plan.journey["sightseeing_until"] for e in events if e.get("poi_id"))
        )
        self.owner.reviewer_agent.run.assert_called()
        return plan

    def test_morning_arrival_does_not_block_sights_until_checkin(self):
        plan = self.generate(request(overnight=True, arrival_place="甲站"), [[PARK], [ART]])
        self.recommend.assert_called_once()
        events = plan.journey["events"]
        self.assertEqual(events[1]["leg"]["destination"], "测试酒店")
        self.assertEqual(events[2]["start"], events[1]["end"])
        self.assertEqual(events[2]["leg"]["destination"], PARK)
        self.assertEqual(plan.days[0].start_time, "09:27")
        self.assertLess(plan.days[0].attractions[0].visit_start, "12:00")
        self.assertEqual(plan.journey["hotel_arrival"], MON + "T09:27")
        self.assertEqual(plan.hotel_nights, 1)
        self.assertEqual(plan.days[1].hotel, plan.days[0].hotel)
        self.assertEqual(self.owner.review_journey(plan).days[0].hotel.name, "测试酒店")
        with self.assertRaisesRegex(ValueError, "stay"):
            request(overnight=True, stay={"name": "指定酒店"})

    def test_day_trip_keeps_both_transfers_and_hubs_in_agent_context(self):
        req = request("08:40", "17:00", no_stay=False, arrival_place="甲站", departure_place="乙机场")
        plan = self.generate(req, [[PARK]], [PARK])
        self.recommend.assert_not_called()
        self.assertTrue(req.journey.no_stay)
        self.assertIsNone(plan.days[0].hotel)
        events = plan.journey["events"]
        self.assertEqual(events[0]["end"], MON + "T08:55")
        self.assertEqual(events[-1]["start"], MON + "T15:00")
        self.assertTrue(any("附近自由活动" in e["title"] for e in events))
        self.assertEqual(events[-2]["end"], MON + "T15:00")
        self.assertEqual(
            [(l.origin, l.destination) for l in plan.days[0].legs], [("甲站", PARK), (PARK, "乙机场")]
        )
        for agent in (self.owner.intent_agent, self.owner.planner_agent):
            query = agent.run.call_args.args[0]
            for name in ("甲站", "乙机场"):
                self.assertIn(name, query)
        with self.assertRaisesRegex(JourneyError, "进站或值机"):
            self.generate(
                request("12:00", "14:00", arrival_place="甲站", departure_place="乙机场"), [[PARK]]
            )

    def test_last_day_hotel_return_rechecked_after_edits_and_replan(self):
        req = request(
            "08:10",
            "16:00",
            True,
            arrival_place="甲站",
            departure_place="乙站",
            policy={"hotel_id": "old", "checkin": "16:00"},
        )
        prev = self.generate(req, [[PARK], [ART]], [PARK, ART])
        self.assertNotIn("policy", req.journey.model_dump())
        revision = _revision(
            ReplanRequest(
                plan=prev,
                journey=req.journey.model_copy(update={"departure_time": "16:30"}),
                changes="稍晚离开",
            )
        )
        revised = journey_planner.plan_journey(self.owner, revision, prev, None, _retry_call)
        for x in (prev, self.owner.review_journey(prev), revised):
            events = x.journey["events"]
            self.assertFalse(
                any("寄存" in e["title"] or "入住" in e["title"] or "退房" in e["title"] for e in events)
            )
            self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(events, events[1:])))
            hops = [e for e in events if e.get("leg")]
            self.assertEqual(
                [(e["leg"]["origin"], e["leg"]["destination"]) for e in hops[-2:]],
                [(ART, "测试酒店"), ("测试酒店", "乙站")],
            )
            self.assertEqual(hops[-1]["start"], x.journey["hotel_departure"])
            self.assertLessEqual(hops[-1]["end"], x.journey["deadline"])
            self.assertLess(x.days[0].attractions[0].visit_start, "12:00")
        self.assertGreater(revised.journey["hotel_departure"], prev.journey["hotel_departure"])

    def test_estimates_use_verified_place_and_keep_manual_duration(self):
        from app.services.schedule_rules import estimate_visit

        req = request("08:30", "19:00")
        p = self.generate(req, [[MUSEUM, PARK]], [MUSEUM, PARK])
        by_name = {a.name: a for a in p.days[0].attractions}
        self.assertEqual(by_name[MUSEUM].visit_duration, 120)
        self.assertEqual(by_name[PARK].visit_duration, 60)
        self.assertIn("高德", by_name[MUSEUM].duration_basis)
        by_name[MUSEUM].visit_duration = 85
        edited = self.owner.review_journey(p)
        item = next(a for a in edited.days[0].attractions if a.name == MUSEUM)
        self.assertEqual((item.visit_duration, item.duration_basis), (85, "手动设置"))
        req.city = "北京市"
        item.official_name = "故宫博物院"
        self.assertIn("dpm.org.cn", estimate_visit(req, item)[2])
        item.official_name = "故宫博物院分馆"
        self.assertIsNone(estimate_visit(req, item)[2])

    def test_meal_suggestions_do_not_modify_route_or_budget(self):
        from app.services.dining import attach_dining

        req = request()
        p = self.generate(req, [[PARK]], [PARK])
        stops = p.days[0].legs.copy()
        self.assertTrue(all(m.area == PARK for m in p.days[0].meals))
        old_cost = p.budget.total
        shops = [
            dict(
                id=str(i),
                name=f"早餐面馆{i}",
                type="餐饮服务;中餐厅",
                cityname=req.city,
                location="120.101,30.1",
                biz_ext={
                    "rating": "4.7",
                    "cost": "20",
                    "open_time": "20:00-22:00" if i == 1 else "07:00-22:00",
                },
            )
            for i in range(5)
        ]
        shops[0]["location"] = "120.8,30.6"
        with (
            patch("app.services.dining.restaurant_choices", new=restaurant_choices),
            patch("app.services.dining.nearby_places", return_value=shops),
            patch("app.services.trip_routes.travel_leg", side_effect=AssertionError("无需查询餐厅路线")),
        ):
            attach_dining(req.city, p.days, req, p.constraints)
        for meal in p.days[0].meals:
            self.assertEqual({r.poi_id for r in meal.restaurants}, {"2", "3", "4"})
            self.assertEqual(meal.area, PARK)
        self.assertEqual(p.budget.total, old_cost)
        self.assertEqual(p.days[0].legs, stops)

    def test_late_arrival_and_early_departure(self):
        plan = self.generate(request("18:00", "09:30", True, departure_place="乙机场"), [[], []])
        self.assertFalse(any(d.attractions for d in plan.days))
        self.assertEqual(plan.journey["deadline"], TUE + "T07:30")
        self.assertEqual(plan.days[0].meals[0].type, "dinner")
        late = self.generate(request("23:00", "09:00", True), [[], []])
        self.assertFalse(any(d.attractions for d in late.days))
        self.assertIn("夜间到店", "".join(late.journey["notes"]))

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
        p = self.generate(request(overnight=True), [[MUSEUM], [PARK]], [MUSEUM])
        seed = self.recommend.call_args.args[0]
        self.assertEqual([[a.name for a in day.attractions] for day in seed.days], [[PARK], [MUSEUM]])
        self.assertTrue(all(day.hotel is None for day in seed.days))
        self.assertEqual(p.days[1].attractions[0].name, MUSEUM)
        self.assertEqual(p.days[0].attractions[0].name, PARK)
        self.assertIn("闭馆", "".join(p.journey["explanations"]))

    def enable_response_target(self, seconds=50):
        from time import monotonic
        from app.services.planning_time import response_target
        token = response_target.set(monotonic() + seconds)
        self.addCleanup(response_target.reset, token)
        self.enterContext(patch("app.services.travel_needs.search_sight_places", return_value=[]))

    def test_fast_review_keeps_checked_route_if_supplementary_model_times_out(self):
        self.enable_response_target(1)
        self.owner.reviewer_agent.run.side_effect = TimeoutError()
        plan = self.generate(request(overnight=True, arrival_place="甲站", departure_place="乙站"),
                             [[PARK], [ART]], [PARK])
        self.assertIn("未完成补充复核", plan.overall_suggestions)
        self.owner.reviewer_agent.run.assert_called_once()
        self.assertEqual(plan.days[0].attractions[0].official_name, PARK)
        self.assertTrue(plan.days[1].hotel)
        self.assertTrue(plan.days[1].legs)

    def test_fast_review_accepts_suggestions_but_replans_hard_conflicts(self):
        self.enable_response_target()
        self.owner.reviewer_agent.run.side_effect = [
            '{"decision":"revise","issues":["需核对指定时段"]}',
            '{"decision":"accept","issues":["可增加休息"]}',
        ]
        plan = self.generate(request(), [[PARK]], [PARK])
        self.assertEqual(self.owner.planner_agent.run.call_count, 2)
        self.assertEqual(plan.days[0].attractions[0].name, PARK)
        self.assertIn("需核对指定时段", self.owner.planner_agent.run.call_args.args[0])

    def test_soft_target_never_relaxes_closure_or_mandatory_sights(self):
        self.enable_response_target(0)
        self.hours[MUSEUM] = "周一闭馆"
        with self.assertRaisesRegex(JourneyError, "闭馆"):
            self.generate(request(), [[MUSEUM, PARK]], [MUSEUM])
        self.owner.reviewer_agent.run.assert_not_called()

    def test_access_looks_up_other_hotels_only_if_they_can_improve_score(self):
        access = connections.LocalAccess(request(overnight=True))
        access.option = Mock(side_effect=lambda h, rank: Mock(score=[75, 65, 135, 182][rank]))
        options = access.ordered_choices([0, 1, 2, 3])
        self.assertEqual(next(options).score, 65)
        self.assertEqual(access.option.call_count, 2)
        self.assertEqual([option.score for option in options], [75, 135, 182])

    def test_catalog_reuse_needs_unique_same_city_match_and_still_checks_hours(self):
        from app.services.travel_needs import SightCatalog
        self.hours["park"] = self.hours[PARK]
        row = dict(id="park", name=PARK, cityname="测试市", type="风景名胜;公园",
                   location="120.1,30.1", biz_ext={})
        for hits, lookups in [
            ({"park": row}, 0),
            ({"park": row, "other": dict(row, id="other")}, 1),
            ({"park": dict(row, cityname="其他市")}, 1),
        ]:
            self.poi.reset_mock()
            self.catalog.return_value = SightCatalog([{"地点": PARK}], {PARK: hits})
            plan = self.generate(request(), [[PARK]])
            self.assertEqual(self.poi.call_count, lookups)
            self.assertEqual(plan.days[0].attractions[0].weekly_hours, self.hours[PARK])

    def test_first_draft_timeout_retries_without_restarting_city_search(self):
        req = request(overnight=True, arrival_place="甲站", departure_place="甲站")
        draft = self.owner.planner_agent.run

        def respond(*args, **kwargs):
            if draft.call_count == 1:
                raise TimeoutError()
            return draft.return_value

        draft.side_effect = respond
        plan = self.generate(req, [[PARK], [ART]], [PARK])
        self.assertEqual(draft.call_count, 2)
        self.owner.intent_agent.run.assert_called_once()
        self.catalog.assert_called_once()
        self.owner.reviewer_agent.run.assert_called_once()
        self.assertTrue(plan.days[0].hotel)
        self.assertEqual(plan.days[0].attractions[0].official_name, PARK)

    def test_draft_timeout_uses_verified_candidates_and_still_reviews(self):
        self.owner.planner_agent.run.side_effect = TimeoutError()
        self.catalog.return_value = [
            {"地点": PARK, "类别": "风景名胜;公园广场;公园", "坐标": "120.1,30.1"}
        ]
        plan = self.generate(request(), [[PARK]], [PARK])
        self.assertEqual([a.official_name for a in plan.days[0].attractions], [PARK])
        self.poi.assert_called()
        self.assertEqual(self.owner.planner_agent.run.call_count, 3)

    def test_stream_can_defer_photos_but_not_review(self):
        req = request()
        self.generate(req, [[PARK]])
        self.photos.reset_mock()
        self.owner.reviewer_agent.reset_mock()
        plan = journey_planner.plan_journey(
            self.owner, req, None, None, _retry_call, defer_photos=True
        )
        self.assertTrue(plan.days[0].attractions)
        self.owner.reviewer_agent.run.assert_called_once()
        self.photos.assert_not_called()

    def test_reviewer_receives_full_timeline_and_any_different_leg(self):
        from app.services.travel_needs import _review_days

        plan = self.generate(request(overnight=True), [[PARK], [ART]])
        data = json.loads(self.owner.reviewer_agent.run.call_args.args[0])
        ref = data["当前方案"][0]["路段"][0]["详见时间线"]
        event = next(e for e in data["目的地时间线"]["events"] if e["start"] == ref and e.get("leg"))
        leg = plan.days[0].legs[0]
        self.assertEqual(event["leg"], leg.model_dump(mode="json"))
        leg.minutes += 5
        self.assertEqual(_review_days(plan)[0]["路段"][0]["minutes"], leg.minutes)

    def test_hotel_model_retry_keeps_the_same_verified_candidates(self):
        from app.services import hotel_selection

        req = request(overnight=True)
        plan = self.generate(req, [[PARK], [ART]])
        self.owner.hotel_agent.run.side_effect = [TimeoutError(), '{"0":{"price":200,"type":"经济型酒店"}}']
        row = (1, self.hotel.name, self.hotel.poi_type, self.hotel.location, "", "", "", self.hotel.poi_id)
        with patch.object(hotel_selection, "city_center", return_value=None), patch.object(
            hotel_selection, "_catalog", return_value=[row]
        ) as catalog:
            hotels = hotel_selection.recommend_hotels(
                plan, req, self.owner.hotel_agent, ask=lambda op: _retry_call(op, lambda: None)
            )
        catalog.assert_called_once()
        self.assertEqual(hotels[0].estimated_cost, 200)

    def test_photo_lookup_waits_for_review_and_only_searches_retained_sights(self):
        self.hours[MUSEUM] = "周一闭馆"
        photo = PhotoSelection(("https://images.unsplash.com/photo-verified",), "unsplash")

        def after_review(city, name):
            self.owner.reviewer_agent.run.assert_called()
            self.assertEqual(name, PARK)
            return photo

        self.photos.side_effect = after_review
        plan = self.generate(request(), [[MUSEUM, PARK]], [PARK])
        self.photos.assert_called_once()
        self.assertEqual(plan.days[0].attractions[0].photos, list(photo.urls))
        self.photos.reset_mock()
        self.owner.review_journey(plan)
        self.photos.assert_not_called()

    def test_nanjing_memorial_moves_to_open_day_even_without_map_hours(self):
        name = "侵华日军南京大屠杀遇难同胞纪念馆"
        req = request(overnight=True)
        req.city = "南京"
        self.poi.side_effect = lambda city, n: dict(
            id="B001905N9D" if n == name else n, name=n, location="118.74,32.04",
            type="风景名胜;风景名胜;纪念馆" if n == name else "风景名胜;公园",
        )
        plan = self.generate(req, [[name], [PARK]], ["南京大屠杀遇难同胞纪念馆"])
        self.assertEqual(plan.days[0].attractions[0].name, PARK)
        visit = plan.days[1].attractions[0]
        self.assertEqual(visit.official_name, name)
        self.assertTrue("08:30" <= visit.visit_start <= "16:30")
        self.assertLessEqual(visit.visit_end, "17:30")
        self.assertIn("19371213.com.cn/guide", visit.hours_source)

    def test_closed_every_day_only_suggests(self):
        self.hours[MUSEUM] = "周一闭馆"
        req = request()
        with self.assertRaisesRegex(JourneyError, "闭馆.*丙美术馆"):
            self.generate(req, [[MUSEUM]], [MUSEUM])
        self.assertEqual(req.free_text_input, "必须去甲博物馆")
        self.owner.reviewer_agent.run.assert_not_called()
        self.photos.assert_not_called()

    def test_date_limited_hours_do_not_override_map_hours_after_moving_a_visit(self):
        self.hours[MUSEUM] = "13:00-17:00"

        def dated_notice(item, day):
            if item.name == MUSEUM and day == MON:
                return ("周一闭馆；周二 09:00-17:00", "https://example.test/notice")
            return None

        with (
            patch("app.services.timetable.published_hours", side_effect=dated_notice),
            patch("app.services.journey_planner.published_hours", side_effect=dated_notice),
        ):
            plan = self.generate(request(overnight=True), [[MUSEUM], [PARK]], [MUSEUM])
        museum = next(a for a in plan.days[1].attractions if a.name == MUSEUM)
        self.assertGreaterEqual(museum.visit_start, "13:00")
        self.assertEqual(museum.weekly_hours, "13:00-17:00")
        self.assertFalse(museum.hours_source)

    def test_fixed_day_not_silently_changed(self):
        self.hours[MUSEUM] = "周一闭馆；周二 09:00-17:00"
        req = request(overnight=True)
        req.free_text_input = "第一天上午必须去甲博物馆"
        with self.assertRaisesRegex(JourneyError, TUE):
            self.generate(req, [[MUSEUM], [PARK]], [MUSEUM])

    def test_open_later_reorder_and_wait(self):
        self.hours[MUSEUM] = "13:00-17:00"
        p = self.generate(request(), [[MUSEUM, PARK]], [MUSEUM])
        self.assertEqual([a.name for a in p.days[0].attractions], [PARK, MUSEUM])
        self.assertGreaterEqual(p.days[0].attractions[1].visit_start, "13:00")
        self.assertIn("调整了游览顺序", "".join(p.journey["explanations"]))

    def test_hotel_agent_receives_sights_sorted_before_hotel_search(self):
        self.hours[MUSEUM] = "13:00-18:00"
        self.generate(request(overnight=True), [[MUSEUM, PARK], [ART]], [MUSEUM, PARK])
        draft = self.recommend.call_args.args[0]
        self.assertEqual([a.name for a in draft.days[0].attractions], [PARK, MUSEUM])
        self.assertIsNone(draft.days[0].hotel)

    def test_weather_moves_outdoor(self):
        self.weather.return_value = [
            WeatherInfo(date=MON, day_weather="暴雨", source="Open-Meteo"),
            WeatherInfo(date=TUE, day_weather="晴"),
        ]
        p = self.generate(request(overnight=True), [[PARK], [MUSEUM]], [PARK])
        self.weather.assert_called_once_with("测试市", MON, TUE)
        self.assertIn("Open-Meteo", p.days[0].weather_note)
        self.assertIn("暴雨", p.overall_suggestions)
        self.assertIn("测试酒店", p.overall_suggestions)
        self.assertIn("人均", p.overall_suggestions)
        self.assertEqual(p.days[1].attractions[0].name, PARK)
        self.assertIn("暴雨", "".join(p.journey["explanations"]))

    def test_verified_guide_and_reference_price_for_group(self):
        from app.services.ticket_prices import published_price

        req = request(people=2)
        req.city = "上海"
        self.hours["豫园"] = "09:00-17:00"
        with patch.object(journey_planner, "published_price", new=published_price):
            plan = self.generate(req, [["豫园"]], ["豫园"])
        sight = plan.days[0].attractions[0]
        self.assertIn("明代园林", sight.description)
        self.assertIn("shanghai.gov.cn", sight.ticket_source)
        ticket = next(r for r in plan.journey["costs"]["lines"] if r["category"] == "tickets")
        self.assertEqual((ticket["each"], ticket["group"]), (30, 60))
        self.assertEqual(published_price("上海", "上海博物馆（东馆）", MON)[0], 0)
        self.assertIsNone(published_price("上海", "历史博物馆", MON))
        self.assertIsNone(published_price("南京", "豫园", MON))

    def test_meal_windows_and_full_timeline_include_hotel_rest(self):
        req = request("07:40", "19:40", True, arrival_place="甲站", departure_place="乙站")
        req.pace = "轻松"
        plan = self.generate(req, [[MUSEUM], [PARK]], [MUSEUM, PARK])
        limits = {
            "breakfast": ("07:00", "09:00"),
            "lunch": ("11:00", "13:00"),
            "dinner": ("17:00", "19:00"),
        }
        for day in plan.days:
            expected = list(limits) if day.day_index else ["lunch", "dinner"]
            self.assertEqual([m.type for m in day.meals], expected)
            for meal in day.meals:
                start = connections.moment(day.date, meal.start_time)
                self.assertGreaterEqual(meal.start_time, limits[meal.type][0])
                self.assertLessEqual(
                    connections.plus(start, meal.minutes).strftime("%H:%M"), limits[meal.type][1]
                )
        events = plan.journey["events"]
        self.assertTrue(
            any(e["title"] == "酒店休息" and e["start"][:10] != e["end"][:10] for e in events)
        )
        self.assertTrue(
            any(
                e["title"] == "酒店休息或自由活动"
                and connections.minutes(
                    connections.datetime.fromisoformat(e["start"]),
                    connections.datetime.fromisoformat(e["end"]),
                )
                >= 90
                for e in events
            )
        )
        self.assertEqual(events[-2]["leg"]["origin"], self.hotel.name)
        self.assertEqual(events[-2]["end"], events[-1]["start"])
        self.assertFalse(any("余量" in e["title"] for e in events))

    def test_early_hub_route_checks_actual_departure(self):
        deadline = connections.moment(MON, "12:00")
        calls = []

        def query(at):
            calls.append(at.strftime("%H:%M"))
            duration = {"12:00": 20, "11:40": 25, "11:35": 25}[calls[-1]]
            return leg("", self.hotel, self.hotel).model_copy(update={"minutes": duration})

        start, route = connections.latest_departure(query, deadline, None)
        self.assertEqual(calls, ["12:00", "11:40", "11:35"])
        self.assertEqual(connections.plus(start, route.minutes), deadline)
        self.assertEqual(
            DestinationRequest.model_validate(dict(request().model_dump(), pace="特种兵")).pace, "充实"
        )

    def test_meals_are_budgeted_and_limited_by_travel_bounds(self):
        req = request("12:00", "18:10", people=2)
        plan = self.generate(req, [[PARK]], [PARK])
        meals = plan.days[0].meals
        self.assertEqual(
            [(m.type, m.minutes, m.estimated_cost) for m in meals],
            [("lunch", 60, 80), ("dinner", 70, 80)],
        )
        food = next(line for line in plan.journey["costs"]["lines"] if line["category"] == "food")
        self.assertEqual((food["each"], food["group"]), (160, 320))

    def test_hotel_ranking_prefers_city_center_with_multiday_coverage(self):
        from app.services.hotel_selection import proximity

        p = self.generate(request(overnight=True), [[PARK], [MUSEUM]])
        p.days[0].attractions[0].location = Location(longitude=120.0, latitude=30.0)
        p.days[1].attractions[0].location = Location(longitude=120.042, latitude=30.0)
        center = Location(longitude=120.02, latitude=30.0)
        edge = Location(longitude=120.001, latitude=30.0)
        central_score, _ = proximity(center, p.days, center)
        edge_score, _ = proximity(edge, p.days, center)
        self.assertGreater(central_score, edge_score)

    def test_landmark_class_and_rating_rank_before_generic_sights(self):
        req = request()
        rules = self.generate(req, [[PARK]]).constraints
        rows = [
            dict(
                id="regular",
                name="街心公园",
                type="风景名胜;公园广场",
                cityname=req.city,
                location="120.1,30.1",
                biz_ext={"rating": "4.1"},
            ),
            dict(
                id="landmark",
                name="府城古迹",
                type="风景名胜;国家级景点",
                cityname=req.city,
                location="120.2,30.2",
                biz_ext={"rating": "4.8"},
            ),
            dict(
                id="unknown",
                name="滨河绿地",
                type="风景名胜;公园广场",
                cityname=req.city,
                location="120.3,30.3",
            ),
        ]
        with patch("app.services.travel_needs.search_sight_places", return_value=rows) as search:
            result = candidates(req, [], rules, None, extra_terms=["风景名胜"])
        search.assert_called_once()
        self.assertEqual(result[0]["地点"], "府城古迹")
        self.assertEqual(result[0]["高德评分"], 4.8)
        self.assertNotIn("高德评分", next(row for row in result if row["地点"] == "滨河绿地"))

    def test_budget_overrun_and_unknown_prices(self):
        req = request(overnight=True)
        req.budget_limit = 150
        with self.assertRaisesRegex(JourneyError, "住宿.*200.*150"):
            self.generate(req, [[PARK], [MUSEUM]])
        self.assertEqual(req.budget_limit, 150)
        self.hotel.estimated_cost = None
        req.budget_limit = 900
        p = self.generate(req, [[PARK], [MUSEUM]])
        costs = p.journey["costs"]
        self.assertIn("住宿", costs["unknown"])
        self.assertIsNone(next(line for line in costs["lines"] if line["category"] == "hotel")["group"])
        self.assertIn(MUSEUM, "".join(costs["unknown"]))

    def test_no_model_ticket_used_in_budget(self):
        req = request()
        req.budget_limit = 180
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
        meal = plan.days[0].meals[0]
        self.assertEqual((meal.type, meal.start_time, meal.minutes), ("lunch", "11:45", 15))
        req = request("11:00", "17:00")
        req.free_text_input = "中午十一点半去甲博物馆，参观半小时"
        plan = self.generate(req, [[MUSEUM]], [MUSEUM])
        self.assertEqual(plan.days[0].attractions[0].visit_start, "11:30")
        self.assertEqual(plan.days[0].meals[0].start_time, "12:00")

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
            ReplanRequest(plan=original, changes="提前离开", journey=request(end="09:50").journey)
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

    def test_pace_changes_count_with_same_durations(self):
        from app.services.schedule_rules import estimate_visit, rest_minutes, target_count

        req = request("08:00", "21:00")
        results = []
        for pace in ("轻松", "适中", "充实"):
            draft = req.model_copy(update={"pace": pace})
            plan = self.generate(draft, [[MUSEUM, PARK, ART]])
            results.append((draft, plan))
        counts = [target_count(r, 600) for r, _ in results]
        self.assertLess(counts[0], counts[1])
        self.assertLess(counts[1], counts[2])
        self.assertLess(len(results[0][1].days[0].attractions), len(results[2][1].days[0].attractions))
        item = results[0][1].days[0].attractions[0]
        self.assertEqual(len({estimate_visit(r, item)[0] for r, _ in results}), 1)
        self.assertEqual(len({rest_minutes(r) for r, _ in results}), 1)
        self.assertEqual(
            len(
                {
                    tuple((m.type, m.minutes, m.estimated_cost) for m in p.days[0].meals)
                    for _, p in results
                }
            ),
            1,
        )

    def test_meals_follow_clock_and_trip_bounds(self):
        late = self.generate(request("20:05", "22:50"), [[]])
        self.assertFalse(late.days[0].meals)
        early = self.generate(request("08:50", "12:30"), [[PARK]], [PARK])
        [lunch] = early.days[0].meals
        self.assertLessEqual(lunch.start_time, "11:30")
        self.assertEqual(lunch.type, "lunch")
        self.assertFalse(any(e["title"].startswith("早餐") for e in early.journey["events"]))
        short = self.generate(request("17:40", "18:20"), [[]])
        self.assertFalse(short.days[0].meals)

    def test_last_day_dinner_depends_on_departure_after_hub_transfer(self):
        for departure, has_dinner in [("17:00", False), ("18:00", False), ("20:00", True)]:
            with self.subTest(departure=departure):
                req = request("09:00", departure, True, departure_place="乙站")
                plan = self.generate(req, [[PARK], [PARK]], [PARK])
                meals = plan.days[-1].meals
                self.assertEqual([m.type for m in meals], ["breakfast", "lunch"] + ["dinner"] * has_dinner)
                if has_dinner:
                    self.assertEqual(meals[-1].minutes, 70)
                    dinner_end = connections.plus(connections.moment(TUE, meals[-1].start_time), 70)
                    self.assertLessEqual(connections.stamp(dinner_end), plan.journey["events"][-2]["start"])
                food = next(line for line in plan.journey["costs"]["lines"] if line["category"] == "food")
                self.assertEqual(food["each"], 270 + 80 * has_dinner)

    def test_same_day_dinner_allows_for_route_to_departure_hub(self):
        def hub_leg(city, left, right, *args):
            route = leg(city, left, right, *args)
            return route.model_copy(update={"minutes": duration if right.name == "乙站" else 12})

        for duration, has_dinner in [(12, True), (90, False)]:
            with self.subTest(transfer_minutes=duration):
                with patch("app.services.trip_inspector.travel_leg", side_effect=hub_leg):
                    req = request("09:00", "20:00", departure_place="乙站")
                    plan = self.generate(req, [[PARK]], [PARK])
                self.assertEqual([m.type for m in plan.days[0].meals], ["lunch"] + ["dinner"] * has_dinner)
                self.assertEqual(plan.journey["events"][-2]["leg"]["minutes"], duration)

    def test_terminal_estimates_differ_by_station_and_flight_details(self):
        req = request()

        def point(name, category):
            return connections.Point(
                name, Location(longitude=120, latitude=30), name, "交通设施", "", category
            )

        self.assertEqual(connections.hub_estimate(point("甲站", "火车站"), req)[:2], (15, 35))
        self.assertEqual(connections.hub_estimate(point("上海虹桥站", "火车站"), req)[:2], (20, 45))
        airport = point("测试机场", "机场")
        self.assertEqual(connections.hub_estimate(airport, req)[:2], (40, 120))
        req.free_text_input = "离开时搭乘国内航班"
        self.assertEqual(connections.hub_estimate(airport, req)[:2], (40, 90))

    def test_charter_group_price_counts_each_date_once(self):
        req = request(overnight=True, arrival_place="甲站", departure_place="乙站", people=5)
        req.transportation = "包车"
        req.custom = CustomPreferences(charter_daily=600)

        def charter(*args):
            return leg(*args).model_copy(update={"mode": "包车", "cost": None})

        with (
            patch("app.services.trip_inspector.travel_leg", side_effect=charter),
            patch("app.services.connections.travel_leg", side_effect=charter),
        ):
            plan = self.generate(req, [[PARK], [ART]])
            self.assertGreater(len([e for e in plan.journey["events"] if "leg" in e]), 2)
            rows = [r for r in plan.journey["costs"]["lines"] if "包车" in r["label"]]
            self.assertEqual([r["group"] for r in rows], [1200])
            self.assertEqual(plan.budget.total_transportation, 240)
            req.custom.charter_daily = None
            unquoted = self.generate(req, [[PARK], [ART]])
            self.assertIn("市内包车", unquoted.journey["costs"]["unknown"])
            req.custom.charter_daily = 600
            req.budget_limit = 200
            with self.assertRaisesRegex(JourneyError, "包车"):
                self.generate(req, [[PARK], [ART]], [PARK, ART])

    def test_taxi_count_and_replan_clear_custom(self):
        req = request(people=5)
        req.transportation = "其他"
        req.custom = CustomPreferences(
            transportation="网约车", travelers="行动不便的长辈", preferences="必须去乙公园，喜欢园林"
        )

        def taxi(*args):
            return leg(*args).model_copy(update={"mode": "打车", "cost": 25})

        with patch("app.services.trip_inspector.travel_leg", side_effect=taxi):
            plan = self.generate(req, [[PARK, ART]])
            self.assertEqual(plan.days[0].legs[0].vehicles, 2)
            self.assertEqual(plan.budget.total_transportation, 10)
            self.assertEqual(plan.days[0].transportation, "打车")
            self.assertTrue(plan.constraints.profile.gentle)
            self.assertIn(PARK, plan.constraints.required)
            self.assertIn("园林", plan.constraints.profile.sights)
            self.assertEqual(self.owner.review_journey(plan).budget.total_transportation, 10)
            for agent in (self.owner.intent_agent, self.owner.planner_agent, self.owner.reviewer_agent):
                self.assertIn("网约车", agent.run.call_args.args[0])
                self.assertIn("行动不便的长辈", agent.run.call_args.args[0])
        newer = _revision(
            ReplanRequest(
                plan=plan, changes="调整同行", transportation="步行", custom=CustomPreferences()
            )
        )
        second = self.generate(newer, [[PARK, ART]])
        self.assertFalse(second.constraints.profile.gentle)
        self.assertEqual(second.days[0].transportation, "步行")
        self.assertEqual(second.budget.total_transportation, 0)
        self.assertEqual(plan.original_request.custom.transportation, "网约车")

    def test_unpriced_taxi_is_not_free(self):
        req = request(people=2)
        req.transportation = "打车"
        with patch(
            "app.services.trip_inspector.travel_leg",
            side_effect=lambda *a: leg(*a).model_copy(update={"mode": "打车", "cost": None}),
        ):
            plan = self.generate(req, [[PARK, ART]])
        costs = plan.journey["costs"]
        self.assertIn("打车", "".join(costs["unknown"]))
        self.assertIsNone(next(r for r in costs["lines"] if r["category"] == "city")["each"])

    def test_other_hotel_proximity_and_custom_pace(self):
        req = request(overnight=True)
        req.accommodation = "其他"
        req.custom = CustomPreferences(
            accommodation="地铁附近的公寓", travelers="轮椅使用者", preferences="素食"
        )
        near = self.hotel.model_copy(
            update=dict(name="近站公寓", poi_id="near", location=Location(longitude=120.01, latitude=30))
        )
        self.recommend.return_value = [self.hotel, near]

        def nearby(city, pos, types, *rest):
            return (
                [dict(type="交通设施服务;地铁站")]
                if pos.longitude == 120.01 and types.startswith("15")
                else []
            )

        with patch("app.services.journey_planner.nearby_places", side_effect=nearby):
            plan = self.generate(req, [[PARK], [MUSEUM, ART]])
        self.assertEqual(plan.days[0].hotel.name, "近站公寓")
        self.assertIn("公寓", plan.constraints.profile.hotels)
        self.assertIn("素食", plan.constraints.profile.dining)
        pause = next(e for e in plan.journey["events"] if e["title"] == "休息")
        self.assertEqual(
            connections.minutes(
                connections.datetime.fromisoformat(pause["start"]),
                connections.datetime.fromisoformat(pause["end"]),
            ),
            20,
        )

    def test_transport_rejects_unsupported_modes(self):
        req = request()
        req.transportation = "其他"
        req.custom = CustomPreferences(transportation="直升机")
        with self.assertRaisesRegex(JourneyError, "暂时无法可靠"):
            self.generate(req, [[PARK]])
        self.owner.planner_agent.run.assert_not_called()
        self.owner.intent_agent.run.assert_called_once()

    def test_map_cost_and_time_adapters(self):
        from app.services.trip_routes import _road, travel_leg

        _road.cache_clear()
        self.addCleanup(_road.cache_clear)
        from app.services.amap_service import AmapService

        other = self.hotel.model_copy(
            update=dict(name="另一地点", location=Location(longitude=120.02, latitude=30))
        )

        def query(path, **kwargs):
            if path == "v5/direction/bicycling":
                return {"route": {"paths": [dict(distance="6000", duration="1890")]}}
            if path == "v5/direction/driving":
                return {
                    "route": {
                        "taxi_cost": "22",
                        "paths": [dict(distance="6600", cost=dict(duration="601"))],
                    }
                }
            self.assertEqual(path, "direction/driving")
            return {"route": {"paths": [dict(distance="6600", duration="601", tolls="2")]}}

        with (
            patch("app.services.trip_routes.get_amap_service", return_value=object.__new__(AmapService)),
            patch("app.services.amap_service._amap_query", side_effect=query),
        ):
            actual = lambda mode: travel_leg("测试市", self.hotel, other, mode)
            self.assertEqual((actual("打车").minutes, actual("打车").cost), (19, 22))
            self.assertEqual((actual("骑行").minutes, actual("骑行").cost), (37, 3))
            self.assertEqual(actual("自带自行车").cost, 0)
            self.assertEqual((actual("包车").minutes, actual("包车").cost), (16, None))
            self.assertEqual((actual("自驾").minutes, actual("自驾").cost), (11, 8))

    def test_viewing_activity_is_not_an_extra_place(self):
        for text, extracted, expected in [
            ("想看升旗", ["升旗"], []),
            ("必须去看升旗", [], []),
            ("必须去天安门广场看升旗", ["升旗"], ["天安门广场"]),
            ("只去西湖看日落", ["西湖看日落"], ["西湖"]),
            ("必去日月潭、日出公园", [], ["日月潭", "日出公园"]),
        ]:
            with self.subTest(text=text):
                req = request()
                req.free_text_input = text
                agent = self.owner.intent_agent
                agent.run.return_value = json.dumps(dict(required=extracted))
                self.assertEqual(parse_intent(agent, req).required, expected)
                self.assertEqual(req.free_text_input, text)

    def test_sight_lookup_reuses_only_matching_successes(self):
        from app.services import amap_service as amap

        amap._sight_rows.cache_clear()
        self.addCleanup(amap._sight_rows.cache_clear)
        with patch.object(amap.time, "monotonic", return_value=10) as clock, patch.object(
            amap, "search_amap_places", side_effect=[[], [1], [2], [3], [4]]
        ) as lookup:
            search = amap.search_sight_places
            self.assertEqual(search("博物馆", "甲市"), [])
            self.assertEqual(search("博物馆", "甲市"), [1])
            self.assertEqual(search("博物馆", "甲"), [1])
            self.assertEqual(search("博物馆", "乙市"), [2])
            self.assertEqual(search("公园", "甲市"), [3])
            clock.return_value = 311
            self.assertEqual(search("博物馆", "甲市"), [4])
            self.assertEqual(lookup.call_count, 5)

    def test_intent_tags_affect_poi_ranking_but_cannot_invent_a_location(self):

        req = request()
        req.custom = CustomPreferences(preferences="喜欢音乐演出")
        self.owner.intent_agent.run.return_value = json.dumps(
            dict(profile=dict(tags=["剧院", "模型虚构门店"]))
        )
        rules = parse_intent(self.owner.intent_agent, req)
        self.assertEqual(rules.profile.sights, ["剧院"])
        rows = [
            dict(name=n, cityname="测试市", id=n, type="风景名胜", location="120,30")
            for n in ["公园乙", "城市剧院"]
        ]
        with patch("app.services.travel_needs.search_sight_places", return_value=rows) as lookup:
            result = candidates(req, [], rules, None)
        self.assertEqual(lookup.call_args_list[0].args[0], "剧院")
        self.assertEqual(result[0]["地点"], "城市剧院")
        self.assertNotIn("模型虚构门店", str(result))

    def test_custom_taxi_wait_changes_both_pickup_and_return(self):
        def taxi(*args):
            return leg(*args).model_copy(update={"mode": "打车", "cost": 25})

        req = request(overnight=True, arrival_place="甲站", departure_place="乙站", end="10:00")
        req.transportation = "其他"
        with (
            patch("app.services.trip_inspector.travel_leg", side_effect=taxi),
            patch("app.services.connections.travel_leg", side_effect=taxi),
        ):
            req.custom = CustomPreferences(transportation="网约车，等车预留15分钟")
            p = self.generate(req, [[PARK], []])
        hops = [e for e in p.journey["events"] if "leg" in e]
        self.assertEqual(len(hops), 4)
        self.assertTrue(all(e["leg"]["minutes"] == 19 for e in hops))
        self.assertEqual(p.budget.total_transportation, 100)
        self.assertLessEqual(hops[-1]["end"], p.journey["deadline"])

    def test_early_checkout_after_long_transfer_and_alternative_hotel(self):
        other = self.hotel.model_copy(
            update=dict(name="备选酒店", poi_id="备选酒店", estimated_cost=160)
        )
        self.hotel.estimated_cost = 800
        self.recommend.return_value = [self.hotel, other]
        req = request("15:00", "11:00", True, departure_place="乙站")
        req.budget_limit = 500

        def long_leg(*args):
            result = leg(*args)
            if result.destination == "乙站":
                result.minutes = 100
            return result

        with (
            patch("app.services.trip_inspector.travel_leg", side_effect=long_leg),
            patch("app.services.connections.travel_leg", side_effect=long_leg),
        ):
            plan = self.generate(req, [[PARK], []], [PARK])
        self.assertEqual(plan.days[0].hotel.name, "备选酒店")
        self.assertLessEqual(plan.budget.total, req.budget_limit)
        last = {e["title"]: e for e in plan.journey["events"]}
        self.assertLess(plan.journey["hotel_departure"], TUE + "T09:00")
        self.assertLessEqual(last["备选酒店 → 乙站"]["end"], TUE + "T10:25")

    def test_same_day_defaults_without_hotel(self):
        raw = request().model_dump()
        del raw["journey"]["no_stay"]
        self.assertTrue(DestinationRequest.model_validate(raw).journey.no_stay)

    def test_custom_restaurant_ranking(self):
        from app.services.custom_preferences import profile_for

        req = request()
        req.custom = CustomPreferences(preferences="偏好素食")
        req._profile = profile_for(req, {})
        shops = [
            dict(
                id=n,
                name=n,
                type="餐饮服务;中餐厅",
                cityname=req.city,
                location="120,30",
                biz_ext={"rating": "4.6", "cost": "30"},
            )
            for n in ["甲餐厅", "乙素食馆"]
        ]
        with patch("app.services.dining.nearby_places", return_value=shops):
            result = restaurant_choices(req.city, self.hotel.location, "lunch", 35, set(), req)
        self.assertEqual(result[0].name, "乙素食馆")


class RouteSearchTests(unittest.TestCase):
    def setUp(self):
        from app.models.schemas import Attraction, Constraints, DayPlan
        from app.services.journey_timeline import build_windows
        from app.services.trip_inspector import TripInspector

        self.req = request("08:00", "18:00")
        self.req.transportation = "公共交通"
        self.inspector = TripInspector()
        self.rules = Constraints()
        self.window = build_windows(self.req, connections.LocalAccess(self.req).preview())[0]
        self.items = [
            Attraction(
                name=name, official_name=name, poi_id=name, description="", visit_duration=90,
                weekly_hours="09:00-17:00", location=Location(longitude=120 + i / 100, latitude=30),
            )
            for i, name in enumerate("甲乙丙丁戊")
        ]
        self.day = DayPlan(date=MON, day_index=0, description="", transportation="公共交通",
                           attractions=self.items)

    def test_impossible_chain_rejected_before_route_lookup(self):
        from app.services.journey_timeline import place_day
        from app.services.trip_inspector import ReviewError

        # 五次游览和四次休息在 09:00 至 17:00 内即使不计交通也排不完。
        with patch("app.services.trip_inspector.travel_leg") as query:
            with self.assertRaises(ReviewError):
                place_day(self.req, self.day, self.window, self.items, self.inspector,
                          self.rules, prune=True)
            query.assert_not_called()

    def test_waiting_for_opening_can_cover_lunch(self):
        from app.services.journey_timeline import place_day

        self.items[1].weekly_hours = "13:00-16:00 最晚入场 13:00"
        with patch("app.services.trip_inspector.travel_leg", side_effect=leg):
            result, _ = place_day(self.req, self.day, self.window, self.items[:2],
                                  self.inspector, self.rules, prune=True)
        self.assertEqual(result.attractions[1].visit_start, "13:00")
        self.assertEqual([m.type for m in result.meals], ["lunch"])

    def test_deferred_orders_resume_without_removing_required_places(self):
        from app.services.journey_timeline import orders

        self.rules.min_places = 2
        self.rules.max_places = 3
        required = self.items[:1]
        def paths():
            return orders(self.inspector, self.day, required, False, self.req, self.rules, self.window)
        expected = [tuple(a.name for a in path) for path in paths()]
        choices = paths()
        first = next(choices)
        # 已观测到的路程较长，只能用于排序，不能永久排除三景点方案。
        self.inspector.shortest_observed = {
            (self.req.city, "公共交通", MON, a.poi_id, b.poi_id): 130
            for a in self.items for b in self.items if a is not b
        }
        actual = [tuple(a.name for a in path) for path in (first, *choices)]
        self.assertEqual([len(path) for path in actual[:2]], [3, 2])
        self.assertCountEqual(actual, expected)
        self.assertTrue(all("甲" in path and len(path) >= 2 for path in actual))

    def test_limited_search_revisits_all_deferred_routes(self):
        from app.services.journey_timeline import orders
        from app.services.planning_time import response_target
        self.rules.min_places = 2
        self.rules.max_places = 3
        def paths():
            for path in orders(self.inspector, self.day, self.items[:1], False,
                               self.req, self.rules, self.window):
                yield tuple(item.name for item in path)
        expected = list(paths())
        token = response_target.set(0)
        self.addCleanup(response_target.reset, token)
        candidates = paths()
        first = next(candidates)
        self.inspector.legs.update({"first": None, "second": None})
        actual = [first, *candidates]
        self.assertEqual([len(p) for p in actual[:2]], [3, 2])
        self.assertCountEqual(actual, expected)

    def test_transit_retains_date_time_and_direction_but_taxi_reuses_route(self):
        from app.models.schemas import RouteInfo, TransitRide
        from app.services.trip_routes import _road, travel_leg

        _road.cache_clear()
        self.addCleanup(_road.cache_clear)
        a, b = self.items[:2]
        route = RouteInfo(distance=3200, duration=780, route_type="transit", description="测试",
                          fare=3, rides=[TransitRide(line="测试线", departure="甲", arrival="乙")])
        with patch("app.services.trip_routes.get_amap_service") as service, patch(
            "app.services.trip_routes.monotonic", return_value=100
        ):
            query = service.return_value.route_between
            query.return_value = route
            for left, right, date, at in [
                (a, b, MON, "09:00"), (a, b, MON, "09:00"), (b, a, MON, "09:00"),
                (a, b, TUE, "09:00"), (a, b, MON, "09:01"),
            ]:
                result = travel_leg("测试市", left, right, "公共交通", date, at)
                self.assertEqual(result.reference_time, at)
            self.assertEqual(query.call_count, 4)
            travel_leg("测试市", a, b, "打车", MON, "09:00")
            travel_leg("测试市", a, b, "打车", TUE, "09:01")
            self.assertEqual(query.call_count, 5)

    def test_busy_day_does_not_query_every_permutation(self):
        from app.models.schemas import TripPlan
        from app.services.journey_timeline import schedule_local

        self.req.pace = "充实"
        self.rules.required = ["甲"]
        self.rules.min_places = 3
        self.inspector.required_ids = {"甲"}
        self.day.attractions.extend([
            self.items[0].model_copy(update=dict(name=n, official_name=n, poi_id=n))
            for n in ("己", "庚")
        ])
        for i, item in enumerate(self.day.attractions):
            item.visit_duration = 75
            item.location = Location(longitude=120 + 0.03 * i, latitude=30)
        plan = TripPlan(city=self.req.city, start_date=MON, end_date=MON,
                        days=[self.day], constraints=self.rules, overall_suggestions="")

        def transit(city, a, b, mode, date, at):
            return leg(city, a, b).model_copy(update=dict(
                mode="公共交通", minutes=35, cost=4, reference_time=at,
            ))

        with patch("app.services.trip_inspector.travel_leg", side_effect=transit) as query:
            events = schedule_local(self.req, plan, [self.window], self.inspector, False)
        self.assertLess(query.call_count, 100)
        self.assertEqual(len(plan.days[0].attractions), 3)
        self.assertIn("甲", [a.name for a in plan.days[0].attractions])
        for event in events:
            if "leg" in event:
                self.assertEqual(event["leg"]["reference_time"], event["start"][11:16])

    def test_cancelled_request_does_not_start_another_lookup(self):
        from concurrent.futures import CancelledError

        self.inspector.checkpoint = Mock(side_effect=CancelledError)
        with patch("app.services.trip_inspector.travel_leg") as query:
            with self.assertRaises(CancelledError):
                self.inspector._leg("测试市", *self.items[:2], "公共交通", MON, "12:00")
            query.assert_not_called()


class AttractionPhotoTests(unittest.TestCase):
    def test_photo_swap_uses_unsplash_and_excludes_previously_shown_images(self):
        from app.api.routes.poi import get_alternative_photo

        first = "https://images.unsplash.com/photo-existing"
        second = "https://images.unsplash.com/photo-replacement"
        rows = [
            dict(
                url=url + "?w=1080",
                photographer="测试摄影师",
                profile_url="https://unsplash.com/@test",
                width=1800,
                height=1200,
                description="东方明珠",
            )
            for url in (first, second)
        ]
        with (
            patch("app.services.attraction_photos.get_unsplash_service") as service,
            patch(
                "app.services.attraction_photos.rank_unsplash_photos",
                side_effect=lambda city, name, candidates: tuple(url for url, _ in candidates),
            ) as rank,
            patch("app.services.attraction_photos._matching_places") as amap,
        ):
            service.return_value.search_photos.return_value = rows
            result = get_alternative_photo("东方明珠广播电视塔", "上海市", [first + "?w=400"])
        self.assertEqual(result["data"]["photo_urls"], (second + "?w=1080",))
        self.assertEqual(result["data"]["credit"].photographer, "测试摄影师")
        self.assertEqual(rank.call_args.args[0], "上海")
        service.return_value.search_photos.assert_called_once()
        amap.assert_not_called()

    def test_unsplash_search_expands_terms_and_visually_checks_later_results(self):
        from app.services.attraction_photos import _unsplash_selection

        photos = [
            dict(
                url=f"https://images.unsplash.com/photo-{idx}",
                photographer=f"作者{idx}",
                profile_url=f"https://unsplash.com/@author{idx}",
                description="上海博物馆",
                width=1600,
                height=900,
            )
            for idx in range(8)
        ]
        with (
            patch("app.services.attraction_photos.get_unsplash_service") as service,
            patch("app.services.attraction_photos.rank_unsplash_photos") as rank,
        ):
            service.return_value.search_photos.side_effect = [[], photos]
            rank.side_effect = [(), (photos[6]["url"],)]
            selection = _unsplash_selection(
                "上海", "上海博物馆东馆", "Shanghai Museum East", "images.unsplash.com/photo-0"
            )
            self.assertIn("East", service.return_value.search_photos.call_args_list[0].args[0])
            self.assertIn(photos[6]["url"], [url for url, _ in rank.call_args.args[-1]])
            self.assertEqual(rank.call_args.args[:2], ("上海", "上海博物馆东馆"))
            self.assertEqual(selection.urls, (photos[6]["url"],))
            self.assertEqual(selection.credit.photographer, "作者6")
            self.assertNotIn(photos[0]["url"], [url for url, _ in rank.call_args_list[0].args[-1]])

    def test_keeps_empty_if_no_source_contains_a_verified_photo(self):
        from app.services.attraction_photos import _select_photos

        with (
            patch("app.services.attraction_photos._matching_places", return_value=[]),
            patch("app.services.attraction_photos.get_unsplash_service") as service,
        ):
            self.assertEqual(_select_photos("上海", "无法核实的景点", "").urls, ())
            service.assert_not_called()


class WeatherTests(unittest.TestCase):
    def test_fallback_only_fills_missing_dates_with_complete_local_forecast(self):
        from datetime import datetime, timedelta, timezone
        from app.services import forecast

        forecast._hourly.cache_clear()
        self.addCleanup(forecast._hourly.cache_clear)
        today = datetime.now(timezone(timedelta(hours=8))).date()
        dates = [(today + timedelta(days=i)).isoformat() for i in range(3)]
        center = Location(longitude=121.47, latitude=31.23)
        primary = [WeatherInfo(date=dates[0], day_weather="多云")]
        # 第三天缺一个小时，不能用不完整的记录推断当天预报。
        series = {
            "time": [f"{d}T{h:02}:00" for d in dates for h in range(24)][:-1],
            "weather_code": ([0] * 16 + [95] + [0] * 7) * 3,
            "temperature_2m": ([15] * 18 + [8] * 6) * 3,
        }
        with patch.object(forecast.requests, "get") as get:
            get.return_value.json.return_value = {"hourly": series}
            self.assertEqual(forecast.travel_forecast(dates[0], dates[0], center, primary), primary)
            get.assert_not_called()
            result = forecast.travel_forecast(dates[0], dates[-1], center, primary)
            self.assertEqual(result, forecast.travel_forecast(dates[0], dates[-1], center, primary))
            get.assert_called_once()
            self.assertEqual(get.call_args.kwargs["params"]["timezone"], "Asia/Shanghai")
        self.assertEqual([(r.date, r.source, r.day_weather) for r in result], [
            (dates[0], "高德", "多云"), (dates[1], "Open-Meteo", "雷雨"),
        ])
        self.assertEqual((result[1].day_temp, result[1].night_temp), (15, 8))

    def test_weather_queries_adcode_and_reuses_district_and_forecast(self):
        from app.services import amap_service as amap

        amap._district.cache_clear()
        amap._city_forecasts.cache_clear()
        self.addCleanup(amap._district.cache_clear)
        self.addCleanup(amap._city_forecasts.cache_clear)
        district = {"districts": [{"name": "成都市", "adcode": "510100", "center": "104.06,30.67"}]}
        forecasts = {
            "forecasts": [
                {"city": "绵阳市", "adcode": "510700", "casts": []},
                {"city": "成都市", "adcode": "510100", "casts": [{
                    "date": MON, "dayweather": "小雨", "nightweather": "阴",
                    "daytemp": "10", "nighttemp": "4", "daywind": "北", "daypower": "≤3",
                }]},
            ],
        }
        with patch.object(amap, "_amap_query", side_effect=[district, forecasts]) as request:
            self.assertEqual(amap.city_center("成都").longitude, 104.06)
            service = amap.AmapService()
            weather = service.get_weather(" 成都市 ")
            self.assertEqual(service.get_weather("成都"), weather)
            self.assertEqual(service.get_weather("510100"), weather)
        self.assertEqual(request.call_count, 2)
        request.assert_called_with("weather/weatherInfo", city="510100", extensions="all")
        self.assertEqual([(item.date, item.day_weather, item.night_temp) for item in weather], [
            (MON, "小雨", 4),
        ])


class ModelSwitchTests(unittest.TestCase):
    def test_agents_and_photos_use_the_same_configured_endpoint(self):
        from app.services import llm_service, photo_ranking

        url = "https://store.is.autonavi.com/view.jpg"
        for base, model in (
            ("https://chat.ecnu.edu.cn/open/api/v1/", "school-test-model"),
            ("https://api.deepseek.com", "deepseek-flash"),
            ("https://example.test/v1/chat/completions", "vision-test"),
        ):
            env = dict(LLM_MODEL_ID=model, LLM_BASE_URL=base, LLM_API_KEY="offline-key",
                       OPENAI_API_KEY="unrelated", DEEPSEEK_API_KEY="unrelated")
            with (
                self.subTest(model=model),
                patch.dict("os.environ", env),
                patch.object(llm_service, "_llm_instance", None),
                patch.object(photo_ranking.requests, "post") as post,
            ):
                photo_ranking._rank.cache_clear()
                self.addCleanup(photo_ranking._rank.cache_clear)
                planner = MultiAgentTripPlanner()
                endpoint = base.rstrip("/").removesuffix("/chat/completions")
                for agent in (planner.intent_agent, planner.planner_agent, planner.hotel_agent, planner.reviewer_agent):
                    self.assertIs(agent.llm, planner.llm)
                self.assertEqual((planner.llm.base_url, planner.llm.model, planner.llm.api_key),
                                 (endpoint, model, "offline-key"))
                post.return_value.json.return_value = {
                    "choices": [{"message": {"content": '{"featured":[1]}'}}],
                }
                photos, _ = photo_ranking.rank_amap_photos("测试市", PARK, ((url, ""),))
                self.assertEqual(photos, (url,))
                self.assertEqual(post.call_args.args[0], endpoint + "/chat/completions")
                self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer offline-key")
                body = post.call_args.kwargs["json"]
                self.assertEqual(body["model"], model)
                self.assertEqual(body.get("thinking"), {"type": "disabled"} if model == "deepseek-flash" else None)

    def test_incomplete_config_does_not_send_another_providers_key(self):
        from app.services import llm_service, photo_ranking

        with (
            patch.dict("os.environ", LLM_MODEL_ID="vision", LLM_BASE_URL="https://example.test/v1",
                       LLM_API_KEY="", OPENAI_API_KEY="unrelated"),
            patch.object(llm_service, "_llm_instance", None),
            patch.object(photo_ranking.requests, "post") as post,
        ):
            with self.assertRaises(ValueError):
                llm_service.get_llm()
            self.assertEqual(photo_ranking.rank_amap_photos(
                "测试市", PARK, (("https://store.is.autonavi.com/unused.jpg", ""),)
            ), ((), ""))
            post.assert_not_called()


class BundPhotoTests(unittest.TestCase):
    def test_bund_requires_west_bank_as_picture_subject(self):
        from app.services import photo_ranking as ranking

        west = "https://store.is.autonavi.com/west.jpg"
        east = "https://store.is.autonavi.com/east.jpg"
        pictures = ((west, "外滩"), (east, "外滩"))
        response = Mock()
        with (
            patch.object(ranking, "get_llm", return_value=Mock(
                base_url="https://example.test/v1", model="vision", api_key="offline-key",
            )),
            patch.object(ranking.requests, "post", return_value=response) as post,
        ):
            self.addCleanup(ranking._rank.cache_clear)
            for result, expected in (
                ({"featured": [2, 1], "bund_subjects": [1, True]}, (west,)),
                ({"featured": [2]}, ()),
            ):
                ranking._rank.cache_clear()
                response.json.return_value = {
                    "choices": [{"message": {"content": json.dumps(result)}}],
                }
                self.assertEqual(ranking.rank_amap_photos("上海市", "上海外滩", pictures)[0], expected)
            self.assertEqual(post.call_count, 2)
            prompt = post.call_args.kwargs["json"]["messages"][0]["content"][0]["text"]
            self.assertIn("黄浦江西岸", prompt)
            self.assertIn("即使照片站在外滩拍", prompt)

    def test_bund_swap_filters_known_skyline_and_uses_focused_search(self):
        from app.services import attraction_photos as photos

        skyline = "https://images.unsplash.com/photo-east"
        facade = "https://images.unsplash.com/photo-west"
        with (
            patch.object(photos, "get_unsplash_service") as service,
            patch.object(photos, "rank_unsplash_photos", return_value=(facade,)) as rank,
            patch.object(photos, "_matching_places") as amap,
        ):
            search = service.return_value.search_photos
            search.return_value = [
                dict(url=url, description=title, width=1200, height=800,
                     photographer="测试作者", profile_url="https://unsplash.com/@test")
                for url, title in [(skyline, "从外滩看陆家嘴天际线"), (facade, "外滩海关大楼")]
            ]
            result = photos.select_alternative_photo("上海市", "外滩（万国建筑博览群）", [])
            self.assertEqual(result.urls, (facade,))
            search.assert_called_once_with("Shanghai Bund historic buildings", per_page=15)
            self.assertEqual(rank.call_args.args[-1], ((facade, "外滩海关大楼"),))
            amap.assert_not_called()
            rank.reset_mock()
            search.reset_mock()
            search.return_value = search.return_value[:1]
            self.assertFalse(photos.select_alternative_photo("上海", "外滩", []).urls)
            self.assertEqual(search.call_count, 2)
            rank.assert_not_called()

    def test_bund_reuses_verified_amap_photo_without_unsplash_search(self):
        from app.services import attraction_photos as photos

        west = "https://store.is.autonavi.com/west.jpg"
        images = ((west, "外滩海关大楼"), ("https://store.is.autonavi.com/east.jpg", "东方明珠"))
        with (
            patch.object(photos, "_matching_places", return_value=[(5, {"name": "外滩风景区"})]) as amap,
            patch.object(photos, "_amap_candidates", return_value=images),
            patch.object(photos, "rank_amap_photos", return_value=((west,), "")) as rank,
            patch.object(photos, "get_unsplash_service") as unsplash,
        ):
            self.assertEqual(photos._select_photos("上海", "外滩", ""), PhotoSelection((west,), "amap"))
            amap.assert_called_once()
            rank.assert_called_once_with("上海", "外滩风景区", images[:1])
            unsplash.assert_not_called()


class HubTests(unittest.TestCase):
    def setUp(self):
        def row(name, code="150200", city="上海市"):
            return dict(
                id=name,
                name=name,
                typecode=code,
                cityname=city,
                address="测试地址",
                location="121.319,31.196",
            )

        self.rows = [
            row("上海虹桥站"),
            row("虹桥火车站(地铁站)", "150500"),
            row("上海虹桥站-进站口"),
            row("上海虹桥国际机场", "150100"),
            row("上海虹桥国际机场2号航站楼", "150104"),
            row("苏州站", city="苏州市"),
        ]
        search = patch("app.services.connections.search_amap_places", return_value=self.rows)
        search.start()
        self.addCleanup(search.stop)

    def test_alias_type_and_city(self):
        for text in ("上海虹桥火车站", "上海虹桥站", "在 虹桥高铁站 下车"):
            point = connections.locate("上海市", text, "抵达枢纽")
            self.assertEqual((point.name, point.category), ("上海虹桥站", "火车站"))
        self.assertEqual(
            connections.locate("上海", "虹桥机场 T2", "离开枢纽").name, "上海虹桥国际机场2号航站楼"
        )
        for name in ("苏州站", "虹桥火车站(地铁站)", "上海虹桥站-进站口"):
            with self.assertRaises(JourneyError) as caught:
                connections.locate("上海", name, "抵达枢纽")
            self.assertNotIsInstance(caught.exception, HubSelection)

    def test_ambiguous_match_and_selected_poi_revalidation(self):
        with self.assertRaises(HubSelection) as caught:
            connections.locate("上海", "虹桥", "离开枢纽")
        hub = caught.exception.hub
        self.assertEqual(hub["field"], "departure")
        self.assertEqual({i["category"] for i in hub["options"]}, {"火车站", "机场"})
        self.rows.append(dict(self.rows[0], id="other"))
        with self.assertRaises(HubSelection):
            connections.locate("上海", "上海虹桥站", "抵达枢纽")
        self.assertEqual(connections.locate("上海", "上海虹桥站", "抵达枢纽", "other").poi_id, "other")
        with self.assertRaisesRegex(JourneyError, "重新确认"):
            connections.locate("上海", "上海虹桥站", "抵达枢纽", "苏州站")
