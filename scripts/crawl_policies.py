"""Crawl official policy pages and write normalized JSONL records.

The crawler is intentionally conservative: it only writes source-grounded
fields that can be read from the page and leaves detailed policy conditions
for a later structure-extraction step.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.parse import quote

import httpx


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "data" / "policy_sources.json"
DEFAULT_OUTPUT = ROOT / "data" / "policies" / "crawled_policies.jsonl"

NOISE_PATTERNS = [
    r"分享到",
    r"打印本页",
    r"关闭窗口",
    r"网站地图",
    r"版权所有",
    r"主办单位",
]

DETAIL_REJECT_KEYWORDS = [
    "文件下载",
    "附件下载",
    "立法工作计划",
    "重大行政决策",
    "事项目录",
    "行政处罚",
    "人事任免",
    "土地征收",
    "工程建设",
    "采购",
    "招标",
    "中标",
    "统计公报",
    "政策解读",
    "名单公示",
    "结果公示",
]

APPLICATION_PATTERNS = [
    r"(申报|申请|征集|组织申报|开始申报|项目申报)",
    r"(申报|申请|征集|组织|开展).{0,40}(项目|专项|资金|基金|经费|补贴|补助|奖补|奖励|资助|认定|入库)",
    r"(专项|项目|计划).{0,40}(申报|申请|资金|基金|经费|补助|补贴|奖补|奖励|资助)",
    r"(资金|基金|经费|补助|补贴|奖补|奖励|资助).{0,40}(申报|申请|项目|计划|专项|支持)",
    r"(高新技术企业|科技型中小企业|专精特新).{0,40}(认定|申报|培育|奖励|补助|补贴|资助|入库)",
    r"(揭榜挂帅|试点示范|创新创业).{0,40}(申报|征集|项目|计划|资金|补助|奖励)",
]


class LinkAndTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.text_parts: list[str] = []
        self.title_parts: list[str] = []
        self.heading_parts: list[str] = []
        self._current_href: str | None = None
        self._current_link_text: list[str] = []
        self._in_skip = False
        self._in_title = False
        self._in_heading = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_dict = dict(attrs)
        if tag in {"script", "style", "noscript"}:
            self._in_skip = True
            return
        if tag == "title":
            self._in_title = True
        if tag in {"h1", "h2"}:
            self._in_heading = True
        if tag == "a":
            self._current_href = attrs_dict.get("href")
            self._current_link_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript"}:
            self._in_skip = False
            return
        if tag == "title":
            self._in_title = False
        if tag in {"h1", "h2"}:
            self._in_heading = False
        if tag == "a" and self._current_href:
            text = normalize_text(" ".join(self._current_link_text))
            if text:
                self.links.append((self._current_href, text))
            self._current_href = None
            self._current_link_text = []

    def handle_data(self, data: str) -> None:
        if self._in_skip:
            return
        text = data.strip()
        if not text:
            return
        self.text_parts.append(text)
        if self._in_title:
            self.title_parts.append(text)
        if self._in_heading:
            self.heading_parts.append(text)
        if self._current_href is not None:
            self._current_link_text.append(text)


@dataclass
class CrawlSource:
    name: str
    region: str
    level: str | None
    default_issuing_authority: str | None
    base_url: str
    start_urls: list[str]
    allowed_domains: set[str]
    include_keywords: list[str]
    exclude_keywords: list[str]
    search_queries: list[str]
    max_depth: int

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "CrawlSource":
        return cls(
            name=row["name"],
            region=row["region"],
            level=row.get("level"),
            default_issuing_authority=row.get("default_issuing_authority"),
            base_url=row["base_url"],
            start_urls=row.get("start_urls", []),
            allowed_domains=set(row.get("allowed_domains", [])),
            include_keywords=row.get("include_keywords", []),
            exclude_keywords=row.get("exclude_keywords", []),
            search_queries=row.get("search_queries", []),
            max_depth=int(row.get("max_depth", 1)),
        )


def normalize_text(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"\s+", " ", value)
    return value.strip()


def clean_body_text(value: str) -> str:
    lines = [normalize_text(line) for line in re.split(r"[\r\n]+", value)]
    lines = [line for line in lines if line and not any(re.search(p, line) for p in NOISE_PATTERNS)]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse_html(content: str) -> LinkAndTextParser:
    parser = LinkAndTextParser()
    parser.feed(content)
    return parser


def make_policy_id(url: str) -> str:
    return "pol_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:28]


def is_allowed_url(url: str, source: CrawlSource) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = parsed.netloc.lower()
    if source.allowed_domains and host not in source.allowed_domains:
        return False
    lower = url.lower()
    if any(lower.endswith(ext) for ext in [".jpg", ".jpeg", ".png", ".gif", ".zip", ".rar", ".doc", ".docx", ".xls", ".xlsx"]):
        return False
    return True


def build_search_urls(source: CrawlSource) -> list[str]:
    return [f"https://www.bing.com/search?q={quote(query)}" for query in source.search_queries]


def is_policy_candidate(url: str, text: str, source: CrawlSource) -> bool:
    combined = f"{text} {url}"
    if len(normalize_text(text)) < 8:
        return False
    return not is_rejected_policy_text(combined, source)


def is_rejected_policy_text(text: str, source: CrawlSource) -> bool:
    return any(keyword in text for keyword in [*DETAIL_REJECT_KEYWORDS, *source.exclude_keywords])


def is_application_policy_text(text: str, source: CrawlSource) -> bool:
    if is_rejected_policy_text(text, source):
        return False
    return any(re.search(pattern, text) for pattern in APPLICATION_PATTERNS)


def is_bad_extracted_title(title: str) -> bool:
    return bool(re.fullmatch(r"(文件下载|附件下载|相关下载|下载|正文|内容|详细内容)", normalize_text(title)))


def infer_policy_type(text: str) -> str | None:
    if any(word in text for word in ["基金", "经费"]):
        return "基金经费"
    if any(word in text for word in ["项目", "专项", "计划", "揭榜挂帅"]):
        return "项目申报"
    if any(word in text for word in ["补贴", "补助", "奖补", "奖励", "资金", "扶持资金", "资助"]):
        return "资金补贴"
    if any(word in text for word in ["认定", "备案", "评价", "入库", "高新技术企业", "专精特新"]):
        return "资质认定"
    if any(word in text for word in ["贷款", "融资", "担保", "贴息"]):
        return "融资支持"
    if any(word in text for word in ["场景", "揭榜挂帅", "试点", "示范"]):
        return "场景开放"
    return None


def infer_support_domain(text: str) -> str | None:
    if any(word in text for word in ["人工智能", "算力", "大模型", "智能"]):
        return "人工智能"
    if any(word in text for word in ["科技", "研发", "高新技术", "创新"]):
        return "科技"
    if any(word in text for word in ["工业", "制造", "技改", "数字化", "软件"]):
        return "工业"
    if any(word in text for word in ["人才", "博士", "工程师"]):
        return "人才"
    if any(word in text for word in ["金融", "融资", "贷款"]):
        return "金融"
    return None


def infer_applicable_target(text: str) -> str | None:
    if "企业" in text:
        return "企业"
    if "人才" in text:
        return "人才"
    if "园区" in text:
        return "园区"
    return None


def extract_date(text: str) -> str | None:
    patterns = [
        r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?",
        r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            year, month, day = (int(part) for part in match.groups())
            try:
                return datetime(year, month, day).date().isoformat()
            except ValueError:
                continue
    return None


def extract_issuing_authority(text: str, fallback: str | None) -> str | None:
    patterns = [
        r"发布机构[:：]\s*([^\s]+)",
        r"发布单位[:：]\s*([^\s]+)",
        r"发文机关[:：]\s*([^\s]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1)[:100]
    return fallback


def extract_title(parser: LinkAndTextParser, fallback: str) -> str:
    for candidate in parser.heading_parts + parser.title_parts + [fallback]:
        title = normalize_text(candidate)
        title = re.sub(r"[-_].*$", "", title).strip()
        if len(title) >= 6:
            return title[:255]
    return normalize_text(fallback)[:255]


def extract_policy(url: str, html_content: str, source: CrawlSource, link_text: str) -> dict[str, Any]:
    parser = parse_html(html_content)
    raw_text = "\n".join(parser.text_parts)
    body_text = clean_body_text(raw_text)
    title = extract_title(parser, link_text)
    if is_bad_extracted_title(title):
        title = normalize_text(link_text)[:255]
    searchable = f"{title}\n{body_text}"
    publish_date = extract_date(searchable)
    is_application_policy = is_application_policy_text(searchable, source)

    return {
        "id": make_policy_id(url),
        "title": title,
        "policy_number": None,
        "issuing_authority": extract_issuing_authority(searchable, source.default_issuing_authority),
        "level": source.level,
        "policy_type": infer_policy_type(searchable),
        "support_domain": infer_support_domain(searchable),
        "applicable_target": infer_applicable_target(searchable),
        "department_category": None,
        "classification": {
            "source_name": source.name,
            "crawl_method": "official_html",
            "raw_link_text": link_text,
        },
        "support_details": None,
        "application_info": {
            "source_url": url,
            "crawl_region": source.region,
            "is_application_policy": is_application_policy,
        },
        "conditions": None,
        "prerequisites": None,
        "materials_required": None,
        "source_type": "government",
        "source_park_id": None,
        "is_opc_policy": False,
        "region": source.region,
        "status": "active",
        "review_status": "unreviewed",
        "original_text": body_text[:60000],
        "interpretation": None,
        "publish_date": publish_date,
        "effective_date": None,
        "expiry_date": None,
        "apply_start_date": None,
        "apply_end_date": None,
        "official_url": url,
        "apply_url": None,
    }


def fetch(client: httpx.Client, url: str) -> str | None:
    try:
        response = client.get(url)
        response.raise_for_status()
    except Exception as exc:
        if url.startswith("https://"):
            fallback_url = "http://" + url.removeprefix("https://")
            try:
                response = client.get(fallback_url)
                response.raise_for_status()
                print(f"[info] https fallback succeeded: {fallback_url}")
            except Exception:
                print(f"[warn] fetch failed: {url} ({exc})")
                return None
        else:
            print(f"[warn] fetch failed: {url} ({exc})")
            return None
    content_type = response.headers.get("content-type", "")
    if "text/html" not in content_type and "application/xhtml" not in content_type and not response.text.lstrip().startswith("<"):
        print(f"[skip] non-html: {url} ({content_type})")
        return None
    return response.text


def collect_candidate_links(client: httpx.Client, source: CrawlSource, max_links: int) -> list[tuple[str, str]]:
    queue: list[tuple[str, int]] = [(url, 0) for url in [*source.start_urls, *build_search_urls(source)]]
    visited: set[str] = set()
    candidates: dict[str, str] = {}

    while queue and len(candidates) < max_links:
        url, depth = queue.pop(0)
        if url in visited or not is_allowed_url(url, source):
            continue
        visited.add(url)
        content = fetch(client, url)
        if not content:
            continue
        parser = parse_html(content)
        for href, link_text in parser.links:
            absolute = urljoin(url, href)
            absolute = absolute.split("#", 1)[0]
            if not is_allowed_url(absolute, source):
                continue
            if is_policy_candidate(absolute, link_text, source):
                candidates.setdefault(absolute, link_text)
            elif depth < source.max_depth:
                queue.append((absolute, depth + 1))
            if len(candidates) >= max_links:
                break

    return list(candidates.items())[:max_links]


def crawl(config_path: Path, output_path: Path, max_per_source: int, verify_tls: bool) -> int:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    sources = [CrawlSource.from_dict(row) for row in config.get("sources", [])]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": "PolicyCompassCrawler/0.1 (+local research; contact: local)"
    }

    total = 0
    with httpx.Client(headers=headers, follow_redirects=True, timeout=20.0, verify=verify_tls) as client:
        with output_path.open("w", encoding="utf-8") as fp:
            for source in sources:
                print(f"[source] {source.name}")
                links = collect_candidate_links(client, source, max(max_per_source * 8, 40))
                print(f"[source] candidates={len(links)}")
                saved_for_source = 0
                for url, link_text in links:
                    content = fetch(client, url)
                    if not content:
                        continue
                    record = extract_policy(url, content, source, link_text)
                    if len(record["original_text"] or "") < 80:
                        print(f"[skip] too little text: {url}")
                        continue
                    if not (record.get("application_info") or {}).get("is_application_policy"):
                        print(f"[skip] not application policy: {record['title']}")
                        continue
                    fp.write(json.dumps(record, ensure_ascii=False) + "\n")
                    total += 1
                    saved_for_source += 1
                    print(f"[ok] {record['region']} {record['title']}")
                    if saved_for_source >= max_per_source:
                        break
    print(f"[done] wrote {total} records to {output_path}")
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="Crawl official policy pages into JSONL")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--max-per-source", type=int, default=20)
    parser.add_argument("--insecure", action="store_true", help="Disable TLS certificate verification for legacy government sites")
    args = parser.parse_args()
    crawl(args.config, args.output, args.max_per_source, verify_tls=not args.insecure)


if __name__ == "__main__":
    main()
