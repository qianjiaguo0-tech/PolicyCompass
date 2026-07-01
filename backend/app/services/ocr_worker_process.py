"""Isolated OCR worker process.

This module is intentionally small: the web process starts it as a child
process so PaddleOCR native crashes or CPU stalls do not take down FastAPI.
"""

from __future__ import annotations

import argparse
import json
import os
import traceback

from app.services.material_parser import ocr_uploaded_material


def _write_json(path: str, payload: dict) -> None:
    temp_path = f"{path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(temp_path, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--filename", required=True)
    parser.add_argument("--file-path", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    try:
        with open(args.file_path, "rb") as f:
            content = f.read()
        parsed = ocr_uploaded_material(args.filename, content)
        _write_json(
            args.output,
            {
                "text": parsed.text,
                "material_type": parsed.material_type,
                "extracted_data": parsed.extracted_data,
            },
        )
        return 0
    except Exception as exc:
        _write_json(
            args.output,
            {
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            },
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
