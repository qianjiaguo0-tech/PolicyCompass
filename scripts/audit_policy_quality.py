"""Audit policy database quality without modifying data."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras

from llm_policy_utils import ROOT, database_url, load_env


DEFAULT_OUTPUT = ROOT / "data" / "policies" / "policy_quality_report.json"


def is_empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


def json_has_any(value: Any, keys: list[str]) -> bool:
    if not isinstance(value, dict):
        return False
    for key in keys:
        row = value.get(key)
        if isinstance(row, list) and row:
            return True
        if isinstance(row, dict) and row:
            return True
        if isinstance(row, str) and row.strip():
            return True
    return False


def normalize_title(title: str | None) -> str:
    text = re.sub(r"\s+", "", title or "")
    text = re.sub(r"[【】\[\]（）()《》<>“”\"'：:，,。.\-—_]", "", text)
    return text.lower()


def looks_like_noise(row: dict[str, Any]) -> bool:
    text = "\n".join(
        [
            str(row.get("title") or ""),
            str(row.get("interpretation") or ""),
            str(row.get("original_text") or "")[:1000],
        ]
    )
    reject_terms = ["名单公示", "结果公示", "政策解读", "新闻发布会", "统计公报", "采购", "招标", "中标", "人事任免", "行政处罚"]
    apply_terms = ["申报", "申请", "认定", "征集", "入库", "补贴", "奖励", "资助", "扶持", "揭榜"]
    return any(term in text for term in reject_terms) and not any(term in text for term in apply_terms)


def quality_issues(row: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if is_empty(row.get("title")):
        issues.append("missing_title")
    if is_empty(row.get("region")):
        issues.append("missing_region")
    if is_empty(row.get("policy_type")):
        issues.append("missing_policy_type")
    if is_empty(row.get("support_domain")):
        issues.append("missing_support_domain")
    if is_empty(row.get("applicable_target")):
        issues.append("missing_applicable_target")
    if is_empty(row.get("interpretation")):
        issues.append("missing_interpretation")
    if is_empty(row.get("original_text")) or len(row.get("original_text") or "") < 80:
        issues.append("weak_original_text")
    if not json_has_any(row.get("conditions"), ["required", "hard_requirements", "bonus", "soft_preferences", "exclusion", "negative_conditions"]):
        issues.append("missing_conditions")
    if not json_has_any(row.get("materials_required"), ["templates", "materials", "required_materials"]):
        issues.append("missing_materials_required")
    if not json_has_any(row.get("support_details"), ["support_method", "amount_text", "amount", "amount_max", "benefits", "supports"]):
        issues.append("missing_support_details")
    if not json_has_any(row.get("application_info"), ["申报入口", "申报流程", "申报时间", "process", "apply_url", "主管部门"]):
        issues.append("missing_application_info")
    if row.get("review_status") not in {"structured", "approved"}:
        issues.append("not_structured")
    if looks_like_noise(row):
        issues.append("possible_non_application_policy")
    return issues


def fetch_policies() -> list[dict[str, Any]]:
    sql = """
        select id, title, policy_number, issuing_authority, level, policy_type,
               support_domain, applicable_target, department_category,
               classification, support_details, application_info, conditions,
               prerequisites, materials_required, source_type, is_opc_policy,
               region, status, review_status, original_text, interpretation,
               publish_date, effective_date, expiry_date, apply_start_date,
               apply_end_date, official_url, apply_url, created_at, updated_at
        from policies
        order by created_at desc
    """
    conn = psycopg2.connect(database_url())
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql)
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def top_counter(rows: list[dict[str, Any]], key: str, limit: int = 20) -> list[dict[str, Any]]:
    counter = Counter(str(row.get(key) or "未填写") for row in rows)
    return [{"name": name, "count": count} for name, count in counter.most_common(limit)]


def build_report(rows: list[dict[str, Any]], sample_limit: int) -> dict[str, Any]:
    issue_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    duplicate_map: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in rows:
        for issue in quality_issues(row):
            issue_map[issue].append(row)
        title_key = normalize_title(row.get("title"))
        if title_key:
            duplicate_map[title_key].append(row)

    duplicate_groups = [
        group for group in duplicate_map.values()
        if len(group) > 1
    ]
    duplicate_groups.sort(key=len, reverse=True)

    issue_counts = {issue: len(items) for issue, items in sorted(issue_map.items(), key=lambda kv: kv[0])}
    severe_issues = {
        "missing_conditions",
        "missing_materials_required",
        "missing_interpretation",
        "possible_non_application_policy",
        "not_structured",
    }
    needs_structure = [
        row for row in rows
        if any(issue in severe_issues for issue in quality_issues(row))
    ]

    def brief(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": row.get("id"),
            "title": row.get("title"),
            "region": row.get("region"),
            "policy_type": row.get("policy_type"),
            "review_status": row.get("review_status"),
            "official_url": row.get("official_url"),
            "issues": quality_issues(row),
        }

    return {
        "summary": {
            "total": len(rows),
            "active": sum(1 for row in rows if row.get("status") == "active"),
            "structured": sum(1 for row in rows if row.get("review_status") == "structured"),
            "approved": sum(1 for row in rows if row.get("review_status") == "approved"),
            "need_review_or_structure": len(needs_structure),
            "duplicate_title_groups": len(duplicate_groups),
        },
        "distribution": {
            "region": top_counter(rows, "region"),
            "policy_type": top_counter(rows, "policy_type"),
            "support_domain": top_counter(rows, "support_domain"),
            "applicable_target": top_counter(rows, "applicable_target"),
            "review_status": top_counter(rows, "review_status"),
            "status": top_counter(rows, "status"),
        },
        "issue_counts": issue_counts,
        "samples": {
            issue: [brief(row) for row in items[:sample_limit]]
            for issue, items in sorted(issue_map.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        },
        "duplicates": [
            [brief(row) for row in group[:sample_limit]]
            for group in duplicate_groups[:sample_limit]
        ],
        "recommended_restructure_ids": [row["id"] for row in needs_structure[: max(sample_limit, 50)]],
    }


def write_csv(report: dict[str, Any], path: Path) -> None:
    rows: list[dict[str, Any]] = []
    for issue, samples in report["samples"].items():
        for row in samples:
            rows.append({**row, "issue_group": issue, "issues": ",".join(row.get("issues") or [])})
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=["issue_group", "id", "title", "region", "policy_type", "review_status", "official_url", "issues"])
        writer.writeheader()
        writer.writerows(rows)


def print_report(report: dict[str, Any]) -> None:
    summary = report["summary"]
    print("=== Policy Quality Audit ===")
    print(f"Total: {summary['total']}")
    print(f"Active: {summary['active']}")
    print(f"Structured: {summary['structured']} | Approved: {summary['approved']}")
    print(f"Need review/structure: {summary['need_review_or_structure']}")
    print(f"Duplicate title groups: {summary['duplicate_title_groups']}")
    print()
    print("Top issues:")
    for issue, count in sorted(report["issue_counts"].items(), key=lambda kv: kv[1], reverse=True):
        print(f"- {issue}: {count}")
    print()
    print("Region distribution:")
    for item in report["distribution"]["region"][:10]:
        print(f"- {item['name']}: {item['count']}")
    print()
    print("Recommended restructure IDs:")
    for policy_id in report["recommended_restructure_ids"][:20]:
        print(f"- {policy_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit policies table quality")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Write full JSON report")
    parser.add_argument("--csv", type=Path, help="Optional CSV of sampled issue rows")
    parser.add_argument("--sample-limit", type=int, default=10)
    parser.add_argument("--no-write", action="store_true", help="Only print summary")
    args = parser.parse_args()

    load_env()
    rows = fetch_policies()
    report = build_report(rows, sample_limit=args.sample_limit)
    print_report(report)

    if not args.no_write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8") as fp:
            json.dump(report, fp, ensure_ascii=False, indent=2, default=str)
        print(f"\n[done] wrote JSON report: {args.output}")
    if args.csv:
        write_csv(report, args.csv)
        print(f"[done] wrote CSV samples: {args.csv}")


if __name__ == "__main__":
    main()
