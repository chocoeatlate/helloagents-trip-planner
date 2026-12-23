"""地图服务API路由"""

from fastapi import APIRouter, HTTPException, Query, Response
from typing import Optional
from ...models.schemas import (
    POISearchRequest,
    POISearchResponse,
    RouteRequest,
    RouteResponse,
    WeatherResponse
)
from ...services.amap_service import MapUnavailable, get_amap_service, static_map

router = APIRouter(prefix="/map", tags=["地图服务"])


@router.get(
    "/poi",
    response_model=POISearchResponse,
    summary="搜索地点",
    description="按城市和关键词搜索地点"
)
def search_poi(
    keywords: str = Query(..., description="搜索关键词", example="故宫"),
    city: str = Query(..., description="城市", example="北京"),
    citylimit: bool = Query(True, description="是否限制在城市范围内")
):
    """
    搜索POI
    
    Args:
        keywords: 搜索关键词
        city: 城市
        citylimit: 是否限制在城市范围内
        
    Returns:
        POI搜索结果
    """
    try:
        # 获取服务实例
        service = get_amap_service()
        
        # 搜索POI
        pois = service.search_poi(keywords, city, citylimit)
        
        return POISearchResponse(
            success=True,
            message="搜索成功",
            data=pois
        )
        
    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法搜索地点，请稍后再试。") from None


@router.get(
    "/weather",
    response_model=WeatherResponse,
    summary="查询天气",
    description="查询指定城市的天气信息"
)
def get_weather(
    city: str = Query(..., description="城市名称", example="北京")
):
    """
    查询天气
    
    Args:
        city: 城市名称
        
    Returns:
        天气信息
    """
    try:
        # 获取服务实例
        service = get_amap_service()
        
        # 查询天气
        weather_info = service.get_weather(city)
        
        return WeatherResponse(
            success=True,
            message="天气查询成功",
            data=weather_info
        )
        
    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法查看天气，请稍后再试。") from None


@router.post(
    "/route",
    response_model=RouteResponse,
    summary="规划路线",
    description="规划两点之间的路线"
)
def plan_route(request: RouteRequest):
    """
    规划路线
    
    Args:
        request: 路线规划请求
        
    Returns:
        路线信息
    """
    try:
        # 获取服务实例
        service = get_amap_service()
        
        # 规划路线
        route_info = service.plan_route(
            origin_address=request.origin_address,
            destination_address=request.destination_address,
            origin_city=request.origin_city,
            destination_city=request.destination_city,
            route_type=request.route_type
        )
        
        return RouteResponse(
            success=True,
            message="路线规划成功",
            data=route_info
        )
        
    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法规划路线，请稍后再试。") from None


@router.get(
    "/health",
    summary="健康检查",
    description="检查地图服务是否正常"
)
def health_check():
    """健康检查"""
    try:
        # 检查服务是否可用
        service = get_amap_service()
        
        return {
            "status": "healthy",
            "service": "map-service",
            "mcp_tools_count": len(service.mcp_tool._available_tools)
        }
    except Exception:
        raise HTTPException(status_code=503, detail="地图服务暂时不可用，请稍后再试。") from None


@router.get("/export", summary="获取行程导出所用的高德底图")
def export_map(
    longitude: float = Query(..., ge=-180, le=180),
    latitude: float = Query(..., ge=-85, le=85),
    zoom: int = Query(..., ge=1, le=17),
):
    try:
        mime, content = static_map(longitude, latitude, zoom)
    except MapUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return Response(content, media_type=mime, headers={"Cache-Control": "private, max-age=1800"})
