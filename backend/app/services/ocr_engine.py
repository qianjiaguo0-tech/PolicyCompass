"""Optional OCR wrapper for uploaded image and scanned PDF materials."""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any


# Paddle 3.x on some Windows CPU environments can enter a oneDNN/PIR path that
# crashes OCR inference with ConvertPirAttribute2RuntimeAttribute errors.
# These flags must be set before importing paddle/paddleocr.
os.environ["FLAGS_use_mkldnn"] = "0"
os.environ["FLAGS_use_onednn"] = "0"
os.environ["FLAGS_enable_pir_api"] = "0"
os.environ["FLAGS_enable_pir_in_executor"] = "0"
os.environ["FLAGS_use_pir_api"] = "0"
os.environ["FLAGS_use_pir"] = "0"
_DEFAULT_OCR_CACHE_DIR = str(Path(__file__).resolve().parents[2] / ".ocr_cache")
os.makedirs(_DEFAULT_OCR_CACHE_DIR, exist_ok=True)
os.environ["PADDLE_PDX_CACHE_HOME"] = os.getenv("PADDLE_PDX_CACHE_HOME", _DEFAULT_OCR_CACHE_DIR)
os.environ["PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT"] = "False"
os.environ["PADDLE_PDX_USE_PIR_TRT"] = "False"
os.environ["PADDLE_PDX_MODEL_SOURCE"] = os.getenv("PADDLE_PDX_MODEL_SOURCE", "bos")
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = os.getenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

OCR_MAX_BLOCKS = 120
PADDLE_TEXT_DETECTION_MODEL = os.getenv("POLICYCOMPASS_PADDLE_DET_MODEL", "PP-OCRv5_mobile_det")
PADDLE_TEXT_RECOGNITION_MODEL = os.getenv("POLICYCOMPASS_PADDLE_REC_MODEL", "PP-OCRv5_mobile_rec")


@lru_cache(maxsize=1)
def _load_paddleocr() -> tuple[Any | None, str | None]:
    try:
        import paddle

        paddle.framework.set_flags(
            {
                "FLAGS_enable_pir_api": False,
                "FLAGS_enable_pir_in_executor": False,
            }
        )
    except Exception:
        pass

    try:
        from paddleocr import PaddleOCR
    except ImportError:
        return None, "未安装 PaddleOCR/PaddlePaddle，无法识别图片或扫描件。"

    base_kwargs = {
        "lang": "ch",
        "device": "cpu",
        "enable_mkldnn": False,
        "cpu_threads": 2,
        "enable_hpi": False,
        "use_tensorrt": False,
        "use_doc_orientation_classify": False,
        "use_doc_unwarping": False,
        "use_textline_orientation": False,
        "text_det_limit_side_len": 960,
        "text_recognition_batch_size": 1,
    }
    init_attempts = (
        {
            **base_kwargs,
            "text_detection_model_name": PADDLE_TEXT_DETECTION_MODEL,
            "text_recognition_model_name": PADDLE_TEXT_RECOGNITION_MODEL,
        },
        {
            **base_kwargs,
            "text_detection_model_name": "PP-OCRv4_mobile_det",
            "text_recognition_model_name": "PP-OCRv4_mobile_rec",
        },
    )
    last_error: Exception | None = None
    for kwargs in init_attempts:
        try:
            return PaddleOCR(**kwargs), None
        except Exception as exc:  # PaddleOCR 2.x/3.x constructor args differ.
            last_error = exc
    return None, f"PaddleOCR 初始化失败：{last_error}"


def _to_plain(value: Any) -> Any:
    if hasattr(value, "tolist"):
        return value.tolist()
    return value


def _score(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _object_to_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    for attr in ("json", "to_dict", "as_dict"):
        candidate = getattr(value, attr, None)
        if candidate is None:
            continue
        try:
            data = candidate() if callable(candidate) else candidate
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return None


def _append_line(lines: list[dict[str, Any]], text: Any, confidence: Any = None, bbox: Any = None) -> None:
    cleaned = str(text or "").strip()
    if not cleaned:
        return
    lines.append(
        {
            "text": cleaned,
            "confidence": _score(confidence),
            "bbox": _to_plain(bbox),
        }
    )


def _collect_from_dict(data: dict[str, Any], lines: list[dict[str, Any]], depth: int) -> bool:
    texts = data.get("rec_texts") or data.get("texts") or data.get("ocr_texts")
    scores = data.get("rec_scores") or data.get("scores") or data.get("confidences") or []
    boxes = data.get("rec_polys") or data.get("dt_polys") or data.get("boxes") or data.get("bboxes") or []
    if isinstance(texts, list):
        for index, text in enumerate(texts):
            score = scores[index] if isinstance(scores, list) and index < len(scores) else None
            box = boxes[index] if isinstance(boxes, list) and index < len(boxes) else None
            _append_line(lines, text, score, box)
        return True

    for text_key in ("text", "rec_text", "ocr_text"):
        if data.get(text_key):
            _append_line(lines, data[text_key], data.get("confidence") or data.get("score"), data.get("bbox") or data.get("box"))
            return True

    for item in data.values():
        _collect_lines(item, lines, depth + 1)
    return False


def _collect_lines(value: Any, lines: list[dict[str, Any]], depth: int = 0) -> None:
    if value is None or depth > 8 or len(lines) >= OCR_MAX_BLOCKS:
        return

    data = _object_to_dict(value)
    if data is not None:
        _collect_from_dict(data, lines, depth)
        return

    if isinstance(value, (list, tuple)):
        if (
            len(value) >= 2
            and isinstance(value[1], (list, tuple))
            and len(value[1]) >= 1
            and isinstance(value[1][0], str)
        ):
            _append_line(lines, value[1][0], value[1][1] if len(value[1]) > 1 else None, value[0])
            return
        for item in value:
            _collect_lines(item, lines, depth + 1)


def _predict_file(path: str) -> list[dict[str, Any]]:
    engine, error = _load_paddleocr()
    if error:
        raise RuntimeError(error)
    if engine is None:
        raise RuntimeError("OCR 引擎不可用。")

    if hasattr(engine, "predict"):
        raw = engine.predict(input=path)
    elif hasattr(engine, "ocr"):
        raw = engine.ocr(path, cls=True)
    else:
        raise RuntimeError("当前 PaddleOCR 对象不支持 predict/ocr 方法。")

    lines: list[dict[str, Any]] = []
    _collect_lines(raw, lines)
    return [line for line in lines if line.get("text")]


def run_ocr_image(filename: str, content: bytes, *, page: int | None = None) -> dict[str, Any]:
    """Run OCR on image bytes and return a stable parser-friendly result."""
    engine, error = _load_paddleocr()
    if error:
        return {
            "status": "missing_dependency" if "未安装" in error else "failed",
            "message": error,
            "text": None,
            "blocks": [],
            "engine": "paddleocr",
        }
    if engine is None:
        return {
            "status": "missing_dependency",
            "message": "OCR 引擎不可用。",
            "text": None,
            "blocks": [],
            "engine": "paddleocr",
        }

    suffix = Path(filename or "image.png").suffix.lower() or ".png"
    if suffix == ".pdf" and (content.startswith(b"\x89PNG") or content.startswith(b"\xff\xd8")):
        suffix = ".png"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp:
        temp.write(content)
        temp_path = temp.name

    try:
        lines = _predict_file(temp_path)
    except Exception as exc:
        return {
            "status": "failed",
            "message": f"OCR 识别失败：{exc}",
            "text": None,
            "blocks": [],
            "engine": "paddleocr",
        }
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass

    source = f"{filename} 第{page}页" if page else filename
    blocks = [
        {
            "source": source,
            "source_type": "ocr",
            "page": page,
            "text": line["text"],
            "confidence": line.get("confidence") if line.get("confidence") is not None else 0.75,
            "bbox": line.get("bbox"),
        }
        for line in lines[:OCR_MAX_BLOCKS]
    ]
    text = "\n".join(block["text"] for block in blocks if block.get("text")).strip()
    if not text:
        return {
            "status": "empty",
            "message": "OCR 未识别到有效文字。",
            "text": None,
            "blocks": [],
            "engine": "paddleocr",
        }
    return {
        "status": "ok",
        "message": "OCR 识别完成。",
        "text": text,
        "blocks": blocks,
        "engine": "paddleocr",
    }


def ocr_image_bytes(content: bytes, filename: str = "image") -> dict[str, Any]:
    """Backward-compatible helper used by older callers."""
    result = run_ocr_image(filename, content)
    confidences = [
        block["confidence"]
        for block in result.get("blocks", [])
        if isinstance(block.get("confidence"), (int, float))
    ]
    return {
        "text": result.get("text") or "",
        "lines": result.get("blocks") or [],
        "confidence": sum(confidences) / len(confidences) if confidences else None,
        "status": result.get("status"),
        "message": result.get("message"),
    }
