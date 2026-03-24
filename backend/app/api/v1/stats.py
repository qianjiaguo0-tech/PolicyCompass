from typing import Any, Dict

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.homepage_stat import HomePageStat

router = APIRouter()


@router.get("/")
async def get_realtime_stats(db: AsyncSession = Depends(get_db)) -> Dict[str, Any]:
    """
    获取平台实时汇总统计数据
    用于落地页实时数据大屏展示
    """
    latest = (
        await db.execute(
            select(HomePageStat).order_by(HomePageStat.updated_at.desc(), HomePageStat.created_at.desc()).limit(1)
        )
    ).scalar_one_or_none()

    if latest is None:
        data = {
            "total_policies": 0,
            "matched_enterprises": 0,
            "generated_materials": 0,
            "ai_processing_time_saved_hours": 0,
            "success_rate": "0%",
            "top_categories": [],
        }
    else:
        data = {
            "total_policies": int(latest.total_policies or 0),
            "matched_enterprises": int(latest.matched_enterprises or 0),
            "generated_materials": int(latest.generated_materials or 0),
            "ai_processing_time_saved_hours": int(latest.ai_processing_time_saved_hours or 0),
            "success_rate": latest.success_rate or "0%",
            "top_categories": latest.top_categories or [],
        }

    return {
        "status": "success",
        "data": data,
    }
