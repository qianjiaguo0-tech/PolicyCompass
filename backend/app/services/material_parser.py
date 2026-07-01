"""Parse uploaded materials into evidence blocks for review and form filling."""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass
from typing import Any

from app.services.ocr_engine import run_ocr_image


TEXT_EXTENSIONS = {".txt", ".md", ".csv"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}
LEGACY_OFFICE_EXTENSIONS = {".doc", ".xls", ".wps", ".et"}
OCR_MAX_PDF_PAGES = 8
PDF_MIN_TOTAL_TEXT_CHARS = 80
PDF_MIN_AVG_TEXT_CHARS_PER_PAGE = 12
ENABLE_INLINE_PDF_OCR = os.getenv("POLICYCOMPASS_INLINE_PDF_OCR", "").strip().lower() in {"1", "true", "yes"}
ENABLE_INLINE_IMAGE_OCR = os.getenv("POLICYCOMPASS_INLINE_IMAGE_OCR", "").strip().lower() in {"1", "true", "yes"}


@dataclass
class ParsedMaterial:
    text: str | None
    extracted_data: dict[str, Any]
    material_type: str | None


def _clean_text(value: str) -> str:
    value = value.replace("\x00", " ")
    value = re.sub(r"[ \t\r\f\v]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()


def _guess_material_type(filename: str, text: str) -> str | None:
    joined = f"{filename}\n{text}"
    if re.search(r"营业执照|统一社会信用代码|社会信用代码|注册地址|法定代表人", joined):
        return "证照资料"
    if re.search(r"审计|财务报表|资产负债表|利润表|现金流量表|营收|研发费用", joined):
        return "财务资料"
    if re.search(r"社保|缴纳社保|参保|员工人数", joined):
        return "社保证明"
    if re.search(r"知识产权|专利|软著|商标|著作权", joined):
        return "知识产权资料"
    if re.search(r"项目|成果|测试|里程|方案|研发", joined):
        return "项目成果资料"
    return None


def _evidence_blocks_from_text(text: str, filename: str, *, source_type: str, page: int | None = None) -> list[dict[str, Any]]:
    cleaned = _clean_text(text)
    if not cleaned:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n", cleaned) if p.strip()]
    blocks: list[dict[str, Any]] = []
    buffer = ""

    for paragraph in paragraphs:
        if len(buffer) + len(paragraph) <= 900:
            buffer = f"{buffer}\n{paragraph}".strip()
            continue
        if buffer:
            blocks.append(
                {
                    "source": f"{filename}{f' 第{page}页' if page else ''}",
                    "source_type": source_type,
                    "page": page,
                    "text": buffer,
                    "confidence": 0.9,
                }
            )
        buffer = paragraph

    if buffer:
        blocks.append(
            {
                "source": f"{filename}{f' 第{page}页' if page else ''}",
                "source_type": source_type,
                "page": page,
                "text": buffer,
                "confidence": 0.9,
            }
        )

    return blocks[:80]


def _decode_text(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", errors="replace")


def _parse_text_file(filename: str, content: bytes) -> tuple[str, list[dict[str, Any]]]:
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".csv":
        raw = _decode_text(content)
        reader = csv.reader(io.StringIO(raw))
        rows = []
        for row in reader:
            rows.append(" | ".join(cell.strip() for cell in row if cell and cell.strip()))
        text = "\n".join(row for row in rows if row)
    else:
        text = _decode_text(content)
    text = _clean_text(text)
    return text, _evidence_blocks_from_text(text, filename, source_type="text")


def _parse_docx(filename: str, content: bytes) -> tuple[str, list[dict[str, Any]]]:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("缺少 python-docx，无法解析 Word 材料") from exc

    document = Document(io.BytesIO(content))
    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = _clean_text(paragraph.text or "")
        if text:
            parts.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [_clean_text(cell.text or "") for cell in row.cells]
            text = " | ".join(cell for cell in cells if cell)
            if text:
                parts.append(text)
    text = "\n".join(parts)
    return text, _evidence_blocks_from_text(text, filename, source_type="docx")


def _parse_xlsx(filename: str, content: bytes) -> tuple[str, list[dict[str, Any]]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("缺少 openpyxl，无法解析 Excel 材料") from exc

    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    parts: list[str] = []
    for sheet in workbook.worksheets:
        parts.append(f"工作表：{sheet.title}")
        for row in sheet.iter_rows(values_only=True):
            cells = [_clean_text(str(cell)) for cell in row if cell is not None and str(cell).strip()]
            if cells:
                parts.append(" | ".join(cells))
    text = "\n".join(parts)
    return text, _evidence_blocks_from_text(text, filename, source_type="xlsx")


def _parse_pdf(filename: str, content: bytes) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("缺少 PyMuPDF，无法解析 PDF 材料") from exc

    document = fitz.open(stream=content, filetype="pdf")
    all_text: list[str] = []
    blocks: list[dict[str, Any]] = []
    page_count = document.page_count
    text_pages = 0
    image_pages = 0
    image_count = 0

    for index, page in enumerate(document, start=1):
        try:
            page_images = page.get_images(full=False)
        except Exception:
            page_images = []
        if page_images:
            image_pages += 1
            image_count += len(page_images)

        page_text = _clean_text(page.get_text("text") or "")
        if not page_text:
            continue
        text_pages += 1
        all_text.append(f"第{index}页\n{page_text}")
        blocks.extend(_evidence_blocks_from_text(page_text, filename, source_type="pdf", page=index))

    text = "\n\n".join(all_text)
    text_length = len(_clean_text(text))
    avg_text_per_page = text_length / max(page_count, 1)
    needs_ocr = False
    parse_quality = "readable"
    message = "已提取 PDF 文本内容"

    if text_length == 0:
        needs_ocr = True
        parse_quality = "no_text"
        message = "该 PDF 未提取到原生文字，可能是扫描件，需要 OCR 后才能自动核验。"
    elif text_length < PDF_MIN_TOTAL_TEXT_CHARS or avg_text_per_page < PDF_MIN_AVG_TEXT_CHARS_PER_PAGE:
        needs_ocr = True
        parse_quality = "low_text"
        message = "该 PDF 只提取到少量文字，可能是图片版或伪文本 PDF，需要 OCR 后才能自动核验。"

    if not needs_ocr and image_count:
        needs_ocr = True
        parse_quality = "mixed_content"
        message = "已提取 PDF 原生文字，检测到页面图片，将继续 OCR 补充图片文字。"

    return (
        text,
        blocks,
        {
            "pdf_page_count": page_count,
            "pdf_text_pages": text_pages,
            "pdf_image_pages": image_pages,
            "pdf_image_count": image_count,
            "pdf_text_length": text_length,
            "pdf_avg_text_per_page": round(avg_text_per_page, 2),
            "pdf_parse_quality": parse_quality,
            "needs_ocr": needs_ocr,
            "parse_message": message,
        },
    )


def _parse_image_with_ocr(filename: str, content: bytes) -> tuple[str | None, list[dict[str, Any]], dict[str, Any]]:
    ocr_result = run_ocr_image(filename, content)
    text = _clean_text(str(ocr_result.get("text") or ""))
    blocks = ocr_result.get("blocks") if isinstance(ocr_result.get("blocks"), list) else []
    return text or None, blocks, ocr_result


def _trim_image_bytes_for_ocr(image_bytes: bytes) -> bytes:
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return image_bytes

    try:
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        background = Image.new("RGB", image.size, (255, 255, 255))
        diff = ImageChops.difference(image, background)
        mask = diff.point(lambda value: 255 if value > 18 else 0)
        bbox = mask.getbbox()
        if not bbox:
            return image_bytes

        margin = 24
        left = max(bbox[0] - margin, 0)
        top = max(bbox[1] - margin, 0)
        right = min(bbox[2] + margin, image.width)
        bottom = min(bbox[3] + margin, image.height)
        if (right - left) * (bottom - top) >= image.width * image.height * 0.98:
            return image_bytes

        output = io.BytesIO()
        image.crop((left, top, right, bottom)).save(output, format="PNG")
        return output.getvalue()
    except Exception:
        return image_bytes


def _ocr_scanned_pdf(filename: str, content: bytes) -> tuple[str | None, list[dict[str, Any]], dict[str, Any]]:
    try:
        import fitz
    except ImportError:
        return (
            None,
            [],
            {
                "status": "missing_dependency",
                "message": "缺少 PyMuPDF，无法把扫描 PDF 转成图片进行 OCR。",
                "engine": "paddleocr",
                "pages_processed": 0,
            },
        )

    document = fitz.open(stream=content, filetype="pdf")
    text_parts: list[str] = []
    blocks: list[dict[str, Any]] = []
    pages_processed = 0
    last_result: dict[str, Any] | None = None

    for page_index, page in enumerate(document, start=1):
        if page_index > OCR_MAX_PDF_PAGES:
            break
        pages_processed += 1
        pixmap = page.get_pixmap(matrix=fitz.Matrix(3, 3), alpha=False)
        image_bytes = _trim_image_bytes_for_ocr(pixmap.tobytes("png"))
        ocr_filename = f"{os.path.splitext(filename)[0]}_page_{page_index}.png"
        result = run_ocr_image(ocr_filename, image_bytes, page=page_index)
        last_result = result
        if result.get("status") == "ok" and result.get("text"):
            page_text = _clean_text(str(result["text"]))
            text_parts.append(f"第{page_index}页\n{page_text}")
            result_blocks = result.get("blocks") if isinstance(result.get("blocks"), list) else []
            for block in result_blocks:
                if isinstance(block, dict):
                    blocks.append(
                        {
                            **block,
                            "source": f"{filename} 第{page_index}页",
                            "source_file": filename,
                        }
                    )

    text = _clean_text("\n\n".join(text_parts))
    if text:
        return (
            text,
            blocks[:80],
            {
                "status": "ok",
                "message": f"PDF 未提取到原生文字，已通过 OCR 识别前 {pages_processed} 页。",
                "engine": "paddleocr",
                "pages_processed": pages_processed,
            },
        )

    message = "扫描 PDF 需要 OCR 识别，但未识别到有效文字。"
    status = "empty"
    if last_result:
        message = str(last_result.get("message") or message)
        status = str(last_result.get("status") or status)
    return (
        None,
        [],
        {
            "status": status,
            "message": message,
            "engine": "paddleocr",
            "pages_processed": pages_processed,
        },
    )


def _combine_pdf_text(native_text: str | None, ocr_text: str | None) -> str:
    sections: list[str] = []
    native_text = _clean_text(native_text or "")
    ocr_text = _clean_text(ocr_text or "")
    if native_text:
        sections.append(f"PDF原生文本\n{native_text}")
    if ocr_text:
        sections.append(f"PDF页面OCR文本\n{ocr_text}")
    return _clean_text("\n\n".join(sections))


def _parse_pdf_with_page_ocr(filename: str, content: bytes) -> tuple[str | None, list[dict[str, Any]], dict[str, Any]]:
    native_text, native_blocks, pdf_meta = _parse_pdf(filename, content)
    ocr_text, ocr_blocks, ocr_meta = _ocr_scanned_pdf(filename, content)
    combined_text = _combine_pdf_text(native_text, ocr_text)
    native_length = len(_clean_text(native_text or ""))
    ocr_length = len(_clean_text(ocr_text or ""))

    if combined_text and native_length and ocr_length:
        message = "已提取 PDF 原生文字，并通过 OCR 补充页面图片文字。"
    elif combined_text and native_length:
        message = "已提取 PDF 原生文字；页面 OCR 未识别到额外文字。"
    elif combined_text and ocr_length:
        message = "PDF 未提取到原生文字，已通过 OCR 识别页面图片文字。"
    else:
        message = str(ocr_meta.get("message") or pdf_meta.get("parse_message") or "PDF 未提取到可用文字。")

    return (
        combined_text or None,
        [*native_blocks, *ocr_blocks][:160],
        {
            **pdf_meta,
            "message": message,
            "parse_message": message,
            "needs_ocr": not bool(combined_text),
            "text_length": len(combined_text),
            "pdf_native_text_length": native_length,
            "pdf_ocr_text_length": ocr_length,
            "ocr_status": "ok" if ocr_length else ocr_meta.get("status") or "empty",
            "ocr_engine": ocr_meta.get("engine") or "paddleocr",
            "ocr_pages_processed": ocr_meta.get("pages_processed"),
        },
    )


def parse_uploaded_material(filename: str, content: bytes) -> ParsedMaterial:
    filename = filename or "unknown"
    ext = os.path.splitext(filename)[1].lower()
    base_data: dict[str, Any] = {
        "parser_version": "v1",
        "file_name": filename,
        "file_extension": ext.lstrip("."),
        "parse_status": "failed",
        "parse_message": "",
        "needs_ocr": False,
        "evidence_blocks": [],
    }
    extra_data: dict[str, Any] = {}

    try:
        if ext in TEXT_EXTENSIONS:
            text, blocks = _parse_text_file(filename, content)
            parse_status = "parsed" if text else "empty"
            parse_message = "已提取文本内容" if text else "文件没有可解析文本"
        elif ext == ".docx":
            text, blocks = _parse_docx(filename, content)
            parse_status = "parsed" if text else "empty"
            parse_message = "已提取 Word 段落和表格内容" if text else "Word 文件没有可解析文本"
        elif ext == ".xlsx":
            text, blocks = _parse_xlsx(filename, content)
            parse_status = "parsed" if text else "empty"
            parse_message = "已提取 Excel 表格内容" if text else "Excel 文件没有可解析文本"
        elif ext == ".pdf":
            text, blocks, pdf_meta = _parse_pdf(filename, content)
            if pdf_meta.get("needs_ocr"):
                if not ENABLE_INLINE_PDF_OCR:
                    return ParsedMaterial(
                        text=_clean_text(text) or None,
                        material_type=_guess_material_type(filename, text),
                        extracted_data={
                            **base_data,
                            **pdf_meta,
                            "parse_status": "needs_ocr",
                            "parse_message": pdf_meta.get("parse_message")
                            or "该 PDF 需要 OCR 后才能自动核验。",
                            "needs_ocr": True,
                            "ocr_status": "pending",
                            "ocr_engine": "paddleocr",
                            "ocr_pages_processed": 0,
                            "text_length": len(_clean_text(text)),
                            "evidence_blocks": blocks,
                            "text_preview": _clean_text(text)[:300],
                        },
                    )

                ocr_text, ocr_blocks, ocr_meta = _parse_pdf_with_page_ocr(filename, content)
                if ocr_text:
                    ocr_text = _clean_text(ocr_text)
                    return ParsedMaterial(
                        text=ocr_text,
                        material_type=_guess_material_type(filename, ocr_text),
                        extracted_data={
                            **base_data,
                            **pdf_meta,
                            "parse_status": "parsed",
                            "parse_message": ocr_meta.get("message") or "已通过 OCR 提取扫描 PDF 文字",
                            "needs_ocr": False,
                            "text_length": len(ocr_text),
                            "evidence_blocks": ocr_blocks,
                            "ocr_status": "ok",
                            "ocr_engine": ocr_meta.get("engine"),
                            "ocr_pages_processed": ocr_meta.get("pages_processed"),
                        },
                    )
                return ParsedMaterial(
                    text=None,
                    material_type=_guess_material_type(filename, ""),
                    extracted_data={
                        **base_data,
                        **pdf_meta,
                        "parse_status": "needs_ocr",
                        "parse_message": ocr_meta.get("message") or pdf_meta.get("parse_message")
                        or "该 PDF 需要 OCR 后才能自动核验。",
                        "needs_ocr": True,
                        "ocr_status": ocr_meta.get("status"),
                        "ocr_engine": ocr_meta.get("engine"),
                        "ocr_pages_processed": ocr_meta.get("pages_processed"),
                        "evidence_blocks": [],
                    },
                )
            parse_status = "parsed"
            parse_message = str(pdf_meta.get("parse_message") or "已提取 PDF 文本内容")
            extra_data = pdf_meta
        elif ext in IMAGE_EXTENSIONS:
            if not ENABLE_INLINE_IMAGE_OCR:
                return ParsedMaterial(
                    text=None,
                    material_type=_guess_material_type(filename, ""),
                    extracted_data={
                        **base_data,
                        "parse_status": "needs_ocr",
                        "parse_message": "图片材料需要 OCR 后才能自动核验。",
                        "needs_ocr": True,
                        "ocr_status": "pending",
                        "ocr_engine": "paddleocr",
                        "evidence_blocks": [],
                    },
                )

            text, blocks, ocr_meta = _parse_image_with_ocr(filename, content)
            if text:
                text = _clean_text(text)
                return ParsedMaterial(
                    text=text,
                    material_type=_guess_material_type(filename, text),
                    extracted_data={
                        **base_data,
                        "parse_status": "parsed",
                        "parse_message": "已通过 OCR 提取图片文字",
                        "needs_ocr": False,
                        "text_length": len(text),
                        "evidence_blocks": blocks,
                        "ocr_status": "ok",
                        "ocr_engine": ocr_meta.get("engine"),
                    },
                )
            return ParsedMaterial(
                text=None,
                material_type=None,
                extracted_data={
                    **base_data,
                    "parse_status": "needs_ocr",
                    "parse_message": "图片材料需要 OCR 后才能自动核验。",
                    "needs_ocr": True,
                    "ocr_status": ocr_meta.get("status"),
                    "ocr_engine": ocr_meta.get("engine"),
                    "evidence_blocks": [],
                },
            )
        elif ext in LEGACY_OFFICE_EXTENSIONS:
            return ParsedMaterial(
                text=None,
                material_type=None,
                extracted_data={
                    **base_data,
                    "parse_status": "needs_conversion",
                    "parse_message": "老版 Office 文件需要先转换为 docx/xlsx 后才能自动核验。",
                    "needs_ocr": False,
                    "evidence_blocks": [],
                },
            )
        else:
            return ParsedMaterial(
                text=None,
                material_type=None,
                extracted_data={
                    **base_data,
                    "parse_status": "unsupported",
                    "parse_message": f"暂不支持自动解析 {ext or '未知'} 格式材料。",
                    "evidence_blocks": [],
                },
            )
    except Exception as exc:
        return ParsedMaterial(
            text=None,
            material_type=None,
            extracted_data={
                **base_data,
                "parse_status": "failed",
                "parse_message": f"材料解析失败：{exc}",
                "evidence_blocks": [],
            },
        )

    text = _clean_text(text)
    return ParsedMaterial(
        text=text or None,
        material_type=_guess_material_type(filename, text),
        extracted_data={
            **base_data,
            **extra_data,
            "parse_status": parse_status,
            "parse_message": parse_message,
            "needs_ocr": False,
            "text_length": len(text),
            "evidence_blocks": blocks,
        },
    )


def ocr_uploaded_material(filename: str, content: bytes) -> ParsedMaterial:
    """Run OCR for a material that was previously marked as needing OCR."""
    filename = filename or "unknown"
    ext = os.path.splitext(filename)[1].lower()
    base_data: dict[str, Any] = {
        "parser_version": "v1",
        "file_name": filename,
        "file_extension": ext.lstrip("."),
        "parse_status": "needs_ocr",
        "parse_message": "",
        "needs_ocr": True,
        "evidence_blocks": [],
        "ocr_engine": "paddleocr",
    }

    try:
        if ext == ".pdf":
            text, blocks, ocr_meta = _parse_pdf_with_page_ocr(filename, content)
        elif ext in IMAGE_EXTENSIONS:
            text, blocks, ocr_meta = _parse_image_with_ocr(filename, content)
        else:
            return ParsedMaterial(
                text=None,
                material_type=None,
                extracted_data={
                    **base_data,
                    "parse_status": "unsupported",
                    "parse_message": f"当前文件格式 {ext or '未知'} 不支持 OCR。",
                    "needs_ocr": False,
                    "ocr_status": "unsupported",
                },
            )
    except Exception as exc:
        return ParsedMaterial(
            text=None,
            material_type=None,
            extracted_data={
                **base_data,
                "parse_message": f"OCR 任务执行失败：{exc}",
                "ocr_status": "failed",
            },
        )

    meta_for_data = {key: value for key, value in ocr_meta.items() if key not in {"text", "blocks"}}

    if text:
        text = _clean_text(text)
        return ParsedMaterial(
            text=text,
            material_type=_guess_material_type(filename, text),
            extracted_data={
                **base_data,
                **meta_for_data,
                "parse_status": "parsed",
                "parse_message": ocr_meta.get("message") or "已通过 OCR 提取文字",
                "needs_ocr": False,
                "text_length": len(text),
                "evidence_blocks": blocks,
                "ocr_status": "ok",
                "ocr_engine": ocr_meta.get("engine") or "paddleocr",
                "ocr_pages_processed": ocr_meta.get("pages_processed"),
            },
        )

    return ParsedMaterial(
        text=None,
        material_type=_guess_material_type(filename, ""),
        extracted_data={
            **base_data,
            "parse_message": ocr_meta.get("message") or "OCR 未识别到有效文字。",
            "ocr_status": ocr_meta.get("status") or "empty",
            "ocr_engine": ocr_meta.get("engine") or "paddleocr",
            "ocr_pages_processed": ocr_meta.get("pages_processed"),
        },
    )
