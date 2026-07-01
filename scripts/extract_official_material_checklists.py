"""Extract official material checklists from downloaded policy form attachments.

The script reads converted .docx attachments, finds the official "佐证材料"
section, and writes structured material items into policies.materials_required.
It deliberately records source text and source file so the frontend can
separate official requirements from AI suggestions.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import psycopg2
from dotenv import load_dotenv
from openai import OpenAI


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "policies" / "shanghai_zjtx_2023.jsonl"

SECTION_CATEGORY = {
    "一、基础材料": ("official_required", True),
    "四、其他相关材料": ("official_required", True),
    "二、直通条件佐证材料": ("official_optional", False),
    "三、重要指标佐证材料": ("official_optional", False),
}


MATERIAL_BUCKETS = {
    "official_required",
    "official_conditional",
    "official_optional",
    "official_supplementary",
}

BUCKET_DEFAULT_STATUS = {
    "official_required": "missing",
    "official_conditional": "pending",
    "official_optional": "pending",
    "official_supplementary": "pending",
}


def relative_path(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def database_url() -> str:
    load_dotenv(ROOT / ".env")
    raw_url = os.getenv("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return raw_url.replace("postgresql+asyncpg://", "postgresql://")


def load_docx_paragraphs(path: Path) -> list[str]:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("缺少 python-docx，请先安装：pip install python-docx") from exc

    document = Document(path)
    paragraphs: list[str] = []
    for paragraph in document.paragraphs:
        text = re.sub(r"\s+", " ", paragraph.text or "").strip()
        if text:
            paragraphs.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [re.sub(r"\s+", " ", cell.text or "").strip() for cell in row.cells]
            text = " ".join(cell for cell in cells if cell)
            if text:
                paragraphs.append(text)

    return paragraphs


def normalize_item_name(text: str) -> str:
    text = re.sub(r"^\d+[、.．]\s*", "", text).strip()
    text = re.sub(r"\s+", " ", text)
    return text


def clean_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            return {}
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    return parsed if isinstance(parsed, dict) else {}


def qwen_client() -> tuple[OpenAI, str] | None:
    api_key = os.getenv("QWEN_API_KEY", "")
    if not api_key:
        return None
    base_url = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    model = os.getenv("QWEN_MODEL", "qwen-plus")
    return OpenAI(api_key=api_key, base_url=base_url, timeout=120.0), model


def fallback_bucket(item: dict[str, Any]) -> tuple[str, bool, str]:
    name = str(item.get("name") or "")
    section = str(item.get("source_section") or "")
    source = f"{section} {name}"
    if re.search(r"声明|承诺", name):
        return "official_required", True, "declaration_or_commitment"
    if re.search(r"LOGO|照片|经营场所|主导产品", name, flags=re.I):
        return "official_supplementary", False, "official_display_asset"
    if "基础" in section:
        return "official_required", True, "basic_required_material"
    if "直通" in section:
        return "official_conditional", False, "conditional_fast_track_evidence"
    if "重要指标" in section:
        return "official_optional", False, "scoring_or_optional_evidence"
    if "其他" in source:
        return "official_supplementary", False, "other_official_attachment"
    category = str(item.get("category") or "")
    if category in MATERIAL_BUCKETS:
        return category, bool(item.get("required")), "source_rule"
    return "official_optional", False, "fallback_optional"


def apply_bucket(item: dict[str, Any], bucket: str, required: bool, reason: str, confidence: float) -> dict[str, Any]:
    bucket = bucket if bucket in MATERIAL_BUCKETS else "official_optional"
    enriched = dict(item)
    enriched["category"] = bucket
    enriched["required"] = bool(required)
    enriched["status"] = BUCKET_DEFAULT_STATUS[bucket]
    enriched["classification_reason"] = reason
    enriched["classification_confidence"] = round(float(confidence), 3)
    return enriched


def fallback_classify_items(items: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    grouped = {bucket: [] for bucket in MATERIAL_BUCKETS}
    for item in items:
        bucket, required, reason = fallback_bucket(item)
        grouped[bucket].append(apply_bucket(item, bucket, required, reason, 0.72))
    trace = [
        {
            "name": "rule_fallback_classifier",
            "status": "done",
            "summary": "Classified material candidates with conservative section and keyword rules.",
        }
    ]
    return grouped, trace


def llm_classify_items(row: dict[str, Any], items: list[dict[str, Any]]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    client_bundle = qwen_client()
    if not client_bundle or not items:
        return fallback_classify_items(items)

    client, model = client_bundle
    candidates = []
    by_id = {}
    for index, item in enumerate(items, start=1):
        candidate = {
            "candidate_id": f"m{index}",
            "name": item.get("name"),
            "source_section": item.get("source_section"),
            "source_text": item.get("source_text"),
            "source_file": item.get("source_file"),
        }
        candidates.append(candidate)
        by_id[candidate["candidate_id"]] = item

    prompt = {
        "task": "multi_agent_policy_material_checklist_classification",
        "agents": [
            "Extractor Agent: verify each candidate is a real material item from official text.",
            "Necessity Agent: judge whether the item is mandatory, conditional, optional/scoring, or other official attachment.",
            "Reviewer Agent: reject over-classification; do not call a form asset mandatory unless the source says it must be submitted.",
        ],
        "category_schema": {
            "official_required": "Must-submit material for every applicant, including base qualification documents and signed declarations.",
            "official_conditional": "Required only if the applicant chooses a path or satisfies a condition.",
            "official_optional": "Optional evidence, scoring/bonus evidence, or recommended supporting evidence.",
            "official_supplementary": "Official form asset or attachment material used for display/filling, not a qualification prerequisite.",
        },
        "strict_rules": [
            "Return JSON only.",
            "Keep every candidate_id exactly once.",
            "Use source_text/source_section as evidence; do not invent materials.",
            "Photos, logo, office/site pictures, and product pictures are official_supplementary unless the source explicitly says every applicant must submit them.",
            "Declarations, commitments, business license, finance reports, social security proof, and SME self-test proof can be official_required when listed as base materials.",
        ],
        "input": {
            "policy_title": row.get("title"),
            "policy_type": row.get("policy_type"),
            "support_domain": row.get("support_domain"),
            "original_text_excerpt": str(row.get("original_text") or "")[:8000],
            "material_candidates": candidates,
        },
        "output_schema": {
            "items": [
                {
                    "candidate_id": "m1",
                    "category": "official_required|official_conditional|official_optional|official_supplementary",
                    "required": True,
                    "confidence": 0.0,
                    "reason": "brief source-grounded reason",
                }
            ],
            "agent_trace": [
                {"name": "Extractor Agent", "status": "done", "summary": "brief"},
                {"name": "Necessity Agent", "status": "done", "summary": "brief"},
                {"name": "Reviewer Agent", "status": "done", "summary": "brief"},
            ],
        },
    }

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": "You classify Chinese policy application materials. Be conservative and source-grounded.",
                },
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            temperature=0.1,
        )
        parsed = clean_json_object(response.choices[0].message.content or "{}")
    except Exception as exc:
        grouped, trace = fallback_classify_items(items)
        trace.append({"name": "llm_multi_agent_classifier", "status": "failed", "summary": str(exc)[:300]})
        return grouped, trace

    grouped = {bucket: [] for bucket in MATERIAL_BUCKETS}
    seen: set[str] = set()
    decisions = parsed.get("items") if isinstance(parsed.get("items"), list) else []
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        candidate_id = str(decision.get("candidate_id") or "")
        item = by_id.get(candidate_id)
        if not item or candidate_id in seen:
            continue
        seen.add(candidate_id)
        bucket = str(decision.get("category") or "")
        fallback_category, fallback_required, fallback_reason = fallback_bucket(item)
        if bucket not in MATERIAL_BUCKETS:
            bucket = fallback_category
        required = bool(decision.get("required")) if "required" in decision else fallback_required
        reason = str(decision.get("reason") or fallback_reason)
        try:
            confidence = float(decision.get("confidence"))
        except (TypeError, ValueError):
            confidence = 0.82
        grouped[bucket].append(apply_bucket(item, bucket, required, reason, confidence))

    for candidate_id, item in by_id.items():
        if candidate_id in seen:
            continue
        bucket, required, reason = fallback_bucket(item)
        grouped[bucket].append(apply_bucket(item, bucket, required, reason, 0.72))

    trace = parsed.get("agent_trace") if isinstance(parsed.get("agent_trace"), list) else []
    trace = [entry for entry in trace if isinstance(entry, dict)]
    trace.append(
        {
            "name": "llm_multi_agent_classifier",
            "status": "done",
            "summary": f"Classified {len(items)} candidates with {model}.",
        }
    )
    return grouped, trace


def extract_checklist_from_docx(path: Path) -> dict[str, list[dict[str, Any]]]:
    paragraphs = load_docx_paragraphs(path)
    result: dict[str, list[dict[str, Any]]] = {
        "official_required": [],
        "official_optional": [],
    }
    in_materials = False
    current_section: str | None = None

    for paragraph in paragraphs:
        if not in_materials:
            if paragraph == "佐证材料":
                in_materials = True
            continue

        if re.match(r"附件\s*\d+", paragraph):
            break

        section = next((name for name in SECTION_CATEGORY if paragraph.startswith(name)), None)
        if section:
            current_section = section
            continue

        match = re.match(r"^(\d+)[、.．]\s*(.+)$", paragraph)
        if not match or not current_section:
            continue

        category, required = SECTION_CATEGORY[current_section]
        item_text = normalize_item_name(paragraph)
        if not item_text:
            continue

        result[category].append(
            {
                "id": f"{path.stem}_{match.group(1)}",
                "name": item_text,
                "required": required,
                "category": category,
                "status": "missing" if required else "pending",
                "source_type": "official_attachment",
                "source_file": relative_path(path),
                "source_section": current_section,
                "source_text": paragraph,
                "source_or_hint": f"官方附件《{path.name}》{current_section}",
            }
        )

    return result


def attachment_docx_paths(row: dict[str, Any]) -> list[Path]:
    application_info = row.get("application_info") if isinstance(row.get("application_info"), dict) else {}
    attachments = application_info.get("attachments") if isinstance(application_info.get("attachments"), list) else []
    paths: list[Path] = []

    for attachment in attachments:
        if not isinstance(attachment, dict):
            continue
        candidate = attachment.get("converted_path") or attachment.get("local_path")
        if not candidate:
            continue
        path = (ROOT / candidate).resolve()
        if path.suffix.lower() == ".docx" and path.exists():
            paths.append(path)

    return paths


def merge_materials_required(
    row: dict[str, Any],
    extracted: dict[str, list[dict[str, Any]]],
    source_files: list[str],
    agent_trace: list[dict[str, Any]],
) -> bool:
    if not any(extracted.get(bucket) for bucket in MATERIAL_BUCKETS):
        return False

    materials_required = row.get("materials_required") if isinstance(row.get("materials_required"), dict) else {}
    materials_required = dict(materials_required)
    for bucket in MATERIAL_BUCKETS:
        materials_required[bucket] = extracted.get(bucket, [])
    materials_required["material_checklist_source"] = {
        "source_type": "official_attachment",
        "source_files": source_files,
        "extraction_method": "docx_candidates_llm_multi_agent_v1",
        "agent_trace": agent_trace,
    }
    row["materials_required"] = materials_required
    return True


def update_jsonl(input_path: Path, output_path: Path, *, use_llm: bool) -> tuple[int, int]:
    rows: list[str] = []
    updated = 0
    total = 0

    for line in input_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        total += 1
        row = json.loads(line)
        candidates: list[dict[str, Any]] = []
        source_files: list[str] = []

        for path in attachment_docx_paths(row):
            extracted = extract_checklist_from_docx(path)
            candidates.extend(extracted["official_required"])
            candidates.extend(extracted["official_optional"])
            if extracted["official_required"] or extracted["official_optional"]:
                source_files.append(relative_path(path))

        combined, agent_trace = llm_classify_items(row, candidates) if use_llm else fallback_classify_items(candidates)

        if merge_materials_required(row, combined, source_files, agent_trace):
            updated += 1
        rows.append(json.dumps(row, ensure_ascii=False))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    return total, updated


def update_db_from_jsonl(input_path: Path) -> int:
    rows = []
    for line in input_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if isinstance(row.get("materials_required"), dict):
            rows.append((json.dumps(row["materials_required"], ensure_ascii=False), row["id"]))

    if not rows:
        return 0

    with psycopg2.connect(database_url()) as conn:
        with conn.cursor() as cur:
            for materials_required, policy_id in rows:
                cur.execute(
                    "UPDATE policies SET materials_required = %s::jsonb WHERE id = %s",
                    (materials_required, policy_id),
                )
        conn.commit()
    return len(rows)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract official material checklists from converted policy attachments.")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Input JSONL policy file.")
    parser.add_argument("--output", type=Path, default=None, help="Output JSONL file. Defaults to overwriting --input.")
    parser.add_argument("--update-db", action="store_true", help="Update PostgreSQL policies.materials_required after JSONL extraction.")
    parser.add_argument("--no-llm", action="store_true", help="Use deterministic fallback classification without calling the LLM.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    load_dotenv(ROOT / ".env")
    input_path = args.input if args.input.is_absolute() else ROOT / args.input
    output_path = args.output if args.output else input_path
    if not output_path.is_absolute():
        output_path = ROOT / output_path

    total, updated = update_jsonl(input_path, output_path, use_llm=not args.no_llm)
    print(f"[done] scanned={total} updated={updated} output={relative_path(output_path)}")

    if args.update_db:
        db_updated = update_db_from_jsonl(output_path)
        print(f"[done] updated db policies={db_updated}")


if __name__ == "__main__":
    main()
