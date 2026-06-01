from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.application import Application
from app.models.collaboration_opportunity import CollaborationOpportunity
from app.models.enterprise import Enterprise
from app.models.match_result import MatchResult
from app.models.material import Material
from app.models.park import Park
from app.models.policy import Policy
from app.models.policy_relationship import PolicyRelationship
from app.models.talent import Talent
from app.models.user import User
from app.utils.policy_cleaning import clean_policy_title, is_generic_policy_title


ENTERPRISE_ROLES = {"enterprise", "tech_enterprise", "transform_enterprise", "transformation_enterprise"}


async def _count(db: AsyncSession, model: type) -> int:
    return int((await db.execute(select(func.count()).select_from(model))).scalar() or 0)


async def _count_where(db: AsyncSession, model: type, *conditions) -> int:
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int((await db.execute(stmt)).scalar() or 0)


def _check(key: str, label: str, status: str, summary: str, *, metrics: dict | None = None, actions: list[str] | None = None) -> dict:
    return {
        "key": key,
        "label": label,
        "status": status,
        "summary": summary,
        "metrics": metrics or {},
        "actions": actions or [],
    }


async def _profile_for_user(db: AsyncSession, user: User | None) -> tuple[str | None, str | None, str | None, float | None]:
    if not user:
        return None, None, None, None

    if user.role in ENTERPRISE_ROLES:
        row = (await db.execute(select(Enterprise).where(Enterprise.user_id == user.id).limit(1))).scalar_one_or_none()
        if row:
            return row.id, "enterprise", row.name, float(row.completeness_score or 0.0)
    if user.role == "talent":
        row = (await db.execute(select(Talent).where(Talent.user_id == user.id).limit(1))).scalar_one_or_none()
        if row:
            return row.id, "talent", row.name, float(row.completeness_score or 0.0)
    if user.role == "park":
        row = (await db.execute(select(Park).where(Park.user_id == user.id).limit(1))).scalar_one_or_none()
        if row:
            return row.id, "park", row.name, float(row.completeness_score or 0.0)
    return None, None, None, None


async def pick_diagnostic_user(db: AsyncSession, *, user_id: str | None = None, phone: str | None = None) -> User | None:
    if user_id:
        return (await db.execute(select(User).where(User.id == user_id).limit(1))).scalar_one_or_none()
    if phone:
        return (await db.execute(select(User).where(User.phone == phone).limit(1))).scalar_one_or_none()

    enterprise_user = (
        await db.execute(
            select(User)
            .join(Enterprise, Enterprise.user_id == User.id)
            .where(User.status == "active")
            .order_by(User.created_at.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if enterprise_user:
        return enterprise_user
    return (
        await db.execute(select(User).where(User.status == "active").order_by(User.created_at.asc()).limit(1))
    ).scalar_one_or_none()


async def build_readiness_report(db: AsyncSession, *, current_user: User | None = None) -> dict[str, Any]:
    generated_at = datetime.now(timezone.utc).isoformat()

    users_count = await _count(db, User)
    enterprises_count = await _count(db, Enterprise)
    talents_count = await _count(db, Talent)
    parks_count = await _count(db, Park)
    policies_count = await _count(db, Policy)
    active_policies_count = await _count_where(db, Policy, Policy.status == "active")
    relationships_count = await _count(db, PolicyRelationship)

    policies = (await db.execute(select(Policy))).scalars().all()
    generic_titles = 0
    dirty_titles = 0
    structured_policies = 0
    materialized_policies = 0
    for policy in policies:
        if is_generic_policy_title(policy.title):
            generic_titles += 1
        elif clean_policy_title(policy.title, policy.original_text) != (policy.title or ""):
            dirty_titles += 1
        if any(
            isinstance(value, dict) and bool(value)
            for value in (policy.conditions, policy.prerequisites, policy.materials_required, policy.application_info)
        ):
            structured_policies += 1
        if isinstance(policy.materials_required, dict) and bool(policy.materials_required):
            materialized_policies += 1

    entity_id, entity_type, entity_name, completeness = await _profile_for_user(db, current_user)
    user_match_count = 0
    high_match_count = 0
    material_count = 0
    application_count = 0
    application_with_package_count = 0
    collaboration_count = 0
    if current_user:
        user_match_count = await _count_where(db, MatchResult, MatchResult.user_id == current_user.id)
        high_match_count = await _count_where(db, MatchResult, MatchResult.user_id == current_user.id, MatchResult.match_score >= 80)
        collaboration_count = await _count_where(db, CollaborationOpportunity, CollaborationOpportunity.user_id == current_user.id)
        application_count = await _count_where(db, Application, Application.user_id == current_user.id)
        application_with_package_count = await _count_where(
            db,
            Application,
            Application.user_id == current_user.id,
            Application.material_package.is_not(None),
        )
        if entity_id:
            material_count = await _count_where(
                db,
                Material,
                Material.user_id == current_user.id,
                Material.entity_id == entity_id,
                Material.entity_type == entity_type,
            )

    checks: list[dict] = []
    checks.append(
        _check(
            "database",
            "数据库连接",
            "passed",
            f"数据库可访问，已读取 {users_count} 个用户。",
            metrics={"users": users_count, "enterprises": enterprises_count, "talents": talents_count, "parks": parks_count},
        )
    )

    profile_status = "passed" if entity_id else "blocked"
    checks.append(
        _check(
            "profile",
            "用户画像",
            profile_status,
            f"当前验收用户：{current_user.phone if current_user else '无'}，画像：{entity_name or '未找到'}。",
            metrics={
                "user_id": current_user.id if current_user else None,
                "role": current_user.role if current_user else None,
                "entity_id": entity_id,
                "entity_type": entity_type,
                "completeness": completeness,
            },
            actions=[] if entity_id else ["先登录/注册企业用户，并创建企业画像。"],
        )
    )

    policy_status = "passed" if active_policies_count > 0 else "blocked"
    if active_policies_count > 0 and (dirty_titles or generic_titles):
        policy_status = "warning"
    checks.append(
        _check(
            "policy_library",
            "政策库",
            policy_status,
            f"共 {policies_count} 条政策，活跃 {active_policies_count} 条，脏标题 {dirty_titles} 条，泛标题 {generic_titles} 条。",
            metrics={
                "total": policies_count,
                "active": active_policies_count,
                "dirty_titles": dirty_titles,
                "generic_titles": generic_titles,
            },
            actions=(
                ["执行：venv\\Scripts\\python.exe scripts\\clean_policy_titles.py --dry-run"]
                if dirty_titles
                else ["泛标题需要重新爬取详情页或人工补标题；确认可靠后再用 --fix-generic-title。"]
                if generic_titles
                else []
            ),
        )
    )

    structure_ratio = round((structured_policies / policies_count) * 100, 1) if policies_count else 0.0
    structure_status = "passed" if structured_policies > 0 else "blocked"
    if 0 < structure_ratio < 60:
        structure_status = "warning"
    checks.append(
        _check(
            "policy_structure",
            "政策结构化",
            structure_status,
            f"已结构化 {structured_policies}/{policies_count} 条政策，含材料清单 {materialized_policies} 条。",
            metrics={"structured": structured_policies, "materialized": materialized_policies, "ratio": structure_ratio},
            actions=[] if structured_policies else ["先运行政策结构化脚本，再重新验收。"],
        )
    )

    graph_status = "passed" if relationships_count > 0 else "warning"
    checks.append(
        _check(
            "knowledge_graph",
            "知识图谱",
            graph_status,
            f"政策关系 {relationships_count} 条。",
            metrics={"relationships": relationships_count},
            actions=[] if relationships_count else ["运行政策关系抽取脚本，生成前置/互补/升级关系。"],
        )
    )

    checks.append(
        _check(
            "materials",
            "企业材料",
            "passed" if material_count > 0 else "warning",
            f"当前画像已上传 {material_count} 份材料。",
            metrics={"materials": material_count},
            actions=[] if material_count else ["上传营业执照、项目说明、资质证书、财务/成果证明等基础材料。"],
        )
    )

    match_status = "passed" if user_match_count > 0 else "warning"
    checks.append(
        _check(
            "matching",
            "政策匹配",
            match_status,
            f"当前用户已有 {user_match_count} 条匹配结果，其中高匹配 {high_match_count} 条。",
            metrics={"matches": user_match_count, "high_matches": high_match_count},
            actions=[] if user_match_count else ["在政策广场点击政策匹配，或调用 POST /api/v1/matching/calculate。"],
        )
    )

    llm_enabled = bool(settings.QWEN_API_KEY)
    checks.append(
        _check(
            "agent",
            "申报智能体",
            "passed" if llm_enabled else "blocked",
            f"大模型状态：{'已配置 ' + settings.QWEN_MODEL if llm_enabled else '未配置 QWEN_API_KEY'}。",
            metrics={"llm_enabled": llm_enabled, "model": settings.QWEN_MODEL if llm_enabled else None},
            actions=[] if llm_enabled else ["在 .env 配置 QWEN_API_KEY 后重启后端。"],
        )
    )

    checks.append(
        _check(
            "application",
            "申报闭环",
            "passed" if application_with_package_count > 0 else "warning",
            f"当前用户已有 {application_count} 条申报记录，含材料包 {application_with_package_count} 条。",
            metrics={"applications": application_count, "material_packages": application_with_package_count},
            actions=[] if application_with_package_count else ["从高匹配政策详情进入申报，生成材料清单或材料包。"],
        )
    )

    checks.append(
        _check(
            "collaboration",
            "产业协同",
            "passed" if collaboration_count > 0 else "warning",
            f"当前用户已有 {collaboration_count} 条协同机会。",
            metrics={"opportunities": collaboration_count},
            actions=[] if collaboration_count else ["先完成政策匹配，再在产业协同页点击刷新协同机会。"],
        )
    )

    blocked = sum(1 for item in checks if item["status"] == "blocked")
    warnings = sum(1 for item in checks if item["status"] == "warning")
    passed = sum(1 for item in checks if item["status"] == "passed")
    readiness_score = round((passed / len(checks)) * 100, 1) if checks else 0.0
    overall_status = "blocked" if blocked else "warning" if warnings else "passed"

    next_actions: list[str] = []
    for check in checks:
        for action in check["actions"]:
            if action not in next_actions:
                next_actions.append(action)

    return {
        "generated_at": generated_at,
        "overall_status": overall_status,
        "readiness_score": readiness_score,
        "summary": {
            "passed": passed,
            "warnings": warnings,
            "blocked": blocked,
            "total": len(checks),
        },
        "user": {
            "id": current_user.id if current_user else None,
            "phone": current_user.phone if current_user else None,
            "role": current_user.role if current_user else None,
        },
        "entity": {
            "id": entity_id,
            "type": entity_type,
            "name": entity_name,
            "completeness": completeness,
        },
        "checks": checks,
        "next_actions": next_actions[:8],
    }
