from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from openai import OpenAI

from app.core.config import settings
from app.models.policy import Policy


MAX_FIELDS_FOR_LLM = 120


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


def _normalize_label(text: str) -> str:
    label = re.sub(r"[\s:：.．、，,（）()【】\[\]《》]+", "", text or "")
    label = re.sub(r"^[一二三四五六七八九十\d]+[、.．-]?", "", label)
    return label.strip()


def _looks_like_heading(text: str) -> bool:
    text = _clean_text(text)
    if not text or len(text) > 60:
        return False
    if re.match(r"^([一二三四五六七八九十]+[、.．]|第[一二三四五六七八九十\d]+[章节部分]|[（(][一二三四五六七八九十\d]+[）)])", text):
        return True
    return bool(re.search(r"(基本信息|企业概况|经营情况|财务情况|创新能力|研发情况|项目情况|申报信息|材料清单|承诺|声明|附件)", text))


def _looks_like_note(text: str) -> bool:
    return bool(re.search(r"^(注|说明|备注|填表说明|申报说明)|需提供|须提供|提交|上传|附件|材料", text or ""))


def _looks_like_field_label(text: str) -> bool:
    label = _normalize_label(text)
    if not label or len(label) > 42:
        return False
    reject = {"序号", "单位", "备注", "说明", "填表人", "审核意见", "盖章"}
    if label in reject:
        return False
    return bool(
        re.search(
            r"(名称|代码|地址|时间|日期|资本|代表人|法人|联系人|电话|手机|邮箱|行业|人数|收入|利润|税额|资产|负债|产品|服务|项目|资金|用途|投资|内容|目标|专利|商标|标准|荣誉|认证|研发|知识产权|贷款|银行|账号|金额|占比|比例|情况|简介|说明|照片|图片|图像|LOGO|logo|经营场所|场所|截图)",
            label,
        )
    )


def _field_type(label: str, row_context: str) -> str:
    text = f"{label} {row_context}"
    if re.search(r"照片|图片|图像|LOGO|logo|经营场所|场所照片|产品照片|截图", text):
        return "image"
    if re.search(r"金额|收入|利润|税额|资产|负债|资金|投资|资本|贷款|万元|元", text):
        return "number/money"
    if re.search(r"日期|时间|年度|年月", text):
        return "date"
    if re.search(r"是否|有无|□|☐|勾选|选择", text):
        return "boolean/choice"
    if re.search(r"简介|说明|内容|目标|情况|方案|主营业务|主要产品", text):
        return "long_text"
    return "text"


def _source_hint(label: str) -> str:
    label = _normalize_label(label)
    if re.search(r"照片|图片|图像|LOGO|logo|经营场所|场所照片|产品照片|截图", label):
        return "上传图片材料"
    if re.search(r"名称|代码|地址|法人|注册资本|成立时间", label):
        return "企业画像或营业执照"
    if re.search(r"联系人|电话|手机|邮箱", label):
        return "企业画像中的联系人信息"
    if re.search(r"收入|利润|税额|资产|负债|财务|研发费用", label):
        return "财务报表、审计报告或研发费用专项材料"
    if re.search(r"专利|商标|软著|知识产权|标准|认证|荣誉", label):
        return "知识产权、资质证书或荣誉证明"
    if re.search(r"项目|技术|产品|服务|内容|目标|方案", label):
        return "项目材料、技术方案或企业补充说明"
    return "企业画像或上传佐证材料"


def _section_purpose(name: str) -> str:
    if re.search(r"基本信息|企业概况", name):
        return "采集申报主体的身份、联系方式和基础经营信息。"
    if re.search(r"经营|财务|收入|利润", name):
        return "核验企业规模、经营质量、财务指标和政策适配程度。"
    if re.search(r"创新|研发|知识产权|技术", name):
        return "说明企业创新能力、研发投入、技术成果和资质基础。"
    if re.search(r"项目", name):
        return "描述申报项目的建设内容、投入、进度、目标和预期成效。"
    if re.search(r"材料|附件|清单", name):
        return "列明申报时需要提交或补充的官方材料。"
    if re.search(r"承诺|声明", name):
        return "用于申报真实性、信用合规和责任承诺。"
    return "收集该部分对应的申报信息，并为后续自动填表提供字段定位。"


def _row_text(row: Any) -> str:
    cells = [_clean_text(cell.text, 80) for cell in row.cells]
    return " | ".join(cell for cell in cells if cell)


def _dedupe_by_key(rows: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        value = _clean_text(row.get(key))
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(row)
    return result


def _extract_materials_from_text(text: str) -> list[str]:
    items: list[str] = []
    for raw in re.split(r"[\n；;。]", text):
        line = _clean_text(raw, 120)
        if not line:
            continue
        if re.search(r"营业执照|财务报表|审计报告|纳税|社保|专利|商标|软著|知识产权|认证|证书|承诺书|申请表|申报表|材料|附件|证明|清单", line):
            line = re.sub(r"^[\d一二三四五六七八九十]+[、.．)]\s*", "", line)
            items.append(line)
    return _dedupe_by_key([{"name": item} for item in items], "name")[:40]


def _parse_docx_structure(template_path: Path) -> dict[str, Any]:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("后端缺少 python-docx，暂时不能解析 Word 申报表") from exc

    doc = Document(template_path)
    paragraphs = [_clean_text(p.text) for p in doc.paragraphs if _clean_text(p.text)]
    headings = [p for p in paragraphs if _looks_like_heading(p)]
    notes = [p for p in paragraphs if _looks_like_note(p)]

    sections: list[dict[str, Any]] = []
    current_section = headings[0] if headings else "申报表主体信息"
    section_index = 0

    if paragraphs and paragraphs[0] not in headings:
        sections.append(
            {
                "name": "表头与填表说明",
                "purpose": "识别申报表名称、适用范围和填报前置说明。",
                "fields": [],
                "notes": [p for p in paragraphs[:6] if _looks_like_note(p) or len(p) <= 80],
                "source_ref": "document header",
            }
        )

    for table_index, table in enumerate(doc.tables):
        table_rows = list(table.rows)
        table_title = ""
        if table_rows:
            first = _row_text(table_rows[0])
            if first and len(first) <= 80 and _looks_like_heading(first):
                table_title = first
        if table_title:
            current_section = table_title
        elif section_index < len(headings):
            current_section = headings[min(section_index, len(headings) - 1)]

        fields: list[dict[str, Any]] = []
        table_notes: list[str] = []
        for row_index, row in enumerate(table_rows):
            row_context = _row_text(row)
            if _looks_like_note(row_context):
                table_notes.append(row_context)
            cells = list(row.cells)
            seen_cells: set[int] = set()
            for col_index, cell in enumerate(cells):
                cell_id = id(cell._tc)
                if cell_id in seen_cells:
                    continue
                seen_cells.add(cell_id)
                text = _clean_text(cell.text)
                if not text or not _looks_like_field_label(text):
                    continue

                right_text = _clean_text(cells[col_index + 1].text) if col_index + 1 < len(cells) else ""
                likely_input = not right_text or len(right_text) <= 20 or "□" in right_text
                if not likely_input and col_index + 1 < len(cells) - 1:
                    next_right = _clean_text(cells[col_index + 2].text)
                    likely_input = not next_right
                label = _normalize_label(text)
                fields.append(
                    {
                        "label": label,
                        "field_type": _field_type(label, row_context),
                        "required": True,
                        "source_hint": _source_hint(label),
                        "source_ref": f"table {table_index + 1}, row {row_index + 1}, col {col_index + 1}",
                        "row_context": row_context,
                        "fillable": True,
                        "confidence": 0.72 if likely_input else 0.58,
                    }
                )

        fields = _dedupe_by_key(fields, "label")[:80]
        if fields or table_notes:
            section_name = current_section or f"表格 {table_index + 1}"
            sections.append(
                {
                    "name": section_name,
                    "purpose": _section_purpose(section_name),
                    "fields": fields,
                    "notes": table_notes[:8],
                    "source_ref": f"table {table_index + 1}",
                }
            )
        section_index += 1

    all_text = "\n".join(paragraphs + [_row_text(row) for table in doc.tables for row in table.rows])
    official_materials = _extract_materials_from_text(all_text)
    field_count = sum(len(section.get("fields") or []) for section in sections)
    return {
        "sections": sections,
        "official_materials_found": [item["name"] for item in official_materials],
        "warnings": [],
        "raw_analysis": {
            "paragraph_count": len(paragraphs),
            "table_count": len(doc.tables),
            "heading_count": len(headings),
            "field_count": field_count,
            "notes": notes[:20],
        },
    }


async def _llm_enrich_analysis(
    *,
    policy: Policy,
    attachment: dict[str, Any],
    analysis: dict[str, Any],
) -> dict[str, Any] | None:
    if not settings.QWEN_API_KEY:
        return None

    compact_sections = []
    for section in analysis.get("sections", [])[:12]:
        fields = section.get("fields") or []
        compact_sections.append(
            {
                "name": section.get("name"),
                "purpose": section.get("purpose"),
                "fields": [
                    {
                        "label": field.get("label"),
                        "field_type": field.get("field_type"),
                        "source_hint": field.get("source_hint"),
                    }
                    for field in fields[:MAX_FIELDS_FOR_LLM]
                ],
                "notes": section.get("notes") or [],
            }
        )

    prompt = {
        "task": "analyze_policy_application_form_structure",
        "rules": [
            "只解释申报表结构，不要编造政策条件。",
            "每个 section 的 purpose 要说明该部分在申报中的作用。",
            "fields 的 source_hint 只能写建议来源，如企业画像、营业执照、财务报表、项目材料、人工确认。",
            "如果字段需要人工确认，fill_strategy 写 need_user_confirm。",
            "输出 JSON，不要 Markdown。",
        ],
        "policy": {
            "title": policy.title,
            "policy_type": policy.policy_type,
            "materials_required": policy.materials_required or {},
        },
        "template": {
            "title": attachment.get("title") or attachment.get("file_name"),
            "role": attachment.get("attachment_role"),
        },
        "deterministic_analysis": {
            "sections": compact_sections,
            "official_materials_found": analysis.get("official_materials_found") or [],
        },
        "output_schema": {
            "summary": "一句话说明这个申报表整体用途",
            "sections": [
                {
                    "name": "部分名称",
                    "purpose": "该部分用途",
                    "fields": [
                        {
                            "label": "字段名",
                            "source_hint": "建议材料来源",
                            "fill_strategy": "auto_fill|generate_draft|need_user_confirm|manual_only",
                            "risk": "low|medium|high",
                        }
                    ],
                }
            ],
            "official_materials_found": ["从表中明确出现的材料"],
            "warnings": ["低置信或需人工确认事项"],
        },
    }

    try:
        client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=120.0)
        response = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策申报表结构解析智能体，必须谨慎、可追溯，不编造。"},
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            temperature=0.1,
        )
        content = response.choices[0].message.content or "{}"
    except Exception:
        return None

    parsed = _safe_json_loads(content)
    return parsed or None


def _merge_llm_enrichment(analysis: dict[str, Any], enrichment: dict[str, Any] | None) -> dict[str, Any]:
    if not enrichment:
        analysis["analyzer_mode"] = "deterministic"
        analysis["summary"] = "已基于申报表版式、表格字段和说明文字完成结构解析。"
        return analysis

    llm_sections = enrichment.get("sections") if isinstance(enrichment.get("sections"), list) else []
    by_name = {str(section.get("name") or ""): section for section in llm_sections if isinstance(section, dict)}

    for section in analysis.get("sections", []):
        enriched = by_name.get(str(section.get("name") or ""))
        if not enriched:
            continue
        if enriched.get("purpose"):
            section["purpose"] = _clean_text(enriched["purpose"], 160)
        field_enrich = {
            str(item.get("label") or ""): item
            for item in enriched.get("fields", [])
            if isinstance(item, dict)
        }
        for field in section.get("fields", []):
            item = field_enrich.get(str(field.get("label") or ""))
            if not item:
                continue
            for key in ("source_hint", "fill_strategy", "risk"):
                if item.get(key):
                    field[key] = _clean_text(item[key], 120)

    official_materials = enrichment.get("official_materials_found")
    if isinstance(official_materials, list):
        merged = list(analysis.get("official_materials_found") or []) + [str(item) for item in official_materials]
        analysis["official_materials_found"] = list(dict.fromkeys(_clean_text(item, 120) for item in merged if _clean_text(item)))[:50]

    warnings = enrichment.get("warnings")
    if isinstance(warnings, list):
        analysis["warnings"] = [_clean_text(item, 160) for item in warnings if _clean_text(item)][:20]
    analysis["summary"] = _clean_text(enrichment.get("summary"), 180) or "已完成申报表结构解析。"
    analysis["analyzer_mode"] = "deterministic+llm"
    return analysis


async def analyze_application_form_template(
    *,
    policy: Policy,
    attachment: dict[str, Any],
    template_path: Path,
) -> dict[str, Any]:
    suffix = template_path.suffix.lower()
    if suffix != ".docx":
        raise ValueError("申报表解析智能体 V1 目前只支持已转换的 .docx 官方表格")

    analysis = _parse_docx_structure(template_path)
    enrichment = await _llm_enrich_analysis(policy=policy, attachment=attachment, analysis=analysis)
    analysis = _merge_llm_enrichment(analysis, enrichment)

    sections = analysis.get("sections") if isinstance(analysis.get("sections"), list) else []
    field_count = sum(len(section.get("fields") or []) for section in sections if isinstance(section, dict))
    return {
        "policy_id": policy.id,
        "template_title": attachment.get("title") or attachment.get("file_name") or template_path.name,
        "template_role": attachment.get("attachment_role") or "application_form",
        "file_name": template_path.name,
        "source_path": str(template_path),
        "analyzer_mode": analysis.get("analyzer_mode") or "deterministic",
        "summary": analysis.get("summary") or "已完成申报表结构解析。",
        "section_count": len(sections),
        "field_count": field_count,
        "sections": sections,
        "official_materials_found": analysis.get("official_materials_found") or [],
        "warnings": analysis.get("warnings") or [],
        "raw_analysis": analysis.get("raw_analysis") or {},
    }
