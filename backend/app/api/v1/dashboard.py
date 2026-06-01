from collections import defaultdict
from datetime import date, timedelta
import json
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.applications import _estimate_application_amount
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.application import Application
from app.models.enterprise import Enterprise
from app.models.enterprise_achievement import EnterpriseAchievement
from app.models.match_result import MatchResult
from app.models.material import Material
from app.models.message import Message
from app.models.park import Park
from app.models.policy import Policy
from app.models.talent import Talent
from app.models.user import User
from app.models.growth import (
    GrowthConnection as GrowthConnectionModel,
    GrowthNode as GrowthNodeModel,
    GrowthStage as GrowthStageModel,
    GrowthSummary as GrowthSummaryModel,
)
from app.schemas.common import ResponseModel
from app.schemas.dashboard import (
    DashboardOverviewResponse,
    DashboardTask,
    GrowthConnection,
    GrowthNavigatorResponse,
    GrowthNode,
    GrowthStage,
    GrowthSummary,
    TrendDataPoint,
)

router = APIRouter()


def _unique_text(items: list[str], limit: int = 6) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _gap_items(gap_list: Any) -> list[dict[str, Any]]:
    if not isinstance(gap_list, dict):
        return []
    gaps = gap_list.get("gaps")
    if not isinstance(gaps, list):
        return []
    return [gap for gap in gaps if isinstance(gap, dict)]


def _gap_display_text(gap: dict[str, Any]) -> str:
    return str(
        gap.get("gap_desc")
        or gap.get("required_value")
        or gap.get("dimension")
        or gap.get("suggestion")
        or "存在待补充条件"
    )


def _is_material_gap(text: str) -> bool:
    return any(keyword in text for keyword in ["材料", "报告", "证明", "文件", "记录", "制度", "承诺", "清单"])


def _policy_materials(policy: Policy) -> list[str]:
    required = policy.materials_required if isinstance(policy.materials_required, dict) else {}
    templates = required.get("templates")
    if not isinstance(templates, list):
        return []
    names: list[str] = []
    for item in templates:
        if isinstance(item, dict):
            names.append(str(item.get("name") or item.get("material_name") or item.get("description") or ""))
        else:
            names.append(str(item))
    return _unique_text(names, 5)


def _policy_conditions(policy: Policy) -> list[str]:
    conditions = policy.conditions if isinstance(policy.conditions, dict) else {}
    rows: list[Any] = []
    for key in ["required", "hard_requirements", "must", "conditions"]:
        value = conditions.get(key)
        if isinstance(value, list):
            rows.extend(value)
    texts: list[str] = []
    for item in rows:
        if isinstance(item, dict):
            texts.append(str(item.get("description") or item.get("text") or item.get("requirement") or item))
        else:
            texts.append(str(item))
    return _unique_text(texts, 5)


def _material_evidence(materials: list[Material]) -> list[str]:
    evidence: list[str] = []
    for material in materials:
        if material.material_type:
            evidence.append(material.material_type)
        if material.file_name:
            evidence.append(material.file_name)
        data = material.extracted_data if isinstance(material.extracted_data, dict) else {}
        for key in ["normalized_terms", "achievements", "qualifications", "compliance", "technologies"]:
            value = data.get(key)
            if isinstance(value, list):
                evidence.extend([str(v) for v in value])
            elif value:
                evidence.append(str(value))
    return _unique_text(evidence, 8)


def _amount_text(amount: float | None) -> str | None:
    if amount is None or amount <= 0:
        return None
    return f"预计可申报约 {round(float(amount), 2)} 万元"


def _policy_growth_stage(policy: Policy, gaps: list[dict[str, Any]], match_score: float) -> tuple[str, str]:
    text = " ".join(
        [
            policy.title or "",
            policy.policy_type or "",
            policy.support_domain or "",
            policy.department_category or "",
            " ".join(_gap_display_text(gap) for gap in gaps),
        ]
    )
    if any(keyword in text for keyword in ["资质", "认定", "备案", "入库", "专精特新", "高新技术"]):
        return "eligibility", "资质积累"
    if any(keyword in text for keyword in ["材料", "报告", "证明", "制度", "清单", "审计"]):
        return "materials", "材料补齐"
    if match_score >= 80:
        return "application", "优先申报"
    if any(keyword in text for keyword in ["补贴", "资金", "奖励", "补助", "券", "扶持"]):
        return "funding", "资金政策"
    return "application", "政策申报"


def _growth_status(match_score: float) -> str:
    if match_score >= 50:
        return "recommended"
    return "locked"


@router.get("/enterprise/overview", response_model=ResponseModel[DashboardOverviewResponse])
async def get_enterprise_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    today = date.today()
    week_later = today + timedelta(days=7)

    profile_completion = 0.0
    display_name = current_user.phone
    enterprise_for_estimate: Enterprise | None = None
    if current_user.role in ("tech_enterprise", "transform_enterprise"):
        ent = (await db.execute(select(Enterprise).where(Enterprise.user_id == current_user.id))).scalar_one_or_none()
        profile_completion = round(ent.completeness_score, 1) if ent else 0.0
        enterprise_for_estimate = ent
        if ent and ent.name:
            display_name = ent.name
    elif current_user.role == "talent":
        talent = (await db.execute(select(Talent).where(Talent.user_id == current_user.id))).scalar_one_or_none()
        profile_completion = round(talent.completeness_score, 1) if talent else 0.0
        if talent and talent.name:
            display_name = talent.name
    elif current_user.role == "park":
        park = (await db.execute(select(Park).where(Park.user_id == current_user.id))).scalar_one_or_none()
        profile_completion = round(park.completeness_score, 1) if park else 0.0
        if park and park.name:
            display_name = park.name

    open_policies_count = (
        await db.execute(
            select(func.count())
            .select_from(MatchResult)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(
                MatchResult.user_id == current_user.id,
                MatchResult.match_score >= 80,
                Policy.status == "active",
                Policy.apply_end_date.is_not(None),
                Policy.apply_end_date >= today,
                Policy.apply_end_date <= week_later,
            )
        )
    ).scalar() or 0

    processing_statuses = (
        "draft",
        "generating",
        "pre_reviewed",
        "pending_redirect",
        "redirected",
        "estimated_reviewing",
        "reviewing",
    )

    processing_apps = (
        await db.execute(
            select(Application).where(
                Application.user_id == current_user.id,
                Application.status.in_(processing_statuses),
            )
        )
    ).scalars().all()

    policy_ids = {app.policy_id for app in processing_apps if app.policy_id}
    policy_map = {}
    if policy_ids:
        policies = (
            await db.execute(select(Policy).where(Policy.id.in_(policy_ids)))
        ).scalars().all()
        policy_map = {p.id: p for p in policies}

    entity_ids = {app.entity_id for app in processing_apps if app.entity_id}
    enterprise_map = {}
    if entity_ids:
        enterprises = (
            await db.execute(select(Enterprise).where(Enterprise.id.in_(entity_ids)))
        ).scalars().all()
        enterprise_map = {e.id: e for e in enterprises}

    estimated_amount_yuan = 0.0
    for app in processing_apps:
        min_amount = app.estimated_amount_min
        max_amount = app.estimated_amount_max
        if min_amount is None and max_amount is None:
            policy = policy_map.get(app.policy_id) if app.policy_id else None
            enterprise = enterprise_map.get(app.entity_id) if app.entity_id else None
            if enterprise is None:
                enterprise = enterprise_for_estimate
            computed = _estimate_application_amount(app, policy, enterprise)
            if computed:
                min_amount = computed.get("min")
                max_amount = computed.get("max")

        if min_amount is not None and max_amount is not None:
            estimated_amount_yuan += (float(min_amount) + float(max_amount)) / 2.0
        elif min_amount is not None:
            estimated_amount_yuan += float(min_amount)
        elif max_amount is not None:
            estimated_amount_yuan += float(max_amount)

    estimated_amount = estimated_amount_yuan / 10000.0

    highly_matched_count = (
        await db.execute(
            select(func.count()).where(MatchResult.user_id == current_user.id, MatchResult.match_score >= 80)
        )
    ).scalar() or 0

    blocked_policies_count = (
        await db.execute(
            select(func.count()).where(MatchResult.user_id == current_user.id, MatchResult.match_score < 50)
        )
    ).scalar() or 0

    processing_count = len(processing_apps)

    fatal_blocker_count = (
        await db.execute(
            select(func.count()).where(
                MatchResult.user_id == current_user.id,
                MatchResult.match_score < 50,
                MatchResult.gap_list.is_not(None),
            )
        )
    ).scalar() or 0

    fatal_gap = (
        await db.execute(
            select(MatchResult.gap_list)
            .where(
                MatchResult.user_id == current_user.id,
                MatchResult.match_score < 50,
                MatchResult.gap_list.is_not(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    fatal_blocker_reason = "暂无致命卡点"
    if isinstance(fatal_gap, dict):
        if fatal_gap.get("reason"):
            fatal_blocker_reason = str(fatal_gap["reason"])
        elif fatal_gap.get("message"):
            fatal_blocker_reason = str(fatal_gap["message"])
    elif isinstance(fatal_gap, list) and fatal_gap:
        first = fatal_gap[0]
        if isinstance(first, dict):
            fatal_blocker_reason = str(first.get("message") or first.get("reason") or "存在前置条件未满足")
        else:
            fatal_blocker_reason = str(first)

    month_rows = (
        await db.execute(
            select(MatchResult.calculated_at, MatchResult.estimated_amount)
            .where(MatchResult.user_id == current_user.id)
        )
    ).all()
    monthly_sum: dict[int, float] = defaultdict(float)
    for calc_at, amount in month_rows:
        if calc_at is None:
            continue
        monthly_sum[calc_at.month] += float(amount or 0.0)

    trend_data: list[TrendDataPoint] = []
    for i in range(5, -1, -1):
        m = (today.month - i - 1) % 12 + 1
        trend_data.append(TrendDataPoint(month=f"{m}月", subsidies=round(monthly_sum.get(m, 0.0), 2)))

    total_policies = (await db.execute(select(func.count()).select_from(Policy))).scalar() or 0
    matched_enterprises = (await db.execute(select(func.count(distinct(MatchResult.user_id))))).scalar() or 0
    generated_materials = (await db.execute(select(func.count()).select_from(Material))).scalar() or 0

    result_stats = (
        await db.execute(
            select(
                func.count(case((Application.actual_result.is_not(None), 1))).label("reviewed"),
                func.count(case((Application.actual_result == "passed", 1))).label("passed"),
            )
        )
    ).one()
    reviewed_count = int(result_stats.reviewed or 0)
    passed_count = int(result_stats.passed or 0)
    success_rate = "0%"
    if reviewed_count > 0:
        success_rate = f"{(passed_count / reviewed_count) * 100:.1f}%"

    overview = DashboardOverviewResponse(
        displayName=display_name,
        profileCompletion=profile_completion,
        openPoliciesCount=int(open_policies_count),
        estimatedAmount=round(float(estimated_amount), 2),
        amountUnit="万元",
        opcComputeCoupon=0,
        opcModelCoupon=0,
        highlyMatchedCount=int(highly_matched_count),
        blockedPoliciesCount=int(blocked_policies_count),
        processingCount=int(processing_count),
        fatalBlockerCount=int(fatal_blocker_count),
        fatalBlockerReason=fatal_blocker_reason,
        trendData=trend_data,
        total_policies=int(total_policies),
        matched_enterprises=int(matched_enterprises),
        generated_materials=int(generated_materials),
        success_rate=success_rate,
    )
    return ResponseModel(data=overview)


@router.get("/enterprise/tasks", response_model=ResponseModel[list[DashboardTask]])
async def get_enterprise_tasks(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    tasks: list[DashboardTask] = []

    app_rows = (
        await db.execute(
            select(Application)
            .where(Application.user_id == current_user.id)
            .order_by(Application.updated_at.desc())
            .limit(3)
        )
    ).scalars().all()

    policy_ids = {app.policy_id for app in app_rows if app.policy_id}
    policy_title_map: dict[str, str] = {}
    if policy_ids:
        policy_rows = (
            await db.execute(select(Policy.id, Policy.title).where(Policy.id.in_(policy_ids)))
        ).all()
        policy_title_map = {pid: title for pid, title in policy_rows if pid and title}

    for app in app_rows:
        status_map = {
            "draft": "草稿",
            "generating": "材料生成中",
            "pre_reviewed": "已预审",
            "pending_redirect": "待前往申报",
            "redirected": "已前往申报",
            "estimated_reviewing": "预估审核中",
            "reviewing": "审核中",
            "feedback_passed": "已通过",
            "feedback_rejected": "未通过",
            "feedback_returned": "已退回",
        }
        policy_title = policy_title_map.get(app.policy_id or "")
        task_title = policy_title or "政策申报任务"
        tasks.append(
            DashboardTask(
                id=f"app-{app.id}",
                category="申报中心",
                title=task_title,
                summary=f"当前状态：{status_map.get(app.status, app.status)}",
                status=app.status,
                progress=70 if app.status in ("estimated_reviewing", "reviewing") else 40,
                updatedAt=str((app.updated_at or app.created_at).date()),
                actionLabel="查看申报",
                actionPath="/applications",
            )
        )

    blocker = (
        await db.execute(
            select(MatchResult)
            .where(MatchResult.user_id == current_user.id, MatchResult.match_score < 50)
            .order_by(MatchResult.calculated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if blocker:
        reason = "存在前置条件未满足"
        if isinstance(blocker.gap_list, dict):
            reason = str(blocker.gap_list.get("message") or blocker.gap_list.get("reason") or reason)
        tasks.insert(
            0,
            DashboardTask(
                id=f"blocker-{blocker.id}",
                category="画像中心",
                title="补充关键画像信息以解锁政策",
                summary=reason,
                status="blocked",
                progress=10,
                updatedAt=str(blocker.calculated_at.date()),
                actionLabel="去完善",
                actionPath="/profile",
            ),
        )

    msg = (
        await db.execute(
            select(Message)
            .where(Message.user_id == current_user.id, Message.is_read == False)
            .order_by(Message.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if msg:
        tasks.append(
            DashboardTask(
                id=f"msg-{msg.id}",
                category="消息中心",
                title=msg.title,
                summary=(msg.content or "有新消息待处理")[:80],
                status="unread",
                progress=0,
                updatedAt=str(msg.created_at.date()),
                actionLabel="查看消息",
                actionPath="/messages",
            )
        )

    if not tasks:
        tasks = [
            DashboardTask(
                id="bootstrap-profile",
                category="画像中心",
                title="完善画像以提升匹配精准度",
                summary="完善企业/人才基础信息可显著提升政策匹配质量",
                status="todo",
                progress=20,
                updatedAt=str(date.today()),
                actionLabel="去完善",
                actionPath="/profile",
            )
        ]

    return ResponseModel(data=tasks[:4])


@router.get("/enterprise/growth", response_model=ResponseModel[GrowthNavigatorResponse])
async def get_enterprise_growth(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    stage_rows = (
        await db.execute(select(GrowthStageModel).order_by(GrowthStageModel.order_no.asc(), GrowthStageModel.created_at.asc()))
    ).scalars().all()
    node_rows = (
        await db.execute(select(GrowthNodeModel).order_by(GrowthNodeModel.order_no.asc(), GrowthNodeModel.created_at.asc()))
    ).scalars().all()
    conn_rows = (
        await db.execute(
            select(GrowthConnectionModel)
            .order_by(GrowthConnectionModel.order_no.asc(), GrowthConnectionModel.created_at.asc())
        )
    ).scalars().all()
    summary_row = (
        await db.execute(select(GrowthSummaryModel).where(GrowthSummaryModel.scenario == "enterprise_default").limit(1))
    ).scalar_one_or_none()

    node_id_to_code = {n.id: n.code for n in node_rows}

    stages = [
        GrowthStage(id=s.code, title=s.title, period=s.period, bgColor=s.bg_color, width=s.width) for s in stage_rows
    ]
    nodes = []
    for n in node_rows:
        tags: list[str] = []
        conditions: list[str] = []
        if n.tags_json:
            try:
                parsed_tags = json.loads(n.tags_json)
                if isinstance(parsed_tags, list):
                    tags = [str(t) for t in parsed_tags]
            except json.JSONDecodeError:
                tags = []
        if n.conditions_json:
            try:
                parsed_conditions = json.loads(n.conditions_json)
                if isinstance(parsed_conditions, list):
                    conditions = [str(c) for c in parsed_conditions]
            except json.JSONDecodeError:
                conditions = []

        nodes.append(
            GrowthNode(
                id=n.code,
                label=n.label,
                type=n.node_type,
                status=n.status,
                x=n.x,
                y=n.y,
                description=n.description,
                benefit=n.benefit,
                cost=n.cost,
                tags=tags,
                conditions=conditions,
            )
        )

    connections = [
        GrowthConnection(from_node=node_id_to_code.get(c.from_node_id, ""), to_node=node_id_to_code.get(c.to_node_id, ""))
        for c in conn_rows
        if c.from_node_id in node_id_to_code and c.to_node_id in node_id_to_code
    ]

    match_rows = (
        await db.execute(
            select(MatchResult, Policy)
            .join(Policy, MatchResult.policy_id == Policy.id)
            .where(MatchResult.user_id == current_user.id, MatchResult.entity_type == "enterprise")
            .order_by(MatchResult.match_score.desc(), MatchResult.calculated_at.desc())
            .limit(6)
        )
    ).all()
    material_rows = (
        await db.execute(
            select(Material)
            .where(Material.user_id == current_user.id, Material.entity_type == "enterprise", Material.status == "active")
            .order_by(Material.created_at.desc())
        )
    ).scalars().all()
    achievement_rows = (
        await db.execute(
            select(EnterpriseAchievement)
            .where(EnterpriseAchievement.user_id == current_user.id)
        )
    ).scalars().all()
    achieved_policy_ids: set[str] = {a.policy_id for a in achievement_rows if a.policy_id}

    if match_rows:
        material_evidence = _material_evidence(material_rows)
        policy_items: list[dict[str, Any]] = []
        stage_counts: dict[str, int] = defaultdict(int)

        for match, policy in match_rows:
            score = float(match.match_score or 0.0)
            gaps = _gap_items(match.gap_list)
            gap_texts = [_gap_display_text(gap) for gap in gaps]
            stage_id, stage_title = _policy_growth_stage(policy, gaps, score)
            stage_counts[stage_id] += 1

            missing_materials = _unique_text(
                [text for text in gap_texts if _is_material_gap(text)]
                + (_policy_materials(policy) if score < 80 else []),
                6,
            )
            missing_achievements = _unique_text(
                [text for text in gap_texts if not _is_material_gap(text)],
                6,
            )

            completed_evidence: list[str] = []
            if isinstance(match.gap_list, dict):
                evidence = match.gap_list.get("evidence")
                reasons = match.gap_list.get("reasons")
                if isinstance(evidence, list):
                    completed_evidence.extend([str(item) for item in evidence])
                if isinstance(reasons, list):
                    completed_evidence.extend([str(item) for item in reasons[:3]])

            actions = (
                ["进入政策详情复核佐证材料", "材料齐全后生成申报材料"]
                if score >= 80
                else ["优先补齐缺口材料和成果证明", "上传补充材料后重新计算匹配度"]
            )
            if score < 50:
                actions = ["先完善企业画像和关键项目成果", "补齐前置条件后再尝试申报"]

            policy_items.append(
                {
                    "match": match,
                    "policy": policy,
                    "score": score,
                    "stage_id": stage_id,
                    "stage_title": stage_title,
                    "gap_texts": gap_texts,
                    "missing_materials": missing_materials,
                    "missing_achievements": missing_achievements,
                    "completed_evidence": _unique_text(completed_evidence + material_evidence, 8),
                    "actions": actions,
                }
            )

        stage_defs = [
            ("profile", "阶段一：画像底座", "当前企业", "bg-slate-50", 300),
            ("eligibility", "阶段二：资质积累", "动态识别", "bg-emerald-50/50", max(320, stage_counts["eligibility"] * 230 + 120)),
            ("materials", "阶段三：材料补齐", "动态识别", "bg-amber-50/50", max(320, stage_counts["materials"] * 230 + 120)),
            ("application", "阶段四：优先申报", "当前推荐", "bg-blue-50/50", max(360, stage_counts["application"] * 230 + 120)),
            ("funding", "阶段五：资金兑现", "收益跟踪", "bg-indigo-50/50", max(320, stage_counts["funding"] * 230 + 120)),
            ("review", "阶段六：复盘成长", "持续规划", "bg-slate-50", 300),
        ]
        stages = [
            GrowthStage(id=stage_id, title=title, period=period, bgColor=bg_color, width=width)
            for stage_id, title, period, bg_color, width in stage_defs
        ]

        offsets: dict[str, int] = {}
        cursor = 0
        for stage_id, _title, _period, _bg_color, width in stage_defs:
            offsets[stage_id] = cursor
            cursor += width

        nodes = [
            GrowthNode(
                id="profile-foundation",
                label="企业画像与资料底座",
                type="milestone",
                status="completed" if material_rows else "recommended",
                x=offsets["profile"] + 150,
                y=50,
                description="系统根据企业基础信息、已上传材料和政策匹配结果，动态生成当前最优成长路径。",
                benefit="提升政策匹配准确度",
                cost=f"已上传 {len(material_rows)} 份材料" if material_rows else "待上传企业基础资料",
                conditions=_unique_text(material_evidence, 6) or ["上传企业项目、资质、财务、知识产权等材料"],
                completedEvidence=material_evidence,
                actions=["继续完善企业资料", "上传项目成果和资质佐证"],
            )
        ]
        connections = []

        placed_by_stage: dict[str, int] = defaultdict(int)
        y_lanes = [28, 50, 72]
        first_policy_id = ""
        best_stage_first: dict[str, str] = {}

        for item in policy_items:
            match = item["match"]
            policy = item["policy"]
            stage_id = item["stage_id"]
            stage_index = placed_by_stage[stage_id]
            placed_by_stage[stage_id] += 1
            node_id = f"policy-{policy.id}"
            if not first_policy_id:
                first_policy_id = node_id
            best_stage_first.setdefault(stage_id, node_id)

            amount_hint = (
                f"预计可申报约 {round(float(match.estimated_amount), 2)} 万元"
                if match.estimated_amount and match.estimated_amount > 0
                else None
            )
            # If the enterprise has already achieved this policy, mark node as completed.
            is_achieved = policy.id in achieved_policy_ids
            achieved_match = next((a for a in achievement_rows if a.policy_id == policy.id), None)

            node_status = "completed" if is_achieved else _growth_status(item["score"])
            node_description = (
                f"已获得该政策支持（{achieved_match.title if achieved_match else ''}），该阶段已完成。"
                if is_achieved
                else (
                    f"基于当前企业画像和已上传材料，系统对该政策的资格匹配度为 {round(item['score'], 1)}%。"
                    "该节点由政策匹配结果动态生成，可直接查看政策详情并补齐申报佐证。"
                )
            )
            node_benefit = (
                f"已获得资金 {achieved_match.grant_amount:.0f} 万元" if is_achieved and achieved_match and achieved_match.grant_amount
                else f"已获得{achieved_match.achievement_type}" if is_achieved and achieved_match
                else amount_hint or policy.interpretation or "以政策原文支持内容为准"
            )
            node_cost = (
                "已完成申报并获得政策支持"
                if is_achieved
                else (
                    f"待补齐资料 {len(item['missing_materials'])} 项，成果/前置条件 {len(item['missing_achievements'])} 项"
                    if item["missing_materials"] or item["missing_achievements"]
                    else "当前资料基础较完整，建议进入申报材料生成"
                )
            )
            node_completed_evidence = item["completed_evidence"]
            if is_achieved and achieved_match:
                evidence_text = f"已通过申报，获得{achieved_match.title}"
                if achieved_match.grant_amount:
                    evidence_text += f"，金额 {achieved_match.grant_amount:.0f} 万元"
                node_completed_evidence = _unique_text(
                    [evidence_text] + item["completed_evidence"], 8
                )

            nodes.append(
                GrowthNode(
                    id=node_id,
                    label=policy.title[:36],
                    type="policy",
                    status=node_status,
                    x=offsets[stage_id] + 135 + stage_index * 230,
                    y=y_lanes[stage_index % len(y_lanes)],
                    description=node_description,
                    benefit=node_benefit,
                    cost=node_cost,
                    tags=_unique_text([item["stage_title"], match.match_status, policy.policy_type or "", policy.region or ""], 4),
                    conditions=_unique_text(item["gap_texts"] or _policy_conditions(policy), 6),
                    matchScore=round(item["score"], 1),
                    relatedPolicyId=policy.id,
                    estimatedAmount=match.estimated_amount,
                    completedEvidence=node_completed_evidence,
                    missingMaterials=[] if is_achieved else item["missing_materials"],
                    missingAchievements=[] if is_achieved else item["missing_achievements"],
                    actions=["进入政策详情查看成果"] if is_achieved else item["actions"],
                )
            )

        stage_chain = ["eligibility", "materials", "application", "funding"]
        previous_node = "profile-foundation"
        for stage_id in stage_chain:
            next_node = best_stage_first.get(stage_id)
            if next_node:
                connections.append(GrowthConnection(from_node=previous_node, to_node=next_node))
                previous_node = next_node
        for left, right in zip(policy_items, policy_items[1:]):
            if left["stage_id"] == right["stage_id"]:
                connections.append(
                    GrowthConnection(from_node=f"policy-{left['policy'].id}", to_node=f"policy-{right['policy'].id}")
                )

        nodes.append(
            GrowthNode(
                id="growth-review",
                label="申报复盘与下一轮成长",
                type="milestone",
                status="future",
                x=offsets["review"] + 150,
                y=50,
                description="完成本轮申报后，系统会根据新增材料和结果继续推荐下一批政策、资质和补贴。",
                benefit="形成持续申报闭环",
                cost="等待本轮政策推进结果",
                conditions=["记录申报结果", "沉淀新增资质和成果", "重新计算政策匹配"],
            )
        )
        if previous_node:
            connections.append(GrowthConnection(from_node=previous_node, to_node="growth-review"))

        best_match, best_policy = match_rows[0]
        total_amount = sum(float(match.estimated_amount or 0.0) for match, _policy in match_rows)
        summary = GrowthSummary(
            totalEstimatedBenefit=(f"{round(total_amount, 2)} 万元" if total_amount > 0 else "以政策原文为准"),
            currentStage="基于当前企业资料的动态申报规划",
            nextRecommendation=f"优先推进：{best_policy.title[:28]}",
            nextRecommendationNodeId=f"policy-{best_policy.id}",
        )
        return ResponseModel(data=GrowthNavigatorResponse(stages=stages, nodes=nodes, connections=connections, summary=summary))

    if match_rows:
        base_width = sum(stage.width for stage in stages)
        dynamic_width = max(560, len(match_rows) * 230 + 180)
        stages.append(
            GrowthStage(
                id="dynamic-policy",
                title="动态政策机会",
                period="当前画像",
                bgColor="bg-blue-50/50",
                width=dynamic_width,
            )
        )

        material_evidence = _material_evidence(material_rows)
        y_lanes = [24, 50, 76]
        first_dynamic_id = ""
        for idx, (match, policy) in enumerate(match_rows):
            node_id = f"policy-{policy.id}"
            if idx == 0:
                first_dynamic_id = node_id

            gaps = _gap_items(match.gap_list)
            gap_texts = [_gap_display_text(gap) for gap in gaps]
            missing_materials = _unique_text(
                [
                    text
                    for text in gap_texts
                    if _is_material_gap(text)
                ]
                + (_policy_materials(policy) if match.match_score < 80 else []),
                6,
            )
            missing_achievements = _unique_text(
                [text for text in gap_texts if not _is_material_gap(text)],
                6,
            )

            completed_evidence: list[str] = []
            if isinstance(match.gap_list, dict):
                evidence = match.gap_list.get("evidence")
                reasons = match.gap_list.get("reasons")
                if isinstance(evidence, list):
                    completed_evidence.extend([str(item) for item in evidence])
                if isinstance(reasons, list):
                    completed_evidence.extend([str(item) for item in reasons[:3]])
            completed_evidence = _unique_text(completed_evidence + material_evidence, 8)

            if match.match_score >= 80:
                status = "recommended"
                actions = ["查看政策详情并生成申报材料", "复核已上传材料是否覆盖官方材料清单"]
            elif match.match_score >= 50:
                status = "recommended"
                actions = ["优先补齐缺口资料和成果证明", "上传补充素材后重新计算匹配度"]
            else:
                status = "locked"
                actions = ["先完善企业画像和关键项目成果", "补齐前置条件后再尝试申报"]

            conditions = _unique_text(gap_texts or _policy_conditions(policy), 6)
            amount_hint = _amount_text(match.estimated_amount)
            nodes.append(
                GrowthNode(
                    id=node_id,
                    label=policy.title[:36],
                    type="policy",
                    status=status,
                    x=base_width + 140 + idx * 230,
                    y=y_lanes[idx % len(y_lanes)],
                    description=(
                        f"基于当前企业画像和已上传素材，系统对该政策的匹配度为 {round(match.match_score, 1)}%。"
                        "这里汇总了继续申报前需要补齐的资料、成果和前置条件。"
                    ),
                    benefit=amount_hint or policy.interpretation or "以政策原文支持内容为准",
                    cost=(
                        f"待补齐资料 {len(missing_materials)} 项，成果/前置条件 {len(missing_achievements)} 项"
                        if missing_materials or missing_achievements
                        else "当前资料基础较完整，建议进入申报材料生成"
                    ),
                    tags=_unique_text(
                        [
                            match.match_status,
                            policy.policy_type or "",
                            policy.support_domain or "",
                            policy.region or "",
                        ],
                        4,
                    ),
                    conditions=conditions,
                    matchScore=round(float(match.match_score), 1),
                    relatedPolicyId=policy.id,
                    estimatedAmount=match.estimated_amount,
                    completedEvidence=completed_evidence,
                    missingMaterials=missing_materials,
                    missingAchievements=missing_achievements,
                    actions=actions,
                )
            )

        if summary_row and summary_row.next_recommendation_node_id and first_dynamic_id:
            source_code = node_id_to_code.get(summary_row.next_recommendation_node_id)
            if source_code:
                connections.append(GrowthConnection(from_node=source_code, to_node=first_dynamic_id))

    if match_rows:
        best_match, best_policy = match_rows[0]
        total_amount = sum(float(match.estimated_amount or 0.0) for match, _policy in match_rows)
        summary = GrowthSummary(
            totalEstimatedBenefit=(f"{round(total_amount, 2)} 万元" if total_amount > 0 else "以政策原文为准"),
            currentStage="基于当前企业资料的动态申报规划",
            nextRecommendation=f"优先推进：{best_policy.title[:28]}",
            nextRecommendationNodeId=f"policy-{best_policy.id}",
        )
    else:
        summary = GrowthSummary(
            totalEstimatedBenefit=summary_row.total_estimated_benefit if summary_row else "",
            currentStage=summary_row.current_stage if summary_row else "",
            nextRecommendation=summary_row.next_recommendation if summary_row else "",
            nextRecommendationNodeId=(
                node_id_to_code.get(summary_row.next_recommendation_node_id, "") if summary_row else ""
            ),
        )

    data = GrowthNavigatorResponse(stages=stages, nodes=nodes, connections=connections, summary=summary)
    return ResponseModel(data=data)
