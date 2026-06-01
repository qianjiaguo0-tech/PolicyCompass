from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enterprise import Enterprise
from app.models.material import Material
from app.models.match_result import MatchResult
from app.models.policy import Policy
from app.models.user import User


@dataclass(slots=True)
class MatchingAnalysisError(Exception):
    status_code: int
    detail: str


MATERIAL_KEYWORDS = (
    "material",
    "file",
    "document",
    "proof",
    "report",
    "certificate",
    "record",
    "\u6750\u6599",
    "\u6587\u4ef6",
    "\u8bc1\u660e",
    "\u62a5\u544a",
    "\u8bc1\u4e66",
    "\u8bb0\u5f55",
    "\u6e05\u5355",
)

QUALIFICATION_KEYWORDS = (
    "qualification",
    "certification",
    "license",
    "\u8d44\u8d28",
    "\u8ba4\u5b9a",
    "\u5907\u6848",
    "\u8bc1\u4e66",
    "\u9ad8\u65b0",
    "\u4e13\u7cbe\u7279\u65b0",
)

CONDITION_KEYWORDS = (
    "condition",
    "requirement",
    "threshold",
    "\u6761\u4ef6",
    "\u8981\u6c42",
    "\u95e8\u69db",
    "\u4e0d\u4f4e\u4e8e",
    "\u4ee5\u4e0a",
    "\u4e0d\u5c11\u4e8e",
)

FUNDING_KEYWORDS = (
    "\u8d44\u91d1",
    "\u8865\u8d34",
    "\u5956\u52b1",
    "\u8865\u52a9",
    "\u6276\u6301",
    "\u8d37\u6b3e",
    "\u8d34\u606f",
    "fund",
    "subsidy",
    "reward",
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = item.strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _collect_strings(value: Any, limit: int = 20) -> list[str]:
    items: list[str] = []

    def visit(obj: Any) -> None:
        if len(items) >= limit:
            return
        if obj is None:
            return
        if isinstance(obj, str):
            if obj.strip():
                items.append(obj.strip())
            return
        if isinstance(obj, (int, float, bool)):
            return
        if isinstance(obj, list):
            for entry in obj:
                visit(entry)
            return
        if isinstance(obj, dict):
            preferred = (
                "name",
                "title",
                "label",
                "item",
                "material",
                "material_name",
                "requirement",
                "description",
                "source_text",
                "suggestion",
                "gap_desc",
                "required_value",
            )
            for key in preferred:
                if key in obj:
                    visit(obj[key])
            for entry in obj.values():
                visit(entry)

    visit(value)
    return _unique(items)[:limit]


def _json_items(value: Any, keys: tuple[str, ...], fallback_limit: int = 12) -> list[str]:
    if not isinstance(value, dict):
        return []
    items: list[str] = []
    for key in keys:
        items.extend(_collect_strings(value.get(key), limit=fallback_limit))
    if not items:
        items.extend(_collect_strings(value, limit=fallback_limit))
    return _unique(items)[:fallback_limit]


def policy_required_materials(policy: Policy, limit: int = 12) -> list[str]:
    return _json_items(
        policy.materials_required,
        ("items", "required", "materials", "templates", "checklist", "requirements"),
        limit,
    )


def policy_conditions(policy: Policy, limit: int = 12) -> list[str]:
    return _json_items(
        policy.conditions,
        ("required", "hard_requirements", "must", "conditions", "items"),
        limit,
    )


def policy_prerequisites(policy: Policy, limit: int = 12) -> list[str]:
    return _json_items(
        policy.prerequisites,
        ("qualification", "region", "business_status", "requirements", "items"),
        limit,
    )


def material_evidence(materials: list[Material], limit: int = 24) -> list[str]:
    evidence: list[str] = []
    for material in materials:
        evidence.extend(
            [
                _text(material.material_type),
                _text(material.category),
                _text(material.file_name),
            ]
        )
        data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        for key in (
            "normalized_terms",
            "industries",
            "technologies",
            "achievements",
            "qualifications",
            "compliance",
            "metrics",
        ):
            evidence.extend(_collect_strings(data.get(key), limit=8))
        evidence.extend(_collect_strings(material.review_detail, limit=6))
    return _unique(evidence)[:limit]


def _matches_evidence(requirement: str, evidence: list[str]) -> bool:
    req = requirement.lower()
    if not req:
        return False
    for item in evidence:
        candidate = item.lower()
        if not candidate:
            continue
        if req in candidate or candidate in req:
            return True
    return False


def _gap_type(text: str) -> str:
    lower = text.lower()
    if any(keyword.lower() in lower for keyword in MATERIAL_KEYWORDS):
        return "material"
    if any(keyword.lower() in lower for keyword in QUALIFICATION_KEYWORDS):
        return "qualification"
    if any(keyword.lower() in lower for keyword in CONDITION_KEYWORDS):
        return "condition"
    return "evidence"


def _severity(gap_type: str, score: float | None) -> str:
    if gap_type in {"material", "qualification"}:
        return "high" if score is None or score < 90 else "medium"
    if score is not None and score >= 80:
        return "medium"
    return "high"


def _normal_gap_items(gap_list: Any, score: float | None) -> list[dict[str, Any]]:
    if not isinstance(gap_list, dict):
        return []
    gaps = gap_list.get("gaps")
    if not isinstance(gaps, list):
        return []

    result: list[dict[str, Any]] = []
    for item in gaps:
        if not isinstance(item, dict):
            text = _text(item)
            dimension = "gap"
            required = text
            current = ""
            suggestion = ""
        else:
            dimension = _text(item.get("dimension") or item.get("name") or item.get("title")) or "gap"
            required = _text(item.get("required_value") or item.get("requirement"))
            current = _text(item.get("current_value"))
            text = _text(item.get("gap_desc") or item.get("description") or required or dimension)
            suggestion = _text(item.get("suggestion") or item.get("action"))
        if not text:
            continue
        gap_type = _gap_type(" ".join([dimension, required, text, suggestion]))
        result.append(
            {
                "type": gap_type,
                "severity": _severity(gap_type, score),
                "dimension": dimension,
                "required_value": required,
                "current_value": current,
                "gap_desc": text,
                "suggestion": suggestion
                or "\u8865\u5145\u5bf9\u5e94\u6750\u6599\u6216\u8bc1\u636e\u540e\u91cd\u65b0\u8ba1\u7b97\u5339\u914d\u5ea6",
            }
        )
    return result[:20]


def _policy_item(policy: Policy, match: MatchResult | None) -> dict[str, Any]:
    return {
        "policy_id": policy.id,
        "title": policy.title,
        "agency": policy.issuing_authority,
        "region": policy.region,
        "level": policy.level,
        "policy_type": policy.policy_type,
        "support_domain": policy.support_domain,
        "applicable_target": policy.applicable_target,
        "apply_url": policy.apply_url,
        "official_url": policy.official_url,
        "match_score": round(float(match.match_score), 1) if match else None,
        "match_status": match.match_status if match else "not_calculated",
        "estimated_amount": match.estimated_amount if match else None,
    }


async def _load_enterprise_or_error(db: AsyncSession, current_user: User, entity_id: str) -> Enterprise:
    enterprise = (
        await db.execute(
            select(Enterprise).where(Enterprise.id == entity_id, Enterprise.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if not enterprise:
        raise MatchingAnalysisError(404, "Enterprise profile not found")
    return enterprise


async def _load_materials(db: AsyncSession, current_user: User, entity_id: str) -> list[Material]:
    return list(
        (
            await db.execute(
                select(Material).where(Material.user_id == current_user.id, Material.entity_id == entity_id)
            )
        ).scalars().all()
    )


async def build_gap_analysis(
    db: AsyncSession,
    *,
    current_user: User,
    entity_id: str,
    policy_id: str,
) -> dict[str, Any]:
    enterprise = await _load_enterprise_or_error(db, current_user, entity_id)
    policy = (await db.execute(select(Policy).where(Policy.id == policy_id))).scalar_one_or_none()
    if not policy:
        raise MatchingAnalysisError(404, "Policy not found")

    match = (
        await db.execute(
            select(MatchResult).where(
                MatchResult.user_id == current_user.id,
                MatchResult.entity_id == entity_id,
                MatchResult.policy_id == policy_id,
            )
        )
    ).scalar_one_or_none()
    materials = await _load_materials(db, current_user, entity_id)
    evidence = material_evidence(materials)
    score = float(match.match_score) if match else None

    blockers = _normal_gap_items(match.gap_list if match else None, score)
    required_materials = policy_required_materials(policy)
    for required in required_materials:
        if _matches_evidence(required, evidence):
            continue
        if any(required in blocker.get("gap_desc", "") for blocker in blockers):
            continue
        blockers.append(
            {
                "type": "material",
                "severity": _severity("material", score),
                "dimension": "required_material",
                "required_value": required,
                "current_value": "not_detected",
                "gap_desc": required,
                "suggestion": "\u4e0a\u4f20\u6216\u6574\u7406\u8be5\u9879\u7533\u62a5\u6750\u6599",
            }
        )

    prerequisites = policy_prerequisites(policy)
    conditions = policy_conditions(policy)
    ready_items = [item for item in required_materials + prerequisites + conditions if _matches_evidence(item, evidence)]

    status = "ready"
    if blockers:
        status = "blocked" if any(item["severity"] == "high" for item in blockers) else "needs_review"
    elif match and match.match_status not in {"matched", "gap"}:
        status = "needs_review"
    elif not match:
        status = "not_calculated"

    next_actions: list[str] = []
    if not match:
        next_actions.append("Run policy matching before making a filing decision.")
    if blockers:
        for blocker in blockers[:5]:
            next_actions.append(_text(blocker.get("suggestion")) or f"Resolve {blocker['dimension']}.")
    else:
        next_actions.append("Review official conditions and prepare the application package.")

    return {
        "entity_id": enterprise.id,
        "enterprise_name": enterprise.name,
        "policy": _policy_item(policy, match),
        "status": status,
        "summary": {
            "match_score": round(score, 1) if score is not None else None,
            "match_status": match.match_status if match else "not_calculated",
            "blocker_count": len(blockers),
            "high_blocker_count": sum(1 for item in blockers if item["severity"] == "high"),
            "material_count": len(materials),
            "ready_item_count": len(ready_items),
        },
        "blockers": blockers[:20],
        "ready_items": ready_items[:12],
        "policy_requirements": {
            "materials": required_materials,
            "prerequisites": prerequisites,
            "conditions": conditions,
        },
        "evidence": evidence,
        "next_actions": _unique(next_actions)[:8],
    }


def _stage_for_policy(policy: Policy, blockers: list[dict[str, Any]], score: float) -> str:
    text = " ".join(
        [
            _text(policy.title),
            _text(policy.policy_type),
            _text(policy.support_domain),
            _text(policy.interpretation),
        ]
    ).lower()
    if any(blocker["type"] == "qualification" for blocker in blockers):
        return "eligibility"
    if any(blocker["type"] == "material" for blocker in blockers):
        return "materials"
    if any(keyword.lower() in text for keyword in FUNDING_KEYWORDS):
        return "funding"
    if score >= 80:
        return "application"
    return "reserve"


def _step_actions(stage: str, blockers: list[dict[str, Any]], score: float) -> list[str]:
    if blockers:
        return _unique([_text(item.get("suggestion")) for item in blockers])[:3]
    if stage == "application" and score >= 80:
        return ["Prepare application package", "Check official deadline", "Submit after material review"]
    if stage == "funding":
        return ["Estimate subsidy value", "Confirm financial and project evidence", "Prepare budget proof"]
    return ["Keep as candidate policy", "Improve enterprise profile evidence", "Re-run matching later"]


async def build_growth_path(
    db: AsyncSession,
    *,
    current_user: User,
    entity_id: str,
) -> dict[str, Any]:
    enterprise = await _load_enterprise_or_error(db, current_user, entity_id)
    materials = await _load_materials(db, current_user, entity_id)
    rows = (
        await db.execute(
            select(MatchResult, Policy)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(MatchResult.user_id == current_user.id, MatchResult.entity_id == entity_id)
            .order_by(desc(MatchResult.match_score), desc(MatchResult.calculated_at))
            .limit(30)
        )
    ).all()

    certifications = _collect_strings(enterprise.certifications, limit=12)
    certifications.extend(
        item
        for item in material_evidence(materials, limit=20)
        if any(keyword in item for keyword in ("\u8bc1\u4e66", "\u8ba4\u5b9a", "\u8d44\u8d28"))
    )
    current_certifications = _unique(certifications)[:12]

    if not rows:
        return {
            "entity_id": enterprise.id,
            "current_certifications": current_certifications,
            "recommended_path": [
                {
                    "stage": "bootstrap",
                    "title": "Run policy matching",
                    "description": "No match result exists for this enterprise yet.",
                    "actions": [
                        "Upload core enterprise materials",
                        "Run policy matching",
                        "Open gap analysis for the top policy",
                    ],
                    "policies": [],
                }
            ],
            "quick_wins": [],
            "summary": {"policy_count": 0, "material_count": len(materials), "stage_count": 1},
        }

    stage_map: dict[str, list[dict[str, Any]]] = {}
    quick_wins: list[dict[str, Any]] = []
    for match, policy in rows:
        score = float(match.match_score or 0)
        blockers = _normal_gap_items(match.gap_list, score)
        stage = _stage_for_policy(policy, blockers, score)
        item = {
            "policy_id": policy.id,
            "title": policy.title,
            "policy_type": policy.policy_type,
            "support_domain": policy.support_domain,
            "region": policy.region,
            "match_score": round(score, 1),
            "match_status": match.match_status,
            "blocker_count": len(blockers),
            "high_blocker_count": sum(1 for blocker in blockers if blocker["severity"] == "high"),
            "actions": _step_actions(stage, blockers, score),
        }
        stage_map.setdefault(stage, []).append(item)
        if score >= 80 and len(blockers) <= 1:
            quick_wins.append(item)

    order = ["eligibility", "materials", "application", "funding", "reserve"]
    stage_titles = {
        "eligibility": "Eligibility first",
        "materials": "Complete materials",
        "application": "Ready to apply",
        "funding": "Funding opportunities",
        "reserve": "Reserve candidates",
    }
    recommended_path = [
        {
            "stage": stage,
            "title": stage_titles.get(stage, stage),
            "description": f"{len(stage_map[stage])} policy item(s)",
            "actions": _unique(action for item in stage_map[stage][:3] for action in item["actions"])[:5],
            "policies": stage_map[stage][:6],
        }
        for stage in order
        if stage in stage_map
    ]

    return {
        "entity_id": enterprise.id,
        "current_certifications": current_certifications,
        "recommended_path": recommended_path,
        "quick_wins": quick_wins[:6],
        "summary": {
            "policy_count": len(rows),
            "material_count": len(materials),
            "stage_count": len(recommended_path),
        },
    }
