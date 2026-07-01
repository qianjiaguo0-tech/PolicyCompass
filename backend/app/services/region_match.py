from __future__ import annotations

from dataclasses import dataclass
import re


NATIONAL_REGIONS = {"全国"}

REGION_ALIASES: dict[str, tuple[str, ...]] = {
    "上海": ("上海市", "上海", "徐汇区", "浦东新区", "黄浦区", "静安区", "长宁区", "普陀区", "杨浦区", "虹口区", "闵行区", "宝山区", "嘉定区", "松江区", "青浦区", "奉贤区", "金山区", "崇明区"),
    "重庆": ("重庆市", "重庆", "两江新区", "重庆高新区", "渝北区", "江北区", "沙坪坝区", "九龙坡区", "南岸区", "北碚区"),
    "北京": ("北京市", "北京", "海淀区", "朝阳区", "丰台区", "昌平区", "大兴区", "顺义区"),
    "深圳": ("深圳市", "深圳", "南山区", "福田区", "宝安区", "龙岗区", "龙华区", "坪山区", "光明区"),
    "苏州": ("苏州市", "苏州", "苏州工业园区", "吴中区", "相城区", "姑苏区", "昆山市", "太仓市", "常熟市", "张家港市"),
    "南京": ("南京市", "南京", "江宁区", "浦口区", "栖霞区"),
    "杭州": ("杭州市", "杭州", "余杭区", "滨江区", "萧山区"),
    "成都": ("成都市", "成都", "成都高新区", "天府新区"),
    "太原": ("太原市", "太原"),
    "江苏": ("江苏省", "江苏"),
    "广东": ("广东省", "广东"),
    "浙江": ("浙江省", "浙江"),
    "安徽": ("安徽省", "安徽"),
    "天津": ("天津市", "天津"),
    "河北": ("河北省", "河北"),
}

REGION_CHILDREN: dict[str, set[str]] = {
    "江苏": {"苏州", "南京"},
    "广东": {"深圳"},
    "浙江": {"杭州"},
}

NATIONAL_ALIASES = ("全国", "国家级", "国家", "中国", "中华人民共和国", "不限地区", "不限区域")
REGION_FIELD_KEYWORDS = ("注册地址", "注册地", "住所", "通讯地址", "办公地址", "企业地址", "所在地", "经营场所", "登记注册")

CROSS_REGION_GROUPS: dict[str, set[str]] = {
    "长三角": {"上海", "江苏", "浙江", "安徽", "苏州", "南京", "杭州"},
    "沪苏浙皖": {"上海", "江苏", "浙江", "安徽", "苏州", "南京", "杭州"},
    "成渝": {"重庆", "成都"},
    "川渝": {"重庆", "成都"},
    "京津冀": {"北京", "天津", "河北"},
}

CROSS_REGION_HINTS = ("跨区域", "跨地区", "跨省", "异地", "协同申报", "联合申报", "区域协同")
PROJECT_LOCATION_HINTS = (
    "项目所在地",
    "项目建设地",
    "项目实施地",
    "建设地点",
    "实施地点",
    "落地",
    "投建",
    "建成投运",
    "市内项目",
    "本市项目",
    "在市内建成",
    "在本市建设",
)
LOCAL_ONLY_HINTS = (
    "登记注册",
    "注册登记",
    "本市注册",
    "市内注册",
    "辖区内注册",
    "注册在本市",
    "在本市注册",
    "注册地在本市",
    "具有独立法人资格",
)


@dataclass(frozen=True)
class RegionDecision:
    allowed: bool | None
    scope: str
    policy_region: str
    enterprise_regions: set[str]
    reason: str


def _focused_region_text(text: str) -> str:
    if not text:
        return ""
    snippets: list[str] = []
    for keyword in REGION_FIELD_KEYWORDS:
        for match in re.finditer(re.escape(keyword), text):
            start = max(0, match.start() - 80)
            end = min(len(text), match.end() + 160)
            snippets.append(text[start:end])
    return "\n".join(snippets) or text


def _first_region_after_field(text: str) -> set[str]:
    if not text:
        return set()
    matches = sorted(
        (
            match
            for keyword in REGION_FIELD_KEYWORDS
            for match in re.finditer(re.escape(keyword), text)
        ),
        key=lambda item: item.start(),
    )
    for match in matches:
        window = text[match.start(): min(len(text), match.end() + 180)]
        hits: list[tuple[int, str]] = []
        for canonical, aliases in REGION_ALIASES.items():
            for alias in aliases:
                pos = window.find(alias)
                if pos >= 0:
                    hits.append((pos, canonical))
        if hits:
            return {sorted(hits, key=lambda item: item[0])[0][1]}
    return set()


def normalize_region(region: str | None) -> str:
    text = (region or "").strip()
    if not text:
        return ""
    if any(alias in text for alias in NATIONAL_ALIASES):
        return "全国"
    for canonical, aliases in REGION_ALIASES.items():
        if any(alias in text for alias in aliases):
            return canonical
    return text


def _contains_local_only_hint(policy_text: str, normalized_region: str) -> bool:
    if not policy_text:
        return False
    compact = re.sub(r"\s+", "", policy_text)
    region_aliases = REGION_ALIASES.get(normalized_region, (normalized_region,))
    region_near_registration = any(
        f"在{alias}注册" in compact
        or f"注册在{alias}" in compact
        or f"{alias}登记注册" in compact
        or f"登记注册在{alias}" in compact
        or f"{alias}行政区域内注册" in compact
        or f"{alias}内注册" in compact
        or f"{alias}市内注册" in compact
        or f"{alias}具有独立法人资格" in compact
        for alias in region_aliases
    )
    if region_near_registration:
        return True
    if normalized_region == "重庆" and ("在渝注册" in compact or "在渝企业" in compact):
        return True
    if normalized_region == "上海" and ("在沪注册" in compact or "在沪企业" in compact):
        return True
    return any(hint in compact for hint in LOCAL_ONLY_HINTS) and any(alias in compact for alias in region_aliases)


def _cross_region_scope(policy_text: str, enterprise_regions: set[str]) -> str:
    if not policy_text or not enterprise_regions:
        return ""
    has_known_group = any(label in policy_text for label in CROSS_REGION_GROUPS)
    for label, regions in CROSS_REGION_GROUPS.items():
        if label in policy_text and enterprise_regions & regions:
            return label
    if any(hint in policy_text for hint in CROSS_REGION_HINTS):
        mentioned = detect_region_mentions(policy_text)
        if has_known_group and not (enterprise_regions & mentioned):
            return ""
        if not mentioned or enterprise_regions & mentioned:
            return "跨区域"
    return ""


def _is_project_location_based(policy_text: str) -> bool:
    return bool(policy_text and any(hint in policy_text for hint in PROJECT_LOCATION_HINTS))


def detect_region_mentions(text: str | None) -> set[str]:
    source = text or ""
    regions: set[str] = set()
    if not source:
        return regions
    for canonical, aliases in REGION_ALIASES.items():
        if any(alias in source for alias in aliases):
            regions.add(canonical)
    return regions


def extract_enterprise_regions(profile_text: str | None, fallback_text: str | None = None) -> set[str]:
    profile = profile_text or ""
    field_region = _first_region_after_field(profile)
    if field_region:
        return field_region

    regions = detect_region_mentions(_focused_region_text(profile))
    if regions:
        return regions

    regions = detect_region_mentions(profile)
    if regions:
        return regions

    fallback = fallback_text or ""
    field_region = _first_region_after_field(fallback)
    if field_region:
        return field_region

    fallback_regions = detect_region_mentions(_focused_region_text(fallback))
    if len(fallback_regions) == 1:
        return fallback_regions
    return set()


def policy_region_gate(
    policy_region: str | None,
    policy_text: str | None,
    enterprise_regions: set[str] | None,
) -> RegionDecision:
    normalized = normalize_region(policy_region)
    regions = enterprise_regions or set()
    if not normalized:
        return RegionDecision(True, "unknown", normalized, regions, "政策未限定明确地区")
    if normalized in NATIONAL_REGIONS:
        return RegionDecision(True, "national", normalized, regions, "全国或国家级政策")
    if not regions:
        return RegionDecision(None, "unknown", normalized, regions, "未识别企业所在地")
    if normalized in regions or (REGION_CHILDREN.get(normalized, set()) & regions):
        return RegionDecision(True, "local_match", normalized, regions, "企业所在地被政策地区覆盖")

    text = policy_text or ""
    cross_scope = _cross_region_scope(text, regions)
    if cross_scope:
        return RegionDecision(True, "cross_region", normalized, regions, f"{cross_scope}政策覆盖企业所在地")

    if _is_project_location_based(text) and not _contains_local_only_hint(text, normalized):
        return RegionDecision(
            None,
            "project_location_based",
            normalized,
            regions,
            "政策更像按项目所在地/建设地点判断，需确认是否有对应落地项目",
        )

    return RegionDecision(False, "local_only", normalized, regions, "地方政策地区与企业所在地不一致")


def policy_region_applies(policy_region: str | None, enterprise_regions: set[str] | None) -> bool | None:
    return policy_region_gate(policy_region, None, enterprise_regions).allowed


def policy_region_allows(policy_region: str | None, policy_text: str | None, enterprise_regions: set[str] | None) -> bool:
    return policy_region_gate(policy_region, policy_text, enterprise_regions).allowed is not False


def format_regions(regions: set[str] | None) -> str:
    if not regions:
        return "未识别"
    return "、".join(sorted(regions))
