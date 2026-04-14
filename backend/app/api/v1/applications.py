from datetime import datetime, timezone
import json
import re
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.application import Application
from app.models.enterprise import Enterprise
from app.models.policy import Policy
from app.models.user import User
from app.schemas.application import ApplicationCreate, ApplicationResponse, FeedbackRequest
from app.schemas.common import ResponseModel

router = APIRouter()
AMOUNT_ESTIMATE_VERSION = "v1"


def _safe_float(v) -> float | None:
    try:
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _normalize_support_details(policy: Policy | None) -> dict:
    if not policy:
        return {}
    value = policy.support_details
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _parse_amount_candidates(value) -> list[float]:
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if not isinstance(value, str):
        return []
    text = value.replace(",", "").replace("，", "").strip()
    if not text:
        return []
    candidates: list[float] = []
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(亿|万|元)?", text):
        base = float(num)
        if unit == "亿":
            base *= 100000000
        elif unit == "万":
            base *= 10000
        candidates.append(base)
    return candidates


def _pick_max_amount(value) -> float | None:
    cands = _parse_amount_candidates(value)
    return max(cands) if cands else None


def _find_numeric_in_dict(data: dict | None, keys: list[str]) -> float | None:
    if not isinstance(data, dict):
        return None

    def _to_yuan(value, key_name: str) -> float | None:
        if isinstance(value, str):
            cands = _parse_amount_candidates(value)
            if cands:
                return max(cands)
            f = _safe_float(value)
            if f is None:
                return None
            value = f
        if isinstance(value, (int, float)):
            amount = float(value)
            # Numeric value with unit hints in key name.
            if "亿" in key_name:
                return amount * 100000000
            if "万" in key_name:
                return amount * 10000
            return amount
        return None

    normalized_terms = [k.replace(" ", "").lower() for k in keys]
    for key_name, value in data.items():
        kn = str(key_name).replace(" ", "").lower()
        if any(t in kn for t in normalized_terms):
            amount = _to_yuan(value, kn)
            if amount is not None:
                return amount

    # Fallback: attempt to parse string values that carry units explicitly.
    for key_name, value in data.items():
        if isinstance(value, str):
            amount = _to_yuan(value, str(key_name))
            if amount is not None:
                return amount
    return None


def _parse_ratio(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        if v <= 0:
            return None
        return v if v <= 1 else v / 100
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if m:
        return float(m.group(1)) / 100
    cands = _parse_amount_candidates(text)
    if not cands:
        return None
    v = cands[0]
    return v if v <= 1 else v / 100


def _format_to_wan(amount: float) -> str:
    wan = amount / 10000
    if abs(wan - int(wan)) < 1e-9:
        return f"{int(wan)} 万"
    return f"{wan:.1f} 万"


def _estimate_application_amount(app: Application, policy: Policy | None, enterprise: Enterprise | None) -> dict | None:
    support_details = _normalize_support_details(policy)
    cap = None
    ratio = None
    if isinstance(support_details, dict):
        cap = _pick_max_amount(support_details.get("max_amount") or support_details.get("amount") or support_details.get("cap"))
        ratio = _parse_ratio(
            support_details.get("subsidy_ratio")
            or support_details.get("support_ratio")
            or support_details.get("ratio")
            or support_details.get("rate")
        )

    operation_data = enterprise.operation_data if enterprise and isinstance(enterprise.operation_data, dict) else {}
    basic_info = enterprise.basic_info if enterprise and isinstance(enterprise.basic_info, dict) else {}
    rd_expense = _find_numeric_in_dict(operation_data, ["rd_expense", "研发费用", "研发投入", "研发经费", "r_and_d_expense"])
    revenue = _find_numeric_in_dict(operation_data, ["revenue", "annual_revenue", "营收", "营业收入", "收入"])
    if revenue is None:
        revenue = _find_numeric_in_dict(basic_info, ["revenue", "annual_revenue", "营收", "营业收入"])
    completeness = enterprise.completeness_score if enterprise else None

    base_estimate = None
    rule = "fallback"
    if ratio and rd_expense:
        base_estimate = rd_expense * ratio
        rule = "rd_expense_x_ratio"
    elif rd_expense:
        base_estimate = rd_expense * 0.2
        rule = "rd_expense_x_default_ratio"
    elif revenue:
        base_estimate = revenue * 0.03
        rule = "revenue_x_default_ratio"
    elif cap:
        base_estimate = cap * 0.6
        rule = "policy_cap_fallback"

    if base_estimate is None and cap is None:
        return None

    score_factor = 0.6
    if completeness is not None:
        score_factor = max(0.3, min(1.0, float(completeness) / 100.0))

    max_estimate = (base_estimate or 0.0) * score_factor
    if cap is not None and max_estimate > 0:
        max_estimate = min(max_estimate, cap)
    if max_estimate <= 0 and cap is not None:
        max_estimate = cap * 0.6

    min_estimate = max_estimate * 0.6 if max_estimate > 0 else None

    confidence = 0.45
    if ratio and rd_expense:
        confidence += 0.25
    elif rd_expense or revenue:
        confidence += 0.15
    if cap:
        confidence += 0.1
    if completeness is not None:
        confidence += 0.1
    confidence = max(0.1, min(0.95, confidence))

    text = None
    if min_estimate and max_estimate:
        text = f"{_format_to_wan(min_estimate)} - {_format_to_wan(max_estimate)}"
    elif max_estimate:
        text = f"约 {_format_to_wan(max_estimate)}"
    if cap and text:
        text = f"{text}（封顶 {_format_to_wan(cap)}）"

    return {
        "min": round(min_estimate or 0.0, 2) if min_estimate else None,
        "max": round(max_estimate, 2) if max_estimate else None,
        "text": text,
        "confidence": round(confidence, 2),
        "explain": {
            "rule": rule,
            "policy_cap": cap,
            "ratio": ratio,
            "rd_expense": rd_expense,
            "revenue": revenue,
            "completeness_score": completeness,
        },
        "version": AMOUNT_ESTIMATE_VERSION,
    }


def _to_application_response(app: Application, policy: Policy | None, amount_estimate: dict | None = None) -> ApplicationResponse:
    support_details = _normalize_support_details(policy)
    policy_amount = None
    if isinstance(support_details, dict):
        # Compatible with both old/new support_details keys.
        policy_amount = support_details.get("max_amount") or support_details.get("amount")
    estimate_min = app.estimated_amount_min
    estimate_max = app.estimated_amount_max
    estimate_text = app.estimated_amount_text
    estimate_confidence = app.estimated_amount_confidence
    estimate_explain = app.estimated_amount_explain
    estimate_version = app.estimated_amount_version
    if amount_estimate:
        estimate_min = amount_estimate.get("min")
        estimate_max = amount_estimate.get("max")
        estimate_text = amount_estimate.get("text")
        estimate_confidence = amount_estimate.get("confidence")
        estimate_explain = amount_estimate.get("explain")
        estimate_version = amount_estimate.get("version")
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
        estimated_amount_min=estimate_min,
        estimated_amount_max=estimate_max,
        estimated_amount_text=estimate_text,
        estimated_amount_confidence=estimate_confidence,
        estimated_amount_explain=estimate_explain,
        estimated_amount_version=estimate_version,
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
    rows = result.all()
    enterprise_ids = {app.entity_id for app, _ in rows if app.entity_type == "enterprise" and app.entity_id}
    enterprise_map: dict[str, Enterprise] = {}
    if enterprise_ids:
        ent_rows = await db.execute(select(Enterprise).where(Enterprise.id.in_(enterprise_ids)))
        enterprise_map = {e.id: e for e in ent_rows.scalars().all()}

    items = []
    for app, policy in rows:
        computed = _estimate_application_amount(app, policy, enterprise_map.get(app.entity_id))
        items.append(_to_application_response(app, policy, computed))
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
    enterprise = None
    if app.entity_type == "enterprise":
        enterprise = (
            await db.execute(select(Enterprise).where(Enterprise.id == app.entity_id))
        ).scalar_one_or_none()
    computed = _estimate_application_amount(app, policy, enterprise)
    if computed:
        app.estimated_amount_min = computed.get("min")
        app.estimated_amount_max = computed.get("max")
        app.estimated_amount_text = computed.get("text")
        app.estimated_amount_confidence = computed.get("confidence")
        app.estimated_amount_explain = computed.get("explain")
        app.estimated_amount_version = computed.get("version")
        await db.commit()
        await db.refresh(app)
    return ResponseModel(data=_to_application_response(app, policy, computed))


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
    enterprise = None
    if app.entity_type == "enterprise":
        enterprise = (
            await db.execute(select(Enterprise).where(Enterprise.id == app.entity_id))
        ).scalar_one_or_none()
    computed = _estimate_application_amount(app, policy, enterprise)
    return ResponseModel(data=_to_application_response(app, policy, computed))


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
