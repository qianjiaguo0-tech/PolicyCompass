"""Filter broad policy crawl candidates with an LLM before importing.

The browser crawler can run in broad mode to collect a larger candidate pool.
This script is the final gate: it asks the configured OpenAI-compatible LLM
whether each candidate is truly application-oriented, structures the policy,
and imports only accepted records into PostgreSQL.

Environment variables are read from .env:

    DATABASE_URL
    QWEN_API_KEY
    QWEN_BASE_URL
    QWEN_MODEL


    venv\Scripts\python.exe scripts\import_llm_filtered_policies.py --input data\policies\policy_candidates.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras
from openai import APIConnectionError, APIError, APITimeoutError
from pydantic import BaseModel, Field, ValidationError
from llm_policy_utils import (
    JSON_COLUMNS,
    POLICY_COLUMNS,
    ROOT,
    compact_text,
    coerce_policy_llm_payload,
    database_url,
    extract_json_object,
    get_client,
    load_env,
    merge_json,
    normalize_date,
)


DEFAULT_INPUT = ROOT / "data" / "policies" / "policy_candidates.jsonl"
DEFAULT_DECISION_LOG = ROOT / "data" / "policies" / "llm_policy_decisions.jsonl"

RESEARCH_COMMISSION_PATTERNS = [
    "研究课题征集",
    "课题征集",
    "委托研究",
    "课题承担",
    "承担课题",
    "课题申报",
]

PRODUCT_SCOPE_KEYWORDS = [
    "企业",
    "中小企业",
    "小微企业",
    "市场主体",
    "园区",
    "高新区",
    "开发区",
    "产业园",
    "企业服务",
    "政策兑现",
    "惠企",
    "OPC",
    "专精特新",
    "高新技术企业",
    "科技型中小企业",
    "制造业",
    "工业",
    "软件",
    "人工智能",
    "算力",
    "智能网联汽车",
]


class PolicyDecision(BaseModel):
    is_application_policy: bool = Field(description="Whether this is a policy that can be applied for.")
    reject_reason: str | None = None
    policy_type: str | None = None
    support_domain: str | None = None
    applicable_target: str | None = None
    department_category: str | None = None
    classification: dict[str, Any] = Field(default_factory=dict)
    support_details: dict[str, Any] = Field(default_factory=dict)
    application_info: dict[str, Any] = Field(default_factory=dict)
    conditions: dict[str, Any] = Field(default_factory=dict)
    prerequisites: dict[str, Any] = Field(default_factory=dict)
    materials_required: dict[str, Any] = Field(default_factory=dict)
    interpretation: str | None = None
    apply_start_date: str | None = None
    apply_end_date: str | None = None
    apply_url: str | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)
    evidence: dict[str, str] = Field(default_factory=dict)


def read_jsonl(path: Path, limit: int | None = None, offset: int = 0) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fp:
        for line_no, line in enumerate(fp, start=1):
            if line_no <= offset:
                continue
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_no}: {exc}") from exc
            if limit is not None and len(rows) >= limit:
                break
    return rows


def dedupe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        key = row.get("id") or row.get("official_url") or row.get("title")
        if not key or key in seen:
            continue
        seen.add(str(key))
        unique.append(row)
    return unique


def row_text(row: dict[str, Any]) -> str:
    return "\n".join(
        [
            str(row.get("title") or ""),
            str(row.get("applicable_target") or ""),
            str(row.get("support_domain") or ""),
            str(row.get("policy_type") or ""),
            compact_text(row.get("original_text") or "", max_chars=5000),
        ]
    )


def hard_reject_reason(row: dict[str, Any]) -> str | None:
    text = row_text(row)
    has_research_commission = any(keyword in text for keyword in RESEARCH_COMMISSION_PATTERNS)

    if has_research_commission:
        return "研究课题征集/委托研究类公告，不属于企业、园区或 OPC 可申报扶持政策。"

    return None


def has_product_scope(row: dict[str, Any], decision: PolicyDecision) -> bool:
    text = row_text(row)
    classification = decision.classification if isinstance(decision.classification, dict) else {}
    roles = classification.get("target_roles") or []
    if isinstance(roles, str):
        roles = [roles]

    if any(role in {"enterprise", "park", "opc"} for role in roles):
        return True

    return any(keyword in text for keyword in PRODUCT_SCOPE_KEYWORDS)


def build_prompt(row: dict[str, Any]) -> list[dict[str, str]]:
    output_schema = {
        "is_application_policy": "boolean; true only when enterprises, talents, parks or institutions can actively apply/declare/register/enter a list/get support.",
        "reject_reason": "string|null; explain why rejected, e.g. news, interpretation, result announcement, plan without application action.",
        "policy_type": "资金补贴/项目申报/资质认定/场景开放/融资支持/基金经费/其他|null",
        "support_domain": "人工智能/科技/工业/人才/金融/其他|null",
        "applicable_target": "企业/人才/园区/机构/公众/其他|null",
        "department_category": "科技/经信/发改/财政/人社/市场监管/其他|null",
        "classification": {
            "policy_keywords": ["keywords"],
            "eligible_regions": ["regions"],
            "industries": ["industries"],
            "is_opc_like": "boolean when it is clearly related to an industrial park or one-stop policy service",
            "target_roles": ["enterprise|park|opc|talent|institution"],
            "professional_relevance": "high/medium/low; high means relevant to enterprise, park or OPC service products",
            "source_department": "科技/经信/发改/财政/人社/园区/其他|null",
        },
        "support_details": {
            "support_method": "资金补贴/奖励/测试准入/资质认定/贷款贴息/场景开放/其他|null",
            "amount_text": "original amount or ratio text|null",
            "amount_min": "number|null, unit is CNY ten-thousand yuan if inferable",
            "amount_max": "number|null, unit is CNY ten-thousand yuan if inferable",
            "benefits": ["support benefits"],
        },
        "application_info": {
            "主管部门": "string|null",
            "申报入口": "string|null",
            "申报流程": ["steps"],
            "申报时间": "string|null",
            "contact": "string|null",
        },
        "conditions": {
            "hard_requirements": ["must meet"],
            "soft_preferences": ["bonus/preferred"],
            "negative_conditions": ["cannot apply"],
        },
        "prerequisites": {
            "qualification": ["qualification requirements"],
            "region": ["region requirements"],
            "business_status": ["operation/compliance/credit requirements"],
        },
        "materials_required": {
            "templates": [
                {
                    "name": "material name",
                    "required": True,
                    "description": "requirement",
                    "source_text": "short evidence from original text",
                }
            ]
        },
        "interpretation": "Chinese summary within 120 chars: who can apply, support, key threshold.",
        "apply_start_date": "YYYY-MM-DD|null",
        "apply_end_date": "YYYY-MM-DD|null",
        "apply_url": "string|null",
        "confidence": "0 to 1 confidence for the judgement and extraction",
        "missing_fields": ["important fields missing in source"],
        "evidence": {
            "application_action": "short quote showing application/申报/征集/认定 action",
            "target": "short quote showing applicant target",
            "support": "short quote showing support benefit",
            "conditions": "short quote showing conditions",
            "materials": "short quote showing materials",
        },
    }
    crawler_application_info = row.get("application_info") or {}
    crawler_classification = row.get("classification") or {}
    user_payload = {
        "title": row.get("title"),
        "region": row.get("region"),
        "level": row.get("level"),
        "issuing_authority": row.get("issuing_authority"),
        "official_url": row.get("official_url"),
        "publish_date": str(row.get("publish_date") or ""),
        "crawler_application_hint": (row.get("application_info") or {}).get("is_application_policy"),
        "source_metadata": {
            "source_name": crawler_classification.get("source_name"),
            "source_department": crawler_classification.get("source_department"),
            "source_priority": crawler_classification.get("source_priority"),
            "source_target_roles": crawler_classification.get("source_target_roles"),
        },
        "crawler_extracted": {
            "apply_channels": crawler_application_info.get("apply_channels", []),
            "apply_url_candidates": crawler_application_info.get("apply_url_candidates", [])[:5],
            "attachments": crawler_application_info.get("attachments", [])[:8],
        },
        "original_text": compact_text(row.get("original_text") or ""),
    }
    return [
        {
            "role": "system",
            "content": (
                "你是政策数据入库质检与结构化专家。只依据用户提供的网页标题和正文判断，不能编造。"
                "项目面向企业、园区和 OPC（一站式政策/企业服务）产品，优先保留这三类客户真正可用的政策。"
                "接受标准：这是企业、人才、园区或机构可以主动申报、申请、认定、入库、揭榜、征集、获得补贴/奖励/资质/场景/服务的政策。"
                "关键限制：研究课题征集、委托研究、课题承担单位遴选、政府购买研究服务，即使标题里有“申报/征集”，也不属于企业政策匹配产品的可申报扶持政策，除非正文明确给企业发放补贴、奖励、资助、贴息或资质认定。"
                "排除标准：新闻报道、政策解读、结果或名单公示、纯规划/意见/行动方案且没有申报动作、招投标采购、处罚、人事任免、统计公报、网页导航。"
                "如果政策虽然可申报，但与企业、园区、OPC 服务明显无关，应降低 professional_relevance，并在 reject_reason 或 missing_fields 中说明。"
                "如果不是可申报政策，is_application_policy=false，并说明 reject_reason。"
                "输出必须是严格 JSON，不要 Markdown。"
            ),
        },
        {
            "role": "user",
            "content": (
                "请判断下面候选是否应该进入“可申报政策库”，并按指定 JSON 结构输出。\n"
                f"目标 JSON 结构：{json.dumps(output_schema, ensure_ascii=False)}\n\n"
                f"候选政策：{json.dumps(user_payload, ensure_ascii=False)}"
            ),
        },
    ]


def judge_candidate(client: OpenAI, model: str, row: dict[str, Any]) -> PolicyDecision:
    response = client.chat.completions.create(
        model=model,
        messages=build_prompt(row),
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or "{}"
    payload = extract_json_object(content)
    return PolicyDecision.model_validate(coerce_policy_llm_payload(payload))


def build_import_record(row: dict[str, Any], decision: PolicyDecision) -> dict[str, Any]:
    data = decision.model_dump()
    classification = merge_json(row.get("classification"), data["classification"])
    classification.update(
        {
            "llm_filter_confidence": data["confidence"],
            "llm_filter_missing_fields": data["missing_fields"],
            "llm_filter_evidence": data["evidence"],
            "llm_filter_reject_reason": data["reject_reason"],
            "llm_filter_scope": "enterprise_park_opc",
        }
    )

    application_info = merge_json(row.get("application_info"), data["application_info"])
    application_info.update(
        {
            "is_application_policy": data["is_application_policy"],
            "llm_filter_confidence": data["confidence"],
            "llm_filter_passed": True,
        }
    )
    if data.get("apply_url"):
        application_info["申报入口"] = data["apply_url"]

    record = {column: row.get(column) for column in POLICY_COLUMNS}
    record.update(
        {
            "policy_type": data["policy_type"] or row.get("policy_type"),
            "support_domain": data["support_domain"] or row.get("support_domain"),
            "applicable_target": data["applicable_target"] or row.get("applicable_target"),
            "department_category": data["department_category"] or row.get("department_category"),
            "classification": classification,
            "support_details": data["support_details"],
            "application_info": application_info,
            "conditions": data["conditions"],
            "prerequisites": data["prerequisites"],
            "materials_required": data["materials_required"],
            "source_type": row.get("source_type") or "government",
            "source_park_id": row.get("source_park_id"),
            "is_opc_policy": bool(row.get("is_opc_policy")),
            "status": row.get("status") or "active",
            "review_status": "structured",
            "interpretation": data["interpretation"],
            "publish_date": normalize_date(row.get("publish_date")),
            "effective_date": normalize_date(row.get("effective_date")),
            "expiry_date": normalize_date(row.get("expiry_date")),
            "apply_start_date": normalize_date(data["apply_start_date"]),
            "apply_end_date": normalize_date(data["apply_end_date"]),
            "apply_url": data["apply_url"],
        }
    )
    return record


def prepare_db_record(record: dict[str, Any]) -> dict[str, Any]:
    prepared = {column: record.get(column) for column in POLICY_COLUMNS}
    for column in JSON_COLUMNS:
        if prepared[column] is not None:
            prepared[column] = psycopg2.extras.Json(prepared[column])
    return prepared


def upsert_records(records: list[dict[str, Any]]) -> None:
    if not records:
        return
    columns_sql = ", ".join(POLICY_COLUMNS)
    values_sql = ", ".join([f"%({column})s" for column in POLICY_COLUMNS])
    update_columns = [column for column in POLICY_COLUMNS if column != "id"]
    updates_sql = ", ".join([f"{column} = EXCLUDED.{column}" for column in update_columns])
    sql = f"""
        INSERT INTO policies ({columns_sql})
        VALUES ({values_sql})
        ON CONFLICT (id) DO UPDATE SET
            {updates_sql},
            updated_at = now()
    """
    conn = psycopg2.connect(database_url())
    try:
        with conn:
            with conn.cursor() as cur:
                psycopg2.extras.execute_batch(cur, sql, [prepare_db_record(row) for row in records], page_size=50)
    finally:
        conn.close()


def append_decision(path: Path | None, row: dict[str, Any], decision: PolicyDecision, status: str) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "id": row.get("id"),
        "title": row.get("title"),
        "official_url": row.get("official_url"),
        "status": status,
        "decision": decision.model_dump(),
    }
    with path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(payload, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="LLM-filter and import broad crawled policy candidates")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--limit", type=int, help="Max candidates to process")
    parser.add_argument("--offset", type=int, default=0, help="Skip first N lines in input")
    parser.add_argument("--min-confidence", type=float, default=0.6, help="Min LLM confidence required for import")
    parser.add_argument("--dry-run", action="store_true", help="Judge candidates but do not write to database")
    parser.add_argument("--timeout", type=float, default=180.0, help="LLM request timeout in seconds")
    parser.add_argument("--decision-log", type=Path, default=DEFAULT_DECISION_LOG, help="Append all LLM decisions to JSONL")
    parser.add_argument("--no-decision-log", action="store_true", help="Do not write decision log")
    args = parser.parse_args()

    load_env()
    rows = dedupe_rows(read_jsonl(args.input, limit=args.limit, offset=args.offset))
    if not rows:
        print("[done] no candidates to process")
        return

    client, model = get_client(args.timeout)
    decision_log = None if args.no_decision_log else args.decision_log
    accepted_records: list[dict[str, Any]] = []
    rejected = 0
    errors = 0

    print(f"[start] candidates={len(rows)} model={model} min_confidence={args.min_confidence}")
    for index, row in enumerate(rows, start=1):
        print(f"[candidate {index}/{len(rows)}] {row.get('title')}")
        hard_reason = hard_reject_reason(row)
        if hard_reason:
            rejected += 1
            print(f"[reject-hard] {hard_reason}")
            continue

        try:
            decision = judge_candidate(client, model, row)
        except (ValidationError, json.JSONDecodeError) as exc:
            errors += 1
            print(f"[error] invalid LLM JSON: {exc}")
            continue
        except (APIConnectionError, APITimeoutError, APIError) as exc:
            errors += 1
            print(f"[error] LLM request failed: {exc}")
            continue

        professional_relevance = str(decision.classification.get("professional_relevance", "")).lower()
        scope_passed = has_product_scope(row, decision)
        passed = (
            decision.is_application_policy
            and decision.confidence >= args.min_confidence
            and professional_relevance != "low"
            and scope_passed
        )
        append_decision(decision_log, row, decision, "accepted" if passed else "rejected")
        if not passed:
            rejected += 1
            reason = (
                decision.reject_reason
                or ("professional_relevance=low" if professional_relevance == "low" else None)
                or ("not in enterprise/park/OPC scope" if not scope_passed else None)
                or f"confidence={decision.confidence:.2f}"
            )
            print(f"[reject] {reason}")
            continue

        record = build_import_record(row, decision)
        accepted_records.append(record)
        print(f"[accept] confidence={decision.confidence:.2f} type={record.get('policy_type')}")

    if args.dry_run:
        print(f"[dry-run] accepted={len(accepted_records)} rejected={rejected} errors={errors}")
        for row in accepted_records[:10]:
            print(f"- {row.get('region')} | {row.get('title')} | {row.get('policy_type')}")
        return

    upsert_records(accepted_records)
    print(f"[done] imported={len(accepted_records)} rejected={rejected} errors={errors}")


if __name__ == "__main__":
    main()
