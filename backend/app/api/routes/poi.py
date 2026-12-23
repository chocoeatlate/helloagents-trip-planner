"""POI相关API路由"""

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from typing import Annotated, List, Optional
from ...services.amap_service import get_amap_service
from ...services.photo_ranking import image_bytes
from ...services.attraction_photos import select_alternative_photo, select_attraction_photos

router = APIRouter(prefix="/poi", tags=["地点"])


class POIDetailResponse(BaseModel):
    """POI详情响应"""
    success: bool
    message: str
    data: Optional[dict] = None


@router.get(
    "/detail/{poi_id}",
    response_model=POIDetailResponse,
    summary="查看地点详情",
    description="查看地点信息和图片"
)
def get_poi_detail(poi_id: str):
    """
    获取POI详情
    
    Args:
        poi_id: POI ID
        
    Returns:
        POI详情响应
    """
    try:
        amap_service = get_amap_service()
        
        # 调用高德地图POI详情API
        result = amap_service.get_poi_detail(poi_id)
        
        return POIDetailResponse(
            success=True,
            message="已获取地点详情",
            data=result
        )
        
    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法查看地点详情，请稍后再试。") from None


@router.get(
    "/search",
    summary="搜索地点",
    description="按关键词搜索地点"
)
def search_poi(keywords: str, city: str = "北京"):
    """
    搜索POI

    Args:
        keywords: 搜索关键词
        city: 城市名称

    Returns:
        搜索结果
    """
    try:
        amap_service = get_amap_service()
        result = amap_service.search_poi(keywords, city)

        return {
            "success": True,
            "message": "搜索成功",
            "data": result
        }

    except Exception:
        raise HTTPException(status_code=500, detail="暂时无法搜索地点，请稍后再试。") from None


@router.get(
    "/photo",
    summary="获取景点图片",
    description="按城市和景点匹配实景照片，优先展示有辨识度的画面"
)
def get_attraction_photo(name: str, city: str = "", exclude: str = "", retry: bool = False):
    # 使用同步路由，让 FastAPI 在线程池中执行外部请求，不阻塞其他接口。
    selection = select_attraction_photos(city, name, exclude[:2048], retry=retry)
    urls = selection.urls
    return {
        "success": True,
        "message": "获取图片成功" if urls else "暂无匹配的景点照片",
        "data": {
            "name": name,
            "photo_url": urls[0] if urls else None,
            "photo_urls": urls,
            "source": selection.source,
            "credit": selection.credit,
        },
    }


@router.get("/photo/alternative", summary="从 Unsplash 获取另一张景点图片")
def get_alternative_photo(
    name: Annotated[str, Query(min_length=1, max_length=200)],
    city: Annotated[str, Query(min_length=1, max_length=80)],
    exclude: Annotated[list[str] | None, Query(max_length=24)] = None,
):
    selection = select_alternative_photo(city, name, [url[:2048] for url in (exclude or [])])
    return {
        "success": True,
        "data": {"photo_urls": selection.urls, "credit": selection.credit},
    }

@router.get("/photo/export", summary="读取导出所用的景点原图")
def export_photo(url: Annotated[str, Query(min_length=1, max_length=4096)]):
    result = image_bytes(url)
    if not result:
        raise HTTPException(status_code=404, detail="暂时无法读取该景点照片。")
    mime, content = result
    return Response(content, media_type=mime, headers={
        "Cache-Control": "private, max-age=1800",
        "X-Content-Type-Options": "nosniff",
    })
