import asyncio
import json
import os
import re
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, UploadFile
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.database import async_session, get_db
from app.core.security import get_current_user
from app.models.match_result import MatchResult
from app.models.material import Material
from app.models.policy import Policy
from app.models.user import User
from app.schemas.common import ResponseModel
from app.schemas.material import MaterialResponse, MaterialReviewStatusResponse, MaterialUploadResponse

router = APIRouter()


def _fallback_extract_text_schema(filename: str, text: str) -> tuple[dict | None, str | None]:
    extracted: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        delimiter = chr(0xFF1A) if chr(0xFF1A) in line else ":" if ":" in line else None
        if delimiter is None:
            continue
        key, value = line.split(delimiter, 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            extracted[key] = value

    joined = f"{filename}\n{text}"
    normalized_terms: list[str] = []
    concept_rules = {
        "智能网联汽车": ["智能网联", "自动驾驶", "L3", "车路云", "辅助驾驶"],
        "高速道路测试": ["高速", "高速公路测试", "开放道路测试", "道路测试"],
        "前置测试验证": ["封闭场地", "城市道路", "仿真模拟", "测试方案评审"],
        "数据安全合规": ["数据合规", "境内存储", "数据分类分级", "网络安全"],
        "驾驶员培训": ["驾驶员培训", "高速专项培训", "培训时长"],
    }
    for concept, terms in concept_rules.items():
        if any(term.lower() in joined.lower() for term in terms):
            normalized_terms.append(concept)

    metrics: dict[str, float] = {}
    for key, value in extracted.items():
        if "累计安全测试里程" in key:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["累计安全测试里程_公里"] = float(match.group(1))
        if "单车" in key and "里程" in key:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["单车最低安全测试里程_公里"] = float(match.group(1))
        if "培训" in key and "时长" in value:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["驾驶员培训时长_小时"] = float(match.group(1))

    schema = {
        "raw_fields": extracted,
        "entity_name": extracted.get("企业名称"),
        "project_name": extracted.get("项目名称"),
        "industries": [x for x in ["智能网联汽车", "自动驾驶"] if x in joined],
        "technologies": [x for x in ["L3", "高速道路测试", "仿真模拟", "数据合规"] if x in joined],
        "achievements": [
            value
            for key, value in extracted.items()
            if any(term in key for term in ["成果", "测试", "里程", "评审"])
        ],
        "qualifications": [
            value for key, value in extracted.items() if any(term in key for term in ["资质", "评审", "培训"])
        ],
        "compliance": [
            value for key, value in extracted.items() if any(term in key for term in ["安全", "合规", "数据"])
        ],
        "metrics": metrics,
        "normalized_terms": normalized_terms,
        "source_summary": "；".join([f"{k}：{v}" for k, v in list(extracted.items())[:8]]),
        "extractor": "rule_fallback",
    }

    material_type = None
    if re.search(r"项目|成果|测试|里程|方案", joined):
        material_type = "项目成果资料"
    elif re.search(r"营业执照|统一社会信用代码", joined):
        material_type = "证照资料"
    elif re.search(r"审计|财务|营收|研发投入", joined):
        material_type = "财务资料"
    return schema if extracted or normalized_terms else None, material_type


async def _llm_extract_text_schema(filename: str, text: str, fallback_schema: dict | None) -> dict | None:
    if not settings.QWEN_API_KEY:
        return fallback_schema

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=8.0)
    prompt = f"""
请从企业上传资料中抽取政策匹配所需的统一 Schema。只输出严格 JSON，不要 Markdown。
字段：
- entity_name: 企业名称或 null
- project_name: 项目/成果名称或 null
- industries: 字符串数组，行业/赛道
- technologies: 字符串数组，技术关键词，使用通用表述
- achievements: 字符串数组，已完成成果/测试/里程/评审
- qualifications: 字符串数组，资质、认证、第三方评审、培训证明
- compliance: 字符串数组，网络安全、数据安全、合规措施
- metrics: 对象，数值指标，key 使用中文规范名，例如 累计安全测试里程_公里
- normalized_terms: 字符串数组，把不同说法归一成概念，例如 智能网联汽车、高速道路测试、前置测试验证
- source_summary: 80字以内中文摘要
- extractor: 固定为 llm

文件名：{filename}
资料正文：
{text[:6000]}
"""

    def _call() -> dict | None:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策申报材料结构化抽取助手，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
        )
        raw = resp.choices[0].message.content or "{}"
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    try:
        parsed = await asyncio.to_thread(_call)
    except Exception:
        return fallback_schema
    if not parsed:
        return fallback_schema
    if fallback_schema and isinstance(fallback_schema.get("raw_fields"), dict):
        parsed["raw_fields"] = fallback_schema["raw_fields"]
    return parsed


async def _extract_text_material(filename: str, content: bytes) -> tuple[str | None, dict | None, str | None]:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in {".txt", ".md", ".csv"}:
        return None, None, None

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = content.decode("gb18030")
        except UnicodeDecodeError:
            return None, None, None

    fallback_schema, material_type = _fallback_extract_text_schema(filename, text)
    extracted_data = await _llm_extract_text_schema(filename, text, fallback_schema)
    return text.strip() or None, extracted_data, material_type


def _clean_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


async def _llm_review_requirement_evidence(
    *,
    policy: Policy | None,
    material: Material,
    requirement_text: str,
    condition_index: int | None,
) -> dict:
    base_review = {
        "policy_id": policy.id if policy else None,
        "condition_index": condition_index,
        "requirement_text": requirement_text,
        "material_id": material.id,
        "material_name": material.file_name,
        "status": "failed",
        "confidence": 0.0,
        "evidence": [],
        "missing": [],
        "reason": "",
        "structured_facts": {},
        "reviewer": "llm",
    }
    if not settings.QWEN_API_KEY:
        return {
            **base_review,
            "missing": ["未配置大模型 API Key，无法完成材料核验"],
            "reason": "系统未配置大模型，材料已上传但无法判断是否满足该条要求。",
        }

    material_text = material.ocr_content or ""
    extracted_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    policy_payload = {
        "title": policy.title if policy else "",
        "conditions": policy.conditions if policy else {},
        "materials_required": policy.materials_required if policy else {},
        "original_text": (policy.original_text or "")[:3000] if policy else "",
    }
    prompt = f"""
你是政策申报材料核验专家。请判断“上传材料”是否能佐证“政策要求”。
只输出严格 JSON，不要 Markdown，不要解释性前后缀。

输出字段：
- status: "passed" 或 "failed"
- confidence: 0 到 1 的数字
- evidence: 字符串数组，列出材料中能直接支持要求的证据
- missing: 字符串数组，列出缺失或不满足的点
- reason: 120 字以内中文结论
- structured_facts: 对象，抽取本要求相关的关键结构化事实，例如里程、时间、主体、第三方评审、制度名称等

判断规则：
1. 必须从上传材料中找到明确证据，不能因为标题相似就通过。
2. 如果只有部分满足，status 必须为 failed，并在 missing 中说明缺什么。
3. 数值门槛必须核验数值是否达到。
4. 不确定时宁可 failed。

政策信息：
{json.dumps(policy_payload, ensure_ascii=False)}

需要佐证的政策要求：
{requirement_text}

上传材料文件名：
{material.file_name}

上传材料结构化信息：
{json.dumps(extracted_data, ensure_ascii=False)}

上传材料正文：
{material_text[:6000]}
"""

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=90.0, max_retries=1)

    def _call() -> dict | None:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你只输出 JSON。你会严格按政策要求核验材料证据。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        return _clean_json(resp.choices[0].message.content or "{}")

    last_exc: Exception | None = None
    parsed = None
    for _attempt in range(2):
        try:
            parsed = await asyncio.to_thread(_call)
            break
        except Exception as exc:
            last_exc = exc
            await asyncio.sleep(1)
    if last_exc and not parsed:
        return {
            **base_review,
            "error_type": "llm_timeout" if "timed out" in str(last_exc).lower() or "timeout" in str(last_exc).lower() else "llm_error",
            "missing": ["大模型核验调用失败"],
            "reason": f"材料未入库，大模型核验失败：{last_exc}",
        }

    if not parsed:
        return {
            **base_review,
            "error_type": "llm_invalid_json",
            "missing": ["大模型返回结果无法解析"],
            "reason": "材料未入库，大模型核验结果不是有效 JSON。",
        }

    status = "passed" if parsed.get("status") == "passed" else "failed"
    evidence = parsed.get("evidence") if isinstance(parsed.get("evidence"), list) else []
    missing = parsed.get("missing") if isinstance(parsed.get("missing"), list) else []
    structured_facts = parsed.get("structured_facts") if isinstance(parsed.get("structured_facts"), dict) else {}
    try:
        confidence = float(parsed.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        **base_review,
        "status": status,
        "confidence": max(0.0, min(1.0, confidence)),
        "evidence": [str(item) for item in evidence],
        "missing": [str(item) for item in missing],
        "reason": str(parsed.get("reason") or ("核验通过" if status == "passed" else "材料不足，未通过核验")),
        "structured_facts": structured_facts,
    }


async def _persist_requirement_review(
    *,
    db: AsyncSession,
    material: Material,
    review: dict,
    current_user: User,
    entity_id: str,
    entity_type: str,
    policy_id: str,
) -> None:
    extracted_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    reviews = extracted_data.get("evidence_reviews")
    if not isinstance(reviews, list):
        reviews = []
    reviews = [
        item
        for item in reviews
        if not (
            isinstance(item, dict)
            and item.get("policy_id") == policy_id
            and item.get("condition_index") == review.get("condition_index")
        )
    ]
    reviews.append(review)
    extracted_data["evidence_reviews"] = reviews
    extracted_data["evidence_review_latest"] = review
    material.extracted_data = extracted_data
    flag_modified(material, "extracted_data")

    match_query = select(MatchResult).where(
        MatchResult.user_id == current_user.id,
        MatchResult.policy_id == policy_id,
        MatchResult.entity_type == entity_type,
    )
    if entity_id:
        match_query = match_query.where(MatchResult.entity_id == entity_id)
    match = (await db.execute(match_query.limit(1))).scalar_one_or_none()
    if not match:
        match = MatchResult(
            id=uuid4().hex,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            match_score=80.0,
            match_status="gap",
            estimated_amount=None,
            gap_list={
                "summary": "已上传并通过一项申报佐证材料核验",
                "reasons": ["材料核验通过，已沉淀为当前政策的佐证记录"],
                "gaps": [],
                "evidence": [],
            },
        )
        db.add(match)

    gap_list = match.gap_list if isinstance(match.gap_list, dict) else {}
    match_reviews = gap_list.get("evidence_reviews")
    if not isinstance(match_reviews, list):
        match_reviews = []
    match_reviews = [
        item
        for item in match_reviews
        if not (
            isinstance(item, dict)
            and item.get("condition_index") == review.get("condition_index")
        )
    ]
    match_reviews.append(review)
    gap_list["evidence_reviews"] = match_reviews
    gap_list["latest_evidence_review"] = review
    if review.get("status") == "passed":
        gap_list.setdefault("evidence", [])
        if isinstance(gap_list["evidence"], list):
            gap_list["evidence"].extend([str(item) for item in review.get("evidence", [])])
        gaps = gap_list.get("gaps")
        if isinstance(gaps, list) and review.get("requirement_text"):
            req = str(review.get("requirement_text"))
            gap_list["gaps"] = [
                gap
                for gap in gaps
                if not (
                    isinstance(gap, dict)
                    and req
                    and req in str(gap.get("required_value") or gap.get("gap_desc") or gap.get("dimension") or "")
                )
            ]
    match.gap_list = gap_list
    flag_modified(match, "gap_list")


@router.get("", response_model=ResponseModel[list[MaterialResponse]])
async def list_materials(
    entity_id: str | None = None,
    category: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(Material).where(Material.user_id == current_user.id)
    if entity_id:
        query = query.where(Material.entity_id == entity_id)
    if category:
        query = query.where(Material.category == category)
    result = await db.execute(query.order_by(Material.created_at.desc()))
    items = [MaterialResponse.model_validate(m) for m in result.scalars().all()]
    return ResponseModel(data=items)


async def _background_review_material(
    material_id: str,
    user_id: str,
    entity_id: str,
    entity_type: str,
    policy_id: str,
    requirement_text: str,
    condition_index: int | None,
) -> None:
    """Background task: run LLM review and update material record."""
    async with async_session() as db:
        try:
            result = await db.execute(select(Material).where(Material.id == material_id))
            material = result.scalar_one_or_none()
            if not material:
                return

            policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
            if not user:
                return

            review = await _llm_review_requirement_evidence(
                policy=policy,
                material=material,
                requirement_text=requirement_text,
                condition_index=condition_index,
            )

            passed = review.get("status") == "passed"
            material.review_status = "passed" if passed else "failed"
            material.review_detail = review

            if passed:
                await _persist_requirement_review(
                    db=db,
                    material=material,
                    review=review,
                    current_user=user,
                    entity_id=entity_id,
                    entity_type=entity_type,
                    policy_id=policy_id,
                )

            await db.commit()
        except Exception:
            async with async_session() as db2:
                try:
                    result = await db2.execute(select(Material).where(Material.id == material_id))
                    material = result.scalar_one_or_none()
                    if material:
                        material.review_status = "failed"
                        material.review_detail = {"error_type": "background_task_error", "reason": "后台核验任务异常"}
                        await db2.commit()
                except Exception:
                    pass


@router.post("/upload", response_model=ResponseModel[MaterialUploadResponse])
async def upload_material(
    file: UploadFile,
    background_tasks: BackgroundTasks,
    entity_id: str = "",
    entity_type: str = "enterprise",
    category: str = "other",
    policy_id: str = "",
    requirement_text: str = "",
    condition_index: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    file_id = uuid4().hex
    file_ext = os.path.splitext(file.filename or "file")[1]
    upload_dir = os.path.join(settings.UPLOAD_DIR, current_user.id)
    file_path = os.path.join(upload_dir, f"{file_id}{file_ext}")

    content = await file.read()
    ocr_content, extracted_data, material_type = await _extract_text_material(file.filename or "unknown", content)

    needs_review = bool(policy_id and requirement_text)
    if needs_review:
        policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
        if not policy:
            raise HTTPException(status_code=404, detail="政策不存在，无法核验材料")

    os.makedirs(upload_dir, exist_ok=True)
    with open(file_path, "wb") as f:
        f.write(content)

    material = Material(
        id=file_id,
        user_id=current_user.id,
        entity_id=entity_id,
        entity_type=entity_type,
        category=category,
        material_type=material_type,
        file_name=file.filename or "unknown",
        file_path=file_path,
        file_size=len(content),
        ocr_content=ocr_content,
        extracted_data=extracted_data,
        review_status="reviewing" if needs_review else None,
    )
    db.add(material)
    await db.commit()
    await db.refresh(material)

    if needs_review:
        background_tasks.add_task(
            _background_review_material,
            material_id=file_id,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
        )

    return ResponseModel(
        data=MaterialUploadResponse(
            id=file_id,
            file_name=material.file_name,
            category=category,
            status="active",
            review_status="reviewing" if needs_review else None,
            extracted_data=material.extracted_data,
        )
    )


@router.delete("/{material_id}", response_model=ResponseModel)
async def delete_material(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    file_path = material.file_path
    await db.delete(material)
    await db.commit()

    if file_path:
        upload_root = os.path.abspath(settings.UPLOAD_DIR)
        target_path = os.path.abspath(file_path)
        try:
            if os.path.commonpath([upload_root, target_path]) == upload_root and os.path.isfile(target_path):
                os.remove(target_path)
        except (OSError, ValueError):
            pass
    return ResponseModel(message="删除成功")


@router.get("/{material_id}", response_model=ResponseModel[MaterialResponse])
async def get_material(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    return ResponseModel(data=MaterialResponse.model_validate(material))


@router.get("/{material_id}/review-status", response_model=ResponseModel[MaterialReviewStatusResponse])
async def get_material_review_status(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    return ResponseModel(data=MaterialReviewStatusResponse(
        id=material.id,
        review_status=material.review_status or "none",
        review_detail=material.review_detail,
        file_name=material.file_name,
    ))


@router.post("/{material_id}/re-review", response_model=ResponseModel[MaterialUploadResponse])
async def re_review_material(
    material_id: str,
    background_tasks: BackgroundTasks,
    policy_id: str = "",
    requirement_text: str = "",
    condition_index: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")

    if not policy_id or not requirement_text:
        raise HTTPException(status_code=400, detail="重新核验需要提供 policy_id 和 requirement_text")

    material.review_status = "reviewing"
    material.review_detail = None
    await db.commit()

    background_tasks.add_task(
        _background_review_material,
        material_id=material_id,
        user_id=current_user.id,
        entity_id=material.entity_id,
        entity_type=material.entity_type,
        policy_id=policy_id,
        requirement_text=requirement_text,
        condition_index=condition_index,
    )

    return ResponseModel(
        data=MaterialUploadResponse(
            id=material.id,
            file_name=material.file_name,
            category=material.category,
            status=material.status,
            review_status="reviewing",
            extracted_data=material.extracted_data,
        )
    )


@router.post("/{material_id}/pre-review", response_model=ResponseModel)
async def pre_review_material(
    material_id: str,
    review_type: str = "ai",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    if review_type == "expert":
        # TODO: submit to expert review queue
        return ResponseModel(data={"status": "submitted_to_expert", "estimated_days": 3})
    # TODO: invoke MaterialFactoryAgent for AI pre-review
    return ResponseModel(data={"status": "ai_review_pending", "review_type": review_type})
