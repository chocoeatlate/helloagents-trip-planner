"""旅行规划API路由"""

import asyncio
import json
import logging
from concurrent.futures import CancelledError
from threading import Event, Lock

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from ...agents.trip_planner_agent import NoFeasiblePlan, get_trip_planner_agent
from ...models.journey import HubSelection, JourneyError, ServiceUnavailable
from ...models.schemas import (
    DestinationRequest,
    ReplanRequest,
    TripPlan,
    TripPlanResponse,
    validate_travelers,
)
from ...services.trip_inspector import ReviewError, TripInspector

router = APIRouter(prefix="/trip", tags=["旅行规划"])
_planner_lock = Lock()


logger = logging.getLogger(__name__)
_NO_MATCH = "暂时找不到满足全部条件的行程，请调整日期、预算或必去地点。"
_UNAVAILABLE = "规划服务暂时不可用，请稍后再试。"


def _revision(body: ReplanRequest):
    original = body.plan.original_request
    if not original or not body.changes.strip():
        raise HTTPException(status_code=422, detail="需要原始旅行条件和具体修改要求")
    if (original.city, original.start_date, original.end_date) != (
        body.plan.city,
        body.plan.start_date,
        body.plan.end_date,
    ):
        raise HTTPException(status_code=422, detail="原始城市或日期与当前行程不一致")
    request = original.model_copy(deep=True)
    if body.pace is not None:
        request.pace = body.pace
    for field in ("travelers", "custom", "transportation", "accommodation", "preferences"):
        if getattr(body, field) is not None:
            setattr(request, field, getattr(body, field))
    if body.journey:
        request.journey = body.journey
    if request.journey:
        try:
            if request.transportation == "其他" and not request.custom.transportation:
                raise ValueError("请填写其他市内交通方式")
            if (
                request.accommodation == "其他"
                and not request.journey.no_stay
                and not request.custom.accommodation
            ):
                raise ValueError("请填写其他住宿偏好")
            validate_travelers(request.travelers, request.journey.people)
            request.journey.bounds(request.start_date, request.end_date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
    request.revisions.append(body.changes.strip())
    if "budget_limit" in body.model_fields_set:
        request.budget_limit = body.budget_limit
    return request


def _generate(request, previous=None, progress=None):
    try:
        # 共享 Agent 有会话状态，单次规划的反馈和地点缓存不跨请求。
        with _planner_lock:
            if progress:
                progress("searching")
            plan = get_trip_planner_agent().plan_trip(request, previous=previous, progress=progress)
        return TripPlanResponse(success=True, message="行程已生成", data=plan)
    except CancelledError:
        raise
    except HubSelection as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "hub": exc.hub}) from None
    except ServiceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except JourneyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (NoFeasiblePlan, ReviewError):
        raise HTTPException(status_code=422, detail=_NO_MATCH) from None
    except Exception as error:
        logger.error("规划服务异常 (%s)", type(error).__name__)
        raise HTTPException(status_code=502, detail=_UNAVAILABLE) from None


# 普通接口保留给原有客户端，页面使用同一规划过程的进度流。
@router.post("/plan", response_model=TripPlanResponse, summary="生成旅行计划")
def plan_trip(request: DestinationRequest):
    return _generate(request)


@router.post("/replan", response_model=TripPlanResponse, summary="根据当前行程和追加要求重新规划")
def replan_trip(body: ReplanRequest):
    return _generate(_revision(body), body.plan)


async def _events(request, previous=None):
    """只发送阶段和一次最终结果。浏览器断开后，不再发起下一轮请求。"""
    loop = asyncio.get_running_loop()
    events = asyncio.Queue()
    stopped = Event()
    last_stage = None

    def progress(stage):
        nonlocal last_stage
        if stopped.is_set():
            raise CancelledError()
        if stage != last_stage:
            last_stage = stage
            loop.call_soon_threadsafe(events.put_nowait, {"stage": stage})

    def run():
        try:
            response = _generate(request, previous, progress)
            terminal = {"result": response.model_dump(mode="json")}
        except CancelledError:
            return
        except HTTPException as error:
            terminal = (
                {"error": error.detail["message"], "hub": error.detail["hub"]}
                if isinstance(error.detail, dict) and "hub" in error.detail
                else {"error": error.detail}
            )
        except Exception:
            terminal = {"error": _UNAVAILABLE}
        if not stopped.is_set():
            loop.call_soon_threadsafe(events.put_nowait, terminal)

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while True:
            try:
                event = await asyncio.wait_for(events.get(), timeout=10)
            except asyncio.TimeoutError:
                yield "\n"  # 心跳，维持长行程的连接，不伪造进度
                continue
            yield json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n"
            if "stage" not in event:
                return
    finally:
        stopped.set()
        task.cancel()


def _stream(request, previous=None):
    return StreamingResponse(
        _events(request, previous),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/plan/stream", summary="生成行程并返回实际进度")
def plan_stream(request: DestinationRequest):
    return _stream(request)


@router.post("/replan/stream", summary="更新行程并返回实际进度")
def replan_stream(body: ReplanRequest):
    return _stream(_revision(body), body.plan)


@router.post(
    "/review", response_model=TripPlanResponse, summary="按编辑后的顺序重新核算路线、花费和时间"
)
def review_trip(plan: TripPlan):
    try:
        if plan.original_request and plan.original_request.journey:
            if not plan.journey:
                raise JourneyError("抵离安排缺失，请重新规划。")
            with _planner_lock:
                reviewed = get_trip_planner_agent().review_journey(plan)
        else:
            reviewed = TripInspector().review(plan)
    except ServiceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except JourneyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except ValueError:
        raise HTTPException(status_code=422, detail="暂时无法计算这条路线，请调整地点或时间。") from None
    if not reviewed.journey:
        reviewed.adjustments.clear()
    if reviewed.review_issues:
        reviewed.review_issues = ["请调整本次编辑后再保存，或取消编辑并重新规划。"]
    return TripPlanResponse(success=not reviewed.review_issues, data=reviewed)


@router.get("/health", summary="健康检查", description="检查旅行规划服务是否正常")
def health_check():
    """健康检查"""
    try:
        # 检查Agent是否可用
        with _planner_lock:
            agent = get_trip_planner_agent()

        return {
            "status": "healthy",
            "service": "trip-planner",
            "agent_name": agent.planner_agent.name,
            "reviewer": agent.reviewer_agent.name,
            "model": agent.llm.model,
        }
    except Exception:
        raise HTTPException(status_code=503, detail="规划服务暂时不可用")
