"""Convert legacy policy attachments into modern Office formats.

The script uses LibreOffice/soffice when available. By default it only converts
local files and writes a report. Pass --update-db to merge conversion results
back into policies.application_info.attachments.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from audit_policy_attachments import DEFAULT_ATTACHMENTS_DIR, ROOT, classify_file


DEFAULT_OUTPUT_DIR = ROOT / "data" / "policies" / "converted_attachments"
DEFAULT_REPORT = ROOT / "data" / "policies" / "attachment_conversion_report.json"
CONVERTIBLE_EXTENSIONS = {"doc": "docx", "wps": "docx", "xls": "xlsx", "et": "xlsx"}


def relative_path(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def find_soffice(explicit_path: str | None = None) -> str | None:
    if explicit_path:
        path = Path(explicit_path)
        return str(path) if path.exists() else None

    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found

    candidates = [
        Path("C:/Program Files/LibreOffice/program/soffice.exe"),
        Path("C:/Program Files (x86)/LibreOffice/program/soffice.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)

    return None


def target_extension(item: dict[str, Any]) -> str | None:
    ext = str(item.get("expected_extension") or "").lower()
    actual = str(item.get("actual_file_type") or "").lower()
    return CONVERTIBLE_EXTENSIONS.get(ext) or CONVERTIBLE_EXTENSIONS.get(actual)


def convert_one(path: Path, output_dir: Path, target_ext: str, soffice: str | None, dry_run: bool) -> dict[str, Any]:
    target_path = output_dir / f"{path.stem}.{target_ext}"
    base = {
        "source_path": relative_path(path),
        "target_path": relative_path(target_path),
        "target_extension": target_ext,
        "conversion_status": "pending",
        "conversion_error": None,
        "converted_size_bytes": None,
    }

    if target_path.exists() and target_path.stat().st_size > 0:
        return {
            **base,
            "conversion_status": "already_converted",
            "converted_size_bytes": target_path.stat().st_size,
        }

    if dry_run:
        return {**base, "conversion_status": "dry_run"}

    if not soffice:
        return {
            **base,
            "conversion_status": "skipped_no_converter",
            "conversion_error": "LibreOffice/soffice not found",
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    command = [
        soffice,
        "--headless",
        "--convert-to",
        target_ext,
        "--outdir",
        str(output_dir),
        str(path),
    ]

    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
        )
    except subprocess.TimeoutExpired:
        return {
            **base,
            "conversion_status": "failed",
            "conversion_error": "conversion timed out",
        }

    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "").strip()
        return {
            **base,
            "conversion_status": "failed",
            "conversion_error": message or f"soffice exited with {completed.returncode}",
        }

    if not target_path.exists() or target_path.stat().st_size <= 0:
        return {
            **base,
            "conversion_status": "failed",
            "conversion_error": "converted file was not created",
        }

    return {
        **base,
        "conversion_status": "converted",
        "converted_size_bytes": target_path.stat().st_size,
    }


def build_conversion_report(
    attachments_dir: Path,
    output_dir: Path,
    soffice: str | None,
    dry_run: bool,
) -> dict[str, Any]:
    files = [path for path in attachments_dir.rglob("*") if path.is_file()]
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for path in sorted(files):
        quality = classify_file(path)
        target_ext = target_extension(quality)
        if not quality.get("needs_conversion") or not target_ext:
            skipped.append(
                {
                    "source_path": quality["local_path"],
                    "format_status": quality["format_status"],
                    "actual_file_type": quality["actual_file_type"],
                    "reason": "not_convertible",
                }
            )
            continue

        result = convert_one(path, output_dir, target_ext, soffice, dry_run)
        candidates.append(
            {
                **quality,
                **result,
            }
        )

    converted_count = sum(1 for item in candidates if item["conversion_status"] in {"converted", "already_converted"})
    failed_count = sum(1 for item in candidates if item["conversion_status"] == "failed")
    skipped_no_converter = sum(1 for item in candidates if item["conversion_status"] == "skipped_no_converter")

    return {
        "attachments_dir": relative_path(attachments_dir),
        "output_dir": relative_path(output_dir),
        "converter": soffice,
        "dry_run": dry_run,
        "total_files": len(files),
        "convertible": len(candidates),
        "converted": converted_count,
        "failed": failed_count,
        "skipped_no_converter": skipped_no_converter,
        "items": candidates,
        "skipped": skipped,
    }


def update_jsonl(input_path: Path, report: dict[str, Any]) -> int:
    if not input_path.exists():
        raise FileNotFoundError(input_path)

    by_local_path = {item["source_path"]: item for item in report["items"]}
    updated = 0
    output_rows: list[str] = []

    for line in input_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        application_info = row.get("application_info") or {}
        attachments = application_info.get("attachments") or []
        changed = False

        for attachment in attachments:
            conversion = by_local_path.get(attachment.get("local_path"))
            if not conversion:
                continue
            attachment.update(
                {
                    "converted_path": conversion["target_path"],
                    "conversion_status": conversion["conversion_status"],
                    "conversion_target_extension": conversion["target_extension"],
                    "conversion_error": conversion["conversion_error"],
                    "converted_size_bytes": conversion["converted_size_bytes"],
                }
            )
            changed = True

        if changed:
            row["application_info"] = application_info
            updated += 1

        output_rows.append(json.dumps(row, ensure_ascii=False))

    input_path.write_text("\n".join(output_rows) + ("\n" if output_rows else ""), encoding="utf-8")
    return updated


def update_database(report: dict[str, Any]) -> int:
    import psycopg2
    import psycopg2.extras

    from llm_policy_utils import database_url, load_env

    by_local_path = {item["source_path"]: item for item in report["items"]}
    if not by_local_path:
        return 0

    load_env()
    conn = psycopg2.connect(database_url())
    updated = 0

    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id, application_info FROM policies WHERE application_info IS NOT NULL")
            rows = cur.fetchall()
            for row in rows:
                application_info = row["application_info"] or {}
                attachments = application_info.get("attachments") or []
                changed = False

                for attachment in attachments:
                    conversion = by_local_path.get(attachment.get("local_path"))
                    if not conversion:
                        continue
                    attachment.update(
                        {
                            "converted_path": conversion["target_path"],
                            "conversion_status": conversion["conversion_status"],
                            "conversion_target_extension": conversion["target_extension"],
                            "conversion_error": conversion["conversion_error"],
                            "converted_size_bytes": conversion["converted_size_bytes"],
                        }
                    )
                    changed = True

                if not changed:
                    continue

                cur.execute(
                    "UPDATE policies SET application_info = %s WHERE id = %s",
                    (psycopg2.extras.Json(application_info), row["id"]),
                )
                updated += 1

        conn.commit()
        return updated
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert legacy policy attachments")
    parser.add_argument("--attachments-dir", default=str(DEFAULT_ATTACHMENTS_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--soffice", help="Explicit LibreOffice/soffice executable path")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--update-jsonl", help="Patch a JSONL file containing application_info.attachments")
    parser.add_argument("--update-db", action="store_true", help="Patch policies.application_info.attachments in database")
    args = parser.parse_args()

    attachments_dir = Path(args.attachments_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    report_path = Path(args.report).resolve()

    if not attachments_dir.exists():
        raise SystemExit(f"attachments directory not found: {attachments_dir}")

    soffice = find_soffice(args.soffice)
    report = build_conversion_report(attachments_dir, output_dir, soffice, args.dry_run)

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    jsonl_updated = 0
    if args.update_jsonl:
        jsonl_updated = update_jsonl(Path(args.update_jsonl).resolve(), report)

    db_updated = 0
    if args.update_db:
        db_updated = update_database(report)

    print(
        "[done] convertible={convertible} converted={converted} failed={failed} skipped_no_converter={skipped_no_converter}".format(
            **report
        )
    )
    print(f"[done] wrote {report_path}")
    if args.update_jsonl:
        print(f"[done] updated jsonl rows={jsonl_updated}")
    if args.update_db:
        print(f"[done] updated db rows={db_updated}")


if __name__ == "__main__":
    main()
