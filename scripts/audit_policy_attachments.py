"""Audit downloaded policy attachment file signatures.

This script checks cached files under data/policies/attachments and writes a
small JSON report. It does not call the database or modify downloaded files.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ATTACHMENTS_DIR = ROOT / "data" / "policies" / "attachments"
DEFAULT_OUTPUT = ROOT / "data" / "policies" / "attachment_quality_report.json"


def hex_prefix(data: bytes, length: int = 12) -> str:
    return " ".join(f"{byte:02X}" for byte in data[:length])


def starts_with(data: bytes, signature: bytes) -> bool:
    return data.startswith(signature)


def classify_file(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    ext = path.suffix.lower().lstrip(".")
    head_text = data[:512].decode("utf-8", errors="ignore").lower()
    base = {
        "file_name": path.name,
        "local_path": path.relative_to(ROOT).as_posix(),
        "size_bytes": len(data),
        "expected_extension": ext or None,
        "file_signature": hex_prefix(data),
        "format_valid": False,
        "actual_file_type": "unknown",
        "format_status": "unknown",
        "needs_conversion": False,
        "open_hint": "Unknown file signature. Review manually before form filling.",
    }

    if not data:
        return {
            **base,
            "format_status": "empty_file",
            "open_hint": "Empty file. Re-download the attachment or check the official URL.",
        }

    if "<!doctype html" in head_text or "<html" in head_text:
        return {
            **base,
            "actual_file_type": "html",
            "format_status": "html_response",
            "open_hint": "Downloaded content is HTML, not an attachment file.",
        }

    if starts_with(data, b"%PDF"):
        return {
            **base,
            "format_valid": True,
            "actual_file_type": "pdf",
            "format_status": "ok" if ext in {"", "pdf"} else "extension_mismatch",
            "open_hint": "PDF signature is valid.",
        }

    if starts_with(data, b"PK\x03\x04"):
        actual_type = ext if ext in {"docx", "xlsx", "ofd", "zip"} else "zip"
        return {
            **base,
            "format_valid": True,
            "actual_file_type": actual_type,
            "format_status": "ok" if ext in {"docx", "xlsx", "ofd", "zip"} else "extension_mismatch",
            "open_hint": f"{actual_type.upper()} signature is valid.",
        }

    if starts_with(data, bytes.fromhex("D0CF11E0")):
        actual_type = ext if ext in {"doc", "xls", "wps", "et"} else "legacy_office"
        return {
            **base,
            "format_valid": True,
            "actual_file_type": actual_type,
            "format_status": "legacy_office",
            "needs_conversion": True,
            "open_hint": "Legacy Office/OLE file. Convert to docx/xlsx before automated form filling.",
        }

    if starts_with(data, b"Rar!"):
        return {
            **base,
            "format_valid": True,
            "actual_file_type": "rar",
            "format_status": "ok" if ext in {"", "rar"} else "extension_mismatch",
            "open_hint": "RAR signature is valid.",
        }

    if ext == "ceb":
        return {
            **base,
            "format_valid": True,
            "actual_file_type": "ceb",
            "format_status": "special_format",
            "open_hint": "CEB is a special government document format. Use a dedicated reader or converter.",
        }

    return base


def build_report(attachments_dir: Path) -> dict[str, Any]:
    files = [path for path in attachments_dir.rglob("*") if path.is_file()]
    rows = [classify_file(path) for path in sorted(files)]
    status_counts = Counter(row["format_status"] for row in rows)
    type_counts = Counter(row["actual_file_type"] for row in rows)
    conversion_count = sum(1 for row in rows if row["needs_conversion"])
    invalid_count = sum(1 for row in rows if not row["format_valid"])

    return {
        "attachments_dir": attachments_dir.relative_to(ROOT).as_posix()
        if attachments_dir.is_relative_to(ROOT)
        else str(attachments_dir),
        "total": len(rows),
        "valid": len(rows) - invalid_count,
        "invalid": invalid_count,
        "needs_conversion": conversion_count,
        "status_counts": dict(status_counts),
        "type_counts": dict(type_counts),
        "items": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit cached policy attachments")
    parser.add_argument("--attachments-dir", default=str(DEFAULT_ATTACHMENTS_DIR))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    attachments_dir = Path(args.attachments_dir).resolve()
    output = Path(args.output).resolve()

    if not attachments_dir.exists():
        raise SystemExit(f"attachments directory not found: {attachments_dir}")

    report = build_report(attachments_dir)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        "[done] total={total} valid={valid} invalid={invalid} needs_conversion={needs_conversion}".format(
            **report
        )
    )
    print(f"[done] wrote {output}")


if __name__ == "__main__":
    main()
