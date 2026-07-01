import json
import re
from typing import Callable

from app.models.material import Material


PROCESSING_STATUSES = {"reviewing", "ocr_processing"}


def normalize_material_text(value: str | None) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def format_material_group_source(materials: list[Material]) -> str:
    file_names = [material.file_name for material in materials if material.file_name]
    if not file_names:
        return ""
    if len(file_names) == 1:
        return f"已上传材料：{file_names[0]}"
    return f"已上传 {len(file_names)} 份材料：{'、'.join(file_names[:3])}"


def _material_blob(material: Material) -> str:
    parts = [
        material.file_name or "",
        material.material_type or "",
        material.category or "",
        material.ocr_content or "",
    ]
    if isinstance(material.extracted_data, dict):
        parts.append(json.dumps(material.extracted_data, ensure_ascii=False))
    if isinstance(material.review_detail, dict):
        parts.append(json.dumps(material.review_detail, ensure_ascii=False))
    return "\n".join(part for part in parts if part)


def _group_blob(materials: list[Material]) -> str:
    return normalize_material_text("\n".join(_material_blob(material) for material in materials))


def _first_review_reason(materials: list[Material]) -> str:
    for material in materials:
        detail = material.review_detail if isinstance(material.review_detail, dict) else {}
        reason = detail.get("reason") or detail.get("parse_message")
        if reason:
            return str(reason)
    return ""


def _has_any(blob: str, terms: list[str]) -> bool:
    return any(normalize_material_text(term) in blob for term in terms)


def _has_recent_period(blob: str) -> bool:
    if _has_any(blob, ["最近一期", "近期财务报表"]):
        return True
    return bool(re.search(r"20\d{2}(?:[.\-/年]?)(?:0?[1-9]|1[0-2])", blob))


def _has_three_financial_years(blob: str) -> bool:
    years = set(re.findall(r"20\d{2}", blob))
    return len(years) >= 3 and _has_any(blob, ["财务报表", "税控财务报表", "审计报告", "资产负债表", "利润表"])


def _financial_component_checks(requirement_text: str) -> list[tuple[str, Callable[[str], bool]]]:
    req = normalize_material_text(requirement_text)
    checks: list[tuple[str, Callable[[str], bool]]] = []
    if "财务报表" not in req and "审计报告" not in req and "研发费用" not in req and "a107012" not in req:
        return checks

    if "近三年" in req and "财务报表" in req:
        checks.append(("近三年税控财务报表", _has_three_financial_years))
    if "审计报告" in req:
        checks.append(("上年度审计报告", lambda blob: _has_any(blob, ["审计报告", "审计报表"])))
    if "研发费用" in req or "加计扣除" in req or "a107012" in req:
        checks.append(("研发费用加计扣除优惠明细表（A107012）", lambda blob: _has_any(blob, ["研发费用", "加计扣除", "a107012"])))
    if "最近一期" in req and "财务报表" in req:
        checks.append(("最近一期财务报表", lambda blob: _has_recent_period(blob) and _has_any(blob, ["财务报表", "资产负债表", "利润表"])))
    return checks


def _keyword_match(component: str, blob: str) -> bool:
    normalized = normalize_material_text(component)
    if normalized and normalized in blob:
        return True
    tokens = [
        token
        for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", normalized)
        if token not in {"材料", "证明", "报告", "文件", "提供", "包括", "应当", "可以"}
    ]
    if not tokens:
        return False
    matched = sum(1 for token in tokens[:8] if token.lower() in blob)
    return matched >= min(2, len(tokens))


def _generic_component_checks(requirement_text: str) -> list[tuple[str, Callable[[str], bool]]]:
    cleaned = re.sub(r"^\s*\d+[、.．]\s*", "", str(requirement_text or "")).strip()
    parts = [
        part.strip(" ：:()（）")
        for part in re.split(r"[，,、；;。]+", cleaned)
        if len(normalize_material_text(part)) >= 4
    ]
    if len(parts) <= 1:
        return []
    return [(part, lambda blob, label=part: _keyword_match(label, blob)) for part in parts[:8]]


def _component_checks(requirement_text: str) -> list[tuple[str, Callable[[str], bool]]]:
    return _financial_component_checks(requirement_text) or _generic_component_checks(requirement_text)


def build_material_group_review(materials: list[Material], requirement_text: str) -> dict:
    materials = [material for material in materials if material]
    statuses = [material.review_status or "uploaded" for material in materials]
    source = format_material_group_source(materials)
    if not materials:
        return {"status": "uploaded", "reason": ""}
    if "ocr_processing" in statuses:
        return {"status": "ocr_processing", "reason": "材料正在 OCR 识别，完成后会自动更新核验结果。"}
    if "reviewing" in statuses:
        return {"status": "reviewing", "reason": "材料正在核验，完成后会自动更新结果。"}
    if "passed" in statuses:
        return {"status": "passed", "reason": _first_review_reason(materials) or "材料已通过核验。"}

    checks = _component_checks(requirement_text)
    if len(materials) > 1 and checks and any(status == "failed" for status in statuses):
        blob = _group_blob(materials)
        matched: list[str] = []
        missing: list[str] = []
        for label, predicate in checks:
            if predicate(blob):
                matched.append(label)
            else:
                missing.append(label)
        if matched and not missing:
            return {
                "status": "passed",
                "reason": f"{source}，已按组合材料覆盖全部要求：{'、'.join(matched)}。",
                "evidence": matched,
                "missing": [],
                "reviewer": "material_group",
            }
        if matched:
            return {
                "status": "failed",
                "reason": f"{source}，组合核验后仍缺：{'、'.join(missing)}。",
                "evidence": matched,
                "missing": missing,
                "reviewer": "material_group",
            }

    if "failed" in statuses:
        return {"status": "failed", "reason": _first_review_reason(materials)}
    return {"status": "uploaded", "reason": source}
