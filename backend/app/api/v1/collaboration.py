from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.collaboration_opportunity import CollaborationOpportunity
from app.models.user import User
from app.schemas.collaboration import (
    CollaborationMilestone,
    CollaborationOpportunityDetail,
    CollaborationOpportunityListItem,
)
from app.schemas.common import ResponseModel
from app.services.collaboration_engine import (
    accept_invitation,
    application_id_for_user_opportunity,
    refresh_opportunities,
    reject_invitation,
    send_invitation,
    visible_tags,
)

router = APIRouter()


def _mode_label(mode: str | None) -> str | None:
    mapping = {
        "single_line": "单线主导型",
        "multi_line": "多线共振型",
        "consortium": "多方联合体",
    }
    return mapping.get(mode) if mode else None


def _to_list_item(row: CollaborationOpportunity) -> CollaborationOpportunityListItem:
    return CollaborationOpportunityListItem(
        id=row.id,
        level=row.level,
        type=row.collab_type,
        policyTitle=row.policy_title,
        partnerName=row.partner_name,
        partnerInfo=row.partner_info,
        description=row.description,
        matchReason=row.match_reason,
        blocker=row.blocker,
        expectedReturn=row.expected_return,
        status=row.status,
        statusLabel=row.status_label,
        updatedAt=row.updated_at,
    )


def _to_detail(row: CollaborationOpportunity, application_id: str | None = None) -> CollaborationOpportunityDetail:
    milestones = row.milestones if isinstance(row.milestones, list) else []
    milestone_items: list[CollaborationMilestone] = []
    for item in milestones:
        if isinstance(item, dict):
            milestone_items.append(
                CollaborationMilestone(
                    step=str(item.get("step") or ""),
                    owner=str(item.get("owner")) if item.get("owner") is not None else None,
                    eta=str(item.get("eta")) if item.get("eta") is not None else None,
                    status=str(item.get("status")) if item.get("status") is not None else None,
                )
            )
    return CollaborationOpportunityDetail(
        id=row.id,
        level=row.level,
        type=row.collab_type,
        policyTitle=row.policy_title,
        partnerName=row.partner_name,
        partnerInfo=row.partner_info,
        description=row.description,
        matchReason=row.match_reason,
        blocker=row.blocker,
        expectedReturn=row.expected_return,
        status=row.status,
        statusLabel=row.status_label,
        collaborationMode=row.collaboration_mode,
        collaborationModeLabel=_mode_label(row.collaboration_mode),
        leadParty=row.lead_party,
        myRole=row.my_role,
        partnerRole=row.partner_role,
        consortiumMembers=[str(x) for x in (row.consortium_members or [])],
        implicitTags=visible_tags(row.implicit_tags),
        milestones=milestone_items,
        riskSuggestions=[str(x) for x in (row.risk_suggestions or [])],
        recommendedActions=[str(x) for x in (row.recommended_actions or [])],
        applicationId=application_id,
        updatedAt=row.updated_at,
    )


@router.post("/opportunities/refresh", response_model=ResponseModel[dict])
async def refresh_my_opportunities(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await refresh_opportunities(db, current_user)
    return ResponseModel(data=data, message="协同机会已刷新")


@router.get("/opportunities", response_model=ResponseModel[list[CollaborationOpportunityListItem]])
async def list_opportunities(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        await db.execute(
            select(CollaborationOpportunity)
            .where(
                CollaborationOpportunity.user_id == current_user.id,
                CollaborationOpportunity.status.in_(["suggested", "invited", "pending_response", "needs_info"]),
            )
            .order_by(CollaborationOpportunity.updated_at.desc())
        )
    ).scalars().all()
    return ResponseModel(data=[_to_list_item(row) for row in rows])


@router.get("/needs", response_model=ResponseModel[list[CollaborationOpportunityListItem]])
async def list_needs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        await db.execute(
            select(CollaborationOpportunity)
            .where(
                CollaborationOpportunity.user_id == current_user.id,
                CollaborationOpportunity.status == "received",
            )
            .order_by(CollaborationOpportunity.updated_at.desc())
        )
    ).scalars().all()
    return ResponseModel(data=[_to_list_item(row) for row in rows])


@router.get("/records", response_model=ResponseModel[list[CollaborationOpportunityListItem]])
async def list_records(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        await db.execute(
            select(CollaborationOpportunity)
            .where(
                CollaborationOpportunity.user_id == current_user.id,
                CollaborationOpportunity.status == "connected",
            )
            .order_by(CollaborationOpportunity.updated_at.desc())
        )
    ).scalars().all()
    return ResponseModel(data=[_to_list_item(row) for row in rows])


@router.get("/opportunities/{opportunity_id}", response_model=ResponseModel[CollaborationOpportunityDetail])
async def get_opportunity_detail(
    opportunity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = (
        await db.execute(
            select(CollaborationOpportunity).where(
                CollaborationOpportunity.id == opportunity_id,
                CollaborationOpportunity.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="协同机会不存在")
    application_id = await application_id_for_user_opportunity(db, current_user, row)
    return ResponseModel(data=_to_detail(row, application_id))


@router.post("/opportunities/{opportunity_id}/connect", response_model=ResponseModel[dict])
async def send_connect_request(
    opportunity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await send_invitation(db, current_user, opportunity_id)
    return ResponseModel(data=data, message="已发起协同邀请")


@router.post("/opportunities/{opportunity_id}/accept", response_model=ResponseModel[dict])
async def accept_collaboration_request(
    opportunity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await accept_invitation(db, current_user, opportunity_id)
    return ResponseModel(data=data, message="已接受协同邀请")


@router.post("/opportunities/{opportunity_id}/reject", response_model=ResponseModel[dict])
async def reject_collaboration_request(
    opportunity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = await reject_invitation(db, current_user, opportunity_id)
    return ResponseModel(data=data, message="已拒绝协同邀请")
