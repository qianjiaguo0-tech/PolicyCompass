from __future__ import annotations

import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.models.enterprise import Enterprise
from app.models.material import Material
from app.models.policy import Policy


def _discover_root_dir() -> Path:
    env_root = os.getenv("POLICYCOMPASS_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()

    here = Path(__file__).resolve()
    candidates = [Path.cwd(), *here.parents]
    for candidate in candidates:
        if (candidate / "data" / "policies").exists():
            return candidate.resolve()
    for candidate in candidates:
        if (candidate / "backend").exists() and (candidate / "frontend").exists():
            return candidate.resolve()
    return here.parents[3].resolve()


ROOT_DIR = _discover_root_dir()
OUTPUT_DIR = ROOT_DIR / "data" / "policies" / "filled_applications"

FILLABLE_ROLES = {"application_form", "summary_table", "commitment_letter"}


def classify_attachment_role(attachment: dict[str, Any]) -> str:
    text = " ".join(
        str(attachment.get(k) or "")
        for k in ("title", "file_name", "url", "local_path", "converted_path")
    )
    if re.search(r"申报书|申请书|申报表|申请表|项目申报书|项目申请书|申报模板|申请模板", text):
        return "application_form"
    if re.search(r"汇总表|明细表|统计表|台账|清单表", text):
        return "summary_table"
    if re.search(r"承诺书|真实性承诺|信用承诺|声明", text):
        return "commitment_letter"
    if re.search(r"材料清单|佐证材料|附件清单|目录", text):
        return "material_checklist"
    if re.search(r"指南|操作指南|申报指南|办理指南|说明", text):
        return "application_guide"
    if re.search(r"通知|办法|细则|规定|方案|意见|规范性文件|印发|原文", text):
        return "policy_document"
    return "other"


def is_fillable_role(role: str | None) -> bool:
    return bool(role in FILLABLE_ROLES)


def normalize_policy_attachments(policy: Policy) -> list[dict[str, Any]]:
    application_info = policy.application_info or {}
    raw_attachments = application_info.get("attachments") or []
    if not isinstance(raw_attachments, list):
        return []

    normalized: list[dict[str, Any]] = []
    for raw in raw_attachments:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        role = str(item.get("attachment_role") or classify_attachment_role(item))
        item["attachment_role"] = role
        item["fillable"] = bool(item.get("fillable")) or is_fillable_role(role)
        normalized.append(item)
    return normalized


def _safe_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_value(data: dict[str, Any], keys: list[str]) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    lower_data = {str(k).lower(): v for k, v in data.items()}
    for key in keys:
        value = lower_data.get(key.lower())
        if value not in (None, ""):
            return value
    return ""


def _build_field_values(enterprise: Enterprise, materials: list[Material]) -> dict[str, str]:
    basic = _safe_dict(enterprise.basic_info)
    operation = _safe_dict(enterprise.operation_data)
    certs = _safe_dict(enterprise.certifications)
    fields = {
        "企业名称": enterprise.name or "",
        "申报单位": enterprise.name or "",
        "单位名称": enterprise.name or "",
        "公司名称": enterprise.name or "",
        "统一社会信用代码": enterprise.credit_code or "",
        "信用代码": enterprise.credit_code or "",
        "法定代表人": str(_first_value(basic, ["legal_person", "legalRepresentative", "法定代表人", "法人"]) or ""),
        "注册地址": str(_first_value(basic, ["address", "registered_address", "注册地址", "地址"]) or ""),
        "通讯地址": str(_first_value(basic, ["contact_address", "通讯地址", "地址"]) or ""),
        "联系人": str(_first_value(basic, ["contact_person", "联系人", "联系人姓名"]) or ""),
        "联系人姓名": str(_first_value(basic, ["contact_person", "联系人", "联系人姓名"]) or ""),
        "联系电话": str(_first_value(basic, ["phone", "contact_phone", "联系电话", "手机"]) or ""),
        "手机": str(_first_value(basic, ["phone", "contact_phone", "联系电话", "手机"]) or ""),
        "电子邮箱": str(_first_value(basic, ["email", "电子邮箱", "邮箱"]) or ""),
        "所属行业": str(_first_value(basic, ["industry", "所属行业", "行业"]) or ""),
        "注册资本": str(_first_value(basic, ["registered_capital", "注册资本"]) or ""),
        "成立时间": str(_first_value(basic, ["established_at", "成立时间", "成立日期"]) or ""),
        "员工人数": str(_first_value(operation, ["employees", "employee_count", "员工人数"]) or ""),
        "研发人员数": str(_first_value(operation, ["rd_staff", "研发人员数", "研发人数"]) or ""),
        "营业收入": str(_first_value(operation, ["revenue", "营业收入"]) or ""),
        "研发投入": str(_first_value(operation, ["rd_expense", "研发投入", "研发费用"]) or ""),
        "资质证书": json.dumps(certs, ensure_ascii=False) if certs else "",
        "材料清单": "；".join(m.file_name for m in materials if m.file_name),
        "填报日期": datetime.now().strftime("%Y-%m-%d"),
    }

    for material in materials:
        extracted = _safe_dict(material.extracted_data)
        for key, value in extracted.items():
            if key and value not in (None, ""):
                fields.setdefault(str(key), str(value))

    return {k: v for k, v in fields.items() if v not in (None, "")}


def _material_sources(materials: list[Material]) -> list[dict[str, str]]:
    rows = []
    for material in materials:
        rows.append(
            {
                "id": material.id,
                "file_name": material.file_name,
                "material_type": material.material_type or "",
                "category": material.category,
            }
        )
    return rows


def _find_template(policy: Policy, attachment_url: str | None, attachment_title: str | None) -> dict[str, Any] | None:
    attachments = normalize_policy_attachments(policy)
    if attachment_url or attachment_title:
        for item in attachments:
            if attachment_url and str(item.get("url") or "") == attachment_url:
                return item
            if attachment_title and str(item.get("title") or item.get("file_name") or "") == attachment_title:
                return item
    for item in attachments:
        if item.get("fillable"):
            return item
    return None


def _template_path(attachment: dict[str, Any]) -> Path | None:
    local = attachment.get("converted_path") or attachment.get("local_path")
    if not local:
        return None
    path = Path(str(local))
    if not path.is_absolute():
        path = ROOT_DIR / path
    return path if path.exists() else None


def _replace_text(text: str, fields: dict[str, str]) -> tuple[str, set[str]]:
    used: set[str] = set()
    result = text
    for key, value in fields.items():
        patterns = [
            f"{{{{{key}}}}}",
            f"{{{key}}}",
            f"【{key}】",
            f"[{key}]",
        ]
        for pattern in patterns:
            if pattern in result:
                result = result.replace(pattern, value)
                used.add(key)
    return result, used


def _fill_docx(template: Path, output: Path, fields: dict[str, str], report: dict[str, Any]) -> None:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("后端缺少 python-docx，暂时不能自动填写 Word 申报表") from exc

    try:
        shutil.copyfile(template, output)
        doc = Document(output)
    except Exception as exc:
        output.unlink(missing_ok=True)
        raise ValueError(
            f"无法打开转换后的 Word 申报表模板：{template.name}。"
            f"请确认附件已正确转换为 .docx，错误：{exc}"
        ) from exc
    used: set[str] = set()

    def replace_in_paragraph(paragraph) -> None:
        nonlocal used
        if not paragraph.runs:
            new_text, matched = _replace_text(paragraph.text, fields)
            if matched:
                paragraph.text = new_text
                used.update(matched)
            return
        full_text = "".join(run.text for run in paragraph.runs)
        new_text, matched = _replace_text(full_text, fields)
        if matched:
            paragraph.runs[0].text = new_text
            for run in paragraph.runs[1:]:
                run.text = ""
            used.update(matched)

    for paragraph in doc.paragraphs:
        replace_in_paragraph(paragraph)

    for table in doc.tables:
        for row in table.rows:
            for idx, cell in enumerate(row.cells):
                for paragraph in cell.paragraphs:
                    replace_in_paragraph(paragraph)
                if idx == 0 or cell.text.strip():
                    continue
                label = re.sub(r"[:：\s]", "", row.cells[idx - 1].text)
                for key, value in fields.items():
                    if key in label and value:
                        cell.text = value
                        used.add(key)
                        break

    report["filled_fields"] = sorted(used)
    report["pending_fields"] = [key for key in fields if key not in used]
    try:
        doc.save(output)
    except Exception as exc:
        raise ValueError(f"无法保存智能填写后的 Word 文件：{exc}") from exc


def _fill_xlsx(template: Path, output: Path, fields: dict[str, str], report: dict[str, Any]) -> None:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("后端缺少 openpyxl，暂时不能自动填写 Excel 申报表。") from exc

    try:
        shutil.copyfile(template, output)
        workbook = load_workbook(output)
    except Exception as exc:
        output.unlink(missing_ok=True)
        raise ValueError(
            f"无法打开转换后的 Excel 申报表模板：{template.name}。"
            f"请确认附件已正确转换为 .xlsx，错误：{exc}"
        ) from exc
    used: set[str] = set()
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for idx, cell in enumerate(row):
                if isinstance(cell.value, str):
                    new_text, matched = _replace_text(cell.value, fields)
                    if matched:
                        cell.value = new_text
                        used.update(matched)
                if cell.value not in (None, ""):
                    continue
                if idx == 0:
                    continue
                label = str(row[idx - 1].value or "")
                label = re.sub(r"[:：\s]", "", label)
                for key, value in fields.items():
                    if key in label and value:
                        cell.value = value
                        used.add(key)
                        break
    try:
        workbook.save(output)
    except Exception as exc:
        raise ValueError(f"无法保存智能填写后的 Excel 文件：{exc}") from exc
    report["filled_fields"] = sorted(used)
    report["pending_fields"] = [key for key in fields if key not in used]


def fill_policy_form(
    policy: Policy,
    enterprise: Enterprise,
    materials: list[Material],
    attachment_url: str | None = None,
    attachment_title: str | None = None,
) -> dict[str, Any]:
    template = _find_template(policy, attachment_url, attachment_title)
    if not template:
        raise ValueError("未找到可自动填写的申报表附件")

    source_path = _template_path(template)
    if not source_path:
        raise FileNotFoundError("该附件还没有下载到本地，暂不能自动填写")

    role = str(template.get("attachment_role") or classify_attachment_role(template))
    if not is_fillable_role(role):
        raise ValueError("该附件不是申报表、汇总表或承诺书，暂不适合自动填写")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    fields = _build_field_values(enterprise, materials)
    suffix = source_path.suffix.lower()
    stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", source_path.stem)[:80] or "application_form"
    output_name = f"{policy.id}_{uuid4().hex[:8]}_{stem}_filled{suffix if suffix in {'.docx', '.xlsx'} else '.docx'}"
    output_path = OUTPUT_DIR / output_name
    report: dict[str, Any] = {
        "status": "generated",
        "policy_id": policy.id,
        "policy_title": policy.title,
        "template_title": str(template.get("title") or template.get("file_name") or source_path.name),
        "template_role": role,
        "template_path": str(source_path.relative_to(ROOT_DIR)) if source_path.is_relative_to(ROOT_DIR) else str(source_path),
        "material_sources": _material_sources(materials),
        "filled_fields": [],
        "pending_fields": list(fields.keys()),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }

    if suffix == ".docx":
        _fill_docx(source_path, output_path, fields, report)
    elif suffix == ".xlsx":
        _fill_xlsx(source_path, output_path, fields, report)
    else:
        raise ValueError("当前只支持自动填写 .docx 和 .xlsx 表格")

    report_path = OUTPUT_DIR / f"{output_path.stem}_report.json"
    report["output_path"] = str(output_path.relative_to(ROOT_DIR))
    report["report_path"] = str(report_path.relative_to(ROOT_DIR))
    try:
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        raise ValueError(f"无法保存智能填写报告：{exc}") from exc

    generated_files = []
    if output_path.exists():
        generated_files.append(
            {
                "name": output_path.name,
                "file_id": output_path.name,
                "file_type": output_path.suffix.lstrip("."),
                "download_url": f"/api/v1/applications/generated-files/{output_path.name}/download",
                "local_path": str(output_path.relative_to(ROOT_DIR)),
            }
        )
    generated_files.append(
        {
            "name": report_path.name,
            "file_id": report_path.name,
            "file_type": "json",
            "download_url": f"/api/v1/applications/generated-files/{report_path.name}/download",
            "local_path": str(report_path.relative_to(ROOT_DIR)),
        }
    )

    return {
        "status": report["status"],
        "message": report.get("message") or "已生成智能填写结果",
        "template_title": report["template_title"],
        "template_role": role,
        "filled_fields_count": len(report.get("filled_fields") or []),
        "pending_fields_count": len(report.get("pending_fields") or []),
        "generated_files": generated_files,
        "report": report,
    }
