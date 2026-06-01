from __future__ import annotations

import html
import re

GENERIC_TITLES = {
    "",
    "索引号",
    "[索引号]",
    "[ 索引号 ]",
    "索引号：",
    "政策详情",
    "通知公告",
}

TITLE_KEYWORDS = (
    "通知",
    "公告",
    "办法",
    "方案",
    "意见",
    "细则",
    "指南",
    "申报",
    "申请",
    "征集",
    "补贴",
    "补助",
    "奖励",
    "认定",
    "规范",
    "项目",
    "基金",
    "资助",
    "纳税",
    "管理",
)

GENERIC_LINES = (
    "现将有关事项通知如下",
    "有关事项通知如下",
    "申报和复核要求及注意事项",
)

META_MARKERS = (
    " 来自：",
    " 来源：",
    " 发布时间：",
    " 发布日期：",
    " 日期：",
    " 浏览量：",
    "【字体：",
)


def strip_html_and_js(text: str | None) -> str:
    value = html.unescape(str(text or ""))
    value = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", value)
    value = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", value)
    value = re.sub(r"(?is)<[^>]+>", " ", value)
    value = re.sub(r"(?s)\$\([^)]*\)\.[a-zA-Z_]+\([^;]*;?", " ", value)
    value = re.sub(r"(?s)\bif\s*\([^)]*\)\s*\{.*", " ", value)
    value = re.sub(r"(?s)\bvar\s+\w+\s*=.*", " ", value)
    value = re.sub(r"(?s)\bdocument\.write\s*\(.*", " ", value)
    value = value.replace("\u3000", " ")
    return re.sub(r"\s+", " ", value).strip()


def _drop_metadata_tail(text: str) -> str:
    value = text
    for marker in META_MARKERS:
        idx = value.find(marker)
        if idx > 8:
            value = value[:idx]
    value = re.sub(r"\s*(来源|来自|发布时间|发布日期|日期)\s*[:：]\s*[^，。；;]*$", "", value)
    return value.strip(" -_｜|,，;；。")


def _normalize_generic_title(text: str) -> str:
    compact = re.sub(r"\s+", "", text)
    if compact in {re.sub(r"\s+", "", item) for item in GENERIC_TITLES}:
        return ""
    if len(compact) <= 4 and any(word in compact for word in ("索引", "来源", "日期")):
        return ""
    return text


def is_generic_policy_title(title: str | None) -> bool:
    return not _normalize_generic_title(strip_html_and_js(title))


def _candidate_lines(text: str | None) -> list[str]:
    cleaned = strip_html_and_js(text)
    raw_lines = re.split(r"[\r\n。；;]", cleaned)
    rows: list[str] = []
    for line in raw_lines:
        item = _drop_metadata_tail(line)
        item = re.sub(r"^(当前位置|首页|政务公开|通知公告|政策文件)\s*[:：>]?\s*", "", item)
        if re.match(r"^(?:[一二三四五六七八九十]+[、.．]|（[一二三四五六七八九十]+）|\d+[.．])", item):
            continue
        if any(generic in item for generic in GENERIC_LINES):
            continue
        item = _normalize_generic_title(item)
        if 8 <= len(item) <= 180 and any(keyword in item for keyword in TITLE_KEYWORDS):
            rows.append(item)
    return rows


def clean_policy_title(title: str | None, original_text: str | None = None) -> str:
    base = _drop_metadata_tail(strip_html_and_js(title))
    base = _normalize_generic_title(base)
    if 8 <= len(base) <= 180 and any(keyword in base for keyword in TITLE_KEYWORDS):
        return base

    for candidate in _candidate_lines(original_text):
        return candidate

    if base:
        return base[:180]
    return "未命名政策"


def clean_policy_text(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = strip_html_and_js(text)
    cleaned = re.sub(r"(?i)javascript:;", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None
