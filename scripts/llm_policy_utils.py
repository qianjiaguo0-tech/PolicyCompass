"""Shared helpers for policy LLM scripts."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI


ROOT = Path(__file__).resolve().parents[1]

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

LLM_DICT_FIELDS = {
    "classification",
    "support_details",
    "application_info",
    "conditions",
    "prerequisites",
    "materials_required",
}


def load_env() -> None:
    load_dotenv(ROOT / ".env")


def database_url() -> str:
    raw_url = os.getenv("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return raw_url.replace("postgresql+asyncpg://", "postgresql://")


def get_client(timeout: float) -> tuple[OpenAI, str]:
    api_key = os.getenv("QWEN_API_KEY", "")
    base_url = os.getenv("QWEN_BASE_URL", "https://api.deepseek.com")
    model = os.getenv("QWEN_MODEL", "deepseek-chat")
    if not api_key:
        raise RuntimeError("QWEN_API_KEY is not configured")
    return OpenAI(api_key=api_key, base_url=base_url, timeout=timeout), model


def compact_text(text: str, max_chars: int = 12000) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:max_chars]


def extract_json_object(value: str) -> dict[str, Any]:
    value = value.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?", "", value).strip()
        value = re.sub(r"```$", "", value).strip()
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", value, flags=re.S)
        if not match:
            raise
        return json.loads(match.group(0))


def normalize_date(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    return text


def merge_json(existing: Any, extracted: dict[str, Any]) -> dict[str, Any]:
    base = existing if isinstance(existing, dict) else {}
    return {**base, **extracted}


def coerce_policy_llm_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Make common LLM JSON variations compatible with strict Pydantic models."""
    coerced = dict(payload)
    for field in LLM_DICT_FIELDS:
        if coerced.get(field) is None:
            coerced[field] = {}

    if coerced.get("missing_fields") is None:
        coerced["missing_fields"] = []

    evidence = coerced.get("evidence")
    if evidence is None:
        coerced["evidence"] = {}
    elif isinstance(evidence, dict):
        coerced["evidence"] = {str(key): "" if value is None else str(value) for key, value in evidence.items()}

    return coerced
