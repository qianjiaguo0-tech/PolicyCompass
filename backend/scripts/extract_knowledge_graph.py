"""
Extract knowledge graph entities and relationships from policies using Qwen LLM.

Usage:
    cd backend
    python scripts/extract_knowledge_graph.py             # process all policies
    python scripts/extract_knowledge_graph.py --limit 5   # process 5 policies (dry-run)
    python scripts/extract_knowledge_graph.py --policy-id <id>  # single policy
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

import sqlalchemy as sa
from dotenv import load_dotenv
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env")

from scripts.llm_policy_utils import compact_text, database_url, extract_json_object, get_client


ENTITY_TYPES = [
    "qualification",
    "support_item",
    "condition",
    "material",
    "agency",
    "industry",
    "region",
    "enterprise_type",
    "certification",
    "service",
]

RELATIONSHIP_TYPES = [
    "requires_qualification",
    "provides_subsidy",
    "has_condition",
    "requires_material",
    "issued_by",
    "applicable_to_industry",
    "applies_to_region",
    "targets_enterprise_type",
    "requires_certification",
    "provides_service",
]

POLICY_RELATION_TYPES = [
    "prerequisite",
    "complement",
    "upgrade",
    "replaces",
    "conflicts_with",
]


def build_extraction_prompt(policy_row: dict) -> str:
    fields = {}
    for col in ["classification", "support_details", "application_info", "conditions", "prerequisites", "materials_required"]:
        val = policy_row.get(col)
        if val is not None:
            fields[col] = val
    return f"""你是一个政策知识图谱构建专家。请分析以下政策信息，提取其中的实体和关系。

政策信息：
标题: {policy_row.get("title", "")}
发布机构: {policy_row.get("issuing_authority", "") or "未知"}
政策类型: {policy_row.get("policy_type", "") or "未知"}
适用对象: {policy_row.get("applicable_target", "") or "未知"}
支持领域: {policy_row.get("support_domain", "") or "未知"}
区域: {policy_row.get("region", "") or "未知"}
级别: {policy_row.get("level", "") or "未知"}

结构化字段:
{json.dumps(fields, ensure_ascii=False, indent=2)}

原文摘要:
{compact_text(policy_row.get("original_text") or "", 8000)}

请从以上信息中识别并提取实体和关系,输出严格 JSON 格式:

{{
  "entities": [
    {{
      "type": "qualification|support_item|condition|material|agency|industry|region|enterprise_type|certification|service",
      "name": "实体名称（简明扼要，去重标准化）",
      "properties": {{ "description": "简要描述" }}
    }}
  ],
  "relationships": [
    {{
      "source": "实体名称（必须与entities中的name完全一致）",
      "target": "实体名称（必须与entities中的name完全一致）",
      "type": "requires_qualification|provides_subsidy|has_condition|requires_material|issued_by|applicable_to_industry|applies_to_region|targets_enterprise_type|requires_certification|provides_service",
      "properties": {{ "description": "关系说明", "confidence": 0.9 }}
    }}
  ],
  "policy_relationships": [
    {{
      "source_title": "关联政策标题（必须和已有政策标题完全一致）",
      "target_title": "关联政策标题",
      "type": "prerequisite|complement|upgrade|replaces|conflicts_with",
      "properties": {{ "description": "关系说明" }}
    }}
  ]
}}

规则:
- 实体名称使用标准化的中文名称,去掉多余修饰词
- 只提取文中明确提到的内容,不要编造
- 不存在的数组请输出空数组 []
- 政策本身不要作为实体提取
- region 类型只提取具体的行政区域名称"""


def normalize_name(name: str) -> str:
    return name.strip().rstrip("。，、；：！？")


def resolve_policy_title(db: Session, title: str) -> Optional[str]:
    """Fuzzy match policy title to an existing policy ID."""
    row = db.execute(
        sa.text("SELECT id FROM policies WHERE title ILIKE :t LIMIT 1"),
        {"t": f"%{title.strip()}%"},
    ).fetchone()
    return row[0] if row else None


def process_policy(db: Session, policy_row: dict, client, model: str) -> int:
    policy_id = policy_row["id"]
    policy_title = policy_row.get("title", "")

    prompt = build_extraction_prompt(policy_row)

    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "你是政策知识图谱构建专家。只输出 JSON，不要 Markdown。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
            response_format={"type": "json_object"},
            timeout=180,
        )
        raw = response.choices[0].message.content
    except Exception as exc:
        print(f"  [ERROR] LLM call failed for {policy_title[:50]}: {exc}")
        return 0

    try:
        data = extract_json_object(raw)
    except Exception as exc:
        print(f"  [ERROR] JSON parse failed for {policy_title[:50]}: {exc}")
        return 0

    entities = data.get("entities", [])
    relationships = data.get("relationships", [])
    policy_relations = data.get("policy_relationships", [])

    # Upsert entities
    entity_map: dict[tuple, str] = {}  # (name, type) -> node_id

    for ent in entities:
        name = normalize_name(ent.get("name", ""))
        etype = ent.get("type", "")
        if not name or etype not in ENTITY_TYPES:
            continue

        key = (name, etype)
        if key in entity_map:
            continue

        # Check if existing node with same name+type
        existing = db.execute(
            sa.text("SELECT id FROM graph_nodes WHERE name = :n AND node_type = :t LIMIT 1"),
            {"n": name, "t": etype},
        ).fetchone()

        if existing:
            entity_map[key] = existing[0]
        else:
            node_id = uuid4().hex
            db.execute(
                sa.text(
                    "INSERT INTO graph_nodes (id, node_type, name, properties, policy_id, source_type) "
                    "VALUES (:id, :type, :name, :props, :policy_id, 'extracted')"
                ),
                {
                    "id": node_id,
                    "type": etype,
                    "name": name,
                    "props": json.dumps(ent.get("properties") or {}, ensure_ascii=False),
                    "policy_id": policy_id,
                },
            )
            entity_map[key] = node_id

    # Upsert relationships (from policy to entities)
    rel_count = 0
    for rel in relationships:
        rtype = rel.get("type", "")
        src_name = normalize_name(rel.get("source", ""))
        tgt_name = normalize_name(rel.get("target", ""))

        if rtype not in RELATIONSHIP_TYPES:
            continue

        src_key = (src_name, "policy")
        tgt_key = (tgt_name, None)
        for etype in ENTITY_TYPES:
            if (tgt_name, etype) in entity_map:
                tgt_key = (tgt_name, etype)
                break

        # source is the policy itself
        src_id = policy_id
        tgt_id = entity_map.get(tgt_key)
        if tgt_id is None:
            continue

        # Check duplicate
        dup = db.execute(
            sa.text(
                "SELECT id FROM graph_edges WHERE source_id=:s AND target_id=:t AND relationship_type=:rt"
            ),
            {"s": src_id, "t": tgt_id, "rt": rtype},
        ).fetchone()

        if not dup:
            db.execute(
                sa.text(
                    "INSERT INTO graph_edges (id, source_id, target_id, relationship_type, properties, policy_id, weight) "
                    "VALUES (:id, :s, :t, :rt, :props, :pid, :w)"
                ),
                {
                    "id": uuid4().hex,
                    "s": src_id,
                    "t": tgt_id,
                    "rt": rtype,
                    "props": json.dumps(rel.get("properties") or {}, ensure_ascii=False),
                    "pid": policy_id,
                    "w": float(rel.get("properties", {}).get("confidence", 0.8)),
                },
            )
            rel_count += 1

    # Upsert policy-to-policy relationships
    for prel in policy_relations:
        src_title = prel.get("source_title", "").strip()
        tgt_title = prel.get("target_title", "").strip()
        rtype = prel.get("type", "")

        if not src_title or not tgt_title or rtype not in POLICY_RELATION_TYPES:
            continue

        src_pid = resolve_policy_title(db, src_title)
        tgt_pid = resolve_policy_title(db, tgt_title)

        if not src_pid or not tgt_pid:
            continue

        dup = db.execute(
            sa.text(
                "SELECT id FROM graph_edges WHERE source_id=:s AND target_id=:t AND relationship_type=:rt"
            ),
            {"s": src_pid, "t": tgt_pid, "rt": rtype},
        ).fetchone()

        if not dup:
            db.execute(
                sa.text(
                    "INSERT INTO graph_edges (id, source_id, target_id, relationship_type, properties, policy_id, weight) "
                    "VALUES (:id, :s, :t, :rt, :props, :pid, :w)"
                ),
                {
                    "id": uuid4().hex,
                    "s": src_pid,
                    "t": tgt_pid,
                    "rt": rtype,
                    "props": json.dumps(prel.get("properties") or {}, ensure_ascii=False),
                    "pid": policy_id,
                    "w": 1.0,
                },
            )
            rel_count += 1

    db.commit()
    return len(entities) + rel_count


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Extract knowledge graph from policies using LLM")
    parser.add_argument("--limit", type=int, default=0, help="Max policies to process (0=all)")
    parser.add_argument("--policy-id", type=str, default="", help="Process a single policy by ID")
    parser.add_argument("--dry-run", action="store_true", help="Print prompts without calling LLM")
    args = parser.parse_args()

    db_url = database_url()
    engine = sa.create_engine(db_url)
    client, model = get_client(timeout=180)

    with Session(engine) as session:
        # Ensure policy nodes exist (seed if missing)
        session.execute(
            sa.text(
                "INSERT INTO graph_nodes (id, node_type, name, properties, policy_id, source_type) "
                "SELECT id, 'policy', title, "
                "jsonb_build_object('policy_type', policy_type, 'level', level, 'region', region, "
                "'issuing_authority', issuing_authority, 'support_domain', support_domain, "
                "'applicable_target', applicable_target, 'status', status), "
                "id, 'seed' "
                "FROM policies WHERE status = 'active' "
                "ON CONFLICT DO NOTHING"
            )
        )
        session.commit()

        # Fetch policies to process
        if args.policy_id:
            rows = session.execute(
                sa.text("SELECT * FROM policies WHERE id = :id"),
                {"id": args.policy_id},
            ).fetchall()
        else:
            query = "SELECT * FROM policies WHERE status = 'active' ORDER BY created_at DESC"
            if args.limit > 0:
                query += f" LIMIT {args.limit}"
            rows = session.execute(sa.text(query)).fetchall()

        print(f"Processing {len(rows)} policies...")

        total_created = 0
        for i, row in enumerate(rows):
            policy_row = dict(row._mapping)
            title = policy_row.get("title", "")[:60]
            print(f"[{i+1}/{len(rows)}] {title}")

            if args.dry_run:
                print(build_extraction_prompt(policy_row))
                print("---")
                continue

            try:
                created = process_policy(session, policy_row, client, model)
                total_created += created
                print(f"  -> {created} entities/relationships created")
            except Exception as exc:
                print(f"  [ERROR] {exc}")
                session.rollback()

        print(f"\nDone. Total entities/relationships created: {total_created}")


if __name__ == "__main__":
    main()
