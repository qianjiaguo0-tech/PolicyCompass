import asyncio
import json
import re
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.enterprise import Enterprise
from app.models.material import Material
from app.models.match_result import MatchResult
from app.models.policy import Policy
from app.models.user import User
from app.schemas.common import ResponseModel
from app.schemas.matching import (
    GapAnalysisResponse,
    GrowthPathResponse,
    MatchCalculateRequest,
    MatchResultResponse,
    RagMatchRequest,
    RagMatchResponse,
    RagPolicyItem,
)
from app.services.matching_analysis import (
    MatchingAnalysisError,
    build_gap_analysis,
    build_growth_path,
)

router = APIRouter()


DOMAIN_KEYWORDS = {
    "人工智能": ["人工智能", "智能", "AI", "大模型", "算法", "算力", "自动驾驶", "智能网联", "机器人"],
    "科技": ["科技", "研发", "创新", "技术", "成果转化", "高新技术"],
    "工业": ["工业", "制造", "技改", "智能制造", "装备", "汽车"],
    "人才": ["人才", "博士", "工程师", "团队"],
    "金融": ["金融", "融资", "贷款", "基金", "贴息"],
}

SEMANTIC_CONCEPTS = {
    "智能网联汽车": [
        "智能网联汽车",
        "智能网联车辆",
        "自动驾驶车辆",
        "高阶辅助驾驶",
        "高阶智驾",
        "L3",
        "L4",
        "车路云",
    ],
    "高速道路测试": [
        "高速公路测试",
        "高速道路测试",
        "开放道路测试",
        "道路测试",
        "高速场景测试",
        "高阶辅助驾驶验证",
    ],
    "前置测试验证": [
        "封闭场地测试",
        "城市道路前置测试",
        "仿真模拟",
        "前置验证",
        "测试方案评审",
        "第三方评审",
        "测试验证成果",
    ],
    "安全里程": [
        "累计安全测试里程",
        "安全里程",
        "测试里程",
        "单车最低安全测试里程",
        "安全测试公里数",
    ],
    "驾驶员培训": [
        "驾驶员培训",
        "高速专项培训",
        "紧急接管培训",
        "实操培训",
        "培训时长",
    ],
    "数据安全合规": [
        "数据合规",
        "数据分类分级",
        "境内存储",
        "数据安全评估",
        "网络安全",
        "网络防护",
        "生命周期网络防护",
    ],
}

L3_REQUIRED_CHECKS = [
    ("累计安全测试里程", "累计安全测试里程不低于2000公里", ["累计安全测试里程", "2600", "2000公里"]),
    ("单车安全测试里程", "单车安全测试里程不低于200公里", ["单车最低安全测试里程", "单车", "320", "200公里"]),
    ("封闭场地测试", "完成封闭场地前置测试", ["封闭场地测试", "封闭场地"]),
    ("城市道路前置测试", "完成城市道路前置测试", ["城市道路前置测试", "城市道路"]),
    ("仿真模拟测试", "完成仿真模拟测试", ["仿真模拟测试", "仿真模拟"]),
    ("驾驶员培训", "完成高速专项驾驶员培训", ["高速专项驾驶员培训", "培训"]),
    ("网络安全制度", "建立网络安全管理制度", ["网络安全制度", "网络防护"]),
    ("数据合规措施", "建立数据分类分级与境内存储措施", ["数据合规", "境内存储", "数据分类分级"]),
]


def _json_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def _entity_text(enterprise: Enterprise | None, materials: list[Material]) -> str:
    parts: list[str] = []
    if enterprise:
        parts.extend(
            [
                enterprise.name or "",
                enterprise.credit_code or "",
                _json_text(enterprise.basic_info),
                _json_text(enterprise.operation_data),
                _json_text(enterprise.certifications),
                _json_text(enterprise.intellectual_property),
                _json_text(enterprise.ai_compliance),
                _json_text(enterprise.general_compliance),
                _json_text(enterprise.opc_info),
                _json_text(enterprise.implicit_tags),
            ]
        )
    for material in materials:
        parts.extend(
            [
                material.file_name or "",
                material.category or "",
                material.material_type or "",
                material.ocr_content or "",
                _json_text(material.extracted_data),
            ]
        )
    return "\n".join([p for p in parts if p])


def _policy_text(policy: Policy) -> str:
    return "\n".join(
        [
            policy.title or "",
            policy.issuing_authority or "",
            policy.level or "",
            policy.policy_type or "",
            policy.support_domain or "",
            policy.applicable_target or "",
            policy.department_category or "",
            policy.region or "",
            policy.interpretation or "",
            policy.original_text or "",
            _json_text(policy.classification),
            _json_text(policy.support_details),
            _json_text(policy.application_info),
            _json_text(policy.conditions),
            _json_text(policy.prerequisites),
            _json_text(policy.materials_required),
        ]
    )


def _contains_any(text: str, terms: list[str]) -> bool:
    lower = text.lower()
    return any(term.lower() in lower for term in terms)


def _semantic_concepts(text: str) -> set[str]:
    found: set[str] = set()
    lower = text.lower()
    for concept, terms in SEMANTIC_CONCEPTS.items():
        if concept.lower() in lower or any(term.lower() in lower for term in terms):
            found.add(concept)
    return found


def _flatten_extracted_materials(materials: list[Material]) -> str:
    chunks: list[str] = []
    for material in materials:
        if isinstance(material.extracted_data, dict):
            for key in ["normalized_terms", "industries", "technologies", "achievements", "qualifications", "compliance"]:
                value = material.extracted_data.get(key)
                if isinstance(value, list):
                    chunks.extend([str(v) for v in value])
                elif value:
                    chunks.append(str(value))
            metrics = material.extracted_data.get("metrics")
            if isinstance(metrics, dict):
                chunks.extend([f"{k}:{v}" for k, v in metrics.items()])
    return "\n".join(chunks)


def _parse_first_number(text: str, near_terms: list[str]) -> float | None:
    for term in near_terms:
        idx = text.find(term)
        if idx < 0:
            continue
        snippet = text[idx: idx + 80]
        match = re.search(r"(\d+(?:\.\d+)?)", snippet)
        if match:
            return float(match.group(1))
    return None


async def _llm_judge_policy(policy: Policy, entity_text: str, base_result: dict) -> dict | None:
    if not settings.QWEN_API_KEY:
        return None

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=8.0)
    prompt = f"""
请判断企业资料与政策是否适配。你只做辅助语义判断，硬性数值条件仍以系统规则为准。
只输出严格 JSON：
{{
  "score_adjustment": -20到20的数字,
  "semantic_reasons": ["原因1"],
  "semantic_gaps": [
    {{"dimension":"缺口维度","gap_desc":"缺口说明","suggestion":"补充建议"}}
  ],
  "confidence": 0到1
}}

政策标题：{policy.title}
政策方向：{policy.support_domain or ""} / {policy.policy_type or ""}
政策正文摘要：
{_policy_text(policy)[:4000]}

企业资料：
{entity_text[:5000]}

系统基础判断：
{json.dumps(base_result.get("gap_list", {}), ensure_ascii=False)[:2000]}
"""

    def _call() -> dict | None:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策匹配审查助手，只输出 JSON。"},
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
        return await asyncio.to_thread(_call)
    except Exception:
        return None


def _estimate_amount_wan(policy: Policy) -> float | None:
    details = policy.support_details if isinstance(policy.support_details, dict) else {}
    candidates = [
        details.get("max_amount"),
        details.get("amount"),
        details.get("cap"),
    ]
    for value in candidates:
        if value is None:
            continue
        if isinstance(value, (int, float)):
            return round(float(value) / 10000 if value > 10000 else float(value), 2)
        text = str(value).replace(",", "")
        nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
        if not nums:
            continue
        amount = max(nums)
        if "亿" in text:
            amount *= 10000
        elif "元" in text and "万" not in text:
            amount /= 10000
        return round(amount, 2)
    return None


def _calculate_policy_match(policy: Policy, entity_text: str, entity_type: str) -> dict:
    p_text = _policy_text(policy)
    combined_policy = p_text.lower()
    combined_entity = entity_text.lower()
    score = 20.0
    reasons: list[str] = []
    gaps: list[dict] = []
    evidence: list[str] = []

    if entity_type == "enterprise" and _contains_any(p_text, ["企业", "单位", "测试主体"]):
        score += 15
        reasons.append("适用对象与企业主体一致")

    if policy.region and policy.region in entity_text:
        score += 10
        reasons.append(f"企业资料与政策地区“{policy.region}”一致")

    entity_concepts = _semantic_concepts(entity_text)
    policy_concepts = _semantic_concepts(p_text)
    concept_overlap = sorted(entity_concepts & policy_concepts)
    if concept_overlap:
        score += min(25, 8 + len(concept_overlap) * 5)
        reasons.append(f"语义概念匹配：{'、'.join(concept_overlap[:5])}")

    domain_terms = DOMAIN_KEYWORDS.get(policy.support_domain or "", [])
    if not domain_terms:
        for terms in DOMAIN_KEYWORDS.values():
            if _contains_any(p_text, terms):
                domain_terms = terms
                break
    matched_domain_terms = [term for term in domain_terms if term.lower() in combined_entity]
    if matched_domain_terms:
        score += min(25, 8 + len(matched_domain_terms) * 4)
        reasons.append(f"资料命中政策方向：{'、'.join(matched_domain_terms[:5])}")

    policy_terms = [
        "L3",
        "自动驾驶",
        "智能网联",
        "高速",
        "测试",
        "测试车辆",
        "安全测试里程",
        "封闭场地",
        "城市道路",
        "仿真模拟",
        "驾驶员培训",
        "网络安全",
        "数据合规",
        "数据分类分级",
        "境内存储",
    ]
    overlap = [term for term in policy_terms if term.lower() in combined_policy and term.lower() in combined_entity]
    if overlap:
        score += min(25, len(overlap) * 3)
        reasons.append(f"项目成果与政策关键词重合：{'、'.join(overlap[:6])}")

    if _contains_any(p_text, ["L3", "自动驾驶", "智能网联", "高速公路测试"]):
        passed = 0
        total = len(L3_REQUIRED_CHECKS)
        cumulative = _parse_first_number(entity_text, ["累计安全测试里程"])
        single = _parse_first_number(entity_text, ["单车最低安全测试里程", "单车安全测试里程"])
        for key, requirement, terms in L3_REQUIRED_CHECKS:
            ok = _contains_any(entity_text, terms)
            if key == "累计安全测试里程" and cumulative is not None:
                ok = cumulative >= 2000
            if key == "单车安全测试里程" and single is not None:
                ok = single >= 200
            if ok:
                passed += 1
                evidence.append(f"{key}：已满足")
            else:
                gaps.append(
                    {
                        "dimension": key,
                        "required_value": requirement,
                        "current_value": "未在已上传资料中识别到",
                        "gap_desc": f"需补充{requirement}的正式证明材料",
                        "suggestion": "上传第三方评审报告、测试记录、培训证明或制度文件",
                    }
                )
        score += (passed / total) * 20
        if passed:
            reasons.append(f"L3高速测试前置项已识别 {passed}/{total} 项")

    if not reasons:
        reasons.append("已完成基础政策文本与企业资料比对，建议继续补充项目成果材料")

    score = max(0.0, min(100.0, round(score, 1)))
    if score >= 80:
        status = "matched"
    elif score >= 50:
        status = "gap"
    else:
        status = "not_matched"

    return {
        "score": score,
        "status": status,
        "estimated_amount": _estimate_amount_wan(policy),
        "gap_list": {
            "summary": "；".join(reasons[:3]),
            "reasons": reasons,
            "gaps": gaps,
            "evidence": evidence,
        },
    }


@router.post("/calculate", response_model=ResponseModel)
async def calculate_match(
    body: MatchCalculateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if body.entity_type != "enterprise":
        raise HTTPException(status_code=400, detail="当前MVP仅支持企业画像匹配")

    enterprise = (
        await db.execute(
            select(Enterprise).where(Enterprise.id == body.entity_id, Enterprise.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not enterprise:
        raise HTTPException(status_code=404, detail="企业画像不存在")

    materials = (
        await db.execute(
            select(Material).where(Material.user_id == current_user.id, Material.entity_id == body.entity_id)
        )
    ).scalars().all()
    corpus = "\n".join([_entity_text(enterprise, materials), _flatten_extracted_materials(materials)])
    if not corpus.strip():
        raise HTTPException(status_code=400, detail="企业画像和素材为空，无法计算匹配")

    policy_query = select(Policy).where(Policy.status == "active")
    if body.policy_ids:
        policy_query = policy_query.where(Policy.id.in_(body.policy_ids))
    policies = (await db.execute(policy_query)).scalars().all()

    created = 0
    updated = 0
    # Keep the policy square fast and deterministic. LLM-based deep review
    # should be exposed through a separate single-policy action, not the
    # default batch calculation path.
    use_llm_judge = False
    for policy in policies:
        result = _calculate_policy_match(policy, corpus, body.entity_type)
        if use_llm_judge:
            judge = await _llm_judge_policy(policy, corpus, result)
            if judge:
                adjustment = judge.get("score_adjustment")
                if isinstance(adjustment, (int, float)):
                    result["score"] = max(0.0, min(100.0, round(float(result["score"]) + float(adjustment), 1)))
                if isinstance(judge.get("semantic_reasons"), list):
                    result["gap_list"].setdefault("reasons", []).extend([str(x) for x in judge["semantic_reasons"]])
                    result["gap_list"]["summary"] = "；".join(result["gap_list"]["reasons"][:3])
                if isinstance(judge.get("semantic_gaps"), list) and judge["semantic_gaps"]:
                    result["gap_list"].setdefault("gaps", []).extend(judge["semantic_gaps"])
                result["gap_list"]["llm_judge"] = {
                    "enabled": True,
                    "confidence": judge.get("confidence"),
                    "model": settings.QWEN_MODEL,
                }
                if result["score"] >= 80:
                    result["status"] = "matched"
                elif result["score"] >= 50:
                    result["status"] = "gap"
                else:
                    result["status"] = "not_matched"
        existing = (
            await db.execute(
                select(MatchResult).where(
                    MatchResult.user_id == current_user.id,
                    MatchResult.entity_id == body.entity_id,
                    MatchResult.policy_id == policy.id,
                )
            )
        ).scalar_one_or_none()
        if existing:
            old_gap_list = existing.gap_list if isinstance(existing.gap_list, dict) else {}
            old_reviews = old_gap_list.get("evidence_reviews")
            old_latest_review = old_gap_list.get("latest_evidence_review")
            if isinstance(old_reviews, list) and old_reviews:
                result["gap_list"]["evidence_reviews"] = old_reviews
            if isinstance(old_latest_review, dict):
                result["gap_list"]["latest_evidence_review"] = old_latest_review
            existing.match_score = result["score"]
            existing.match_status = result["status"]
            existing.estimated_amount = result["estimated_amount"]
            existing.gap_list = result["gap_list"]
            existing.calculated_at = datetime.utcnow()
            updated += 1
        else:
            db.add(
                MatchResult(
                    id=uuid4().hex,
                    user_id=current_user.id,
                    entity_id=body.entity_id,
                    entity_type=body.entity_type,
                    policy_id=policy.id,
                    match_score=result["score"],
                    match_status=result["status"],
                    estimated_amount=result["estimated_amount"],
                    gap_list=result["gap_list"],
                )
            )
            created += 1

    await db.commit()
    return ResponseModel(
        data={"created": created, "updated": updated, "total": len(policies)},
        message="匹配计算完成",
    )


@router.get("/result/{entity_id}", response_model=ResponseModel[list[MatchResultResponse]])
async def get_match_results(
    entity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(MatchResult)
        .where(MatchResult.entity_id == entity_id, MatchResult.user_id == current_user.id)
        .order_by(MatchResult.match_score.desc())
    )
    items = [MatchResultResponse.model_validate(r) for r in result.scalars().all()]
    return ResponseModel(data=items)


@router.get("/gaps/{entity_id}/{policy_id}", response_model=ResponseModel[GapAnalysisResponse])
async def get_gap_analysis(
    entity_id: str,
    policy_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        data = await build_gap_analysis(
            db,
            current_user=current_user,
            entity_id=entity_id,
            policy_id=policy_id,
        )
    except MatchingAnalysisError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ResponseModel(data=GapAnalysisResponse.model_validate(data))


@router.get("/growth-path/{entity_id}", response_model=ResponseModel[GrowthPathResponse])
async def get_growth_path(
    entity_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        data = await build_growth_path(db, current_user=current_user, entity_id=entity_id)
    except MatchingAnalysisError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ResponseModel(data=GrowthPathResponse.model_validate(data))


@router.post("/rag-match", response_model=ResponseModel[RagMatchResponse])
async def rag_match_policies(
    body: RagMatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """RAG-style policy matching: pre-filter with rules, then LLM ranks top candidates."""
    if not settings.QWEN_API_KEY:
        raise HTTPException(status_code=500, detail="大模型 API 未配置")

    policies = (await db.execute(select(Policy).where(Policy.status == "active"))).scalars().all()
    if not policies:
        return ResponseModel(data=RagMatchResponse(policies=[], summary="暂无活跃政策"))

    # Pre-filter: score all policies with rules, keep top 15 for LLM
    all_candidates = [(p, _calculate_policy_match(p, body.description, body.entity_type)) for p in policies]
    all_candidates.sort(key=lambda x: x[1]["score"], reverse=True)
    top_candidates = all_candidates[:15]

    # Build compact cards (no original text, to keep prompt small)
    policy_cards: list[str] = []
    for p, result in top_candidates:
        cards = [
            f"[ID:{p.id}] {p.title}",
            f"  发文: {p.issuing_authority or '-'} | 类型: {p.policy_type or '-'} | 地区: {p.region or '-'}",
            f"  领域: {p.support_domain or '-'} | 对象: {p.applicable_target or '-'}",
            f"  规则初筛分: {result['score']:.0f}",
        ]
        if p.interpretation:
            cards.append(f"  解读: {p.interpretation[:150]}")
        policy_cards.append("\n".join(cards))

    all_policies_text = "\n\n".join(policy_cards)
    top_k = min(body.top_k, len(top_candidates), 10)

    prompt = f"""你是政策匹配专家。根据企业情况描述，从以下政策库中找出最匹配的 {top_k} 条政策，并解释原因。

企业情况：
{body.description}

政策库（从 {len(policies)} 条中初筛 {len(top_candidates)} 条）：
{all_policies_text}

请严格输出 JSON，不要 Markdown：
{{
  "summary": "对企业情况的整体分析（100字以内）",
  "policies": [
    {{
      "policy_id": "政策ID",
      "match_score": 0-100的匹配度分数,
      "match_reason": "为什么匹配（50字以内）",
      "key_evidence": ["企业情况中的关键证据1", "证据2"],
      "gaps": ["缺失的条件或材料"],
      "suggested_actions": ["建议采取的行动"],
      "estimated_amount": "预计可获得金额（如无法判断填'以政策原文为准'）"
    }}
  ]
}}

排序规则：
- 匹配度 = 资格匹配(40%) + 材料完整度(25%) + 申报成功率(20%) + 预计收益(15%)
- 企业情况中明确提到的资质/条件，匹配度加分
- 企业情况中明确缺失的条件，作为 gaps 列出
- 只输出真正相关的政策，不相关的不要列"""

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=180.0)

    def _call() -> dict:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策匹配专家。只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content or "{}"
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
        return json.loads(raw) if raw.startswith("{") else {}

    try:
        result = await asyncio.to_thread(_call)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"大模型 RAG 匹配失败: {exc}") from exc

    policies_data = result.get("policies") if isinstance(result.get("policies"), list) else []
    items: list[RagPolicyItem] = []
    for item in policies_data:
        if not isinstance(item, dict):
            continue
        pid = item.get("policy_id", "")
        matched_policy = next((p for p in policies if p.id == pid), None)
        items.append(RagPolicyItem(
            policy_id=pid,
            title=matched_policy.title if matched_policy else item.get("title", "未知"),
            agency=matched_policy.issuing_authority if matched_policy else "-",
            policy_type=matched_policy.policy_type if matched_policy else "-",
            region=matched_policy.region if matched_policy else "-",
            match_score=min(100.0, max(0.0, float(item.get("match_score", 0)))),
            match_reason=str(item.get("match_reason", "")),
            key_evidence=[str(e) for e in item.get("key_evidence", [])] if isinstance(item.get("key_evidence"), list) else [],
            gaps=[str(g) for g in item.get("gaps", [])] if isinstance(item.get("gaps"), list) else [],
            suggested_actions=[str(a) for a in item.get("suggested_actions", [])] if isinstance(item.get("suggested_actions"), list) else [],
            estimated_amount=str(item.get("estimated_amount", "以政策原文为准")),
        ))

    return ResponseModel(data=RagMatchResponse(
        policies=items,
        summary=str(result.get("summary", "")),
    ))
