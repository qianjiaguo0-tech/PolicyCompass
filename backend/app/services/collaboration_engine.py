from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.application import Application
from app.models.collaboration_opportunity import CollaborationOpportunity
from app.models.enterprise import Enterprise
from app.models.match_result import MatchResult
from app.models.message import Message
from app.models.park import Park
from app.models.policy import Policy
from app.models.talent import Talent
from app.models.user import User
from app.utils.policy_cleaning import clean_policy_text, clean_policy_title

META_PARTNER_USER_ID = "partner_user_id:"
META_PARTNER_ENTITY_ID = "partner_entity_id:"
META_PARTNER_ENTITY_TYPE = "partner_entity_type:"
META_SOURCE_OPPORTUNITY_ID = "source_opportunity_id:"
META_POLICY_ID = "policy_id:"

COLLAB_KEYWORDS = [
    "联合",
    "协同",
    "合作",
    "联合体",
    "产学研",
    "上下游",
    "产业链",
    "生态",
    "场景",
    "园区",
    "试点",
    "示范",
    "人才",
    "专家",
    "高校",
    "科研",
]


def _json_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(f"{k} {_json_text(v)}" for k, v in value.items())
    if isinstance(value, list):
        return " ".join(_json_text(v) for v in value)
    return str(value)


def _compact(text: str, limit: int = 120) -> str:
    cleaned = " ".join((text or "").split())
    return cleaned[:limit] + ("..." if len(cleaned) > limit else "")


def _hidden_value(tags: list[Any] | None, prefix: str) -> str | None:
    if not isinstance(tags, list):
        return None
    for tag in tags:
        text = str(tag)
        if text.startswith(prefix):
            return text[len(prefix) :]
    return None


def visible_tags(tags: list[Any] | None) -> list[str]:
    if not isinstance(tags, list):
        return []
    hidden_prefixes = (
        META_PARTNER_USER_ID,
        META_PARTNER_ENTITY_ID,
        META_PARTNER_ENTITY_TYPE,
        META_SOURCE_OPPORTUNITY_ID,
        META_POLICY_ID,
    )
    return [str(tag) for tag in tags if not any(str(tag).startswith(prefix) for prefix in hidden_prefixes)]


def _profile_text_from_enterprise(row: Enterprise) -> str:
    return " ".join(
        [
            row.name or "",
            _json_text(row.basic_info),
            _json_text(row.operation_data),
            _json_text(row.certifications),
            _json_text(row.intellectual_property),
            _json_text(row.opc_info),
            _json_text(row.implicit_tags),
        ]
    )


def _profile_text_from_talent(row: Talent) -> str:
    return " ".join(
        [
            row.name or "",
            _json_text(row.basic_info),
            _json_text(row.education),
            _json_text(row.work_experience),
            _json_text(row.professional_skills),
            _json_text(row.achievements),
            _json_text(row.talent_titles),
            _json_text(row.opc_info),
        ]
    )


def _profile_text_from_park(row: Park) -> str:
    return " ".join(
        [
            row.name or "",
            row.address or "",
            _json_text(row.basic_info),
            _json_text(row.industry_focus),
            _json_text(row.tenant_info),
            _json_text(row.investment_needs),
            _json_text(row.opc_community_info),
        ]
    )


def _extract_tags(text: str) -> list[str]:
    tags = []
    for keyword in [
        "AI",
        "人工智能",
        "大模型",
        "算力",
        "自动驾驶",
        "智能网联",
        "研发",
        "高新技术",
        "场景开放",
        "资金补贴",
        "资质认定",
        "项目申报",
        "园区",
        "人才",
        "产业链",
    ]:
        if keyword.lower() in text.lower():
            tags.append(keyword)
    return tags[:8]


async def _current_profile(db: AsyncSession, user: User) -> dict[str, Any] | None:
    if user.role in {"enterprise", "tech_enterprise", "transformation_enterprise"}:
        row = (
            await db.execute(select(Enterprise).where(Enterprise.user_id == user.id).limit(1))
        ).scalar_one_or_none()
        if row:
            text = _profile_text_from_enterprise(row)
            return {
                "entity_id": row.id,
                "entity_type": "enterprise",
                "name": row.name or "我的企业",
                "summary": _compact(text, 80),
                "text": text,
                "tags": _extract_tags(text),
            }
    if user.role == "talent":
        row = (
            await db.execute(select(Talent).where(Talent.user_id == user.id).limit(1))
        ).scalar_one_or_none()
        if row:
            text = _profile_text_from_talent(row)
            return {
                "entity_id": row.id,
                "entity_type": "talent",
                "name": row.name or "我的人才画像",
                "summary": _compact(text, 80),
                "text": text,
                "tags": _extract_tags(text),
            }
    if user.role == "park":
        row = (await db.execute(select(Park).where(Park.user_id == user.id).limit(1))).scalar_one_or_none()
        if row:
            text = _profile_text_from_park(row)
            return {
                "entity_id": row.id,
                "entity_type": "park",
                "name": row.name or "我的园区",
                "summary": _compact(text, 80),
                "text": text,
                "tags": _extract_tags(text),
            }
    return None


def _policy_text(policy: Policy) -> str:
    return " ".join(
        [
            clean_policy_title(policy.title, policy.original_text),
            policy.policy_type or "",
            policy.support_domain or "",
            policy.applicable_target or "",
            policy.region or "",
            clean_policy_text(policy.interpretation) or "",
            _json_text(policy.classification),
            _json_text(policy.conditions),
            _json_text(policy.prerequisites),
            _json_text(policy.materials_required),
            _json_text(policy.application_info),
            _json_text(policy.support_details),
            clean_policy_text(policy.original_text) or "",
        ]
    )


def _gap_text(match: MatchResult | None) -> str:
    return _json_text(match.gap_list) if match else ""


def _needs_collaboration(policy: Policy, match: MatchResult | None) -> bool:
    text = f"{_policy_text(policy)} {_gap_text(match)}"
    if any(keyword in text for keyword in COLLAB_KEYWORDS):
        return True
    if match and match.match_score < 85:
        return any(keyword in _gap_text(match) for keyword in ["材料", "场景", "合作", "团队", "资质"])
    return False


def _partner_kind(policy: Policy, match: MatchResult | None) -> str:
    text = f"{_policy_text(policy)} {_gap_text(match)}"
    if any(keyword in text for keyword in ["人才", "专家", "团队", "职称", "高校", "科研"]):
        return "talent"
    if any(keyword in text for keyword in ["园区", "场景", "落地", "示范", "试点", "应用场景"]):
        return "park"
    return "enterprise"


def _score_partner(policy_text: str, profile_text: str, partner_text: str, completeness: float | None) -> int:
    score = int(min(max(completeness or 40, 20), 90) / 10)
    for tag in _extract_tags(policy_text + " " + profile_text):
        if tag.lower() in partner_text.lower():
            score += 8
    for keyword in ["AI", "人工智能", "智能", "研发", "场景", "园区", "产业链", "高新技术"]:
        if keyword.lower() in profile_text.lower() and keyword.lower() in partner_text.lower():
            score += 4
    return score


async def _pick_partner(
    db: AsyncSession,
    current_user: User,
    kind: str,
    policy: Policy,
    profile: dict[str, Any],
) -> dict[str, Any] | None:
    policy_payload = _policy_text(policy)
    profile_payload = str(profile.get("text") or "")

    if kind == "talent":
        rows = (
            await db.execute(select(Talent).where(Talent.user_id != current_user.id).limit(80))
        ).scalars().all()
        candidates = [
            (
                _score_partner(policy_payload, profile_payload, _profile_text_from_talent(row), row.completeness_score),
                row,
                _profile_text_from_talent(row),
            )
            for row in rows
        ]
        if not candidates:
            return None
        _, row, text = max(candidates, key=lambda item: item[0])
        return {
            "user_id": row.user_id,
            "entity_id": row.id,
            "entity_type": "talent",
            "name": row.name or "推荐人才",
            "info": _compact(text, 80) or "可补充研发、专家或人才资质能力",
        }

    if kind == "park":
        rows = (
            await db.execute(select(Park).where(Park.user_id != current_user.id).limit(80))
        ).scalars().all()
        candidates = [
            (
                _score_partner(policy_payload, profile_payload, _profile_text_from_park(row), row.completeness_score),
                row,
                _profile_text_from_park(row),
            )
            for row in rows
        ]
        if not candidates:
            return None
        _, row, text = max(candidates, key=lambda item: item[0])
        return {
            "user_id": row.user_id,
            "entity_id": row.id,
            "entity_type": "park",
            "name": row.name or "推荐园区",
            "info": _compact(text, 80) or "可补充场景、落地和园区组织能力",
        }

    rows = (
        await db.execute(select(Enterprise).where(Enterprise.user_id != current_user.id).limit(120))
    ).scalars().all()
    candidates = [
        (
            _score_partner(policy_payload, profile_payload, _profile_text_from_enterprise(row), row.completeness_score),
            row,
            _profile_text_from_enterprise(row),
        )
        for row in rows
    ]
    if not candidates:
        return None
    _, row, text = max(candidates, key=lambda item: item[0])
    return {
        "user_id": row.user_id,
        "entity_id": row.id,
        "entity_type": "enterprise",
        "name": row.name or "推荐企业",
        "info": _compact(text, 80) or "可补充上下游、场景或项目配套能力",
    }


async def _pick_partner_with_fallback(
    db: AsyncSession,
    current_user: User,
    preferred_kind: str,
    policy: Policy,
    profile: dict[str, Any],
) -> tuple[str, dict[str, Any] | None]:
    kind_order = {
        "park": ["park", "enterprise", "talent"],
        "enterprise": ["enterprise", "talent", "park"],
        "talent": ["talent", "enterprise", "park"],
    }.get(preferred_kind, [preferred_kind, "talent", "enterprise", "park"])
    seen: set[str] = set()
    for kind in kind_order:
        if kind in seen:
            continue
        seen.add(kind)
        partner = await _pick_partner(db, current_user, kind, policy, profile)
        if partner:
            return kind, partner
    return preferred_kind, None


def _type_label(kind: str) -> str:
    return {
        "talent": "企业+人才协同",
        "park": "园区场景协同",
        "enterprise": "上下游联合申报",
    }.get(kind, "联合申报")


def _partner_role(kind: str) -> str:
    return {
        "talent": "补充研发团队、专家背书、成果证明或人才资质材料",
        "park": "补充应用场景、落地空间、园区组织与政策触达材料",
        "enterprise": "补充上下游配套、联合项目、场景验证或产业链协同材料",
    }.get(kind, "补充联合申报所需材料")


def _expected_return(match: MatchResult | None, policy: Policy) -> str:
    amount = match.estimated_amount if match and match.estimated_amount else None
    if amount:
        wan = amount / 10000
        return f"预计可提高申报完整度，测算支持额约 {wan:.0f} 万元"
    details = policy.support_details if isinstance(policy.support_details, dict) else {}
    max_amount = details.get("max_amount") or details.get("amount") or details.get("support_amount")
    if max_amount:
        return f"补齐协同材料后，可争取政策支持：{max_amount}"
    return "提升申报完整度与政策命中率，降低材料退回风险"


def _milestones(kind: str, my_name: str, partner_name: str) -> list[dict[str, str]]:
    return [
        {"step": "确认牵头单位和联合申报边界", "owner": my_name, "eta": "1 天内", "status": "pending"},
        {"step": "双方补齐画像、资质和项目佐证", "owner": "双方", "eta": "3 天内", "status": "pending"},
        {"step": "合并材料包并进入申报中心预审", "owner": partner_name, "eta": "5 天内", "status": "pending"},
    ]


def _opportunity_tags(policy: Policy, partner: dict[str, Any]) -> list[str]:
    return [
        *_extract_tags(_policy_text(policy)),
        f"{META_PARTNER_USER_ID}{partner['user_id']}",
        f"{META_PARTNER_ENTITY_ID}{partner['entity_id']}",
        f"{META_PARTNER_ENTITY_TYPE}{partner['entity_type']}",
        f"{META_POLICY_ID}{policy.id}",
    ]


async def _find_existing_opportunity(
    db: AsyncSession,
    user_id: str,
    match_result_id: str | None,
    policy_title: str,
    partner_name: str,
) -> CollaborationOpportunity | None:
    if match_result_id:
        row = (
            await db.execute(
                select(CollaborationOpportunity).where(
                    CollaborationOpportunity.user_id == user_id,
                    CollaborationOpportunity.match_result_id == match_result_id,
                    CollaborationOpportunity.partner_name == partner_name,
                )
            )
        ).scalar_one_or_none()
        if row:
            return row
    return (
        await db.execute(
            select(CollaborationOpportunity)
            .where(
                CollaborationOpportunity.user_id == user_id,
                CollaborationOpportunity.policy_title == policy_title,
                CollaborationOpportunity.partner_name == partner_name,
            )
            .limit(1)
        )
    ).scalar_one_or_none()


async def refresh_opportunities(db: AsyncSession, current_user: User, limit: int = 10) -> dict[str, int]:
    profile = await _current_profile(db, current_user)
    if not profile:
        raise HTTPException(status_code=400, detail="请先完善当前角色画像，再生成协同申报机会")

    rows = (
        await db.execute(
            select(MatchResult, Policy)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(MatchResult.user_id == current_user.id)
            .order_by(desc(MatchResult.match_score), desc(MatchResult.calculated_at))
            .limit(limit)
        )
    ).all()

    created = 0
    skipped = 0
    scanned = 0
    for match, policy in rows:
        scanned += 1
        if not _needs_collaboration(policy, match):
            skipped += 1
            continue
        kind = _partner_kind(policy, match)
        kind, partner = await _pick_partner_with_fallback(db, current_user, kind, policy, profile)
        if not partner:
            skipped += 1
            continue
        existing = await _find_existing_opportunity(
            db,
            current_user.id,
            match.id,
            clean_policy_title(policy.title, policy.original_text),
            partner["name"],
        )
        if existing:
            skipped += 1
            continue

        level = "strong" if (match.match_score >= 85 or "联合" in _policy_text(policy)) else "normal"
        row = CollaborationOpportunity(
            id=uuid4().hex,
            user_id=current_user.id,
            match_result_id=match.id,
            level=level,
            collab_type=_type_label(kind),
            policy_title=clean_policy_title(policy.title, policy.original_text),
            partner_name=partner["name"],
            partner_info=partner["info"],
            description=f"围绕《{clean_policy_title(policy.title, policy.original_text)}》组织协同申报，建议由我方负责主体材料，合作方补充{_partner_role(kind)}。",
            match_reason=f"政策或缺口中识别到协同关键词；当前匹配分 {match.match_score:.1f}，引入合作方可补齐申报链条。",
            blocker=_compact(_gap_text(match), 100) or "需确认双方材料边界和牵头单位",
            expected_return=_expected_return(match, policy),
            status="suggested",
            status_label="待发起邀请",
            collaboration_mode="consortium" if kind == "enterprise" else "multi_line",
            lead_party=profile["name"],
            my_role="负责申报主体材料、项目基础信息和已有成果证明",
            partner_role=_partner_role(kind),
            consortium_members=[profile["name"], partner["name"]],
            implicit_tags=_opportunity_tags(policy, partner),
            milestones=_milestones(kind, profile["name"], partner["name"]),
            risk_suggestions=["正式提交前需要确认双方授权、材料真实性和官方申报系统要求。"],
            recommended_actions=["先发起协同邀请；对方接受后进入申报中心生成联合材料包。"],
        )
        db.add(row)
        match.collaboration_matches = {
            "opportunity_id": row.id,
            "partner_name": partner["name"],
            "partner_type": partner["entity_type"],
            "status": "suggested",
        }
        created += 1

    await db.commit()
    return {"scanned": scanned, "created": created, "skipped": skipped}


async def _get_owned_opportunity(db: AsyncSession, current_user: User, opportunity_id: str) -> CollaborationOpportunity:
    row = (
        await db.execute(
            select(CollaborationOpportunity).where(
                CollaborationOpportunity.id == opportunity_id,
                CollaborationOpportunity.user_id == current_user.id,
            )
        )
    ).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="协同机会不存在")
    return row


async def _source_opportunity(db: AsyncSession, row: CollaborationOpportunity) -> CollaborationOpportunity | None:
    source_id = _hidden_value(row.implicit_tags, META_SOURCE_OPPORTUNITY_ID)
    if not source_id:
        return None
    return (
        await db.execute(select(CollaborationOpportunity).where(CollaborationOpportunity.id == source_id))
    ).scalar_one_or_none()


async def send_invitation(db: AsyncSession, current_user: User, opportunity_id: str) -> dict[str, Any]:
    row = await _get_owned_opportunity(db, current_user, opportunity_id)
    if row.status == "connected":
        return {"status": row.status, "opportunity_id": row.id}
    if row.status == "invited":
        return {"status": row.status, "opportunity_id": row.id}

    partner_user_id = _hidden_value(row.implicit_tags, META_PARTNER_USER_ID)
    if not partner_user_id:
        raise HTTPException(status_code=400, detail="该协同机会缺少合作方账号，无法发起邀请")

    profile = await _current_profile(db, current_user)
    if not profile:
        raise HTTPException(status_code=400, detail="请先完善当前角色画像")

    row.status = "invited"
    row.status_label = "邀请待回应"

    recipient = (
        await db.execute(
            select(CollaborationOpportunity)
            .where(
                CollaborationOpportunity.user_id == partner_user_id,
                CollaborationOpportunity.policy_title == row.policy_title,
                CollaborationOpportunity.partner_name == profile["name"],
            )
            .limit(1)
        )
    ).scalar_one_or_none()

    if not recipient:
        tags = list(row.implicit_tags or [])
        tags = [tag for tag in tags if not str(tag).startswith(META_PARTNER_USER_ID)]
        tags.extend([f"{META_PARTNER_USER_ID}{current_user.id}", f"{META_SOURCE_OPPORTUNITY_ID}{row.id}"])
        recipient = CollaborationOpportunity(
            id=uuid4().hex,
            user_id=partner_user_id,
            match_result_id=row.match_result_id,
            level=row.level,
            collab_type=row.collab_type,
            policy_title=row.policy_title,
            partner_name=profile["name"],
            partner_info=profile["summary"],
            description=f"{profile['name']} 邀请你围绕《{row.policy_title}》进行协同申报。",
            match_reason=row.match_reason,
            blocker=row.blocker,
            expected_return=row.expected_return,
            status="received",
            status_label="待你回应",
            collaboration_mode=row.collaboration_mode,
            lead_party=row.lead_party,
            my_role=row.partner_role,
            partner_role=row.my_role,
            consortium_members=row.consortium_members,
            implicit_tags=tags,
            milestones=row.milestones,
            risk_suggestions=row.risk_suggestions,
            recommended_actions=["接受后将自动生成联合申报记录，可进入申报中心继续补材料。"],
        )
        db.add(recipient)

    db.add(
        Message(
            user_id=partner_user_id,
            msg_type="collaboration",
            title="收到协同申报邀请",
            content=f"{profile['name']} 邀请你联合申报《{row.policy_title}》，请进入协同申报查看详情。",
            related_entity_type="collaboration",
            related_entity_id=recipient.id,
        )
    )
    await db.commit()
    await db.refresh(row)
    return {"status": row.status, "opportunity_id": row.id, "recipient_opportunity_id": recipient.id}


def _policy_id_from_row(row: CollaborationOpportunity) -> str | None:
    return _hidden_value(row.implicit_tags, META_POLICY_ID)


async def _ensure_application(
    db: AsyncSession,
    user: User,
    opportunity: CollaborationOpportunity,
) -> Application | None:
    policy_id = _policy_id_from_row(opportunity)
    if not policy_id and opportunity.match_result_id:
        match = (
            await db.execute(select(MatchResult).where(MatchResult.id == opportunity.match_result_id))
        ).scalar_one_or_none()
        policy_id = match.policy_id if match else None
    if not policy_id:
        policy_id = (
            await db.execute(select(Policy.id).where(Policy.title == opportunity.policy_title).limit(1))
        ).scalar_one_or_none()
    if not policy_id:
        return None

    profile = await _current_profile(db, user)
    if not profile:
        return None

    existing = (
        await db.execute(
            select(Application)
            .where(
                Application.user_id == user.id,
                Application.entity_id == profile["entity_id"],
                Application.entity_type == profile["entity_type"],
                Application.policy_id == policy_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    app = existing or Application(
        id=uuid4().hex,
        user_id=user.id,
        entity_id=profile["entity_id"],
        entity_type=profile["entity_type"],
        policy_id=policy_id,
        status="draft",
    )
    if not existing:
        db.add(app)
    now = datetime.now(timezone.utc).isoformat()
    app.progress_logs = {
        **(app.progress_logs if isinstance(app.progress_logs, dict) else {}),
        "collaboration": {
            "opportunity_id": opportunity.id,
            "policy_title": opportunity.policy_title,
            "partner_name": opportunity.partner_name,
            "mode": opportunity.collaboration_mode,
            "status": "connected",
        },
        "logs": [
            *((app.progress_logs or {}).get("logs", []) if isinstance(app.progress_logs, dict) else []),
            {
                "time": now,
                "action": "协同申报已建立",
                "message": f"已与 {opportunity.partner_name} 建立《{opportunity.policy_title}》协同申报。",
            },
        ],
    }
    return app


async def _user_by_id(db: AsyncSession, user_id: str | None) -> User | None:
    if not user_id:
        return None
    return (await db.execute(select(User).where(User.id == user_id).limit(1))).scalar_one_or_none()


async def accept_invitation(db: AsyncSession, current_user: User, opportunity_id: str) -> dict[str, Any]:
    row = await _get_owned_opportunity(db, current_user, opportunity_id)
    current_profile = await _current_profile(db, current_user)
    current_name = (current_profile or {}).get("name") or "合作方"
    row.status = "connected"
    row.status_label = "已协同"
    app = await _ensure_application(db, current_user, row)

    source = await _source_opportunity(db, row)
    if source:
        source.status = "connected"
        source.status_label = "已协同"
        source_user = await _user_by_id(db, source.user_id)
        if source_user:
            await _ensure_application(db, source_user, source)
            db.add(
                Message(
                    user_id=source_user.id,
                    msg_type="collaboration",
                    title="协同邀请已接受",
                    content=f"{current_name} 已接受《{row.policy_title}》协同申报邀请，双方可进入申报中心继续推进。",
                    related_entity_type="collaboration",
                    related_entity_id=source.id,
                )
            )

    db.add(
        Message(
            user_id=current_user.id,
            msg_type="collaboration",
            title="协同申报已建立",
            content=f"你已接受《{row.policy_title}》协同申报邀请，可进入申报中心生成材料包。",
            related_entity_type="application",
            related_entity_id=app.id if app else row.id,
        )
    )
    await db.commit()
    return {"status": row.status, "opportunity_id": row.id, "application_id": app.id if app else None}


async def reject_invitation(db: AsyncSession, current_user: User, opportunity_id: str) -> dict[str, Any]:
    row = await _get_owned_opportunity(db, current_user, opportunity_id)
    current_profile = await _current_profile(db, current_user)
    current_name = (current_profile or {}).get("name") or "合作方"
    row.status = "rejected"
    row.status_label = "已拒绝"
    source = await _source_opportunity(db, row)
    if source:
        source.status = "rejected"
        source.status_label = "对方已拒绝"
        db.add(
                Message(
                    user_id=source.user_id,
                    msg_type="collaboration",
                    title="协同邀请被拒绝",
                    content=f"{current_name} 已拒绝《{row.policy_title}》协同申报邀请。",
                    related_entity_type="collaboration",
                    related_entity_id=source.id,
                )
        )
    await db.commit()
    return {"status": row.status, "opportunity_id": row.id}


async def application_id_for_user_opportunity(
    db: AsyncSession,
    current_user: User,
    opportunity: CollaborationOpportunity,
) -> str | None:
    policy_id = _policy_id_from_row(opportunity)
    if not policy_id and opportunity.match_result_id:
        policy_id = (
            await db.execute(select(MatchResult.policy_id).where(MatchResult.id == opportunity.match_result_id))
        ).scalar_one_or_none()
    if not policy_id:
        return None
    profile = await _current_profile(db, current_user)
    if not profile:
        return None
    return (
        await db.execute(
            select(Application.id)
            .where(
                Application.user_id == current_user.id,
                Application.entity_id == profile["entity_id"],
                Application.entity_type == profile["entity_type"],
                Application.policy_id == policy_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
