from datetime import datetime, timezone
import asyncio
import json
import re
from uuid import uuid4

import io

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.application import Application
from app.models.enterprise import Enterprise
from app.models.enterprise_achievement import EnterpriseAchievement
from app.models.material import Material
from app.models.policy import Policy
from app.models.user import User
from app.schemas.achievement import AchievementResponse
from app.schemas.application import ApplicationCreate, ApplicationMaterialGenerateRequest, ApplicationResponse, FeedbackRequest
from app.schemas.common import ResponseModel
from app.utils.policy_cleaning import clean_policy_text, clean_policy_title

router = APIRouter()
AMOUNT_ESTIMATE_VERSION = "v1"


def _json_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def _extract_json_object(value: str) -> dict:
    raw = (value or "{}").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, flags=re.S)
        if not match:
            raise
        parsed = json.loads(match.group(0))
    return parsed if isinstance(parsed, dict) else {}


def _list_from_json(value, keys: list[str]) -> list[str]:
    if not isinstance(value, dict):
        return []
    for key in keys:
        rows = value.get(key)
        if isinstance(rows, list):
            items: list[str] = []
            for row in rows:
                if isinstance(row, str):
                    items.append(row)
                elif isinstance(row, dict):
                    text = row.get("text") or row.get("name") or row.get("requirement") or row.get("description")
                    if text:
                        items.append(str(text))
            return [item for item in items if item.strip()]
    return []


DEFAULT_REQUIRED_ITEMS = [
    "申报主体基础信息表",
    "营业执照或统一社会信用代码证明",
    "项目/技术方案说明",
    "近一年财务或经营情况证明",
    "相关资质、知识产权或成果证明",
    "信用承诺书",
]


def _policy_required_items(policy: Policy) -> list[str]:
    conditions = policy.conditions if isinstance(policy.conditions, dict) else {}
    prerequisites = policy.prerequisites if isinstance(policy.prerequisites, dict) else {}
    materials_required = policy.materials_required if isinstance(policy.materials_required, dict) else {}
    application_info = policy.application_info if isinstance(policy.application_info, dict) else {}
    items = _list_from_json(conditions, ["required", "hard_requirements", "items", "conditions"])
    items.extend(_list_from_json(prerequisites, ["qualification", "region", "business_status", "items", "required"]))
    items.extend(_list_from_json(materials_required, ["items", "required", "materials", "checklist", "requirements"]))
    items.extend(_list_from_json(application_info, ["材料清单", "申报材料", "materials", "required_materials"]))

    templates = materials_required.get("templates") if isinstance(materials_required, dict) else None
    if isinstance(templates, list):
        for template in templates:
            if isinstance(template, str):
                items.append(template)
            elif isinstance(template, dict):
                name = template.get("name") or template.get("title") or template.get("description")
                if name:
                    items.append(str(name))

    if not items:
        title = clean_policy_title(policy.title, policy.original_text)
        text = _json_text(policy.conditions) + _json_text(policy.materials_required) + (policy.original_text or "")
        if any(word in text for word in ["联合", "协同", "合作", "联合体"]):
            items.append("联合申报协议或合作证明")
        if any(word in text for word in ["研发", "技术", "项目", "创新"]):
            items.append("项目/技术方案说明")
        if any(word in text for word in ["财务", "投入", "经费", "补贴", "资金"]):
            items.append("财务或资金投入证明")
        if any(word in text for word in ["知识产权", "专利", "软著", "成果"]):
            items.append("知识产权或成果证明")
        if not items:
            items.extend(DEFAULT_REQUIRED_ITEMS)
        if title and title != "未命名政策":
            items.insert(0, f"《{title}》申报表或申请书")

    seen: set[str] = set()
    unique: list[str] = []
    for item in items:
        cleaned = clean_policy_text(item) or ""
        normalized = re.sub(r"\s+", "", cleaned)
        if normalized and normalized not in seen:
            seen.add(normalized)
            unique.append(cleaned.strip())
    return unique[:16]


def _build_material_package(
    *,
    policy: Policy,
    required_items: list[str],
    materials: list[Material],
    evidence_check: list | None = None,
    checklist: list | None = None,
    generated_documents: list | None = None,
    smart_suggestions: list | None = None,
) -> dict:
    title = clean_policy_title(policy.title, policy.original_text)
    uploaded_names = [m.file_name for m in materials]
    if checklist is None:
        checklist = []
        for item in required_items:
            matched = next((name for name in uploaded_names if item in name or name in item), None)
            checklist.append(
                {
                    "name": item,
                    "status": "ready" if matched else "missing",
                    "source": f"已上传材料：{matched}" if matched else "",
                    "note": "" if matched else "请上传对应佐证材料后重新生成",
                }
            )
    return {
        "id": uuid4().hex,
        "policy_id": policy.id,
        "policy_title": title,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "required_items": required_items,
        "evidence_check": evidence_check or [],
        "checklist": checklist,
        "generated_documents": generated_documents or [],
        "smart_suggestions": smart_suggestions
        or [
            "先补齐缺失材料，再发起 AI 生成。",
            "正式提交前请以政策原文和官方申报系统要求为准。",
        ],
    }


async def _upsert_application_shell(
    *,
    db: AsyncSession,
    current_user: User,
    body: ApplicationMaterialGenerateRequest,
    policy: Policy,
    enterprise: Enterprise | None,
    material_package: dict,
    status: str = "generating",
) -> Application:
    existing = (
        await db.execute(
            select(Application).where(
                Application.user_id == current_user.id,
                Application.entity_id == body.entity_id,
                Application.entity_type == body.entity_type,
                Application.policy_id == body.policy_id,
            )
        )
    ).scalar_one_or_none()
    app = existing or Application(
        id=uuid4().hex,
        user_id=current_user.id,
        entity_id=body.entity_id,
        entity_type=body.entity_type,
        policy_id=body.policy_id,
    )
    if not existing:
        db.add(app)
    app.status = status
    app.material_package = material_package
    app.progress_logs = {
        "logs": [
            {
                "time": datetime.now(timezone.utc).isoformat(),
                "action": "生成申报材料清单",
                "message": f"已根据《{clean_policy_title(policy.title, policy.original_text)}》生成申报材料清单",
            }
        ]
    }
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
    return app


def _enterprise_payload(enterprise: Enterprise | None) -> dict:
    if not enterprise:
        return {}
    return {
        "id": enterprise.id,
        "name": enterprise.name,
        "credit_code": enterprise.credit_code,
        "basic_info": enterprise.basic_info,
        "operation_data": enterprise.operation_data,
        "certifications": enterprise.certifications,
        "intellectual_property": enterprise.intellectual_property,
        "ai_compliance": enterprise.ai_compliance,
        "general_compliance": enterprise.general_compliance,
        "implicit_tags": enterprise.implicit_tags,
        "completeness_score": enterprise.completeness_score,
    }


def _materials_payload(materials: list[Material]) -> list[dict]:
    return [
        {
            "id": material.id,
            "file_name": material.file_name,
            "category": material.category,
            "material_type": material.material_type,
            "ocr_content": (material.ocr_content or "")[:6000],
            "extracted_data": material.extracted_data,
        }
        for material in materials
    ]


async def _llm_generate_material_package(policy: Policy, enterprise: Enterprise | None, materials: list[Material], required_items: list[str]) -> dict:
    if not settings.QWEN_API_KEY:
        raise HTTPException(status_code=500, detail="未配置大模型 API，无法生成申报材料")

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=180.0)
    policy_payload = {
        "id": policy.id,
        "title": clean_policy_title(policy.title, policy.original_text),
        "issuing_authority": policy.issuing_authority,
        "region": policy.region,
        "policy_type": policy.policy_type,
        "support_domain": policy.support_domain,
        "applicable_target": policy.applicable_target,
        "interpretation": clean_policy_text(policy.interpretation),
        "conditions": policy.conditions,
        "materials_required": policy.materials_required,
        "application_info": policy.application_info,
        "support_details": policy.support_details,
        "original_text": (clean_policy_text(policy.original_text) or "")[:8000],
    }
    prompt = f"""
你是政策申报材料生成助手。请先核验必要佐证材料是否齐备，再生成申报材料包。

严格规则：
1. 必须逐条核验 required_items，每条都要从 uploaded_materials 中找到明确证据才可标记 verified。
2. 如果任一 required_item 缺少证据，generated_documents 必须为空，并在 missing_requirements 中列出缺失项。
3. 不得编造企业事实；申报材料只能基于 enterprise 和 uploaded_materials。
4. 输出严格 JSON，不要 Markdown。

输出 JSON 结构：
{{
  "evidence_check": [
    {{"requirement":"必要项","status":"verified|missing","evidence":"证据摘要","material_name":"来源文件名或空"}}
  ],
  "missing_requirements": ["缺失项"],
  "checklist": [
    {{"name":"材料名","status":"ready|missing|warning","source":"来源说明","note":"备注"}}
  ],
  "generated_documents": [
    {{"name":"项目申报书初稿","content":"完整正文"}},
    {{"name":"企业及项目情况说明","content":"完整正文"}},
    {{"name":"佐证材料清单","content":"完整正文"}}
  ],
  "smart_suggestions": ["后续建议"]
}}

required_items:
{json.dumps(required_items, ensure_ascii=False)}

policy:
{json.dumps(policy_payload, ensure_ascii=False)}

enterprise:
{json.dumps(_enterprise_payload(enterprise), ensure_ascii=False)}

uploaded_materials:
{json.dumps(_materials_payload(materials), ensure_ascii=False)}
"""

    def _call() -> dict:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是严谨的政策申报材料生成助手，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
        return _extract_json_object(resp.choices[0].message.content or "{}")

    try:
        return await asyncio.to_thread(_call)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"大模型生成申报材料失败：{exc}") from exc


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
        policy_title=clean_policy_title(policy.title, policy.original_text) if policy else None,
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


@router.post("/generate-material", response_model=ResponseModel[ApplicationResponse])
async def generate_application_material(
    body: ApplicationMaterialGenerateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    policy = (
        await db.execute(select(Policy).where(Policy.id == body.policy_id))
    ).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")

    enterprise = None
    if body.entity_type == "enterprise":
        enterprise = (
            await db.execute(
                select(Enterprise).where(
                    Enterprise.id == body.entity_id,
                    Enterprise.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if not enterprise:
            raise HTTPException(status_code=404, detail="企业画像不存在")

    materials = (
        await db.execute(
            select(Material).where(
                Material.user_id == current_user.id,
                Material.entity_id == body.entity_id,
                Material.entity_type == body.entity_type,
            )
        )
    ).scalars().all()
    required_items = _policy_required_items(policy)
    if not materials:
        material_package = _build_material_package(policy=policy, required_items=required_items, materials=[])
        app = await _upsert_application_shell(
            db=db,
            current_user=current_user,
            body=body,
            policy=policy,
            enterprise=enterprise,
            material_package=material_package,
            status="draft",
        )
        return ResponseModel(data=_to_application_response(app, policy), message="已生成申报材料清单，请先上传缺失佐证材料")

    if not required_items:
        raise HTTPException(status_code=400, detail={"message": "当前政策缺少必要材料清单，请先完成政策结构化", "missing_requirements": []})

    try:
        package = await _llm_generate_material_package(policy, enterprise, list(materials), required_items)
    except HTTPException as exc:
        material_package = _build_material_package(
            policy=policy,
            required_items=required_items,
            materials=list(materials),
            smart_suggestions=[
                "当前 AI 材料正文生成不可用，已先生成材料清单。",
                "请补齐缺失或预警材料后稍后重试 AI 生成。",
            ],
        )
        app = await _upsert_application_shell(
            db=db,
            current_user=current_user,
            body=body,
            policy=policy,
            enterprise=enterprise,
            material_package=material_package,
            status="draft",
        )
        return ResponseModel(data=_to_application_response(app, policy), message=f"已生成材料清单，AI 正文生成暂不可用：{exc.detail}")
    evidence_check = package.get("evidence_check") if isinstance(package.get("evidence_check"), list) else []
    missing_requirements = [
        str(item)
        for item in (package.get("missing_requirements") if isinstance(package.get("missing_requirements"), list) else [])
        if str(item).strip()
    ]
    for item in evidence_check:
        if isinstance(item, dict) and item.get("status") != "verified":
            req = item.get("requirement")
            if req and str(req) not in missing_requirements:
                missing_requirements.append(str(req))

    if missing_requirements:
        checklist = package.get("checklist") if isinstance(package.get("checklist"), list) else None
        material_package = _build_material_package(
            policy=policy,
            required_items=required_items,
            materials=list(materials),
            evidence_check=evidence_check,
            checklist=checklist,
            smart_suggestions=[
                "必要佐证材料尚未齐备，先补齐缺失项后再生成正文。",
                *[f"待补：{item}" for item in missing_requirements[:5]],
            ],
        )
        app = await _upsert_application_shell(
            db=db,
            current_user=current_user,
            body=body,
            policy=policy,
            enterprise=enterprise,
            material_package=material_package,
            status="draft",
        )
        return ResponseModel(data=_to_application_response(app, policy), message="已生成材料清单，必要佐证材料尚未齐备")

    checklist = package.get("checklist") if isinstance(package.get("checklist"), list) else []
    generated_documents = package.get("generated_documents") if isinstance(package.get("generated_documents"), list) else []
    if not generated_documents:
        material_package = _build_material_package(
            policy=policy,
            required_items=required_items,
            materials=list(materials),
            evidence_check=evidence_check,
            checklist=checklist,
            smart_suggestions=["AI 未返回可用正文，已保留材料清单，请稍后重试。"],
        )
        app = await _upsert_application_shell(
            db=db,
            current_user=current_user,
            body=body,
            policy=policy,
            enterprise=enterprise,
            material_package=material_package,
            status="draft",
        )
        return ResponseModel(data=_to_application_response(app, policy), message="已生成材料清单，AI 正文待重新生成")

    material_package = {
        "id": uuid4().hex,
        "policy_id": policy.id,
        "policy_title": clean_policy_title(policy.title, policy.original_text),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "required_items": required_items,
        "evidence_check": evidence_check,
        "checklist": checklist
        or [
            {
                "name": item,
                "status": "ready",
                "source": "已由上传材料完成佐证",
                "note": "",
            }
            for item in required_items
        ],
        "generated_documents": generated_documents,
        "smart_suggestions": package.get("smart_suggestions") if isinstance(package.get("smart_suggestions"), list) else [],
    }

    existing = (
        await db.execute(
            select(Application).where(
                Application.user_id == current_user.id,
                Application.entity_id == body.entity_id,
                Application.entity_type == body.entity_type,
                Application.policy_id == body.policy_id,
            )
        )
    ).scalar_one_or_none()
    app = existing or Application(
        id=uuid4().hex,
        user_id=current_user.id,
        entity_id=body.entity_id,
        entity_type=body.entity_type,
        policy_id=body.policy_id,
    )
    if not existing:
        db.add(app)
    app.status = "generating"
    app.material_package = material_package
    app.progress_logs = {
        "logs": [
            {
                "time": datetime.now(timezone.utc).isoformat(),
                "action": "AI 生成申报材料",
                "message": f"已基于 {len(materials)} 份上传材料生成申报材料包",
            }
        ]
    }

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
    return ResponseModel(data=_to_application_response(app, policy, computed), message="申报材料生成成功")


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

    # On pass, auto-create an enterprise achievement record.
    if body.result == "passed":
        policy = (
            await db.execute(select(Policy).where(Policy.id == app.policy_id))
        ).scalar_one_or_none()
        existing = (
            await db.execute(
                select(EnterpriseAchievement).where(
                    EnterpriseAchievement.application_id == app.id,
                    EnterpriseAchievement.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if not existing:
            achievement_type = "other"
            title = f"获得政策支持"
            if policy:
                p_type = policy.policy_type or ""
                title = policy.title or f"政策 {app.policy_id}"
                if "资质" in p_type or "认定" in p_type:
                    achievement_type = "certification"
                    title = f"获得{p_type}"
                elif any(kw in p_type for kw in ["补贴", "资金", "奖励", "补助"]):
                    achievement_type = "funding"
                elif "备案" in p_type:
                    achievement_type = "filing"

            achievement = EnterpriseAchievement(
                id=uuid4().hex,
                user_id=current_user.id,
                enterprise_id=app.entity_id,
                policy_id=app.policy_id,
                application_id=app.id,
                achievement_type=achievement_type,
                title=title,
                description=f"通过 {app.policy_id} 申报，获得政策支持",
                grant_amount=body.grant_amount,
                granted_at=body.grant_amount and datetime.now(timezone.utc).date() or None,
                evidence={
                    "policy_id": app.policy_id,
                    "application_id": app.id,
                    "result": "passed",
                    "grant_amount": body.grant_amount,
                },
            )
            db.add(achievement)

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


@router.get("/{application_id}/export-docx")
async def export_application_docx(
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

    pkg = app.material_package if isinstance(app.material_package, dict) else {}
    docs = pkg.get("generated_documents")
    if not isinstance(docs, list) or not docs:
        raise HTTPException(status_code=400, detail="尚未生成申报材料，请先生成材料后再导出")

    policy_title = pkg.get("policy_title") or "政策申报材料"
    safe_title = "".join(c if c.isalnum() or c in "._- " else "_" for c in policy_title).rstrip()

    try:
        from docx import Document
    except ImportError:
        raise HTTPException(status_code=500, detail="python-docx 未安装，请联系管理员")

    doc = Document()
    doc.styles["Normal"].font.name = "SimSun"
    doc.styles["Normal"].font.size = doc.styles["Normal"].font.size  # keep default 11pt

    title_heading = doc.add_heading(policy_title, level=0)
    title_heading.alignment = 1  # center

    for item in docs:
        name = item.get("name") if isinstance(item, dict) else None
        content = item.get("content") if isinstance(item, dict) else None
        if not name or not content:
            continue
        doc.add_heading(name, level=1)
        for para_text in str(content).split("\n"):
            p = doc.add_paragraph()
            p.paragraph_format.space_after = doc.styles["Normal"].paragraph_format.space_after
            run = p.add_run(para_text.strip() or " ")
            run.font.name = "SimSun"

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    filename = f"{safe_title}_申报材料包.docx"
    from urllib.parse import quote
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )
