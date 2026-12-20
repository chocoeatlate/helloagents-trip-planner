"""旅行规划API路由"""

from fastapi import APIRouter, HTTPException
from threading import Lock
from ...models.schemas import (
    TripRequest,
    TripPlan,
    TripPlanResponse,
    ReplanRequest,
)
from ...agents.trip_planner_agent import get_trip_planner_agent
from ...services.trip_inspector import ReviewError, TripInspector

router = APIRouter(prefix="/trip", tags=["旅行规划"])
_planner_lock = Lock()


@router.post(
    "/plan",
    response_model=TripPlanResponse,
    summary="生成旅行计划",
    description="根据用户输入的旅行需求,生成详细的旅行计划"
)
def plan_trip(request: TripRequest):
    """
    生成旅行计划

    Args:
        request: 旅行请求参数

    Returns:
        旅行计划响应
    """
    try:
        print(f"\n{'='*60}")
        print(f"📥 收到旅行规划请求:")
        print(f"   城市: {request.city}")
        print(f"   日期: {request.start_date} - {request.end_date}")
        print(f"   天数: {request.travel_days}")
        print(f"{'='*60}\n")

        # 获取Agent实例
        print("🔄 获取多智能体系统实例...")
        # 共享 Agent 有会话状态，在工作线程内逐次规划，避免阻塞地图和配图接口。
        with _planner_lock:
            agent = get_trip_planner_agent()
            print("🚀 开始生成旅行计划...")
            trip_plan = agent.plan_trip(request)

        print("✅ 旅行计划生成成功,准备返回响应\n")

        return TripPlanResponse(
            success=True,
            message="旅行计划生成成功",
            data=trip_plan
        )

    except ReviewError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except Exception as error:
        print(f"生成旅行计划失败: {type(error).__name__}")
        raise HTTPException(
            status_code=502,
            detail="规划服务暂时不可用，请稍后重试",
        ) from None


@router.post("/replan", response_model=TripPlanResponse, summary="根据上版行程与追加要求重新规划")
def replan_trip(body: ReplanRequest):
    original = body.plan.original_request
    if not original or not body.changes.strip():
        raise HTTPException(status_code=422, detail="需要原始旅行条件和具体修改要求")
    if (original.city, original.start_date, original.end_date) != (
        body.plan.city, body.plan.start_date, body.plan.end_date
    ):
        raise HTTPException(status_code=422, detail="原始城市或日期与当前行程不一致")
    request = original.model_copy(deep=True)
    request.revisions.append(body.changes.strip())
    if "budget_limit" in body.model_fields_set:
        request.budget_limit = body.budget_limit
    try:
        with _planner_lock:
            updated = get_trip_planner_agent().plan_trip(request, previous=body.plan)
    except ReviewError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    except Exception:
        raise HTTPException(status_code=502, detail="重新规划暂时不可用，原行程已保留") from None
    return TripPlanResponse(success=True, message="已按新要求规划", data=updated)


@router.post("/review", response_model=TripPlanResponse, summary="按编辑后的顺序重新核算路线、花费和时间")
def review_trip(plan: TripPlan):
    try:
        reviewed = TripInspector().review(plan)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    return TripPlanResponse(success=not reviewed.review_issues, message="。".join(reviewed.review_issues), data=reviewed)


@router.get(
    "/health",
    summary="健康检查",
    description="检查旅行规划服务是否正常"
)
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
            "model": agent.llm.model
        }
    except Exception as e:
        raise HTTPException(
            status_code=503,
            detail="规划服务暂时不可用"
        )

