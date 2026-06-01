"""Repair generic policy titles from crawler-preserved link text.

Run from project root:

    venv\\Scripts\\python.exe scripts\\repair_generic_policy_titles.py --dry-run
    venv\\Scripts\\python.exe scripts\\repair_generic_policy_titles.py

This script intentionally does not guess from body text. It only replaces
generic titles like "[索引号]" when classification.raw_link_text looks like a
real policy title captured by the crawler.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

from sqlalchemy import select  # noqa: E402

from app.core.database import async_session  # noqa: E402
from app.models.policy import Policy  # noqa: E402
from app.utils.policy_cleaning import clean_policy_title, is_generic_policy_title  # noqa: E402


TITLE_KEYWORDS = (
    "关于",
    "通知",
    "公告",
    "申报",
    "申请",
    "征集",
    "认定",
    "奖励",
    "补贴",
    "补助",
    "资助",
    "办法",
    "指南",
    "细则",
)

BAD_TITLES = {
    "文件下载",
    "附件下载",
    "相关下载",
    "下载",
    "正文",
    "内容",
    "详细内容",
    "通知公告",
    "政策文件",
}


def _normalize_title(value: object) -> str:
    title = re.sub(r"\s+", " ", str(value or "")).strip()
    return title.strip(" -_｜|,，;；。")


def _candidate_from_policy(policy: Policy) -> str:
    classification = policy.classification if isinstance(policy.classification, dict) else {}
    raw_link_text = _normalize_title(classification.get("raw_link_text"))
    if _looks_like_policy_title(raw_link_text):
        return clean_policy_title(raw_link_text, policy.original_text)
    return ""


def _looks_like_policy_title(title: str) -> bool:
    if not title:
        return False
    compact = re.sub(r"\s+", "", title)
    if compact in BAD_TITLES:
        return False
    if "索引号" in compact:
        return False
    if len(title) < 8 or len(title) > 255:
        return False
    return any(keyword in title for keyword in TITLE_KEYWORDS)


async def run(dry_run: bool, limit: int | None = None) -> None:
    scanned = 0
    repaired = 0
    skipped = 0

    async with async_session() as db:
        stmt = select(Policy).order_by(Policy.created_at.desc())
        if limit:
            stmt = stmt.limit(limit)
        rows = (await db.execute(stmt)).scalars().all()

        for policy in rows:
            if not is_generic_policy_title(policy.title):
                continue
            scanned += 1
            new_title = _candidate_from_policy(policy)
            if not _looks_like_policy_title(new_title):
                skipped += 1
                print(f"[skip] {policy.id} no reliable raw_link_text; url={policy.official_url or ''}")
                continue

            repaired += 1
            print(f"[repair] {policy.id} {policy.title!r} -> {new_title!r}")
            if policy.official_url:
                print(f"         {policy.official_url}")
            if not dry_run:
                policy.title = new_title

        if not dry_run:
            await db.commit()

    print({"scanned_generic": scanned, "repaired": repaired, "skipped": skipped, "dry_run": dry_run})


def main() -> None:
    parser = argparse.ArgumentParser(description="Repair generic '[索引号]' policy titles from crawler link text.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    asyncio.run(run(dry_run=args.dry_run, limit=args.limit))


if __name__ == "__main__":
    main()
