"""离线验证规划等待上限、断线及并发返回，不请求地图和模型。"""

import asyncio
import json
from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

from app.api.routes import trip
from app.models.schemas import DayPlan, TripPlan
from app.services.planning_time import remaining_seconds


async def collect(request):
    return [
        json.loads(line)
        async for line in trip._events(request, defer_photos=True)
        if line.strip()
    ]


class PlanningResponseTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = SimpleNamespace(travel_days=1)
        self.started, self.release, self.stopped = Event(), Event(), Event()

    def slow(self, request, *, progress, **kwargs):
        progress("checking")
        self.started.set()
        self.release.wait(3)
        try:
            remaining_seconds()
            progress("checking")
        except CancelledError:
            self.stopped.set()
            raise
        raise RuntimeError("慢请求未被取消")

    async def test_deadline_terminates_stream_even_during_external_call(self):
        with patch.object(trip, "_time_limit", return_value=0.3), patch.object(
            trip, "get_trip_planner_agent", return_value=Mock(plan_trip=self.slow)
        ):
            try:
                events = await asyncio.wait_for(collect(self.request), 2)
                self.assertTrue(self.started.is_set())
                self.assertEqual([list(e) for e in events], [["stage"], ["stage"], ["error"]])
                self.assertIn("核对路线与行程超时", events[-1]["error"])
            finally:
                self.release.set()
            self.assertTrue(await asyncio.to_thread(self.stopped.wait, 1))

    async def test_new_plan_finishes_before_previous_call_and_disconnect_stops_work(self):
        day = "2027-01-11"
        plan = TripPlan(
            city="测试市", start_date=day, end_date=day, overall_suggestions="",
            days=[DayPlan(date=day, day_index=0, description="", transportation="步行")],
        )
        fast = Mock()
        fast.plan_trip.return_value = plan
        with patch.object(trip, "get_trip_planner_agent", side_effect=[Mock(plan_trip=self.slow), fast]):
            stream = trip._events(self.request)
            try:
                self.assertIn("searching", await anext(stream))
                self.assertTrue(await asyncio.to_thread(self.started.wait, 1))
                response = await asyncio.wait_for(collect(self.request), 1)
                self.assertTrue(response[-1]["result"]["success"])
                self.assertTrue(fast.plan_trip.call_args.kwargs["defer_photos"])
            finally:
                await stream.aclose()
                self.release.set()
            self.assertTrue(await asyncio.to_thread(self.stopped.wait, 1))

    async def test_unexpected_service_failure_returns_one_safe_error(self):
        with patch.object(trip, "get_trip_planner_agent", side_effect=RuntimeError("private detail")):
            events = await collect(self.request)
            self.assertEqual([e for e in events if "stage" not in e], [{"error": trip._UNAVAILABLE}])
