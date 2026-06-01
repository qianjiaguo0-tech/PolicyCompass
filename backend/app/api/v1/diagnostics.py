from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.common import AnyResponseModel, ResponseModel
from app.services.project_diagnostics import build_readiness_report

router = APIRouter()


@router.get("/readiness", response_model=AnyResponseModel)
async def get_project_readiness(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = await build_readiness_report(db, current_user=current_user)
    return ResponseModel(data=report)
