from datetime import datetime, timezone
import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import io

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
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
from app.schemas.application import (
    ApplicationCreate,
    ApplicationFormAnalyzeResponse,
    ApplicationFormFillRequest,
    ApplicationFormFillResponse,
    ApplicationMaterialGenerateRequest,
    ApplicationResponse,
    FieldEvidenceFeedbackRequest,
    FeedbackRequest,
)
from app.schemas.common import ResponseModel
from app.services.application_form_analyzer import analyze_application_form_template
from app.services.application_form_agent import OUTPUT_DIR, fill_policy_form_with_agent
from app.services.application_form_filler import ROOT_DIR, _find_template, _template_path
from app.services.material_group_review import build_material_group_review, format_material_group_source
from app.services.policy_agent import (
    _apply_material_candidate,
    _field_material_candidate,
    _material_source_detail_rows,
    _suggest_material_for_field,
)
from app.utils.policy_cleaning import clean_policy_text, clean_policy_title

router = APIRouter()
logger = logging.getLogger(__name__)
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


def _is_real_application_material_item(text: str) -> bool:
    normalized = re.sub(r"\s+", "", clean_policy_text(text) or "")
    if not normalized:
        return False
    material_terms = [
        "材料",
        "申请表",
        "申报表",
        "汇总表",
        "营业执照",
        "报表",
        "审计报告",
        "证明",
        "凭证",
        "声明",
        "承诺",
        "证书",
        "照片",
        "报告",
    ]
    return any(term in normalized for term in material_terms)


def _is_qualification_or_process_item(text: str) -> bool:
    normalized = re.sub(r"\s+", "", clean_policy_text(text) or "")
    if not normalized:
        return True
    if _is_real_application_material_item(normalized):
        return False
    process_or_qualification_terms = [
        "登记注册",
        "独立法人",
        "正常经营",
        "认定申报要求",
        "通过上海市企业服务云",
        "企业服务云",
        "网上填报",
        "在线填报",
        "申报入口",
        "按通知要求",
    ]
    if normalized in {"中小企业", "小微企业", "企业"}:
        return True
    return any(term in normalized for term in process_or_qualification_terms)


def _rows_to_material_specs(rows, *, category: str, required_only: bool = False) -> list[dict]:
    if not isinstance(rows, list):
        return []
    items: list[dict] = []
    for idx, row in enumerate(rows):
        if isinstance(row, str):
            text = row
            raw_id = None
        elif isinstance(row, dict):
            if required_only and row.get("required") is False:
                continue
            text = row.get("name") or row.get("title") or row.get("text") or row.get("description")
            raw_id = row.get("id")
        else:
            continue
        if text and _is_real_application_material_item(str(text)):
            items.append(
                {
                    "id": str(raw_id or f"{category}-{idx + 1}"),
                    "name": str(text),
                    "category": category,
                }
            )
    return items


def _policy_required_material_specs(policy: Policy) -> list[dict]:
    materials_required = policy.materials_required if isinstance(policy.materials_required, dict) else {}
    application_info = policy.application_info if isinstance(policy.application_info, dict) else {}
    attachments = application_info.get("attachments") if isinstance(application_info, dict) else None

    items: list[dict] = []
    for key in ("official_required", "officialRequired"):
        items.extend(_rows_to_material_specs(materials_required.get(key), category="official_required", required_only=True))

    templates = materials_required.get("templates") if isinstance(materials_required, dict) else None
    if isinstance(templates, list):
        for idx, template in enumerate(templates):
            if isinstance(template, str):
                if _is_real_application_material_item(template):
                    items.append({"id": f"application_template-{idx + 1}", "name": template, "category": "application_template"})
            elif isinstance(template, dict):
                if template.get("required") is False:
                    continue
                name = template.get("name") or template.get("title") or template.get("description")
                if name and _is_real_application_material_item(str(name)):
                    items.append(
                        {
                            "id": str(template.get("id") or f"application_template-{idx + 1}"),
                            "name": str(name),
                            "category": "application_template",
                            "attachment_index": _find_application_template_attachment_index(str(name), attachments),
                        }
                    )

    if not items:
        fallback_items: list[str] = []
        fallback_items.extend(_list_from_json(materials_required, ["required_materials", "materials", "checklist", "requirements"]))
        fallback_items.extend(_list_from_json(application_info, ["材料清单", "申报材料", "materials", "required_materials"]))
        items.extend(
            {
                "id": f"required_material-{idx + 1}",
                "name": item,
                "category": "required_material",
            }
            for idx, item in enumerate(fallback_items)
            if _is_real_application_material_item(item)
        )

    seen: set[str] = set()
    unique: list[dict] = []
    for item in items:
        cleaned = clean_policy_text(item.get("name")) or ""
        normalized = re.sub(r"\s+", "", cleaned)
        if normalized and normalized not in seen and not _is_qualification_or_process_item(cleaned):
            seen.add(normalized)
            unique.append({**item, "name": cleaned.strip()})
    return unique[:32]


def _policy_required_items(policy: Policy) -> list[str]:
    return [item["name"] for item in _policy_required_material_specs(policy)]


def _material_match_labels(material: Material) -> list[str]:
    labels = [material.file_name or "", material.material_type or "", material.category or ""]
    extracted = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    for key in (
        "material_template_name",
        "material_template_id",
        "source_summary",
        "entity_name",
        "project_name",
    ):
        value = extracted.get(key)
        if value:
            labels.append(str(value))
    return [label for label in labels if label]


def _normalize_material_match_text(value: str | None) -> str:
    return re.sub(r"\s+", "", str(value or ""))


def _sort_matching_materials(materials: list[Material]) -> list[Material]:
    def priority(material: Material) -> int:
        status = material.review_status or "uploaded"
        if status in {"reviewing", "ocr_processing"}:
            return 4
        if status == "passed":
            return 3
        if status == "failed":
            return 1
        return 2

    def sort_timestamp(material: Material) -> float:
        sort_time = getattr(material, "updated_at", None) or material.created_at
        return sort_time.timestamp() if sort_time else 0.0

    return sorted(
        materials,
        key=lambda material: (
            priority(material),
            sort_timestamp(material),
        ),
        reverse=True,
    )


def _find_matching_materials(required_item: dict, materials: list[Material]) -> list[Material]:
    template_id = str(required_item.get("id") or "")
    if template_id:
        matched: list[Material] = []
        for material in materials:
            extracted = material.extracted_data if isinstance(material.extracted_data, dict) else {}
            if str(extracted.get("material_template_id") or "") == template_id:
                matched.append(material)
        if matched:
            return _sort_matching_materials(matched)

    if required_item.get("category") == "application_template":
        return []

    item_key = _normalize_material_match_text(str(required_item.get("name") or ""))
    matched = []
    seen_ids: set[str] = set()
    for material in materials:
        for label in _material_match_labels(material):
            label_key = _normalize_material_match_text(label)
            if item_key and label_key and (item_key in label_key or label_key in item_key):
                if material.id not in seen_ids:
                    matched.append(material)
                    seen_ids.add(material.id)
                break
    return _sort_matching_materials(matched)


def _attachment_file_available(attachment: dict) -> bool:
    for key in ("converted_path", "local_path"):
        raw_path = attachment.get(key)
        if not raw_path:
            continue
        try:
            _resolve_policy_attachment_path(str(raw_path))
            return True
        except HTTPException:
            continue
    return bool(attachment.get("downloaded") or attachment.get("url"))


def _attachment_title_matches_material(title: str, material_name: str) -> bool:
    title_key = re.sub(r"\s+", "", clean_policy_text(title) or "")
    material_key = re.sub(r"\s+", "", clean_policy_text(material_name) or "")
    if not title_key or not material_key:
        return False
    return title_key in material_key or material_key in title_key or "申请表" in title_key or "申报表" in title_key


def _find_application_template_attachment_index(material_name: str, attachments) -> int | None:
    if not isinstance(attachments, list):
        return None
    fallback_index: int | None = None
    for idx, attachment in enumerate(attachments):
        if not isinstance(attachment, dict):
            continue
        role = str(attachment.get("attachment_role") or "")
        title = str(attachment.get("title") or attachment.get("file_name") or "")
        if role == "application_form" and fallback_index is None:
            fallback_index = idx
        if role == "application_form" and _attachment_title_matches_material(title, material_name):
            return idx
        if attachment.get("fillable") is True and _attachment_title_matches_material(title, material_name):
            return idx
    return fallback_index


def _find_application_template_attachment(policy: Policy, required_item: dict) -> tuple[int, dict] | None:
    if required_item.get("category") != "application_template":
        return None
    application_info = policy.application_info if isinstance(policy.application_info, dict) else {}
    attachments = application_info.get("attachments")
    if not isinstance(attachments, list):
        return None

    raw_index = required_item.get("attachment_index")
    if isinstance(raw_index, int) and 0 <= raw_index < len(attachments) and isinstance(attachments[raw_index], dict):
        attachment = attachments[raw_index]
        if _attachment_file_available(attachment):
            return raw_index, attachment

    found_index = _find_application_template_attachment_index(str(required_item.get("name") or ""), attachments)
    if found_index is not None and 0 <= found_index < len(attachments) and isinstance(attachments[found_index], dict):
        attachment = attachments[found_index]
        if _attachment_file_available(attachment):
            return found_index, attachment
    return None


def _checklist_status_for_materials(materials: list[Material], requirement_text: str = "") -> tuple[str, str, str]:
    materials = _sort_matching_materials([material for material in materials if material])
    if not materials:
        return "missing", "", "请上传对应申报材料后重新生成"
    if requirement_text:
        source = format_material_group_source(materials)
        group_review = build_material_group_review(materials, requirement_text)
        group_status = group_review.get("status")
        if group_status in {"reviewing", "ocr_processing"}:
            return "warning", source, "材料正在核验，完成后会自动更新结果。"
        if group_status == "passed":
            return "ready", source, str(group_review.get("reason") or "")
        if group_status == "failed":
            return "warning", source, str(group_review.get("reason") or "材料核验未通过，请重新核验或继续补充。")
    file_names = [material.file_name for material in materials if material.file_name]
    source = (
        f"已上传 {len(materials)} 份材料：{'、'.join(file_names[:3])}"
        if len(materials) > 1
        else f"已上传材料：{materials[0].file_name}"
    )
    statuses = [material.review_status or "uploaded" for material in materials]
    if any(status in {"reviewing", "ocr_processing"} for status in statuses):
        return "warning", source, "材料正在核验，完成后会自动更新状态"
    if any(status == "passed" for status in statuses):
        return "ready", source, ""
    if any(status == "failed" for status in statuses):
        return "warning", source, "材料核验未通过，请重新核验或继续补充"
    return "warning", source, "材料已上传，建议完成核验后再生成正文"


def _material_package_needs_rebuild(policy: Policy | None, material_package: dict | None) -> bool:
    if not policy:
        return False
    required_items = _policy_required_items(policy)
    if not required_items:
        return False
    if not isinstance(material_package, dict) or not material_package:
        return True
    checklist = material_package.get("checklist")
    if not isinstance(checklist, list) or not checklist:
        return True
    names = [
        str(item.get("name") or "")
        for item in checklist
        if isinstance(item, dict)
    ]
    if any(_is_qualification_or_process_item(name) for name in names):
        return True
    required_keys = [re.sub(r"\s+", "", item) for item in required_items]
    name_keys = [re.sub(r"\s+", "", item) for item in names]
    return not any(req and name and (req in name or name in req) for req in required_keys for name in name_keys)


def _synced_material_package(
    *,
    policy: Policy,
    material_package: dict | None,
    materials: list[Material],
    rebuild_notice: bool = False,
) -> dict:
    current = material_package if isinstance(material_package, dict) else {}
    suggestions = current.get("smart_suggestions") if isinstance(current.get("smart_suggestions"), list) else None
    if rebuild_notice:
        suggestions = [
            "已按官方材料清单重新整理，资格条件和填报流程不再作为申报材料项。",
            "请先补齐缺失材料，再发起 AI 生成。",
        ]
    synced = _build_material_package(
        policy=policy,
        required_items=_policy_required_items(policy),
        materials=materials,
        evidence_check=current.get("evidence_check") if isinstance(current.get("evidence_check"), list) else None,
        generated_documents=current.get("generated_documents") if isinstance(current.get("generated_documents"), list) else None,
        smart_suggestions=suggestions,
    )
    for key in ("filled_forms", "generated_form_files", "pre_review_report", "field_evidence_feedback"):
        if key in current:
            synced[key] = current[key]
    synced["id"] = current.get("id") or synced["id"]
    synced["generated_at"] = current.get("generated_at") or synced["generated_at"]
    synced["updated_at"] = datetime.now(timezone.utc).isoformat()
    return synced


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
    if checklist is None:
        checklist = []
        specs_by_name = {item["name"]: item for item in _policy_required_material_specs(policy)}
        for item in required_items:
            spec = specs_by_name.get(item) or {"id": "", "name": item, "category": "required_material"}
            template_attachment = _find_application_template_attachment(policy, spec)
            if template_attachment:
                attachment_index, attachment = template_attachment
                status = "ready"
                source = f"官方模板已获取：{attachment.get('title') or attachment.get('file_name') or spec.get('name')}"
                note = "可直接用于智能填写，无需重复上传"
                matched_materials: list[Material] = []
            else:
                attachment_index = spec.get("attachment_index")
                matched_materials = _find_matching_materials(spec, materials)
                status, source, note = _checklist_status_for_materials(matched_materials, item)
            checklist.append(
                {
                    "id": spec.get("id"),
                    "name": item,
                    "category": spec.get("category"),
                    "attachment_index": attachment_index,
                    "status": status,
                    "source": source,
                    "note": note,
                    "uploaded_material_ids": [material.id for material in matched_materials],
                    "uploaded_file_names": [material.file_name for material in matched_materials],
                    "uploaded_file_count": len(matched_materials),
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


def _build_test_generated_documents(
    *,
    policy: Policy,
    enterprise: Enterprise | None,
    required_items: list[str],
    missing_requirements: list[str],
) -> list[dict]:
    title = clean_policy_title(policy.title, policy.original_text)
    enterprise_name = enterprise.name if enterprise and enterprise.name else "当前企业"
    credit_code = enterprise.credit_code if enterprise and enterprise.credit_code else "待补充"
    missing_text = "\n".join(
        f"{idx + 1}. {item}" for idx, item in enumerate(missing_requirements or required_items)
    ) or "暂无系统识别到的缺失项"

    return [
        {
            "name": "测试版申报材料说明",
            "content": (
                "【测试草稿】本材料包仅用于流程联调和页面预览，不可直接用于正式提交。\n\n"
                f"政策名称：{title}\n"
                f"申报企业：{enterprise_name}\n"
                f"统一社会信用代码：{credit_code}\n\n"
                "当前仍存在缺失或未核验材料，正式申报前必须补齐并重新生成正式版本。"
            ),
        },
        {
            "name": "企业及项目情况说明（测试草稿）",
            "content": (
                "【测试草稿】\n\n"
                f"{enterprise_name}拟根据《{title}》开展申报。"
                "本说明根据当前企业画像、已上传材料和政策要求自动生成，"
                "缺失事实以占位方式提示，待补齐材料后应重新生成正式正文。\n\n"
                "一、企业基本情况\n"
                f"企业名称：{enterprise_name}\n"
                f"统一社会信用代码：{credit_code}\n\n"
                "二、申报基础\n"
                "企业已完成部分资格与材料核验，剩余材料见缺口清单。\n\n"
                "三、测试提示\n"
                "本段落不代表最终申报内容，正式提交前请以官方申报系统和政策原文为准。"
            ),
        },
        {
            "name": "佐证材料缺口清单（测试草稿）",
            "content": (
                "【测试草稿】以下材料尚未齐备或尚未通过核验，正式提交前需要补齐：\n\n"
                f"{missing_text}\n\n"
                "补齐后请重新生成正式申报材料包。"
            ),
        },
    ]


def _build_incomplete_test_material_package(
    *,
    policy: Policy,
    enterprise: Enterprise | None,
    required_items: list[str],
    materials: list[Material],
    missing_requirements: list[str],
    evidence_check: list | None = None,
    checklist: list | None = None,
) -> dict:
    generated_documents = _build_test_generated_documents(
        policy=policy,
        enterprise=enterprise,
        required_items=required_items,
        missing_requirements=missing_requirements,
    )
    package = _build_material_package(
        policy=policy,
        required_items=required_items,
        materials=materials,
        evidence_check=evidence_check,
        checklist=checklist,
        generated_documents=generated_documents,
        smart_suggestions=[
            "测试生成：当前材料未齐备，生成内容仅用于流程联调。",
            "正式提交前必须补齐缺失材料并重新生成正式版本。",
            *[f"待补：{item}" for item in missing_requirements[:5]],
        ],
    )
    package["test_draft"] = True
    package["allow_incomplete"] = True
    package["missing_requirements"] = missing_requirements
    return package


async def _attach_test_filled_application_form(
    *,
    policy: Policy,
    enterprise: Enterprise | None,
    materials: list[Material],
    material_package: dict,
) -> dict:
    if not enterprise:
        material_package.setdefault("smart_suggestions", []).insert(0, "未找到企业画像，暂不能生成官网申报表测试填写版。")
        return material_package

    fill_result: dict | None = None
    agent_error: str | None = None
    try:
        fill_result = await fill_policy_form_with_agent(
            policy=policy,
            enterprise=enterprise,
            materials=materials,
            allow_placeholders=True,
            field_feedback_rows=material_package.get("field_evidence_feedback") if isinstance(material_package.get("field_evidence_feedback"), list) else [],
        )
    except Exception as exc:
        agent_error = str(exc)

    if not fill_result:
        reason = f"多智能体填表未完成：{agent_error or '未返回可用填表结果'}"
        material_package.setdefault("smart_suggestions", []).insert(0, reason)
        material_package.setdefault("filled_forms", [])
        material_package.setdefault("generated_form_files", [])
        return material_package

    filled_forms = list(material_package.get("filled_forms") or [])
    filled_forms.append(
        {
            "template_title": fill_result["template_title"],
            "template_role": fill_result["template_role"],
            "status": fill_result["status"],
            "message": f"测试生成：{fill_result['message']}",
            "filled_fields_count": fill_result["filled_fields_count"],
            "pending_fields_count": fill_result["pending_fields_count"],
            "agent_mode": fill_result.get("agent_mode"),
            "confidence": fill_result.get("confidence"),
            "filled_fields": fill_result.get("filled_fields"),
            "need_user_confirm_fields": fill_result.get("need_user_confirm_fields"),
            "evidence_report": fill_result.get("evidence_report"),
            "generated_files": fill_result["generated_files"],
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "test_draft": True,
        }
    )
    material_package["filled_forms"] = filled_forms
    material_package["generated_form_files"] = fill_result["generated_files"]
    material_package["updated_at"] = datetime.now(timezone.utc).isoformat()
    material_package.setdefault("smart_suggestions", []).insert(
        0,
        f"已生成官网申报表测试填写版：{fill_result['template_title']}。缺失字段请按报告补齐后重新生成正式版。",
    )
    return material_package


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
        if body.allow_incomplete and required_items:
            material_package = _build_incomplete_test_material_package(
                policy=policy,
                enterprise=enterprise,
                required_items=required_items,
                materials=[],
                missing_requirements=required_items,
            )
            material_package = await _attach_test_filled_application_form(
                policy=policy,
                enterprise=enterprise,
                materials=[],
                material_package=material_package,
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
            return ResponseModel(data=_to_application_response(app, policy), message="已生成测试草稿，缺失材料需补齐后再正式提交")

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
        if body.allow_incomplete:
            material_package = _build_incomplete_test_material_package(
                policy=policy,
                enterprise=enterprise,
                required_items=required_items,
                materials=list(materials),
                missing_requirements=required_items,
            )
            material_package = await _attach_test_filled_application_form(
                policy=policy,
                enterprise=enterprise,
                materials=list(materials),
                material_package=material_package,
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
            return ResponseModel(data=_to_application_response(app, policy), message=f"已生成测试草稿，AI 正式生成暂不可用：{exc.detail}")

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
        if body.allow_incomplete:
            material_package = _build_incomplete_test_material_package(
                policy=policy,
                enterprise=enterprise,
                required_items=required_items,
                materials=list(materials),
                missing_requirements=missing_requirements,
                evidence_check=evidence_check,
                checklist=checklist,
            )
            material_package = await _attach_test_filled_application_form(
                policy=policy,
                enterprise=enterprise,
                materials=list(materials),
                material_package=material_package,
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
            return ResponseModel(data=_to_application_response(app, policy), message="已生成测试草稿，缺失材料需补齐后再正式提交")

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


@router.post("/policy/{policy_id}/fill-form", response_model=ResponseModel[ApplicationFormFillResponse])
async def fill_policy_application_form(
    policy_id: str,
    body: ApplicationFormFillRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    policy = (
        await db.execute(select(Policy).where(Policy.id == policy_id))
    ).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")

    if body.entity_type != "enterprise":
        raise HTTPException(status_code=400, detail="当前版本仅支持企业画像自动填报")

    enterprise_query = select(Enterprise).where(Enterprise.user_id == current_user.id)
    if body.entity_id:
        enterprise_query = enterprise_query.where(Enterprise.id == body.entity_id)
    enterprise = (await db.execute(enterprise_query)).scalar_one_or_none()
    if not enterprise:
        raise HTTPException(status_code=404, detail="企业画像不存在")

    materials = (
        await db.execute(
            select(Material).where(
                Material.user_id == current_user.id,
                Material.entity_id == enterprise.id,
                Material.entity_type == "enterprise",
            )
        )
    ).scalars().all()

    existing = (
        await db.execute(
            select(Application).where(
                Application.user_id == current_user.id,
                Application.entity_id == enterprise.id,
                Application.entity_type == "enterprise",
                Application.policy_id == policy.id,
            )
        )
    ).scalar_one_or_none()
    existing_package = existing.material_package if existing and isinstance(existing.material_package, dict) else {}
    field_feedback_rows = existing_package.get("field_evidence_feedback") if isinstance(existing_package.get("field_evidence_feedback"), list) else []

    try:
        fill_result = await fill_policy_form_with_agent(
            policy=policy,
            enterprise=enterprise,
            materials=list(materials),
            attachment_url=body.attachment_url,
            attachment_title=body.attachment_title,
            allow_placeholders=True,
            field_feedback_rows=field_feedback_rows,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to fill application form for policy %s", policy_id)
        raise HTTPException(status_code=500, detail=f"智能填写执行失败：{exc}") from exc

    app = existing or Application(
        id=uuid4().hex,
        user_id=current_user.id,
        entity_id=enterprise.id,
        entity_type="enterprise",
        policy_id=policy.id,
    )
    if not existing:
        db.add(app)

    material_package = dict(app.material_package or {})
    if not material_package:
        material_package = _build_material_package(
            policy=policy,
            required_items=_policy_required_items(policy),
            materials=list(materials),
        )
    filled_forms = list(material_package.get("filled_forms") or [])
    filled_forms.append(
        {
            "template_title": fill_result["template_title"],
            "template_role": fill_result["template_role"],
            "status": fill_result["status"],
            "message": fill_result["message"],
            "filled_fields_count": fill_result["filled_fields_count"],
            "pending_fields_count": fill_result["pending_fields_count"],
            "agent_mode": fill_result.get("agent_mode"),
            "confidence": fill_result.get("confidence"),
            "filled_fields": fill_result.get("filled_fields"),
            "need_user_confirm_fields": fill_result.get("need_user_confirm_fields"),
            "evidence_report": fill_result.get("evidence_report"),
            "generated_files": fill_result["generated_files"],
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    material_package["filled_forms"] = filled_forms
    material_package["generated_form_files"] = fill_result["generated_files"]
    material_package["updated_at"] = datetime.now(timezone.utc).isoformat()
    app.material_package = material_package
    app.status = "draft"
    app.progress_logs = {
        "logs": [
            {
                "time": datetime.now(timezone.utc).isoformat(),
                "action": "智能填写官网申报表",
                "message": f"已基于企业画像和 {len(materials)} 份上传材料填写《{fill_result['template_title']}》",
            }
        ]
    }

    try:
        await db.commit()
        await db.refresh(app)
    except Exception as exc:
        await db.rollback()
        logger.exception("Failed to save generated application form for policy %s", policy_id)
        raise HTTPException(status_code=500, detail=f"智能填写文件已生成，但保存申报记录失败：{exc}") from exc

    try:
        response = ApplicationFormFillResponse(
            application_id=app.id,
            status=fill_result["status"],
            message=fill_result["message"],
            template_title=fill_result["template_title"],
            template_role=fill_result["template_role"],
            filled_fields_count=fill_result["filled_fields_count"],
            pending_fields_count=fill_result["pending_fields_count"],
            agent_mode=fill_result.get("agent_mode"),
            confidence=fill_result.get("confidence"),
            filled_fields=fill_result.get("filled_fields") or [],
            need_user_confirm_fields=fill_result.get("need_user_confirm_fields") or [],
            evidence_report=fill_result.get("evidence_report"),
            generated_files=fill_result["generated_files"],
        )
    except Exception as exc:
        logger.exception("Failed to build fill-form response for policy %s", policy_id)
        raise HTTPException(status_code=500, detail=f"智能填写结果组装失败：{exc}") from exc
    return ResponseModel(data=response, message=fill_result["message"])


@router.get("/generated-files/{file_id}/download")
async def download_generated_application_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
):
    _ = current_user
    base_dir = OUTPUT_DIR.resolve()
    safe_name = Path(file_id).name
    file_path = (base_dir / safe_name).resolve()
    if file_path != base_dir and base_dir not in file_path.parents:
        raise HTTPException(status_code=400, detail="非法文件路径")
    if not file_path.exists() or not file_path.is_file():
        raise HTTPException(status_code=404, detail="生成文件不存在")
    return FileResponse(path=file_path, filename=file_path.name)


def _resolve_policy_attachment_path(raw_path: str) -> Path:
    path = Path(raw_path)
    if not path.is_absolute():
        path = ROOT_DIR / path
    resolved = path.resolve()
    root = ROOT_DIR.resolve()
    if resolved != root and root not in resolved.parents:
        raise HTTPException(status_code=400, detail="非法附件路径")
    return resolved


def _flatten_profile_dict(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    if isinstance(value, dict):
        for key, item in value.items():
            label = f"{prefix}.{key}" if prefix else str(key)
            rows.extend(_flatten_profile_dict(item, label))
    elif isinstance(value, list):
        for idx, item in enumerate(value[:20]):
            rows.extend(_flatten_profile_dict(item, f"{prefix}.{idx}" if prefix else str(idx)))
    elif value not in (None, ""):
        rows.append((prefix, str(value)))
    return rows


def _profile_value_for_field(enterprise: Enterprise | None, label: str) -> tuple[str, str] | None:
    if not enterprise:
        return None
    normalized = re.sub(r"\s+", "", label or "")
    direct_rules: list[tuple[str, str, str]] = [
        (r"企业名称|申报单位|单位名称|公司名称", "企业名称", enterprise.name),
        (r"统一社会信用代码|信用代码", "统一社会信用代码", enterprise.credit_code or ""),
    ]
    for pattern, source_label, value in direct_rules:
        if value and re.search(pattern, normalized):
            return source_label, str(value)

    profile_parts = [
        enterprise.basic_info,
        enterprise.operation_data,
        enterprise.certifications,
        enterprise.intellectual_property,
        enterprise.ai_compliance,
        enterprise.general_compliance,
        enterprise.opc_info,
        enterprise.implicit_tags,
        enterprise.policy_history,
    ]
    rows: list[tuple[str, str]] = []
    for part in profile_parts:
        rows.extend(_flatten_profile_dict(part))

    label_key = re.sub(r"[\s\W_]+", "", label or "", flags=re.U).lower()
    if not label_key:
        return None
    for key, value in rows:
        key_tail = str(key).split(".")[-1]
        key_norm = re.sub(r"[\s\W_]+", "", key_tail, flags=re.U).lower()
        if key_norm and (key_norm in label_key or label_key in key_norm):
            return key_tail, value
    return None


def _feedback_rows_for_application(application: Application | None) -> list[dict[str, Any]]:
    package = application.material_package if application and isinstance(application.material_package, dict) else {}
    rows = package.get("field_evidence_feedback")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _feedback_index(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for row in rows:
        for key in (row.get("target_id"), row.get("field_label")):
            text = str(key or "").strip()
            if text:
                index[text] = row
    return index


def _analysis_field_id(section_index: int, field_index: int, field: dict[str, Any]) -> str:
    source_ref = str(field.get("source_ref") or "").strip()
    if source_ref:
        return f"analysis:{source_ref}"
    label = re.sub(r"\s+", "", str(field.get("label") or ""))[:40] or f"field-{field_index}"
    return f"analysis:s{section_index + 1}:f{field_index + 1}:{label}"


def _is_analysis_image_field(field: dict[str, Any]) -> bool:
    text = " ".join(str(field.get(key) or "") for key in ("label", "field_type", "source_hint", "row_context"))
    return bool(re.search(r"image|photo|照片|图片|图像|LOGO|logo|经营场所|场所照片|产品照片|截图", text))


def _build_prefill_field_evidence_matrix(
    *,
    policy: Policy,
    analysis: dict[str, Any],
    enterprise: Enterprise | None,
    materials: list[Material],
    application: Application | None,
) -> dict[str, Any]:
    material_rows = _material_source_detail_rows(materials)
    feedback_rows = _feedback_rows_for_application(application)
    existing_feedback = _feedback_index(feedback_rows)
    items: list[dict[str, Any]] = []

    sections = analysis.get("sections") if isinstance(analysis.get("sections"), list) else []
    for section_index, section in enumerate(sections):
        if not isinstance(section, dict):
            continue
        fields = section.get("fields") if isinstance(section.get("fields"), list) else []
        for field_index, field in enumerate(fields):
            if not isinstance(field, dict):
                continue
            label = str(field.get("label") or "").strip()
            if not label:
                continue
            target_id = _analysis_field_id(section_index, field_index, field)
            source_hint = str(field.get("source_hint") or "")
            row_context = str(field.get("row_context") or field.get("source_ref") or "")
            is_image = _is_analysis_image_field(field)
            item = {
                "id": f"prefill-field-{len(items) + 1}",
                "target_id": target_id,
                "field_label": label,
                "status": "missing",
                "status_label": "图片待上传" if is_image else "缺少可填依据",
                "value": "",
                "source_type": "none",
                "source_name": "",
                "evidence": source_hint or row_context,
                "confidence": field.get("confidence") if isinstance(field.get("confidence"), (int, float)) else None,
                "suggested_material": _suggest_material_for_field(label, source_hint or row_context),
                "material_state": "missing",
                "suggested_upload": True,
                "action": "上传或补充该字段对应材料后，再执行智能填表。",
            }

            profile_value = _profile_value_for_field(enterprise, label)
            if profile_value and not is_image:
                source_label, value = profile_value
                item.update(
                    {
                        "status": "located",
                        "status_label": "企业画像可填",
                        "value": value,
                        "source_type": "enterprise_profile",
                        "source_name": source_label,
                        "evidence": f"企业画像字段：{source_label}",
                        "suggested_material": "",
                        "material_state": "profile",
                        "suggested_upload": False,
                        "action": "请核对企业画像中的结构化值；确认无误后可直接用于填表。",
                    }
                )
            else:
                candidate = _field_material_candidate(label, f"{source_hint} {row_context}", material_rows)
                if candidate:
                    item["status"] = "needs_confirm"
                    item["status_label"] = "已有候选材料"
                    item = _apply_material_candidate(item, candidate, missing_hint=source_hint or row_context)

            feedback = existing_feedback.get(target_id) or existing_feedback.get(label)
            if feedback:
                item["feedback_status"] = str(feedback.get("status") or "")
                item["feedback_note"] = str(feedback.get("note") or "")
                if item["feedback_status"] == "not_required":
                    item["status"] = "not_required"
                    item["status_label"] = "用户标记无需填写"
                    item["action"] = "该字段已被用户标记无需填写，智能填表时会跳过。"
                elif item["feedback_status"] == "source_wrong":
                    item["status"] = "missing"
                    item["status_label"] = "来源被用户否定"
                    item["action"] = "请重新上传或选择能证明该字段的材料。"
                elif item["feedback_status"] == "source_correct":
                    item["status"] = "located"
                    item["status_label"] = "已确认采用"
                    item["action"] = "用户已确认该候选来源正确，下一次智能填表将正式采用。"

            items.append(item)

    summary = {
        "total": len(items),
        "located": sum(1 for item in items if item["status"] in {"located", "image"}),
        "missing": sum(1 for item in items if item["status"] == "missing"),
        "needs_confirm": sum(1 for item in items if item["status"] == "needs_confirm"),
        "image": sum(1 for item in items if item["status_label"].startswith("图片") or re.search(r"照片|图片|LOGO|logo|经营场所", item["field_label"])),
        "uploaded_candidates": sum(1 for item in items if item.get("material_state") in {"uploaded_verified", "uploaded_unverified"}),
    }
    return {
        "application_id": application.id if application else None,
        "policy_id": policy.id,
        "policy_title": clean_policy_title(policy.title, policy.original_text),
        "template_title": analysis.get("template_title"),
        "message": "申报表字段已预解析，以下为填表前证据诊断。",
        "summary": summary,
        "feedback_count": len(feedback_rows),
        "items": items[:120],
    }


async def _load_prefill_context(
    *,
    db: AsyncSession,
    current_user: User,
    policy: Policy,
) -> tuple[Enterprise | None, list[Material], Application | None]:
    enterprise = (
        await db.execute(select(Enterprise).where(Enterprise.user_id == current_user.id))
    ).scalar_one_or_none()
    if not enterprise:
        return None, [], None

    materials = (
        await db.execute(
            select(Material).where(
                Material.user_id == current_user.id,
                Material.entity_id == enterprise.id,
                Material.entity_type == "enterprise",
            )
        )
    ).scalars().all()
    application = (
        await db.execute(
            select(Application).where(
                Application.user_id == current_user.id,
                Application.entity_id == enterprise.id,
                Application.entity_type == "enterprise",
                Application.policy_id == policy.id,
            )
        )
    ).scalar_one_or_none()
    return enterprise, list(materials), application


@router.get("/policy/{policy_id}/attachments/{attachment_index}/download")
async def download_policy_attachment(
    policy_id: str,
    attachment_index: int,
    prefer_converted: bool = True,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ = current_user
    policy = (
        await db.execute(select(Policy).where(Policy.id == policy_id))
    ).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")

    application_info = policy.application_info or {}
    attachments = application_info.get("attachments")
    if not isinstance(attachments, list):
        raise HTTPException(status_code=404, detail="该政策没有可下载附件")
    if attachment_index < 0 or attachment_index >= len(attachments):
        raise HTTPException(status_code=404, detail="附件不存在")

    attachment = attachments[attachment_index]
    if not isinstance(attachment, dict):
        raise HTTPException(status_code=404, detail="附件数据异常")

    candidates: list[str] = []
    if prefer_converted and attachment.get("converted_path"):
        candidates.append(str(attachment["converted_path"]))
    if attachment.get("local_path"):
        candidates.append(str(attachment["local_path"]))
    if not prefer_converted and attachment.get("converted_path"):
        candidates.append(str(attachment["converted_path"]))

    for raw_path in candidates:
        file_path = _resolve_policy_attachment_path(raw_path)
        if file_path.exists() and file_path.is_file():
            return FileResponse(path=file_path, filename=file_path.name)

    raise HTTPException(status_code=404, detail="本地附件文件不存在，请重新爬取并下载附件")


@router.get("/policy/{policy_id}/form/analyze", response_model=ResponseModel[ApplicationFormAnalyzeResponse])
async def analyze_default_policy_application_form(
    policy_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ = current_user
    policy = (
        await db.execute(select(Policy).where(Policy.id == policy_id))
    ).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")

    attachment = _find_template(policy, None, None)
    if not attachment:
        raise HTTPException(status_code=404, detail="未找到可解析的官方申报表模板")

    template_path = _template_path(attachment)
    if not template_path or not template_path.exists() or not template_path.is_file():
        raise HTTPException(status_code=404, detail="申报表模板尚未下载或转换，请先重新爬取附件")

    try:
        result = await analyze_application_form_template(
            policy=policy,
            attachment=attachment,
            template_path=template_path,
        )
        enterprise, materials, application = await _load_prefill_context(db=db, current_user=current_user, policy=policy)
        result["field_evidence_matrix"] = _build_prefill_field_evidence_matrix(
            policy=policy,
            analysis=result,
            enterprise=enterprise,
            materials=materials,
            application=application,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to analyze default application form for policy %s", policy_id)
        raise HTTPException(status_code=500, detail=f"申报表解析失败：{exc}") from exc

    return ResponseModel(data=ApplicationFormAnalyzeResponse(**result), message="申报表解析完成")


@router.get("/policy/{policy_id}/attachments/{attachment_index}/analyze", response_model=ResponseModel[ApplicationFormAnalyzeResponse])
async def analyze_policy_attachment_form(
    policy_id: str,
    attachment_index: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ = current_user
    policy = (
        await db.execute(select(Policy).where(Policy.id == policy_id))
    ).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在")

    application_info = policy.application_info or {}
    attachments = application_info.get("attachments")
    if not isinstance(attachments, list):
        raise HTTPException(status_code=404, detail="该政策没有可解析附件")
    if attachment_index < 0 or attachment_index >= len(attachments):
        raise HTTPException(status_code=404, detail="附件不存在")

    attachment = attachments[attachment_index]
    if not isinstance(attachment, dict):
        raise HTTPException(status_code=404, detail="附件数据异常")

    raw_path = attachment.get("converted_path") or attachment.get("local_path")
    if not raw_path:
        raise HTTPException(status_code=400, detail="该附件还没有下载到本地，无法解析")
    template_path = _resolve_policy_attachment_path(str(raw_path))
    if not template_path.exists() or not template_path.is_file():
        raise HTTPException(status_code=404, detail="本地附件文件不存在，请重新爬取并下载附件")

    try:
        result = await analyze_application_form_template(
            policy=policy,
            attachment=attachment,
            template_path=template_path,
        )
        enterprise, materials, application = await _load_prefill_context(db=db, current_user=current_user, policy=policy)
        result["field_evidence_matrix"] = _build_prefill_field_evidence_matrix(
            policy=policy,
            analysis=result,
            enterprise=enterprise,
            materials=materials,
            application=application,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to analyze application form for policy %s", policy_id)
        raise HTTPException(status_code=500, detail=f"申报表解析失败：{exc}") from exc

    return ResponseModel(data=ApplicationFormAnalyzeResponse(**result), message="申报表解析完成")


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
    if policy:
        current_package = app.material_package if isinstance(app.material_package, dict) else None
        needs_rebuild = _material_package_needs_rebuild(policy, current_package)
        materials = (
            await db.execute(
                select(Material).where(
                    Material.user_id == current_user.id,
                    Material.entity_id == app.entity_id,
                    Material.entity_type == app.entity_type,
                )
            )
        ).scalars().all()
        app.material_package = _synced_material_package(
            policy=policy,
            material_package=current_package,
            materials=list(materials),
            rebuild_notice=needs_rebuild,
        )
        await db.commit()
        await db.refresh(app)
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


@router.post("/{application_id}/field-feedback", response_model=ResponseModel)
async def submit_field_evidence_feedback(
    application_id: str,
    body: FieldEvidenceFeedbackRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Application).where(Application.id == application_id, Application.user_id == current_user.id)
    )
    app = result.scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="申报记录不存在")

    package = dict(app.material_package or {})
    raw_rows = package.get("field_evidence_feedback")
    feedback_rows = [row for row in raw_rows if isinstance(row, dict)] if isinstance(raw_rows, list) else []
    row = body.model_dump()
    row.update(
        {
            "id": uuid4().hex,
            "application_id": app.id,
            "policy_id": app.policy_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    feedback_rows.append(row)
    package["field_evidence_feedback"] = feedback_rows[-200:]
    package["updated_at"] = datetime.now(timezone.utc).isoformat()
    app.material_package = package

    await db.commit()
    return ResponseModel(
        data={
            "application_id": app.id,
            "feedback_count": len(package["field_evidence_feedback"]),
        },
        message="字段证据反馈已保存",
    )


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
