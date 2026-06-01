"""One-command readiness check for the PolicyCompass core flow.

Run from project root:

    venv\\Scripts\\python.exe scripts\\validate_project_flow.py
    venv\\Scripts\\python.exe scripts\\validate_project_flow.py --phone 13800000000
    venv\\Scripts\\python.exe scripts\\validate_project_flow.py --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

from app.core.database import async_session  # noqa: E402
from app.services.project_diagnostics import build_readiness_report, pick_diagnostic_user  # noqa: E402


STATUS_ICON = {
    "passed": "[OK]",
    "warning": "[WARN]",
    "blocked": "[BLOCK]",
}


async def run(*, user_id: str | None, phone: str | None) -> dict:
    async with async_session() as db:
        user = await pick_diagnostic_user(db, user_id=user_id, phone=phone)
        return await build_readiness_report(db, current_user=user)


def print_human(report: dict) -> None:
    summary = report.get("summary", {})
    user = report.get("user", {})
    entity = report.get("entity", {})
    print("\nPolicyCompass 端到端验收")
    print("=" * 72)
    print(f"状态: {report.get('overall_status')}  分数: {report.get('readiness_score')}%")
    print(
        f"通过 {summary.get('passed', 0)} / 警告 {summary.get('warnings', 0)} / 阻塞 {summary.get('blocked', 0)} / 总计 {summary.get('total', 0)}"
    )
    print(f"用户: {user.get('phone') or '-'} ({user.get('role') or '-'})")
    print(f"画像: {entity.get('name') or '-'} [{entity.get('type') or '-'}] 完整度 {entity.get('completeness') or 0}%")

    print("\n检查项")
    print("-" * 72)
    for item in report.get("checks", []):
        icon = STATUS_ICON.get(item.get("status"), "[?]")
        print(f"{icon} {item.get('label')}: {item.get('summary')}")
        for action in item.get("actions", []):
            print(f"     -> {action}")

    actions = report.get("next_actions") or []
    if actions:
        print("\n建议下一步")
        print("-" * 72)
        for idx, action in enumerate(actions, 1):
            print(f"{idx}. {action}")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the PolicyCompass core project flow.")
    parser.add_argument("--user-id", default=None, help="指定验收用户 ID")
    parser.add_argument("--phone", default=None, help="指定验收用户手机号")
    parser.add_argument("--json", action="store_true", help="输出 JSON，便于脚本集成")
    parser.add_argument("--fail-on-blocked", action="store_true", help="存在阻塞项时返回非 0 退出码")
    args = parser.parse_args()

    report = asyncio.run(run(user_id=args.user_id, phone=args.phone))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print_human(report)

    if args.fail_on_blocked and report.get("overall_status") == "blocked":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
