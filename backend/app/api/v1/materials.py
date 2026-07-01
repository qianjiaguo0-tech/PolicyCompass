import asyncio
import json
import mimetypes
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.database import async_session, get_db
from app.core.security import get_current_user
from app.models.enterprise import Enterprise
from app.models.match_result import MatchResult
from app.models.material import Material
from app.models.policy import Policy
from app.models.user import User
from app.schemas.common import ResponseModel
from app.schemas.material import (
    MaterialBatchRouteItem,
    MaterialBatchRouteResponse,
    MaterialResponse,
    MaterialReviewStatusResponse,
    MaterialRouteCandidate,
    MaterialUploadResponse,
)
from app.services.material_parser import ParsedMaterial, parse_uploaded_material

router = APIRouter()
OCR_PROCESSING_TIMEOUT_SECONDS = int(os.getenv("POLICYCOMPASS_OCR_PROCESSING_TIMEOUT_SECONDS", "900"))
OCR_WORKER_TIMEOUT_SECONDS = int(os.getenv("POLICYCOMPASS_OCR_WORKER_TIMEOUT_SECONDS", str(OCR_PROCESSING_TIMEOUT_SECONDS)))
_OCR_SUBPROCESS_LOCK = asyncio.Lock()
OCR_FILE_EXTENSIONS = {"pdf", "jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"}
MATERIAL_ROUTE_TEMPLATE_KEYS = {
    "official_required": ["official_required", "officialRequired", "required_materials", "requiredMaterials"],
    "official_conditional": ["official_conditional", "officialConditional", "conditional_required_materials", "conditionalRequiredMaterials"],
    "official_optional": ["official_optional", "officialOptional", "conditional_materials", "optional_materials", "optionalMaterials"],
}
MATERIAL_ROUTE_AUTO_THRESHOLD = 0.42
MATERIAL_ROUTE_CONFIRM_THRESHOLD = 0.20
MATERIAL_ROUTE_AMBIGUOUS_MARGIN = 0.08
MATERIAL_ROUTE_KEYWORD_GROUPS = [
    ["营业执照", "统一社会信用代码", "法定代表人", "经营范围", "工商"],
    ["财务", "审计", "财报", "资产负债表", "利润表", "现金流量表", "纳税"],
    ["研发", "研发费用", "研发投入", "研发人员", "研发项目"],
    ["知识产权", "专利", "软著", "软件著作权", "商标", "著作权"],
    ["社保", "员工", "人员", "劳动合同", "参保"],
    ["中小企业", "自测", "声明函", "承诺书"],
    ["申请表", "申报表", "汇总表", "统计表"],
    ["高新技术", "专精特新", "小巨人"],
]


def _fallback_extract_text_schema(filename: str, text: str) -> tuple[dict | None, str | None]:
    extracted: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        delimiter = chr(0xFF1A) if chr(0xFF1A) in line else ":" if ":" in line else None
        if delimiter is None:
            continue
        key, value = line.split(delimiter, 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            extracted[key] = value

    joined = f"{filename}\n{text}"
    normalized_terms: list[str] = []
    concept_rules = {
        "智能网联汽车": ["智能网联", "自动驾驶", "L3", "车路云", "辅助驾驶"],
        "高速道路测试": ["高速", "高速公路测试", "开放道路测试", "道路测试"],
        "前置测试验证": ["封闭场地", "城市道路", "仿真模拟", "测试方案评审"],
        "数据安全合规": ["数据合规", "境内存储", "数据分类分级", "网络安全"],
        "驾驶员培训": ["驾驶员培训", "高速专项培训", "培训时长"],
    }
    for concept, terms in concept_rules.items():
        if any(term.lower() in joined.lower() for term in terms):
            normalized_terms.append(concept)

    metrics: dict[str, float] = {}
    for key, value in extracted.items():
        if "累计安全测试里程" in key:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["累计安全测试里程_公里"] = float(match.group(1))
        if "单车" in key and "里程" in key:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["单车最低安全测试里程_公里"] = float(match.group(1))
        if "培训" in key and "时长" in value:
            match = re.search(r"(\d+(?:\.\d+)?)", value)
            if match:
                metrics["驾驶员培训时长_小时"] = float(match.group(1))

    schema = {
        "raw_fields": extracted,
        "entity_name": extracted.get("企业名称"),
        "project_name": extracted.get("项目名称"),
        "industries": [x for x in ["智能网联汽车", "自动驾驶"] if x in joined],
        "technologies": [x for x in ["L3", "高速道路测试", "仿真模拟", "数据合规"] if x in joined],
        "achievements": [
            value
            for key, value in extracted.items()
            if any(term in key for term in ["成果", "测试", "里程", "评审"])
        ],
        "qualifications": [
            value for key, value in extracted.items() if any(term in key for term in ["资质", "评审", "培训"])
        ],
        "compliance": [
            value for key, value in extracted.items() if any(term in key for term in ["安全", "合规", "数据"])
        ],
        "metrics": metrics,
        "normalized_terms": normalized_terms,
        "source_summary": "；".join([f"{k}：{v}" for k, v in list(extracted.items())[:8]]),
        "extractor": "rule_fallback",
    }

    material_type = None
    if re.search(r"项目|成果|测试|里程|方案", joined):
        material_type = "项目成果资料"
    elif re.search(r"营业执照|统一社会信用代码", joined):
        material_type = "证照资料"
    elif re.search(r"审计|财务|营收|研发投入", joined):
        material_type = "财务资料"
    return schema if extracted or normalized_terms else None, material_type


async def _llm_extract_text_schema(filename: str, text: str, fallback_schema: dict | None) -> dict | None:
    if not settings.QWEN_API_KEY:
        return fallback_schema

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=8.0)
    prompt = f"""
请从企业上传资料中抽取政策匹配所需的统一 Schema。只输出严格 JSON，不要 Markdown。
字段：
- entity_name: 企业名称或 null
- project_name: 项目/成果名称或 null
- industries: 字符串数组，行业/赛道
- technologies: 字符串数组，技术关键词，使用通用表述
- achievements: 字符串数组，已完成成果/测试/里程/评审
- qualifications: 字符串数组，资质、认证、第三方评审、培训证明
- compliance: 字符串数组，网络安全、数据安全、合规措施
- metrics: 对象，数值指标，key 使用中文规范名，例如 累计安全测试里程_公里
- normalized_terms: 字符串数组，把不同说法归一成概念，例如 智能网联汽车、高速道路测试、前置测试验证
- source_summary: 80字以内中文摘要
- extractor: 固定为 llm

文件名：{filename}
资料正文：
{text[:6000]}
"""

    def _call() -> dict | None:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你是政策申报材料结构化抽取助手，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
        )
        raw = resp.choices[0].message.content or "{}"
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S)
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None

    try:
        parsed = await asyncio.to_thread(_call)
    except Exception:
        return fallback_schema
    if not parsed:
        return fallback_schema
    if fallback_schema and isinstance(fallback_schema.get("raw_fields"), dict):
        parsed["raw_fields"] = fallback_schema["raw_fields"]
    return parsed


async def _structure_parsed_material(filename: str, parsed) -> tuple[str | None, dict | None, str | None]:
    extracted_data = parsed.extracted_data
    material_type = parsed.material_type

    if not parsed.text:
        return None, extracted_data, material_type

    fallback_schema, fallback_material_type = _fallback_extract_text_schema(filename, parsed.text)
    structured_schema = await _llm_extract_text_schema(filename, parsed.text, fallback_schema)
    if structured_schema:
        extracted_data["structured_schema"] = structured_schema
        for key, value in structured_schema.items():
            extracted_data.setdefault(key, value)
    if not material_type:
        material_type = fallback_material_type
    return parsed.text, extracted_data, material_type


async def _extract_text_material(filename: str, content: bytes) -> tuple[str | None, dict | None, str | None]:
    parsed = parse_uploaded_material(filename or "unknown", content)
    return await _structure_parsed_material(filename, parsed)


def _needs_background_ocr(extracted_data: dict | None) -> bool:
    data = extracted_data if isinstance(extracted_data, dict) else {}
    if data.get("parse_status") != "needs_ocr":
        return False
    if data.get("ocr_status") not in {None, "pending", "processing", "failed", "empty", "missing_dependency"}:
        return False
    return str(data.get("file_extension") or "").lower() in OCR_FILE_EXTENSIONS


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_utc_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _prepare_ocr_processing_data(extracted_data: dict | None) -> dict:
    data = dict(extracted_data) if isinstance(extracted_data, dict) else {}
    data["parse_status"] = "needs_ocr"
    data["needs_ocr"] = True
    data["ocr_status"] = "processing"
    data["ocr_run_id"] = uuid4().hex
    data["ocr_started_at"] = _utc_now_iso()
    data.pop("ocr_finished_at", None)
    data["ocr_pages_processed"] = 0
    data["parse_message"] = "正在 OCR 识别，请稍候。"
    return data


def _is_current_ocr_run(material: Material, ocr_run_id: str | None) -> bool:
    if not ocr_run_id:
        return True
    data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    return data.get("ocr_run_id") == ocr_run_id


def _copy_material_binding_metadata(target: dict, source: dict) -> None:
    for key in (
        "policy_id",
        "material_template_id",
        "material_template_name",
        "material_template_category",
        "official_material",
    ):
        if source.get(key) is not None:
            target.setdefault(key, source.get(key))


def _route_json_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except TypeError:
        return str(value)


def _route_norm(value: object) -> str:
    text = _route_json_text(value).lower()
    return re.sub(r"[\s\W_]+", "", text, flags=re.UNICODE)


def _route_terms(value: object) -> list[str]:
    text = _route_json_text(value)
    terms: list[str] = []
    for part in re.split(r"[\s,，;；、/\\|()（）\[\]【】{}<>《》:：.。\"'“”‘’]+", text):
        part = part.strip()
        if len(part) >= 2:
            terms.append(part)
    compact = _route_norm(text)
    if 4 <= len(compact) <= 18:
        terms.append(compact)
    elif len(compact) > 18:
        for size in (4, 6, 8):
            for idx in range(0, min(len(compact) - size + 1, 32), max(1, size - 2)):
                terms.append(compact[idx:idx + size])
    deduped: list[str] = []
    seen: set[str] = set()
    for term in terms:
        key = _route_norm(term)
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        deduped.append(term)
    return deduped


def _iter_policy_material_templates(policy: Policy) -> list[dict]:
    materials_required = policy.materials_required if isinstance(policy.materials_required, dict) else {}
    templates: list[dict] = []
    for category, keys in MATERIAL_ROUTE_TEMPLATE_KEYS.items():
        row_count = 0
        for key in keys:
            rows = materials_required.get(key)
            if not isinstance(rows, list):
                continue
            for index, raw in enumerate(rows):
                item = raw if isinstance(raw, dict) else {"name": str(raw)}
                name = str(
                    item.get("name")
                    or item.get("title")
                    or item.get("requirement")
                    or item.get("description")
                    or item.get("source_text")
                    or ""
                ).strip()
                if not name:
                    continue
                template_id = str(item.get("id") or f"{category}-{row_count + index + 1}")
                templates.append({
                    "id": template_id,
                    "name": name,
                    "category": category,
                    "description": str(item.get("description") or ""),
                    "source_text": str(item.get("source_text") or item.get("source_quote") or item.get("evidence") or item.get("quote") or ""),
                    "source_file": str(item.get("source_file") or item.get("attachment_title") or item.get("attachment") or item.get("file_name") or ""),
                })
            row_count += len(rows)
    return templates


def _material_route_haystack(
    filename: str,
    ocr_content: str | None,
    extracted_data: dict | None,
    material_type: str | None,
) -> str:
    data = extracted_data if isinstance(extracted_data, dict) else {}
    parts = [
        filename,
        material_type or "",
        ocr_content or "",
        data.get("source_summary"),
        data.get("entity_name"),
        data.get("project_name"),
        data.get("material_type"),
        data.get("raw_fields"),
        data.get("structured_schema"),
        data.get("evidence_blocks"),
    ]
    return "\n".join(_route_json_text(part) for part in parts if part)


def _score_material_template(template: dict, haystack: str, filename: str) -> tuple[float, str]:
    target_text = "\n".join([
        str(template.get("name") or ""),
        str(template.get("description") or ""),
        str(template.get("source_text") or ""),
        str(template.get("source_file") or ""),
    ])
    target_norm = _route_norm(target_text)
    hay_norm = _route_norm(haystack)
    file_norm = _route_norm(filename)
    score = 0.0
    reasons: list[str] = []

    name_norm = _route_norm(template.get("name"))
    if name_norm and name_norm in hay_norm:
        score += 0.58
        reasons.append("材料名称直接命中")
    elif name_norm and name_norm in file_norm:
        score += 0.50
        reasons.append("文件名命中材料名称")

    name_hits = 0
    for term in _route_terms(template.get("name"))[:18]:
        term_norm = _route_norm(term)
        if term_norm and term_norm in hay_norm:
            name_hits += 1
    if name_hits:
        score += min(0.30, 0.08 * name_hits)
        reasons.append(f"名称关键词命中 {name_hits} 个")

    source_hits = 0
    for term in _route_terms(f"{template.get('description') or ''}\n{template.get('source_text') or ''}")[:24]:
        term_norm = _route_norm(term)
        if term_norm and term_norm in hay_norm:
            source_hits += 1
    if source_hits:
        score += min(0.14, 0.035 * source_hits)
        reasons.append(f"来源/说明关键词命中 {source_hits} 个")

    for group in MATERIAL_ROUTE_KEYWORD_GROUPS:
        group_target_hit = any(_route_norm(word) in target_norm for word in group)
        group_material_hits = [word for word in group if _route_norm(word) in hay_norm or _route_norm(word) in file_norm]
        if group_target_hit and group_material_hits:
            score += min(0.34, 0.16 + 0.04 * len(group_material_hits))
            reasons.append(f"类型词命中：{group_material_hits[0]}")

    score = max(0.0, min(score, 0.99))
    return score, "；".join(reasons[:3]) or "未找到明确材料类型特征"


def _classify_material_route(
    policy: Policy,
    filename: str,
    ocr_content: str | None,
    extracted_data: dict | None,
    material_type: str | None,
) -> tuple[str, dict | None, list[MaterialRouteCandidate], str]:
    templates = _iter_policy_material_templates(policy)
    if not templates:
        return "unmatched", None, [], "当前政策没有可自动绑定的官方材料清单"

    haystack = _material_route_haystack(filename, ocr_content, extracted_data, material_type)
    scored: list[tuple[float, str, dict]] = []
    for template in templates:
        score, reason = _score_material_template(template, haystack, filename)
        if score > 0:
            scored.append((score, reason, template))
    scored.sort(key=lambda item: item[0], reverse=True)
    candidates = [
        MaterialRouteCandidate(
            material_template_id=template["id"],
            material_template_name=template["name"],
            material_template_category=template.get("category"),
            confidence=round(score, 3),
            reason=reason,
        )
        for score, reason, template in scored[:3]
    ]
    if not scored:
        return "unmatched", None, [], "未从文件名或解析文本中识别出对应材料项"

    best_score, best_reason, best_template = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0.0
    if best_score >= MATERIAL_ROUTE_AUTO_THRESHOLD and (
        best_score >= 0.70 or best_score - second_score >= MATERIAL_ROUTE_AMBIGUOUS_MARGIN
    ):
        return "matched", best_template, candidates, best_reason
    if best_score >= MATERIAL_ROUTE_CONFIRM_THRESHOLD:
        return "needs_confirm", best_template, candidates, best_reason
    return "unmatched", None, candidates, best_reason


def _apply_material_template_binding(
    extracted_data: dict | None,
    *,
    policy_id: str,
    template: dict,
) -> dict:
    data = extracted_data if isinstance(extracted_data, dict) else {}
    data["policy_id"] = policy_id
    data["material_template_id"] = template.get("id")
    data["material_template_name"] = template.get("name")
    data["material_template_category"] = template.get("category")
    data["official_material"] = {
        "id": template.get("id"),
        "name": template.get("name"),
        "category": template.get("category"),
    }
    return data


def _project_root() -> str:
    backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    return os.path.abspath(os.path.join(backend_dir, ".."))


def _backend_dir() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def _ocr_python_executable() -> str:
    if os.name == "nt":
        candidate = os.path.join(_project_root(), "venv", "Scripts", "python.exe")
    else:
        candidate = os.path.join(_project_root(), "venv", "bin", "python")
    return candidate if os.path.isfile(candidate) else sys.executable


def _ocr_cache_dir() -> str:
    cache_dir = os.path.join(_backend_dir(), ".ocr_cache")
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


def _material_file_extension(material: Material) -> str:
    name = material.file_name or material.file_path or ""
    return os.path.splitext(name)[1].lower().lstrip(".")


async def _reparse_non_ocr_material(material: Material) -> tuple[str | None, dict | None, str | None]:
    target_path = _resolve_material_file_path(material)
    with open(target_path, "rb") as f:
        content = f.read()
    return await _extract_text_material(material.file_name or os.path.basename(target_path), content)


def _mark_ocr_failed(material: Material, reason: str, *, should_review: bool) -> None:
    data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    data["parse_status"] = "needs_ocr"
    data["needs_ocr"] = True
    data["ocr_status"] = "failed"
    data["ocr_finished_at"] = _utc_now_iso()
    data["parse_message"] = reason
    material.extracted_data = data
    flag_modified(material, "extracted_data")

    if should_review:
        material.review_status = "failed"
        material.review_detail = {
            "status": "failed",
            "reason": reason,
            "parse_status": data.get("parse_status"),
            "parse_message": reason,
            "ocr_status": "failed",
            "ocr_engine": data.get("ocr_engine") or "paddleocr",
            "ocr_started_at": data.get("ocr_started_at"),
            "ocr_finished_at": data.get("ocr_finished_at"),
            "ocr_pages_processed": data.get("ocr_pages_processed"),
        }
    else:
        material.review_status = None
        material.review_detail = None


def _is_stale_ocr_processing(material: Material) -> bool:
    if material.review_status != "ocr_processing":
        return False
    data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    started_at = _parse_utc_datetime(data.get("ocr_started_at"))
    if not started_at:
        return False
    return datetime.now(timezone.utc) - started_at > timedelta(seconds=OCR_PROCESSING_TIMEOUT_SECONDS)


def _mark_stale_ocr_failed(material: Material) -> None:
    data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    data["parse_status"] = "needs_ocr"
    data["needs_ocr"] = True
    data["ocr_status"] = "failed"
    data["ocr_finished_at"] = _utc_now_iso()
    data["parse_message"] = "后台 OCR 任务超时或被服务重载中断，请点击重新核验。"
    material.extracted_data = data
    flag_modified(material, "extracted_data")
    material.review_status = "failed"
    material.review_detail = {
        "status": "failed",
        "reason": "后台 OCR 任务超时或被服务重载中断，请点击重新核验。",
        "parse_status": data.get("parse_status"),
        "parse_message": data.get("parse_message"),
        "ocr_status": "failed",
        "ocr_engine": data.get("ocr_engine") or "paddleocr",
        "ocr_pages_processed": data.get("ocr_pages_processed"),
        "ocr_started_at": data.get("ocr_started_at"),
        "ocr_finished_at": data.get("ocr_finished_at"),
    }


def _resolve_material_file_path(material: Material) -> str:
    upload_root = os.path.abspath(settings.UPLOAD_DIR)
    target_path = os.path.abspath(material.file_path)
    try:
        if os.path.commonpath([upload_root, target_path]) != upload_root:
            raise HTTPException(status_code=403, detail="文件路径不在允许访问范围内")
    except ValueError:
        raise HTTPException(status_code=403, detail="文件路径不在允许访问范围内")
    if not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="上传文件不存在或已被移动")
    return target_path


def _read_log_tail(path: str, limit: int = 3000) -> str:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return ""
    if len(data) > limit:
        data = data[-limit:]
    return data.decode("utf-8", errors="ignore").strip()


async def _run_ocr_worker_process(filename: str, file_path: str) -> ParsedMaterial:
    backend_dir = _backend_dir()
    with tempfile.TemporaryDirectory(prefix="policycompass_ocr_") as temp_dir:
        result_path = os.path.join(temp_dir, "result.json")
        log_path = os.path.join(temp_dir, "ocr_worker.log")
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PYTHONPATH"] = backend_dir
        env["FLAGS_use_mkldnn"] = "0"
        env["FLAGS_use_onednn"] = "0"
        env["FLAGS_enable_pir_api"] = "0"
        env["FLAGS_enable_pir_in_executor"] = "0"
        env["FLAGS_use_pir_api"] = "0"
        env["FLAGS_use_pir"] = "0"
        env["PADDLE_PDX_CACHE_HOME"] = _ocr_cache_dir()
        env["PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT"] = "False"
        env["PADDLE_PDX_USE_PIR_TRT"] = "False"
        env.setdefault("PADDLE_PDX_MODEL_SOURCE", "bos")
        env.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

        with open(log_path, "wb") as log:
            process = await asyncio.create_subprocess_exec(
                _ocr_python_executable(),
                "-m",
                "app.services.ocr_worker_process",
                "--filename",
                filename or "unknown",
                "--file-path",
                file_path,
                "--output",
                result_path,
                cwd=backend_dir,
                env=env,
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                await asyncio.wait_for(process.wait(), timeout=OCR_WORKER_TIMEOUT_SECONDS)
            except asyncio.TimeoutError as exc:
                process.kill()
                await process.wait()
                log_tail = _read_log_tail(log_path)
                detail = f"；日志：{log_tail}" if log_tail else ""
                raise TimeoutError(f"OCR 子进程超过 {OCR_WORKER_TIMEOUT_SECONDS} 秒未完成{detail}") from exc

        try:
            with open(result_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
        except OSError as exc:
            log_tail = _read_log_tail(log_path)
            detail = f"；日志：{log_tail}" if log_tail else ""
            raise RuntimeError(f"OCR 子进程没有返回结果{detail}") from exc

        if process.returncode != 0 or payload.get("error"):
            log_tail = _read_log_tail(log_path)
            message = payload.get("error") or f"退出码 {process.returncode}"
            detail = f"；日志：{log_tail}" if log_tail else ""
            raise RuntimeError(f"OCR 子进程失败：{message}{detail}")

        extracted_data = payload.get("extracted_data") if isinstance(payload.get("extracted_data"), dict) else {}
        return ParsedMaterial(
            text=payload.get("text") if isinstance(payload.get("text"), str) else None,
            material_type=payload.get("material_type") if isinstance(payload.get("material_type"), str) else None,
            extracted_data=extracted_data,
        )


def _preview_text(text: str | None, limit: int = 12000) -> str | None:
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n... 已截断预览，全文共 {len(text)} 字符。"


def _preview_extracted_data(data: dict | None) -> dict | None:
    if not isinstance(data, dict):
        return data
    preview = dict(data)
    blocks = preview.get("evidence_blocks")
    if isinstance(blocks, list) and len(blocks) > 20:
        preview["evidence_blocks"] = blocks[:20]
        preview["evidence_blocks_truncated"] = len(blocks) - 20
    text_preview = preview.get("text_preview")
    if isinstance(text_preview, str):
        preview["text_preview"] = _preview_text(text_preview, 1000)
    return preview


def _ocr_processing_review(
    *,
    policy_id: str,
    requirement_text: str,
    condition_index: int | None,
    material_id: str,
    material_name: str,
    extracted_data: dict | None,
) -> dict:
    data = extracted_data if isinstance(extracted_data, dict) else {}
    return {
        "policy_id": policy_id or None,
        "condition_index": condition_index,
        "requirement_text": requirement_text,
        "material_id": material_id,
        "material_name": material_name,
        "status": "processing",
        "confidence": 0.0,
        "evidence": [],
        "missing": [],
        "reason": "材料已上传，正在后台进行 OCR 识别，完成后会自动进入材料核验。",
        "structured_facts": {},
        "reviewer": "material_parser",
        "parse_status": "needs_ocr",
        "parse_message": data.get("parse_message") or "该材料需要 OCR 后才能自动核验。",
        "ocr_status": "processing",
        "ocr_engine": data.get("ocr_engine") or "paddleocr",
        "ocr_pages_processed": data.get("ocr_pages_processed"),
        "ocr_started_at": data.get("ocr_started_at"),
        "pdf_parse_quality": data.get("pdf_parse_quality"),
        "pdf_text_length": data.get("pdf_text_length"),
        "pdf_page_count": data.get("pdf_page_count"),
    }


def _review_blocked_by_parse(
    *,
    policy_id: str,
    requirement_text: str,
    condition_index: int | None,
    material_id: str,
    material_name: str,
    extracted_data: dict | None,
) -> dict | None:
    data = extracted_data if isinstance(extracted_data, dict) else {}
    parse_status = data.get("parse_status")
    if parse_status in {None, "parsed"}:
        return None

    parse_message = str(data.get("parse_message") or "材料暂时无法自动解析。")
    missing = ["需要先完成材料文本解析"]
    if parse_status == "needs_ocr":
        if data.get("file_extension") == "pdf":
            missing = ["该 PDF 未提取到有效文字，需要先 OCR 识别后才能自动核验"]
        else:
            missing = ["该材料是图片或扫描件，需要 OCR 识别后才能自动核验"]
    elif parse_status == "needs_conversion":
        missing = ["老版 Office 文件需要先转换为 docx/xlsx 后才能自动核验"]
    elif parse_status == "unsupported":
        missing = ["当前文件格式暂不支持自动解析"]

    return {
        "policy_id": policy_id or None,
        "condition_index": condition_index,
        "requirement_text": requirement_text,
        "material_id": material_id,
        "material_name": material_name,
        "status": "failed",
        "confidence": 0.0,
        "evidence": [],
        "missing": missing,
        "reason": parse_message,
        "structured_facts": {},
        "reviewer": "material_parser",
        "parse_status": parse_status,
        "parse_message": parse_message,
        "ocr_status": data.get("ocr_status"),
        "ocr_engine": data.get("ocr_engine"),
        "ocr_pages_processed": data.get("ocr_pages_processed"),
        "pdf_parse_quality": data.get("pdf_parse_quality"),
        "pdf_text_length": data.get("pdf_text_length"),
        "pdf_page_count": data.get("pdf_page_count"),
    }


def _clean_json(raw: str) -> dict | None:
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _same_review_target(item: dict, review: dict, policy_id: str | None = None) -> bool:
    if policy_id and item.get("policy_id") != policy_id:
        return False
    item_index = item.get("condition_index")
    review_index = review.get("condition_index")
    if item_index is not None or review_index is not None:
        return item_index == review_index
    return str(item.get("requirement_text") or "").strip() == str(review.get("requirement_text") or "").strip()


def _profile_dict(value) -> dict:
    return dict(value) if isinstance(value, dict) else {}


def _append_deduped(items: list, record: dict, keys: list[str]) -> list:
    existing = []
    for item in items:
        if isinstance(item, dict):
            same = all(str(item.get(key) or "") == str(record.get(key) or "") for key in keys)
            if same:
                continue
        existing.append(item)
    existing.append(record)
    return existing


def _lookup_fact(*sources: dict, keys: list[str]) -> str | None:
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if value not in (None, ""):
                return str(value).strip()
        raw_fields = source.get("raw_fields")
        if isinstance(raw_fields, dict):
            for key in keys:
                value = raw_fields.get(key)
                if value not in (None, ""):
                    return str(value).strip()
    return None


def _regex_fact(text: str, patterns: list[str]) -> str | None:
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1).strip()
    return None


def _review_text_blob(material: Material, review: dict) -> str:
    return "\n".join(
        [
            material.file_name or "",
            material.ocr_content or "",
            json.dumps(material.extracted_data, ensure_ascii=False) if isinstance(material.extracted_data, dict) else "",
            json.dumps(review, ensure_ascii=False),
        ]
    )


async def _absorb_passed_review_into_enterprise(
    *,
    db: AsyncSession,
    material: Material,
    review: dict,
    current_user: User,
    entity_id: str,
    policy_id: str,
) -> None:
    enterprise = (
        await db.execute(
            select(Enterprise).where(Enterprise.id == entity_id, Enterprise.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not enterprise:
        return

    requirement = str(review.get("requirement_text") or "")
    extracted_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    structured_facts = review.get("structured_facts") if isinstance(review.get("structured_facts"), dict) else {}
    text_blob = _review_text_blob(material, review)

    basic_info = _profile_dict(enterprise.basic_info)
    operation_data = _profile_dict(enterprise.operation_data)
    certifications = _profile_dict(enterprise.certifications)
    general_compliance = _profile_dict(enterprise.general_compliance)
    policy_history = _profile_dict(enterprise.policy_history)

    record = {
        "policy_id": policy_id,
        "requirement_text": requirement,
        "material_id": material.id,
        "material_name": material.file_name,
        "reviewed_at": datetime.utcnow().isoformat(),
        "evidence": [str(item) for item in review.get("evidence", [])][:5],
        "reason": str(review.get("reason") or ""),
    }
    history_reviews = policy_history.get("qualification_reviews")
    if not isinstance(history_reviews, list):
        history_reviews = []
    policy_history["qualification_reviews"] = _append_deduped(
        history_reviews,
        record,
        ["policy_id", "requirement_text", "material_id"],
    )

    if "营业执照" in text_blob or ("登记注册" in requirement and "独立法人" in requirement):
        company_name = _lookup_fact(
            structured_facts,
            extracted_data,
            keys=["企业名称", "公司名称", "名称", "company_name", "entity_name"],
        ) or _regex_fact(material.ocr_content or "", [r"名\s*称\s*[:：]?\s*([^\n\r]+)"])
        credit_code = _lookup_fact(
            structured_facts,
            extracted_data,
            keys=["统一社会信用代码", "社会信用代码", "credit_code", "registration_code"],
        ) or _regex_fact(material.ocr_content or "", [r"统一社会信用代码\s*[:：]?\s*([0-9A-Z]{15,20})"])
        address = _lookup_fact(
            structured_facts,
            extracted_data,
            keys=["住所", "注册地址", "地址", "address", "registered_address"],
        ) or _regex_fact(material.ocr_content or "", [r"住\s*所\s*[:：]?\s*([^\n\r]+)", r"注册地址\s*[:：]?\s*([^\n\r]+)"])
        established_at = _lookup_fact(
            structured_facts,
            extracted_data,
            keys=["成立日期", "注册日期", "established_at", "establishment_date"],
        ) or _regex_fact(material.ocr_content or "", [r"成立日期\s*[:：]?\s*([^\n\r]+)"])
        legal_representative = _lookup_fact(
            structured_facts,
            extracted_data,
            keys=["法定代表人", "法人", "legal_representative"],
        ) or _regex_fact(material.ocr_content or "", [r"法定代表人\s*[:：]?\s*([^\n\r]+)"])

        basic_info["营业执照已核验"] = True
        basic_info["营业执照文件"] = material.file_name
        basic_info["营业执照核验时间"] = record["reviewed_at"]
        if company_name:
            basic_info["企业名称"] = company_name
            if not enterprise.name or enterprise.name.lower().startswith("xx"):
                enterprise.name = company_name
        if credit_code:
            basic_info["统一社会信用代码"] = credit_code
            if not enterprise.credit_code:
                enterprise.credit_code = credit_code
        if address:
            basic_info["住所"] = address
            basic_info.setdefault("注册地址", address)
        if established_at:
            basic_info["成立日期"] = established_at
        if legal_representative:
            basic_info["法定代表人"] = legal_representative

    if "中小企业" in requirement or "划型" in requirement:
        operation_data["中小企业划型已核验"] = True
        operation_data["中小企业划型佐证"] = material.file_name
        operation_data["中小企业划型核验说明"] = str(review.get("reason") or "")

    if "经营异常" in requirement or "严重失信" in requirement:
        general_compliance["信用状态已核验"] = True
        general_compliance["信用状态佐证"] = material.file_name
        general_compliance["信用状态核验说明"] = str(review.get("reason") or "")

    is_compliance_commitment = any(
        term in text_blob
        for term in ["合规经营承诺", "真实性声明", "申报材料真实性", "承诺书", "信用承诺"]
    )
    if (
        "禁止" in requirement
        or "限制" in requirement
        or "淘汰" in requirement
        or "近三年" in requirement
        or "重大安全" in requirement
        or "偷漏税" in requirement
        or "违法违规" in requirement
        or is_compliance_commitment
    ):
        general_compliance["合规经营已核验"] = True
        general_compliance["合规经营佐证"] = material.file_name
        general_compliance["合规经营核验说明"] = str(review.get("reason") or "")
        if is_compliance_commitment:
            general_compliance["合规经营承诺已核验"] = True
            general_compliance["合规经营承诺文件"] = material.file_name

    if "认定标准" in requirement or "专精特新" in text_blob or "资质" in requirement or "荣誉" in requirement:
        cert_records = certifications.get("资格核验佐证")
        if not isinstance(cert_records, list):
            cert_records = []
        certifications["资格核验佐证"] = _append_deduped(
            cert_records,
            {
                "name": material.file_name,
                "policy_id": policy_id,
                "requirement_text": requirement,
                "verified_at": record["reviewed_at"],
                "reason": str(review.get("reason") or ""),
            },
            ["policy_id", "requirement_text", "name"],
        )

        achievement_records = policy_history.get("verified_achievements")
        if not isinstance(achievement_records, list):
            achievement_records = []
        policy_history["verified_achievements"] = _append_deduped(
            achievement_records,
            record,
            ["policy_id", "requirement_text", "material_id"],
        )

    enterprise.basic_info = basic_info
    enterprise.operation_data = operation_data
    enterprise.certifications = certifications
    enterprise.general_compliance = general_compliance
    enterprise.policy_history = policy_history
    flag_modified(enterprise, "basic_info")
    flag_modified(enterprise, "operation_data")
    flag_modified(enterprise, "certifications")
    flag_modified(enterprise, "general_compliance")
    flag_modified(enterprise, "policy_history")


async def _llm_review_requirement_evidence(
    *,
    policy: Policy | None,
    material: Material,
    requirement_text: str,
    condition_index: int | None,
) -> dict:
    base_review = {
        "policy_id": policy.id if policy else None,
        "condition_index": condition_index,
        "requirement_text": requirement_text,
        "material_id": material.id,
        "material_name": material.file_name,
        "status": "failed",
        "confidence": 0.0,
        "evidence": [],
        "missing": [],
        "reason": "",
        "structured_facts": {},
        "reviewer": "llm",
    }
    if not settings.QWEN_API_KEY:
        return {
            **base_review,
            "missing": ["未配置大模型 API Key，无法完成材料核验"],
            "reason": "系统未配置大模型，材料已上传但无法判断是否满足该条要求。",
        }

    material_text = material.ocr_content or ""
    extracted_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    policy_payload = {
        "title": policy.title if policy else "",
        "conditions": policy.conditions if policy else {},
        "materials_required": policy.materials_required if policy else {},
        "original_text": (policy.original_text or "")[:3000] if policy else "",
    }
    prompt = f"""
你是政策申报材料核验专家。请判断“上传材料”是否能佐证“政策要求”。
只输出严格 JSON，不要 Markdown，不要解释性前后缀。

输出字段：
- status: "passed" 或 "failed"
- confidence: 0 到 1 的数字
- evidence: 字符串数组，列出材料中能直接支持要求的证据
- missing: 字符串数组，列出缺失或不满足的点
- reason: 120 字以内中文结论
- structured_facts: 对象，抽取本要求相关的关键结构化事实，例如里程、时间、主体、第三方评审、制度名称等

判断规则：
1. 必须从上传材料中找到明确证据，不能因为标题相似就通过。
2. 如果只有部分满足，status 必须为 failed，并在 missing 中说明缺什么。
3. 数值门槛必须核验数值是否达到。
4. 不确定时宁可 failed。

政策信息：
{json.dumps(policy_payload, ensure_ascii=False)}

需要佐证的政策要求：
{requirement_text}

上传材料文件名：
{material.file_name}

上传材料结构化信息：
{json.dumps(extracted_data, ensure_ascii=False)}

上传材料正文：
{material_text[:6000]}
"""

    client = OpenAI(api_key=settings.QWEN_API_KEY, base_url=settings.QWEN_BASE_URL, timeout=90.0, max_retries=1)

    def _call() -> dict | None:
        resp = client.chat.completions.create(
            model=settings.QWEN_MODEL,
            messages=[
                {"role": "system", "content": "你只输出 JSON。你会严格按政策要求核验材料证据。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        return _clean_json(resp.choices[0].message.content or "{}")

    last_exc: Exception | None = None
    parsed = None
    for _attempt in range(2):
        try:
            parsed = await asyncio.to_thread(_call)
            break
        except Exception as exc:
            last_exc = exc
            await asyncio.sleep(1)
    if last_exc and not parsed:
        return {
            **base_review,
            "error_type": "llm_timeout" if "timed out" in str(last_exc).lower() or "timeout" in str(last_exc).lower() else "llm_error",
            "missing": ["大模型核验调用失败"],
            "reason": f"材料未入库，大模型核验失败：{last_exc}",
        }

    if not parsed:
        return {
            **base_review,
            "error_type": "llm_invalid_json",
            "missing": ["大模型返回结果无法解析"],
            "reason": "材料未入库，大模型核验结果不是有效 JSON。",
        }

    status = "passed" if parsed.get("status") == "passed" else "failed"
    evidence = parsed.get("evidence") if isinstance(parsed.get("evidence"), list) else []
    missing = parsed.get("missing") if isinstance(parsed.get("missing"), list) else []
    structured_facts = parsed.get("structured_facts") if isinstance(parsed.get("structured_facts"), dict) else {}
    try:
        confidence = float(parsed.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        **base_review,
        "status": status,
        "confidence": max(0.0, min(1.0, confidence)),
        "evidence": [str(item) for item in evidence],
        "missing": [str(item) for item in missing],
        "reason": str(parsed.get("reason") or ("核验通过" if status == "passed" else "材料不足，未通过核验")),
        "structured_facts": structured_facts,
    }


async def _persist_requirement_review(
    *,
    db: AsyncSession,
    material: Material,
    review: dict,
    current_user: User,
    entity_id: str,
    entity_type: str,
    policy_id: str,
) -> None:
    extracted_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
    reviews = extracted_data.get("evidence_reviews")
    if not isinstance(reviews, list):
        reviews = []
    reviews = [
        item
        for item in reviews
        if not (
            isinstance(item, dict)
            and _same_review_target(item, review, policy_id)
        )
    ]
    reviews.append(review)
    extracted_data["evidence_reviews"] = reviews
    extracted_data["evidence_review_latest"] = review
    material.extracted_data = extracted_data
    flag_modified(material, "extracted_data")

    match_query = select(MatchResult).where(
        MatchResult.user_id == current_user.id,
        MatchResult.policy_id == policy_id,
        MatchResult.entity_type == entity_type,
    )
    if entity_id:
        match_query = match_query.where(MatchResult.entity_id == entity_id)
    match = (await db.execute(match_query.limit(1))).scalar_one_or_none()
    if not match:
        match = MatchResult(
            id=uuid4().hex,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            match_score=80.0,
            match_status="gap",
            estimated_amount=None,
            gap_list={
                "summary": "已上传并通过一项申报佐证材料核验",
                "reasons": ["材料核验通过，已沉淀为当前政策的佐证记录"],
                "gaps": [],
                "evidence": [],
            },
        )
        db.add(match)

    gap_list = match.gap_list if isinstance(match.gap_list, dict) else {}
    match_reviews = gap_list.get("evidence_reviews")
    if not isinstance(match_reviews, list):
        match_reviews = []
    match_reviews = [
        item
        for item in match_reviews
        if not (
            isinstance(item, dict)
            and _same_review_target(item, review)
        )
    ]
    match_reviews.append(review)
    gap_list["evidence_reviews"] = match_reviews
    gap_list["latest_evidence_review"] = review
    if review.get("status") == "passed":
        gap_list.setdefault("evidence", [])
        if isinstance(gap_list["evidence"], list):
            gap_list["evidence"].extend([str(item) for item in review.get("evidence", [])])
        gaps = gap_list.get("gaps")
        if isinstance(gaps, list) and review.get("requirement_text"):
            req = str(review.get("requirement_text"))
            gap_list["gaps"] = [
                gap
                for gap in gaps
                if not (
                    isinstance(gap, dict)
                    and req
                    and req in str(gap.get("required_value") or gap.get("gap_desc") or gap.get("dimension") or "")
                )
            ]
        if entity_type == "enterprise" and entity_id:
            await _absorb_passed_review_into_enterprise(
                db=db,
                material=material,
                review=review,
                current_user=current_user,
                entity_id=entity_id,
                policy_id=policy_id,
            )
    match.gap_list = gap_list
    flag_modified(match, "gap_list")


@router.get("", response_model=ResponseModel[list[MaterialResponse]])
async def list_materials(
    entity_id: str | None = None,
    category: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(Material).where(Material.user_id == current_user.id)
    if entity_id:
        query = query.where(Material.entity_id == entity_id)
    if category:
        query = query.where(Material.category == category)
    result = await db.execute(query.order_by(Material.created_at.desc()))
    items = [MaterialResponse.model_validate(m) for m in result.scalars().all()]
    return ResponseModel(data=items)


async def _background_review_material(
    material_id: str,
    user_id: str,
    entity_id: str,
    entity_type: str,
    policy_id: str,
    requirement_text: str,
    condition_index: int | None,
    review_run_id: str | None = None,
) -> None:
    """Background task: run LLM review and update material record."""
    async with async_session() as db:
        try:
            result = await db.execute(select(Material).where(Material.id == material_id))
            material = result.scalar_one_or_none()
            if not material:
                return
            if not _is_current_ocr_run(material, review_run_id):
                return

            policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
            user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
            if not user:
                return

            review = await _llm_review_requirement_evidence(
                policy=policy,
                material=material,
                requirement_text=requirement_text,
                condition_index=condition_index,
            )

            await db.refresh(material)
            if not _is_current_ocr_run(material, review_run_id):
                return

            passed = review.get("status") == "passed"
            material.review_status = "passed" if passed else "failed"
            material.review_detail = review

            if passed:
                await _persist_requirement_review(
                    db=db,
                    material=material,
                    review=review,
                    current_user=user,
                    entity_id=entity_id,
                    entity_type=entity_type,
                    policy_id=policy_id,
                )

            await db.commit()
        except Exception:
            async with async_session() as db2:
                try:
                    result = await db2.execute(select(Material).where(Material.id == material_id))
                    material = result.scalar_one_or_none()
                    if material and _is_current_ocr_run(material, review_run_id):
                        material.review_status = "failed"
                        material.review_detail = {"error_type": "background_task_error", "reason": "后台核验任务异常"}
                        await db2.commit()
                except Exception:
                    pass


async def _background_ocr_material(
    material_id: str,
    user_id: str,
    entity_id: str,
    entity_type: str,
    policy_id: str,
    requirement_text: str,
    condition_index: int | None,
    ocr_run_id: str | None = None,
) -> None:
    """Background task: OCR scanned/image material, then run normal evidence review."""
    should_review = bool(policy_id and requirement_text)
    async with async_session() as db:
        try:
            result = await db.execute(select(Material).where(Material.id == material_id))
            material = result.scalar_one_or_none()
            if not material:
                return
            if not _is_current_ocr_run(material, ocr_run_id):
                return

            try:
                target_path = _resolve_material_file_path(material)
            except HTTPException as exc:
                _mark_ocr_failed(material, f"后台 OCR 无法读取上传文件：{exc.detail}", should_review=should_review)
                await db.commit()
                return

            try:
                async with _OCR_SUBPROCESS_LOCK:
                    parsed = await _run_ocr_worker_process(material.file_name, target_path)
            except Exception as exc:
                await db.refresh(material)
                if not _is_current_ocr_run(material, ocr_run_id):
                    return
                _mark_ocr_failed(material, f"OCR 子进程执行失败：{exc}", should_review=should_review)
                await db.commit()
                return

            await db.refresh(material)
            if not _is_current_ocr_run(material, ocr_run_id):
                return

            ocr_content, extracted_data, material_type = await _structure_parsed_material(material.file_name, parsed)

            await db.refresh(material)
            if not _is_current_ocr_run(material, ocr_run_id):
                return

            if isinstance(extracted_data, dict):
                current_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
                _copy_material_binding_metadata(extracted_data, current_data)
                if current_data.get("ocr_run_id"):
                    extracted_data.setdefault("ocr_run_id", current_data.get("ocr_run_id"))
                if current_data.get("ocr_started_at"):
                    extracted_data.setdefault("ocr_started_at", current_data.get("ocr_started_at"))
                extracted_data["ocr_finished_at"] = _utc_now_iso()

            material.ocr_content = ocr_content
            material.extracted_data = extracted_data
            if material_type:
                material.material_type = material_type
            flag_modified(material, "extracted_data")

            if not ocr_content:
                blocked_review = _review_blocked_by_parse(
                    policy_id=policy_id,
                    requirement_text=requirement_text,
                    condition_index=condition_index,
                    material_id=material_id,
                    material_name=material.file_name,
                    extracted_data=extracted_data,
                )
                if not should_review:
                    material.review_status = None
                    material.review_detail = None
                    await db.commit()
                    return
                material.review_status = "failed"
                material.review_detail = blocked_review or {
                    "status": "failed",
                    "reason": "OCR 未识别到可用于核验的有效文字。",
                    "parse_status": "needs_ocr",
                    "ocr_status": extracted_data.get("ocr_status") if isinstance(extracted_data, dict) else "empty",
                }
                await db.commit()
                return

            material.review_status = "reviewing" if should_review else None
            material.review_detail = None
            await db.commit()
        except Exception:
            async with async_session() as db2:
                try:
                    result = await db2.execute(select(Material).where(Material.id == material_id))
                    material = result.scalar_one_or_none()
                    if material and _is_current_ocr_run(material, ocr_run_id):
                        if not should_review:
                            material.review_status = None
                            material.review_detail = None
                            await db2.commit()
                            return
                        material.review_status = "failed"
                        material.review_detail = {
                            "error_type": "background_ocr_task_error",
                            "reason": "后台 OCR 任务异常",
                            "status": "failed",
                            "parse_status": "needs_ocr",
                            "ocr_status": "failed",
                        }
                        await db2.commit()
                except Exception:
                    pass
            return

    if should_review:
        await _background_review_material(
            material_id=material_id,
            user_id=user_id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
            review_run_id=ocr_run_id,
        )


@router.post("/upload", response_model=ResponseModel[MaterialUploadResponse])
async def upload_material(
    file: UploadFile,
    background_tasks: BackgroundTasks,
    entity_id: str = "",
    entity_type: str = "enterprise",
    category: str = "other",
    policy_id: str = "",
    requirement_text: str = "",
    condition_index: int | None = None,
    material_template_id: str = "",
    material_template_name: str = "",
    material_template_category: str = "",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    file_id = uuid4().hex
    file_ext = os.path.splitext(file.filename or "file")[1]
    upload_dir = os.path.join(settings.UPLOAD_DIR, current_user.id)
    file_path = os.path.join(upload_dir, f"{file_id}{file_ext}")

    content = await file.read()
    ocr_content, extracted_data, material_type = await _extract_text_material(file.filename or "unknown", content)
    if material_template_id or material_template_name:
        data = extracted_data if isinstance(extracted_data, dict) else {}
        data["policy_id"] = policy_id or None
        data["material_template_id"] = material_template_id or None
        data["material_template_name"] = material_template_name or requirement_text or None
        data["material_template_category"] = material_template_category or None
        data["official_material"] = {
            "id": material_template_id or None,
            "name": material_template_name or requirement_text or None,
            "category": material_template_category or None,
        }
        extracted_data = data

    needs_review = bool(policy_id and requirement_text)
    if needs_review:
        policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
        if not policy:
            raise HTTPException(status_code=404, detail="政策不存在，无法核验材料")

    os.makedirs(upload_dir, exist_ok=True)
    with open(file_path, "wb") as f:
        f.write(content)

    material = Material(
        id=file_id,
        user_id=current_user.id,
        entity_id=entity_id,
        entity_type=entity_type,
        category=category,
        material_type=material_type,
        file_name=file.filename or "unknown",
        file_path=file_path,
        file_size=len(content),
        ocr_content=ocr_content,
        extracted_data=extracted_data,
        review_status=None,
    )

    blocked_review = None
    requires_background_ocr = _needs_background_ocr(extracted_data)
    if needs_review:
        if requires_background_ocr:
            material.extracted_data = _prepare_ocr_processing_data(material.extracted_data)
            extracted_data = material.extracted_data
            material.review_status = "ocr_processing"
            material.review_detail = _ocr_processing_review(
                policy_id=policy_id,
                requirement_text=requirement_text,
                condition_index=condition_index,
                material_id=file_id,
                material_name=material.file_name,
                extracted_data=extracted_data,
            )
        else:
            blocked_review = _review_blocked_by_parse(
                policy_id=policy_id,
                requirement_text=requirement_text,
                condition_index=condition_index,
                material_id=file_id,
                material_name=material.file_name,
                extracted_data=extracted_data,
            )
            if blocked_review:
                material.review_status = "failed"
                material.review_detail = blocked_review
            else:
                material.review_status = "reviewing"

    db.add(material)
    await db.commit()
    await db.refresh(material)

    if requires_background_ocr:
        ocr_run_id = material.extracted_data.get("ocr_run_id") if isinstance(material.extracted_data, dict) else None
        background_tasks.add_task(
            _background_ocr_material,
            material_id=file_id,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
            ocr_run_id=ocr_run_id,
        )
    elif needs_review and not blocked_review:
        background_tasks.add_task(
            _background_review_material,
            material_id=file_id,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
        )

    return ResponseModel(
        data=MaterialUploadResponse(
            id=file_id,
            file_name=material.file_name,
            category=category,
            status="active",
            review_status=material.review_status,
            extracted_data=material.extracted_data,
        )
    )


@router.post("/batch-auto-route", response_model=ResponseModel[MaterialBatchRouteResponse])
async def batch_auto_route_materials(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    entity_id: str = "",
    entity_type: str = "enterprise",
    category: str = "project",
    policy_id: str = "",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not policy_id:
        raise HTTPException(status_code=400, detail="批量识别材料需要提供 policy_id")

    policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
    if not policy:
        raise HTTPException(status_code=404, detail="政策不存在，无法识别材料类型")

    upload_dir = os.path.join(settings.UPLOAD_DIR, current_user.id)
    os.makedirs(upload_dir, exist_ok=True)

    items: list[MaterialBatchRouteItem] = []
    for file in files:
        file_id = uuid4().hex
        filename = file.filename or "unknown"
        file_ext = os.path.splitext(filename or "file")[1]
        file_path = os.path.join(upload_dir, f"{file_id}{file_ext}")
        content = await file.read()

        try:
            ocr_content, extracted_data, material_type = await _extract_text_material(filename, content)
        except Exception as exc:
            ocr_content = None
            material_type = None
            extracted_data = {
                "parse_status": "failed",
                "parse_message": f"材料解析失败：{exc}",
                "needs_ocr": False,
                "evidence_blocks": [],
                "file_name": filename,
                "file_extension": file_ext.lstrip(".").lower(),
            }

        route_status, template, candidates, route_reason = _classify_material_route(
            policy,
            filename,
            ocr_content,
            extracted_data,
            material_type,
        )
        data = extracted_data if isinstance(extracted_data, dict) else {}
        data["policy_id"] = policy_id
        data["material_auto_route"] = {
            "status": route_status,
            "reason": route_reason,
            "confidence": candidates[0].confidence if candidates else 0.0,
            "candidates": [candidate.model_dump() for candidate in candidates],
        }

        needs_review = route_status == "matched" and template is not None
        requirement_text = ""
        if needs_review and template is not None:
            data = _apply_material_template_binding(data, policy_id=policy_id, template=template)
            requirement_text = str(template.get("name") or "")

        with open(file_path, "wb") as f:
            f.write(content)

        material = Material(
            id=file_id,
            user_id=current_user.id,
            entity_id=entity_id,
            entity_type=entity_type,
            category=category,
            material_type=material_type,
            file_name=filename,
            file_path=file_path,
            file_size=len(content),
            ocr_content=ocr_content,
            extracted_data=data,
            review_status=None,
        )

        blocked_review = None
        requires_background_ocr = _needs_background_ocr(data)
        if needs_review:
            if requires_background_ocr:
                material.extracted_data = _prepare_ocr_processing_data(material.extracted_data)
                data = material.extracted_data
                _copy_material_binding_metadata(data, material.extracted_data)
                material.review_status = "ocr_processing"
                material.review_detail = _ocr_processing_review(
                    policy_id=policy_id,
                    requirement_text=requirement_text,
                    condition_index=None,
                    material_id=file_id,
                    material_name=material.file_name,
                    extracted_data=data,
                )
            else:
                blocked_review = _review_blocked_by_parse(
                    policy_id=policy_id,
                    requirement_text=requirement_text,
                    condition_index=None,
                    material_id=file_id,
                    material_name=material.file_name,
                    extracted_data=data,
                )
                if blocked_review:
                    material.review_status = "failed"
                    material.review_detail = blocked_review
                else:
                    material.review_status = "reviewing"

        db.add(material)
        await db.commit()
        await db.refresh(material)

        if needs_review and requires_background_ocr:
            ocr_run_id = material.extracted_data.get("ocr_run_id") if isinstance(material.extracted_data, dict) else None
            background_tasks.add_task(
                _background_ocr_material,
                material_id=file_id,
                user_id=current_user.id,
                entity_id=entity_id,
                entity_type=entity_type,
                policy_id=policy_id,
                requirement_text=requirement_text,
                condition_index=None,
                ocr_run_id=ocr_run_id,
            )
        elif needs_review and not blocked_review:
            background_tasks.add_task(
                _background_review_material,
                material_id=file_id,
                user_id=current_user.id,
                entity_id=entity_id,
                entity_type=entity_type,
                policy_id=policy_id,
                requirement_text=requirement_text,
                condition_index=None,
            )

        top_candidate = candidates[0] if candidates else None
        items.append(MaterialBatchRouteItem(
            material_id=material.id,
            file_name=material.file_name,
            route_status=route_status,
            review_status=material.review_status,
            material_template_id=(template or {}).get("id") if route_status == "matched" else top_candidate.material_template_id if top_candidate else None,
            material_template_name=(template or {}).get("name") if route_status == "matched" else top_candidate.material_template_name if top_candidate else None,
            material_template_category=(template or {}).get("category") if route_status == "matched" else top_candidate.material_template_category if top_candidate else None,
            confidence=top_candidate.confidence if top_candidate else 0.0,
            reason=route_reason,
            candidates=candidates,
        ))

    auto_matched_count = sum(1 for item in items if item.route_status == "matched")
    needs_confirm_count = sum(1 for item in items if item.route_status == "needs_confirm")
    unmatched_count = sum(1 for item in items if item.route_status == "unmatched")
    return ResponseModel(
        data=MaterialBatchRouteResponse(
            uploaded_count=len(items),
            auto_matched_count=auto_matched_count,
            needs_confirm_count=needs_confirm_count,
            unmatched_count=unmatched_count,
            items=items,
            agents=[
                {"name": "材料解析 Agent", "status": "done", "summary": f"已解析 {len(items)} 份材料"},
                {"name": "材料类型识别 Agent", "status": "done", "summary": f"自动匹配 {auto_matched_count} 份，待确认 {needs_confirm_count} 份"},
                {"name": "证据绑定 Agent", "status": "done", "summary": "高置信度材料已写入模板绑定并启动核验"},
            ],
        )
    )


@router.delete("/{material_id}", response_model=ResponseModel)
async def delete_material(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    file_path = material.file_path
    await db.delete(material)
    await db.commit()

    if file_path:
        upload_root = os.path.abspath(settings.UPLOAD_DIR)
        target_path = os.path.abspath(file_path)
        try:
            if os.path.commonpath([upload_root, target_path]) == upload_root and os.path.isfile(target_path):
                os.remove(target_path)
        except (OSError, ValueError):
            pass
    return ResponseModel(message="删除成功")


@router.get("/{material_id}/preview", response_model=ResponseModel[dict])
async def preview_material(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    return ResponseModel(data={
        "id": material.id,
        "category": material.category,
        "material_type": material.material_type,
        "file_name": material.file_name,
        "file_size": material.file_size,
        "created_at": material.created_at.isoformat() if material.created_at else "",
        "valid_from": material.valid_from.isoformat() if material.valid_from else None,
        "valid_to": material.valid_to.isoformat() if material.valid_to else None,
        "status": material.status,
        "ocr_content": _preview_text(material.ocr_content),
        "extracted_data": _preview_extracted_data(material.extracted_data),
        "review_status": material.review_status,
        "review_detail": material.review_detail,
    })


@router.get("/{material_id}/file")
async def get_material_file(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")

    target_path = _resolve_material_file_path(material)
    media_type = mimetypes.guess_type(material.file_name)[0] or "application/octet-stream"
    return FileResponse(
        target_path,
        media_type=media_type,
        filename=material.file_name,
        content_disposition_type="inline",
    )


@router.get("/{material_id}", response_model=ResponseModel[MaterialResponse])
async def get_material(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    return ResponseModel(data=MaterialResponse.model_validate(material))


@router.get("/{material_id}/review-status", response_model=ResponseModel[MaterialReviewStatusResponse])
async def get_material_review_status(
    material_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    if _is_stale_ocr_processing(material):
        _mark_stale_ocr_failed(material)
        await db.commit()
    return ResponseModel(data=MaterialReviewStatusResponse(
        id=material.id,
        review_status=material.review_status or "none",
        review_detail=material.review_detail,
        extracted_data=material.extracted_data,
        file_name=material.file_name,
    ))


@router.post("/{material_id}/re-review", response_model=ResponseModel[MaterialUploadResponse])
async def re_review_material(
    material_id: str,
    background_tasks: BackgroundTasks,
    policy_id: str = "",
    requirement_text: str = "",
    condition_index: int | None = None,
    material_template_id: str = "",
    material_template_name: str = "",
    material_template_category: str = "",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")

    if not policy_id or not requirement_text:
        raise HTTPException(status_code=400, detail="重新核验需要提供 policy_id 和 requirement_text")

    file_extension = _material_file_extension(material)
    if file_extension in OCR_FILE_EXTENSIONS:
        _resolve_material_file_path(material)
        current_data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        refreshed_data = {
            **current_data,
            "file_name": material.file_name,
            "file_extension": file_extension,
            "parse_status": "needs_ocr",
            "needs_ocr": True,
            "ocr_status": "pending",
            "ocr_engine": "paddleocr",
            "ocr_pages_processed": 0,
            "parse_message": "正在重新解析原文件并 OCR 识别，请稍候。",
        }
        if material_template_id or material_template_name:
            refreshed_data["policy_id"] = policy_id or current_data.get("policy_id")
            refreshed_data["material_template_id"] = material_template_id or current_data.get("material_template_id")
            refreshed_data["material_template_name"] = material_template_name or requirement_text or current_data.get("material_template_name")
            refreshed_data["material_template_category"] = (
                material_template_category or current_data.get("material_template_category")
            )
            refreshed_data["official_material"] = {
                "id": refreshed_data.get("material_template_id"),
                "name": refreshed_data.get("material_template_name"),
                "category": refreshed_data.get("material_template_category"),
            }
        material.ocr_content = None
        material.extracted_data = _prepare_ocr_processing_data(refreshed_data)
        flag_modified(material, "extracted_data")
        material.review_status = "ocr_processing"
        material.review_detail = _ocr_processing_review(
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
            material_id=material.id,
            material_name=material.file_name,
            extracted_data=material.extracted_data,
        )
        await db.commit()
        ocr_run_id = material.extracted_data.get("ocr_run_id") if isinstance(material.extracted_data, dict) else None
        background_tasks.add_task(
            _background_ocr_material,
            material_id=material_id,
            user_id=current_user.id,
            entity_id=material.entity_id,
            entity_type=material.entity_type,
            policy_id=policy_id,
            requirement_text=requirement_text,
            condition_index=condition_index,
            ocr_run_id=ocr_run_id,
        )
        return ResponseModel(
            data=MaterialUploadResponse(
                id=material.id,
                file_name=material.file_name,
                category=material.category,
                status=material.status,
                review_status="ocr_processing",
                extracted_data=material.extracted_data,
            )
        )

    try:
        ocr_content, extracted_data, material_type = await _reparse_non_ocr_material(material)
    except HTTPException:
        raise
    except Exception as exc:
        extracted_data = {
            "parse_status": "failed",
            "parse_message": f"材料重新解析失败：{exc}",
            "needs_ocr": False,
            "evidence_blocks": [],
            "file_name": material.file_name,
            "file_extension": file_extension,
        }
        ocr_content = None
        material_type = None

    material.ocr_content = ocr_content
    if isinstance(extracted_data, dict) and (material_template_id or material_template_name):
        extracted_data["policy_id"] = policy_id or extracted_data.get("policy_id")
        extracted_data["material_template_id"] = material_template_id or extracted_data.get("material_template_id")
        extracted_data["material_template_name"] = material_template_name or requirement_text or extracted_data.get("material_template_name")
        extracted_data["material_template_category"] = (
            material_template_category or extracted_data.get("material_template_category")
        )
        extracted_data["official_material"] = {
            "id": extracted_data.get("material_template_id"),
            "name": extracted_data.get("material_template_name"),
            "category": extracted_data.get("material_template_category"),
        }
    material.extracted_data = extracted_data
    if material_type:
        material.material_type = material_type
    flag_modified(material, "extracted_data")

    blocked_review = _review_blocked_by_parse(
        policy_id=policy_id,
        requirement_text=requirement_text,
        condition_index=condition_index,
        material_id=material.id,
        material_name=material.file_name,
        extracted_data=material.extracted_data,
    )
    if blocked_review:
        material.review_status = "failed"
        material.review_detail = blocked_review
        await db.commit()
        return ResponseModel(
            data=MaterialUploadResponse(
                id=material.id,
                file_name=material.file_name,
                category=material.category,
                status=material.status,
                review_status="failed",
                extracted_data=material.extracted_data,
            )
        )

    material.review_status = "reviewing"
    material.review_detail = None
    await db.commit()

    background_tasks.add_task(
        _background_review_material,
        material_id=material_id,
        user_id=current_user.id,
        entity_id=material.entity_id,
        entity_type=material.entity_type,
        policy_id=policy_id,
        requirement_text=requirement_text,
        condition_index=condition_index,
    )

    return ResponseModel(
        data=MaterialUploadResponse(
            id=material.id,
            file_name=material.file_name,
            category=material.category,
            status=material.status,
            review_status="reviewing",
            extracted_data=material.extracted_data,
        )
    )


@router.post("/{material_id}/pre-review", response_model=ResponseModel)
async def pre_review_material(
    material_id: str,
    review_type: str = "ai",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(select(Material).where(Material.id == material_id, Material.user_id == current_user.id))
    material = result.scalar_one_or_none()
    if not material:
        raise HTTPException(status_code=404, detail="素材不存在")
    if review_type == "expert":
        # TODO: submit to expert review queue
        return ResponseModel(data={"status": "submitted_to_expert", "estimated_days": 3})
    # TODO: invoke MaterialFactoryAgent for AI pre-review
    return ResponseModel(data={"status": "ai_review_pending", "review_type": review_type})
