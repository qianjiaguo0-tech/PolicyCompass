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
from app.models.application import Application
from app.models.chat import ChatMessage, ChatSession
from app.models.enterprise import Enterprise
from app.models.knowledge_graph import GraphEdge, GraphNode
from app.models.material import Material
from app.models.match_result import MatchResult
from app.models.policy import Policy
from app.models.user import User
from app.services.matching_analysis import MatchingAnalysisError, build_gap_analysis, build_growth_path
from app.services.region_match import extract_enterprise_regions, policy_region_allows, policy_region_gate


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

INTERNAL_REQUIREMENT_LABELS = {
    "application_form": "申报表模板或官网填报申请表",
    "application_template": "申报表模板或官网填报申请表",
    "summary_table": "汇总表模板或官网填报表",
    "commitment_letter": "承诺书模板",
}

INTERNAL_REQUIREMENT_PLACEHOLDERS = {
    "official_explicit",
    "official_text",
    "official_attachment",
    "official_required",
    "official_conditional",
    "official_optional",
    "official_supplementary",
    "application_template",
    "required_material",
    "material",
}


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _internal_requirement_key(value: str) -> str:
    return re.sub(r"[\s-]+", "_", value or "").strip().lower()


def _humanize_requirement_text(value: str) -> str:
    key = _internal_requirement_key(value)
    return INTERNAL_REQUIREMENT_LABELS.get(key, value)


def _is_internal_requirement_placeholder(value: str) -> bool:
    key = _internal_requirement_key(value)
    return key in INTERNAL_REQUIREMENT_PLACEHOLDERS and key not in INTERNAL_REQUIREMENT_LABELS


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


def _is_form_template_requirement(text: str) -> bool:
    normalized = re.sub(r"\s+", "", text or "")
    key = _internal_requirement_key(text)
    if key in {"application_form", "application_template", "summary_table"}:
        return True
    return bool(re.search(r"申请表|申报表|网报|网上填报|在线打印|打印并报送", normalized))


def _normalize_match_text(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text or "", flags=re.U).lower()


def _material_source_rows(materials: list[Material]) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for material in materials:
        label = _as_text(material.material_type or material.file_name or material.category)
        parts = [
            _as_text(material.file_name),
            _as_text(material.material_type),
            _as_text(material.category),
        ]
        data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        for key in ("normalized_terms", "achievements", "qualifications", "compliance", "technologies"):
            parts.extend(_collect_strings(data.get(key), limit=10))
        search_text = " ".join(part for part in parts if part)
        if label or search_text:
            rows.append((label or search_text[:30], search_text))
    return rows


def _material_source_detail_rows(materials: list[Material]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for material in materials:
        data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        evidence_terms: list[str] = []
        for key in ("normalized_terms", "achievements", "qualifications", "compliance", "technologies"):
            evidence_terms.extend(_collect_strings(data.get(key), limit=10))
        parts = [
            _as_text(material.file_name),
            _as_text(material.material_type),
            _as_text(material.category),
            _as_text(material.ocr_content)[:500],
            *evidence_terms,
            json.dumps(data.get("official_material"), ensure_ascii=False) if isinstance(data.get("official_material"), dict) else "",
        ]
        rows.append(
            {
                "material_id": material.id,
                "file_name": material.file_name,
                "source_name": _as_text(material.material_type or material.file_name or material.category),
                "material_type": material.material_type,
                "category": material.category,
                "review_status": material.review_status or "none",
                "official_material": data.get("official_material") if isinstance(data.get("official_material"), dict) else None,
                "evidence_terms": _unique(evidence_terms)[:8],
                "search_text": " ".join(part for part in parts if part),
            }
        )
    return rows


def _best_material_match(requirement: str, material_rows: list[tuple[str, str]]) -> str:
    req = _normalize_match_text(requirement)
    if len(req) < 2:
        return ""
    for label, search_text in material_rows:
        haystack = _normalize_match_text(search_text)
        label_key = _normalize_match_text(label)
        if not haystack:
            continue
        if req in haystack or (label_key and label_key in req):
            return label
        # Common material names are often longer than uploaded file labels. Let
        # a few strong keywords prove coverage without asking the user to upload
        # the same certificate twice.
        strong_terms = [
            term
            for term in ("营业执照", "社保", "审计", "财务", "研发", "专精特新", "自测", "信用", "承诺", "LOGO", "logo", "照片", "图片", "经营场所", "产品")
            if term in requirement
        ]
        if strong_terms and any(term in search_text for term in strong_terms):
            return label
    return ""


def _best_material_detail_match(requirement: str, material_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    req = _normalize_match_text(requirement)
    if len(req) < 2:
        return None
    strong_terms = [
        term
        for term in ("营业执照", "社保", "审计", "财务", "研发", "专精特新", "自测", "信用", "承诺", "LOGO", "logo", "照片", "图片", "经营场所", "产品")
        if term in requirement
    ]
    for row in material_rows:
        search_text = _as_text(row.get("search_text"))
        haystack = _normalize_match_text(search_text)
        label_key = _normalize_match_text(_as_text(row.get("source_name") or row.get("file_name")))
        official = row.get("official_material") if isinstance(row.get("official_material"), dict) else {}
        official_name = _normalize_match_text(_as_text(official.get("name")))
        if req and (req in haystack or (label_key and label_key in req) or (official_name and (official_name in req or req in official_name))):
            return row
        if strong_terms and any(term in search_text for term in strong_terms):
            return row
    return None


def _classify_material_requirements(
    requirements: list[str],
    materials: list[Material],
) -> tuple[list[str], list[str], list[str]]:
    material_rows = _material_source_rows(materials)
    covered_rows: list[str] = []
    missing_rows: list[str] = []
    form_rows: list[str] = []

    for requirement in _unique([_as_text(item) for item in requirements if _as_text(item)]):
        if _is_internal_requirement_placeholder(requirement):
            continue
        requirement = _humanize_requirement_text(requirement)
        if _is_form_template_requirement(requirement):
            form_rows.append(f"{requirement}：属于申报表/网报流程项，通常由系统生成或官网填报，不建议当作上传材料。")
            continue
        matched = _best_material_match(requirement, material_rows)
        if matched:
            covered_rows.append(f"{requirement}：可用已上传材料佐证（{matched}）。")
        else:
            missing_rows.append(f"{requirement}：需要上传或整理对应证明材料。")

    return _unique(covered_rows), _unique(missing_rows), _unique(form_rows)


def _policy_material_requirements_for_matrix(recommendations: list[dict], gap_analysis: dict | None) -> list[str]:
    requirements = _gap_analysis_policy_materials(gap_analysis)
    if not requirements and recommendations:
        requirements = [_as_text(item) for item in recommendations[0].get("required_materials") or [] if _as_text(item)]
    cleaned: list[str] = []
    for requirement in requirements:
        if _is_internal_requirement_placeholder(requirement):
            continue
        text = _humanize_requirement_text(requirement)
        if text:
            cleaned.append(text)
    return _unique(cleaned)[:12]


MATERIAL_GAP_CATEGORY_META = {
    "qualification": {
        "label": "资格/前提材料",
        "description": "证明企业是否具备申报资格或满足政策前置条件。",
        "priority": 1,
    },
    "required": {
        "label": "官方必交材料",
        "description": "政策材料清单中明确要求上传或整理的申报材料。",
        "priority": 2,
    },
    "field_evidence": {
        "label": "申请表字段佐证",
        "description": "申请表字段缺少来源依据时，需要补充的证明材料。",
        "priority": 3,
    },
    "conditional": {
        "label": "条件/附加材料",
        "description": "按企业情况、加分项或专项要求补充的材料。",
        "priority": 4,
    },
}


def _material_gap_category(requirement: str, *, source: str = "", item_type: str = "") -> str:
    text = re.sub(r"\s+", "", requirement or "")
    if source == "field_evidence":
        return "field_evidence"
    if item_type == "condition":
        return "qualification"
    if re.search(r"登记注册|独立法人|营业执照|统一社会信用|信用代码|企业登记|住所|注册地址|法定代表人", text):
        return "qualification"
    if re.search(r"中小企业|规模|从业|员工|职工|社保|参保|专精特新|自测|工信部|企业服务云", text):
        return "qualification"
    if re.search(r"信用中国|企业信用|失信|异常名录|违法|违规|安全|质量|环保|环境|污染|偷漏税|合规", text):
        return "qualification"
    if re.search(r"附加|补充|可选|如有|若有|融资|贷款|投资|股权|知识产权|专利|软著|商标|认证|资质|荣誉|标准|备案|许可证", text):
        return "conditional"
    if re.search(r"合同|客户|案例|市场|占有率|产品照片|经营场所|场地|厂房|LOGO|logo|图片|照片", text):
        return "conditional"
    return "required"


def _gap_source_label(source: str) -> str:
    if source == "field_evidence":
        return "申请表字段"
    if source == "condition":
        return "资格/条件"
    return "政策材料清单"


def _build_material_gap_matrix(
    *,
    recommendations: list[dict],
    evidence_matrix: dict | None,
    field_evidence_matrix: dict | None,
) -> dict | None:
    top = recommendations[0] if recommendations else {}
    gap_items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_gap(raw: dict[str, Any]) -> None:
        requirement = _as_text(raw.get("requirement"))
        if not requirement or _is_form_template_requirement(requirement):
            return
        category = _material_gap_category(
            requirement,
            source=_as_text(raw.get("source")),
            item_type=_as_text(raw.get("item_type")),
        )
        meta = MATERIAL_GAP_CATEGORY_META.get(category, MATERIAL_GAP_CATEGORY_META["required"])
        key = "|".join(
            [
                category,
                requirement,
                _as_text(raw.get("field_label")),
                _as_text(raw.get("suggested_material")),
            ]
        )
        if key in seen:
            return
        seen.add(key)
        gap_items.append(
            {
                "id": raw.get("id") or f"gap-{len(gap_items) + 1}",
                "category": category,
                "category_label": meta["label"],
                "priority": meta["priority"],
                "source": _as_text(raw.get("source") or "policy_material"),
                "source_label": _as_text(raw.get("source_label")) or _gap_source_label(_as_text(raw.get("source"))),
                "requirement": requirement,
                "status": _as_text(raw.get("status") or "missing"),
                "status_label": _as_text(raw.get("status_label") or "需要上传/整理"),
                "reason": _as_text(raw.get("reason")),
                "suggested_material": _as_text(raw.get("suggested_material")),
                "action": _as_text(raw.get("action")) or "上传对应证明材料，或在企业画像中补充能证明该项的结构化事实。",
                "field_label": _as_text(raw.get("field_label")),
                "target_id": raw.get("target_id"),
                "matched_material_id": raw.get("matched_material_id"),
                "matched_material_name": raw.get("matched_material_name"),
            }
        )

    for item in (evidence_matrix or {}).get("items", []) if isinstance(evidence_matrix, dict) else []:
        if not isinstance(item, dict):
            continue
        status = _as_text(item.get("status"))
        item_type = _as_text(item.get("type"))
        if status not in {"missing", "risk"}:
            continue
        add_gap(
            {
                "id": item.get("id"),
                "source": "condition" if item_type == "condition" else "policy_material",
                "item_type": item_type,
                "requirement": item.get("requirement"),
                "status": status,
                "status_label": item.get("status_label"),
                "reason": item.get("evidence") or item.get("status_label"),
                "suggested_material": _suggest_material_for_field(_as_text(item.get("requirement")), _as_text(item.get("action"))),
                "action": item.get("action"),
                "matched_material_id": item.get("matched_material_id"),
                "matched_material_name": item.get("matched_material_name"),
            }
        )

    for item in (field_evidence_matrix or {}).get("items", []) if isinstance(field_evidence_matrix, dict) else []:
        if not isinstance(item, dict):
            continue
        status = _as_text(item.get("status"))
        feedback_status = _as_text(item.get("feedback_status"))
        material_state = _as_text(item.get("material_state"))
        if feedback_status == "not_required":
            continue
        if status not in {"missing", "needs_confirm"} and feedback_status != "source_wrong":
            continue
        requirement = _as_text(item.get("field_label"))
        suggested_material = _as_text(item.get("suggested_material"))
        if material_state.startswith("uploaded") and feedback_status != "source_wrong":
            suggested_material = suggested_material or f"已找到候选材料：{_as_text(item.get('source_material_name') or item.get('source_name'))}，请核对能否作为该字段依据。"
        add_gap(
            {
                "id": item.get("id"),
                "source": "field_evidence",
                "requirement": requirement,
                "status": status or "missing",
                "status_label": item.get("status_label"),
                "reason": item.get("evidence"),
                "suggested_material": suggested_material or _suggest_material_for_field(requirement, _as_text(item.get("evidence"))),
                "action": item.get("action") or "补充该字段对应证明后重新执行智能填表。",
                "field_label": item.get("field_label"),
                "target_id": item.get("target_id"),
                "matched_material_id": item.get("source_material_id"),
                "matched_material_name": item.get("source_material_name") or item.get("source_name"),
            }
        )

    gap_items.sort(key=lambda item: (int(item.get("priority") or 9), _as_text(item.get("requirement"))))
    sections: list[dict[str, Any]] = []
    for category, meta in MATERIAL_GAP_CATEGORY_META.items():
        items = [item for item in gap_items if item.get("category") == category]
        sections.append(
            {
                "category": category,
                "label": meta["label"],
                "description": meta["description"],
                "priority": meta["priority"],
                "count": len(items),
                "items": items[:8],
            }
        )

    summary = {
        "total": len(gap_items),
        "qualification": sum(1 for item in gap_items if item.get("category") == "qualification"),
        "required": sum(1 for item in gap_items if item.get("category") == "required"),
        "field_evidence": sum(1 for item in gap_items if item.get("category") == "field_evidence"),
        "conditional": sum(1 for item in gap_items if item.get("category") == "conditional"),
        "high_priority": sum(1 for item in gap_items if item.get("category") in {"qualification", "required"}),
    }

    matrix_policy_id = (evidence_matrix or {}).get("policy_id") if isinstance(evidence_matrix, dict) else None
    matrix_policy_title = (evidence_matrix or {}).get("policy_title") if isinstance(evidence_matrix, dict) else None

    return {
        "policy_id": top.get("policy_id") or matrix_policy_id,
        "policy_title": top.get("title") or matrix_policy_title,
        "summary": summary,
        "sections": sections,
        "items": gap_items[:40],
    }


def _evidence_matrix(
    *,
    recommendations: list[dict],
    materials: list[Material],
    gap_analysis: dict | None,
) -> dict:
    top = recommendations[0] if recommendations else {}
    material_rows = _material_source_detail_rows(materials)
    requirements = _policy_material_requirements_for_matrix(recommendations, gap_analysis)
    _, risk_rows = _gap_analysis_gap_rows(gap_analysis)

    items: list[dict[str, Any]] = []
    for index, requirement in enumerate(requirements, start=1):
        if _is_internal_requirement_placeholder(requirement):
            continue
        requirement = _humanize_requirement_text(requirement)
        if _is_form_template_requirement(requirement):
            items.append(
                {
                    "id": f"material-{index}",
                    "type": "form_flow",
                    "requirement": requirement,
                    "status": "form_flow",
                    "status_label": "不是上传项",
                    "matched_material_id": None,
                    "matched_material_name": None,
                    "evidence": "通常由系统生成、官网下载模板填写，或在官网申报后在线打印。",
                    "confidence": 0.9,
                    "action": "进入申报表智能填写或官网填报流程，不要作为企业证明材料重复上传。",
                }
            )
            continue

        matched = _best_material_detail_match(requirement, material_rows)
        if matched:
            evidence_terms = matched.get("evidence_terms") if isinstance(matched.get("evidence_terms"), list) else []
            items.append(
                {
                    "id": f"material-{index}",
                    "type": "material",
                    "requirement": requirement,
                    "status": "covered",
                    "status_label": "已有佐证",
                    "matched_material_id": matched.get("material_id"),
                    "matched_material_name": matched.get("file_name") or matched.get("source_name"),
                    "evidence": "；".join([_as_text(item) for item in evidence_terms[:3] if _as_text(item)])
                    or _as_text(matched.get("source_name") or matched.get("file_name")),
                    "confidence": 0.82,
                    "action": "优先使用该材料作为填表和预审证据；若核验未通过，再补传更清晰版本。",
                }
            )
        else:
            items.append(
                {
                    "id": f"material-{index}",
                    "type": "material",
                    "requirement": requirement,
                    "status": "missing",
                    "status_label": "需要上传/整理",
                    "matched_material_id": None,
                    "matched_material_name": None,
                    "evidence": "",
                    "confidence": 0.65,
                    "action": "上传对应证明材料，或在企业画像中补充能证明该项的结构化事实。",
                }
            )

    for index, risk in enumerate(risk_rows[:6], start=1):
        if risk.startswith("未识别到明确"):
            continue
        items.append(
            {
                "id": f"condition-{index}",
                "type": "condition",
                "requirement": risk,
                "status": "risk",
                "status_label": "需人工确认",
                "matched_material_id": None,
                "matched_material_name": None,
                "evidence": "",
                "confidence": 0.55,
                "action": "这属于资格/条件判断，不一定通过上传单个材料解决；需要结合企业画像、承诺或主管部门证明复核。",
            }
        )

    summary = {
        "total": len(items),
        "covered": sum(1 for item in items if item["status"] == "covered"),
        "missing": sum(1 for item in items if item["status"] == "missing"),
        "form_flow": sum(1 for item in items if item["status"] == "form_flow"),
        "risk": sum(1 for item in items if item["status"] == "risk"),
    }
    return {
        "policy_id": top.get("policy_id"),
        "policy_title": top.get("title"),
        "summary": summary,
        "items": items[:24],
    }


async def _load_current_application(
    db: AsyncSession,
    *,
    current_user: User,
    enterprise: Enterprise | None,
    recommendations: list[dict],
    session_context: dict | None,
) -> Application | None:
    if not enterprise:
        return None

    session_context = session_context if isinstance(session_context, dict) else {}
    application_id = _as_text(session_context.get("application_id"))
    if application_id:
        return (
            await db.execute(
                select(Application).where(
                    Application.id == application_id,
                    Application.user_id == current_user.id,
                    Application.entity_id == enterprise.id,
                    Application.entity_type == "enterprise",
                )
            )
        ).scalar_one_or_none()

    top = recommendations[0] if recommendations else {}
    policy_id = _as_text(session_context.get("current_policy_id") or top.get("policy_id"))
    if not policy_id:
        return None

    return (
        await db.execute(
            select(Application)
            .where(
                Application.user_id == current_user.id,
                Application.entity_id == enterprise.id,
                Application.entity_type == "enterprise",
                Application.policy_id == policy_id,
            )
            .order_by(desc(Application.updated_at), desc(Application.created_at))
        )
    ).scalars().first()


def _latest_filled_form(application: Application | None) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if not application or not isinstance(application.material_package, dict):
        return None, {}
    rows = application.material_package.get("filled_forms")
    if not isinstance(rows, list):
        return None, {}
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        report = row.get("evidence_report") if isinstance(row.get("evidence_report"), dict) else {}
        return row, report
    return None, {}


def _field_label(row: dict[str, Any]) -> str:
    return _as_text(row.get("field_label") or row.get("raw_label") or row.get("label") or "申请表字段")


def _suggest_material_for_field(label: str, reason: str = "") -> str:
    text = f"{label} {reason}"
    if re.search(r"企业名称|统一社会信用代码|信用代码|营业执照|注册|住所|地址|法人|法定代表人|注册资本|成立", text):
        return "上传营业执照或企业登记信息凭证；若已上传，请确认 OCR/核验结果可读。"
    if re.search(r"社保|员工|职工|从业|人数|参保|研发人员", text):
        return "上传社保缴纳证明、员工花名册或从业/研发人员统计证明。"
    if re.search(r"财务|报表|审计|收入|利润|纳税|税控|资产|负债|研发费用|研发投入|加计扣除|A107012", text):
        return "上传近三年财务报表、上年度审计报告、研发费用加计扣除明细表（A107012）或最近一期财务报表。"
    if re.search(r"知识产权|专利|软著|商标|著作权", text):
        return "上传知识产权证书、专利/软著清单或相关权属证明。"
    if re.search(r"产品|服务|主营|主导|细分市场|市场占有|客户|案例|项目", text):
        return "上传主营产品说明、项目介绍、客户案例、合同/验收材料或市场占有率证明。"
    if re.search(r"LOGO|logo|照片|图片|经营场所|办公场所|厂房|场地", text):
        return "上传企业 LOGO、经营场所照片、主导产品照片或网页截图。"
    if re.search(r"质量|安全|环保|环境|污染|偷漏税|违法|违规|信用|异常|失信", text):
        return "通常可用合规经营承诺、信用查询结果或主管部门证明佐证；官方另有要求时再补专项证明。"
    if re.search(r"承诺|声明|真实性|盖章", text):
        return "上传真实性声明、承诺书或按官方模板盖章后的文件。"
    return "上传能证明该字段事实的对应材料，或先在企业画像中补充结构化信息。"


def _material_status_label(status: str) -> str:
    if status == "passed":
        return "已核验"
    if status in {"reviewing", "ocr_processing"}:
        return "核验中"
    if status in {"failed", "rejected"}:
        return "核验未通过"
    if status in {"uploaded", "none", ""}:
        return "已上传待核验"
    return status


def _field_material_candidate(
    label: str,
    reason: str,
    material_rows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    search_text = " ".join(part for part in [label, reason, _suggest_material_for_field(label, reason)] if part)
    return _best_material_detail_match(search_text, material_rows) or _best_material_detail_match(label, material_rows)


def _apply_material_candidate(
    item: dict[str, Any],
    candidate: dict[str, Any] | None,
    *,
    missing_hint: str,
) -> dict[str, Any]:
    if not candidate:
        item["material_state"] = "missing"
        item["suggested_upload"] = True
        return item

    review_status = _as_text(candidate.get("review_status") or "none")
    file_name = _as_text(candidate.get("file_name"))
    source_name = _as_text(candidate.get("source_name") or file_name)
    item["source_material_id"] = _as_text(candidate.get("material_id"))
    item["source_material_name"] = source_name
    item["source_material_file_name"] = file_name
    item["source_material_status"] = review_status
    item["source_material_status_label"] = _material_status_label(review_status)
    item["source_evidence_terms"] = candidate.get("evidence_terms") if isinstance(candidate.get("evidence_terms"), list) else []
    if not _as_text(item.get("source_name")):
        item["source_name"] = source_name
    if not _as_text(item.get("source_type")) or item.get("source_type") == "none":
        item["source_type"] = "uploaded_material_candidate"

    if review_status == "passed":
        item["material_state"] = "uploaded_verified"
        item["suggested_upload"] = False
        item["suggested_material"] = ""
        item["action"] = "已找到可用上传材料，请核对字段值和证据片段；确认无误后可作为填报依据。"
    else:
        item["material_state"] = "uploaded_unverified"
        item["suggested_upload"] = False
        item["suggested_material"] = f"已找到候选材料：{source_name or file_name}；请核对是否能证明该字段，必要时重新核验或补传更清晰材料。"
        item["action"] = "先核对候选材料是否对应；若不对应，再按建议补传材料。"
    if not _as_text(item.get("evidence")):
        terms = item.get("source_evidence_terms") or []
        item["evidence"] = "；".join(_as_text(term) for term in terms[:3] if _as_text(term)) or missing_hint
    return item


def _field_evidence_matrix(
    *,
    application: Application | None,
    recommendations: list[dict],
    materials: list[Material],
) -> dict | None:
    form, report = _latest_filled_form(application)
    if not form:
        return None

    top = recommendations[0] if recommendations else {}
    material_rows = _material_source_detail_rows(materials)
    filled_rows = report.get("filled_fields") if isinstance(report.get("filled_fields"), list) else form.get("filled_fields")
    confirm_rows = report.get("need_user_confirm_fields") if isinstance(report.get("need_user_confirm_fields"), list) else form.get("need_user_confirm_fields")
    placeholder_rows = report.get("placeholder_fields") if isinstance(report.get("placeholder_fields"), list) else []
    skipped_rows = report.get("skipped_fields") if isinstance(report.get("skipped_fields"), list) else []
    unplanned_rows = report.get("unplanned_fields") if isinstance(report.get("unplanned_fields"), list) else []
    pending_rows = report.get("pending_fields") if isinstance(report.get("pending_fields"), list) else []
    raw_feedback_rows = application.material_package.get("field_evidence_feedback") if application and isinstance(application.material_package, dict) else []
    feedback_rows = [row for row in raw_feedback_rows if isinstance(row, dict)] if isinstance(raw_feedback_rows, list) else []
    latest_feedback_by_key: dict[str, dict[str, Any]] = {}
    for row in feedback_rows:
        for key in (_as_text(row.get("target_id")), _as_text(row.get("field_label"))):
            if key:
                latest_feedback_by_key[key] = row

    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_item(item: dict[str, Any]) -> None:
        key = "|".join(
            [
                _as_text(item.get("target_id")),
                _as_text(item.get("field_label")),
                _as_text(item.get("status")),
                _as_text(item.get("value")),
            ]
        )
        if key in seen:
            return
        seen.add(key)
        feedback = None
        for feedback_key in (_as_text(item.get("target_id")), _as_text(item.get("field_label"))):
            if feedback_key and latest_feedback_by_key.get(feedback_key):
                feedback = latest_feedback_by_key[feedback_key]
                break
        if feedback:
            item["feedback_status"] = _as_text(feedback.get("status"))
            item["feedback_note"] = _as_text(feedback.get("note"))
            item["feedback_created_at"] = _as_text(feedback.get("created_at"))
        items.append(item)

    for index, row in enumerate(filled_rows if isinstance(filled_rows, list) else [], start=1):
        if not isinstance(row, dict):
            continue
        label = _field_label(row)
        action = _as_text(row.get("action"))
        try:
            inserted_images_count = int(row.get("inserted_images_count") or 0)
        except (TypeError, ValueError):
            inserted_images_count = 0
        is_image = action == "insert_image" or inserted_images_count > 0
        reason = _as_text(row.get("evidence") or row.get("source_name"))
        item = {
            "id": f"field-filled-{index}",
            "target_id": row.get("target_id"),
            "field_label": label,
            "status": "image" if is_image else "located",
            "status_label": "图片已定位" if is_image else "已定位来源",
            "value": _as_text(row.get("value")),
            "source_type": _as_text(row.get("source_type") or "none"),
            "source_name": _as_text(row.get("source_name")),
            "evidence": _as_text(row.get("evidence")),
            "confidence": row.get("confidence") if isinstance(row.get("confidence"), (int, float)) else None,
            "suggested_material": "",
            "material_state": "",
            "suggested_upload": False,
            "action": "请核对该字段值、来源材料和证据片段；确认无误后可作为正式填报依据。",
        }
        candidate = _field_material_candidate(label, reason, material_rows)
        if candidate:
            item = _apply_material_candidate(item, candidate, missing_hint=reason)
            if item.get("material_state") == "uploaded_unverified" and item.get("status") == "located":
                item["status"] = "needs_confirm"
                item["status_label"] = "来源待核验"
        add_item(item)

    pending_candidates: list[Any] = []
    for rows in (confirm_rows, placeholder_rows, skipped_rows, unplanned_rows, pending_rows):
        if isinstance(rows, list):
            pending_candidates.extend(rows)

    for index, row in enumerate(pending_candidates, start=1):
        if not isinstance(row, dict):
            continue
        label = _field_label(row)
        reason = _as_text(row.get("review_reason") or row.get("reason") or row.get("evidence"))
        value = _as_text(row.get("value"))
        status = "needs_confirm" if value and "待补充" not in value else "missing"
        item = {
            "id": f"field-pending-{index}",
            "target_id": row.get("target_id"),
            "field_label": label,
            "status": status,
            "status_label": "待用户确认" if status == "needs_confirm" else "缺少可填依据",
            "value": value,
            "source_type": _as_text(row.get("source_type") or "none"),
            "source_name": _as_text(row.get("source_name")),
            "evidence": reason,
            "confidence": row.get("confidence") if isinstance(row.get("confidence"), (int, float)) else None,
            "suggested_material": _suggest_material_for_field(label, reason),
            "material_state": "missing",
            "suggested_upload": True,
            "action": "补充或确认该字段后重新执行智能填表。",
        }
        candidate = _field_material_candidate(label, reason, material_rows)
        if candidate:
            item["status"] = "needs_confirm"
            item["status_label"] = "已有候选材料"
            item = _apply_material_candidate(item, candidate, missing_hint=reason)
        add_item(item)

    form_analysis = _as_dict(report.get("form_analysis"))
    image_targets = form_analysis.get("image_targets") if isinstance(form_analysis.get("image_targets"), list) else []
    existing_item_keys = {
        key
        for item in items
        for key in (_as_text(item.get("target_id")), _as_text(item.get("field_label")))
        if key
    }
    for index, row in enumerate(image_targets, start=1):
        if not isinstance(row, dict):
            continue
        label = _field_label(row)
        target_id = _as_text(row.get("target_id"))
        if (target_id and target_id in existing_item_keys) or (label and label in existing_item_keys):
            continue
        reason = _as_text(row.get("row_context"))
        item = {
            "id": f"field-image-missing-{index}",
            "target_id": row.get("target_id"),
            "field_label": label,
            "status": "missing",
            "status_label": "图片待上传",
            "value": "",
            "source_type": "none",
            "source_name": "",
            "evidence": reason,
            "confidence": None,
            "suggested_material": _suggest_material_for_field(label, reason),
            "material_state": "missing",
            "suggested_upload": True,
            "action": "上传对应图片后重新执行智能填表，系统会优先插入到该字段。",
        }
        candidate = _field_material_candidate(label, reason, material_rows)
        if candidate:
            item["status"] = "needs_confirm"
            item["status_label"] = "图片候选已上传"
            item = _apply_material_candidate(item, candidate, missing_hint=reason)
        add_item(item)

    summary = {
        "total": len(items),
        "located": sum(1 for item in items if item["status"] in {"located", "image"}),
        "missing": sum(1 for item in items if item["status"] == "missing"),
        "needs_confirm": sum(1 for item in items if item["status"] == "needs_confirm"),
        "image": sum(1 for item in items if item["status"] == "image"),
        "uploaded_candidates": sum(1 for item in items if item.get("material_state") in {"uploaded_verified", "uploaded_unverified"}),
    }
    return {
        "application_id": application.id if application else None,
        "policy_id": top.get("policy_id") or (application.policy_id if application else None),
        "policy_title": top.get("title"),
        "template_title": _as_text(form.get("template_title")),
        "message": _as_text(form.get("message")),
        "summary": summary,
        "feedback_count": len(feedback_rows),
        "items": items[:80],
    }


POLICY_QUERY_KEYWORDS = [
    "专精特新",
    "小巨人",
    "高新技术",
    "科技型",
    "创新型",
    "中小企业",
    "人工智能",
    "智能网联",
    "自动驾驶",
    "数字化",
    "首台套",
    "研发",
    "算力",
    "软件",
]

REGION_QUERY_KEYWORDS = [
    "上海",
    "上海市",
    "重庆",
    "重庆市",
    "北京",
    "北京市",
    "深圳",
    "深圳市",
    "苏州",
    "苏州市",
    "江苏",
    "江苏省",
]


def _extract_policy_query_terms(message: str) -> list[str]:
    text = _as_text(message)
    if not text:
        return []

    terms: list[str] = []
    for keyword in REGION_QUERY_KEYWORDS + POLICY_QUERY_KEYWORDS:
        if keyword in text:
            terms.append(keyword)

    quoted = re.findall(r"[《「“\"]([^》」”\"]{2,80})[》」”\"]", text)
    terms.extend(quoted)

    # Keep the query narrow. Generic words like “政策/申报/材料” should not steer ranking.
    generic = {
        "政策",
        "申报",
        "申请",
        "材料",
        "资料",
        "上传",
        "办理",
        "怎么",
        "什么",
        "哪些",
    }
    cleaned: list[str] = []
    for term in _unique(terms):
        item = term.strip()
        if item in generic:
            continue
        # Prefer the shorter region token so “上海市” and “上海” do not double count.
        if item.endswith("市") and item[:-1] in terms:
            continue
        if item.endswith("省") and item[:-1] in terms:
            continue
        cleaned.append(item)
    return cleaned[:6]


def _policy_search_text(policy: Policy) -> str:
    parts = [
        policy.title,
        policy.policy_number,
        policy.issuing_authority,
        policy.region,
        policy.level,
        policy.policy_type,
        policy.support_domain,
        policy.applicable_target,
        policy.department_category,
        _compact_json_text(policy.classification, 400),
        _compact_json_text(policy.conditions, 600),
        _compact_json_text(policy.prerequisites, 600),
        _compact_json_text(policy.materials_required, 600),
        policy.original_text[:1200] if policy.original_text else "",
        policy.interpretation[:800] if policy.interpretation else "",
    ]
    return "\n".join(_as_text(part) for part in parts if _as_text(part))


def _policy_query_score(policy: Policy, terms: list[str]) -> int:
    if not terms:
        return 0

    title = _as_text(policy.title)
    region = _as_text(policy.region)
    authority = _as_text(policy.issuing_authority)
    full_text = _policy_search_text(policy)

    matched: set[str] = set()
    score = 0
    for term in terms:
        if term in title:
            matched.add(term)
            score += 12
        elif term in region:
            matched.add(term)
            score += 8
        elif term in authority:
            matched.add(term)
            score += 5
        elif term in full_text:
            matched.add(term)
            score += 2

    region_terms = [term for term in terms if term in REGION_QUERY_KEYWORDS]
    if region_terms and not any(term in (region + title + authority + full_text) for term in region_terms):
        return 0

    # When the user names multiple concrete terms, require all of them. This prevents
    # “上海专精特新” from falling back to unrelated high-score policies.
    if len(terms) >= 2 and len(matched) < len(terms):
        return 0
    return score


def _mark_targeted_recommendation(item: dict, terms: list[str]) -> dict:
    reasons = item.get("reasons") if isinstance(item.get("reasons"), list) else []
    reason = f"已根据你的问题关键词（{'、'.join(terms)}）锁定该政策。"
    item["reasons"] = _unique([reason, *[str(x) for x in reasons]])[:4]
    item["query_matched_keywords"] = terms
    return item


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


def _enterprise_region_profile_text(enterprise: Enterprise) -> str:
    parts = [
        enterprise.name,
        enterprise.credit_code,
        enterprise.basic_info,
        enterprise.operation_data,
        enterprise.certifications,
        enterprise.general_compliance,
        enterprise.opc_info,
        enterprise.implicit_tags,
    ]
    return "\n".join(_as_text(part) for part in parts if _as_text(part))


def _material_region_fallback_text(materials: list[Material]) -> str:
    parts: list[str] = []
    for material in materials:
        parts.extend(
            [
                material.file_name,
                material.category,
                material.material_type,
                material.ocr_content[:1200] if material.ocr_content else "",
                material.extracted_data,
            ]
        )
    return "\n".join(_as_text(part) for part in parts if _as_text(part))


async def _load_recommendations(
    db: AsyncSession,
    *,
    current_user: User,
    enterprise: Enterprise,
    materials: list[Material],
    message: str = "",
    context: dict | None = None,
    intent_code: str = "",
) -> list[dict]:
    query_terms = _extract_policy_query_terms(message)
    enterprise_regions = extract_enterprise_regions(
        _enterprise_region_profile_text(enterprise),
        _material_region_fallback_text(materials),
    )

    def policy_region_allowed(policy: Policy) -> bool:
        return policy_region_allows(policy.region, _policy_search_text(policy), enterprise_regions)

    context_policy_id = ""
    if isinstance(context, dict):
        context_policy_id = _as_text(context.get("current_policy_id") or context.get("policy_id"))
    should_pin_context_policy = (
        intent_code in {"material_gap", "application_plan", "graph_relation"}
        or any(term in message for term in ["这个政策", "当前政策", "这条政策", "该政策", "这个申报"])
    )
    rows = (
        await db.execute(
            select(MatchResult, Policy)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(MatchResult.user_id == current_user.id, MatchResult.entity_id == enterprise.id)
            .order_by(desc(MatchResult.match_score), desc(MatchResult.calculated_at))
            .limit(30)
        )
    ).all()

    recommendations: list[dict] = []
    used_policy_ids: set[str] = set()

    if context_policy_id and should_pin_context_policy:
        policy = await db.get(Policy, context_policy_id)
        if policy and (not query_terms or _policy_query_score(policy, query_terms) > 0):
            match = (
                await db.execute(
                    select(MatchResult)
                    .where(
                        MatchResult.user_id == current_user.id,
                        MatchResult.entity_id == enterprise.id,
                        MatchResult.policy_id == policy.id,
                    )
                    .order_by(desc(MatchResult.calculated_at))
                    .limit(1)
                )
            ).scalar_one_or_none()
            item = _build_recommendation(policy, match, materials, enterprise_regions)
            item["reasons"] = _unique([
                "已根据当前页面选择的政策继续诊断。",
                *[str(x) for x in item.get("reasons", [])],
            ])[:4]
            item["context_policy_selected"] = True
            recommendations.append(item)
            used_policy_ids.add(policy.id)

    if query_terms:
        policies = (
            await db.execute(
                select(Policy)
                .where(Policy.status == "active")
                .order_by(desc(Policy.publish_date), desc(Policy.created_at))
                .limit(300)
            )
        ).scalars().all()
        scored = [
            (policy, _policy_query_score(policy, query_terms))
            for policy in policies
        ]
        targeted_policies = [
            policy
            for policy, score in sorted(scored, key=lambda item: item[1], reverse=True)
            if score > 0 and policy_region_allowed(policy)
        ]
        if targeted_policies:
            target_ids = [policy.id for policy in targeted_policies[:8]]
            target_match_rows = (
                await db.execute(
                    select(MatchResult)
                    .where(
                        MatchResult.user_id == current_user.id,
                        MatchResult.entity_id == enterprise.id,
                        MatchResult.policy_id.in_(target_ids),
                    )
                    .order_by(desc(MatchResult.calculated_at))
                )
            ).scalars().all()
            match_by_policy: dict[str, MatchResult] = {}
            for match in target_match_rows:
                if match.policy_id not in match_by_policy:
                    match_by_policy[match.policy_id] = match

            for policy in targeted_policies[:8]:
                if policy.id in used_policy_ids:
                    continue
                item = _build_recommendation(policy, match_by_policy.get(policy.id), materials, enterprise_regions)
                recommendations.append(_mark_targeted_recommendation(item, query_terms))
                used_policy_ids.add(policy.id)

    if recommendations:
        return recommendations[:8]

    if rows:
        for match, policy in rows:
            if policy.id in used_policy_ids:
                continue
            if not policy_region_allowed(policy):
                continue
            recommendations.append(_build_recommendation(policy, match, materials, enterprise_regions))
            used_policy_ids.add(policy.id)
            if len(recommendations) >= 8:
                break
        return recommendations[:8]

    policies = (
        await db.execute(
            select(Policy)
            .where(Policy.status == "active")
            .order_by(desc(Policy.publish_date), desc(Policy.created_at))
            .limit(50)
        )
    ).scalars().all()
    for policy in policies:
        if policy.id in used_policy_ids:
            continue
        if not policy_region_allowed(policy):
            continue
        recommendations.append(_build_recommendation(policy, None, materials, enterprise_regions))
        if len(recommendations) >= 8:
            break
    return recommendations[:8]


def _build_recommendation(
    policy: Policy,
    match: MatchResult | None,
    materials: list[Material],
    enterprise_regions: set[str] | None = None,
) -> dict:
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

    region_decision = policy_region_gate(policy.region, _policy_search_text(policy), enterprise_regions)
    if region_decision.scope == "project_location_based":
        if score is not None:
            score = min(score, 79.0)
        if status == "matched":
            status = "gap"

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


def _count_block_items(blocks: list[dict], title: str, empty_prefix: str) -> int:
    block = next((item for item in blocks if item.get("title") == title), {})
    rows = block.get("items") if isinstance(block.get("items"), list) else []
    if rows and _as_text(rows[0]).startswith(empty_prefix):
        return 0
    return len(rows)


def _application_context_snapshot(
    *,
    session_context: dict | None,
    enterprise: Enterprise | None,
    materials: list[Material],
    recommendations: list[dict],
) -> dict:
    session_context = session_context if isinstance(session_context, dict) else {}
    top = recommendations[0] if recommendations else {}
    return {
        "source": session_context.get("source"),
        "enterprise_id": enterprise.id if enterprise else None,
        "enterprise_name": enterprise.name if enterprise else None,
        "current_policy_id": session_context.get("current_policy_id") or top.get("policy_id"),
        "current_policy_title": session_context.get("current_policy_title") or top.get("title"),
        "selected_requirement_text": session_context.get("selected_requirement_text"),
        "application_id": session_context.get("application_id"),
        "material_count": len(materials),
        "candidate_policy_count": len(recommendations),
    }


def _agent_execution_chain(
    *,
    message: str,
    plan: dict,
    enterprise: Enterprise | None,
    materials: list[Material],
    recommendations: list[dict],
    gap_analysis: dict | None,
    analysis_blocks: list[dict],
    evidence_matrix: dict | None,
    field_evidence_matrix: dict | None,
    material_gap_matrix: dict | None,
    final_answer_fallback: bool,
    session_context: dict | None,
    model_name: str | None,
) -> list[dict[str, Any]]:
    context = _application_context_snapshot(
        session_context=session_context,
        enterprise=enterprise,
        materials=materials,
        recommendations=recommendations,
    )
    top = recommendations[0] if recommendations else {}
    material_need_count = _count_block_items(analysis_blocks, "确实需要补的材料", "暂未识别")
    covered_count = _count_block_items(analysis_blocks, "已有材料可佐证", "当前材料库没有")
    form_flow_count = _count_block_items(analysis_blocks, "不是上传项", "未识别到")
    risk_count = _count_block_items(analysis_blocks, "条件/资格风险", "未识别到明确")
    evidence_summary = evidence_matrix.get("summary", {}) if isinstance(evidence_matrix, dict) else {}
    field_summary = field_evidence_matrix.get("summary", {}) if isinstance(field_evidence_matrix, dict) else {}
    material_gap_summary = material_gap_matrix.get("summary", {}) if isinstance(material_gap_matrix, dict) else {}
    tool_names = [item.get("tool") for item in plan.get("tool_plan", []) if isinstance(item, dict)]

    return [
        {
            "id": "planner",
            "name": "规划 Agent",
            "role": "理解问题并规划工具",
            "status": "done",
            "model": model_name,
            "input": message,
            "output": f"识别为「{plan['intent']['label']}」，计划工具：{', '.join(tool_names) or '无需工具'}",
        },
        {
            "id": "context",
            "name": "申报上下文 Agent",
            "role": "锁定企业、当前政策和申报记录",
            "status": "done" if enterprise and context.get("current_policy_id") else "partial",
            "model": "local_database",
            "input": context,
            "output": (
                f"当前政策：{context.get('current_policy_title') or '未锁定'}；"
                f"企业：{context.get('enterprise_name') or '未读取'}；材料 {len(materials)} 份"
            ),
        },
        {
            "id": "policy_locator",
            "name": "政策定位 Agent",
            "role": "按当前政策或关键词收窄候选",
            "status": "done" if recommendations else "empty",
            "model": "local_database",
            "input": {
                "current_policy_id": context.get("current_policy_id"),
                "query_keywords": _extract_policy_query_terms(message),
            },
            "output": f"锁定《{top.get('title') or '未命中政策'}》，候选 {len(recommendations)} 条",
        },
        {
            "id": "material_reader",
            "name": "材料理解 Agent",
            "role": "读取上传材料和结构化事实",
            "status": "done" if materials else "empty",
            "model": "local_database",
            "input": f"{len(materials)} 份材料",
            "output": f"抽取可用佐证 {len(_material_evidence(materials))} 条",
        },
        {
            "id": "evidence_matcher",
            "name": "证据匹配 Agent",
            "role": "把材料映射到政策材料和条件",
            "status": "done" if recommendations else "empty",
            "model": "rule+llm_context",
            "input": {
                "policy_materials": (top.get("required_materials") or [])[:8],
                "materials": _material_names(materials)[:8],
            },
            "output": (
                f"已有佐证 {evidence_summary.get('covered', covered_count)} 项，"
                f"确实待补 {evidence_summary.get('missing', material_need_count)} 项，"
                f"非上传项 {evidence_summary.get('form_flow', form_flow_count)} 项；"
                f"分类缺口 {material_gap_summary.get('total', 0)} 项"
            ),
        },
        {
            "id": "gap_diagnoser",
            "name": "缺口诊断 Agent",
            "role": "区分材料缺口、资格风险和流程项",
            "status": "done" if gap_analysis or analysis_blocks else "empty",
            "model": "local_database",
            "input": f"结构化缺口 {len((gap_analysis or {}).get('blockers', []))} 项",
            "output": (
                f"资格/前提 {material_gap_summary.get('qualification', 0)} 项，"
                f"官方必交 {material_gap_summary.get('required', 0)} 项，"
                f"字段佐证 {material_gap_summary.get('field_evidence', 0)} 项，"
                f"条件/附加 {material_gap_summary.get('conditional', 0)} 项"
            ),
        },
        {
            "id": "form_agent",
            "name": "申报表填写 Agent",
            "role": "使用已确认事实填写官网表格",
            "status": "done" if field_summary.get("total") else ("ready" if context.get("application_id") else "pending"),
            "model": "application_form_agent",
            "input": context.get("application_id") or "尚未创建申报材料包",
            "output": (
                f"已定位字段 {field_summary.get('located', 0)} 项，缺失字段 {field_summary.get('missing', 0)} 项，待确认 {field_summary.get('needs_confirm', 0)} 项。"
                if field_summary.get("total")
                else "可在右侧点击智能填表；填表结果会继续展示字段证据和待确认项。"
            ),
        },
        {
            "id": "reviewer",
            "name": "复核反馈 Agent",
            "role": "生成面向用户的结论和下一步",
            "status": "fallback" if final_answer_fallback else "done",
            "model": model_name,
            "input": "工具结果 + 诊断分块",
            "output": "已生成最终答复；后续用户修改和上传材料应回写到企业画像/申报记录。",
        },
    ]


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

    required_materials = policy_materials[:]
    if not required_materials and recommendations:
        required_materials = [_as_text(item) for item in recommendations[0].get("required_materials") or [] if _as_text(item)]
    if not required_materials:
        required_materials = blocker_material_rows

    covered_rows, missing_rows, form_rows = _classify_material_requirements(required_materials, materials)

    if not missing_rows and not required_materials:
        for item in recommendations:
            gaps = item.get("gap_items") or []
            if gaps:
                for gap in gaps[:4]:
                    material_name = _as_text(gap.get("required") or gap.get("gap_desc"))
                    suggestion = _as_text(gap.get("suggestion"))
                    if material_name and not _is_form_template_requirement(material_name):
                        missing_rows.append(f"{material_name}：{suggestion or '补充对应证明材料'}")
            else:
                for missing in (item.get("missing_materials") or [])[:4]:
                    if _is_form_template_requirement(missing):
                        form_rows.append(f"{missing}：属于申报表/网报流程项，通常由系统生成或官网填报，不建议当作上传材料。")
                    else:
                        missing_rows.append(f"{missing}：上传或整理该项申报材料")
            if len(missing_rows) >= 8:
                break

    if not missing_rows:
        missing_rows = ["暂未识别到必须新上传的材料。建议先检查已上传材料是否通过核验，再进入申报中心做材料包预审。"]

    if not covered_rows:
        covered_rows = ["当前材料库没有识别到可直接复用的强佐证。"]

    if not form_rows:
        form_rows = ["未识别到需要从上传清单中剔除的申报表/网报流程项。"]

    if not risk_rows:
        risk_rows = ["未识别到明确的条件/资格风险；这不代表可以直接提交，仍需以政策原文和申报系统为准。"]

    next_actions = []
    if isinstance(gap_analysis, dict) and isinstance(gap_analysis.get("next_actions"), list):
        next_actions = [_as_text(item) for item in gap_analysis["next_actions"] if _as_text(item)]

    return [
        {
            "title": "材料结论",
            "items": [
                f"确实需要上传/整理：{0 if missing_rows and missing_rows[0].startswith('暂未识别') else len(missing_rows)} 项",
                f"已有材料可佐证：{0 if covered_rows and covered_rows[0].startswith('当前材料库没有') else len(covered_rows)} 项",
                f"申报表/网报类不作为上传项：{0 if form_rows and form_rows[0].startswith('未识别到') else len(form_rows)} 项",
                f"条件/资格风险：{0 if risk_rows and risk_rows[0].startswith('未识别到明确') else len(risk_rows)} 项",
                "说明：缺材料、缺条件、缺申报表模板是三件事；不要把官网申报表当成企业证明材料重复上传。",
            ],
        },
        {
            "title": "确实需要补的材料",
            "items": missing_rows[:8],
        },
        {
            "title": "已有材料可佐证",
            "items": covered_rows[:8],
        },
        {
            "title": "不是上传项",
            "items": form_rows[:6],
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
        material_block = next((block for block in blocks if block.get("title") == "确实需要补的材料"), {})
        covered_block = next((block for block in blocks if block.get("title") == "已有材料可佐证"), {})
        form_block = next((block for block in blocks if block.get("title") == "不是上传项"), {})
        risk_block = next((block for block in blocks if block.get("title") == "条件/资格风险"), {})
        material_items = material_block.get("items") or []
        covered_items = covered_block.get("items") or []
        form_items = form_block.get("items") or []
        risk_items = risk_block.get("items") or []
        material_count = 0 if material_items and material_items[0].startswith("暂未识别") else len(material_items)
        covered_count = 0 if covered_items and covered_items[0].startswith("当前材料库没有") else len(covered_items)
        form_count = 0 if form_items and form_items[0].startswith("未识别到") else len(form_items)
        risk_count = 0 if risk_items and risk_items[0].startswith("未识别到明确") else len(risk_items)
        first_items = material_items[:3]
        return (
            f"{profile}针对当前政策《{top['title']}》，我把问题拆成三类："
            f"确实需要上传/整理 {material_count} 项，已有材料可佐证 {covered_count} 项，"
            f"申报表/网报类不作为上传项 {form_count} 项，条件/资格风险 {risk_count} 项。"
            f"{'建议先补：' + '；'.join(first_items) if material_count else '当前没有识别到必须新上传的材料，先做材料核验和申报表预审。'}"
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
    diagnostic_blocks: list[dict] | None = None,
    evidence_matrix: dict | None = None,
    field_evidence_matrix: dict | None = None,
    material_gap_matrix: dict | None = None,
) -> dict:
    prompt = {
        "user_message": message,
        "intent": plan["intent"],
        "agent_goal": plan.get("agent_goal"),
        "tool_plan": plan.get("tool_plan", []),
        "tool_results": tool_payload,
        "diagnostic_blocks": diagnostic_blocks or [],
        "evidence_matrix": evidence_matrix or {},
        "field_evidence_matrix": field_evidence_matrix or {},
        "material_gap_matrix": material_gap_matrix or {},
        "requirements": [
            "如果用户问缺什么材料、该上传什么，必须优先引用 material_gap_matrix，并按资格/前提材料、官方必交材料、申请表字段佐证、条件/附加材料四类说明。",
            "如果用户问申请表中哪些信息缺失、哪些已填有依据，必须优先引用 field_evidence_matrix：已定位字段说明来源和证据，缺失字段说明建议上传材料。",
            "如果 field_evidence_matrix.items 中存在 feedback_status，说明用户已经纠偏，后续回答必须优先尊重该反馈，不要继续沿用被标记为来源不对或无需填写的结论。",
            "你是政策申报智能体，不是普通聊天机器人。",
            "必须基于 tool_results 回答，不要编造政策、材料、分数或图谱关系。",
            "用户只是问候时，简短回应并说明你能处理的申报任务。",
            "如果工具结果不足，直接说明缺什么数据，并给下一步动作。",
            "回答要像申报顾问：先给结论，再给依据，再给下一步。",
            "材料缺口必须区分：确实需要上传/整理、已有材料可佐证、申报表/网报流程项、条件/资格风险。",
            "提醒用户上传的材料必须来自政策要求、资格/前提条件、申请表字段缺失或条件/附加项，不要把无关材料包装成政策必需材料。",
            "不要把官网申请表、申报表、网报打印件当成企业证明材料要求用户重复上传。",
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
    current_application: Application | None = None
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
            message=message,
            context=session.context if isinstance(session.context, dict) else context,
            intent_code=intent["code"],
        )
        agent_trace.append(
            {
                "stage": "tools",
                "status": "done",
                "model": "local_database",
                "summary": (
                    f"按当前页面政策《{(session.context or {}).get('current_policy_title')}》读取诊断对象 {len(recommendations)} 条"
                    if isinstance(session.context, dict) and session.context.get("current_policy_id")
                    else f"按用户关键词（{'、'.join(_extract_policy_query_terms(message))}）读取政策候选 {len(recommendations)} 条"
                    if _extract_policy_query_terms(message)
                    else f"读取政策候选 {len(recommendations)} 条"
                ),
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

    evidence_matrix = _evidence_matrix(
        recommendations=recommendations,
        materials=materials,
        gap_analysis=gap_analysis,
    ) if recommendations else None
    current_application = await _load_current_application(
        db,
        current_user=current_user,
        enterprise=enterprise,
        recommendations=recommendations,
        session_context=session.context if isinstance(session.context, dict) else context,
    )
    field_evidence_matrix = _field_evidence_matrix(
        application=current_application,
        recommendations=recommendations,
        materials=materials,
    )
    material_gap_matrix = _build_material_gap_matrix(
        recommendations=recommendations,
        evidence_matrix=evidence_matrix,
        field_evidence_matrix=field_evidence_matrix,
    ) if recommendations else None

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
                diagnostic_blocks=fallback_blocks,
                evidence_matrix=evidence_matrix,
                field_evidence_matrix=field_evidence_matrix,
                material_gap_matrix=material_gap_matrix,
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

    application_context = _application_context_snapshot(
        session_context=session.context if isinstance(session.context, dict) else context,
        enterprise=enterprise,
        materials=materials,
        recommendations=recommendations,
    )
    execution_chain = _agent_execution_chain(
        message=message,
        plan={**plan, "tool_plan": tool_plan},
        enterprise=enterprise,
        materials=materials,
        recommendations=recommendations,
        gap_analysis=gap_analysis,
        analysis_blocks=analysis_blocks,
        evidence_matrix=evidence_matrix,
        field_evidence_matrix=field_evidence_matrix,
        material_gap_matrix=material_gap_matrix,
        final_answer_fallback=final_answer_fallback,
        session_context=session.context if isinstance(session.context, dict) else context,
        model_name=model_name,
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
        "application_context": application_context,
        "agent_execution_chain": execution_chain,
        "evidence_matrix": evidence_matrix,
        "field_evidence_matrix": field_evidence_matrix,
        "material_gap_matrix": material_gap_matrix,
        "generated_at": datetime.utcnow().isoformat(),
    }

    session.context = {**(session.context or {}), "last_intent": intent["code"], "last_agent_answer": answer["content"]}
    db.add(ChatMessage(session_id=session.id, role="assistant", content=answer["content"], metadata_=answer))
    await db.commit()

    return {
        "session_id": session.id,
        "response": answer,
    }
