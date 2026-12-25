"""只回放本地数据，断言查询次数、场馆及预报日期，禁止调用外部接口。"""

from collections import OrderedDict
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import amap_service as amap, forecast
from app.services.attraction_photos import find_attraction_place
from app.services.timetable import hours_for, published_hours, windows
from app.services.travel_needs import matches_required


class OpeningTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(amap, "_hours_cache", OrderedDict()))

    def test_alias_and_main_hall_are_distinct_from_nearby_facilities(self):
        name = "侵华日军南京大屠杀遇难同胞纪念馆"
        hall = dict(id="B001905N9D", name=name, cityname="南京市", type="风景名胜;风景名胜;纪念馆")
        garage = dict(id="B0FFH68Z68", name=name + "地下停车场", cityname="南京市", type="交通设施服务;停车场")
        with patch("app.services.attraction_photos.search_sight_places", return_value=[garage, hall]):
            for short in ("南京大屠杀遇难同胞纪念馆", "南京大屠杀纪念馆", name):
                self.assertEqual(find_attraction_place("南京市", short), hall)
                self.assertTrue(matches_required(short, name))
                self.assertFalse(matches_required(short, garage["name"]))
        item = SimpleNamespace(official_name=name, poi_id=hall["id"])
        self.assertEqual(hours_for(item, "2027-01-11"), ())
        self.assertEqual(hours_for(item, "2027-01-12"), ((510, 1050, 990),))
        item.poi_id = garage["id"]
        self.assertIsNone(published_hours(item, "2027-01-12"))

    def test_batch_and_cache_do_not_borrow_hours_from_adjacent_pois(self):
        ids = [f"B{i}" for i in range(13)]
        def detail(path, *, id, show_fields):
            self.assertEqual(path, "v5/place/detail")
            group = id.split("|")
            self.assertLessEqual(len(group), 10)
            return {"pois": [{"id": uid, "business": {"opentime_week": f"09:00-{10+int(uid[1:])}:00"}}
                             for uid in reversed(group) if uid != "B0"]}
        with patch.object(amap, "_amap_query", side_effect=detail) as query:
            rows = amap.opening_hours(ids + ids)
            self.assertNotIn("B0", rows)
            self.assertEqual(rows["B12"].week, "09:00-22:00")
            self.assertEqual(amap.opening_hours(["B1"])["B1"].week, "09:00-11:00")
            self.assertEqual(query.call_count, 2)

    def test_today_is_not_a_weekly_schedule_and_failed_calls_can_recover(self):
        info = {"pois": [{"id": "p", "business": {"opentime_today": "10:00-16:00", "opentime_week": []}}]}
        with patch.object(amap, "_amap_query", side_effect=[amap.MapUnavailable(), info, info]) as query:
            with patch.object(amap, "_beijing_date", return_value="2027-01-11"):
                self.assertEqual(amap.opening_hours(["p"]), {})
                row = amap.opening_hours(["p"])["p"]
                item = SimpleNamespace(poi_id="p", official_name="测试馆", weekly_hours=row.week,
                                       daily_hours={row.date: row.today})
                self.assertEqual(hours_for(item, "2027-01-11"), ((600, 960, 960),))
                self.assertIsNone(hours_for(item, "2027-01-12"))
            with patch.object(amap, "_beijing_date", return_value="2027-01-12"):
                self.assertEqual(amap.opening_hours(["p"])["p"].date, "2027-01-12")
            self.assertEqual(query.call_count, 3)

    def test_variants_and_cutoffs(self):
        day = "2027-01-12"
        self.assertEqual(windows("星期二至星期天 ０８：３０—１７：３０（１６：３０停止入馆）", day),
                         ((510, 1050, 990),))
        self.assertEqual(windows("周二、三、四 9点至11点30分,13:00-17:00；16:30停止入馆", day),
                         ((540, 690, 690), (780, 1020, 990)))
        self.assertEqual(windows("上午9时至下午5时，逢周一闭馆", "2027-01-11"), ())
        self.assertEqual(windows("上午9时至下午5时，逢周一闭馆", day), ((540, 1020, 1020),))
        self.assertEqual(windows("09:00-17:00，16:30停止入馆，每周一闭馆", day), ((540, 1020, 990),))
        self.assertIsNone(windows("请提前24小时预约", day))


class ForecastTests(TestCase):
    def setUp(self):
        for fn in (amap._district, amap._weather_geocode, amap._city_forecasts, forecast._hourly):
            fn.cache_clear()
            self.addCleanup(fn.cache_clear)
        self.today = forecast.forecast_range()[0]
        self.service = amap.AmapService()

    def test_primary_for_multiple_cities_does_not_query_secondary_when_complete(self):
        for name, code in (("南京", "320100"), ("成都", "510100"), ("北京", "110000"),
                           ("杭州", "330100"), ("西安", "610100"), ("广州", "440100")):
            district = {"districts": [{"name": name + "市", "adcode": code, "center": "116,32"}]}
            cast = {"dayweather": "多云", "date": self.today}
            weather = {"forecasts": [{"city": name, "adcode": "999999", "casts": [dict(cast, dayweather="雨")]},
                                     {"city": name, "adcode": code, "casts": [dict(cast, date="bad"), cast]}]}
            with patch.object(amap, "_amap_query", side_effect=[district, weather]) as query, patch.object(
                forecast, "_hourly"
            ) as hourly:
                rows = self.service.get_weather(name+"市", self.today, self.today)
                self.assertEqual([f.day_weather for f in rows], ["多云"])
                self.assertEqual(query.call_count, 2)
                hourly.assert_not_called()

    def test_empty_district_recovers_and_hourly_uses_only_correct_dates(self):
        geo = {"geocodes": [{"level":"市", "city":"南京市", "location":"118.80,32.06", "adcode":"320100"}]}
        rows = [{"city": "南京市", "adcode": "320100", "casts": []}]
        responses = [{"districts":[]}, geo, {"forecasts":rows},
                     {"districts":[{"name":"南京市", "adcode":"320100", "center":"118.80,32.06"}]}]
        with patch.object(amap, "_amap_query", side_effect=responses), patch.object(forecast.requests, "get") as get:
            get.return_value.json.return_value = {"hourly": {
                "time": ["bad"]+[f"{self.today}T{i:02d}:00" for i in range(24)],
                "weather_code": [95.0]*25, "temperature_2m": [20]*25}}
            result = self.service.get_weather("南京", self.today, self.today)
            self.assertEqual([(x.source, x.day_weather) for x in result], [("Open-Meteo","雷雨")])
            self.assertEqual(get.call_args.kwargs["params"]["longitude"], 118.8)
            self.assertEqual(amap._district("南京")["adcode"], "320100")

    def test_outside_forecast_window_is_not_replaced_by_current_weather(self):
        late = (date.fromisoformat(self.today) + timedelta(days=16)).isoformat()
        with patch.object(amap, "_amap_query") as query, patch.object(forecast, "_hourly") as hourly:
            self.assertEqual(self.service.get_weather("南京", late, late), [])
            self.assertIn("16 天", forecast.missing_forecast_note(late))
            query.assert_not_called()
            hourly.assert_not_called()
