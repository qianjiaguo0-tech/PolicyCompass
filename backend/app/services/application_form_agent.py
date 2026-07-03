from __future__ import annotations

import asyncio
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from openai import OpenAI

from app.core.config import settings
from app.models.enterprise import Enterprise
from app.models.material import Material
from app.models.policy import Policy
from app.services.application_form_filler import (
    OUTPUT_DIR,
    ROOT_DIR,
    _build_field_values,
    _find_template,
    _material_sources,
    _template_path,
    classify_attachment_role,
    is_fillable_role,
)


MIN_FIELD_CONFIDENCE = 0.72
MAX_TARGETS_FOR_LLM = 180
MAX_LLM_BATCH_TARGETS = 12
MAX_LLM_BATCHES = 10
MAX_LLM_CONCURRENCY = 5
MAX_MATERIALS_FOR_LLM = 18
MAX_EVIDENCE_PER_TARGET = 5
MAX_EVIDENCE_SNIPPET_CHARS = 650
IMAGE_INSERT_EXTS = {".png", ".jpg", ".jpeg", ".bmp"}
PDF_EXTS = {".pdf"}
IMAGE_CACHE_DIR = OUTPUT_DIR / "_image_cache"
MAX_PDF_IMAGE_SCAN_PAGES = 8
LLM_FORM_FILL_TIMEOUT_SECONDS = 75.0
LLM_FORM_FILL_GRACE_SECONDS = 10.0
LLM_FORM_FILL_TOTAL_BUDGET_SECONDS = 120.0


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _clean_text(value: Any, limit: int | None = None) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if limit and len(text) > limit:
        return f"{text[:limit]}..."
    return text


def _safe_json_loads(raw: str) -> dict[str, Any]:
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


def _enterprise_context(enterprise: Enterprise) -> dict[str, Any]:
    return {
        "id": enterprise.id,
        "name": enterprise.name,
        "credit_code": enterprise.credit_code,
        "basic_info": enterprise.basic_info or {},
        "operation_data": enterprise.operation_data or {},
        "certifications": enterprise.certifications or {},
        "intellectual_property": enterprise.intellectual_property or {},
        "ai_compliance": enterprise.ai_compliance or {},
        "general_compliance": enterprise.general_compliance or {},
        "implicit_tags": enterprise.implicit_tags or {},
    }


def _material_context(materials: list[Material]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for material in materials[:MAX_MATERIALS_FOR_LLM]:
        rows.append(
            {
                "id": material.id,
                "file_name": material.file_name,
                "category": material.category,
                "material_type": material.material_type,
                "ocr_content": _clean_text(material.ocr_content, 2500),
                "extracted_data": material.extracted_data or {},
            }
        )
    return rows


def _material_index_context(materials: list[Material]) -> list[dict[str, Any]]:
    return [
        {
            "id": material.id,
            "file_name": material.file_name,
            "category": material.category,
            "material_type": material.material_type,
            "review_status": material.review_status,
        }
        for material in materials
    ]


def _material_completeness_score(material: Material) -> int:
    score = 0
    if _clean_text(material.ocr_content):
        score += 4
    if isinstance(material.extracted_data, dict) and material.extracted_data:
        score += 3
    if isinstance(material.review_detail, dict) and material.review_detail:
        score += 2
    if _clean_text(material.review_status):
        score += 1
    try:
        score += min(int(material.file_size or 0) // 1024, 100)
    except (TypeError, ValueError):
        pass
    return score


def _material_dedupe_key(material: Material) -> tuple[str, str]:
    material_id = _clean_text(getattr(material, "id", ""))
    if material_id:
        return ("id", material_id)
    file_name = _clean_text(getattr(material, "file_name", "")).lower()
    file_size = str(getattr(material, "file_size", "") or "")
    if file_name:
        return ("file", f"{file_name}:{file_size}")
    file_path = _clean_text(getattr(material, "file_path", "")).lower()
    return ("path", file_path)


def _material_content_key(material: Material) -> tuple[str, str]:
    file_name = _clean_text(getattr(material, "file_name", "")).lower()
    file_size = str(getattr(material, "file_size", "") or "")
    if file_name:
        return ("file", f"{file_name}:{file_size}")
    return _material_dedupe_key(material)


def _dedupe_materials(materials: list[Material]) -> list[Material]:
    by_id: dict[tuple[str, str], Material] = {}
    for material in materials:
        key = _material_dedupe_key(material)
        existing = by_id.get(key)
        if existing is None or _material_completeness_score(material) > _material_completeness_score(existing):
            by_id[key] = material

    by_content: dict[tuple[str, str], Material] = {}
    order: list[tuple[str, str]] = []
    for material in by_id.values():
        key = _material_content_key(material)
        existing = by_content.get(key)
        if existing is None:
            by_content[key] = material
            order.append(key)
            continue
        if _material_completeness_score(material) > _material_completeness_score(existing):
            by_content[key] = material

    return [by_content[key] for key in order]


def _policy_context(policy: Policy, template: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": policy.id,
        "title": policy.title,
        "policy_type": policy.policy_type,
        "support_domain": policy.support_domain,
        "applicable_target": policy.applicable_target,
        "conditions": policy.conditions or {},
        "materials_required": policy.materials_required or {},
        "application_info": policy.application_info or {},
        "support_details": policy.support_details or {},
        "template_title": template.get("title") or template.get("file_name"),
        "template_role": template.get("attachment_role"),
    }
def _first_json_value(data: dict[str, Any], keys: list[str]) -> Any:
    stack: list[Any] = [data]
    seen: set[int] = set()
    while stack:
        current = stack.pop(0)
        if not isinstance(current, dict):
            continue
        current_id = id(current)
        if current_id in seen:
            continue
        seen.add(current_id)
        for key in keys:
            value = current.get(key)
            if value not in (None, "", [], {}):
                return value
        for value in current.values():
            if isinstance(value, dict):
                stack.append(value)
    return ""


def _set_field_aliases(fields: dict[str, str], aliases: list[str], value: Any) -> None:
    text = _clean_text(value)
    if not text:
        return
    for alias in aliases:
        fields.setdefault(alias, text)


def _normalize_date_text(value: Any) -> str:
    text = _clean_text(value)
    match = re.search(r"(20\d{2}|19\d{2})[年/\-.](\d{1,2})[月/\-.](\d{1,2})", text)
    if match:
        return f"{match.group(1)}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    return text


def _normalize_capital_wan(value: Any) -> str:
    text = _clean_text(value)
    match = re.search(r"([-+]?\d[\d,，]*(?:\.\d+)?)\s*万", text)
    if match:
        return str(match.group(1)).replace(",", "").replace("，", "")
    match = re.search(r"([-+]?\d[\d,，]*(?:\.\d+)?)\s*元", text)
    if match:
        number = _parse_decimal(match.group(1))
        if number is not None:
            return _format_decimal(number / 10000.0)
    return text


def _line_value_after_label(text: str, labels: list[str]) -> str:
    lines = [_clean_text(line, 220) for line in str(text or "").splitlines()]
    label_words = (
        "名称",
        "类型",
        "住所",
        "地址",
        "法定代表人",
        "注册资本",
        "成立日期",
        "经营范围",
        "登记机关",
        "统一社会信用代码",
    )
    for index, line in enumerate(lines):
        if not line:
            continue
        for label in labels:
            if label not in line:
                continue
            tail = line.split(label, 1)[1].strip(" ：:，,")
            if tail and not any(tail == word for word in label_words):
                return tail
            for next_line in lines[index + 1 : index + 4]:
                if next_line and not any(next_line == word for word in label_words):
                    return next_line
    return ""


def _material_basic_fields(materials: list[Material]) -> dict[str, str]:
    values: dict[str, str] = {}
    for material in materials:
        extracted = _as_dict(material.extracted_data)
        raw_fields = _as_dict(extracted.get("raw_fields"))
        text = "\n".join(
            str(item or "")
            for item in (
                material.file_name,
                material.material_type,
                material.category,
                material.ocr_content,
                json.dumps(extracted, ensure_ascii=False),
            )
        )
        if not re.search(r"营业执照|统一社会信用代码|社会信用代码|法定代表人|住所|注册地址|注册资本|成立日期", text):
            continue

        credit_code = (
            _first_json_value(extracted, ["统一社会信用代码", "社会信用代码", "credit_code"])
            or _first_json_value(raw_fields, ["统一社会信用代码", "社会信用代码"])
            or _line_value_after_label(text, ["统一社会信用代码", "社会信用代码"])
        )
        name = (
            _first_json_value(extracted, ["企业名称", "名称", "company_name", "entity_name"])
            or _line_value_after_label(text, ["名称", "企业名称"])
        )
        legal_person = (
            _first_json_value(extracted, ["法定代表人", "法人", "legal_person", "legalRepresentative"])
            or _line_value_after_label(text, ["法定代表人", "法人"])
        )
        address = (
            _first_json_value(extracted, ["注册地址", "住所", "地址", "registered_address", "address"])
            or _line_value_after_label(text, ["注册地址", "住所", "地址"])
        )
        capital = (
            _first_json_value(extracted, ["注册资本", "registered_capital"])
            or _line_value_after_label(text, ["注册资本"])
        )
        established = (
            _first_json_value(extracted, ["成立日期", "成立时间", "工商注册时间", "established_at"])
            or _line_value_after_label(text, ["成立日期", "成立时间"])
        )

        if name:
            values.setdefault("企业名称", _clean_text(name))
        if credit_code:
            values.setdefault("统一社会信用代码", _clean_text(credit_code))
            values.setdefault("信用代码", _clean_text(credit_code))
        if legal_person:
            values.setdefault("法定代表人", _clean_text(legal_person))
        if address:
            clean_address = _clean_text(address)
            values.setdefault("注册地址", clean_address)
            values.setdefault("通讯地址", clean_address)
            values.setdefault("地址", clean_address)
        if capital:
            values.setdefault("注册资本", _normalize_capital_wan(capital))
        if established:
            date_text = _normalize_date_text(established)
            values.setdefault("成立日期", date_text)
            values.setdefault("成立时间", date_text)
            values.setdefault("工商注册时间", date_text)
    return values


def _build_agent_field_values(enterprise: Enterprise, materials: list[Material]) -> dict[str, str]:
    fields = dict(_build_field_values(enterprise, materials))
    basic = _as_dict(enterprise.basic_info)

    _set_field_aliases(fields, ["企业名称", "申报单位", "单位名称", "公司名称"], enterprise.name)
    _set_field_aliases(fields, ["统一社会信用代码", "信用代码"], enterprise.credit_code)
    _set_field_aliases(fields, ["注册资本"], _normalize_capital_wan(_first_json_value(basic, ["注册资本(万)", "注册资本万元", "注册资本"])))
    established = _normalize_date_text(_first_json_value(basic, ["成立日期", "成立时间", "工商注册时间", "established_at"]))
    _set_field_aliases(fields, ["成立日期", "成立时间", "工商注册时间"], established)
    _set_field_aliases(fields, ["所属行业", "行业"], _first_json_value(basic, ["所属行业", "行业", "industry"]))
    _set_field_aliases(fields, ["法定代表人"], _first_json_value(basic, ["法定代表人", "法人", "legal_person", "legalRepresentative"]))
    _set_field_aliases(fields, ["注册地址", "地址"], _first_json_value(basic, ["注册地址", "address", "registered_address"]))
    _set_field_aliases(fields, ["通讯地址"], _first_json_value(basic, ["通讯地址", "contact_address", "地址", "address"]))
    _set_field_aliases(fields, ["联系人", "联系人姓名"], _first_json_value(basic, ["联系人", "联系人姓名", "contact_person"]))
    _set_field_aliases(fields, ["联系电话", "电话"], _first_json_value(basic, ["联系电话", "电话", "phone", "contact_phone"]))
    _set_field_aliases(fields, ["手机"], _first_json_value(basic, ["手机", "mobile", "contact_mobile", "联系电话", "电话"]))
    _set_field_aliases(fields, ["传真"], _first_json_value(basic, ["传真", "fax"]))
    _set_field_aliases(fields, ["电子邮箱", "邮箱"], _first_json_value(basic, ["电子邮箱", "邮箱", "email"]))
    _set_field_aliases(fields, ["邮编"], _first_json_value(basic, ["邮编", "postal_code", "postcode", "zip"]))
    _set_field_aliases(fields, ["职务"], _first_json_value(basic, ["职务", "联系人职务", "contact_title", "title"]))

    for key, value in _material_basic_fields(materials).items():
        fields.setdefault(key, value)
    return {key: value for key, value in fields.items() if _clean_text(value)}


def _normalize_label(text: str) -> str:
    label = re.sub(r"[\s:：.。·、（）()【】\[\]□■]+", "", text or "")
    label = re.sub(r"^\d+[、.．]?", "", label)
    return label.strip()


def _short_cell_text(text: str, limit: int = 180) -> str:
    return _clean_text(str(text or "").replace("\n", " "), limit)


def _unique_cells(row) -> list[tuple[int, Any, str]]:
    cells = []
    seen: set[int] = set()
    for idx, cell in enumerate(row.cells):
        cell_id = id(cell._tc)
        if cell_id in seen:
            continue
        seen.add(cell_id)
        cells.append((idx, cell, _clean_text(cell.text)))
    return cells


def _is_section_heading(text: str) -> bool:
    clean = _clean_text(text)
    if not clean:
        return False
    return bool(re.match(r"^\d+\s*(企业基本情况|主导产品情况|经济效益和经营情况|专业化|精细化|特色化|创新能力|其他)$", clean))


def _is_directory_or_contact_table(table) -> bool:
    text = "\n".join(_clean_text(cell.text, 80) for row in table.rows[:4] for cell in row.cells)
    return bool(re.search(r"各区中小企业主管部门|单位地址|浦东|黄浦|静安", text))


def _is_application_summary_table(table) -> bool:
    if not table.rows:
        return False
    header = "\n".join(_clean_text(cell.text, 80) for cell in table.rows[0].cells)
    return "企业名称" in header and "统一社会信用代码" in header and "主导产品" in header


def _target_kind_for_context(label: str, target_text: str, row_text: str) -> str:
    text = f"{label} {target_text} {row_text}"
    if re.search(r"LOGO|logo|照片|图片|截图|图像|经营场所|主导产品.*(照片|图片)|产品.*(照片|图片)", text):
        return "image_cell"
    if re.search(r"□|是否|中型|小型|微型|国有|民营|上市|否|是|体系认证|绿色|领域", text):
        return "choice_or_compound"
    if re.search(r"说明|介绍|情况|特色|名称|领域|产品|标准|知识产权|奖励|认证|网址", text) and len(target_text) > 8:
        return "compound_text"
    return "table_cell"


def _make_target(
    *,
    table_idx: int,
    row_idx: int,
    col_idx: int,
    label: str,
    row_text: str,
    target_text: str = "",
    sub_label: str = "",
) -> dict[str, Any]:
    field_label = _normalize_label(f"{label}{sub_label}")
    target_key = re.sub(r"[^\w\u4e00-\u9fff]+", "_", field_label)[:24] or "field"
    return {
        "target_id": f"t{table_idx}_r{row_idx}_c{col_idx}_{target_key}",
        "type": "table_cell",
        "table_index": table_idx,
        "row_index": row_idx,
        "col_index": col_idx,
        "field_label": field_label,
        "raw_label": label,
        "target_text": _short_cell_text(target_text),
        "row_context": row_text,
        "target_kind": _target_kind_for_context(label, target_text, row_text),
    }


def _target_cell_key(target: dict[str, Any] | None) -> tuple[int, int, int] | None:
    if not isinstance(target, dict) or target.get("type") != "table_cell":
        return None
    try:
        return (
            int(target.get("table_index")),
            int(target.get("row_index")),
            int(target.get("col_index")),
        )
    except (TypeError, ValueError):
        return None


def _is_probable_label(text: str) -> bool:
    label = _normalize_label(text)
    if not label:
        return False
    if len(label) > 48:
        return False
    reject_words = ("说明", "注", "附件", "序号", "部门", "单位", "备注")
    if label in reject_words:
        return False
    return bool(re.search(
        r"名称|代码|地址|时间|资本|代表人|电话|手机|联系人|邮箱|网址|传真|邮编|职务|"
        r"行业|类型|规模|人数|员工|数量|收入|利润|税额|费用|资产|负债率|比重|增长率|总额|"
        r"产品|服务|项目|资金|用途|投资|融资|估值|出口|轮次|内容|目标|领域|市场|"
        r"专利|商标|标准|荣誉|认证|研发|知识产权|机构|奖励|称号|绿色|低碳|情况|介绍|声明|"
        r"照片|图片|截图|图像|LOGO|logo|经营场所",
        label,
    ))


def _table_row_text(row) -> str:
    return " | ".join(_clean_text(cell.text, 80) for cell in row.cells if _clean_text(cell.text))


def _extract_docx_targets(template_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("后端缺少 python-docx，暂时不能分析 Word 申报表") from exc

    doc = Document(template_path)
    targets: list[dict[str, Any]] = []
    seen_keys: set[tuple[int, int, int, str]] = set()
    skipped_tables: list[dict[str, Any]] = []

    for table_idx, table in enumerate(doc.tables):
        if _is_directory_or_contact_table(table):
            skipped_tables.append({"table_index": table_idx, "reason": "directory_or_contact_table"})
            continue

        if _is_application_summary_table(table) and len(table.rows) > 1:
            header_by_col = {
                col_idx: _clean_text(text)
                for col_idx, _, text in _unique_cells(table.rows[0])
                if _clean_text(text)
            }
            row_idx = 1
            row = table.rows[row_idx]
            row_text = _table_row_text(row)
            for col_idx, _, text in _unique_cells(row):
                label = header_by_col.get(col_idx, "")
                if col_idx == 0 or not label:
                    continue
                if not _is_probable_label(label) and "是否" not in label:
                    continue
                target = _make_target(
                    table_idx=table_idx,
                    row_idx=row_idx,
                    col_idx=col_idx,
                    label=label,
                    row_text=row_text,
                    target_text=text,
                )
                key = (table_idx, row_idx, col_idx, target["field_label"])
                if key not in seen_keys:
                    targets.append(target)
                    seen_keys.add(key)
            continue

        year_headers: dict[int, str] = {}
        for row_idx, row in enumerate(table.rows):
            row_text = _table_row_text(row)
            unique = _unique_cells(row)
            if not unique:
                continue
            texts = [text for _, _, text in unique]

            if any(re.fullmatch(r"20\d{2}年", text) for text in texts):
                for col_idx, _, text in unique:
                    if re.fullmatch(r"20\d{2}年", text):
                        year_headers[col_idx] = text
                continue

            first_text = texts[0]
            if _is_section_heading(first_text):
                year_headers = {}
                continue
            if first_text in {"指标"}:
                continue

            has_later_label = any(_is_probable_label(text) for _, _, text in unique[1:])
            if len(unique) >= 2 and _is_probable_label(first_text) and (year_headers or not has_later_label):
                for col_idx, _, text in unique[1:]:
                    if _is_section_heading(text) or text == first_text:
                        continue
                    if not text or re.search(r"□|：|%|万元|人|年|轮|项|名称|说明|情况|否|是|中型|小型|微型", text):
                        sub_label = ""
                        if year_headers and col_idx in year_headers:
                            sub_label = year_headers[col_idx]
                        target = _make_target(
                            table_idx=table_idx,
                            row_idx=row_idx,
                            col_idx=col_idx,
                            label=first_text,
                            sub_label=sub_label,
                            row_text=row_text,
                            target_text=text,
                        )
                        key = (table_idx, row_idx, col_idx, target["field_label"])
                        if key not in seen_keys:
                            targets.append(target)
                            seen_keys.add(key)

            if year_headers:
                continue

            for left_pos, (label_col, _, label_text) in enumerate(unique):
                if not _is_probable_label(label_text):
                    continue
                next_items = unique[left_pos + 1:left_pos + 3]
                for col_idx, _, text in next_items:
                    if _is_probable_label(text) or _is_section_heading(text):
                        break
                    target = _make_target(
                        table_idx=table_idx,
                        row_idx=row_idx,
                        col_idx=col_idx,
                        label=label_text,
                        row_text=row_text,
                        target_text=text,
                    )
                    key = (table_idx, row_idx, col_idx, target["field_label"])
                    if key not in seen_keys:
                        targets.append(target)
                        seen_keys.add(key)
                    if not text:
                        break

    placeholders: set[str] = set()
    for paragraph in doc.paragraphs:
        placeholders.update(re.findall(r"\{\{([^{}]{1,40})\}\}", paragraph.text or ""))
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                placeholders.update(re.findall(r"\{\{([^{}]{1,40})\}\}", cell.text or ""))

    for name in sorted(placeholders):
        targets.append(
            {
                "target_id": f"p_{len(targets)}",
                "type": "placeholder",
                "placeholder": f"{{{{{name}}}}}",
                "field_label": _normalize_label(name),
                "raw_label": name,
                "row_context": "",
            }
        )

    analysis = {
        "table_count": len(doc.tables),
        "paragraph_count": len(doc.paragraphs),
        "candidate_field_count": len(targets),
        "skipped_tables": skipped_tables,
    }
    return targets[:MAX_TARGETS_FOR_LLM], analysis


async def _llm_build_fill_plan(
    *,
    policy: Policy,
    template: dict[str, Any],
    targets: list[dict[str, Any]],
    enterprise: Enterprise,
    materials: list[Material],
    target_evidence: list[dict[str, Any]] | None = None,
    field_feedback: list[dict[str, Any]] | None = None,
    batch_name: str = "",
    timeout_seconds: float = LLM_FORM_FILL_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    if not settings.QWEN_API_KEY:
        raise ValueError("当前未配置大模型 API Key，无法启用申报表智能体")

    payload = {
        "task": "policy_application_form_filling",
        "batch_name": batch_name,
        "rules": [
            "只能使用 enterprise_profile 或 uploaded_materials 中有明确依据的信息。",
            "不要猜测、不要编造；没有来源的字段必须 skip。",
            "每个 fill 决策都必须给 source_type、source_name、evidence 和 confidence。",
            "如果字段需要企业确认但可以给建议值，action 使用 need_user_confirm。",
            "复杂长文本可以基于材料摘要生成草稿，但必须说明来源。",
            "优先使用 target_evidence 中与 target_id 对应的材料证据；证据不足时不要硬填。",
            "必须尊重 field_feedback：not_required 不填写；source_wrong 不沿用原来源；image_bound 优先使用用户绑定图片。",
        ],
        "policy": _policy_context(policy, template),
        "enterprise_profile": _enterprise_context(enterprise),
        "uploaded_materials": _material_index_context(materials) if target_evidence is not None else _material_context(materials),
        "target_evidence": target_evidence or [],
        "field_feedback": field_feedback or [],
        "form_targets": targets,
        "output_schema": {
            "summary": "一句中文总结",
            "fields": [
                {
                    "target_id": "form_targets 中的 target_id",
                    "field_label": "字段名",
                    "action": "fill|skip|need_user_confirm",
                    "value": "要写入表格的值，skip 时为空",
                    "source_type": "enterprise_profile|uploaded_material|policy|generated_from_materials|none",
                    "source_name": "来源名称",
                    "evidence": "证据摘录或理由",
                    "confidence": 0.0,
                }
            ],
            "risks": ["风险或缺失项"],
            "next_questions": ["需要用户补充确认的问题"],
        },
    }
    prompt = (
        "你是政策申报表填报智能体。请根据官方申报表字段、企业画像和上传材料生成填报计划。"
        "只输出严格 JSON，不要 Markdown。\n\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )

    client = OpenAI(
        api_key=settings.QWEN_API_KEY,
        base_url=settings.QWEN_BASE_URL,
        timeout=timeout_seconds,
        max_retries=1,
    )

    def _call() -> dict[str, Any]:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": "你是严谨的政策申报多智能体总控，只输出 JSON。不能编造企业事实。",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            response_format={"type": "json_object"},
        )
        return _safe_json_loads(resp.choices[0].message.content or "{}")

    return await asyncio.to_thread(_call)


def _index_targets(targets: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("target_id")): item for item in targets if item.get("target_id")}


def _placeholder_value(target: dict[str, Any], reason: str = "") -> str:
    label = str(target.get("field_label") or target.get("raw_label") or "该字段")
    if reason and re.search(r"联系人|邮箱|电话|手机|财务|收入|研发|利润|税额|专利|知识产权|主导产品", reason):
        return f"待补充：{label}"
    return f"待补充：{label}"


def _normalize_match_key(text: Any) -> str:
    return _normalize_label(str(text or "")).lower()


def _flatten_json_text(value: Any, limit: int = 1800) -> str:
    if value in (None, ""):
        return ""
    if isinstance(value, (dict, list)):
        try:
            return _clean_text(json.dumps(value, ensure_ascii=False), limit)
        except TypeError:
            return _clean_text(value, limit)
    return _clean_text(value, limit)


def _material_search_text(material: Material) -> str:
    parts = [
        material.file_name,
        material.material_type,
        material.category,
        material.ocr_content,
        _flatten_json_text(material.extracted_data, 2500),
        _flatten_json_text(material.review_detail, 1200),
    ]
    return "\n".join(part for part in (_clean_text(item) for item in parts) if part)


def _target_keywords(target: dict[str, Any]) -> list[str]:
    label = _normalize_label(str(target.get("field_label") or target.get("raw_label") or ""))
    row_context = _normalize_label(str(target.get("row_context") or ""))
    text = f"{label}{row_context}"
    keywords: list[str] = []

    keyword_rules = [
        (r"企业名称|申报单位|单位名称", ["企业名称", "名称"]),
        (r"统一社会信用代码|信用代码", ["统一社会信用代码", "信用代码"]),
        (r"营业执照|注册地址|通讯地址|法定代表人|注册资本|工商注册时间", ["营业执照", "注册地址", "住所", "法定代表人", "注册资本", "成立日期"]),
        (r"社保|员工|职工|从业人员|研发人员", ["社保", "职工", "员工", "人数", "研发人员", "参保人数"]),
        (r"营业收入|利润|税额|资产|负债|财务|审计|研发费用|研发投入", ["财务", "审计", "营业收入", "利润", "纳税", "资产", "负债", "研发费用", "研发投入"]),
        (r"主导产品|产品|服务|细分市场|市场占有率|领军企业", ["主导产品", "产品", "服务", "细分市场", "市场占有率", "行业领军"]),
        (r"专利|知识产权|软著|商标", ["专利", "知识产权", "软著", "商标"]),
        (r"标准|体系认证|质量|品牌|奖励|荣誉|认定|称号", ["标准", "认证", "质量", "品牌", "奖励", "荣誉", "认定", "称号"]),
        (r"绿色|低碳|碳排放|碳足迹|能源管理", ["绿色", "低碳", "碳排放", "碳足迹", "能源管理", "绿色产品", "绿色工厂"]),
        (r"研发机构|研发中心|技术中心|创新", ["研发机构", "研发中心", "技术中心", "创新"]),
        (r"融资|估值|投资|上市", ["融资", "估值", "投资", "上市"]),
        (r"安全|质量|环保|环境|污染|偷漏税|违法|违规|信用", ["安全", "质量", "环保", "环境", "污染", "偷漏税", "违法", "违规", "信用"]),
        (r"声明|承诺|真实性", ["声明", "承诺", "真实性"]),
        (r"网址|网站", ["网址", "网站", "http", "www"]),
    ]
    for pattern, values in keyword_rules:
        if re.search(pattern, text):
            keywords.extend(values)

    for chunk in re.split(r"[，,、/（）()；;：:\s]+", label):
        chunk = _clean_text(chunk)
        if 2 <= len(chunk) <= 12:
            keywords.append(chunk)

    seen: set[str] = set()
    result: list[str] = []
    for item in keywords:
        item = _clean_text(item)
        if item and item not in seen:
            result.append(item)
            seen.add(item)
    return result[:12]


def _snippet_around(text: str, keyword: str, limit: int = MAX_EVIDENCE_SNIPPET_CHARS) -> str:
    idx = text.find(keyword)
    if idx < 0:
        return _clean_text(text, limit)
    radius = max(120, limit // 2)
    start = max(0, idx - radius)
    end = min(len(text), idx + len(keyword) + radius)
    return _clean_text(text[start:end], limit)


def _evidence_for_target(target: dict[str, Any], materials: list[Material]) -> dict[str, Any]:
    keywords = _target_keywords(target)
    rows: list[dict[str, Any]] = []
    if not keywords:
        return {
            "target_id": target.get("target_id"),
            "field_label": target.get("field_label"),
            "keywords": [],
            "evidence": [],
        }

    for material in materials:
        search_text = _material_search_text(material)
        if not search_text:
            continue
        compact = search_text.lower()
        matched = [kw for kw in keywords if kw and kw.lower() in compact]
        if not matched:
            continue
        filename_hit = any(kw.lower() in _clean_text(material.file_name).lower() for kw in matched)
        type_hit = any(kw.lower() in _clean_text(material.material_type).lower() for kw in matched)
        score = len(matched) + (2 if filename_hit else 0) + (1 if type_hit else 0)
        best_keyword = matched[0]
        rows.append(
            {
                "material_id": material.id,
                "file_name": material.file_name,
                "material_type": material.material_type or "",
                "category": material.category,
                "score": score,
                "matched_keywords": matched[:6],
                "snippet": _snippet_around(search_text, best_keyword),
            }
        )

    rows.sort(key=lambda item: item["score"], reverse=True)
    return {
        "target_id": target.get("target_id"),
        "field_label": target.get("field_label"),
        "keywords": keywords,
        "evidence": rows[:MAX_EVIDENCE_PER_TARGET],
    }


def _evidence_context_for_targets(targets: list[dict[str, Any]], materials: list[Material]) -> list[dict[str, Any]]:
    return [_evidence_for_target(target, materials) for target in targets]


def _suggest_material_for_target(target: dict[str, Any]) -> str:
    text = f"{target.get('field_label') or ''} {target.get('row_context') or ''} {target.get('target_text') or ''}"
    if re.search(r"LOGO|logo|照片|图片|截图|图像|经营场所|办公场所|厂房|场地", text):
        return "上传该字段对应的图片、照片或网页截图。"
    if re.search(r"财务|报表|审计|收入|利润|税额|费用|资产|负债|研发投入|研发费用|加计扣除|A107012", text):
        return "上传近三年财务报表、上年度审计报告、研发费用加计扣除明细表或最近一期财务报表。"
    if re.search(r"社保|员工|职工|从业人员|研发人员", text):
        return "上传社保缴纳证明、人员花名册或研发人员统计证明。"
    if re.search(r"专利|知识产权|软著|商标|著作权", text):
        return "上传知识产权证书、专利/软著清单或权属证明。"
    if re.search(r"产品|服务|主营|主导|细分市场|市场占有|客户|案例|项目", text):
        return "上传主营产品说明、项目介绍、客户案例、合同/验收材料或市场占有率证明。"
    if re.search(r"质量|安全|环保|环境|污染|偷漏税|违法|违规|信用|异常|失信", text):
        return "上传合规经营承诺、信用查询结果或主管部门证明；若官方无专项要求，可先补充企业合规承诺。"
    if re.search(r"承诺|声明|真实性|盖章", text):
        return "上传真实性声明、承诺书或按官方模板盖章后的文件。"
    return "上传能证明该字段事实的材料，或先在企业画像中补充结构化信息。"


def _audit_material_category_for_target(target: dict[str, Any]) -> dict[str, Any]:
    text = f"{target.get('field_label') or ''} {target.get('row_context') or ''} {target.get('target_text') or ''}"
    if re.search(r"登记注册|法人资格|中小企业|划型|信用|失信|异常|违法|违规|禁止|限制|淘汰", text):
        return {
            "category": "qualification",
            "category_label": "申报资格/前提条件",
            "priority": 1,
            "missing_reason": "该字段用于判断企业是否具备申报资格，需要企业画像或资格证明支撑。",
        }
    if re.search(r"营业执照|申请表|真实性|声明|承诺|财务|报表|审计|收入|利润|税金|费用|资产|负债|研发投入|研发费用|A107012|社保|员工|职工", text):
        return {
            "category": "required",
            "category_label": "官方必交/核心材料",
            "priority": 2,
            "missing_reason": "该字段通常来自官方要求的申报材料或核心佐证材料，缺少证据会影响材料包完整性。",
        }
    if re.search(r"上市|融资|估值|轮次|绿色|奖项|称号|认定|资质|认证|知识产权|专利|软著|商标|研发机构|技术中心", text):
        return {
            "category": "conditional",
            "category_label": "条件性/加分材料",
            "priority": 3,
            "missing_reason": "该字段属于条件性事实或加分佐证，有材料则填写并勾选，没有材料不应硬填。",
        }
    if re.search(r"主导产品|主营|产品|服务|细分市场|市场占有|客户|案例|项目|行业|联系方式|联系人|电话|手机|邮箱|地址|邮编", text):
        return {
            "category": "field_evidence",
            "category_label": "申请表字段佐证",
            "priority": 4,
            "missing_reason": "该字段需要企业画像、上传材料或人工确认来支撑填写。",
        }
    return {
        "category": "field_evidence",
        "category_label": "申请表字段佐证",
        "priority": 4,
        "missing_reason": "暂未找到可直接采用的结构化证据，需要补充材料或人工确认。",
    }


def _field_evidence_constraints_for_targets(
    targets: list[dict[str, Any]],
    *,
    local_decisions: list[dict[str, Any]],
    image_decisions: list[dict[str, Any]],
    target_evidence: list[dict[str, Any]],
    feedback_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    local_by_target = {str(item.get("target_id")): item for item in local_decisions if item.get("target_id")}
    image_by_target = {str(item.get("target_id")): item for item in image_decisions if item.get("target_id")}
    evidence_by_target = {str(item.get("target_id")): item for item in target_evidence if item.get("target_id")}
    rows: list[dict[str, Any]] = []

    for target in targets:
        target_id = str(target.get("target_id") or "")
        label = _target_label(target)
        feedback = _feedback_for_target(target, feedback_index)
        feedback_status = _clean_text(feedback.get("status")) if feedback else ""
        manual_feedback_value = _manual_feedback_value(feedback)
        audit_category = _audit_material_category_for_target(target)
        row = {
            "target_id": target_id,
            "field_label": label,
            "status": "missing",
            "status_label": "缺少可填依据",
            "material_category": audit_category["category"],
            "material_category_label": audit_category["category_label"],
            "priority": audit_category["priority"],
            "missing_reason": audit_category["missing_reason"],
            "source_type": "none",
            "source_name": "",
            "evidence": "",
            "suggested_material": _suggest_material_for_target(target),
            "action": "先上传或补充该字段对应材料，再执行智能填表。",
            "can_auto_fill": False,
            "can_llm_propose": False,
            "requires_confirm": True,
        }

        if feedback_status == "source_correct":
            row.update(
                {
                    "status": "located",
                    "status_label": "用户已确认",
                    "source_type": "user_feedback",
                    "source_name": "用户确认反馈",
                    "value": manual_feedback_value,
                    "evidence": _clean_text(feedback.get("note")) if feedback else "",
                    "confidence": 0.99,
                    "suggested_material": "",
                    "action": "用户已确认该候选来源正确，下一轮智能填表优先采用。",
                    "can_auto_fill": True,
                    "requires_confirm": False,
                    "feedback_status": feedback_status,
                    "feedback_note": _clean_text(feedback.get("note")) if feedback else "",
                }
            )
        elif feedback_status == "not_required":
            row.update(
                {
                    "status": "not_required",
                    "status_label": "用户标记无需填写",
                    "suggested_material": "",
                    "action": "用户已标记该字段无需填写，本次填表跳过。",
                    "requires_confirm": False,
                    "feedback_status": feedback_status,
                    "feedback_note": _clean_text(feedback.get("note")) if feedback else "",
                }
            )
        elif feedback_status == "source_wrong":
            row.update(
                {
                    "status": "source_wrong",
                    "status_label": "来源被用户否定",
                    "action": "用户反馈原来源不对，需重新上传或选择能证明该字段的材料。",
                    "feedback_status": feedback_status,
                    "feedback_note": _clean_text(feedback.get("note")) if feedback else "",
                }
            )
        elif target_id in image_by_target:
            decision = image_by_target[target_id]
            row.update(
                {
                    "status": "image",
                    "status_label": "图片已定位",
                    "source_type": decision.get("source_type") or "uploaded_material",
                    "source_name": decision.get("source_name") or "",
                    "value": decision.get("value") or "",
                    "evidence": decision.get("evidence") or "",
                    "confidence": decision.get("confidence"),
                    "suggested_material": "",
                    "action": "已定位可插入图片，智能填表会写入该图片字段。",
                    "can_auto_fill": True,
                    "requires_confirm": False,
                }
            )
        elif target_id in local_by_target:
            decision = local_by_target[target_id]
            row.update(
                {
                    "status": "located",
                    "status_label": "企业画像可填",
                    "source_type": decision.get("source_type") or "enterprise_profile",
                    "source_name": decision.get("source_name") or "",
                    "value": decision.get("value") or "",
                    "evidence": decision.get("evidence") or "",
                    "confidence": decision.get("confidence"),
                    "suggested_material": "",
                    "action": "已定位企业画像或结构化材料字段，智能填表可直接采用。",
                    "can_auto_fill": True,
                    "requires_confirm": False,
                }
            )
        else:
            evidence = evidence_by_target.get(target_id) or {}
            evidence_rows = evidence.get("evidence") if isinstance(evidence.get("evidence"), list) else []
            if evidence_rows:
                top = evidence_rows[0] if isinstance(evidence_rows[0], dict) else {}
                row.update(
                    {
                        "status": "needs_confirm",
                        "status_label": "已有候选材料",
                        "source_type": "uploaded_material_candidate",
                        "source_name": _clean_text(top.get("file_name")),
                        "evidence": _clean_text(top.get("snippet"), 220),
                        "suggested_material": "",
                        "action": "已找到候选材料，大模型只能生成待确认值，用户核对后再正式采用。",
                        "can_llm_propose": True,
                        "source_material_id": _clean_text(top.get("material_id")),
                        "source_material_file_name": _clean_text(top.get("file_name")),
                        "source_evidence_terms": top.get("matched_keywords") if isinstance(top.get("matched_keywords"), list) else [],
                    }
                )

        rows.append(row)
    return rows


def _constraint_index(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item.get("target_id")): item for item in rows if item.get("target_id")}


def _target_allowed_by_constraint(target: dict[str, Any], constraints: dict[str, dict[str, Any]]) -> bool:
    constraint = constraints.get(str(target.get("target_id") or ""))
    if not constraint:
        return True
    return str(constraint.get("status") or "") not in {"not_required", "source_wrong", "missing"}


def _target_llm_proposal_allowed(target: dict[str, Any], constraints: dict[str, dict[str, Any]]) -> bool:
    constraint = constraints.get(str(target.get("target_id") or ""))
    return bool(constraint and constraint.get("can_llm_propose"))


def _apply_field_evidence_constraints_to_decisions(
    decisions: list[dict[str, Any]],
    constraints: dict[str, dict[str, Any]],
    *,
    allow_placeholders: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    accepted: list[dict[str, Any]] = []
    needs_confirm: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []

    for decision in decisions:
        target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
        target_id = str(decision.get("target_id") or target.get("target_id") or "")
        constraint = constraints.get(target_id)
        if not constraint:
            accepted.append(decision)
            continue
        status = str(constraint.get("status") or "")
        if status in {"missing", "source_wrong", "not_required"}:
            suppressed.append(
                {
                    **{k: v for k, v in decision.items() if k != "target"},
                    "constraint_status": status,
                    "review_reason": constraint.get("action") or "字段证据不足，本次不自动填写。",
                    "suggested_material": constraint.get("suggested_material") or "",
                }
            )
            continue
        if status == "needs_confirm":
            constrained = {**decision}
            constrained["action"] = "need_user_confirm"
            constrained["review_reason"] = constraint.get("action") or "已有候选材料，但需人工核对后采用。"
            constrained["source_type"] = constrained.get("source_type") or constraint.get("source_type")
            constrained["source_name"] = constrained.get("source_name") or constraint.get("source_name")
            constrained["evidence"] = constrained.get("evidence") or constraint.get("evidence")
            constrained["constraint_status"] = status
            try:
                old_confidence = float(constrained.get("confidence") or 0.0)
            except (TypeError, ValueError):
                old_confidence = 0.0
            constrained["confidence"] = min(old_confidence, 0.68)
            if allow_placeholders and constrained.get("value"):
                value_text = str(constrained["value"])
                constrained["value"] = value_text if value_text.startswith("待确认") else f"待确认：{value_text}"
            elif allow_placeholders:
                constrained["value"] = _placeholder_value(target, constrained["review_reason"])
            needs_confirm.append(constrained)
            continue
        accepted.append(decision)
    return accepted, needs_confirm, suppressed


def _is_image_target(target: dict[str, Any]) -> bool:
    return target.get("target_kind") == "image_cell"


def _image_targets_for_report(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for target in targets:
        if not _is_image_target(target):
            continue
        rows.append(
            {
                "target_id": target.get("target_id"),
                "field_label": target.get("field_label"),
                "raw_label": target.get("raw_label"),
                "target_kind": target.get("target_kind"),
                "target_text": target.get("target_text"),
                "row_context": target.get("row_context"),
                "table_index": target.get("table_index"),
                "row_index": target.get("row_index"),
                "col_index": target.get("col_index"),
            }
        )
    return rows


def _trusted_material_roots() -> list[Path]:
    roots: list[Path] = []
    for root in (
        Path(settings.UPLOAD_DIR),
        ROOT_DIR / "uploads",
        ROOT_DIR / "data",
        ROOT_DIR,
    ):
        try:
            resolved = root.resolve()
        except Exception:
            continue
        # Never trust the filesystem root as an attachment boundary.
        if str(resolved) in {resolved.anchor, "/", "\\"}:
            continue
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _is_trusted_material_path(path: Path, trusted_roots: list[Path]) -> bool:
    for root in trusted_roots:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _candidate_material_paths(raw_path: str) -> list[Path]:
    raw = str(raw_path or "").strip()
    if not raw:
        return []

    normalized = raw.replace("\\", "/")
    stripped = normalized.lstrip("./")
    direct = Path(raw)
    candidates: list[Path] = []
    if direct.is_absolute():
        candidates.append(direct)
    else:
        candidates.extend([Path.cwd() / direct, ROOT_DIR / direct, ROOT_DIR / stripped])

    marker_value = f"/{stripped}"
    if marker_value.startswith("/uploads/"):
        suffix = stripped[len("uploads/") :]
        candidates.extend([Path(settings.UPLOAD_DIR) / suffix, ROOT_DIR / "uploads" / suffix])
    elif "/uploads/" in marker_value:
        suffix = marker_value.split("/uploads/", 1)[1]
        candidates.extend([Path(settings.UPLOAD_DIR) / suffix, ROOT_DIR / "uploads" / suffix])

    if marker_value.startswith("/data/"):
        suffix = stripped[len("data/") :]
        candidates.append(ROOT_DIR / "data" / suffix)
    elif "/data/" in marker_value:
        suffix = marker_value.split("/data/", 1)[1]
        candidates.append(ROOT_DIR / "data" / suffix)

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            key = str(candidate.resolve())
        except Exception:
            key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def _resolve_uploaded_material_path(material: Material) -> Path | None:
    if not material.file_path:
        return None
    trusted_roots = _trusted_material_roots()
    for candidate in _candidate_material_paths(str(material.file_path)):
        try:
            resolved = candidate.resolve()
        except Exception:
            continue
        if not resolved.is_file():
            continue
        if _is_trusted_material_path(resolved, trusted_roots):
            return resolved
    return None


def _appendix_debug(debug: list[dict[str, Any]] | None, **payload: Any) -> None:
    if debug is None or len(debug) >= 120:
        return
    debug.append(payload)


def _image_cache_key(value: Any) -> str:
    key = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(value or "image")).strip("._")
    return (key or "image")[:90]


def _image_source_for_material(material: Material) -> tuple[Path, str] | None:
    source_path = _resolve_uploaded_material_path(material)
    if not source_path:
        return None
    suffix = source_path.suffix.lower()
    if suffix in IMAGE_INSERT_EXTS:
        return source_path, "uploaded_image"
    if suffix in PDF_EXTS:
        return source_path, "pdf_page_image"
    return None


def _render_pdf_page_to_image(pdf_path: Path, material_id: str, page_index: int, target_id: str = "") -> Path | None:
    try:
        import fitz
    except ImportError:
        return None

    IMAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_key = _image_cache_key(f"{material_id}_{target_id}_page{page_index + 1}")
    output_path = IMAGE_CACHE_DIR / f"{cache_key}.png"
    if output_path.exists() and output_path.is_file():
        return output_path
    try:
        with fitz.open(pdf_path) as doc:
            if page_index < 0 or page_index >= doc.page_count:
                return None
            page = doc.load_page(page_index)
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            pix.save(output_path)
    except Exception:
        return None
    return output_path if output_path.exists() else None


def _pdf_page_score(
    page_text: str,
    image_count: int,
    page_index: int,
    keywords: list[str],
    target: dict[str, Any] | None,
) -> tuple[int, list[str]]:
    text = _clean_text(page_text).lower()
    matched: list[str] = []
    score = max(0, 3 - page_index)
    for keyword in keywords:
        key = _clean_text(keyword).lower()
        if not key:
            continue
        if key in text:
            matched.append(keyword)
            score += 10
    target_text = _clean_text(
        f"{(target or {}).get('field_label') or ''} {(target or {}).get('row_context') or ''} {(target or {}).get('target_text') or ''}"
    ).lower()
    if "logo" in target_text or "标识" in target_text:
        logo_hits = [item for item in ("logo", "商标", "标识") if item in text]
        matched.extend(item for item in logo_hits if item not in matched)
        score += 8 * len(logo_hits)
    if "产品" in target_text:
        product_hits = [item for item in ("产品", "平台", "系统", "设备", "照片", "图片") if item in text]
        matched.extend(item for item in product_hits if item not in matched)
        score += 4 * len(product_hits)
    if "经营场所" in target_text or "办公场所" in target_text:
        site_hits = [item for item in ("经营场所", "办公场所", "厂房", "场地", "门头") if item in text]
        matched.extend(item for item in site_hits if item not in matched)
        score += 6 * len(site_hits)
    if image_count:
        score += min(8, image_count * 2)
    if image_count and len(text) < 80:
        score += 3
    return score, matched[:8]


def _select_pdf_page_for_image(
    pdf_path: Path,
    material: Material,
    target: dict[str, Any] | None,
    keywords: list[str],
) -> tuple[int, str, list[str]] | None:
    try:
        import fitz
    except ImportError:
        return None

    try:
        with fitz.open(pdf_path) as doc:
            if doc.page_count < 1:
                return None
            best_page = 0
            best_score = -1
            best_matched: list[str] = []
            scan_pages = min(doc.page_count, MAX_PDF_IMAGE_SCAN_PAGES)
            for page_index in range(scan_pages):
                page = doc.load_page(page_index)
                try:
                    page_text = page.get_text("text")
                except Exception:
                    page_text = ""
                try:
                    image_count = len(page.get_images(full=True))
                except Exception:
                    image_count = 0
                score, matched = _pdf_page_score(page_text, image_count, page_index, keywords, target)
                if score > best_score:
                    best_page = page_index
                    best_score = score
                    best_matched = matched
    except Exception:
        return None

    reason = (
        f"选择PDF第{best_page + 1}页"
        + (f"，命中关键词：{'、'.join(best_matched)}" if best_matched else "，未命中明确关键词，按图片页和页序兜底")
    )
    return best_page, reason, best_matched


def _prepared_image_for_material(
    material: Material,
    target: dict[str, Any] | None = None,
    keywords: list[str] | None = None,
) -> dict[str, Any] | None:
    source = _image_source_for_material(material)
    if not source:
        return None
    source_path, source_type = source
    if source_type == "uploaded_image":
        return {
            "path": source_path,
            "source_type": source_type,
            "page": None,
            "reason": "上传文件本身为图片",
            "matched_keywords": [],
        }
    selected = _select_pdf_page_for_image(source_path, material, target, keywords or [])
    if not selected:
        selected = (0, "PDF page selection had no confident keyword match; rendered page 1 as fallback.", [])
    page_index, reason, matched_keywords = selected
    image_path = _render_pdf_page_to_image(
        source_path,
        _clean_text(material.id) or source_path.stem,
        page_index,
        _clean_text((target or {}).get("target_id")),
    )
    if not image_path:
        return None
    return {
        "path": image_path,
        "source_type": source_type,
        "page": page_index + 1,
        "reason": reason,
        "matched_keywords": matched_keywords,
    }


def _image_intents_for_target(target: dict[str, Any]) -> list[tuple[str, list[str]]]:
    text = f"{target.get('field_label') or ''} {target.get('row_context') or ''} {target.get('target_text') or ''}"
    intents: list[tuple[str, list[str]]] = []
    if re.search(r"LOGO|logo|标识", text):
        intents.append(("企业LOGO", ["logo", "LOGO", "标识", "企业LOGO"]))
    if re.search(r"经营场所|办公场所|场地|厂房", text):
        intents.append(("经营场所", ["经营场所", "办公场所", "场地", "厂房", "门头"]))
    if re.search(r"主导产品|产品照片|产品图片|产品", text):
        intents.append(("主导产品", ["主导产品", "产品", "照片", "图片"]))
    if re.search(r"截图|网页|查询结果", text):
        intents.append(("截图", ["截图", "网页", "查询结果", "页面"]))
    if not intents:
        intents.append(("图片", ["照片", "图片", "截图", "LOGO", "logo"]))
    return intents


def _score_image_material(material: Material, keywords: list[str]) -> int:
    if not _image_source_for_material(material):
        return 0
    haystack = "\n".join(
        _clean_text(item)
        for item in [
            material.file_name,
            material.material_type,
            material.category,
            material.ocr_content,
            _flatten_json_text(material.extracted_data, 1200),
            _flatten_json_text(material.review_detail, 800),
        ]
        if _clean_text(item)
    )
    haystack_lower = haystack.lower()
    score = 1
    for keyword in keywords:
        keyword_lower = keyword.lower()
        if keyword_lower and keyword_lower in haystack_lower:
            score += 3
        if keyword_lower and keyword_lower in _clean_text(material.file_name).lower():
            score += 4
        if keyword_lower and keyword_lower in _clean_text(material.material_type).lower():
            score += 2
    return score


def _image_binding_score(material: Material, target: dict[str, Any]) -> int:
    if not _image_source_for_material(material):
        return 0

    data = _as_dict(material.extracted_data)
    official = _as_dict(data.get("official_material"))
    template_id = _clean_text(data.get("material_template_id") or official.get("id"))
    template_name = _clean_text(data.get("material_template_name") or official.get("name"))
    template_category = _clean_text(data.get("material_template_category") or official.get("category"))
    target_id = _clean_text(target.get("target_id"))
    field_label = _clean_text(target.get("field_label"))

    if template_id and target_id and template_id == target_id:
        return 120
    if template_category in {"image_field", "form_field"} and template_name and field_label:
        if template_name == field_label:
            return 100
        if template_name in field_label or field_label in template_name:
            return 90
    return 0


def _feedback_key(value: Any) -> str:
    return _clean_text(value).lower()


def _target_label(target: dict[str, Any]) -> str:
    return _clean_text(target.get("field_label") or target.get("raw_label") or target.get("label"))


def _field_feedback_index(rows: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        for key in (_feedback_key(row.get("target_id")), _feedback_key(row.get("field_label"))):
            if key:
                index[key] = row
    return index


def _feedback_for_target(target: dict[str, Any], feedback_index: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    for key in (_feedback_key(target.get("target_id")), _feedback_key(_target_label(target))):
        if key and key in feedback_index:
            return feedback_index[key]
    return None


def _feedback_status(target: dict[str, Any], feedback_index: dict[str, dict[str, Any]]) -> str:
    feedback = _feedback_for_target(target, feedback_index)
    return _clean_text(feedback.get("status")) if feedback else ""


def _feedback_constraints_for_targets(
    targets: list[dict[str, Any]],
    feedback_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for target in targets:
        feedback = _feedback_for_target(target, feedback_index)
        if not feedback:
            continue
        rows.append(
            {
                "target_id": target.get("target_id"),
                "field_label": _target_label(target),
                "status": _clean_text(feedback.get("status")),
                "note": _clean_text(feedback.get("note")),
                "source_name": _clean_text(feedback.get("source_name")),
                "material_id": _clean_text(feedback.get("material_id")),
                "material_file_name": _clean_text(feedback.get("material_file_name")),
            }
        )
    return rows


def _manual_feedback_value(feedback: dict[str, Any] | None) -> str:
    if not feedback:
        return ""
    if _clean_text(feedback.get("status")) != "source_correct":
        return ""
    note = _clean_text(feedback.get("note"), 1200)
    match = re.search(r"用户修改后采用[:：]\s*(.+)$", note)
    if not match:
        return ""
    return _clean_text(match.group(1), 1000)


def _manual_feedback_decisions(
    targets: list[dict[str, Any]],
    feedback_index: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    decisions: list[dict[str, Any]] = []
    for target in targets:
        feedback = _feedback_for_target(target, feedback_index)
        value = _manual_feedback_value(feedback)
        if not value:
            continue
        decisions.append(
            {
                "target": target,
                "target_id": target["target_id"],
                "field_label": _target_label(target),
                "action": "fill",
                "value": _format_review_value_for_target(value, target),
                "source_type": "user_feedback",
                "source_name": "用户确认反馈",
                "evidence": _clean_text(feedback.get("note")) if feedback else "",
                "confidence": 0.99,
                "feedback_status": "source_correct",
                "feedback_note": _clean_text(feedback.get("note")) if feedback else "",
            }
        )
    return decisions


def _confirmed_feedback_decision(decision: dict[str, Any], feedback: dict[str, Any] | None) -> dict[str, Any]:
    confirmed = {**decision}
    if confirmed.get("action") != "insert_image":
        confirmed["action"] = "fill"
    confirmed["value"] = _strip_review_value_prefix(confirmed.get("value"))
    for key in ("needs_review", "review_status", "review_reason", "constraint_status"):
        confirmed.pop(key, None)
    try:
        old_confidence = float(confirmed.get("confidence") or 0.0)
    except (TypeError, ValueError):
        old_confidence = 0.0
    confirmed["confidence"] = max(old_confidence, 0.95)
    confirmed["feedback_status"] = "source_correct"
    if feedback:
        confirmed["feedback_note"] = _clean_text(feedback.get("note"))
        confirmed["source_name"] = (
            _clean_text(confirmed.get("source_name"))
            or _clean_text(feedback.get("material_file_name"))
            or _clean_text(feedback.get("source_name"))
        )
    return confirmed


def _target_allowed_by_feedback(target: dict[str, Any], feedback_index: dict[str, dict[str, Any]]) -> bool:
    return _feedback_status(target, feedback_index) != "not_required"


def _target_blocks_local_fill(target: dict[str, Any], feedback_index: dict[str, dict[str, Any]]) -> bool:
    return _feedback_status(target, feedback_index) in {"not_required", "source_wrong"}


def _target_blocks_image_fill(target: dict[str, Any], feedback_index: dict[str, dict[str, Any]]) -> bool:
    status = _feedback_status(target, feedback_index)
    return status in {"not_required", "source_wrong"}


def _image_fill_decisions(
    targets: list[dict[str, Any]],
    materials: list[Material],
    feedback_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    feedback_index = feedback_index or {}
    decisions: list[dict[str, Any]] = []
    for target in targets:
        if not _is_image_target(target):
            continue
        if _target_blocks_image_fill(target, feedback_index):
            continue
        selected: list[dict[str, Any]] = []
        used_material_ids: set[str] = set()

        bound_ranked = sorted(
            (
                (_image_binding_score(material, target), material)
                for material in materials
            ),
            key=lambda item: item[0],
            reverse=True,
        )
        bound_score, bound_material = bound_ranked[0] if bound_ranked else (0, None)
        if bound_material and bound_score > 0:
            bound_keywords = [keyword for _, keywords in _image_intents_for_target(target) for keyword in keywords]
            prepared = _prepared_image_for_material(bound_material, target, bound_keywords)
            if prepared:
                image_path = prepared["path"]
                used_material_ids.add(bound_material.id)
                selected.append(
                    {
                        "intent": "用户指定图片",
                        "material_id": bound_material.id,
                        "file_name": bound_material.file_name,
                        "material_type": bound_material.material_type or "",
                        "image_path": str(image_path),
                        "image_source_type": prepared["source_type"],
                        "page": prepared["page"],
                        "match_reason": prepared["reason"],
                        "matched_keywords": prepared["matched_keywords"],
                        "score": bound_score,
                        "binding": "field_target",
                    }
                )

        if not selected:
            for intent_name, keywords in _image_intents_for_target(target):
                ranked = sorted(
                    (
                        (_score_image_material(material, keywords), material)
                        for material in materials
                        if material.id not in used_material_ids
                    ),
                    key=lambda item: item[0],
                    reverse=True,
                )
                best_score, best_material = ranked[0] if ranked else (0, None)
                if not best_material or best_score <= 1:
                    continue
                prepared = _prepared_image_for_material(best_material, target, keywords)
                if not prepared:
                    continue
                image_path = prepared["path"]
                used_material_ids.add(best_material.id)
                selected.append(
                    {
                        "intent": intent_name,
                        "material_id": best_material.id,
                        "file_name": best_material.file_name,
                        "material_type": best_material.material_type or "",
                        "image_path": str(image_path),
                        "image_source_type": prepared["source_type"],
                        "page": prepared["page"],
                        "match_reason": prepared["reason"],
                        "matched_keywords": prepared["matched_keywords"],
                        "score": best_score,
                    }
                )

        if not selected:
            continue

        has_field_binding = any(item.get("binding") == "field_target" for item in selected)
        image_evidence = "；".join(
            f"{item['file_name']}（{item.get('match_reason') or item.get('image_source_type') or '图片材料'}）"
            for item in selected
        )
        decisions.append(
            {
                "target": target,
                "target_id": target["target_id"],
                "field_label": target.get("field_label"),
                "action": "insert_image",
                "value": "；".join(f"{item['intent']}：{item['file_name']}" for item in selected),
                "image_paths": [item["image_path"] for item in selected],
                "image_sources": selected,
                "source_type": "uploaded_material",
                "source_name": "；".join(item["file_name"] for item in selected),
                "evidence": image_evidence
                or (
                    "根据用户指定的图片字段绑定插入。"
                    if has_field_binding
                    else "根据图片字段与上传材料文件名/类型匹配并插入。"
                ),
                "confidence": 0.92 if has_field_binding else 0.82,
            }
        )
    return decisions


def _material_fact_text(material: Material) -> str:
    parts = [
        material.file_name,
        material.ocr_content,
        _flatten_json_text(material.review_detail, 1200),
    ]
    return "\n".join(part for part in (_clean_text(item) for item in parts) if part)


def _unique_source_names(materials: list[Material]) -> str:
    seen: set[str] = set()
    names: list[str] = []
    for material in materials:
        name = _clean_text(material.file_name)
        key = _clean_text(material.id) or name
        if not name or key in seen:
            continue
        seen.add(key)
        names.append(name)
    return "；".join(names[:6])


def _materials_matching(
    materials: list[Material],
    pattern: str,
    *,
    exclude_pattern: str | None = None,
) -> list[Material]:
    rows: list[Material] = []
    for material in materials:
        text = _material_fact_text(material)
        if not text:
            continue
        if exclude_pattern and re.search(exclude_pattern, text, flags=re.I):
            continue
        if re.search(pattern, text, flags=re.I):
            rows.append(material)
    return rows


def _profile_text_for_choice(enterprise: Enterprise) -> str:
    return _flatten_json_text(_enterprise_context(enterprise), 4000)


def _append_choice(
    selected_options: list[str],
    notes: list[str],
    source_materials: list[Material],
    option: str,
    note: str,
    matches: list[Material],
) -> None:
    if not matches:
        return
    if "是" not in selected_options:
        selected_options.append("是")
    if option not in selected_options:
        selected_options.append(option)
    if note not in notes:
        notes.append(note)
    source_materials.extend(matches)


def _choice_decision(
    target: dict[str, Any],
    selected_options: list[str],
    notes: list[str],
    source_materials: list[Material],
    evidence: str,
) -> dict[str, Any] | None:
    if not selected_options:
        return None
    source_name = _unique_source_names(source_materials) or "企业画像/上传材料"
    value = "；".join(notes) if notes else "；".join(selected_options)
    return {
        "target": target,
        "target_id": target["target_id"],
        "field_label": target.get("field_label"),
        "action": "fill",
        "value": value,
        "selected_options": selected_options,
        "source_type": "uploaded_material",
        "source_name": source_name,
        "evidence": evidence,
        "confidence": 0.86,
        "needs_review": True,
        "review_reason": "根据上传材料定位到可勾选项，已先写入，提交前请用户复核。",
    }


def _choice_fill_decision_for_target(
    target: dict[str, Any],
    enterprise: Enterprise,
    materials: list[Material],
) -> dict[str, Any] | None:
    label = _normalize_label(str(target.get("field_label") or target.get("raw_label") or ""))
    row_text = f"{target.get('target_text') or ''} {target.get('row_context') or ''}"
    selected: list[str] = []
    notes: list[str] = []
    sources: list[Material] = []
    profile_text = _profile_text_for_choice(enterprise)

    if "企业获得的管理体系认证" in label:
        _append_choice(selected, notes, sources, "ISO9000质量管理体系认证", "ISO9000质量管理体系认证", _materials_matching(materials, r"ISO\s*9000|ISO\s*9001|质量管理体系认证"))
        _append_choice(selected, notes, sources, "ISO14000环境管理体系认证", "ISO14000环境管理体系认证", _materials_matching(materials, r"ISO\s*14000|ISO\s*14001|环境管理体系认证"))
        _append_choice(selected, notes, sources, "OHSAS18000职业安全健康管理体系认证", "OHSAS18000职业安全健康管理体系认证", _materials_matching(materials, r"OHSAS\s*18000|职业安全健康管理体系|职业健康安全管理体系"))
        other = _materials_matching(materials, r"信息安全管理体系|ISO\s*27001|能源管理体系|知识产权管理体系")
        _append_choice(selected, notes, sources, "其他", "其他：信息安全/能源/知识产权等管理体系认证", other)
        return _choice_decision(target, selected, notes, sources, "根据已上传体系认证证书匹配管理体系认证选项。")

    if "是否实现绿色低碳发展" in label:
        _append_choice(selected, notes, sources, "绿色产品", "绿色产品", _materials_matching(materials, r"绿色产品"))
        _append_choice(selected, notes, sources, "绿色车间", "绿色车间", _materials_matching(materials, r"绿色车间"))
        _append_choice(selected, notes, sources, "绿色工厂", "绿色工厂", _materials_matching(materials, r"绿色工厂"))
        _append_choice(selected, notes, sources, "能源管理体系认证", "能源管理体系认证", _materials_matching(materials, r"能源管理体系认证|ISO\s*50001"))
        _append_choice(selected, notes, sources, "碳排放管理体系认证", "碳排放管理体系认证", _materials_matching(materials, r"碳排放管理体系认证"))
        _append_choice(selected, notes, sources, "产品碳足迹认证", "产品碳足迹认证", _materials_matching(materials, r"产品碳足迹认证|碳足迹认证"))
        return _choice_decision(target, selected, notes, sources, "根据已上传绿色低碳相关证书匹配勾选项。")

    if "是否获得区级及以上技术创新品牌质量人才等奖项资金支持称号认定" in label:
        _append_choice(selected, notes, sources, "高新技术企业", "高新技术企业", _materials_matching(materials, r"高新技术企业"))
        _append_choice(selected, notes, sources, "上海市科技小巨人企业", "上海市科技小巨人企业（含培育）", _materials_matching(materials, r"科技小巨人"))
        _append_choice(selected, notes, sources, "上海市品牌引领示范企业", "上海市品牌引领示范企业（含品牌培育）", _materials_matching(materials, r"品牌引领示范"))
        _append_choice(selected, notes, sources, "上海市专利工作试点示范单位", "上海市专利工作试点示范单位", _materials_matching(materials, r"专利工作试点|专利工作示范"))
        _append_choice(selected, notes, sources, "上海产学研合作优秀项目奖", "上海产学研合作优秀项目奖", _materials_matching(materials, r"产学研合作优秀项目"))
        _append_choice(selected, notes, sources, "创客中国", "“创客中国”中小企业创新创业大赛上海赛区100强", _materials_matching(materials, r"创客中国|创新创业大赛.*100强"))
        if not selected and re.search(r"高新技术企业|科技小巨人|品牌引领|专利工作试点", profile_text):
            selected.extend(["是"])
            notes.append("企业画像包含技术创新/品牌/称号类记录")
        return _choice_decision(target, selected, notes, sources, "根据已上传称号、奖项或认定证书匹配勾选项。")

    if "是否获得市级及以上行业协会重大奖项和称号认定" in label:
        matches = _materials_matching(materials, r"行业协会|协会.*(奖|称号|认定)|重大奖项")
        _append_choice(selected, notes, sources, "是", "已上传市级及以上行业协会奖项或称号证明", matches)
        return _choice_decision(target, selected, notes, sources, "根据已上传行业协会奖项或称号证明匹配是否项。")

    if "主导产品为知名大企业直接配套" in label:
        matches = _materials_matching(materials, r"细分市场领先|知名大企业|直接配套|国家气象信息中心|中科院|清华大学|富国基金")
        _append_choice(selected, notes, sources, "是", "已上传知名客户/直接配套证明", matches)
        return _choice_decision(target, selected, notes, sources, "根据细分市场领先或客户配套证明匹配是否项。")

    if "主导产品是否在产业链关键环节" in label:
        matches = _materials_matching(materials, r"补短板|锻长板|填空白|国内领先|国际先进|细分市场领先")
        _append_choice(selected, notes, sources, "是", "已上传主导产品技术先进性或细分市场领先证明", matches)
        return _choice_decision(target, selected, notes, sources, "根据主导产品技术先进性证明匹配是否项。")

    if "所属领域是否符合本市产业导向" in label:
        if re.search(r"软件|信息技术|人工智能|大数据|数字|互联网|科技", profile_text + row_text):
            selected.extend(["是", "新一代信息技术", "数字创意"])
            notes.append("企业画像/主导业务属于软件、人工智能或数字技术方向")
            return _choice_decision(target, selected, notes, sources, "根据企业画像中的行业与主导业务匹配产业导向选项。")

    return None


def _ip_count_decision_for_target(target: dict[str, Any], materials: list[Material]) -> dict[str, Any] | None:
    label = _normalize_label(str(target.get("field_label") or target.get("raw_label") or ""))
    if "Ⅰ类知识产权" not in label and "I类知识产权" not in label and "Ⅱ类知识产权" not in label and "II类知识产权" not in label:
        return None

    if "Ⅱ类知识产权" in label or "II类知识产权" in label:
        software = _materials_matching(materials, r"软件著作权|计算机软件著作权|软著|Ⅱ类|II类")
        utility = _materials_matching(materials, r"实用新型")
        design = _materials_matching(materials, r"外观设计")
        matched_by_name = {m.id: m for m in [*software, *utility, *design]}
        if not matched_by_name:
            return None
        total = len(matched_by_name)
        value = (
            f"Ⅱ类知识产权总数 {total} 项；其中："
            f"软件著作权 {len({m.id for m in software})} 项，"
            f"实用新型专利 {len({m.id for m in utility})} 项，"
            f"外观设计专利 {len({m.id for m in design})} 项。"
        )
        source_materials = list(matched_by_name.values())
        evidence = "根据已上传Ⅱ类知识产权、软件著作权、实用新型或外观设计证书统计。"
    else:
        invention = _materials_matching(materials, r"发明专利|发明名称|Ⅰ类|(?<!I)I类", exclude_pattern=r"Ⅱ类|II类|实用新型|外观设计|软件著作权|软著")
        matched_by_name = {m.id: m for m in invention}
        if not matched_by_name:
            return None
        total = len(matched_by_name)
        value = f"Ⅰ类知识产权总数 {total} 项，其中：发明专利 {total} 项。"
        source_materials = list(matched_by_name.values())
        evidence = "根据已上传Ⅰ类知识产权或发明专利证书统计。"

    return {
        "target": target,
        "target_id": target["target_id"],
        "field_label": target.get("field_label"),
        "action": "fill",
        "value": value,
        "source_type": "uploaded_material",
        "source_name": _unique_source_names(source_materials),
        "evidence": evidence,
        "confidence": 0.84,
        "needs_review": True,
        "review_reason": "知识产权数量由上传证书数量保守统计，提交前请按官方口径复核。",
    }


def _material_choice_fill_decisions(
    targets: list[dict[str, Any]],
    enterprise: Enterprise,
    materials: list[Material],
    feedback_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    feedback_index = feedback_index or {}
    decisions: list[dict[str, Any]] = []
    for target in targets:
        if _target_blocks_local_fill(target, feedback_index):
            continue
        decision = _choice_fill_decision_for_target(target, enterprise, materials)
        if not decision:
            decision = _ip_count_decision_for_target(target, materials)
        if decision:
            decisions.append(decision)
    return decisions


def _first_field_value(fields: dict[str, str], keys: list[str]) -> tuple[str, str] | None:
    for key in keys:
        value = _clean_text(fields.get(key))
        if value:
            return key, value
    return None


def _parse_decimal(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    text = text.replace(",", "").replace("，", "").replace(" ", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _format_decimal(value: float, unit: str = "") -> str:
    if abs(value - round(value)) < 0.005:
        return f"{int(round(value))}{unit}"
    return f"{value:.2f}".rstrip("0").rstrip(".") + unit


def _finance_amount_factor(text: str) -> float | None:
    head = text[:2000]
    if re.search(r"金额单位\s*[:：]?\s*万\s*元|单位\s*[:：]?\s*万\s*元", head):
        return 1.0
    if re.search(r"金额单位\s*[:：]?\s*(?:人民币)?元|单位\s*[:：]?\s*(?:人民币)?元", head):
        return 0.0001
    return None


def _finance_amount_to_wan(value: float, factor: float | None) -> float:
    if factor is not None:
        return value * factor
    return value / 10000.0 if abs(value) >= 100000 else value


def _is_finance_source_material(material: Material, text: str) -> bool:
    meta = " ".join(
        str(item or "")
        for item in (
            getattr(material, "file_name", ""),
            getattr(material, "material_type", ""),
            getattr(material, "category", ""),
        )
    )
    if re.search(r"税控|财务|审计|A107012|加计扣除|纳税申报|所得税", meta, flags=re.I):
        return True
    return bool(
        re.search(
            r"利润表|资产负债表|现金流量表|税款所属期|企业所得税年度纳税申报|金额单位\s*[:：]?\s*(?:元|万元)",
            text[:3000],
            flags=re.I,
        )
    )


def _finance_line_is_formula(line: str) -> bool:
    compact = re.sub(r"\s+", "", line or "")
    if re.search(r"[A-Za-z]\d+(?:\.\d+)?(?:[-\uFF0D\u2010-\u2015][A-Za-z]?\d+(?:\.\d+)?)+", compact):
        return True
    if any(token in compact for token in ("×", "*", "=", "＝")):
        return True
    return bool(
        re.search(r"[（(]\d+(?:[-－—]\d+){1,}[)）]", compact)
        or re.search(r"\d+[-－—]\d+[-－—]\d+", compact)
    )


def _finance_metric_value_allowed(metric: str, value: float | None) -> bool:
    if value is None:
        return False
    non_negative_metrics = {"营业收入", "主营业务收入", "研发费用总额", "资产总额", "负债总额", "上缴税金"}
    if metric in non_negative_metrics and value < 0:
        return False
    return True


def _join_review_reasons(*reasons: Any) -> str:
    parts: list[str] = []
    for reason in reasons:
        text = _clean_text(reason)
        if text and text not in parts:
            parts.append(text)
    return "；".join(parts)


def _finance_metric_review_reason(metric: str, value: float | None, evidence: Any = "") -> str:
    if value is None:
        return ""
    if metric in {"净利润总额", "利润总额"} and value < 0:
        return f"财务报表显示{metric}为负数，来源行包含“亏损/净亏损”含义，已按原表填入但需复核经营风险。"
    if metric == "负债总额" and value <= 0:
        return "负债总额为零或异常低，请核对资产负债表口径。"
    if metric == "资产总额" and value <= 0:
        return "资产总额为零或异常低，请核对资产负债表口径。"
    if metric == "研发费用总额" and value == 0:
        return "研发费用为 0，请核对是否缺少研发费用明细或加计扣除表。"
    return ""


def _finance_computed_review_reason(metric: str, value: float, numerator: dict[str, Any], denominator: dict[str, Any]) -> str:
    reasons: list[str] = []
    if metric == "净利润率" and value < 0:
        reasons.append("净利润率为负，说明报表显示企业处于亏损状态，提交前请确认亏损口径。")
    if metric == "资产负债率" and value > 100:
        reasons.append("资产负债率超过 100%，说明负债总额高于资产总额，需重点复核审计报告或资产负债表口径。")
    if metric == "研发费用总额占营业收入总额比重" and value > 100:
        reasons.append("研发费用占营业收入比重超过 100%，可能是研发投入高于收入或期间口径不一致，需复核。")
    if metric == "主营业务收入占营业收入总额比重" and (value < 0 or value > 100):
        reasons.append("主营业务收入占比超出 0%-100% 常规范围，请核对主营业务收入与营业收入口径。")
    if abs(value) > 300 and metric.endswith("率"):
        reasons.append("计算比例绝对值过大，请核对分子、分母是否来自同一年度和同一金额单位。")
    return _join_review_reasons(*reasons, numerator.get("review_reason"), denominator.get("review_reason"))


def _mark_review_value(value: str) -> str:
    value = _clean_text(value)
    if not value or "待复核" in value:
        return value
    return f"{value}（待复核）"


def _finance_numbers_from_line(line: str) -> list[float]:
    pairs = _finance_number_pairs(line)
    return [number for _, number in _finance_value_pairs_from_pairs(pairs)]


def _finance_number_pairs(line: str) -> list[tuple[str, float]]:
    pairs: list[tuple[str, float]] = []
    for raw in re.findall(r"[-+]?\d[\d,，]*(?:\.\d+)?", line):
        number = _parse_decimal(raw)
        if number is not None:
            pairs.append((raw, number))
    return pairs


def _finance_value_pairs_from_pairs(pairs: list[tuple[str, float]]) -> list[tuple[str, float]]:
    values = list(pairs)
    while len(values) > 1:
        first_raw, first_value = values[0]
        is_row_no = abs(first_value) < 200 and "," not in first_raw and "，" not in first_raw
        if not is_row_no:
            break
        values = values[1:]
    return values


def _finance_values_after_label(lines: list[str], start_index: int, *, max_scan: int = 5) -> list[float]:
    pairs: list[tuple[str, float]] = []
    for line in lines[start_index : min(len(lines), start_index + max_scan + 1)]:
        pairs.extend(_finance_number_pairs(line))
        if len(_finance_value_pairs_from_pairs(pairs)) >= 2:
            break
    return [number for _, number in _finance_value_pairs_from_pairs(pairs)]


def _finance_metric_context_blocked(metric: str, compact_line: str) -> bool:
    if metric == "净利润总额" and any(token in compact_line for token in ("持续经营净利润", "终止经营净利润")):
        return True
    if metric == "研发费用总额" and any(token in compact_line for token in ("项目数量", "优惠明细表")):
        return True
    if metric in {"营业收入", "主营业务收入"} and any(token in compact_line for token in ("上期金额", "本期金额", "项目栏次")):
        return True
    return False


def _finance_statement_year(material: Material, text: str) -> int | None:
    source = f"{material.file_name or ''}\n{text[:3000]}"
    period = re.search(r"税款所属期\s*[:：]?\s*(20\d{2})[-年/\\.]", source)
    if period:
        return int(period.group(1))
    years = [int(item) for item in re.findall(r"(?<!\d)(20\d{2})(?!\d)", str(material.file_name or ""))]
    if years:
        return max(years)
    years = [int(item) for item in re.findall(r"(?<!\d)(20\d{2})(?!\d)", text[:5000])]
    return max(years) if years else None


def _finance_set_metric(
    index: dict[str, dict[int, dict[str, Any]]],
    metric: str,
    year: int | None,
    value: float | None,
    source_name: str,
    evidence: str,
    score: float,
) -> None:
    if year is None or value is None:
        return
    if not 2000 <= year <= 2100:
        return
    existing = index.setdefault(metric, {}).get(year)
    if existing and float(existing.get("score") or 0) > score:
        return
    row = {
        "metric": metric,
        "year": year,
        "value": value,
        "source_name": source_name,
        "evidence": _clean_text(evidence, 260),
        "score": score,
    }
    review_reason = _finance_metric_review_reason(metric, value, evidence)
    if review_reason:
        row["needs_review"] = True
        row["review_reason"] = review_reason
    index[metric][year] = row


def _finance_index_from_materials(materials: list[Material]) -> dict[str, dict[int, dict[str, Any]]]:
    aliases = {
        "营业收入": ("一、营业收入", "营业收入"),
        "主营业务收入": ("主营业务收入", "主营收入"),
        "研发费用总额": ("研发费用总额", "研发费用", "研发投入"),
        "净利润总额": ("五、净利润", "净利润", "净利润总额"),
        "利润总额": ("四、利润总额", "利润总额"),
        "资产总额": ("资产总计", "资产总额", "资产合计"),
        "负债总额": ("负债合计", "负债总计", "负债总额"),
        "上缴税金": ("上缴税金", "已缴税金", "实缴税金", "纳税总额", "缴纳税金"),
    }
    amount_metrics = set(aliases)
    index: dict[str, dict[int, dict[str, Any]]] = {}
    for material in materials:
        text = str(material.ocr_content or "")
        if not text:
            continue
        if not _is_finance_source_material(material, text):
            continue
        year = _finance_statement_year(material, text)
        if year is None:
            continue
        factor = _finance_amount_factor(text)
        base_score = 2.0 if str(material.review_status or "") in {"approved", "verified"} else 1.8
        source_name = material.file_name or "已上传财务材料"
        lines = [_clean_text(raw_line, 500) for raw_line in text.splitlines()]
        for raw_line in text.splitlines():
            line = _clean_text(raw_line, 500)
            if not line:
                continue
            if _finance_line_is_formula(line):
                continue
            compact = re.sub(r"\s+", "", line)
            numbers = _finance_numbers_from_line(line)
            if not numbers:
                continue
            for metric, names in aliases.items():
                if not any(name in compact for name in names):
                    continue
                if metric in amount_metrics and re.search(r"[%％]", line):
                    continue
                current_value = numbers[0]
                previous_value = numbers[1] if len(numbers) >= 2 else None
                if metric in amount_metrics:
                    current_value = _finance_amount_to_wan(current_value, factor)
                    if previous_value is not None:
                        previous_value = _finance_amount_to_wan(previous_value, factor)
                if not _finance_metric_value_allowed(metric, current_value):
                    continue
                if previous_value is not None and not _finance_metric_value_allowed(metric, previous_value):
                    previous_value = None
                _finance_set_metric(index, metric, year, current_value, source_name, line, base_score)
                _finance_set_metric(index, metric, year - 1, previous_value, source_name, line, base_score - 0.5)
                break
        for line_index, line in enumerate(lines):
            if not line:
                continue
            if _finance_line_is_formula(line):
                continue
            compact = re.sub(r"\s+", "", line)
            for metric, names in aliases.items():
                if not any(name in compact for name in names):
                    continue
                if _finance_metric_context_blocked(metric, compact):
                    continue
                if metric in amount_metrics and re.search(r"[%％]", line):
                    continue
                values = _finance_values_after_label(lines, line_index)
                if not values:
                    continue
                current_value = values[0]
                previous_value = values[1] if len(values) >= 2 else None
                if metric in amount_metrics:
                    current_value = _finance_amount_to_wan(current_value, factor)
                    if previous_value is not None:
                        previous_value = _finance_amount_to_wan(previous_value, factor)
                if not _finance_metric_value_allowed(metric, current_value):
                    continue
                if previous_value is not None and not _finance_metric_value_allowed(metric, previous_value):
                    previous_value = None
                _finance_set_metric(index, metric, year, current_value, source_name, line, base_score + 0.15)
                _finance_set_metric(index, metric, year - 1, previous_value, source_name, line, base_score - 0.35)
                break
    return index


def _finance_profile_entry(
    target_year: int,
    latest_year: int | None,
    fields: dict[str, str],
    metric: str,
    keys: list[str],
) -> dict[str, Any] | None:
    if latest_year is None or target_year != latest_year:
        return None
    found = _first_field_value(fields, keys)
    if not found:
        return None
    source_key, raw_value = found
    if metric in {"营业收入", "主营业务收入", "研发费用总额", "资产总额", "负债总额", "上缴税金"} and re.search(r"[%％]", raw_value):
        return None
    value = _parse_decimal(raw_value)
    if value is None:
        return None
    if not _finance_metric_value_allowed(metric, value):
        return None
    return {
        "metric": metric,
        "year": target_year,
        "value": value,
        "source_name": "企业画像",
        "evidence": f"企业画像字段：{source_key}={raw_value}",
        "score": 1.0,
    }


def _finance_entry(
    index: dict[str, dict[int, dict[str, Any]]],
    fields: dict[str, str],
    metric: str,
    year: int,
    latest_year: int | None,
) -> dict[str, Any] | None:
    direct = index.get(metric, {}).get(year)
    if direct:
        return direct
    profile_aliases = {
        "营业收入": ["营业收入"],
        "研发费用总额": ["研发投入", "研发费用"],
        "全职员工数量": ["员工人数"],
        "研发人员数量": ["研发人员数", "研发人数"],
    }
    keys = profile_aliases.get(metric)
    return _finance_profile_entry(year, latest_year, fields, metric, keys) if keys else None


def _main_revenue_entry(
    index: dict[str, dict[int, dict[str, Any]]],
    fields: dict[str, str],
    year: int,
    latest_year: int | None,
) -> dict[str, Any] | None:
    direct = _finance_entry(index, fields, "主营业务收入", year, latest_year)
    if direct:
        return direct
    revenue = _finance_entry(index, fields, "营业收入", year, latest_year)
    if not revenue:
        return None
    return {
        **revenue,
        "metric": "主营业务收入",
        "evidence": (
            "未提取到单独主营业务收入，按营业收入作为主营业务收入待确认；"
            f"{revenue.get('evidence')}"
        ),
        "score": min(float(revenue.get("score") or 0), 0.72),
        "needs_review": True,
        "review_reason": "未见其他业务收入明细，系统按主营业务收入=营业收入先行填入，提交前请确认。",
    }


def _finance_computed_entry(
    metric: str,
    year: int,
    numerator: dict[str, Any],
    denominator: dict[str, Any],
    formula: str,
) -> dict[str, Any] | None:
    denominator_value = float(denominator.get("value") or 0)
    if abs(denominator_value) < 1e-9:
        return None
    value = float(numerator.get("value") or 0) / denominator_value * 100
    row = {
        "metric": metric,
        "year": year,
        "value": value,
        "source_name": "；".join(
            item
            for item in {
                _clean_text(numerator.get("source_name")),
                _clean_text(denominator.get("source_name")),
            }
            if item
        ),
        "evidence": f"{formula}；{numerator.get('evidence')}；{denominator.get('evidence')}",
        "score": min(float(numerator.get("score") or 0), float(denominator.get("score") or 0)),
    }
    review_reason = _finance_computed_review_reason(metric, value, numerator, denominator)
    if review_reason or numerator.get("needs_review") or denominator.get("needs_review"):
        row["needs_review"] = True
        row["review_reason"] = (
            _join_review_reasons(review_reason, numerator.get("review_reason"), denominator.get("review_reason"))
            or "该计算结果使用了待确认来源，提交前请复核。"
        )
    return row


def _finance_growth_entry(metric: str, year: int, current: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any] | None:
    previous_value = float(previous.get("value") or 0)
    if abs(previous_value) < 1e-9:
        return None
    value = (float(current.get("value") or 0) - previous_value) / abs(previous_value) * 100
    row = {
        "metric": metric,
        "year": year,
        "value": value,
        "source_name": "；".join(
            item
            for item in {
                _clean_text(current.get("source_name")),
                _clean_text(previous.get("source_name")),
            }
            if item
        ),
        "evidence": f"{metric}同比增长率；{current.get('evidence')}；上年：{previous.get('evidence')}",
        "score": min(float(current.get("score") or 0), float(previous.get("score") or 0)),
    }
    review_reason = ""
    if metric == "净利润总额" and (float(current.get("value") or 0) < 0 or float(previous.get("value") or 0) < 0):
        review_reason = "净利润增长率使用了亏损年度作为基数，百分比仅作机械计算，提交前请按官方口径复核。"
    elif value < 0:
        review_reason = f"{metric}同比为负增长，请核对两年数据来源和金额单位。"
    if review_reason or current.get("needs_review") or previous.get("needs_review"):
        row["needs_review"] = True
        row["review_reason"] = (
            _join_review_reasons(review_reason, current.get("review_reason"), previous.get("review_reason"))
            or "该增长率使用了待确认来源，提交前请复核。"
        )
    return row


def _finance_average_growth_entry(
    metric: str,
    latest_year: int | None,
    latest: dict[str, Any] | None,
    previous: dict[str, Any] | None,
    before_previous: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if latest_year is None or not latest or not previous or not before_previous:
        return None
    growth_latest = _finance_growth_entry(metric, latest_year, latest, previous)
    growth_previous = _finance_growth_entry(metric, latest_year - 1, previous, before_previous)
    if not growth_latest or not growth_previous:
        return None
    value = (float(growth_latest.get("value") or 0) + float(growth_previous.get("value") or 0)) / 2
    return {
        "metric": f"近2年{metric}平均增长率",
        "year": latest_year,
        "value": value,
        "source_name": "；".join(
            item
            for item in {
                _clean_text(growth_latest.get("source_name")),
                _clean_text(growth_previous.get("source_name")),
            }
            if item
        ),
        "evidence": f"近2年平均增长率=({latest_year - 1}年同比+{latest_year}年同比)/2；{growth_previous.get('evidence')}；{growth_latest.get('evidence')}",
        "score": min(float(growth_latest.get("score") or 0), float(growth_previous.get("score") or 0)),
        "needs_review": bool(growth_latest.get("needs_review") or growth_previous.get("needs_review") or latest.get("needs_review") or previous.get("needs_review") or before_previous.get("needs_review")),
        "review_reason": "近2年平均增长率由已提取收入计算，若主营业务收入不同于营业收入，请人工修正。",
    }


def _finance_decision_for_target(
    target: dict[str, Any],
    index: dict[str, dict[int, dict[str, Any]]],
    fields: dict[str, str],
    latest_year: int | None,
) -> dict[str, Any] | None:
    raw_label_text = " ".join(
        str(item or "")
        for item in (
            target.get("field_label"),
            target.get("raw_label"),
            target.get("target_text"),
            target.get("row_context"),
        )
    )
    label = _normalize_label(raw_label_text)
    if "近2年主营业务收入平均增长率" in label:
        entry = _finance_average_growth_entry(
            "主营业务收入",
            latest_year,
            _main_revenue_entry(index, fields, latest_year, latest_year) if latest_year else None,
            _main_revenue_entry(index, fields, latest_year - 1, latest_year) if latest_year else None,
            _main_revenue_entry(index, fields, latest_year - 2, latest_year) if latest_year else None,
        )
        if not entry:
            return None
        value = _format_decimal(float(entry["value"]), "%")
        value = _mark_review_value(value)
        return {
            "target": target,
            "target_id": target["target_id"],
            "field_label": target.get("field_label"),
            "action": "fill",
            "value": value,
            "source_type": "uploaded_material",
            "source_name": entry.get("source_name") or "已上传财务材料",
            "evidence": f"财务报表结构化计算：{entry.get('metric')} = {value}；{entry.get('evidence')}",
            "confidence": 0.76,
            "needs_review": True,
            "review_reason": entry.get("review_reason") or "由财务数据计算，提交前请复核。",
        }
    year_match = None
    for source in (
        str(target.get("field_label") or ""),
        str(target.get("raw_label") or ""),
        str(target.get("target_text") or ""),
        str(target.get("row_context") or ""),
        label,
    ):
        year_match = re.search(r"(20\d{2})\s*年?", source)
        if year_match:
            break
    if not label or not year_match:
        return None
    year = int(year_match.group(1))

    entry: dict[str, Any] | None = None
    unit = "万元"
    if "主营业务收入占营业收入" in label:
        numerator = _main_revenue_entry(index, fields, year, latest_year)
        denominator = _finance_entry(index, fields, "营业收入", year, latest_year)
        entry = _finance_computed_entry("主营业务收入占营业收入总额比重", year, numerator, denominator, "主营业务收入/营业收入") if numerator and denominator else None
        unit = "%"
    elif "主营业务收入增长率" in label:
        current = _main_revenue_entry(index, fields, year, latest_year)
        previous = _main_revenue_entry(index, fields, year - 1, latest_year)
        entry = _finance_growth_entry("主营业务收入", year, current, previous) if current and previous else None
        unit = "%"
    elif "主营业务收入" in label:
        entry = _main_revenue_entry(index, fields, year, latest_year)
    elif "营业收入" in label and "占" not in label and "比重" not in label:
        entry = _finance_entry(index, fields, "营业收入", year, latest_year)
    elif "研发费用总额占营业收入" in label:
        numerator = _finance_entry(index, fields, "研发费用总额", year, latest_year)
        denominator = _finance_entry(index, fields, "营业收入", year, latest_year)
        entry = _finance_computed_entry("研发费用总额占营业收入总额比重", year, numerator, denominator, "研发费用总额/营业收入") if numerator and denominator else None
        unit = "%"
    elif "研发费用总额" in label or "研发投入" in label:
        entry = _finance_entry(index, fields, "研发费用总额", year, latest_year)
    elif "净利润增长率" in label:
        current = _finance_entry(index, fields, "净利润总额", year, latest_year)
        previous = _finance_entry(index, fields, "净利润总额", year - 1, latest_year)
        entry = _finance_growth_entry("净利润总额", year, current, previous) if current and previous else None
        unit = "%"
    elif "净利润率" in label:
        numerator = _finance_entry(index, fields, "净利润总额", year, latest_year)
        denominator = _finance_entry(index, fields, "营业收入", year, latest_year)
        entry = _finance_computed_entry("净利润率", year, numerator, denominator, "净利润总额/营业收入") if numerator and denominator else None
        unit = "%"
    elif "净利润" in label:
        entry = _finance_entry(index, fields, "净利润总额", year, latest_year)
    elif "资产负债率" in label:
        numerator = _finance_entry(index, fields, "负债总额", year, latest_year)
        denominator = _finance_entry(index, fields, "资产总额", year, latest_year)
        entry = _finance_computed_entry("资产负债率", year, numerator, denominator, "负债总额/资产总额") if numerator and denominator else None
        unit = "%"
    elif "资产总额" in label:
        entry = _finance_entry(index, fields, "资产总额", year, latest_year)
    elif "上缴税金" in label or "税金" in label:
        entry = _finance_entry(index, fields, "上缴税金", year, latest_year)
    elif "研发人员占全部职工" in label:
        numerator = _finance_entry(index, fields, "研发人员数量", year, latest_year)
        denominator = _finance_entry(index, fields, "全职员工数量", year, latest_year)
        entry = _finance_computed_entry("研发人员占全部职工比重", year, numerator, denominator, "研发人员数量/全职员工数量") if numerator and denominator else None
        unit = "%"
    elif "研发人员数量" in label:
        entry = _finance_entry(index, fields, "研发人员数量", year, latest_year)
        unit = "人"
    elif "全职员工数量" in label or "员工数量" in label:
        entry = _finance_entry(index, fields, "全职员工数量", year, latest_year)
        unit = "人"

    if not entry:
        return None
    value = _format_decimal(float(entry["value"]), unit)
    decision = {
        "target": target,
        "target_id": target["target_id"],
        "field_label": target.get("field_label"),
        "action": "fill",
        "value": value,
        "source_type": "enterprise_profile" if entry.get("source_name") == "企业画像" else "uploaded_material",
        "source_name": entry.get("source_name") or "已上传财务材料",
        "evidence": f"财务报表结构化抽取：{entry.get('metric')} {year}年 = {value}；{entry.get('evidence')}",
        "confidence": 0.9,
    }
    if entry.get("needs_review"):
        decision["value"] = _mark_review_value(value)
        decision["needs_review"] = True
        decision["review_reason"] = entry.get("review_reason") or "该字段由兜底规则推理填入，提交前请复核。"
        decision["confidence"] = min(float(decision["confidence"]), 0.78)
    return decision


def _financial_fill_decisions(
    targets: list[dict[str, Any]],
    enterprise: Enterprise,
    materials: list[Material],
    feedback_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    feedback_index = feedback_index or {}
    finance_index = _finance_index_from_materials(materials)
    fields = _build_agent_field_values(enterprise, materials)
    years = [
        int(match.group(1))
        for target in targets
        for match in [re.search(r"(20\d{2})年?", _normalize_label(str(target.get("field_label") or target.get("raw_label") or "")))]
        if match
    ]
    latest_year = max(years) if years else None
    decisions: list[dict[str, Any]] = []
    for target in targets:
        if _target_blocks_local_fill(target, feedback_index):
            continue
        decision = _finance_decision_for_target(target, finance_index, fields, latest_year)
        if decision:
            decisions.append(decision)
    return decisions


def _local_value_for_target(target: dict[str, Any], fields: dict[str, str]) -> tuple[str, str] | None:
    label = _normalize_label(str(target.get("field_label") or target.get("raw_label") or ""))
    if not label:
        return None

    unsafe_patterns = (
        r"比重|比例|占比|增长率|行业领军|是否|获得|认定|情况|介绍|声明|特色|"
        r"知识产权|研发机构|细分市场|主营业务|主导产品|产品|服务|上市|规模属于|"
        r"费用|收入|利润|税额|资产|负债|融资|估值|出口|员工|研发人员"
    )
    if re.search(unsafe_patterns, label):
        return None

    alias_rules = [
        (r"^(企业名称|申报单位|单位名称|公司名称)$", ["企业名称", "申报单位", "单位名称", "公司名称"]),
        (r"^(统一社会信用代码|信用代码)$", ["统一社会信用代码", "信用代码"]),
        (r"^(法定代表人|法人)$", ["法定代表人"]),
        (r"^(注册地址|通讯地址|联系地址)$", ["通讯地址", "注册地址", "地址"]),
        (r"^(工商注册时间|成立时间|成立日期|注册时间)$", ["成立时间", "工商注册时间", "成立日期"]),
        (r"^注册资本(万|万元)?$", ["注册资本"]),
        (r"^(联系人姓名|联系人)$", ["联系人", "联系人姓名"]),
        (r"^(电子邮箱|邮箱)$", ["电子邮箱", "邮箱"]),
        (r"^手机$", ["手机", "联系电话"]),
        (r"^(联系电话|电话)$", ["联系电话", "手机"]),
        (r"^传真$", ["传真"]),
        (r"^邮编$", ["邮编"]),
        (r"^所属行业.*$", ["所属行业", "行业"]),
    ]
    for pattern, keys in alias_rules:
        if re.search(pattern, label):
            found = _first_field_value(fields, keys)
            if found:
                return found

    return None


def _local_fill_decisions(
    targets: list[dict[str, Any]],
    enterprise: Enterprise,
    materials: list[Material],
    feedback_index: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    feedback_index = feedback_index or {}
    fields = _build_agent_field_values(enterprise, materials)
    decisions: list[dict[str, Any]] = []
    for target in targets:
        if _target_blocks_local_fill(target, feedback_index):
            continue
        found = _local_value_for_target(target, fields)
        if not found:
            continue
        source_key, value = found
        decisions.append(
            {
                "target": target,
                "target_id": target["target_id"],
                "field_label": target.get("field_label"),
                "action": "fill",
                "value": value,
                "source_type": "enterprise_profile",
                "source_name": "企业画像/已解析材料",
                "evidence": f"本地字段匹配：{source_key}",
                "confidence": 0.88,
            }
        )
    return decisions


def _merge_unique_decisions(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_cells: set[tuple[int, int, int]] = set()
    for group in groups:
        for item in group:
            target_id = str(item.get("target_id") or "")
            if not target_id or target_id in seen:
                continue
            cell_key = _target_cell_key(item.get("target") if isinstance(item.get("target"), dict) else None)
            if cell_key and cell_key in seen_cells:
                continue
            merged.append(item)
            seen.add(target_id)
            if cell_key:
                seen_cells.add(cell_key)
    return merged


def _target_batch_name(target: dict[str, Any]) -> str:
    try:
        table_idx = int(target.get("table_index") or 0)
        row_idx = int(target.get("row_index") or 0)
    except (TypeError, ValueError):
        table_idx, row_idx = 0, 0

    if table_idx == 1:
        return "汇总表"
    if row_idx <= 15:
        return "企业基本情况"
    if row_idx <= 20:
        return "主导产品情况"
    if row_idx <= 40:
        return "经济效益和经营情况"
    if row_idx <= 46:
        return "专业化"
    if row_idx <= 52:
        return "精细化"
    if row_idx <= 59:
        return "特色化"
    if row_idx <= 66:
        return "创新能力"
    return "其他"


def _build_target_batches(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    batches: list[dict[str, Any]] = []
    current_name = ""
    current_targets: list[dict[str, Any]] = []

    def flush() -> None:
        nonlocal current_targets
        if current_targets:
            batches.append({"name": current_name or "申报表", "targets": current_targets})
            current_targets = []

    for target in targets:
        name = _target_batch_name(target)
        if current_targets and (name != current_name or len(current_targets) >= MAX_LLM_BATCH_TARGETS):
            flush()
        current_name = name
        current_targets.append(target)
    flush()
    return batches[:MAX_LLM_BATCHES]


async def _llm_build_fill_plan_batched(
    *,
    policy: Policy,
    template: dict[str, Any],
    targets: list[dict[str, Any]],
    enterprise: Enterprise,
    materials: list[Material],
    feedback_index: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    batches = _build_target_batches(targets)
    if not batches:
        return {"summary": "没有需要大模型补充的字段。", "fields": [], "risks": [], "next_questions": [], "batch_reports": []}

    semaphore = asyncio.Semaphore(MAX_LLM_CONCURRENCY)

    async def run_batch(batch_index: int, batch: dict[str, Any]) -> dict[str, Any]:
        batch_targets = list(batch.get("targets") or [])
        batch_name = str(batch.get("name") or f"批次{batch_index + 1}")
        evidence = _evidence_context_for_targets(batch_targets, materials)
        feedback = _feedback_constraints_for_targets(batch_targets, feedback_index or {})
        try:
            async with semaphore:
                plan = await asyncio.wait_for(
                    _llm_build_fill_plan(
                        policy=policy,
                        template=template,
                        targets=batch_targets,
                        enterprise=enterprise,
                        materials=materials,
                        target_evidence=evidence,
                        field_feedback=feedback,
                        batch_name=batch_name,
                        timeout_seconds=LLM_FORM_FILL_TIMEOUT_SECONDS,
                    ),
                    timeout=LLM_FORM_FILL_TIMEOUT_SECONDS + LLM_FORM_FILL_GRACE_SECONDS,
                )
        except asyncio.TimeoutError:
            return {
                "batch_name": batch_name,
                "status": "timeout",
                "fields": [],
                "risks": [f"{batch_name} 填报超过 {int(LLM_FORM_FILL_TIMEOUT_SECONDS)} 秒"],
                "next_questions": [],
            }
        except Exception as exc:
            return {
                "batch_name": batch_name,
                "status": "error",
                "fields": [],
                "risks": [f"{batch_name} 填报失败：{exc}"],
                "next_questions": [],
            }
        if not plan:
            return {
                "batch_name": batch_name,
                "status": "empty",
                "fields": [],
                "risks": [f"{batch_name} 未返回有效填报计划"],
                "next_questions": [],
            }
        return {
            "batch_name": batch_name,
            "status": "done",
            "summary": _clean_text(plan.get("summary"), 120),
            "fields": plan.get("fields") if isinstance(plan.get("fields"), list) else [],
            "risks": plan.get("risks") if isinstance(plan.get("risks"), list) else [],
            "next_questions": plan.get("next_questions") if isinstance(plan.get("next_questions"), list) else [],
        }

    task_rows = [
        (index, batch, asyncio.create_task(run_batch(index, batch)))
        for index, batch in enumerate(batches)
    ]
    done, pending = await asyncio.wait(
        [task for _, _, task in task_rows],
        timeout=LLM_FORM_FILL_TOTAL_BUDGET_SECONDS,
    )

    batch_reports_by_index: dict[int, dict[str, Any]] = {}
    for index, batch, task in task_rows:
        batch_name = str(batch.get("name") or f"批次{index + 1}")
        if task in done:
            try:
                report = task.result()
            except Exception as exc:
                report = {
                    "batch_name": batch_name,
                    "status": "error",
                    "fields": [],
                    "risks": [f"{batch_name} 填报失败：{exc}"],
                    "next_questions": [],
                }
            batch_reports_by_index[index] = report
        else:
            task.cancel()
            batch_reports_by_index[index] = {
                "batch_name": batch_name,
                "status": "timeout",
                "fields": [],
                "risks": [f"{batch_name} 未在总时间预算内完成，已先返回阶段性填表结果"],
                "next_questions": [],
            }

    for task in pending:
        task.add_done_callback(lambda item: item.exception() if not item.cancelled() else None)

    batch_reports = [batch_reports_by_index[index] for index in range(len(task_rows))]

    fields: list[dict[str, Any]] = []
    risks: list[Any] = []
    next_questions: list[Any] = []
    done_count = 0
    for report in batch_reports:
        if report.get("status") == "done":
            done_count += 1
        fields.extend(item for item in report.get("fields", []) if isinstance(item, dict))
        risks.extend(report.get("risks", []))
        next_questions.extend(report.get("next_questions", []))

    timeout_count = sum(1 for report in batch_reports if report.get("status") == "timeout")
    summary = f"分批完成 {done_count}/{len(batch_reports)} 个申报表章节。"
    if timeout_count:
        risks.append(
            f"大模型填表超过 {int(LLM_FORM_FILL_TOTAL_BUDGET_SECONDS)} 秒总时间预算，"
            f"{timeout_count} 个章节已先列为待确认/待补充，避免页面长时间卡死。"
        )
    return {
        "summary": summary,
        "fields": fields,
        "risks": risks,
        "next_questions": next_questions,
        "batch_reports": batch_reports,
        "batch_count": len(batch_reports),
        "batch_done_count": done_count,
    }


def _accepted_decisions(
    plan: dict[str, Any],
    targets: dict[str, dict[str, Any]],
    *,
    allow_placeholders: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = plan.get("fields")
    if not isinstance(rows, list):
        return [], []
    accepted: list[dict[str, Any]] = []
    needs_confirm: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        target_id = str(row.get("target_id") or "")
        if target_id not in targets:
            continue
        action = str(row.get("action") or "skip")
        value = _clean_text(row.get("value"))
        try:
            confidence = float(row.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        decision = {
            **row,
            "target": targets[target_id],
            "target_id": target_id,
            "action": action,
            "value": value,
            "confidence": max(0.0, min(1.0, confidence)),
        }
        evidence_text = _clean_text(row.get("evidence"))
        risky_value = bool(re.search(r"X{2,}|示例|测试|待填|未知", value, flags=re.I))
        needs_review = bool(re.search(r"需确认|需要确认|不完整|可能|不确定|疑似", evidence_text))
        if action == "fill" and value and decision["confidence"] >= MIN_FIELD_CONFIDENCE and not risky_value and not needs_review:
            accepted.append(decision)
        elif action in {"fill", "need_user_confirm"}:
            decision["action"] = "need_user_confirm"
            if risky_value or needs_review:
                decision["review_reason"] = "值或证据存在不确定性，需人工确认后再写入"
            if allow_placeholders and value:
                decision["value"] = f"待确认：{value}"
            elif allow_placeholders and not value:
                decision["value"] = _placeholder_value(targets[target_id], evidence_text)
            needs_confirm.append(decision)
        elif action == "skip" and allow_placeholders:
            decision["action"] = "need_user_confirm"
            decision["value"] = _placeholder_value(targets[target_id], evidence_text)
            decision["review_reason"] = evidence_text or "缺少可直接采用的证据，测试模式先写入占位。"
            needs_confirm.append(decision)
    return accepted, needs_confirm


def _apply_feedback_to_decisions(
    decisions: list[dict[str, Any]],
    feedback_index: dict[str, dict[str, Any]],
    *,
    allow_placeholders: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    accepted: list[dict[str, Any]] = []
    needs_confirm: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for decision in decisions:
        target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
        feedback = _feedback_for_target(target, feedback_index)
        status = _clean_text(feedback.get("status")) if feedback else ""
        if status == "not_required":
            suppressed.append(
                {
                    **{k: v for k, v in decision.items() if k != "target"},
                    "feedback_status": status,
                    "review_reason": "用户已标记该字段无需填写，本次填表跳过。",
                }
            )
            continue
        if status == "source_wrong":
            constrained = {**decision}
            constrained["action"] = "need_user_confirm"
            constrained["review_reason"] = "用户反馈该字段原来源不对，需重新核对材料来源后再写入。"
            try:
                old_confidence = float(constrained.get("confidence") or 0.0)
            except (TypeError, ValueError):
                old_confidence = 0.0
            constrained["confidence"] = min(old_confidence, 0.5)
            if allow_placeholders:
                constrained["value"] = _placeholder_value(target, constrained["review_reason"])
            needs_confirm.append(constrained)
            continue
        if status == "source_correct":
            accepted.append(_confirmed_feedback_decision(decision, feedback))
            continue
        if feedback:
            decision = {
                **decision,
                "feedback_status": status,
                "feedback_note": _clean_text(feedback.get("note")),
            }
        accepted.append(decision)
    return accepted, needs_confirm, suppressed


def _replace_placeholders_in_doc(doc, decisions: list[dict[str, Any]]) -> set[str]:
    used: set[str] = set()
    replacements = {
        item["target"].get("placeholder"): item["value"]
        for item in decisions
        if item["target"].get("type") == "placeholder" and item["target"].get("placeholder")
    }
    if not replacements:
        return used

    def replace_paragraph(paragraph) -> None:
        full_text = "".join(run.text for run in paragraph.runs) if paragraph.runs else paragraph.text
        changed = False
        for placeholder, value in replacements.items():
            if placeholder in full_text:
                full_text = full_text.replace(placeholder, value)
                used.add(placeholder)
                changed = True
        if changed:
            if paragraph.runs:
                paragraph.runs[0].text = full_text
                for run in paragraph.runs[1:]:
                    run.text = ""
            else:
                paragraph.text = full_text

    for paragraph in doc.paragraphs:
        replace_paragraph(paragraph)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    replace_paragraph(paragraph)
    return used


def _insert_images_into_cell(cell, decision: dict[str, Any]) -> int:
    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches
    except ImportError:
        return 0

    image_paths = [
        Path(str(path))
        for path in decision.get("image_paths", [])
        if path
    ]
    image_paths = [path for path in image_paths if path.exists() and path.is_file()]
    if not image_paths:
        return 0

    cell.text = ""
    paragraph = cell.paragraphs[0]
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    width = Inches(1.55 if len(image_paths) > 1 else 2.2)
    inserted = 0
    sources = decision.get("image_sources") if isinstance(decision.get("image_sources"), list) else []
    source_by_path = {str(item.get("image_path")): item for item in sources if isinstance(item, dict)}

    for index, image_path in enumerate(image_paths):
        if index:
            paragraph.add_run().add_break()
        try:
            paragraph.add_run().add_picture(str(image_path), width=width)
        except Exception:
            continue
        inserted += 1
        source = source_by_path.get(str(image_path))
        caption = _clean_text(source.get("intent") if source else "")
        if caption:
            paragraph.add_run(f"\n{caption}")
    return inserted


def _appendix_image_material_candidates(
    materials: list[Material],
    max_candidates: int = 12,
    debug: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for material in materials:
        source = _image_source_for_material(material)
        if not source:
            _appendix_debug(
                debug,
                event="skip_no_image_source",
                material_id=material.id,
                file_name=material.file_name,
                file_path=material.file_path,
                candidates=[str(item) for item in _candidate_material_paths(str(material.file_path or ""))[:6]],
            )
            continue
        source_path, source_type = source
        material_text = "\n".join(
            _clean_text(item, 1200)
            for item in [
                material.file_name,
                material.material_type,
                material.category,
                material.ocr_content,
                _flatten_json_text(material.extracted_data, 800),
                _flatten_json_text(material.review_detail, 800),
            ]
            if _clean_text(item)
        )
        if _is_finance_source_material(material, material_text):
            _appendix_debug(
                debug,
                event="skip_finance_material",
                material_id=material.id,
                file_name=material.file_name,
                resolved_path=str(source_path),
            )
            continue
        compact = material_text.lower()
        intents: list[tuple[str, list[str], int]] = []
        if re.search(r"营业执照|统一社会信用代码|登记机关|住所|经营范围|企业登记", compact):
            intents.append(("营业执照/企业登记佐证", ["营业执照", "统一社会信用代码", "登记机关", "住所", "经营范围"], 98))
        if re.search(r"信用中国|国家企业信用信息公示|企业信用信息公示|经营异常|严重失信|查询结果|信用报告|公示系统", compact):
            intents.append(("信用/公示查询佐证", ["信用中国", "企业信用信息公示", "经营异常", "严重失信", "查询结果"], 95))
        if re.search(r"证书|认证|专利|知识产权|高新技术|荣誉|奖|证明|管理体系|软著|软件著作权", compact):
            intents.append(("资质/荣誉/证书佐证", ["证书", "认证", "专利", "知识产权", "高新技术", "荣誉", "证明"], 90))
        if re.search(r"logo|标识|商标", compact, flags=re.I):
            intents.append(("企业LOGO/标识", ["logo", "LOGO", "标识", "商标"], 88))
        if re.search(r"经营场所|办公场所|厂房|场地|门头", compact):
            intents.append(("经营场所照片", ["经营场所", "办公场所", "厂房", "场地", "门头", "照片"], 84))
        if re.search(r"主导产品|产品照片|产品图片|产品截图|产品展示|系统截图|平台截图|软件界面|产品界面|服务场景", compact):
            intents.append(("主导产品或服务图片", ["主导产品", "产品照片", "产品图片", "系统截图", "平台截图", "软件界面"], 76))
        if re.search(r"截图|网页|页面|官网|系统页面", compact):
            intents.append(("网页/系统截图佐证", ["截图", "网页", "页面", "系统页面"], 62))
        if not intents and Path(str(material.file_name or "")).suffix.lower() in IMAGE_INSERT_EXTS:
            intents.append(("上传图片佐证", ["照片", "图片", "截图"], 60))
        if not intents:
            suffix = source_path.suffix.lower()
            fallback_keywords = [
                _clean_text(material.material_type),
                _clean_text(material.category),
                _clean_text(material.file_name),
            ]
            fallback_keywords = [item for item in fallback_keywords if item]
            if suffix in IMAGE_INSERT_EXTS:
                intents.append(("上传图片佐证", fallback_keywords or ["图片"], 58))
            elif suffix in PDF_EXTS:
                intents.append(("上传PDF佐证", fallback_keywords or ["PDF"], 52))
        if not intents:
            _appendix_debug(
                debug,
                event="skip_no_intent",
                material_id=material.id,
                file_name=material.file_name,
                resolved_path=str(source_path),
            )
            continue
        intent, keywords, score = max(intents, key=lambda item: item[2])
        if str(material.review_status or "") in {"approved", "verified", "passed"}:
            score += 5
        _appendix_debug(
            debug,
            event="candidate",
            material_id=material.id,
            file_name=material.file_name,
            resolved_path=str(source_path),
            source_type=source_type,
            intent=intent,
            score=score,
        )
        rows.append(
            {
                "material": material,
                "intent": intent,
                "keywords": keywords,
                "score": score,
                "source_type": source_type,
            }
        )
    rows.sort(key=lambda item: item["score"], reverse=True)
    return rows[:max_candidates]


def _append_image_evidence_appendix(
    doc,
    materials: list[Material],
    max_items: int = 8,
    *,
    add_page_break: bool = True,
    debug: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches
    except ImportError:
        _appendix_debug(debug, event="skip_docx_import_error")
        return []

    appendix_items: list[dict[str, Any]] = []
    for row in _appendix_image_material_candidates(materials, debug=debug):
        material = row["material"]
        target = {
            "target_id": f"appendix_{material.id}",
            "field_label": row["intent"],
            "row_context": "佐证材料图片附录",
            "target_text": material.file_name or "",
        }
        prepared = _prepared_image_for_material(material, target, row["keywords"])
        if not prepared:
            _appendix_debug(
                debug,
                event="skip_prepare_failed",
                material_id=material.id,
                file_name=material.file_name,
                intent=row["intent"],
                source_type=row.get("source_type"),
            )
            continue
        image_path = Path(str(prepared.get("path") or ""))
        if not image_path.exists():
            _appendix_debug(
                debug,
                event="skip_rendered_missing",
                material_id=material.id,
                file_name=material.file_name,
                intent=row["intent"],
                image_path=str(image_path),
            )
            continue
        _appendix_debug(
            debug,
            event="appendix_image_ready",
            material_id=material.id,
            file_name=material.file_name,
            intent=row["intent"],
            image_path=str(image_path),
            source_type=prepared.get("source_type"),
            page=prepared.get("page"),
        )
        appendix_items.append(
            {
                "intent": row["intent"],
                "material_id": material.id,
                "file_name": material.file_name,
                "image_path": str(image_path),
                "source_type": prepared.get("source_type"),
                "page": prepared.get("page"),
                "reason": prepared.get("reason"),
                "matched_keywords": prepared.get("matched_keywords") or [],
            }
        )
        if len(appendix_items) >= max_items:
            break

    if not appendix_items:
        _appendix_debug(debug, event="no_appendix_items")
        return []

    if add_page_break:
        doc.add_page_break()
    heading = doc.add_paragraph()
    heading.add_run("佐证材料图片附录").bold = True
    doc.add_paragraph(
        "以下图片由申报智能体从已上传图片或PDF材料中提取，仅作为表格无图片栏位时的佐证附录；正式提交仍以官方系统要求为准。"
    )
    current_group = ""
    for index, item in enumerate(appendix_items, start=1):
        if item["intent"] != current_group:
            current_group = item["intent"]
            group_heading = doc.add_paragraph()
            group_heading.add_run(current_group).bold = True
        page_text = f"｜PDF第{item['page']}页" if item.get("page") else ""
        doc.add_paragraph(f"{index}. 来源：{item['file_name']}{page_text}")
        paragraph = doc.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        try:
            paragraph.add_run().add_picture(item["image_path"], width=Inches(5.5))
        except Exception as exc:
            _appendix_debug(
                debug,
                event="add_picture_failed",
                file_name=item.get("file_name"),
                image_path=item.get("image_path"),
                error=_clean_text(exc, 160),
            )
            continue
        keywords = [_clean_text(item) for item in item.get("matched_keywords") or [] if _clean_text(item)]
        if keywords:
            doc.add_paragraph(f"识别关键词：{'、'.join(keywords[:8])}")
        reason = _clean_text(item.get("reason"))
        if reason:
            doc.add_paragraph(f"提取依据：{reason}")
    return appendix_items


def _finance_review_items(decisions: list[dict[str, Any]], max_items: int = 20) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in decisions:
        reason = _clean_text(item.get("review_reason"))
        if not reason:
            continue
        label = _clean_text(item.get("field_label"))
        value = _clean_text(item.get("value"))
        is_finance = bool(
            re.search(r"收入|利润|费用|税金|资产|负债|融资|估值|增长率|比重|占比|员工|研发人员", label)
        )
        is_abnormal = bool(re.search(r"负数|亏损|超过|异常|复核|确认|过大|负增长", reason))
        if not (is_finance and is_abnormal):
            continue
        key = _clean_text(item.get("target_id")) or f"{label}:{value}"
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "target_id": item.get("target_id"),
                "field_label": label,
                "value": value,
                "source_name": _clean_text(item.get("source_name")),
                "evidence": _clean_text(item.get("evidence"), 220),
                "review_reason": reason,
            }
        )
        if len(rows) >= max_items:
            break
    return rows


def _append_finance_review_appendix(
    doc,
    review_items: list[dict[str, Any]],
    *,
    add_page_break: bool = True,
) -> int:
    if not review_items:
        return 0
    if add_page_break:
        doc.add_page_break()
    heading = doc.add_paragraph()
    heading.add_run("财务异常复核提示").bold = True
    doc.add_paragraph("以下字段已按材料提取或计算写入，但存在亏损、比例异常或口径待确认情况，正式提交前请结合原始财务报表复核。")
    table = doc.add_table(rows=1, cols=5)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    headers = ["字段", "已填值", "来源材料", "证据/计算", "复核提示"]
    for cell, header in zip(table.rows[0].cells, headers):
        cell.text = header
    for item in review_items:
        cells = table.add_row().cells
        cells[0].text = _clean_text(item.get("field_label"))
        cells[1].text = _clean_text(item.get("value"))
        cells[2].text = _clean_text(item.get("source_name"))
        cells[3].text = _clean_text(item.get("evidence"), 220)
        cells[4].text = _clean_text(item.get("review_reason"), 220)
    return len(review_items)


def _append_docx_review_appendices(
    output_path: Path,
    *,
    materials: list[Material],
    written: list[dict[str, Any]],
    has_image_targets: bool,
    has_image_decisions: bool,
) -> dict[str, Any]:
    try:
        from docx import Document
    except ImportError:
        return {"image_appendix": [], "finance_review_items": [], "appended": False}

    doc = Document(output_path)
    image_appendix = []
    image_appendix_debug: list[dict[str, Any]] = []
    errors = []
    if not has_image_decisions:
        try:
            image_appendix = _append_image_evidence_appendix(
                doc,
                materials,
                debug=image_appendix_debug,
            )
            if image_appendix:
                doc.save(output_path)
        except Exception as exc:
            errors.append(f"图片附录追加失败：{exc}")
    finance_items = _finance_review_items(written)
    finance_count = 0
    if finance_items:
        try:
            finance_count = _append_finance_review_appendix(doc, finance_items)
            if finance_count:
                doc.save(output_path)
        except Exception as exc:
            errors.append(f"财务复核附录追加失败：{exc}")
    appended = bool(image_appendix or finance_count)
    report = {
        "image_appendix": image_appendix,
        "image_appendix_debug": image_appendix_debug,
        "finance_review_items": finance_items,
        "appended": appended,
    }
    if errors:
        report["errors"] = errors
        report["error"] = "；".join(errors)
    return report


def _write_docx_appendix_package(
    output_path: Path,
    *,
    materials: list[Material],
    written: list[dict[str, Any]],
    has_image_targets: bool,
    has_image_decisions: bool,
) -> dict[str, Any]:
    try:
        from docx import Document
    except ImportError:
        return {"image_appendix": [], "finance_review_items": [], "appended": False}

    doc = Document()
    title = doc.add_paragraph()
    title.add_run("申报佐证附件包").bold = True
    doc.add_paragraph(
        "本文件由申报智能体单独生成，用于人工复核图片佐证、字段来源和异常提示；"
        "不写入正式申报表正文，提交时请以官方系统要求为准。"
    )

    image_appendix: list[dict[str, Any]] = []
    image_appendix_debug: list[dict[str, Any]] = []
    errors: list[str] = []
    if not has_image_decisions:
        try:
            image_appendix = _append_image_evidence_appendix(
                doc,
                materials,
                add_page_break=False,
                debug=image_appendix_debug,
            )
        except Exception as exc:
            errors.append(f"图片附件包生成失败：{exc}")

    finance_items = _finance_review_items(written)
    finance_count = 0
    if finance_items:
        try:
            finance_count = _append_finance_review_appendix(
                doc,
                finance_items,
                add_page_break=bool(image_appendix),
            )
        except Exception as exc:
            errors.append(f"财务复核附件包生成失败：{exc}")

    appended = bool(image_appendix or finance_count)
    report: dict[str, Any] = {
        "image_appendix": image_appendix,
        "image_appendix_debug": image_appendix_debug,
        "finance_review_items": finance_items,
        "appended": appended,
        "has_image_targets": bool(has_image_targets),
        "separated_from_form_body": True,
    }
    if appended:
        doc.save(output_path)
        report["output_path"] = (
            str(output_path.relative_to(ROOT_DIR))
            if output_path.is_relative_to(ROOT_DIR)
            else str(output_path)
        )
    if errors:
        report["errors"] = errors
        report["error"] = "；".join(errors)
    return report


def _cloud_strip_pending_prefix(value: Any) -> str:
    text = _clean_text(value)
    while True:
        stripped = re.sub(r"^(?:待确认|请确认|建议确认|候选值|填写值)\s*[:：]\s*", "", text).strip()
        if stripped == text:
            return stripped
        text = stripped


def _cloud_value_is_usable(value: str) -> bool:
    if not value:
        return False
    blocked_tokens = (
        "待补充",
        "缺少",
        "无法识别",
        "无法提取",
        "未识别",
        "未提供",
        "请上传",
        "请补充",
        "暂无",
    )
    return not any(token in value for token in blocked_tokens)


def _cloud_decision_index(
    safe_decisions: list[dict[str, Any]],
    candidate_decisions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    safe_ids = {str(item.get("target_id") or "") for item in safe_decisions if item.get("target_id")}
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in _merge_unique_decisions(safe_decisions, candidate_decisions):
        label = _clean_text(item.get("field_label") or _as_dict(item.get("target")).get("field_label"))
        value = _cloud_strip_pending_prefix(item.get("value"))
        if not label or not _cloud_value_is_usable(value):
            continue
        target_id = _clean_text(item.get("target_id") or _as_dict(item.get("target")).get("target_id"))
        key = (_normalize_label(label), target_id)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "target_id": target_id,
                "label": label,
                "key": _normalize_label(label),
                "value": value,
                "safe": bool(target_id and target_id in safe_ids),
                "source_type": _clean_text(item.get("source_type")),
                "source_name": _clean_text(item.get("source_name")),
                "evidence": _clean_text(item.get("evidence"), 240),
                "confidence": item.get("confidence"),
                "raw": item,
            }
        )
    return rows


def _cloud_find_field(rows: list[dict[str, Any]], aliases: list[str]) -> dict[str, Any] | None:
    keys = [_normalize_label(alias) for alias in aliases if _clean_text(alias)]
    if not keys:
        return None
    for safe_only in (True, False):
        for row in rows:
            if safe_only and not row.get("safe"):
                continue
            row_key = row.get("key") or ""
            if any(row_key == key for key in keys):
                return row
        for row in rows:
            if safe_only and not row.get("safe"):
                continue
            row_key = row.get("key") or ""
            if any(key and (key in row_key or row_key in key) for key in keys):
                return row
    return None


def _cloud_field_value(rows: list[dict[str, Any]], aliases: list[str], *, pending_prefix: bool = True) -> str:
    row = _cloud_find_field(rows, aliases)
    if not row:
        return ""
    value = _clean_text(row.get("value"))
    if pending_prefix and value and not row.get("safe"):
        return f"待核：{value}"
    return value


def _cloud_year_value(rows: list[dict[str, Any]], base_label: str, year: int) -> str:
    year_text = str(year)
    aliases = [
        f"{base_label}{year_text}年",
        f"{base_label} {year_text}年",
        f"{year_text}年{base_label}",
        f"{base_label}{year_text}",
    ]
    return _cloud_field_value(rows, aliases)


def _cloud_checkbox_from_value(value: str) -> str:
    text = _clean_text(value)
    if text.startswith("待核："):
        text = text.replace("待核：", "", 1)
    if re.search(r"^(是|有)|建议选择[“\"]?是|选择[“\"]?是", text):
        return "■ 是  □ 否"
    if re.search(r"^(否|无)|建议选择[“\"]?否|选择[“\"]?否", text):
        return "□ 是  ■ 否"
    return "□ 是  □ 否"


def _cloud_option_line(options: list[str], evidence_text: str) -> str:
    compact = _normalize_label(evidence_text)
    return "  ".join(("■" if _normalize_label(option) in compact else "□") + f" {option}" for option in options)


def _cloud_material_text(material: Material) -> str:
    parts = [
        material.file_name,
        material.material_type,
        material.category,
        material.ocr_content,
        _flatten_json_text(material.extracted_data, 1800),
        _flatten_json_text(material.review_detail, 800),
    ]
    return "\n".join(_clean_text(item) for item in parts if _clean_text(item))


def _cloud_match_material_files(materials: list[Material], keywords: list[str], max_files: int = 5) -> list[str]:
    files: list[str] = []
    normalized_keywords = [_normalize_label(keyword).lower() for keyword in keywords if _clean_text(keyword)]
    if not normalized_keywords:
        return files
    for material in materials:
        haystack = _normalize_label(_cloud_material_text(material)).lower()
        if any(keyword and keyword in haystack for keyword in normalized_keywords):
            name = _clean_text(material.file_name)
            if name and name not in files:
                files.append(name)
        if len(files) >= max_files:
            break
    return files


def _cloud_material_checklist(materials: list[Material]) -> list[dict[str, Any]]:
    specs = [
        ("一、基础材料", "营业执照", ["营业执照", "统一社会信用代码"]),
        ("一、基础材料", "近三年经审计的财务报表、上年度审计报告、研发费用加计扣除明细表、最近一期财务报表", ["财务报表", "审计报告", "研发费用", "A107012", "税控"]),
        ("一、基础材料", "上年末员工缴纳社保证明", ["社保", "缴纳社保", "参保人数"]),
        ("一、基础材料", "中小企业规模类型自测凭证", ["中小企业规模", "自测凭证", "划型"]),
        ("二、直通条件佐证材料", "近两年新增股权融资证明材料", ["融资", "股权融资", "投资", "估值"]),
        ("二、直通条件佐证材料", "近三年获得国家级科技奖励证明材料", ["国家级科技奖励", "国家科学技术奖", "国家技术发明奖"]),
        ("二、直通条件佐证材料", "近三年获得省级科技奖励证明材料", ["省级科技奖励", "科学技术奖"]),
        ("二、直通条件佐证材料", "近三年进入“创客中国”中小企业创新创业大赛全国500强企业组名单的证明材料", ["创客中国", "创新创业大赛", "500强"]),
        ("三、重要指标佐证材料", "数字化转型自测结果凭证", ["数字化转型", "自测结果"]),
        ("三、重要指标佐证材料", "中华老字号证明材料", ["中华老字号"]),
        ("三、重要指标佐证材料", "省级以上质量奖荣誉证明材料", ["质量奖", "质量荣誉"]),
        ("三、重要指标佐证材料", "管理体系认证证明材料", ["ISO", "管理体系", "CMMI", "27001", "20000"]),
        ("三、重要指标佐证材料", "自主品牌证明材料", ["商标", "品牌", "自主品牌"]),
        ("三、重要指标佐证材料", "制修订标准证明材料", ["标准", "起草单位", "制修订"]),
        ("三、重要指标佐证材料", "研发机构证明材料", ["研发机构", "技术中心", "工程中心", "研究院"]),
        ("三、重要指标佐证材料", "I类知识产权证书", ["I类知识产权", "发明专利", "植物新品种", "集成电路布图"]),
        ("三、重要指标佐证材料", "II类知识产权证书", ["II类知识产权", "软件著作权", "软著", "实用新型", "外观设计"]),
        ("三、重要指标佐证材料", "细分市场领先地位证明材料", ["细分市场", "市场占有率", "排名", "领先地位"]),
        ("三、重要指标佐证材料", "上市进程证明材料", ["上市", "辅导", "股改"]),
        ("三、重要指标佐证材料", "绿色低碳发展证明材料", ["绿色", "低碳", "碳排放", "能源管理", "碳足迹"]),
        ("三、重要指标佐证材料", "区级及以上技术创新、品牌、质量、人才等奖项、资金支持、称号认定", ["高新技术企业", "科技小巨人", "品牌", "质量标杆", "人才", "奖项", "资金支持", "称号"]),
        ("三、重要指标佐证材料", "市级及以上行业协会重大奖项和称号认定", ["行业协会", "协会", "重大奖项", "称号认定"]),
        ("三、重要指标佐证材料", "信用中国查询结果、企业信用信息公示系统查询结果，及可以证明符合条件的其他材料", ["信用中国", "企业信用信息公示", "信用报告"]),
        ("四、其他相关材料", "企业LOGO照片", ["logo", "LOGO", "企业LOGO"]),
        ("四、其他相关材料", "经营场所照片", ["经营场所", "办公场地", "场所照片"]),
        ("四、其他相关材料", "主导产品照片", ["主导产品照片", "产品照片"]),
        ("四、其他相关材料", "真实性声明和合规经营承诺", ["真实性声明", "合规经营承诺", "承诺书"]),
    ]
    return [
        {"group": group, "name": name, "files": _cloud_match_material_files(materials, keywords)}
        for group, name, keywords in specs
    ]


def _cloud_add_heading(doc, text: str, level: int = 1) -> None:
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    run.bold = True
    if level == 0:
        paragraph.alignment = 1


def _cloud_set_cell(cell, text: Any) -> None:
    cell.text = _clean_text(text)


def _cloud_add_kv_table(doc, rows: list[tuple[str, str]], cols: int = 2) -> None:
    cols = max(1, cols)
    table = doc.add_table(rows=0, cols=cols * 2)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    for offset in range(0, len(rows), cols):
        cells = table.add_row().cells
        chunk = rows[offset : offset + cols]
        for idx in range(cols):
            label, value = chunk[idx] if idx < len(chunk) else ("", "")
            _cloud_set_cell(cells[idx * 2], label)
            _cloud_set_cell(cells[idx * 2 + 1], value)


def _cloud_add_metric_table(doc, rows: list[str], years: list[int], decisions: list[dict[str, Any]]) -> None:
    table = doc.add_table(rows=1, cols=len(years) + 1)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    headers = ["指标"] + [f"{year}年" for year in years]
    for cell, header in zip(table.rows[0].cells, headers):
        _cloud_set_cell(cell, header)
    for label in rows:
        cells = table.add_row().cells
        _cloud_set_cell(cells[0], label)
        for index, year in enumerate(years, start=1):
            _cloud_set_cell(cells[index], _cloud_year_value(decisions, label, year))


def _write_docx_cloud_style(
    output_path: Path,
    *,
    policy: Policy,
    enterprise: Enterprise,
    materials: list[Material],
    safe_decisions: list[dict[str, Any]],
    candidate_decisions: list[dict[str, Any]],
    pending_count: int,
) -> dict[str, Any]:
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError:
        return {"generated": False, "error": "后端缺少 python-docx，暂时不能生成成品版申报表"}

    decisions = _cloud_decision_index(safe_decisions, candidate_decisions)
    doc = Document()
    try:
        for section in doc.sections:
            section.top_margin = section.bottom_margin = Pt(54)
            section.left_margin = section.right_margin = Pt(54)
    except Exception:
        pass

    title = doc.add_paragraph()
    title.alignment = 1
    run = title.add_run("2023年度上海市“专精特新”中小企业申报表")
    run.bold = True
    run.font.size = Pt(18)
    doc.add_paragraph(
        f"生成状态：智能体成品版草稿；已确认/可直接采用字段 {len(safe_decisions)} 项，待核字段 {pending_count} 项。"
    )
    doc.add_paragraph(f"申报企业：{enterprise.name or _cloud_field_value(decisions, ['企业名称'])}")
    doc.add_paragraph(f"对应政策：{policy.title}")
    doc.add_paragraph(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    _cloud_add_heading(doc, "一、企业基本情况")
    _cloud_add_kv_table(
        doc,
        [
            ("企业名称", _cloud_field_value(decisions, ["企业名称"]) or enterprise.name),
            ("统一社会信用代码", _cloud_field_value(decisions, ["统一社会信用代码"]) or (enterprise.credit_code or "")),
            ("工商注册时间", _cloud_field_value(decisions, ["工商注册时间", "成立时间"])),
            ("注册资本（万元，人民币）", _cloud_field_value(decisions, ["注册资本万元", "注册资本"])),
            ("注册地址", _cloud_field_value(decisions, ["注册地址"])),
            ("注册区-街镇", _cloud_field_value(decisions, ["注册区街镇", "所在区"])),
            ("通讯地址", _cloud_field_value(decisions, ["通讯地址"])),
            ("邮政编码", _cloud_field_value(decisions, ["邮编", "邮政编码"])),
            ("法定代表人", _cloud_field_value(decisions, ["法定代表人"])),
            ("职务", _cloud_field_value(decisions, ["职务"])),
            ("电话", _cloud_field_value(decisions, ["电话"])),
            ("手机", _cloud_field_value(decisions, ["手机"])),
            ("联系人", _cloud_field_value(decisions, ["联系人"])),
            ("联系人职务", _cloud_field_value(decisions, ["联系人职务"])),
            ("联系人电话", _cloud_field_value(decisions, ["联系人电话"])),
            ("联系人手机", _cloud_field_value(decisions, ["联系人手机"])),
            ("传真", _cloud_field_value(decisions, ["传真"])),
            ("电子邮箱", _cloud_field_value(decisions, ["电子邮箱", "邮箱"])),
            ("所属行业及细分领域", _cloud_field_value(decisions, ["所属行业及细分领域", "所属行业"])),
            ("企业规模", _cloud_field_value(decisions, ["企业规模"])),
            ("企业类型", _cloud_field_value(decisions, ["企业类型"])),
            ("上市情况", _cloud_field_value(decisions, ["上市情况", "上市计划"])),
        ],
    )

    _cloud_add_heading(doc, "二、主导产品情况")
    _cloud_add_kv_table(
        doc,
        [
            ("主导产品名称（中文）", _cloud_field_value(decisions, ["主导产品名称中文", "主导产品或服务"])),
            ("从事该产品领域的时间（年）", _cloud_field_value(decisions, ["从事该产品领域的时间", "从事该产品领域的时间单位年"])),
            ("主导产品类别", _cloud_field_value(decisions, ["主导产品类别"])),
            ("行业领军企业", _cloud_field_value(decisions, ["行业领军企业", "行业领军企业3个以内"])),
        ],
    )

    _cloud_add_heading(doc, "三、经济效益和经营情况")
    _cloud_add_metric_table(
        doc,
        [
            "全职员工数量",
            "其中研发人员数量",
            "研发人员占全部职工比重",
            "营业收入",
            "其中主营业务收入",
            "主营业务收入占营业收入总额比重",
            "主营业务收入增长率",
            "研发费用总额",
            "研发费用总额占营业收入总额比重",
            "净利润总额",
            "净利润率",
            "净利润增长率",
            "资产总额",
            "资产负债率",
            "上缴税金",
            "新增股权融资额",
            "最近融资轮次",
            "对应估值",
            "出口额",
        ],
        [2020, 2021, 2022],
        decisions,
    )

    industry_effect = _cloud_field_value(decisions, ["主导产品是否在产业链关键环节及关键领域", "补短板"])
    six_base = _cloud_field_value(decisions, ["主导产品是否属于工业六基领域", "工业六基"])
    old_brand = _cloud_field_value(decisions, ["主导产品是否属于中华老字号名录", "中华老字号"])
    _cloud_add_heading(doc, "四、专业化")
    _cloud_add_kv_table(
        doc,
        [
            ("近2年主营业务收入平均增长率", _cloud_field_value(decisions, ["近2年主营业务收入平均增长率"])),
            ("主导产品是否在产业链关键环节取得实际成效", _cloud_checkbox_from_value(industry_effect)),
            ("说明", industry_effect),
            ("主导产品是否属于工业“六基”领域", _cloud_checkbox_from_value(six_base)),
            ("工业“六基”类别", _cloud_option_line(["核心基础零部件", "核心基础元器件", "关键软件", "先进基础工艺", "关键基础材料", "产业技术基础"], six_base)),
            ("主导产品是否属于中华老字号名录", _cloud_checkbox_from_value(old_brand)),
            ("主导产品为知名大企业直接配套", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["主导产品为知名大企业直接配套"]))),
        ],
        cols=1,
    )

    management = _cloud_field_value(decisions, ["企业管理体系认证情况", "管理体系认证"])
    _cloud_add_heading(doc, "五、精细化")
    _cloud_add_kv_table(
        doc,
        [
            ("企业数字化转型水平", _cloud_field_value(decisions, ["企业数字化转型水平", "数字化转型"])),
            ("获得省级以上质量奖荣誉", _cloud_field_value(decisions, ["获得省级以上质量奖荣誉", "质量奖"])),
            ("企业管理体系认证情况", management),
            ("认证选项", _cloud_option_line(["ISO9000质量管理体系认证", "ISO14000环境管理体系认证", "OHSAS18000职业安全健康管理体系认证", "其他"], management)),
            ("企业自主品牌", _cloud_field_value(decisions, ["企业自主品牌", "自主品牌"])),
            ("制修订标准情况", _cloud_field_value(decisions, ["制修订标准", "标准"])),
        ],
        cols=1,
    )

    strategic = _cloud_field_value(decisions, ["战略性新兴产业领域"])
    green = _cloud_field_value(decisions, ["是否实现绿色低碳发展", "绿色低碳"])
    award = _cloud_field_value(decisions, ["是否获得区级及以上技术创新品牌质量人才等奖项资金支持称号认定", "区级及以上技术创新"])
    _cloud_add_heading(doc, "六、特色化")
    _cloud_add_kv_table(
        doc,
        [
            ("所属领域是否符合本市产业导向", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["所属领域是否符合本市产业导向"]))),
            ("“3+6”新型产业体系", _cloud_field_value(decisions, ["3+6新型产业体系"])),
            ("战略性新兴产业领域", strategic),
            ("战略性新兴产业选项", _cloud_option_line(["新一代信息技术", "高端装备制造", "新材料", "生物技术", "新能源汽车", "新能源", "节能环保", "数字创意", "相关服务业"], strategic)),
            ("细分市场领先地位", _cloud_field_value(decisions, ["细分市场领先地位", "市场占有率", "本市排名", "全国排名"])),
            ("是否具有特色资源或技术", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["是否具有特色资源或技术进行研制生产", "独具特色"]))),
            ("特色说明", _cloud_field_value(decisions, ["特色说明"])),
            ("是否实现绿色低碳发展", _cloud_checkbox_from_value(green)),
            ("绿色低碳认证选项", _cloud_option_line(["绿色产品", "绿色车间", "绿色工厂", "能源管理体系认证", "碳排放管理体系认证", "产品碳足迹认证"], green)),
            ("是否获得区级及以上奖项、资金支持、称号认定", _cloud_checkbox_from_value(award)),
            ("奖项、资金支持、称号认定名称", award),
            ("是否获得市级及以上行业协会重大奖项和称号认定", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["市级及以上行业协会重大奖项和称号认定"]))),
        ],
        cols=1,
    )

    _cloud_add_heading(doc, "七、创新能力")
    _cloud_add_kv_table(
        doc,
        [
            ("建立研发机构级别", _cloud_field_value(decisions, ["建立研发机构级别", "研发机构"])),
            ("产学研合作情况", _cloud_field_value(decisions, ["产学研合作情况", "产学研合作"])),
            ("I类知识产权情况", _cloud_field_value(decisions, ["I类知识产权", "Ⅰ类知识产权"])),
            ("II类知识产权情况", _cloud_field_value(decisions, ["II类知识产权", "Ⅱ类知识产权", "软件著作权"])),
            ("近3年是否获得国家级科技奖励", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["国家级科技奖励"]))),
            ("近3年是否获得省级科技奖励", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["省级科技奖励"]))),
            ("近3年是否进入“创客中国”全国500强", _cloud_checkbox_from_value(_cloud_field_value(decisions, ["创客中国", "全国500强"]))),
        ],
        cols=1,
    )

    _cloud_add_heading(doc, "八、其他")
    _cloud_add_kv_table(
        doc,
        [
            ("企业总体情况简要介绍", _cloud_field_value(decisions, ["企业总体情况简要介绍", "企业简介"])),
            ("企业网址", _cloud_field_value(decisions, ["企业网址", "网址"])),
            ("真实性声明", "以上所填内容和提交资料均准确、真实、合法、有效、无涉密信息，本企业愿为此承担有关法律责任。"),
            ("法定代表人（签名）", "________________"),
        ],
        cols=1,
    )

    doc.add_page_break()
    _cloud_add_heading(doc, "佐证材料")
    checklist = _cloud_material_checklist(materials)
    table = doc.add_table(rows=1, cols=4)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    for cell, header in zip(table.rows[0].cells, ["序号", "类型", "附件清单", "状态"]):
        _cloud_set_cell(cell, header)
    for index, item in enumerate(checklist, start=1):
        cells = table.add_row().cells
        _cloud_set_cell(cells[0], str(index))
        _cloud_set_cell(cells[1], f"{item['group']}\n{item['name']}")
        _cloud_set_cell(cells[2], "；".join(item["files"]))
        _cloud_set_cell(cells[3], "√" if item["files"] else "")

    image_appendix: list[dict[str, Any]] = []
    image_appendix_debug: list[dict[str, Any]] = []
    image_appendix_error = ""
    try:
        image_appendix = _append_image_evidence_appendix(
            doc,
            materials,
            max_items=12,
            add_page_break=True,
            debug=image_appendix_debug,
        )
    except Exception as exc:
        image_appendix_error = _clean_text(exc, 240)

    doc.save(output_path)
    matched_count = sum(1 for item in checklist if item["files"])
    report = {
        "generated": True,
        "output_path": str(output_path.relative_to(ROOT_DIR)) if output_path.is_relative_to(ROOT_DIR) else str(output_path),
        "fields_indexed": len(decisions),
        "safe_fields": len(safe_decisions),
        "pending_fields": pending_count,
        "material_items": len(checklist),
        "matched_material_items": matched_count,
        "image_appendix_items": len(image_appendix),
        "image_appendix": image_appendix,
        "image_appendix_debug": image_appendix_debug,
    }
    if image_appendix_error:
        report["image_appendix_error"] = image_appendix_error
    return report


def _normalize_choice_text(text: Any) -> str:
    value = _normalize_label(str(text or ""))
    value = re.sub(r"[\"“”'‘’：:，,；;、\s]+", "", value)
    return value.lower()


def _choice_option_matches(option_text: str, selected_options: list[str]) -> bool:
    option_key = _normalize_choice_alias(_normalize_choice_text(option_text))
    if not option_key:
        return False
    for selected in selected_options:
        selected_key = _normalize_choice_alias(_normalize_choice_text(selected))
        if not selected_key:
            continue
        if option_key == selected_key or selected_key in option_key or option_key in selected_key:
            return True
    return False


def _normalize_choice_alias(value: str) -> str:
    value = (value or "").strip().lower()
    yes_aliases = {"\u662f", "鏄", "鏄?", "yes", "true"}
    no_aliases = {"\u5426", "鍚", "鍚?", "no", "false"}
    if value in yes_aliases:
        return "\u662f"
    if value in no_aliases:
        return "\u5426"
    return value


def _infer_selected_options_from_value(value: Any) -> list[str]:
    text = _clean_text(value)
    selected: list[str] = []
    if re.search(r"(?:\u5efa\u8bae)?\u9009\u62e9[\"'\u201c\u201d]?\u662f|^\u662f(?:\b|[\s\uff0c\u3002\uff1b,.;])", text):
        selected.append("\u662f")
    elif re.search(r"(?:\u5efa\u8bae)?\u9009\u62e9[\"'\u201c\u201d]?\u5426|^\u5426(?:\b|[\s\uff0c\u3002\uff1b,.;])", text):
        selected.append("\u5426")
    if re.search(r"建议选择[“\"']?是|选择[“\"']?是|^是\b|^是[，,；;：:]", text):
        selected.append("是")
    elif re.search(r"^否\b|^否[，,；;：:]", text):
        selected.append("否")
    option_terms = [
        "核心基础零部件",
        "核心基础元器件",
        "关键软件",
        "先进基础工艺",
        "关键基础材料",
        "产业技术基础",
        "绿色产品",
        "绿色车间",
        "绿色工厂",
        "能源管理体系认证",
        "碳排放管理体系认证",
        "产品碳足迹认证",
        "高新技术企业",
        "上海市科技小巨人企业",
        "上海市品牌引领示范企业",
        "上海市专利工作试点示范单位",
        "上海产学研合作优秀项目奖",
        "创客中国",
        "新一代信息技术",
        "高端装备制造",
        "新材料",
        "生物技术",
        "新能源汽车",
        "新能源",
        "节能环保",
        "数字创意",
        "相关服务业",
    ]
    for term in option_terms:
        if term in text and term not in selected:
            selected.append(term)
    return selected


def _selected_options_for_decision(decision: dict[str, Any]) -> list[str]:
    raw = decision.get("selected_options")
    values = raw if isinstance(raw, list) else []
    selected: list[str] = []
    for item in values:
        text = _clean_text(item)
        if text and text not in selected:
            selected.append(text)
    for item in _infer_selected_options_from_value(decision.get("value")):
        if item not in selected:
            selected.append(item)
    return selected


def _apply_choice_to_cell_unicode(cell, decision: dict[str, Any], *, append_note: bool = True) -> bool:
    selected_options = _selected_options_for_decision(decision)
    if not selected_options:
        return False

    original = cell.text or ""
    box_chars = "\u25a1\u2610\u2611\u25a0"
    box_class = re.escape(box_chars)
    if not re.search(rf"[{box_class}]", original):
        return False

    checked_count = 0

    def replace_box(match: re.Match[str]) -> str:
        nonlocal checked_count
        option_text = match.group(2)
        checked = _choice_option_matches(option_text, selected_options)
        if checked:
            checked_count += 1
        return ("\u2611" if checked else "\u25a1") + option_text

    updated = re.sub(
        rf"([{box_class}])\s*([^{box_class}\r\n]{{1,80}})",
        replace_box,
        original,
    )
    if checked_count <= 0:
        return False

    note = _strip_review_value_prefix(decision.get("value"))
    if append_note and note and note not in updated and _review_value_is_fillable(note):
        updated = f"{updated.rstrip()}\n填写结果：{note}"
    cell.text = updated
    decision["checked_options"] = selected_options
    decision["checked_count"] = checked_count
    return True


def _apply_choice_to_cell(cell, decision: dict[str, Any], *, append_note: bool = True) -> bool:
    if _apply_choice_to_cell_unicode(cell, decision, append_note=append_note):
        return True

    selected_options = _selected_options_for_decision(decision)
    if not selected_options:
        return False

    original = cell.text or ""
    if not re.search(r"[□☐☑■]", original):
        return False

    checked_count = 0

    def replace_box(match: re.Match[str]) -> str:
        nonlocal checked_count
        option_text = match.group(2)
        checked = _choice_option_matches(option_text, selected_options)
        if checked:
            checked_count += 1
        return ("☑" if checked else "□") + match.group(2)

    updated = re.sub(r"([□☐☑■])\s*([^□☐☑■\r\n]{1,80})", replace_box, original)
    if checked_count <= 0:
        return False

    note = _strip_review_value_prefix(decision.get("value"))
    if append_note and note and note not in updated and _review_value_is_fillable(note):
        updated = f"{updated.rstrip()}\n填写结果：{note}"
    cell.text = updated
    decision["checked_options"] = selected_options
    decision["checked_count"] = checked_count
    return True


def _strip_review_value_prefix(value: Any) -> str:
    text = _clean_text(value)
    while True:
        stripped = re.sub(r"^(?:待确认|请确认|建议确认)\s*[:：]\s*", "", text).strip()
        if stripped == text:
            return stripped
        text = stripped


def _review_value_is_fillable(value: str) -> bool:
    if not value:
        return False
    blocked_tokens = (
        "待补充",
        "缺少",
        "无法识别",
        "无法提取",
        "未识别",
        "未提取",
        "请上传",
        "请补充",
        "暂无",
    )
    return not any(token in value for token in blocked_tokens)


def _format_review_value_for_target(value: str, target: dict[str, Any]) -> str:
    text = _clean_text(value)
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return text

    label = _normalize_label(
        " ".join(
            str(item or "")
            for item in (
                target.get("field_label"),
                target.get("raw_label"),
                target.get("row_context"),
                target.get("target_text"),
            )
        )
    )
    if any(key in label for key in ("比重", "占比", "占营业收入", "率")):
        return f"{text}%"
    if any(key in label for key in ("员工", "职工", "人员数量", "研发人员数量")):
        return f"{text}人"
    if "融资轮次" in label:
        return f"{text}轮"
    if any(
        key in label
        for key in (
            "营业收入",
            "主营业务收入",
            "研发费用",
            "净利润",
            "资产总额",
            "上缴税金",
            "融资额",
            "出口额",
            "对应估值",
            "注册资本",
        )
    ):
        return f"{text}万元"
    return text


def _need_confirm_write_decisions(needs_confirm: list[dict[str, Any]]) -> list[dict[str, Any]]:
    writable: list[dict[str, Any]] = []
    for item in needs_confirm:
        target = item.get("target") if isinstance(item.get("target"), dict) else {}
        if not target:
            continue
        value = _strip_review_value_prefix(item.get("value"))
        if not _review_value_is_fillable(value):
            continue
        decision = dict(item)
        decision["action"] = "fill"
        decision["value"] = _format_review_value_for_target(value, target)
        decision["needs_review"] = True
        decision["review_status"] = "待用户复核"
        reason = _clean_text(decision.get("review_reason"))
        suffix = "该字段为待确认候选值，已先写入表格，提交前请用户复核。"
        decision["review_reason"] = f"{reason}；{suffix}" if reason else suffix
        writable.append(decision)
    return writable


NON_FORM_BODY_PATTERNS = (
    "\u4f50\u8bc1\u6750\u6599\u56fe\u7247\u9644\u5f55",  # 佐证材料图片附录
    "\u8d22\u52a1\u5f02\u5e38\u590d\u6838\u63d0\u793a",  # 财务异常复核提示
    "\u8bc6\u522b\u5173\u952e\u8bcd",  # 识别关键词
    "\u63d0\u53d6\u4f9d\u636e",  # 提取依据
    "\u6750\u6599\u6e05\u5355",  # 材料清单
    "\u7533\u62a5\u6750\u6599",  # 申报材料
    "\u653f\u7b56\u539f\u6587",  # 政策原文
    "\u5b98\u65b9\u9644\u4ef6",  # 官方附件
    "\u6765\u6e90\u6587\u4ef6",  # 来源文件
    "\u547d\u4e2d\u8bcd",  # 命中词
    "\u9644\u5f55",  # 附录
    "\u9644\u4ef6\\s*\\d*",  # 附件
    "PDF\\s*\u7b2c\\s*\\d+\\s*\u9875",  # PDF 第 N 页
    "official_(?:attachment|required)",
    "policy_attachment",
    "field_execution_chain",
    "source_trace",
)

NON_FORM_BODY_SOURCE_TYPES = {
    "official_attachment",
    "official_required",
    "policy_attachment",
    "policy_material",
    "application_template",
    "material_checklist",
}


def _decision_non_form_text(decision: dict[str, Any]) -> str:
    target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
    parts = [
        decision.get("field_label"),
        decision.get("raw_label"),
        decision.get("value"),
        decision.get("source_type"),
        decision.get("source_name"),
        decision.get("source_material_file_name"),
        decision.get("evidence"),
        decision.get("review_reason"),
        target.get("field_label"),
        target.get("raw_label"),
        target.get("row_context"),
        target.get("target_text"),
    ]
    return "\n".join(_clean_text(part, 1200) for part in parts if _clean_text(part))


def _is_non_form_body_decision(decision: dict[str, Any]) -> bool:
    target = decision.get("target") if isinstance(decision.get("target"), dict) else {}
    if decision.get("action") == "insert_image" and target.get("target_kind") == "image_cell":
        return False
    source_type = _clean_text(decision.get("source_type")).lower()
    if source_type in NON_FORM_BODY_SOURCE_TYPES:
        return True
    text = _decision_non_form_text(decision)
    return any(re.search(pattern, text, flags=re.I) for pattern in NON_FORM_BODY_PATTERNS)


def _non_form_suppressed_decisions(decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for decision in decisions:
        if not _is_non_form_body_decision(decision):
            continue
        rows.append(
            {
                "target_id": decision.get("target_id"),
                "field_label": decision.get("field_label"),
                "action": decision.get("action"),
                "value": _clean_text(decision.get("value"), 180),
                "source_type": decision.get("source_type"),
                "source_name": decision.get("source_name"),
                "reason": "non_form_body_content",
            }
        )
    return rows


def _submit_ready_decisions(decisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ready: list[dict[str, Any]] = []
    blocked_value_tokens = ("待复核", "待确认", "请确认", "建议确认")
    for decision in decisions:
        if _is_non_form_body_decision(decision):
            continue
        if decision.get("action") == "need_user_confirm":
            continue
        if decision.get("needs_review") or decision.get("review_status") or _clean_text(decision.get("review_reason")):
            continue
        value = _clean_text(decision.get("value"))
        if any(token in value for token in blocked_value_tokens):
            continue
        source_type = _clean_text(decision.get("source_type"))
        if decision.get("action") != "insert_image" and source_type in {"", "none"}:
            continue
        ready.append(decision)
    return ready


def _docx_block_text(element: Any) -> str:
    try:
        from docx.oxml.ns import qn
    except ImportError:
        return ""
    return "".join(node.text or "" for node in element.iter(qn("w:t")))


def _template_appendix_compact_text(text: str) -> str:
    return re.sub(r"[\s\u3000\u3001\uff0c,.\uff0e\u3002\uff1a:\uff1b;\uff08\uff09()\[\]\u3010\u3011]+", "", text or "")


def _is_template_appendix_start(text: str) -> bool:
    compact = _template_appendix_compact_text(text)
    if not compact:
        return False
    if compact.startswith("\u4f50\u8bc1\u6750\u6599") and not compact.startswith("\u4f50\u8bc1\u6750\u6599\u56fe\u7247\u9644\u5f55"):
        return True
    foundation_markers = (
        "\u4e00\u57fa\u7840\u6750\u6599",  # 一基础材料
        "\u57fa\u7840\u6750\u6599",  # 基础材料
    )
    foundation_content_markers = (
        "\u8425\u4e1a\u6267\u7167",  # 营业执照
        "\u7a0e\u63a7\u8d22\u52a1\u62a5\u8868",  # 税控财务报表
        "\u5458\u5de5\u7f34\u7eb3\u793e\u4fdd",  # 员工缴纳社保
        "\u4e2d\u5c0f\u4f01\u4e1a\u89c4\u6a21\u7c7b\u578b\u81ea\u6d4b",  # 中小企业规模类型自测
    )
    if any(compact.startswith(marker) for marker in foundation_markers) and any(
        marker in compact for marker in foundation_content_markers
    ):
        return True
    start_markers = (
        "\u4e00\u5fc5\u8981\u4f50\u8bc1\u6750\u6599",  # 一必要佐证材料
        "\u5fc5\u8981\u4f50\u8bc1\u6750\u6599",  # 必要佐证材料
        "\u4e8c\u76f4\u901a\u6761\u4ef6\u4f50\u8bc1\u6750\u6599",  # 二直通条件佐证材料
        "\u4e09\u91cd\u8981\u6307\u6807\u4f50\u8bc1\u6750\u6599",  # 三重要指标佐证材料
        "\u56db\u5176\u4ed6\u76f8\u5173\u6750\u6599",  # 四其他相关材料
    )
    if any(compact.startswith(marker) for marker in start_markers):
        return True
    return bool(
        re.match(
            r"^\u9644\u4ef6\d+\u771f\u5b9e\u6027\u58f0\u660e\u548c\u5408\u89c4\u7ecf\u8425\u627f\u8bfa.*\u6a21\u677f",
            compact,
        )
    )


def _remove_template_appendix_tail(doc) -> dict[str, Any]:
    try:
        from docx.oxml.ns import qn
    except ImportError:
        return {"removed": False, "removed_blocks": 0}

    body = doc.element.body
    children = list(body.iterchildren())
    sect_pr_tag = qn("w:sectPr")
    start_index = None
    start_text = ""

    for index, child in enumerate(children):
        if child.tag == sect_pr_tag:
            continue
        text = _docx_block_text(child)
        if _is_template_appendix_start(text):
            start_index = index
            start_text = _clean_text(text, 120)
            break

    if start_index is None:
        return {"removed": False, "removed_blocks": 0}

    removed_blocks = 0
    for child in children[start_index:]:
        if child.tag == sect_pr_tag:
            continue
        body.remove(child)
        removed_blocks += 1

    return {
        "removed": removed_blocks > 0,
        "removed_blocks": removed_blocks,
        "start_text": start_text,
    }


def _write_docx_with_plan(
    template_path: Path,
    output_path: Path,
    decisions: list[dict[str, Any]],
    *,
    append_choice_notes: bool = True,
    append_compound_notes: bool = True,
) -> list[dict[str, Any]]:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("后端缺少 python-docx，暂时不能写入 Word 申报表") from exc

    shutil.copyfile(template_path, output_path)
    doc = Document(output_path)
    written: list[dict[str, Any]] = []
    placeholder_used = _replace_placeholders_in_doc(doc, decisions)
    written_cells: set[tuple[int, int, int]] = set()

    for decision in decisions:
        target = decision["target"]
        if target.get("type") == "placeholder":
            if target.get("placeholder") in placeholder_used:
                written.append({k: v for k, v in decision.items() if k != "target"})
            continue
        if target.get("type") != "table_cell":
            continue
        cell_key = _target_cell_key(target)
        if cell_key and cell_key in written_cells:
            continue
        try:
            table = doc.tables[int(target["table_index"])]
            cell = table.rows[int(target["row_index"])].cells[int(target["col_index"])]
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if decision.get("action") == "insert_image" and target.get("target_kind") == "image_cell":
            inserted = _insert_images_into_cell(cell, decision)
            if inserted:
                written_item = {k: v for k, v in decision.items() if k != "target"}
                written_item["inserted_images_count"] = inserted
                written.append(written_item)
                if cell_key:
                    written_cells.add(cell_key)
            continue
        if target.get("target_kind") == "choice_or_compound" and _apply_choice_to_cell(cell, decision, append_note=append_choice_notes):
            written.append({k: v for k, v in decision.items() if k != "target"})
            if cell_key:
                written_cells.add(cell_key)
            continue
        existing_text = _clean_text(cell.text)
        value = str(decision.get("value") or "")
        if existing_text and target.get("target_kind") in {"choice_or_compound", "compound_text"}:
            if append_compound_notes:
                cell.text = f"{existing_text}\n填写结果：{value}"
            elif value and value not in existing_text:
                cell.text = f"{existing_text}\n{value}"
            else:
                cell.text = existing_text
        else:
            cell.text = value
        written.append({k: v for k, v in decision.items() if k != "target"})
        if cell_key:
            written_cells.add(cell_key)

    _remove_template_appendix_tail(doc)
    doc.save(output_path)
    return written


def _public_decision(decision: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(decision, dict):
        return {}
    return {k: v for k, v in decision.items() if k != "target"}


def _build_field_execution_chain(
    targets: list[dict[str, Any]],
    written: list[dict[str, Any]],
    needs_confirm: list[dict[str, Any]],
    unplanned_fields: list[dict[str, Any]],
    field_constraints: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    written_by_target = {str(item.get("target_id")): item for item in written if item.get("target_id")}
    confirm_by_target = {str(item.get("target_id")): item for item in needs_confirm if item.get("target_id")}
    unplanned_by_target = {str(item.get("target_id")): item for item in unplanned_fields if item.get("target_id")}
    constraint_by_target = {str(item.get("target_id")): item for item in field_constraints if item.get("target_id")}
    rows: list[dict[str, Any]] = []

    for target in targets:
        target_id = str(target.get("target_id") or "")
        written_item = written_by_target.get(target_id)
        confirm_item = confirm_by_target.get(target_id)
        unplanned_item = unplanned_by_target.get(target_id)
        constraint = constraint_by_target.get(target_id, {})

        if written_item:
            status = "written_review" if written_item.get("needs_review") else "written"
            final_action = "已写入表格，提交前复核。" if written_item.get("needs_review") else "已写入表格。"
        elif confirm_item:
            status = "needs_review"
            final_action = "已有候选值，但仍需用户确认。"
        elif unplanned_item or str(constraint.get("status") or "") == "missing":
            status = "missing"
            final_action = _clean_text((unplanned_item or {}).get("reason") or constraint.get("action") or "缺少可填写依据。")
        else:
            status = "skipped"
            final_action = "本次未执行写入。"

        evidence_source = (
            _clean_text((written_item or {}).get("source_name"))
            or _clean_text((confirm_item or {}).get("source_name"))
            or _clean_text(constraint.get("source_name"))
        )
        evidence_text = (
            _clean_text((written_item or {}).get("evidence"), 180)
            or _clean_text((confirm_item or {}).get("evidence"), 180)
            or _clean_text(constraint.get("evidence"), 180)
        )

        rows.append(
            {
                "target_id": target_id,
                "field_label": target.get("field_label"),
                "status": status,
                "value": (written_item or confirm_item or {}).get("value") or "",
                "source_name": evidence_source,
                "suggested_material": _clean_text(
                    (unplanned_item or {}).get("suggested_material")
                    or constraint.get("suggested_material")
                    or ""
                ),
                "steps": [
                    {
                        "agent": "表格理解 Agent",
                        "result": f"定位字段：{target.get('field_label') or target.get('raw_label')}",
                    },
                    {
                        "agent": "证据检索 Agent",
                        "result": evidence_text or "未找到可直接采用的证据。",
                        "source_name": evidence_source,
                    },
                    {
                        "agent": "推理计算 Agent",
                        "result": _clean_text((written_item or confirm_item or {}).get("review_reason") or (written_item or confirm_item or {}).get("evidence") or constraint.get("action") or "未生成计算/推理结果。", 180),
                    },
                    {
                        "agent": "写入审查 Agent",
                        "result": final_action,
                    },
                ],
            }
        )
    return rows


def _build_field_audit_summary(
    targets: list[dict[str, Any]],
    written: list[dict[str, Any]],
    needs_confirm: list[dict[str, Any]],
    unplanned_fields: list[dict[str, Any]],
    field_constraints: list[dict[str, Any]],
) -> dict[str, Any]:
    written_by_target = {str(item.get("target_id")): item for item in written if item.get("target_id")}
    confirm_by_target = {str(item.get("target_id")): item for item in needs_confirm if item.get("target_id")}
    unplanned_by_target = {str(item.get("target_id")): item for item in unplanned_fields if item.get("target_id")}
    constraint_by_target = {str(item.get("target_id")): item for item in field_constraints if item.get("target_id")}

    items: list[dict[str, Any]] = []
    for target in targets:
        target_id = str(target.get("target_id") or "")
        constraint = constraint_by_target.get(target_id, {})
        category = _audit_material_category_for_target(target)
        written_item = written_by_target.get(target_id)
        confirm_item = confirm_by_target.get(target_id)
        unplanned_item = unplanned_by_target.get(target_id)

        if written_item:
            status = "written_review" if written_item.get("needs_review") else "written"
            status_label = "已写入待复核" if written_item.get("needs_review") else "已写入"
            action = "提交前核对来源和值是否正确。" if written_item.get("needs_review") else "可在生成表格中查看已写入内容。"
        elif confirm_item:
            status = "needs_confirm"
            status_label = "待用户确认"
            action = _clean_text(confirm_item.get("review_reason")) or "已有候选材料或候选值，需要用户确认后采用。"
        elif unplanned_item or str(constraint.get("status") or "") == "missing":
            status = "missing"
            status_label = "缺少证据"
            action = _clean_text(
                (unplanned_item or {}).get("reason")
                or constraint.get("action")
                or "补充该字段对应材料后重新生成。"
            )
        elif str(constraint.get("status") or "") == "not_required":
            status = "not_required"
            status_label = "已标记无需填写"
            action = _clean_text(constraint.get("action")) or "本次跳过该字段。"
        elif str(constraint.get("status") or "") == "located" and str(constraint.get("feedback_status") or "") == "source_correct":
            status = "located"
            status_label = "已确认采用"
            action = _clean_text(constraint.get("action")) or "用户已确认该候选来源正确。"
        else:
            status = "skipped"
            status_label = "本次未处理"
            action = "未找到可执行写入决策，建议补充企业画像或对应材料。"

        evidence_source = (
            _clean_text((written_item or {}).get("source_name"))
            or _clean_text((confirm_item or {}).get("source_name"))
            or _clean_text(constraint.get("source_name"))
        )
        evidence_text = (
            _clean_text((written_item or {}).get("evidence"), 240)
            or _clean_text((confirm_item or {}).get("evidence"), 240)
            or _clean_text(constraint.get("evidence"), 240)
        )
        suggested_material = _clean_text(
            (unplanned_item or {}).get("suggested_material")
            or constraint.get("suggested_material")
            or ("" if status in {"written", "written_review", "located", "not_required"} else _suggest_material_for_target(target))
        )

        items.append(
            {
                "target_id": target_id,
                "field_label": target.get("field_label") or target.get("raw_label"),
                "status": status,
                "status_label": status_label,
                "material_category": constraint.get("material_category") or category["category"],
                "material_category_label": constraint.get("material_category_label") or category["category_label"],
                "priority": constraint.get("priority") or category["priority"],
                "missing_reason": constraint.get("missing_reason") or category["missing_reason"],
                "value": (written_item or confirm_item or {}).get("value") or "",
                "source_type": (written_item or confirm_item or constraint).get("source_type") or "none",
                "source_name": evidence_source,
                "evidence": evidence_text,
                "suggested_material": suggested_material,
                "action": action,
                "confidence": (written_item or confirm_item or {}).get("confidence"),
                "feedback_status": (
                    (written_item or confirm_item or {}).get("feedback_status")
                    or constraint.get("feedback_status")
                    or ""
                ),
                "feedback_note": (
                    (written_item or confirm_item or {}).get("feedback_note")
                    or constraint.get("feedback_note")
                    or ""
                ),
            }
        )

    def count_status(*statuses: str) -> int:
        return sum(1 for item in items if item.get("status") in statuses)

    categories = {
        "qualification": 0,
        "required": 0,
        "field_evidence": 0,
        "conditional": 0,
    }
    missing_by_category = dict(categories)
    for item in items:
        category_key = str(item.get("material_category") or "field_evidence")
        categories[category_key] = categories.get(category_key, 0) + 1
        if item.get("status") in {"missing", "needs_confirm", "skipped"}:
            missing_by_category[category_key] = missing_by_category.get(category_key, 0) + 1

    return {
        "summary": {
            "total": len(items),
            "written": count_status("written", "written_review"),
            "written_review": count_status("written_review"),
            "needs_confirm": count_status("needs_confirm"),
            "missing": count_status("missing", "skipped"),
            "not_required": count_status("not_required"),
            "categories": categories,
            "missing_by_category": missing_by_category,
        },
        "items": sorted(items, key=lambda item: (int(item.get("priority") or 9), str(item.get("status") or ""), str(item.get("field_label") or ""))),
    }


async def fill_policy_form_with_agent(
    policy: Policy,
    enterprise: Enterprise,
    materials: list[Material],
    attachment_url: str | None = None,
    attachment_title: str | None = None,
    allow_placeholders: bool = False,
    field_feedback_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    original_material_count = len(materials)
    materials = _dedupe_materials(materials)
    deduped_material_count = len(materials)
    template = _find_template(policy, attachment_url, attachment_title)
    if not template:
        raise ValueError("未找到可自动填写的申报表附件")

    source_path = _template_path(template)
    if not source_path:
        raise FileNotFoundError("该附件还没有下载到本地，暂时不能自动填写")

    role = str(template.get("attachment_role") or classify_attachment_role(template))
    if not is_fillable_role(role):
        raise ValueError("该附件不是申报表、汇总表或承诺书，暂不适合自动填写")

    suffix = source_path.suffix.lower()
    if suffix != ".docx":
        raise ValueError("申报表智能体 V1 目前只支持已转换的 .docx 官方表格")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    targets, form_analysis = _extract_docx_targets(source_path)
    if not targets:
        raise ValueError("未能从申报表中识别出可填写字段，请先配置该模板的字段映射")

    form_analysis["image_targets"] = _image_targets_for_report(targets)
    feedback_index = _field_feedback_index(field_feedback_rows)
    feedback_constraints = _feedback_constraints_for_targets(targets, feedback_index)
    manual_feedback_decisions = _manual_feedback_decisions(targets, feedback_index)
    manual_feedback_target_ids = {str(item.get("target_id")) for item in manual_feedback_decisions if item.get("target_id")}
    target_index = _index_targets(targets)
    image_decisions = _image_fill_decisions(targets, materials, feedback_index)
    image_target_ids = {str(item.get("target_id")) for item in image_decisions}
    finance_decisions = _financial_fill_decisions(targets, enterprise, materials, feedback_index)
    material_choice_decisions = _material_choice_fill_decisions(targets, enterprise, materials, feedback_index)
    local_decisions = _merge_unique_decisions(
        finance_decisions,
        material_choice_decisions,
        _local_fill_decisions(targets, enterprise, materials, feedback_index),
    )
    local_target_ids = {str(item.get("target_id")) for item in local_decisions}
    all_target_evidence = _evidence_context_for_targets(targets, materials)
    field_evidence_constraints = _field_evidence_constraints_for_targets(
        targets,
        local_decisions=local_decisions,
        image_decisions=image_decisions,
        target_evidence=all_target_evidence,
        feedback_index=feedback_index,
    )
    field_constraint_index = _constraint_index(field_evidence_constraints)
    llm_targets = [
        item
        for item in targets
        if _target_allowed_by_feedback(item, feedback_index)
        and _target_allowed_by_constraint(item, field_constraint_index)
        and _target_llm_proposal_allowed(item, field_constraint_index)
        and item["target_id"] not in local_target_ids
        and item["target_id"] not in image_target_ids
        and item["target_id"] not in manual_feedback_target_ids
    ]
    plan: dict[str, Any] = {"summary": "本地规则已完成基础字段填充。", "fields": [], "risks": [], "next_questions": []}
    llm_error = ""

    if llm_targets:
        plan = await _llm_build_fill_plan_batched(
            policy=policy,
            template=template,
            targets=llm_targets,
            enterprise=enterprise,
            materials=materials,
            feedback_index=feedback_index,
        )
        if not int(plan.get("batch_done_count") or 0):
            llm_error = "大模型分批填报未完成，已降级为本地快速填表。"
            risks = plan.get("risks") if isinstance(plan.get("risks"), list) else []
            plan["summary"] = llm_error
            plan["risks"] = [llm_error, *risks]

    llm_accepted, llm_needs_confirm = _accepted_decisions(plan, target_index, allow_placeholders=allow_placeholders)
    constrained_llm_accepted, constrained_llm_needs_confirm, suppressed_by_evidence = _apply_field_evidence_constraints_to_decisions(
        _merge_unique_decisions(llm_accepted, llm_needs_confirm),
        field_constraint_index,
        allow_placeholders=allow_placeholders,
    )
    confirmed_llm_needs: list[dict[str, Any]] = []
    remaining_llm_needs: list[dict[str, Any]] = []
    for item in constrained_llm_needs_confirm:
        item_target = item.get("target") if isinstance(item.get("target"), dict) else {}
        item_feedback = _feedback_for_target(item_target, feedback_index)
        item_status = _clean_text(item_feedback.get("status")) if item_feedback else ""
        if item_status == "source_correct":
            confirmed_llm_needs.append(_confirmed_feedback_decision(item, item_feedback))
            continue
        if item_status != "not_required":
            remaining_llm_needs.append(item)

    accepted_pre_feedback = _merge_unique_decisions(
        manual_feedback_decisions,
        image_decisions,
        local_decisions,
        constrained_llm_accepted,
        confirmed_llm_needs,
    )
    accepted, feedback_needs_confirm, suppressed_by_feedback = _apply_feedback_to_decisions(
        accepted_pre_feedback,
        feedback_index,
        allow_placeholders=allow_placeholders,
    )
    needs_confirm = remaining_llm_needs
    needs_confirm = _merge_unique_decisions(needs_confirm, feedback_needs_confirm)

    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", source_path.stem)[:80] or "application_form"
    run_id = uuid4().hex[:8]
    submit_output_name = f"{policy.id}_{run_id}_{stem}_agent_submit.docx"
    cloud_output_name = f"{policy.id}_{run_id}_{stem}_agent_cloud.docx"
    review_output_name = f"{policy.id}_{run_id}_{stem}_agent_review.docx"
    appendix_output_name = f"{policy.id}_{run_id}_{stem}_agent_appendix.docx"
    submit_output_path = OUTPUT_DIR / submit_output_name
    cloud_output_path = OUTPUT_DIR / cloud_output_name
    review_output_path = OUTPUT_DIR / review_output_name
    appendix_output_path = OUTPUT_DIR / appendix_output_name
    planned_target_ids = {
        str(item.get("target_id"))
        for item in plan.get("fields", [])
        if isinstance(item, dict) and item.get("target_id")
    }
    planned_target_ids.update(image_target_ids)
    planned_target_ids.update(local_target_ids)
    planned_target_ids.update(manual_feedback_target_ids)
    planned_target_ids.update(
        str(item.get("target_id"))
        for item in suppressed_by_feedback
        if item.get("target_id")
    )
    planned_target_ids.update(
        str(item.get("target_id"))
        for item in suppressed_by_evidence
        if item.get("target_id")
    )
    unplanned_fields = [
        {
            "target_id": item["target_id"],
            "field_label": item.get("field_label"),
            "raw_label": item.get("raw_label"),
            "reason": (
                field_constraint_index.get(item["target_id"], {}).get("action")
                or "大模型未给出可执行填报决策"
            ),
            "suggested_material": field_constraint_index.get(item["target_id"], {}).get("suggested_material") or "",
            "constraint_status": field_constraint_index.get(item["target_id"], {}).get("status") or "",
        }
        for item in targets
        if _target_allowed_by_feedback(item, feedback_index) and item["target_id"] not in planned_target_ids
    ]
    unplanned_decisions = []
    if allow_placeholders:
        for item in targets:
            if not _target_allowed_by_feedback(item, feedback_index):
                continue
            if not _target_allowed_by_constraint(item, field_constraint_index):
                continue
            if item["target_id"] in planned_target_ids:
                continue
            unplanned_decisions.append(
                {
                    "target": item,
                    "target_id": item["target_id"],
                    "field_label": item.get("field_label"),
                    "action": "need_user_confirm",
                    "value": _placeholder_value(item, "大模型未给出填报决策"),
                    "confidence": 0.0,
                    "source_type": "none",
                    "source_name": "",
                    "evidence": "大模型未给出填报决策，测试模式先写入占位。",
                    "review_reason": "待人工补充或确认。",
                }
            )
    placeholder_report_decisions = _merge_unique_decisions(
        needs_confirm,
        unplanned_decisions if allow_placeholders else [],
    )
    review_write_decisions = _need_confirm_write_decisions(needs_confirm)
    non_form_suppressed_decisions = _non_form_suppressed_decisions(accepted)
    submit_write_decisions = _submit_ready_decisions(accepted)
    review_write_plan = _merge_unique_decisions(accepted, review_write_decisions)
    submit_written = _write_docx_with_plan(
        source_path,
        submit_output_path,
        submit_write_decisions,
        append_choice_notes=False,
        append_compound_notes=False,
    )
    review_written = _write_docx_with_plan(source_path, review_output_path, review_write_plan)
    try:
        appendix_report = _write_docx_appendix_package(
            appendix_output_path,
            materials=materials,
            written=review_written,
            has_image_targets=bool(form_analysis.get("image_targets")),
            has_image_decisions=bool(image_decisions),
        )
    except Exception as exc:
        appendix_report = {
            "image_appendix": [],
            "finance_review_items": [],
            "appended": False,
            "error": f"附录追加失败：{exc}",
        }
    try:
        cloud_report = _write_docx_cloud_style(
            cloud_output_path,
            policy=policy,
            enterprise=enterprise,
            materials=materials,
            safe_decisions=submit_written,
            candidate_decisions=review_write_plan,
            pending_count=len(placeholder_report_decisions),
        )
    except Exception as exc:
        cloud_report = {
            "generated": False,
            "error": f"企业服务云样式成品版生成失败：{exc}",
        }
    report_only_pending_count = max(0, len(placeholder_report_decisions) - len(review_write_decisions))
    field_execution_chain = _build_field_execution_chain(
        targets,
        submit_written,
        needs_confirm,
        unplanned_fields,
        field_evidence_constraints,
    )
    field_audit_summary = _build_field_audit_summary(
        targets,
        submit_written,
        needs_confirm,
        unplanned_fields,
        field_evidence_constraints,
    )

    confidence_values = [float(item.get("confidence") or 0.0) for item in submit_written]
    confidence = round(sum(confidence_values) / len(confidence_values), 2) if confidence_values else 0.0
    agent_mode = "local_rules_fallback_v1" if llm_error else "llm_multi_agent_batched_v1"
    batch_done_count = int(plan.get("batch_done_count") or 0)
    batch_count = int(plan.get("batch_count") or 0)
    report: dict[str, Any] = {
        "status": "generated",
        "agent_mode": agent_mode,
        "model": settings.QWEN_MODEL,
        "policy_id": policy.id,
        "policy_title": policy.title,
        "template_title": str(template.get("title") or template.get("file_name") or source_path.name),
        "template_role": role,
        "template_path": str(source_path.relative_to(ROOT_DIR)) if source_path.is_relative_to(ROOT_DIR) else str(source_path),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "confidence": confidence,
        "agents": [
            {"name": "表格理解 Agent", "status": "done", "summary": f"识别候选字段 {len(targets)} 个"},
            {
                "name": "证据检索 Agent",
                "status": "done",
                "summary": f"读取去重后材料 {deduped_material_count} 份，并按字段检索证据",
            },
            {
                "name": "字段证据矩阵 Agent",
                "status": "done",
                "summary": (
                    f"可直接填写 {sum(1 for item in field_evidence_constraints if item.get('can_auto_fill'))} 个，"
                    f"候选待确认 {sum(1 for item in field_evidence_constraints if item.get('status') == 'needs_confirm')} 个，"
                    f"缺依据 {sum(1 for item in field_evidence_constraints if item.get('status') == 'missing')} 个"
                ),
            },
            {
                "name": "字段反馈约束 Agent",
                "status": "done",
                "summary": (
                    f"应用用户字段反馈 {len(feedback_constraints)} 条，"
                    f"优先采用人工修正值 {len(manual_feedback_decisions)} 个，"
                    f"跳过 {len(suppressed_by_feedback)} 个无需填写字段"
                ),
            },
            {
                "name": "图片插入 Agent",
                "status": "done",
                "summary": (
                    f"匹配并插入图片字段 {len(image_decisions)} 个；"
                    f"无图片栏位时追加佐证图片附录 {len(appendix_report.get('image_appendix') or [])} 项"
                ),
            },
            {
                "name": "本地规则填表 Agent",
                "status": "done",
                "summary": f"快速匹配基础字段 {len(local_decisions)} 个",
            },
            {
                "name": "填报决策 Agent",
                "status": "fallback" if llm_error else ("partial" if batch_done_count < batch_count else "done"),
                "summary": _clean_text(plan.get("summary"), 160),
            },
            {
                "name": "严格证据写入 Agent",
                "status": "done",
                "summary": (
                    f"可提交版写入 {len(submit_written)} 个安全字段；"
                    f"审查版额外写入 {len(review_write_decisions)} 个待确认候选值，"
                    f"{report_only_pending_count} 个待补字段仅进入报告；"
                    f"财务复核提示 {len(appendix_report.get('finance_review_items') or [])} 项。"
                ),
            },
            {
                "name": "字段级任务链 Agent",
                "status": "done",
                "summary": f"输出 {len(field_execution_chain)} 条字段级证据、推理、写入链路。",
            },
        ],
        "form_analysis": form_analysis,
        "material_dedupe": {
            "original_count": original_material_count,
            "deduped_count": deduped_material_count,
            "removed_count": max(0, original_material_count - deduped_material_count),
        },
        "material_sources": _material_sources(materials),
        "cloud_style_report": cloud_report,
        "appendix_report": appendix_report,
        "non_form_suppressed_fields": non_form_suppressed_decisions,
        "form_body_purity": {
            "submit_excludes_appendix": True,
            "submit_excludes_policy_article_attachments": True,
            "appendix_separated": bool(appendix_report.get("appended")),
            "suppressed_non_form_items": len(non_form_suppressed_decisions),
        },
        "field_evidence_constraints": field_evidence_constraints,
        "field_audit_summary": field_audit_summary,
        "field_feedback_constraints": feedback_constraints,
        "suppressed_fields": suppressed_by_feedback,
        "evidence_suppressed_fields": suppressed_by_evidence,
        "filled_fields": submit_written,
        "review_filled_fields": review_written,
        "field_execution_chain": field_execution_chain,
        "review_written_fields": [{k: v for k, v in item.items() if k != "target"} for item in review_write_decisions],
        "need_user_confirm_fields": [{k: v for k, v in item.items() if k != "target"} for item in needs_confirm],
        "strict_evidence_write": True,
        "withheld_placeholder_fields": [
            {k: v for k, v in item.items() if k != "target"}
            for item in placeholder_report_decisions
        ],
        "skipped_fields": [
            item
            for item in plan.get("fields", [])
            if isinstance(item, dict) and str(item.get("action") or "") == "skip"
        ],
        "risks": plan.get("risks") if isinstance(plan.get("risks"), list) else [],
        "next_questions": plan.get("next_questions") if isinstance(plan.get("next_questions"), list) else [],
    }
    if len(report.get("agents", [])) > 7:
        report["agents"][4]["summary"] = (
            f"匹配并插入图片字段 {len(image_decisions)} 个；"
            f"未写入表格正文的图片佐证单独输出到附件包 {len(appendix_report.get('image_appendix') or [])} 项。"
        )
        report["agents"][7]["summary"] = (
            f"可提交版写入 {len(submit_written)} 个安全字段；"
            f"审查版额外写入 {len(review_write_decisions)} 个待确认候选值，"
            f"{report_only_pending_count} 个待补字段仅进入报告；"
            f"附件/附录/来源说明类内容从正式表剥离 {len(non_form_suppressed_decisions)} 项。"
        )
    if llm_error:
        report["llm_error"] = llm_error
    report["batch_reports"] = plan.get("batch_reports") if isinstance(plan.get("batch_reports"), list) else []
    report["unplanned_fields"] = unplanned_fields
    if allow_placeholders:
        report["placeholder_fields"] = [
            {k: v for k, v in item.items() if k != "target"}
            for item in placeholder_report_decisions
        ]
    report["pending_fields"] = (
        report["need_user_confirm_fields"]
        + report["skipped_fields"]
        + report["unplanned_fields"]
    )

    report_path = OUTPUT_DIR / f"{policy.id}_{run_id}_{stem}_agent_report.json"
    report["output_path"] = str(submit_output_path.relative_to(ROOT_DIR))
    report["submit_output_path"] = str(submit_output_path.relative_to(ROOT_DIR))
    if cloud_report.get("generated") and cloud_output_path.exists():
        report["cloud_output_path"] = str(cloud_output_path.relative_to(ROOT_DIR))
    report["review_output_path"] = str(review_output_path.relative_to(ROOT_DIR))
    if appendix_report.get("appended") and appendix_output_path.exists():
        report["appendix_output_path"] = str(appendix_output_path.relative_to(ROOT_DIR))
    report["report_path"] = str(report_path.relative_to(ROOT_DIR))
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    generated_files = []
    if cloud_report.get("generated") and cloud_output_path.exists():
        generated_files.append(
            {
                "name": cloud_output_path.name,
                "file_id": cloud_output_path.name,
                "file_type": "docx",
                "download_url": f"/api/v1/applications/generated-files/{cloud_output_path.name}/download",
                "local_path": str(cloud_output_path.relative_to(ROOT_DIR)),
                "variant": "cloud",
            }
        )
    generated_files.extend([
        {
            "name": submit_output_path.name,
            "file_id": submit_output_path.name,
            "file_type": "docx",
            "download_url": f"/api/v1/applications/generated-files/{submit_output_path.name}/download",
            "local_path": str(submit_output_path.relative_to(ROOT_DIR)),
            "variant": "submit",
        },
        {
            "name": review_output_path.name,
            "file_id": review_output_path.name,
            "file_type": "docx",
            "download_url": f"/api/v1/applications/generated-files/{review_output_path.name}/download",
            "local_path": str(review_output_path.relative_to(ROOT_DIR)),
            "variant": "review",
        },
        {
            "name": report_path.name,
            "file_id": report_path.name,
            "file_type": "json",
            "download_url": f"/api/v1/applications/generated-files/{report_path.name}/download",
            "local_path": str(report_path.relative_to(ROOT_DIR)),
            "variant": "report",
        },
    ])

    if appendix_report.get("appended") and appendix_output_path.exists():
        generated_files.insert(
            2,
            {
                "name": appendix_output_path.name,
                "file_id": appendix_output_path.name,
                "file_type": "docx",
                "download_url": f"/api/v1/applications/generated-files/{appendix_output_path.name}/download",
                "local_path": str(appendix_output_path.relative_to(ROOT_DIR)),
                "variant": "appendix",
            },
        )

    if llm_error:
        message = (
            f"已生成可提交版和审查版申报表：可提交版写入 {len(submit_written)} 个安全字段，"
            f"审查版额外写入 {len(review_write_decisions)} 个待确认候选值，"
            f"{report_only_pending_count} 个待补字段仅放入报告；"
            f"追加佐证图片附录 {len(appendix_report.get('image_appendix') or [])} 项、财务复核提示 {len(appendix_report.get('finance_review_items') or [])} 项；"
            f"{llm_error}"
        )
    else:
        message = (
            f"申报表智能体已生成可提交版和审查版：可提交版写入 {len(submit_written)} 个安全字段，"
            f"审查版额外写入 {len(review_write_decisions)} 个待确认候选值；"
            f"{report_only_pending_count} 个待补字段仅放入报告；"
            f"追加佐证图片附录 {len(appendix_report.get('image_appendix') or [])} 项、财务复核提示 {len(appendix_report.get('finance_review_items') or [])} 项。"
        )
    appendix_image_count = len(appendix_report.get("image_appendix") or [])
    appendix_finance_count = len(appendix_report.get("finance_review_items") or [])
    appendix_note = (
        f"；已另存佐证附件包：图片 {appendix_image_count} 项、财务复核提示 {appendix_finance_count} 项"
        if appendix_report.get("appended")
        else "；本次未生成额外佐证附件包"
    )
    message = (
        f"申报表智能体已生成企业服务云样式成品版、可提交版和审查版：可提交版写入 {len(submit_written)} 个安全字段，"
        f"审查版额外写入 {len(review_write_decisions)} 个待确认候选值；"
        f"{report_only_pending_count} 个待补字段仅放入报告；"
        f"已从可提交版正文剔除 {len(non_form_suppressed_decisions)} 项附件/附录/来源说明类内容"
        f"{appendix_note}。"
    )
    if llm_error:
        message = f"{message} LLM 提示：{llm_error}"

    return {
        "status": report["status"],
        "message": message,
        "template_title": report["template_title"],
        "template_role": role,
        "filled_fields_count": len(submit_written),
        "pending_fields_count": len(report["pending_fields"]),
        "agent_mode": report["agent_mode"],
        "confidence": confidence,
        "filled_fields": report["filled_fields"],
        "need_user_confirm_fields": report["need_user_confirm_fields"],
        "evidence_report": report,
        "generated_files": generated_files,
        "report": report,
    }
