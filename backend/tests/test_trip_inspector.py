"""离线回归。用可预测的高德路段和模型初稿检查预算、顺序、半天与编辑。"""
import unittest
import os
from unittest.mock import patch, Mock

from pydantic import ValidationError
from app.agents.trip_planner_agent import MultiAgentTripPlanner
from app.models.schemas import (
    Attraction, DayPlan, Hotel, Location, Meal, RouteInfo, TravelLeg, TripPlan, TripRequest,
)
from app.services.trip_inspector import TripInspector, ReviewError, verified_place
from app.services.trip_routes import travel_leg
from app.services.dining import attach_dining, restaurant_choices
from app.services.hotel_selection import proximity, recommend_hotels
from app.services.attraction_photos import _match_score, find_attraction_place
from app.services.amap_service import AmapService, _transit_option
from app.services.ticket_prices import check_ticket_prices, published_price
from app.config import ECNU_API, llm_model_id
from app.services.photo_ranking import rank_amap_photos


def location(name):
    return Location(longitude=120 + (ord(name) - 65) / 100, latitude=30)


def draft(names="ACB", limit=2000, nights=False):
    days = []
    for i, stops in enumerate([names, "F"] if nights else [names]):
        days.append(DayPlan(
            date=f"2026-12-2{i}", day_index=i, description="", transportation="公共交通",
            attractions=[
                Attraction(name=n, address=n, location=location("A"), description="", visit_duration=60,
                           ticket_price=100 if n == "C" else 0)
                for n in stops
            ],
            meals=[Meal(type=t, name=t, estimated_cost=10) for t in ["breakfast", "lunch", "dinner"]],
        ))
    days[0].hotel = Hotel(name="H", type="豪华酒店", estimated_cost=500, location=location("H"))
    if nights:
        days[0].economy_hotel = Hotel(name="G", type="经济型酒店", estimated_cost=130)
    plan = TripPlan(city="测试城", start_date=days[0].date, end_date=days[-1].date, days=days, overall_suggestions="")
    request = TripRequest(city=plan.city, start_date=plan.start_date, end_date=plan.end_date,
                          travel_days=len(days), budget_limit=limit, transportation="公共交通", accommodation="豪华酒店")
    return plan, request


def fake_leg(city, a, b, transport, date, departure=""):
    units = abs(ord(a.name) - ord(b.name))
    return TravelLeg(origin=a.name, destination=b.name, distance_m=units*1000, minutes=units*5,
                     mode=transport, cost=units*2, cost_basis="test")


class InspectorFixture(unittest.TestCase):
    def setUp(self):
        def hotels(plan, request, agent):
            choices = [Hotel(name="H", type="豪华酒店", estimated_cost=500, location=location("H"))]
            if len(plan.days) > 1:
                choices.append(Hotel(name="G", type="经济型酒店", estimated_cost=130, location=location("G")))
            return choices

        for key, mock in [
            ("recommend_hotels", hotels),
            ("attach_dining", lambda *args: None),
            ("check_ticket_prices", lambda plan, editing: None),
            ("travel_leg", fake_leg),
            ("verified_place", lambda city, name, photos: dict(location=location(name), poi_id=name, poi_type="特色商业街")),
        ]:
            change = patch("app.services.trip_inspector." + key, mock)
            change.start()
            self.addCleanup(change.stop)


class InspectorTests(InspectorFixture):
    def test_order_and_cost(self):
        plan = TripInspector().review(*draft())
        self.assertEqual(plan.days[0].description, "H → A → B → C → H")
        self.assertEqual(plan.budget.total_transportation, 28)
        self.assertEqual(plan.budget.total, 658)
        self.assertEqual(plan.days[0].used_minutes, 565)
        self.assertEqual(plan.days[0].wait_minutes, 165)
        self.assertEqual(plan.days[0].attractions[1].location, location("B"))

    def test_sights_before_hotel_and_no_hotel_bias(self):
        calls = []

        def route(city, a, b, mode, date):
            calls.append((a.name, b.name))
            leg = fake_leg(city, a, b, mode, date)
            # 若酒店参与初次排序，去 B 的近路会令 B 取代 A 作为首站。
            if (a.name, b.name) == ("H", "B"):
                leg.distance_m = 10
            return leg

        def select(ordered, request, agent):
            self.assertTrue(calls)
            self.assertFalse(any("H" in pair for pair in calls))
            self.assertIsNone(ordered.days[0].hotel)
            self.assertEqual([a.name for a in ordered.days[0].attractions], list("ABC"))
            return [Hotel(name="H", location=location("H"), estimated_cost=150)]

        with patch("app.services.trip_inspector.travel_leg", route), patch(
            "app.services.trip_inspector.recommend_hotels", select
        ):
            result = TripInspector().review(*draft())
        self.assertEqual(result.days[0].description, "H → A → B → C → H")

    def test_dining_follows_edits_preserving_meal_budget(self):
        def nearby(city, point, category, radius, keyword):
            prefix = str(point.longitude)
            return [shop(prefix + str(n), price=n, longitude=point.longitude) for n in [7, 9, 11]]

        with patch("app.services.trip_inspector.attach_dining", attach_dining), patch(
            "app.services.dining.nearby_places", nearby
        ):
            plan = TripInspector().review(*draft())
            before = plan.days[0].meals[-1].restaurants[0].poi_id
            self.assertEqual([m.area for m in plan.days[0].meals], ["A", "B", "C"])
            self.assertEqual(plan.budget.total_meals, 30)
            plan.days[0].attractions.reverse()
            TripInspector().review(plan)
            self.assertEqual([m.area for m in plan.days[0].meals], ["C", "C", "A"])
            self.assertNotEqual(plan.days[0].meals[-1].restaurants[0].poi_id, before)
            self.assertEqual(plan.days[0].meals[-1].allowance, 10)
            self.assertEqual(plan.budget.total_meals, 30)

    def test_deletion_and_manual_order(self):
        plan = TripInspector().review(*draft(limit=658))
        day = plan.days[0]
        day.attractions[1], day.attractions[2] = day.attractions[2], day.attractions[1]
        TripInspector().review(plan)
        self.assertEqual(plan.days[0].description, "H → A → C → B → H")
        self.assertEqual(plan.budget.total_transportation, 32)
        self.assertIn("超出预算", plan.review_issues[0])
        plan.days[0].attractions.pop(1)
        TripInspector().review(plan)
        self.assertEqual(plan.budget.total, 558)
        self.assertEqual(len(plan.days[0].legs), 3)
        self.assertFalse(plan.review_issues)

    def test_half_day_and_five_places(self):
        plan, req = draft("ABCDE")
        req.free_text_input = "只有半天"
        TripInspector().review(plan, req)
        self.assertEqual(plan.days[0].available_minutes, 300)
        self.assertEqual(len(plan.days[0].attractions), 2)
        self.assertEqual(len(plan.days[0].meals), 1)
        self.assertEqual(plan.budget.total_meals, 10)
        self.assertTrue(plan.adjustments)
        plan.days[0].attractions[0].visit_duration = 380
        TripInspector().review(plan)
        self.assertIn("超时", plan.review_issues[0])

    def test_duplicate_meals_rejected_and_order_corrected(self):
        plan, req = draft()
        plan.days[0].meals.append(plan.days[0].meals[0])
        with self.assertRaisesRegex(ReviewError, "重复餐次"):
            TripInspector().review(plan, req)
        plan.days[0].meals.pop()
        plan.days[0].meals.reverse()
        TripInspector().review(plan, req)
        self.assertEqual([m.type for m in plan.days[0].meals], ["breakfast", "lunch", "dinner"])
        plan.days[0].meals[0].estimated_cost = 99
        TripInspector().review(plan)
        self.assertEqual(plan.budget.total_meals, 30)

    def test_time_includes_transit(self):
        plan, req = draft("AE")
        req.half_days = [1]
        for a in plan.days[0].attractions:
            a.visit_duration = 120
        TripInspector().review(plan, req)
        self.assertEqual(len(plan.days[0].attractions), 1)

    def test_downgrade_reconnects_both_days(self):
        plan, req = draft(nights=True, limit=340)
        TripInspector().review(plan, req)
        self.assertEqual(plan.budget.total_hotels, 130)
        self.assertEqual(plan.days[0].legs[-1].destination, "G")
        self.assertEqual(plan.days[1].legs[0].origin, "G")
        self.assertEqual(plan.days[-1].hotel.name, "G")
        self.assertLessEqual(plan.budget.total, 340)

    def test_budget_cut_and_impossible_limit(self):
        plan = TripInspector().review(*draft(limit=558))
        self.assertEqual(plan.budget.total, 558)
        self.assertEqual(plan.days[0].description, "H → A → B → H")
        with self.assertRaisesRegex(ReviewError, "预算"):
            TripInspector().review(*draft(limit=29))
        with self.assertRaises(ValidationError):
            draft(limit=0)

    def test_all_nights_switch_together(self):
        plan, req = draft(nights=True, limit=890)
        last = plan.days[-1].model_copy(deep=True)
        last.date = plan.end_date = req.end_date = "2026-12-22"
        req.travel_days = 3
        last.attractions[0].name = "I"
        plan.days[1].hotel = plan.days[0].hotel
        plan.days[1].economy_hotel = plan.days[0].economy_hotel
        plan.days.append(last)
        TripInspector().review(plan, req)
        self.assertEqual(plan.budget.total_hotels, 260)
        self.assertEqual(plan.hotel_nights, 2)
        for day in plan.days:
            self.assertEqual(day.legs[0].origin, "G")
            self.assertEqual(day.legs[-1].destination, "G")
            self.assertEqual(day.hotel.name, "G")
        self.assertLessEqual(plan.budget.total, 890)
        for i in [0, 1]:
            self.assertEqual(plan.days[i].hotel.name, plan.days[i+1].legs[0].origin)

    def test_no_spending_cap(self):
        plan, req = draft(nights=True, limit=None)
        TripInspector().review(plan, req)
        self.assertIsNone(plan.budget_limit)
        self.assertEqual(plan.budget.total_hotels, 500)
        self.assertFalse(plan.review_issues)

    def test_manual_address_relocated_or_rejected(self):
        plan = TripInspector().review(*draft())
        plan.days[0].attractions[0].custom_address = True
        with patch("app.services.trip_inspector.get_amap_service") as service:
            service.return_value.geocode.return_value = location("B")
            TripInspector().review(plan)
            self.assertEqual(plan.days[0].attractions[0].location, location("B"))
            service.return_value.geocode.return_value = location("Z")
            with self.assertRaisesRegex(ReviewError, "新地址"):
                TripInspector().review(plan)

    def test_retry_replaces_invalid_draft(self):
        plan, req = draft()
        agent = MultiAgentTripPlanner.__new__(MultiAgentTripPlanner)
        agent.hotel_agent = Mock()
        agent.planner_agent = Mock()
        agent.intent_agent = Mock()
        agent.reviewer_agent = Mock()
        agent.reviewer_agent.run.return_value = '{"decision":"accept","issues":[]}'
        agent.planner_agent.run.side_effect = [draft("AAA")[0].model_dump_json(), plan.model_dump_json()]
        with patch("app.agents.trip_planner_agent.candidates", return_value=[{}]), patch(
            "app.agents.trip_planner_agent.get_amap_service"
        ) as service:
            service.return_value.get_weather.return_value = []
            result = agent.plan_trip(req)
        self.assertIn("重复", agent.planner_agent.run.call_args.args[0])
        self.assertEqual(result.budget.total, 658)


def shop(name, price=None, hours="07:00-20:00", longitude=120, rating="4.5"):
    return dict(id=name, name=name, type="餐饮服务;中餐厅;当地菜", location=f"{longitude},30",
                biz_ext=dict(cost=price, rating=rating, open_time=hours))


class NearbyTests(unittest.TestCase):
    def test_scenic_poi_before_neighbourhood_and_station(self):
        def poi(name, kind):
            return dict(name=name, type=kind, cityname="测试市", id=name)
        rows = [poi("陈家祠", "热点地名"), poi("陈家祠(地铁站)", "地铁站"), poi("陈家祠堂", "风景名胜")]
        with patch("app.services.attraction_photos._search_places", return_value=rows):
            self.assertEqual(find_attraction_place("测试", "陈家祠")["name"], "陈家祠堂")

    def test_matching_road_uses_commercial_area_instead_of_first_segment(self):
        def road(name, lng):
            return dict(id=str(lng), cityname="山城", name=name, type="地名地址信息;交通地名;道路名",
                        location=f"{lng},30")
        with patch("app.services.attraction_photos._search_places", side_effect=[
            [road("附近街道", 120.05)], [road("中心路", 120), road("中心路", 120.049)]
        ]):
            result = find_attraction_place("山城", "中心路商圈")
        self.assertEqual(result["id"], "120.049")

    def test_commercial_area_matches_public_poi_not_housing_or_shop(self):
        place = dict(cityname="测试城市", name="中心街", type="地名地址信息;热点地名;热点地名",
                     id="nearby", location="120,30")
        for kind in ("商务住宅;住宅区;住宅小区", "餐饮服务;中餐厅", "交通设施服务;地铁站"):
            self.assertEqual(_match_score(dict(place, type=kind), "测试城", "中心街商圈"), 0)
        self.assertGreater(_match_score(place, "测试城", "中心街商圈"), 0)
        self.assertEqual(_match_score(place, "邻城", "中心街商圈"), 0)
        self.assertGreater(_match_score(dict(place, name="中心街(商圈)"), "测试城", "中心街商圈"), 0)
        plan, _ = draft("A")
        item = plan.days[0].attractions[0]
        item.name = "中心街商圈"
        with patch("app.services.trip_inspector.find_attraction_place", return_value=place), patch("app.services.trip_inspector.weekly_hours", return_value=""):
            TripInspector()._verify(plan, editing=True)
        with patch("app.services.ticket_prices.get_llm") as llm:
            check_ticket_prices(plan, editing=True)
            llm.assert_not_called()
        self.assertIn("公共区域", plan.days[0].attractions[0].ticket_basis)

    def test_center_only_breaks_similar_scores_and_works_if_missing(self):
        plan, _ = draft()
        for a, name in zip(plan.days[0].attractions, "BCZ"):
            a.location = location(name)
        score, note = proximity(location("B"), plan.days, location("Z"))
        self.assertIn("2/3", note)
        self.assertGreater(score, proximity(location("Z"), plan.days, location("Z"))[0])
        self.assertNotIn("行政中心", proximity(location("B"), plan.days, None)[1])
        plan.days[0].attractions = plan.days[0].attractions[:2]
        self.assertGreater(proximity(location("B"), plan.days, location("B"))[0],
                           proximity(location("C"), plan.days, location("B"))[0])

    def test_hotels_are_from_same_city_and_best_coverage_first(self):
        plan, request = draft()
        def hotel(name, longitude, city="测试城市"):
            return dict(id=name, name=name, type="住宿服务;宾馆酒店", cityname=city, location=f"{longitude},30")
        rows = [hotel("远处酒店", 120.09), hotel("附近酒店", 120.01),
                hotel("跨市酒店", 120, "邻市"), hotel("酒店停车场", 120)]
        agent = Mock()
        agent.run.return_value = '{"0":{"type":"舒适型酒店","price":360},"1":{"type":"经济型酒店","price":200}}'
        with patch("app.services.hotel_selection.city_center", return_value=location("B")), patch(
            "app.services.hotel_selection.nearby_places", return_value=rows
        ), patch("app.services.hotel_selection.search_amap_places", return_value=[]):
            answers = recommend_hotels(plan, request, agent)
        self.assertEqual([h.name for h in answers], ["附近酒店", "远处酒店"])
        self.assertNotIn("跨市", agent.run.call_args.args[0])
        self.assertNotIn("停车场", agent.run.call_args.args[0])

    def test_meals_filter_hours_distance_and_duplicate_brands(self):
        rows = [shop("已停业", 3), shop("冷饮厅", 10), shop("早点", 5, "06:00-11:00"),
                dict(shop("美食广场", 9), type="休闲服务;夜总会|餐饮服务;中餐厅"),
                shop("太远", 8, longitude=120.1), shop("火锅", 40, rating="4.9"),
                shop("面店（本店）", 18), shop("面店(二店)", 18), shop("小炒", 32, "17:00-02:00")]
        with patch("app.services.dining.nearby_places", return_value=rows):
            restaurants = restaurant_choices("任意城市", location("A"), "dinner", 20, set())
        self.assertEqual(restaurants[0].name, "火锅")
        self.assertEqual({r.name for r in restaurants}, {"面店（本店）", "火锅", "小炒"})

    def test_unpriced_or_expensive_options_preserve_allocation(self):
        plan, _ = draft()
        for rows in [[], [shop("私房菜", 188)], [shop("小面", [])]]:
            with patch("app.services.dining.nearby_places", return_value=rows):
                attach_dining(plan.city, plan.days)
            for meal in plan.days[0].meals:
                self.assertEqual(meal.estimated_cost, 10)
                self.assertNotIn("selected_poi_id", meal.model_dump())
        self.assertIsNone(plan.days[0].meals[0].restaurants[0].per_person)

    def test_only_highly_rated_restaurants_and_common_area(self):
        plan, _ = draft()
        rows = [dict(shop("小馆", 27, rating="4.6"), business_area="中心街", address="中心街2号"),
                dict(shop("面馆", 32, rating="4.8"), business_area="中心街"),
                shop("过高价位", 1000, rating="5.0"),
                shop("平价店", 4, rating="3.7"), shop("未知", rating=[]), shop("错误", rating=8)]
        with patch("app.services.dining.nearby_places", return_value=rows):
            attach_dining(plan.city, plan.days)
        for meal in plan.days[0].meals:
            self.assertEqual(meal.business_area, "中心街")
            self.assertEqual([r.name for r in meal.restaurants], ["面馆", "小馆"])
            self.assertEqual(meal.estimated_cost, 10)

    def test_recommendation_outage_is_not_a_planning_failure(self):
        plan, _ = draft()
        with patch("app.services.dining.nearby_places", side_effect=ValueError("暂不可用")):
            attach_dining(plan.city, plan.days)
        self.assertEqual([m.area for m in plan.days[0].meals], ["A", "C", "B"])
        self.assertTrue(all(not m.restaurants and m.estimated_cost == 10 for m in plan.days[0].meals))


class SourceTests(unittest.TestCase):
    @patch.dict(os.environ, LLM_BASE_URL=ECNU_API, LLM_API_KEY="test", LLM_MODEL_ID="other")
    def test_school_model_for_planner_and_photos(self):
        self.assertEqual(llm_model_id(), "ecnu-max")
        with patch("app.services.photo_ranking.requests.post") as post:
            post.return_value.json.return_value = {
                "choices": [{"message": {"content": '{"featured":[1],"related":[]}'}}]
            }
            rank_amap_photos("测试城", "地点", (("https://aos-comment.amap.com/test.jpg", ""),))
            self.assertEqual(post.call_args.kwargs["json"]["model"], "ecnu-max")

    def test_missing_closed_invalid_poi(self):
        for poi in [None, {"id":"1", "name":"公园(暂停开放)"}, {"id":"2", "location":"0,0"}]:
            with patch("app.services.trip_inspector.find_attraction_place", return_value=poi):
                with self.assertRaises(ReviewError):
                    verified_place("上海", "公园", False)

    def test_fare_sources(self):
        a, b = draft("AB")[0].days[0].attractions
        b.location = location("B")
        with patch("app.services.trip_routes._road") as road:
            road.return_value = RouteInfo(
                distance=5000, duration=100, description="", route_type="transit", fare=3.5, tolls=2,
                rides=[dict(line="2号线", departure="甲", arrival="乙")],
            )
            self.assertEqual(travel_leg("上海", a, b, "公共交通").cost, 3.5)
            self.assertEqual(travel_leg("上海", a, b, "自驾").cost, 6)
            self.assertEqual(travel_leg("上海", a, b, "步行").cost, 0)
            road.return_value.fare = None
            b.location = location("H")
            with self.assertRaises(ValueError):
                travel_leg("上海", a, b, "公共交通")

    def test_amap_transfer_not_double_billed(self):
        def segment(line, origin, destination):
            bus = dict(name=line, departure_stop=dict(name=origin), arrival_stop=dict(name=destination), via_num="1")
            return dict(walking=dict(distance="120"), railway=dict(via_stops=[], alters=[], spaces=[]),
                        bus=dict(buslines=[bus, dict(bus, name="另一条线路")]))
        option = dict(cost="4.0", distance="9000", duration="1500", segments=[
            segment("地铁1号线(莘庄--富锦路)", "陕西南路", "人民广场"),
            segment("地铁2号线", "人民广场", "陆家嘴"), dict(walking=dict(distance="75")),
        ])
        result = _transit_option(option)
        self.assertEqual(result.fare, 4)
        self.assertEqual([r.line for r in result.rides], ["地铁1号线", "地铁2号线"])
        self.assertEqual(result.rides[0].direction, "富锦路")
        self.assertEqual(result.rides[0].arrival, result.rides[1].departure)
        self.assertEqual(result.rides[1].stops, 2)
        self.assertEqual(result.walk_after_m, 75)
        with patch("app.services.amap_service._amap_query") as query:
            query.return_value = {"route":{"transits":[dict(option, cost=[]), option]}}
            chosen = AmapService().route_between(location("A"), location("B"), "上海", "上海", "transit")
            self.assertEqual(chosen, result)

    def test_admission_season_city_and_zero(self):
        self.assertEqual(published_price("上海市", "上海豫园", "2026-12-22")[0], 30)
        self.assertEqual(published_price("上海", "豫园", "2026-04-22")[0], 40)
        self.assertIsNone(published_price("上海", "豫园商城", "2026-04-22"))
        self.assertIsNone(published_price("其他城", "豫园", "2026-04-22"))
        plan = draft("AB")[0]
        plan.city = "上海"
        a, b = plan.days[0].attractions
        a.name, b.name = "东方明珠", "外滩"
        with patch("app.services.ticket_prices.get_llm") as llm:
            llm.return_value.invoke.return_value = '{"0":0}'
            check_ticket_prices(plan, False)
            check_ticket_prices(plan, True)
            self.assertEqual(llm.return_value.invoke.call_count, 1)
        self.assertEqual(a.ticket_price, 199)
        self.assertIn("免门票", b.ticket_basis)

    def test_unknown_price_is_not_free(self):
        plan = draft("A")[0]
        with patch("app.services.ticket_prices.get_llm") as llm:
            llm.return_value.invoke.return_value = '{"0":null}'
            with self.assertRaisesRegex(ValueError, "门票不明确"):
                check_ticket_prices(plan, False)
            llm.return_value.invoke.return_value = '{"0":55}'
            check_ticket_prices(plan, False)
            self.assertEqual(plan.days[0].attractions[0].ticket_price, 55)
