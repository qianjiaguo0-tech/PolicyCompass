from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.application import Application
from app.models.policy import Policy
from app.models.user import User
from app.schemas.application import ApplicationCreate, ApplicationResponse, FeedbackRequest
from app.schemas.common import ResponseModel

router = APIRouter()


def _to_application_response(app: Application, policy: Policy | None) -> ApplicationResponse:
    support_details = policy.support_details if policy and isinstance(policy.support_details, dict) else {}
    policy_amount = None
    if isinstance(support_details, dict):
        # Compatible with both old/new support_details keys.
        policy_amount = support_details.get("max_amount") or support_details.get("amount")
    return ApplicationResponse(
        id=app.id,
        user_id=app.user_id,
        entity_id=app.entity_id,
        entity_type=app.entity_type,
        policy_id=app.policy_id,
        status=app.status,
        material_package=app.material_package,
        pre_review_result=app.pre_review_result,
        pre_review_type=app.pre_review_type,
        redirect_url=app.redirect_url,
        estimated_review_stage=app.estimated_review_stage,
        estimated_result_date=app.estimated_result_date,
        actual_result=app.actual_result,
        reject_reason=app.reject_reason,
        result_screenshot_url=app.result_screenshot_url,
        grant_amount=app.grant_amount,
        progress_logs=app.progress_logs,
        policy_title=policy.title if policy else None,
        policy_agency=policy.issuing_authority if policy else None,
        policy_amount=str(policy_amount) if policy_amount is not None else None,
        created_at=app.created_at,
        updated_at=app.updated_at,
    )


@router.get("", response_model=ResponseModel[list[ApplicationResponse]])
async def list_applications(
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = (
        select(Application, Policy)
        .where(Application.user_id == current_user.id)
        .join(Policy, Application.policy_id == Policy.id, isouter=True)
    )
    if status:
        query = query.where(Application.status == status)
    result = await db.execute(query.order_by(Application.created_at.desc()))
    items = [_to_application_response(app, policy) for app, policy in result.all()]
    return ResponseModel(data=items)


@router.post("", response_model=ResponseModel[ApplicationResponse])
async def create_application(
    body: ApplicationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    app = Application(
        id=uuid4().hex,
        user_id=current_user.id,
        entity_id=body.entity_id,
        entity_type=body.entity_type,
        policy_id=body.policy_id,
        status="draft",
    )
    db.add(app)
    await db.commit()
    await db.refresh(app)
    policy = (
        await db.execute(select(Policy).where(Policy.id == app.policy_id))
    ).scalar_one_or_none()
    return ResponseModel(data=_to_application_response(app, policy))


@router.get("/{application_id}", response_model=ResponseModel[ApplicationResponse])
async def get_application(
    application_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Application, Policy)
        .where(Application.id == application_id, Application.user_id == current_user.id)
        .join(Policy, Application.policy_id == Policy.id, isouter=True)
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="申报记录不存在")
    app, policy = row
    return ResponseModel(data=_to_application_response(app, policy))


@router.post("/{application_id}/feedback", response_model=ResponseModel)
async def submit_feedback(
    application_id: str,
    body: FeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Application).where(Application.id == application_id, Application.user_id == current_user.id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="申报记录不存在")
    app.actual_result = body.result
    app.actual_result_time = datetime.now(timezone.utc)
    app.reject_reason = body.reject_reason
    app.grant_amount = body.grant_amount
    app.status = body.result
    await db.commit()
    return ResponseModel(message="反馈提交成功")


@router.get("/{application_id}/progress", response_model=ResponseModel)
async def get_progress(
    application_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Application).where(Application.id == application_id, Application.user_id == current_user.id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="申报记录不存在")
    return ResponseModel(data={
        "application_id": app.id,
        "status": app.status,
        "estimated_review_stage": app.estimated_review_stage,
        "estimated_result_date": str(app.estimated_result_date) if app.estimated_result_date else None,
        "actual_result": app.actual_result,
        "progress_logs": app.progress_logs or [],
    })
