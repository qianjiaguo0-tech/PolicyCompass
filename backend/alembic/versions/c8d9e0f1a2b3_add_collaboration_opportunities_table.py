"""add collaboration opportunities table

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-03-25 18:45:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "c8d9e0f1a2b3"
down_revision: Union[str, None] = "b7c8d9e0f1a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "collaboration_opportunities",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), nullable=False),
        sa.Column("match_result_id", sa.String(length=32), nullable=True),
        sa.Column("level", sa.String(length=20), nullable=False, server_default="normal"),
        sa.Column("collab_type", sa.String(length=50), nullable=False),
        sa.Column("policy_title", sa.String(length=255), nullable=False),
        sa.Column("partner_name", sa.String(length=255), nullable=False),
        sa.Column("partner_info", sa.String(length=255), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("match_reason", sa.Text(), nullable=True),
        sa.Column("blocker", sa.Text(), nullable=True),
        sa.Column("expected_return", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pending_response"),
        sa.Column("status_label", sa.String(length=50), nullable=False, server_default="待响应"),
        sa.Column("collaboration_mode", sa.String(length=30), nullable=True),
        sa.Column("lead_party", sa.String(length=255), nullable=True),
        sa.Column("my_role", sa.String(length=255), nullable=True),
        sa.Column("partner_role", sa.String(length=255), nullable=True),
        sa.Column("consortium_members", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("implicit_tags", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("milestones", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("risk_suggestions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("recommended_actions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["match_result_id"], ["match_results.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_collaboration_opportunities_user_id"), "collaboration_opportunities", ["user_id"], unique=False)

    bind = op.get_bind()
    user_id = bind.execute(sa.text("select id from users where phone=:phone limit 1"), {"phone": "13900000099"}).scalar()
    if not user_id:
        return
    match_result_id = bind.execute(
        sa.text("select id from match_results where user_id=:uid order by match_score desc limit 1"),
        {"uid": user_id},
    ).scalar()

    table = sa.table(
        "collaboration_opportunities",
        sa.column("id", sa.String(32)),
        sa.column("user_id", sa.String(32)),
        sa.column("match_result_id", sa.String(32)),
        sa.column("level", sa.String(20)),
        sa.column("collab_type", sa.String(50)),
        sa.column("policy_title", sa.String(255)),
        sa.column("partner_name", sa.String(255)),
        sa.column("partner_info", sa.String(255)),
        sa.column("description", sa.Text()),
        sa.column("match_reason", sa.Text()),
        sa.column("blocker", sa.Text()),
        sa.column("expected_return", sa.String(255)),
        sa.column("status", sa.String(30)),
        sa.column("status_label", sa.String(50)),
        sa.column("collaboration_mode", sa.String(30)),
        sa.column("lead_party", sa.String(255)),
        sa.column("my_role", sa.String(255)),
        sa.column("partner_role", sa.String(255)),
        sa.column("consortium_members", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("implicit_tags", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("milestones", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("risk_suggestions", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("recommended_actions", postgresql.JSONB(astext_type=sa.Text())),
    )

    op.bulk_insert(
        table,
        [
            {
                "id": "col0000000000000000000000000001",
                "user_id": user_id,
                "match_result_id": match_result_id,
                "level": "strong",
                "collab_type": "上下游联合申报",
                "policy_title": "江苏省智改数转专项 - 需AI视觉检测供应商",
                "partner_name": "某汽车零部件制造有限公司",
                "partner_info": "苏州，年营收2.3亿",
                "description": "甲方正在申报智改数转专项，项目方案需引入AI视觉检测系统，拟与我方共同提交联合材料。",
                "match_reason": "我方工业视觉算法能力与对方产线质检场景高度匹配，可形成可落地联合方案。",
                "blocker": None,
                "expected_return": "技术服务合同 50-80万 + 补贴分成 10-20万",
                "status": "pending_response",
                "status_label": "待响应",
                "collaboration_mode": "single_line",
                "lead_party": "某汽车零部件制造有限公司",
                "my_role": "技术配套方（视觉检测方案）",
                "partner_role": "主申报方（项目牵头）",
                "consortium_members": [],
                "implicit_tags": ["工业视觉", "产线质检", "边缘推理", "苏州制造业"],
                "milestones": [
                    {"step": "确认合作意向与保密协议", "owner": "双方", "eta": "T+2天", "status": "pending"},
                    {"step": "梳理联合申报分工与材料清单", "owner": "双方", "eta": "T+5天", "status": "pending"},
                    {"step": "完成技术方案与预算联审", "owner": "我方", "eta": "T+8天", "status": "pending"},
                    {"step": "提交联合材料并进入受理", "owner": "主申报方", "eta": "T+12天", "status": "pending"},
                ],
                "risk_suggestions": [
                    "需提前锁定现场数据接口，避免方案演示延期",
                    "建议先完成最小可验收POC，提升评审通过率",
                ],
                "recommended_actions": ["发起对接会议", "共享材料清单模板", "确认技术边界与交付里程碑"],
            },
            {
                "id": "col0000000000000000000000000002",
                "user_id": user_id,
                "match_result_id": match_result_id,
                "level": "normal",
                "collab_type": "企业+人才协同",
                "policy_title": "2026苏州市姑苏创新创业领军人才计划",
                "partner_name": "张某某 (CTO)",
                "partner_info": "匹配度88%",
                "description": "拟由企业项目与核心人才双线协同申报，人才线与企业线分别匹配可申报条目。",
                "match_reason": "企业项目成熟度与人才履历互补，可形成多线共振申报结构。",
                "blocker": "需CTO完善个人画像信息（成果转化与社保连续性）",
                "expected_return": "最高 250万资助",
                "status": "needs_info",
                "status_label": "待完善信息",
                "collaboration_mode": "multi_line",
                "lead_party": "XX未来科技有限公司",
                "my_role": "企业申报主体",
                "partner_role": "人才申报主体",
                "consortium_members": [],
                "implicit_tags": ["领军人才", "成果转化", "企业人才联动"],
                "milestones": [
                    {"step": "补全人才画像与证明材料", "owner": "人才方", "eta": "T+3天", "status": "pending"},
                    {"step": "对齐企业与人才申报口径", "owner": "双方", "eta": "T+5天", "status": "pending"},
                    {"step": "提交双线申报材料", "owner": "双方", "eta": "T+10天", "status": "pending"},
                ],
                "risk_suggestions": [
                    "人才线材料完整度不足会影响整体获评概率",
                    "需避免企业线与人才线叙事冲突",
                ],
                "recommended_actions": ["通知CTO完善画像", "复核双线材料一致性"],
            },
            {
                "id": "col0000000000000000000000000003",
                "user_id": user_id,
                "match_result_id": match_result_id,
                "level": "strong",
                "collab_type": "协同平台揭榜挂帅",
                "policy_title": "苏州市人工智能医疗场景应用揭榜挂帅",
                "partner_name": "苏州市某三甲医院",
                "partner_info": "脱敏展示",
                "description": "医院提供脱敏影像数据与试点场景，联合算法方与算力方共同完成揭榜课题。",
                "match_reason": "我方多模态模型能力可直接适配医疗影像场景，并具备项目交付经验。",
                "blocker": None,
                "expected_return": "项目经费 200万 + 优先采购权",
                "status": "pending_response",
                "status_label": "待响应",
                "collaboration_mode": "consortium",
                "lead_party": "苏州市某三甲医院",
                "my_role": "算法联合体成员",
                "partner_role": "场景与数据提供方",
                "consortium_members": ["苏州市某三甲医院", "XX未来科技有限公司", "某算力服务商"],
                "implicit_tags": ["医疗影像", "多模态大模型", "揭榜挂帅", "联合体申报"],
                "milestones": [
                    {"step": "联合体组建与角色确认", "owner": "牵头方", "eta": "T+4天", "status": "pending"},
                    {"step": "数据治理与方案基线评估", "owner": "联合体", "eta": "T+9天", "status": "pending"},
                    {"step": "揭榜材料提交与答辩准备", "owner": "联合体", "eta": "T+15天", "status": "pending"},
                ],
                "risk_suggestions": [
                    "联合体分工边界需前置固化，避免验收责任争议",
                    "医疗数据合规流程需并行推进，防止排期延误",
                ],
                "recommended_actions": ["发起联合体沟通会", "确认数据合规清单", "锁定答辩负责人"],
            },
        ],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_collaboration_opportunities_user_id"), table_name="collaboration_opportunities")
    op.drop_table("collaboration_opportunities")
