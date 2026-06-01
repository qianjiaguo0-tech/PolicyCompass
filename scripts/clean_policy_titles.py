"""Clean dirty policy titles already stored in the database.

Run from project root:

    venv\\Scripts\\python.exe scripts\\clean_policy_titles.py --dry-run
    venv\\Scripts\\python.exe scripts\\clean_policy_titles.py

By default this only updates policy titles. Generic titles like "[索引号]" are
left untouched unless --fix-generic-title is provided, because guessing a title
from a bad source page can be lossy.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

from sqlalchemy import select  # noqa: E402

from app.core.database import async_session  # noqa: E402
from app.models.policy import Policy  # noqa: E402
from app.utils.policy_cleaning import clean_policy_text, clean_policy_title, is_generic_policy_title  # noqa: E402


async def run(
    dry_run: bool,
    limit: int | None = None,
    *,
    fix_generic_title: bool = False,
    clean_original: bool = False,
) -> None:
    changed = 0
    scanned = 0
    skipped_generic = 0
    async with async_session() as db:
        stmt = select(Policy).order_by(Policy.created_at.desc())
        if limit:
            stmt = stmt.limit(limit)
        rows = (await db.execute(stmt)).scalars().all()
        for policy in rows:
            scanned += 1
            generic_title = is_generic_policy_title(policy.title)
            if generic_title and not fix_generic_title:
                skipped_generic += 1
                continue
            new_title = clean_policy_title(policy.title, policy.original_text)
            new_original = clean_policy_text(policy.original_text) if clean_original else policy.original_text
            title_changed = new_title != (policy.title or "")
            original_changed = new_original != policy.original_text
            if not title_changed and not original_changed:
                continue
            changed += 1
            print(f"[clean] {policy.id} {policy.title!r} -> {new_title!r}")
            if not dry_run:
                policy.title = new_title
                policy.original_text = new_original
        if not dry_run:
            await db.commit()
    print({
        "scanned": scanned,
        "changed": changed,
        "skipped_generic": skipped_generic,
        "dry_run": dry_run,
        "clean_original": clean_original,
    })


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--fix-generic-title", action="store_true")
    parser.add_argument("--clean-original", action="store_true")
    args = parser.parse_args()
    asyncio.run(
        run(
            dry_run=args.dry_run,
            limit=args.limit,
            fix_generic_title=args.fix_generic_title,
            clean_original=args.clean_original,
        )
    )


if __name__ == "__main__":
    main()
