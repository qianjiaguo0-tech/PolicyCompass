"""Structure existing policy records with an OpenAI-compatible LLM.

This script reads policies from PostgreSQL, sends each policy's original_text
to the configured LLM, extracts application-oriented fields, and optionally
writes the structured JSONB fields back to the policies table.

Environment variables are read from .env:

    DATABASE_URL
    QWEN_API_KEY
    QWEN_BASE_URL
    QWEN_MODEL

Examples:

    venv\\Scripts\\python.exe scripts\\structure_policies_with_deepseek.py --dry-run --limit 3
    venv\\Scripts\\python.exe scripts\\structure_policies_with_deepseek.py --limit 20
    venv\\Scripts\\python.exe scripts\\structure_policies_with_deepseek.py --policy-id POLICY_ID --dry-run
"""

from __future__ import annotations

import argparse
import json
from typing import Any

import psycopg2
import psycopg2.extras
from openai import APIConnectionError, APIError, APITimeoutError, OpenAI
from pydantic import BaseModel, Field, ValidationError

from llm_policy_utils import (
    compact_text,
    coerce_policy_llm_payload,
    database_url,
    extract_json_object,
    get_client,
    load_env,
    merge_json,
    normalize_date,
)


class ExtractedPolicy(BaseModel):
    policy_type: str | None = Field(
        default=None,
        description="资金补贴/项目申报/资质认定/场景准入/融资支持/基金经费/其他",
    )
    support_domain: str | None = Field(default=None, description="科技/人工智能/工业/人才/金融/其他")
    applicable_target: str | None = Field(default=None, description="企业/人才/园区/机构/公众/其他")
    department_category: str | None = Field(default=None, description="科技/经信/发改/财政/人社/市场监管/其他")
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


def fetch_policies(policy_id: str | None, limit: int) -> list[dict[str, Any]]:
    where = "where original_text is not null and length(original_text) > 50"
    params: list[Any] = []
    if policy_id:
        where += " and id = %s"
        params.append(policy_id)
    else:
        where += " and review_status = 'unreviewed'"
    params.append(limit)

    sql = f"""
        select id, title, region, issuing_authority, level, policy_type,
               support_domain, applicable_target, department_category,
               classification, support_details, application_info, conditions,
               prerequisites, materials_required, original_text, official_url,
               publish_date
        from policies
        {where}
        order by updated_at desc
        limit %s
    """
    conn = psycopg2.connect(database_url())
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def build_prompt(row: dict[str, Any]) -> list[dict[str, str]]:
    schema_hint = {
        "policy_type": "资金补贴/项目申报/资质认定/场景准入/融资支持/基金经费/其他",
        "support_domain": "科技/人工智能/工业/人才/金融/其他",
        "applicable_target": "企业/人才/园区/机构/公众/其他",
        "department_category": "科技/经信/发改/财政/人社/市场监管/其他",
        "classification": {
            "is_application_policy": "boolean，是否为可申报政策",
            "policy_keywords": ["关键词"],
            "eligible_regions": ["适用区域"],
            "industries": ["适用行业"],
        },
        "support_details": {
            "support_method": "资金补贴/奖励/测试准入/资质认定/贷款贴息/其他",
            "amount_text": "原文中的金额、比例、上限；没有则为 null",
            "amount_min": "number|null，单位为万元；无法判断则为 null",
            "amount_max": "number|null，单位为万元；无法判断则为 null",
            "benefits": ["支持内容"],
        },
        "application_info": {
            "主管部门": "string|null",
            "申报入口": "string|null",
            "申报流程": ["步骤"],
            "申报时间": "string|null",
            "contact": "string|null",
        },
        "conditions": {
            "hard_requirements": ["必须满足条件"],
            "soft_preferences": ["加分或优先条件"],
            "negative_conditions": ["不适用或限制条件"],
        },
        "prerequisites": {
            "qualification": ["资质要求"],
            "region": ["地域要求"],
            "business_status": ["经营/信用/合规要求"],
        },
        "materials_required": {
            "templates": [
                {
                    "name": "材料名称",
                    "required": True,
                    "description": "要求说明",
                    "source_text": "原文证据",
                }
            ]
        },
        "interpretation": "100字以内中文摘要，说明谁能申报、支持什么、关键门槛",
        "apply_start_date": "YYYY-MM-DD|null",
        "apply_end_date": "YYYY-MM-DD|null",
        "apply_url": "string|null",
        "confidence": "0到1，结构化置信度",
        "missing_fields": ["原文缺失或无法判断的关键字段"],
        "evidence": {
            "target": "申报对象证据句",
            "support": "支持方式证据句",
            "conditions": "条件证据句",
            "materials": "材料证据句",
        },
    }
    user_payload = {
        "title": row.get("title"),
        "region": row.get("region"),
        "issuing_authority": row.get("issuing_authority"),
        "official_url": row.get("official_url"),
        "publish_date": str(row.get("publish_date") or ""),
        "original_text": compact_text(row.get("original_text") or ""),
    }
    return [
        {
            "role": "system",
            "content": (
                "你是政策申报信息抽取专家。只依据用户给出的政策原文抽取信息，不要编造。"
                "如果原文没有明确说明，请填 null、空数组，或写入 missing_fields。"
                "证据字段必须来自原文短句。只输出严格 JSON，不要 Markdown，不要解释。"
            ),
        },
        {
            "role": "user",
            "content": (
                "请把下面政策原文结构化为指定 JSON。字段含义和目标结构如下：\n"
                f"{json.dumps(schema_hint, ensure_ascii=False)}\n\n"
                "政策数据：\n"
                f"{json.dumps(user_payload, ensure_ascii=False)}"
            ),
        },
    ]


def structure_policy(client: OpenAI, model: str, row: dict[str, Any]) -> ExtractedPolicy:
    response = client.chat.completions.create(
        model=model,
        messages=build_prompt(row),
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or "{}"
    payload = extract_json_object(content)
    return ExtractedPolicy.model_validate(coerce_policy_llm_payload(payload))


def update_policy(row: dict[str, Any], extracted: ExtractedPolicy) -> None:
    data = extracted.model_dump()
    classification = merge_json(row.get("classification"), data["classification"])
    classification["llm_confidence"] = data["confidence"]
    classification["missing_fields"] = data["missing_fields"]
    classification["evidence"] = data["evidence"]

    application_info = merge_json(row.get("application_info"), data["application_info"])
    if data.get("apply_url"):
        application_info["申报入口"] = data["apply_url"]

    update_payload = {
        "policy_type": data["policy_type"] or row.get("policy_type"),
        "support_domain": data["support_domain"] or row.get("support_domain"),
        "applicable_target": data["applicable_target"] or row.get("applicable_target"),
        "department_category": data["department_category"] or row.get("department_category"),
        "classification": psycopg2.extras.Json(classification),
        "support_details": psycopg2.extras.Json(data["support_details"]),
        "application_info": psycopg2.extras.Json(application_info),
        "conditions": psycopg2.extras.Json(data["conditions"]),
        "prerequisites": psycopg2.extras.Json(data["prerequisites"]),
        "materials_required": psycopg2.extras.Json(data["materials_required"]),
        "interpretation": data["interpretation"],
        "apply_start_date": normalize_date(data["apply_start_date"]),
        "apply_end_date": normalize_date(data["apply_end_date"]),
        "apply_url": data["apply_url"],
        "review_status": "structured",
        "id": row["id"],
    }
    sql = """
        update policies set
            policy_type = %(policy_type)s,
            support_domain = %(support_domain)s,
            applicable_target = %(applicable_target)s,
            department_category = %(department_category)s,
            classification = %(classification)s,
            support_details = %(support_details)s,
            application_info = %(application_info)s,
            conditions = %(conditions)s,
            prerequisites = %(prerequisites)s,
            materials_required = %(materials_required)s,
            interpretation = %(interpretation)s,
            apply_start_date = %(apply_start_date)s::date,
            apply_end_date = %(apply_end_date)s::date,
            apply_url = %(apply_url)s,
            review_status = %(review_status)s,
            updated_at = now()
        where id = %(id)s
    """
    conn = psycopg2.connect(database_url())
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(sql, update_payload)
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Structure policies with an OpenAI-compatible API")
    parser.add_argument("--policy-id", help="Only structure one policy id")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--dry-run", action="store_true", help="Print extracted JSON without updating database")
    parser.add_argument("--timeout", type=float, default=180.0, help="LLM request timeout in seconds")
    args = parser.parse_args()

    load_env()
    client, model = get_client(args.timeout)
    rows = fetch_policies(args.policy_id, args.limit)
    if not rows:
        print("[done] no policies to structure")
        return

    for row in rows:
        print(f"[policy] {row['id']} {row['title']}")
        try:
            extracted = structure_policy(client, model, row)
        except (ValidationError, json.JSONDecodeError) as exc:
            print(f"[error] invalid LLM JSON: {exc}")
            continue
        except (APIConnectionError, APITimeoutError, APIError) as exc:
            print(f"[error] LLM request failed: {exc}")
            continue
        print(json.dumps(extracted.model_dump(), ensure_ascii=False, indent=2))
        if not args.dry_run:
            update_policy(row, extracted)
            print(f"[updated] {row['id']}")


if __name__ == "__main__":
    main()
