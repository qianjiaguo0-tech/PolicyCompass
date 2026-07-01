"""Import the official Shanghai 2023 专精特新 SME policy and form template.

This is a focused seed script for one policy page. It downloads the official
Word application form, writes a trace JSONL row, and upserts the policy into
PostgreSQL so the frontend can display the official source and fillable form.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
POLICY_URL = "https://sheitc.sh.gov.cn/zxqy/20230417/2889579f32d4461c854159d6d8ef7578.html"
FORM_URL = "https://sheitc.sh.gov.cn/cmsres/da/da5a3db0a72a49d4951fe911cb7b3117/c01d863de380989499266488233511dd.doc"
APPLY_URL = "https://www.ssme.sh.gov.cn/"
POLICY_ID = "pol_sh_zjtx_2023"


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


def database_url() -> str:
    load_dotenv(ROOT / ".env")
    raw_url = os.getenv("DATABASE_URL", "")
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured")
    return raw_url.replace("postgresql+asyncpg://", "postgresql://")


def fetch_bytes(url: str) -> tuple[bytes, str | None]:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 PolicyCompass/1.0",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        content_type = response.headers.get("Content-Type")
        return response.read(), content_type


def decode_html(data: bytes, content_type: str | None) -> str:
    charset = None
    if content_type:
        match = re.search(r"charset=([\w-]+)", content_type, flags=re.I)
        if match:
            charset = match.group(1)
    if not charset:
        head = data[:2000].decode("ascii", errors="ignore")
        match = re.search(r"charset=['\"]?([\w-]+)", head, flags=re.I)
        if match:
            charset = match.group(1)

    for encoding in [charset, "utf-8", "gb18030"]:
        if not encoding:
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def html_to_text(raw_html: str) -> str:
    text = re.sub(r"(?is)<script.*?</script>", " ", raw_html)
    text = re.sub(r"(?is)<style.*?</style>", " ", text)
    text = re.sub(r"(?is)<br\s*/?>", "\n", text)
    text = re.sub(r"(?is)</p>|</div>|</li>|</tr>", "\n", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s+", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def save_attachment(url: str, title: str, attachments_dir: Path) -> dict[str, Any]:
    attachments_dir.mkdir(parents=True, exist_ok=True)
    data, content_type = fetch_bytes(url)
    suffix = Path(urllib.request.urlparse(url).path).suffix or ".doc"
    file_name = f"{POLICY_ID}_{title}{suffix}"
    safe_name = re.sub(r'[\\/:*?"<>|]', "_", file_name)
    local_path = attachments_dir / safe_name
    local_path.write_bytes(data)

    return {
        "title": title,
        "url": url,
        "file_name": safe_name,
        "local_path": str(local_path.relative_to(ROOT)).replace("\\", "/"),
        "content_type": content_type,
        "size_bytes": len(data),
        "downloaded": True,
        "attachment_role": "application_form",
        "fillable": True,
        "expected_extension": suffix.lstrip(".").lower(),
        "actual_file_type": "doc",
        "format_status": "legacy_office",
        "needs_conversion": True,
        "open_hint": "官方 Word 97-2003 格式申报表，可先转换为 docx 后进行智能填写。",
        "source": "上海市经济和信息化委员会官网",
    }


def build_record(policy_text: str, form_attachment: dict[str, Any]) -> dict[str, Any]:
    application_info = {
        "source_url": POLICY_URL,
        "申报入口": APPLY_URL,
        "申报方式": "通过上海市企业服务云在线填报，完成网上填报后打印申请表并报送。",
        "official_page_evidence": "企业完成网上填报后，在线打印《2023年度上海市专精特新中小企业申请表》并报送。",
        "process_steps": [
            {
                "step": 1,
                "title": "登录上海市企业服务云",
                "description": "企业登录上海市企业服务云进行专精特新中小企业认定在线填报。",
                "date": "以当年通知为准",
                "status": "pending",
                "source_type": "official_text",
                "source_text": "企业登录上海市企业服务云（http://www.ssme.sh.gov.cn，以下简称“服务云”）进行专精特新中小企业认定在线填报，并按要求上传电子材料。",
            },
            {
                "step": 2,
                "title": "上传电子材料",
                "description": "按服务云和申报表要求上传电子申报材料。",
                "date": "以服务云要求为准",
                "status": "pending",
                "source_type": "official_text",
                "source_text": "并按要求上传电子材料。",
            },
            {
                "step": 3,
                "title": "打印申请表并报送",
                "description": "网上填报完成后，在线打印申请表并报送至注册区中小企业主管部门。",
                "date": "以区主管部门要求为准",
                "status": "pending",
                "source_type": "official_text",
                "source_text": "申报企业完成网上填报后，在线打印由系统生成的《2023年度上海市专精特新中小企业申请表》（见附件3），并报送至注册区中小企业主管部门。",
            },
            {
                "step": 4,
                "title": "区主管部门审核推荐",
                "description": "区主管部门审核申报信息和佐证材料，必要时实地抽查，审核通过后向市经信委推荐。",
                "date": "以官方通知为准",
                "status": "pending",
                "source_type": "official_text",
                "source_text": "企业所在区中小企业主管部门根据评价标准，对企业申报信息和相关佐证材料进行审核、实地抽查，审核通过的向市经济信息化委推荐。",
            },
        ],
        "attachments": [form_attachment],
        "attachments_downloaded": 1,
        "attachments_dir": "data/policies/attachments",
        "is_application_policy": True,
        "crawler_judgement": "manual_official_seed",
    }
    return {
        "id": POLICY_ID,
        "title": "上海市经济信息化委关于组织开展2023年第一批专精特新中小企业认定工作的通知",
        "policy_number": None,
        "issuing_authority": "上海市经济和信息化委员会",
        "level": "市",
        "policy_type": "资质认定",
        "support_domain": "专精特新",
        "applicable_target": "企业",
        "department_category": "经信",
        "classification": {
            "source_name": "上海市经济和信息化委员会",
            "source_region": "上海",
            "source_level": "市",
            "source_department": "经信",
            "source_target_roles": ["enterprise"],
            "policy_keywords": ["专精特新", "中小企业", "认定", "企业服务云"],
            "eligible_regions": ["上海"],
            "industries": ["中小企业"],
            "is_opc_like": False,
            "target_roles": ["enterprise"],
            "professional_relevance": "high",
            "import_method": "manual_official_seed",
        },
        "support_details": {
            "support_method": "资质认定",
            "benefits": ["专精特新中小企业认定", "后续政策培育和融资服务资格基础"],
            "amount_text": None,
            "amount_min": None,
            "amount_max": None,
        },
        "application_info": application_info,
        "conditions": {
            "hard_requirements": [
                {
                    "text": "在上海市登记注册，具有独立法人资格。",
                    "met": False,
                    "gap": "待上传营业执照或企业登记信息佐证",
                    "source_type": "official_text",
                    "source_text": "（一）应在上海市登记注册、具有独立法人资格；",
                },
                {
                    "text": "符合《中小企业划型标准规定》。",
                    "met": False,
                    "gap": "待上传中小企业规模类型自测凭证或相关财务、人数材料佐证",
                    "source_type": "official_text",
                    "source_text": "（二）符合《中小企业划型标准规定》；",
                },
                {
                    "text": "未被列入经营异常名录或严重失信主体名单。",
                    "met": False,
                    "gap": "待上传信用中国或企业信用信息公示系统查询结果佐证",
                    "source_type": "official_text",
                    "source_text": "企业未被列入经营异常名录或严重失信主体名单",
                },
                {
                    "text": "产品或服务不属于国家禁止、限制或淘汰类。",
                    "met": False,
                    "gap": "待结合主营业务、产品说明或合规声明核验",
                    "source_type": "official_text",
                    "source_text": "提供的产品（服务）不属于国家禁止、限制或淘汰类",
                },
                {
                    "text": "近三年未发生重大安全、质量、环境污染等事故以及偷漏税等违法违规行为。",
                    "met": False,
                    "gap": "待上传合规经营承诺、信用记录或相关主管部门证明",
                    "source_type": "official_text",
                    "source_text": "近三年未发生重大安全（含网络安全、数据安全）、质量、环境污染等事故以及偷漏税等违法违规行为；",
                },
                {
                    "text": "满足专精特新中小企业评价认定标准。",
                    "met": False,
                    "gap": "待根据官方认定标准和企业经营、研发、知识产权、市场等材料综合核验",
                    "source_type": "official_attachment",
                    "source_text": "坚持企业自愿原则，满足所申报类型的企业评价认定标准。",
                    "source_file": "附件5. 专精特新中小企业认定（复核）标准",
                },
            ],
            "soft_preferences": [],
            "negative_conditions": [
                {
                    "text": "存在经营异常、严重失信、重大安全/质量/环保事故、偷漏税等情形的，不建议申报。",
                    "passed": True,
                    "source_type": "official_text",
                    "source_text": "企业未被列入经营异常名录或严重失信主体名单，提供的产品（服务）不属于国家禁止、限制或淘汰类，同时近三年未发生重大安全（含网络安全、数据安全）、质量、环境污染等事故以及偷漏税等违法违规行为；",
                }
            ],
            "source_basis": "资格条件来自官方通知“一、条件标准”。申报流程和申报材料不放入资格核验。",
        },
        "prerequisites": {
            "qualification": ["中小企业"],
            "region": ["上海"],
            "business_status": ["正常经营"],
        },
        "materials_required": {
            "templates": [
                {
                    "name": "2023年度上海市专精特新中小企业申请表",
                    "required": True,
                    "description": "企业完成网上填报后在线打印并报送的申请表。",
                    "source_text": "在线打印《2023年度上海市专精特新中小企业申请表》并报送。",
                    "source_type": "official_explicit",
                    "attachment_role": "application_form",
                }
            ],
            "source_basis": "官方页面明确提到申请表，附件来自上海市经济和信息化委员会官网。",
        },
        "source_type": "government",
        "source_park_id": None,
        "is_opc_policy": False,
        "region": "上海",
        "status": "active",
        "review_status": "structured",
        "original_text": policy_text[:60000],
        "interpretation": "上海市中小企业可申报专精特新中小企业认定，需通过企业服务云填报并提交官方申请表。",
        "publish_date": date(2023, 4, 17),
        "effective_date": None,
        "expiry_date": None,
        "apply_start_date": None,
        "apply_end_date": None,
        "official_url": POLICY_URL,
        "apply_url": APPLY_URL,
    }


def write_trace_jsonl(record: dict[str, Any], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(record, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def prepare_db_record(record: dict[str, Any]) -> dict[str, Any]:
    prepared = {column: record.get(column) for column in POLICY_COLUMNS}
    for column in JSON_COLUMNS:
        if prepared[column] is not None:
            prepared[column] = psycopg2.extras.Json(prepared[column])
    return prepared


def upsert_policy(record: dict[str, Any]) -> None:
    columns_sql = ", ".join(POLICY_COLUMNS)
    values_sql = ", ".join([f"%({column})s" for column in POLICY_COLUMNS])
    update_columns = [column for column in POLICY_COLUMNS if column != "id"]
    updates_sql = ", ".join([f"{column} = EXCLUDED.{column}" for column in update_columns])
    sql = f"""
        INSERT INTO policies ({columns_sql})
        VALUES ({values_sql})
        ON CONFLICT (id) DO UPDATE SET
            {updates_sql},
            updated_at = now()
    """
    conn = psycopg2.connect(database_url())
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(sql, prepare_db_record(record))
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Import official Shanghai 2023 专精特新 policy seed")
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "policies" / "shanghai_zjtx_2023.jsonl")
    parser.add_argument("--attachments-dir", type=Path, default=ROOT / "data" / "policies" / "attachments")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    page_data, page_content_type = fetch_bytes(POLICY_URL)
    policy_text = html_to_text(decode_html(page_data, page_content_type))
    form_attachment = save_attachment(
        FORM_URL,
        "2023年度上海市专精特新中小企业申请表",
        args.attachments_dir,
    )
    record = build_record(policy_text, form_attachment)
    record["classification"]["content_sha1"] = hashlib.sha1(policy_text.encode("utf-8")).hexdigest()

    write_trace_jsonl(record, args.output)
    if not args.dry_run:
        upsert_policy(record)

    print(f"[done] policy_id={record['id']}")
    print(f"[done] wrote {args.output}")
    print(f"[done] downloaded {form_attachment['local_path']} ({form_attachment['size_bytes']} bytes)")
    print(f"[done] database={'skipped' if args.dry_run else 'upserted'}")


if __name__ == "__main__":
    main()
