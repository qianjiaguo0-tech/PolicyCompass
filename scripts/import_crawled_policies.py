"""Import crawled policy JSONL records into the policies table."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = ROOT / "data" / "policies" / "crawled_policies.jsonl"

POLICY_COLUMNS = [
    "id",
    "title",
    "policy_number",
    "issuing_authority",
    "level",
    "policy_type",
    "support_domain",
    "applicable_target",
    "department_category",
    "classification",
    "support_details",
    "application_info",
    "conditions",
    "prerequisites",
    "materials_required",
    "source_type",
    "source_park_id",
    "is_opc_policy",
    "region",
    "status",
    "review_status",
    "original_text",
    "interpretation",
    "publish_date",
    "effective_date",
    "expiry_date",
    "apply_start_date",
    "apply_end_date",
    "official_url",
    "apply_url",
]

JSON_COLUMNS = {
    "classification",
    "support_details",
    "application_info",
    "conditions",
    "prerequisites",
    "materials_required",
}


def load_database_url() -> str:
    load_dotenv(ROOT / ".env")
    raw_url = os.getenv("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return raw_url.replace("postgresql+asyncpg://", "postgresql://")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fp:
        for line_no, line in enumerate(fp, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_no}: {exc}") from exc
    return rows


def normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    normalized = {column: record.get(column) for column in POLICY_COLUMNS}
    normalized.setdefault("source_type", "government")
    normalized.setdefault("is_opc_policy", False)
    normalized.setdefault("status", "active")
    normalized.setdefault("review_status", "unreviewed")
    for column in JSON_COLUMNS:
        if normalized[column] is not None:
            normalized[column] = psycopg2.extras.Json(normalized[column])
    return normalized


def import_records(path: Path, dry_run: bool = False) -> tuple[int, int]:
    records = [normalize_record(row) for row in read_jsonl(path)]
    if not records:
        print("[done] no records to import")
        return (0, 0)

    if dry_run:
        print(f"[dry-run] would import {len(records)} records")
        for row in records[:5]:
            print(f"- {row['region']} | {row['title']} | {row['official_url']}")
        return (0, len(records))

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

    conn = psycopg2.connect(load_database_url())
    try:
        with conn:
            with conn.cursor() as cur:
                psycopg2.extras.execute_batch(cur, sql, records, page_size=50)
        print(f"[done] imported/upserted {len(records)} records")
    finally:
        conn.close()
    return (len(records), 0)


def main() -> None:
    parser = argparse.ArgumentParser(description="Import crawled policies into PostgreSQL")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    import_records(args.input, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
