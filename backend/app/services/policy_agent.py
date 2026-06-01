from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from typing import Any
from uuid import uuid4

from openai import OpenAI
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.chat import ChatMessage, ChatSession
from app.models.enterprise import Enterprise
from app.models.knowledge_graph import GraphEdge, GraphNode
from app.models.material import Material
from app.models.match_result import MatchResult
from app.models.policy import Policy
from app.models.user import User
from app.services.matching_analysis import MatchingAnalysisError, build_gap_analysis, build_growth_path


RELATION_LABELS = {
    "prerequisite": "前置条件",
    "complement": "互补政策",
    "upgrade": "升级路径",
    "requires_qualification": "资质要求",
    "provides_subsidy": "资金支持",
    "has_condition": "申报条件",
    "requires_material": "申报材料",
    "issued_by": "发布机构",
    "applicable_to_industry": "适用行业",
    "applies_to_region": "适用地区",
    "targets_enterprise_type": "企业类型",
    "requires_certification": "证书要求",
    "provides_service": "服务事项",
}

INTENT_META = {
    "policy_recommendation": {
        "label": "政策推荐",
        "description": "判断当前最值得优先申报的政策",
    },
    "material_gap": {
        "label": "材料缺口诊断",
        "description": "找出缺哪些材料、先补什么",
    },
    "application_plan": {
        "label": "申报路径规划",
        "description": "把政策机会拆成可执行推进步骤",
    },
    "graph_relation": {
        "label": "知识图谱关系分析",
        "description": "解释政策之间的前置、互补和升级关系",
    },
    "small_talk": {
        "label": "日常对话",
        "description": "普通问候或能力说明，不触发政策数据查询",
    },
    "clarification": {
        "label": "澄清问题",
        "description": "问题不够明确，先引导用户选择任务",
    },
}

AVAILABLE_AGENT_TOOLS = {
    "enterprise_profile": "读取当前用户企业画像、完整度和画像要点",
    "material_inventory": "读取已上传材料、材料类型和可复用佐证",
    "policy_match_results": "读取政策匹配结果、分数、缺口、候选政策",
    "gap_analysis": "读取首推政策的结构化缺口、缺失材料、可用证据和下一步动作",
    "growth_path": "基于匹配结果和企业材料生成阶段化成长路径",
    "knowledge_graph": "读取候选政策在知识图谱中的关系",
}


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _compact_json_text(value: Any, max_len: int = 120) -> str:
    text = _as_text(value)
    if len(text) <= max_len:
        return text
    return f"{text[: max_len - 1]}…"


def _collect_strings(value: Any, limit: int = 12) -> list[str]:
    items: list[str] = []

    def visit(obj: Any) -> None:
        if len(items) >= limit:
            return
        if obj is None:
            return
        if isinstance(obj, str):
            text = obj.strip()
            if text and text not in items:
                items.append(text)
            return
        if isinstance(obj, (int, float)):
            return
        if isinstance(obj, list):
            for entry in obj:
                visit(entry)
            return
        if isinstance(obj, dict):
            for key in (
                "name",
                "title",
                "label",
                "item",
                "material",
                "material_name",
                "requirement",
                "description",
                "suggestion",
                "gap_desc",
                "required_value",
            ):
                if key in obj:
                    visit(obj[key])
            for entry in obj.values():
                visit(entry)

    visit(value)
    return items[:limit]


def _unique(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _policy_required_materials(policy: Policy) -> list[str]:
    required = policy.materials_required if isinstance(policy.materials_required, dict) else {}
    candidates: list[str] = []
    for key in ("items", "required", "materials", "templates", "checklist", "requirements"):
        candidates.extend(_collect_strings(required.get(key), limit=10))
    if not candidates:
        candidates.extend(_collect_strings(required, limit=8))
    return _unique(candidates)[:8]


def _policy_conditions(policy: Policy) -> list[str]:
    conditions = policy.conditions if isinstance(policy.conditions, dict) else {}
    candidates: list[str] = []
    for key in ("required", "hard_requirements", "must", "conditions", "items"):
        candidates.extend(_collect_strings(conditions.get(key), limit=8))
    if not candidates:
        candidates.extend(_collect_strings(conditions, limit=6))
    return _unique(candidates)[:6]


def _extract_gap_items(gap_list: Any) -> list[dict[str, str]]:
    if not isinstance(gap_list, dict):
        return []

    gaps = gap_list.get("gaps")
    if not isinstance(gaps, list):
        return []

    result: list[dict[str, str]] = []
    for item in gaps:
        if not isinstance(item, dict):
            continue
        dimension = _as_text(item.get("dimension") or item.get("name") or item.get("title"))
        required = _as_text(item.get("required_value") or item.get("requirement"))
        current = _as_text(item.get("current_value"))
        gap_desc = _as_text(item.get("gap_desc") or item.get("description") or required)
        suggestion = _as_text(item.get("suggestion") or item.get("action"))
        text = gap_desc or required or dimension
        if not text:
            continue
        result.append(
            {
                "dimension": dimension or "待补充项",
                "required": required,
                "current": current or "未在已上传资料中识别到",
                "gap_desc": text,
                "suggestion": suggestion or "上传对应证明材料后重新计算匹配度",
            }
        )
    return result[:10]


def _extract_gap_texts(gap_list: Any) -> list[str]:
    if not isinstance(gap_list, dict):
        return []
    candidates: list[str] = []
    for key in (
        "missing_materials",
        "missingMaterials",
        "missing_requirements",
        "missingRequirements",
        "missing_achievements",
        "gaps",
        "blockers",
    ):
        candidates.extend(_collect_strings(gap_list.get(key), limit=8))
    return _unique(candidates)[:8]


def _extract_reasons(gap_list: Any) -> list[str]:
    if not isinstance(gap_list, dict):
        return []
    reasons = _collect_strings(gap_list.get("reasons"), limit=4)
    summary = _as_text(gap_list.get("summary"))
    if summary:
        reasons.insert(0, summary)
    return _unique(reasons)[:4]


def _material_names(materials: list[Material]) -> list[str]:
    names = []
    for material in materials:
        label = material.material_type or material.category or material.file_name
        names.append(_as_text(label))
    return _unique(names)


def _material_evidence(materials: list[Material]) -> list[str]:
    evidence: list[str] = []
    for material in materials:
        evidence.extend(
            [
                _as_text(material.material_type),
                _as_text(material.category),
                _as_text(material.file_name),
            ]
        )
        data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        for key in ("normalized_terms", "achievements", "qualifications", "compliance", "technologies"):
            evidence.extend(_collect_strings(data.get(key), limit=6))
    return _unique(evidence)[:12]


def _score_text(score: float | None) -> str:
    if score is None:
        return "待计算"
    return f"{round(float(score), 1)} 分"


def _safe_json_loads(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    if not text.startswith("{"):
        match = re.search(r"\{.*\}", text, flags=re.S)
        text = match.group(0) if match else "{}"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def _qwen_json(messages: list[dict[str, str]], *, temperature: float = 0.1, timeout: float = 45.0) -> dict:
    client = OpenAI(
        api_key=settings.QWEN_API_KEY,
        base_url=settings.QWEN_BASE_URL,
        timeout=timeout,
        max_retries=1,
    )

    def _call() -> dict:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=messages,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        raw = resp.choices[0].message.content or "{}"
        return _safe_json_loads(raw)

    return await asyncio.to_thread(_call)


def _normalize_agent_plan(plan: dict, previous_intent: str | None) -> dict:
    allowed_intents = set(INTENT_META)
    intent_code = _as_text(plan.get("intent_code") or plan.get("intent") or previous_intent)
    if intent_code not in allowed_intents:
        intent_code = "clarification"

    requested_tools = plan.get("tools") or plan.get("tool_plan") or []
    tool_plan: list[dict[str, str]] = []
    if isinstance(requested_tools, list):
        for item in requested_tools:
            if isinstance(item, str):
                tool_name = item
                reason = AVAILABLE_AGENT_TOOLS.get(tool_name, "按用户问题读取相关数据")
            elif isinstance(item, dict):
                tool_name = _as_text(item.get("tool") or item.get("name"))
                reason = _as_text(item.get("reason")) or AVAILABLE_AGENT_TOOLS.get(tool_name, "按用户问题读取相关数据")
            else:
                continue
            if tool_name in AVAILABLE_AGENT_TOOLS and tool_name not in [x["tool"] for x in tool_plan]:
                tool_plan.append({"tool": tool_name, "reason": reason})

    if intent_code in ("small_talk", "clarification"):
        tool_plan = []
    elif not tool_plan:
        tool_plan = [
            {"tool": "enterprise_profile", "reason": "判断申报主体基础情况"},
            {"tool": "material_inventory", "reason": "判断材料和佐证是否充足"},
            {"tool": "policy_match_results", "reason": "读取可申报政策和匹配分数"},
        ]
        if intent_code == "material_gap":
            tool_plan.append({"tool": "gap_analysis", "reason": "读取首推政策的结构化缺口和补齐动作"})
        if intent_code == "application_plan":
            tool_plan.append({"tool": "growth_path", "reason": "生成从补条件到提交申报的阶段路径"})
        if intent_code == "graph_relation":
            tool_plan.append({"tool": "knowledge_graph", "reason": "解释政策之间的关系"})

    confidence = plan.get("confidence", 0.75)
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.75

    direct_answer = _as_text(plan.get("direct_answer"))
    matched_keywords = plan.get("matched_keywords")
    if not isinstance(matched_keywords, list):
        matched_keywords = []

    meta = INTENT_META[intent_code]
    return {
        "intent": {
            "code": intent_code,
            "label": _as_text(plan.get("intent_label")) or meta["label"],
            "description": _as_text(plan.get("intent_description")) or meta["description"],
            "confidence": round(max(0.0, min(1.0, confidence)), 2),
            "matched_keywords": [str(item) for item in matched_keywords[:6]],
        },
        "tool_plan": tool_plan,
        "direct_answer": direct_answer,
        "agent_goal": _as_text(plan.get("agent_goal")) or meta["description"],
    }


async def _llm_plan(message: str, previous_intent: str | None, session_context: dict | None) -> dict:
    prompt = {
        "user_message": message,
        "previous_intent": previous_intent,
        "session_context": session_context or {},
        "available_intents": {
            code: {"label": meta["label"], "description": meta["description"]}
            for code, meta in INTENT_META.items()
        },
        "available_tools": AVAILABLE_AGENT_TOOLS,
        "rules": [
            "你好、在吗、谢谢、你是谁、你能做什么这类普通对话必须归为 small_talk，不要调用工具。",
            "用户问题含糊但不是申报任务时归为 clarification，不要调用工具。",
            "只有明确涉及政策推荐、材料缺口、申报路径、知识图谱关系时才选择工具。",
            "tools 只能从 available_tools 中选择，不能编造工具名。",
        ],
        "output_schema": {
            "intent_code": "policy_recommendation|material_gap|application_plan|graph_relation|small_talk|clarification",
            "intent_label": "中文意图名",
            "confidence": 0.0,
            "matched_keywords": ["命中的关键词"],
            "agent_goal": "这轮要解决什么问题",
            "tools": [{"tool": "enterprise_profile", "reason": "为什么需要这个工具"}],
            "direct_answer": "small_talk 或 clarification 时直接给用户的简短回答，其他意图留空",
        },
    }
    plan = await _qwen_json(
        [
            {
                "role": "system",
                "content": "你是政策申报智能体的规划器。你只输出严格 JSON，不要 Markdown。",
            },
            {
                "role": "user",
                "content": json.dumps(prompt, ensure_ascii=False),
            },
        ],
        temperature=0.05,
        timeout=30.0,
    )
    return _normalize_agent_plan(plan, previous_intent)


async def _get_or_create_session(
    db: AsyncSession,
    *,
    current_user: User,
    session_id: str | None,
    message: str,
    context: dict | None,
) -> ChatSession:
    session = None
    if session_id:
        result = await db.execute(
            select(ChatSession).where(ChatSession.id == session_id, ChatSession.user_id == current_user.id)
        )
        session = result.scalar_one_or_none()
    if session:
        if context:
            session.context = {**(session.context or {}), **context}
        return session

    title = message.strip()[:40] or "申报智能体"
    session = ChatSession(id=uuid4().hex, user_id=current_user.id, title=title, context=context or {})
    db.add(session)
    await db.flush()
    return session


async def _load_enterprise_context(db: AsyncSession, current_user: User) -> tuple[Enterprise | None, list[Material]]:
    enterprise = (
        await db.execute(select(Enterprise).where(Enterprise.user_id == current_user.id))
    ).scalar_one_or_none()
    if not enterprise:
        return None, []

    materials = (
        await db.execute(
            select(Material)
            .where(Material.user_id == current_user.id, Material.entity_id == enterprise.id)
            .order_by(desc(Material.created_at))
        )
    ).scalars().all()
    return enterprise, list(materials)


async def _load_recommendations(
    db: AsyncSession,
    *,
    current_user: User,
    enterprise: Enterprise,
    materials: list[Material],
) -> list[dict]:
    rows = (
        await db.execute(
            select(MatchResult, Policy)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(MatchResult.user_id == current_user.id, MatchResult.entity_id == enterprise.id)
            .order_by(desc(MatchResult.match_score), desc(MatchResult.calculated_at))
            .limit(8)
        )
    ).all()

    recommendations: list[dict] = []
    if rows:
        for match, policy in rows:
            recommendations.append(_build_recommendation(policy, match, materials))
        return recommendations

    policies = (
        await db.execute(
            select(Policy)
            .where(Policy.status == "active")
            .order_by(desc(Policy.publish_date), desc(Policy.created_at))
            .limit(8)
        )
    ).scalars().all()
    for policy in policies:
        recommendations.append(_build_recommendation(policy, None, materials))
    return recommendations


def _build_recommendation(policy: Policy, match: MatchResult | None, materials: list[Material]) -> dict:
    material_names = _material_names(materials)
    required_materials = _policy_required_materials(policy)
    policy_conditions = _policy_conditions(policy)
    gap_items = _extract_gap_items(match.gap_list if match else None)
    gap_texts = _extract_gap_texts(match.gap_list if match else None)
    missing_materials = gap_texts or [
        item for item in required_materials if not any(item in name or name in item for name in material_names)
    ]

    score = round(float(match.match_score), 1) if match else None
    status = match.match_status if match else "not_calculated"
    estimated_amount = match.estimated_amount if match else None
    reasons = _extract_reasons(match.gap_list if match else None)
    if not reasons:
        reasons = [
            "政策已纳入候选，但还没有正式匹配分数。",
            "建议先运行匹配计算，再做申报决策。",
        ] if match is None else ["该政策与当前企业画像存在可申报相关性。"]

    next_actions = []
    if missing_materials:
        next_actions.append("先补齐缺失材料或上传可证明材料。")
    if score is None:
        next_actions.append("运行政策匹配，生成正式匹配分数。")
    elif score >= 80:
        next_actions.append("进入申报中心生成材料包并做预审。")
    elif score >= 50:
        next_actions.append("处理缺口后重新计算匹配度。")
    else:
        next_actions.append("暂不建议直接申报，先完善画像和成果佐证。")

    return {
        "policy_id": policy.id,
        "title": policy.title,
        "agency": policy.issuing_authority,
        "region": policy.region,
        "policy_type": policy.policy_type,
        "support_domain": policy.support_domain,
        "score": score,
        "status": status,
        "estimated_amount": estimated_amount,
        "estimated_amount_text": _compact_json_text(policy.support_details),
        "reasons": reasons[:4],
        "gap_items": gap_items,
        "missing_materials": _unique(missing_materials)[:8],
        "required_materials": required_materials[:8],
        "conditions": policy_conditions[:6],
        "next_actions": next_actions,
        "calculated_at": match.calculated_at.isoformat() if match and match.calculated_at else None,
    }


async def _attach_graph_context(db: AsyncSession, recommendations: list[dict]) -> None:
    policy_ids = [item["policy_id"] for item in recommendations]
    if not policy_ids:
        return

    nodes = (
        await db.execute(select(GraphNode).where(GraphNode.policy_id.in_(policy_ids)))
    ).scalars().all()
    node_by_policy = {node.policy_id: node for node in nodes if node.policy_id}
    node_ids = [node.id for node in nodes]
    if not node_ids:
        for item in recommendations:
            item["knowledge_graph"] = {"node_id": None, "relations": [], "edges": []}
        return

    edges = (
        await db.execute(
            select(GraphEdge)
            .where((GraphEdge.source_id.in_(node_ids)) | (GraphEdge.target_id.in_(node_ids)))
            .limit(100)
        )
    ).scalars().all()
    edge_map: dict[str, list[str]] = {policy_id: [] for policy_id in policy_ids}
    edge_detail_map: dict[str, list[dict[str, str]]] = {policy_id: [] for policy_id in policy_ids}
    node_id_to_policy = {node.id: node.policy_id for node in nodes if node.policy_id}
    node_id_to_name = {node.id: node.name for node in nodes}

    for edge in edges:
        relation = RELATION_LABELS.get(edge.relationship_type, edge.relationship_type)
        source_name = node_id_to_name.get(edge.source_id, "相关节点")
        target_name = node_id_to_name.get(edge.target_id, "相关节点")
        for node_id in (edge.source_id, edge.target_id):
            policy_id = node_id_to_policy.get(node_id)
            if not policy_id:
                continue
            if relation not in edge_map[policy_id]:
                edge_map[policy_id].append(relation)
            edge_detail_map[policy_id].append(
                {
                    "relation": relation,
                    "source": source_name,
                    "target": target_name,
                }
            )

    for item in recommendations:
        node = node_by_policy.get(item["policy_id"])
        item["knowledge_graph"] = {
            "node_id": node.id if node else None,
            "relations": edge_map.get(item["policy_id"], [])[:6],
            "edges": edge_detail_map.get(item["policy_id"], [])[:8],
        }


def _profile_summary(enterprise: Enterprise | None, materials: list[Material]) -> dict:
    if not enterprise:
        return {"ready": False, "message": "未找到企业画像"}
    return {
        "ready": True,
        "enterprise_id": enterprise.id,
        "enterprise_name": enterprise.name,
        "completeness_score": enterprise.completeness_score,
        "material_count": len(materials),
    }


def _expand_tool_plan(tool_plan: list[dict[str, str]]) -> list[dict[str, str]]:
    requested = [item["tool"] for item in tool_plan if item.get("tool") in AVAILABLE_AGENT_TOOLS]
    expanded: list[dict[str, str]] = []

    def add(tool: str, reason: str) -> None:
        if tool in AVAILABLE_AGENT_TOOLS and tool not in [item["tool"] for item in expanded]:
            expanded.append({"tool": tool, "reason": reason})

    if any(tool in requested for tool in ("policy_match_results", "knowledge_graph", "gap_analysis", "growth_path")):
        add("enterprise_profile", "政策匹配需要先确认申报主体画像")
        add("material_inventory", "政策匹配需要结合已上传材料和佐证")
    for item in tool_plan:
        if item["tool"] == "knowledge_graph":
            continue
        add(item["tool"], item.get("reason") or AVAILABLE_AGENT_TOOLS[item["tool"]])
    if "knowledge_graph" in requested:
        add("policy_match_results", "知识图谱解释需要先锁定候选政策")
        add("knowledge_graph", "读取候选政策关系")
    if "gap_analysis" in requested:
        add("policy_match_results", "缺口分析需要先锁定首推政策")
        add("gap_analysis", "读取首推政策的结构化缺口")
    if "growth_path" in requested:
        add("policy_match_results", "成长路径需要基于政策匹配结果排序")
        add("growth_path", "生成阶段化政策成长路径")
    return expanded


def _tool_steps(
    *,
    enterprise: Enterprise | None,
    materials: list[Material],
    recommendations: list[dict],
    gap_analysis: dict | None = None,
    growth_path: dict | None = None,
    intent: dict,
    tool_plan: list[dict[str, str]],
    llm_enabled: bool,
) -> list[dict[str, str]]:
    steps = [
        {
            "name": "大模型意图规划",
            "status": "done" if llm_enabled else "blocked",
            "detail": (
                f"Qwen 识别为「{intent['label']}」，置信度 {int(intent['confidence'] * 100)}%。"
                if llm_enabled
                else "QWEN_API_KEY 未配置，大模型未介入。"
            ),
        },
    ]
    if not tool_plan:
        return steps

    tool_status = {
        "enterprise_profile": (
            "done" if enterprise else "blocked",
            f"{enterprise.name}，画像完整度 {round(float(enterprise.completeness_score or 0), 1)}%。"
            if enterprise
            else "没有找到当前用户的企业画像。",
        ),
        "material_inventory": ("done", f"已读取 {len(materials)} 份企业材料。"),
        "policy_match_results": (
            "done" if recommendations else "empty",
            f"已读取 {len(recommendations)} 条政策候选/匹配结果。",
        ),
        "gap_analysis": (
            "done" if gap_analysis else "empty",
            f"已生成 {len((gap_analysis or {}).get('blockers', []))} 个结构化缺口。",
        ),
        "growth_path": (
            "done" if growth_path else "empty",
            f"已生成 {len((growth_path or {}).get('recommended_path', []))} 个成长阶段。",
        ),
        "knowledge_graph": (
            "done"
            if sum(len(item.get("knowledge_graph", {}).get("edges", [])) for item in recommendations)
            else "empty",
            f"找到 {sum(len(item.get('knowledge_graph', {}).get('edges', [])) for item in recommendations)} 条相关政策关系。",
        ),
    }

    for item in tool_plan:
        tool = item["tool"]
        status, detail = tool_status.get(tool, ("empty", "工具未执行。"))
        steps.append(
            {
                "name": AVAILABLE_AGENT_TOOLS[tool],
                "status": status,
                "detail": f"{detail} 规划理由：{item.get('reason', '')}",
            }
        )
    return steps


def _top_recommendation_blocks(recommendations: list[dict]) -> list[dict]:
    if not recommendations:
        return [{"title": "当前结论", "items": ["还没有可用的政策匹配结果，建议先运行一次政策匹配。"]}]

    top_items = []
    for index, item in enumerate(recommendations[:3], start=1):
        reasons = "；".join(item.get("reasons") or ["暂无明确原因"])
        risk = "，需先处理缺口" if item.get("missing_materials") else "，可进入申报准备"
        top_items.append(
            f"{index}. 《{item['title']}》：匹配度 {_score_text(item.get('score'))}{risk}。依据：{reasons}"
        )
    return [
        {
            "title": "优先政策",
            "items": top_items,
        },
        {
            "title": "判断口径",
            "items": [
                "优先级按匹配分数、材料缺口、政策关系和申报可推进性综合排序。",
                "高分政策不等于可以直接提交，仍需核对材料清单和前置条件。",
            ],
        },
    ]


def _format_gap_blocker(blocker: dict[str, Any]) -> str:
    required = _as_text(blocker.get("required_value"))
    gap_desc = _as_text(blocker.get("gap_desc"))
    suggestion = _as_text(blocker.get("suggestion"))
    material_name = required or gap_desc or _as_text(blocker.get("dimension")) or "待补充材料"
    if suggestion:
        return f"{material_name}：{suggestion}"
    return material_name


def _gap_analysis_gap_rows(gap_analysis: dict | None, limit: int = 8) -> tuple[list[str], list[str]]:
    if not isinstance(gap_analysis, dict):
        return [], []

    blockers = gap_analysis.get("blockers")
    if not isinstance(blockers, list):
        return [], []

    policy_requirements = gap_analysis.get("policy_requirements")
    policy_materials = []
    if isinstance(policy_requirements, dict):
        policy_materials = [_as_text(item) for item in policy_requirements.get("materials") or [] if _as_text(item)]

    material_rows: list[str] = []
    risk_rows: list[str] = []

    for blocker in blockers:
        if not isinstance(blocker, dict):
            continue
        blocker_type = _as_text(blocker.get("type"))
        dimension = _as_text(blocker.get("dimension"))
        label = _as_text(blocker.get("required_value")) or _as_text(blocker.get("gap_desc")) or dimension
        row = _format_gap_blocker(blocker)

        is_material_template = (
            blocker_type == "material"
            or dimension == "required_material"
            or any(label and (label in material or material in label) for material in policy_materials)
        )

        if is_material_template:
            material_rows.append(row)
        elif row:
            risk_rows.append(row)

    return _unique(material_rows)[:limit], _unique(risk_rows)[:limit]


def _gap_analysis_policy_materials(gap_analysis: dict | None) -> list[str]:
    if not isinstance(gap_analysis, dict):
        return []
    policy_requirements = gap_analysis.get("policy_requirements")
    if not isinstance(policy_requirements, dict):
        return []
    return _unique([_as_text(item) for item in policy_requirements.get("materials") or [] if _as_text(item)])[:12]


def _material_gap_blocks(
    recommendations: list[dict],
    materials: list[Material],
    gap_analysis: dict | None = None,
) -> list[dict]:
    evidence = _material_evidence(materials)
    policy_materials = _gap_analysis_policy_materials(gap_analysis)
    blocker_material_rows, risk_rows = _gap_analysis_gap_rows(gap_analysis)

    if policy_materials:
        missing_rows = [f"{item}：材料包待补充/待上传" for item in policy_materials]
    else:
        missing_rows = blocker_material_rows

    if not missing_rows:
        for item in recommendations:
            gaps = item.get("gap_items") or []
            if gaps:
                for gap in gaps[:4]:
                    material_name = _as_text(gap.get("required") or gap.get("gap_desc"))
                    suggestion = _as_text(gap.get("suggestion"))
                    if material_name:
                        missing_rows.append(f"{material_name}：{suggestion or '补充对应证明材料'}")
            else:
                for missing in (item.get("missing_materials") or [])[:4]:
                    missing_rows.append(f"{missing}：上传或整理该项申报材料")
            if len(missing_rows) >= 8:
                break

    if not missing_rows:
        missing_rows = ["暂未识别到明确待补材料模板。建议进入申报中心做材料包预审，避免官方清单遗漏。"]

    if not risk_rows:
        risk_rows = ["未识别到明确的条件/资格风险；这不代表可以直接提交，仍需以政策原文和申报系统为准。"]

    next_actions = []
    if isinstance(gap_analysis, dict) and isinstance(gap_analysis.get("next_actions"), list):
        next_actions = [_as_text(item) for item in gap_analysis["next_actions"] if _as_text(item)]

    return [
        {
            "title": "材料对账",
            "items": [
                f"政策要求材料模板：{len(policy_materials) or len(missing_rows)} 项",
                f"材料包待补模板：{len(missing_rows)} 项",
                f"条件/资格风险：{0 if risk_rows and risk_rows[0].startswith('未识别到明确') else len(risk_rows)} 项",
                "说明：待补材料模板表示材料包还未沉淀/上传，不等同于申报条件未通过。",
            ],
        },
        {
            "title": "待补材料模板",
            "items": missing_rows[:8],
        },
        {
            "title": "条件/资格风险",
            "items": risk_rows[:6],
        },
        {
            "title": "已识别佐证（辅助判断）",
            "items": evidence[:6] or ["材料库没有识别到可直接复用的佐证信息。"],
        },
        {
            "title": "处理顺序",
            "items": (next_actions[:5] or [
                "先补硬性证明材料，再补项目成果材料，最后整理申报表和承诺文件。",
                "补完后重新运行匹配计算，确认缺口是否消除。",
            ]),
        },
    ]


def _plan_blocks(recommendations: list[dict], materials: list[Material]) -> list[dict]:
    if not recommendations:
        return [
            {
                "title": "申报路径",
                "items": [
                    "第一步：完善企业画像和材料库。",
                    "第二步：运行政策匹配，拿到候选政策和缺口。",
                    "第三步：再生成材料包并进入申报中心。",
                ],
            }
        ]

    top = recommendations[0]
    missing_count = len(top.get("missing_materials") or []) + len(top.get("gap_items") or [])
    steps = [
        f"第一步：锁定首推政策《{top['title']}》，先核对官方条件和申报截止时间。",
        f"第二步：处理 {missing_count} 个缺口项，优先补硬性材料和关键证明。",
        "第三步：进入申报中心生成材料包，做一次预审。",
        "第四步：提交前重新计算匹配度，并把新增材料沉淀回企业画像。",
    ]
    if not materials:
        steps.insert(1, "补充说明：当前材料库为空，先上传营业执照、资质证书、项目成果、财务或测试证明。")
    return [
        {
            "title": "申报路径",
            "items": steps,
        },
        {
            "title": "风险提醒",
            "items": top.get("missing_materials")[:4] or ["当前首推政策没有明显材料缺口，但仍要以政策原文和申报系统要求为准。"],
        },
    ]


def _graph_blocks(recommendations: list[dict]) -> list[dict]:
    relation_rows: list[str] = []
    for item in recommendations:
        edges = item.get("knowledge_graph", {}).get("edges") or []
        for edge in edges[:3]:
            relation_rows.append(f"{edge['source']} --{edge['relation']}--> {edge['target']}")
        if len(relation_rows) >= 8:
            break

    if not relation_rows:
        relation_rows = ["当前候选政策没有找到足够清晰的图谱关系，建议先补充政策关系抽取数据。"]

    return [
        {
            "title": "图谱关系",
            "items": relation_rows[:8],
        },
        {
            "title": "怎么理解",
            "items": [
                "前置条件表示要先满足或办理的条件。",
                "互补政策表示可以组合申报或共同支撑。",
                "升级路径表示后续资质、成长或更高阶段政策机会。",
            ],
        },
    ]


def _build_analysis_blocks(
    intent_code: str,
    recommendations: list[dict],
    materials: list[Material],
    gap_analysis: dict | None = None,
) -> list[dict]:
    if intent_code == "material_gap":
        return _material_gap_blocks(recommendations, materials, gap_analysis)
    if intent_code == "application_plan":
        return _plan_blocks(recommendations, materials)
    if intent_code == "graph_relation":
        return _graph_blocks(recommendations)
    return _top_recommendation_blocks(recommendations)


def _build_content(
    *,
    intent_code: str,
    enterprise: Enterprise | None,
    materials: list[Material],
    recommendations: list[dict],
    blocks: list[dict],
) -> str:
    if not enterprise:
        return "当前还不能形成可靠的申报判断，因为没有读取到企业画像。请先完善企业基础信息、主营方向、研发能力和资质材料，系统才能继续做政策推荐、材料诊断和申报路径规划。"

    if not recommendations:
        return "已读取企业画像，但当前没有可用的政策匹配结果。建议先在政策广场运行一次智能匹配，生成候选政策和匹配分后，再继续做申报优先级、材料缺口和路径判断。"

    top = recommendations[0]
    profile = f"本轮已读取企业画像、{len(materials)} 份材料和 {len(recommendations)} 条候选政策。"

    if intent_code == "material_gap":
        material_block = next((block for block in blocks if block.get("title") == "待补材料模板"), {})
        risk_block = next((block for block in blocks if block.get("title") == "条件/资格风险"), {})
        material_items = material_block.get("items") or []
        risk_items = risk_block.get("items") or []
        material_count = 0 if material_items and material_items[0].startswith("暂未识别") else len(material_items)
        risk_count = 0 if risk_items and risk_items[0].startswith("未识别到明确") else len(risk_items)
        first_items = material_items[:3]
        return (
            f"{profile}针对首推政策《{top['title']}》，当前要分清两件事："
            f"待补材料模板 {material_count} 项，条件/资格风险 {risk_count} 项。"
            f"建议先补材料包：{'；'.join(first_items) if first_items else '政策原文材料清单、企业资质证明和项目佐证材料。'}"
            "这里的“待补材料模板”表示材料包还没沉淀，不等同于申报条件未通过。"
        )

    if intent_code == "application_plan":
        return (
            f"{profile}当前建议把《{top['title']}》作为首要推进对象。"
            "执行顺序是：先核对申报条件和截止时间，再补齐关键材料，随后生成材料包并做一次提交前复核。"
        )

    if intent_code == "graph_relation":
        relation_count = sum(len(item.get("knowledge_graph", {}).get("edges", [])) for item in recommendations)
        return (
            f"{profile}当前候选政策中识别到 {relation_count} 条知识图谱关系。"
            "建议重点查看前置条件、互补政策和升级路径，判断哪些政策可以组合申报，哪些需要先补资质或材料。"
        )

    missing_count = len(top.get("missing_materials") or []) + len(top.get("gap_items") or [])
    return (
        f"{profile}当前首推《{top['title']}》，匹配度 {_score_text(top.get('score'))}。"
        f"{'提交前需要先处理 ' + str(missing_count) + ' 个缺口，建议优先核对材料清单和硬性条件。' if missing_count else '当前未识别出明显硬性缺口，可以进入申报材料准备和政策原文复核。'}"
    )


def _next_steps(enterprise: Enterprise | None, recommendations: list[dict], intent_code: str) -> list[dict]:
    if not enterprise:
        return [{"label": "完善企业画像", "path": "/profile", "type": "profile"}]

    if not recommendations:
        return [{"label": "去政策广场匹配", "path": "/policies", "type": "matching"}]

    policy_id = recommendations[0]["policy_id"]
    if intent_code == "material_gap":
        return [
            {"label": "进入申报中心补材料", "path": "/applications", "type": "applications"},
            {"label": "查看首推政策详情", "path": f"/policy/{policy_id}", "type": "policy", "policy_id": policy_id},
            {"label": "重新计算政策匹配", "path": "/policies", "type": "matching"},
        ]
    if intent_code == "application_plan":
        return [
            {"label": "查看首推政策详情", "path": f"/policy/{policy_id}", "type": "policy", "policy_id": policy_id},
            {"label": "进入申报中心", "path": "/applications", "type": "applications"},
            {"label": "查看知识图谱关系", "path": "/policies/graph", "type": "graph"},
        ]
    if intent_code == "graph_relation":
        return [
            {"label": "打开知识图谱", "path": "/policies/graph", "type": "graph"},
            {"label": "查看首推政策详情", "path": f"/policy/{policy_id}", "type": "policy", "policy_id": policy_id},
        ]
    return [
        {"label": "查看首推政策详情", "path": f"/policy/{policy_id}", "type": "policy", "policy_id": policy_id},
        {"label": "进入申报中心补材料", "path": "/applications", "type": "applications"},
        {"label": "进入申报中心", "path": "/applications", "type": "applications"},
    ]


def _tool_payload(
    *,
    enterprise: Enterprise | None,
    materials: list[Material],
    recommendations: list[dict],
    gap_analysis: dict | None = None,
    growth_path: dict | None = None,
    tool_plan: list[dict[str, str]],
) -> dict:
    requested = {item["tool"] for item in tool_plan}
    payload: dict[str, Any] = {"executed_tools": list(requested)}

    if "enterprise_profile" in requested:
        payload["enterprise_profile"] = (
            {
                "id": enterprise.id,
                "name": enterprise.name,
                "completeness_score": enterprise.completeness_score,
                "basic_info": enterprise.basic_info,
                "operation_data": enterprise.operation_data,
                "certifications": enterprise.certifications,
                "intellectual_property": enterprise.intellectual_property,
                "ai_compliance": enterprise.ai_compliance,
                "general_compliance": enterprise.general_compliance,
                "implicit_tags": enterprise.implicit_tags,
            }
            if enterprise
            else None
        )

    if "material_inventory" in requested:
        payload["material_inventory"] = {
            "count": len(materials),
            "evidence": _material_evidence(materials),
            "items": [
                {
                    "file_name": material.file_name,
                    "category": material.category,
                    "material_type": material.material_type,
                    "review_status": material.review_status,
                    "valid_to": str(material.valid_to) if material.valid_to else None,
                    "extracted_data": material.extracted_data,
                }
                for material in materials[:12]
            ],
        }

    if "policy_match_results" in requested:
        payload["policy_match_results"] = recommendations[:6]

    if "gap_analysis" in requested:
        payload["gap_analysis"] = gap_analysis

    if "growth_path" in requested:
        payload["growth_path"] = growth_path

    if "knowledge_graph" in requested:
        payload["knowledge_graph"] = [
            {
                "policy_title": item["title"],
                "relations": item.get("knowledge_graph", {}).get("relations", []),
                "edges": item.get("knowledge_graph", {}).get("edges", []),
            }
            for item in recommendations[:6]
        ]

    return payload


def _normalize_analysis_blocks(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    blocks: list[dict] = []
    for block in value[:4]:
        if not isinstance(block, dict):
            continue
        title = _as_text(block.get("title")) or "分析"
        items = block.get("items")
        if not isinstance(items, list):
            continue
        clean_items = [_as_text(item) for item in items if _as_text(item)]
        if clean_items:
            blocks.append({"title": title, "items": clean_items[:6]})
    return blocks


async def _llm_final_answer(
    *,
    message: str,
    plan: dict,
    tool_payload: dict,
) -> dict:
    prompt = {
        "user_message": message,
        "intent": plan["intent"],
        "agent_goal": plan.get("agent_goal"),
        "tool_plan": plan.get("tool_plan", []),
        "tool_results": tool_payload,
        "requirements": [
            "你是政策申报智能体，不是普通聊天机器人。",
            "必须基于 tool_results 回答，不要编造政策、材料、分数或图谱关系。",
            "用户只是问候时，简短回应并说明你能处理的申报任务。",
            "如果工具结果不足，直接说明缺什么数据，并给下一步动作。",
            "回答要像申报顾问：先给结论，再给依据，再给下一步。",
            "不要说你不能访问数据库，因为 tool_results 就是后端工具给你的真实数据。",
        ],
        "output_schema": {
            "content": "给用户看的自然语言回答，控制在 300 字以内",
            "analysis_blocks": [
                {"title": "短标题", "items": ["要点1", "要点2"]}
            ],
        },
    }
    result = await _qwen_json(
        [
            {
                "role": "system",
                "content": "你是一个严谨的政策申报智能体。只输出 JSON，不要 Markdown。",
            },
            {
                "role": "user",
                "content": json.dumps(prompt, ensure_ascii=False, default=str)[:18000],
            },
        ],
        temperature=0.2,
        timeout=60.0,
    )
    content = _as_text(result.get("content"))
    blocks = _normalize_analysis_blocks(result.get("analysis_blocks"))
    return {
        "content": content,
        "analysis_blocks": blocks,
    }


def _direct_answer_blocks(intent_code: str) -> list[dict]:
    if intent_code == "small_talk":
        return [
            {
                "title": "我能做什么",
                "items": [
                    "帮你判断当前最适合申报的政策。",
                    "诊断材料缺口并排序先补什么。",
                    "基于政策匹配和知识图谱规划申报路径。",
                ],
            }
        ]
    return [
        {
            "title": "可选任务",
            "items": [
                "问：现在最适合申报什么政策。",
                "问：我缺哪些材料，先补什么。",
                "问：帮我规划下一步申报路径。",
            ],
        }
    ]


async def run_policy_application_agent(
    db: AsyncSession,
    *,
    current_user: User,
    message: str,
    session_id: str | None = None,
    context: dict | None = None,
) -> dict:
    session = await _get_or_create_session(
        db,
        current_user=current_user,
        session_id=session_id,
        message=message,
        context=context,
    )
    previous_intent = (session.context or {}).get("last_intent")
    db.add(ChatMessage(session_id=session.id, role="user", content=message, metadata_={"context": context or {}}))

    llm_enabled = bool(settings.QWEN_API_KEY)
    model_name = settings.QWEN_MODEL if llm_enabled else None
    agent_trace: list[dict[str, Any]] = []

    if not llm_enabled:
        intent = {
            "code": "clarification",
            "label": "大模型未配置",
            "description": "QWEN_API_KEY 未配置，无法启用真正的智能体",
            "confidence": 1.0,
            "matched_keywords": [],
        }
        answer = {
            "type": "policy_application_agent",
            "llm_enabled": False,
            "model": None,
            "intent": intent,
            "content": "现在还没有启用真正的大模型智能体：后端没有读取到 QWEN_API_KEY。请在 .env 里配置 QWEN_API_KEY 后重启后端，我才能用 Qwen 做意图理解、工具规划和最终回答。",
            "profile": {"ready": False, "message": "大模型未配置，未执行工具调用"},
            "recommendations": [],
            "analysis_blocks": [
                {
                    "title": "需要先配置",
                    "items": [
                        "在项目 .env 中配置 QWEN_API_KEY。",
                        "确认 QWEN_BASE_URL 和 QWEN_MODEL 可用。",
                        "重启 FastAPI 后端后再进入申报智能体页面。",
                    ],
                }
            ],
            "next_steps": [],
            "tools_used": [],
            "tool_steps": _tool_steps(
                enterprise=None,
                materials=[],
                recommendations=[],
                intent=intent,
                tool_plan=[],
                llm_enabled=False,
            ),
            "agent_trace": [
                {
                    "stage": "llm_config",
                    "status": "blocked",
                    "model": None,
                    "summary": "QWEN_API_KEY 未配置",
                }
            ],
            "generated_at": datetime.utcnow().isoformat(),
        }
        db.add(ChatMessage(session_id=session.id, role="assistant", content=answer["content"], metadata_=answer))
        await db.commit()
        return {"session_id": session.id, "response": answer}

    try:
        plan = await _llm_plan(
            message,
            previous_intent if isinstance(previous_intent, str) else None,
            session.context if isinstance(session.context, dict) else None,
        )
        agent_trace.append(
            {
                "stage": "planner",
                "status": "done",
                "model": model_name,
                "summary": f"意图：{plan['intent']['label']}；工具：{', '.join(item['tool'] for item in plan['tool_plan']) or '无'}",
            }
        )
    except Exception as exc:
        intent = {
            "code": "clarification",
            "label": "大模型规划失败",
            "description": "Qwen 没有完成意图理解和工具规划",
            "confidence": 0.0,
            "matched_keywords": [],
        }
        answer = {
            "type": "policy_application_agent",
            "llm_enabled": True,
            "model": model_name,
            "intent": intent,
            "content": f"本轮没有完成意图识别和工具规划，暂时不能给出可靠申报建议。请检查大模型配置、网络连通性或稍后重试。错误摘要：{str(exc)[:120]}",
            "profile": {"ready": False, "message": "大模型规划失败"},
            "recommendations": [],
            "analysis_blocks": [
                {
                    "title": "失败位置",
                    "items": ["大模型意图识别/工具规划调用失败。", "本轮没有执行后续政策工具，避免基于不完整上下文给出误导性结论。"],
                }
            ],
            "next_steps": [],
            "tools_used": [],
            "tool_steps": [
                {
                    "name": "大模型意图规划",
                    "status": "blocked",
                    "detail": f"Qwen 调用失败：{str(exc)[:160]}",
                }
            ],
            "agent_trace": [
                {
                    "stage": "planner",
                    "status": "failed",
                    "model": model_name,
                    "summary": str(exc)[:160],
                }
            ],
            "generated_at": datetime.utcnow().isoformat(),
        }
        db.add(ChatMessage(session_id=session.id, role="assistant", content=answer["content"], metadata_=answer))
        await db.commit()
        return {"session_id": session.id, "response": answer}

    intent = plan["intent"]
    tool_plan = _expand_tool_plan(plan["tool_plan"])

    enterprise: Enterprise | None = None
    materials: list[Material] = []
    recommendations: list[dict] = []
    gap_analysis: dict | None = None
    growth_path: dict | None = None
    if tool_plan:
        enterprise, materials = await _load_enterprise_context(db, current_user)
        agent_trace.append(
            {
                "stage": "tools",
                "status": "done",
                "model": "local_database",
                "summary": f"读取企业画像：{'有' if enterprise else '无'}；材料 {len(materials)} 份",
            }
        )

    if enterprise and any(
        item["tool"] in ("policy_match_results", "knowledge_graph", "gap_analysis", "growth_path")
        for item in tool_plan
    ):
        recommendations = await _load_recommendations(
            db,
            current_user=current_user,
            enterprise=enterprise,
            materials=materials,
        )
        agent_trace.append(
            {
                "stage": "tools",
                "status": "done",
                "model": "local_database",
                "summary": f"读取政策候选 {len(recommendations)} 条",
            }
        )

    if enterprise and any(item["tool"] == "gap_analysis" for item in tool_plan) and recommendations:
        try:
            gap_analysis = await build_gap_analysis(
                db,
                current_user=current_user,
                entity_id=enterprise.id,
                policy_id=recommendations[0]["policy_id"],
            )
            agent_trace.append(
                {
                    "stage": "tools",
                    "status": "done",
                    "model": "local_database",
                    "summary": f"生成缺口分析 {len(gap_analysis.get('blockers', []))} 项",
                }
            )
        except MatchingAnalysisError as exc:
            agent_trace.append(
                {
                    "stage": "tools",
                    "status": "failed",
                    "model": "local_database",
                    "summary": f"缺口分析失败: {exc.detail}",
                }
            )

    if enterprise and any(item["tool"] == "growth_path" for item in tool_plan):
        try:
            growth_path = await build_growth_path(db, current_user=current_user, entity_id=enterprise.id)
            agent_trace.append(
                {
                    "stage": "tools",
                    "status": "done",
                    "model": "local_database",
                    "summary": f"生成成长路径 {len(growth_path.get('recommended_path', []))} 个阶段",
                }
            )
        except MatchingAnalysisError as exc:
            agent_trace.append(
                {
                    "stage": "tools",
                    "status": "failed",
                    "model": "local_database",
                    "summary": f"成长路径失败: {exc.detail}",
                }
            )

    if enterprise and any(item["tool"] == "knowledge_graph" for item in tool_plan):
        await _attach_graph_context(db, recommendations)
        relation_count = sum(len(item.get("knowledge_graph", {}).get("edges", [])) for item in recommendations)
        agent_trace.append(
            {
                "stage": "tools",
                "status": "done",
                "model": "local_database",
                "summary": f"读取知识图谱关系 {relation_count} 条",
            }
        )

    tool_steps = _tool_steps(
        enterprise=enterprise,
        materials=materials,
        recommendations=recommendations,
        gap_analysis=gap_analysis,
        growth_path=growth_path,
        intent=intent,
        tool_plan=tool_plan,
        llm_enabled=True,
    )

    if intent["code"] in ("small_talk", "clarification") and plan.get("direct_answer"):
        final_content = plan["direct_answer"]
        analysis_blocks = _direct_answer_blocks(intent["code"])
        final_answer_fallback = False
        agent_trace.append(
            {
                "stage": "direct_answer",
                "status": "done",
                "model": model_name,
                "summary": "本轮无需工具，使用规划器直接回答",
            }
        )
    else:
        tool_payload = _tool_payload(
            enterprise=enterprise,
            materials=materials,
            recommendations=recommendations,
            gap_analysis=gap_analysis,
            growth_path=growth_path,
            tool_plan=tool_plan,
        )
        fallback_blocks = _build_analysis_blocks(intent["code"], recommendations, materials, gap_analysis)
        fallback_content = _build_content(
            intent_code=intent["code"],
            enterprise=enterprise,
            materials=materials,
            recommendations=recommendations,
            blocks=fallback_blocks,
        )
        final_answer_fallback = False
        try:
            final = await _llm_final_answer(
                message=message,
                plan={**plan, "tool_plan": tool_plan},
                tool_payload=tool_payload,
            )
            final_content = _as_text(final.get("content"))
            analysis_blocks = final.get("analysis_blocks") or fallback_blocks
            if not final_content:
                final_content = fallback_content
                final_answer_fallback = True
            agent_trace.append(
                {
                    "stage": "final_answer",
                    "status": "done",
                    "model": model_name,
                    "summary": "大模型已基于工具结果生成最终回答"
                    if not final_answer_fallback
                    else "大模型最终回答为空，已使用工具结果生成专业兜底结论",
                }
            )
        except Exception as exc:
            final_content = fallback_content
            analysis_blocks = fallback_blocks
            final_answer_fallback = True
            agent_trace.append(
                {
                    "stage": "final_answer",
                    "status": "done",
                    "model": model_name,
                    "summary": f"大模型最终回答失败，已使用工具结果生成专业兜底结论：{str(exc)[:100]}",
                }
            )

    answer = {
        "type": "policy_application_agent",
        "llm_enabled": True,
        "model": model_name,
        "intent": intent,
        "content": final_content,
        "final_answer_fallback": final_answer_fallback,
        "profile": _profile_summary(enterprise, materials),
        "recommendations": recommendations,
        "gap_analysis": gap_analysis,
        "growth_path": growth_path,
        "analysis_blocks": analysis_blocks,
        "next_steps": _next_steps(enterprise, recommendations, intent["code"]) if tool_plan else [],
        "tools_used": [step["name"] for step in tool_steps],
        "tool_steps": tool_steps,
        "agent_trace": agent_trace,
        "generated_at": datetime.utcnow().isoformat(),
    }

    session.context = {**(session.context or {}), "last_intent": intent["code"], "last_agent_answer": answer["content"]}
    db.add(ChatMessage(session_id=session.id, role="assistant", content=answer["content"], metadata_=answer))
    await db.commit()

    return {
        "session_id": session.id,
        "response": answer,
    }
