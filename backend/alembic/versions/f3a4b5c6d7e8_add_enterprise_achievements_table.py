"""add enterprise achievements table

Revision ID: f3a4b5c6d7e8
Revises: e2f3a4b5c6d7
Create Date: 2026-05-22 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "f3a4b5c6d7e8"
down_revision: Union[str, None] = "e2f3a4b5c6d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "enterprise_achievements",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=32), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("enterprise_id", sa.String(length=32), sa.ForeignKey("enterprises.id"), nullable=False),
        sa.Column("policy_id", sa.String(length=32), sa.ForeignKey("policies.id"), nullable=True),
        sa.Column("application_id", sa.String(length=32), nullable=True),
        sa.Column("achievement_type", sa.String(length=20), nullable=False, server_default="other"),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("grant_amount", sa.Float(), nullable=True),
        sa.Column("granted_at", sa.Date(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_enterprise_achievements_user_id"), "enterprise_achievements", ["user_id"])
    op.create_index(op.f("ix_enterprise_achievements_enterprise_id"), "enterprise_achievements", ["enterprise_id"])
    op.create_index(op.f("ix_enterprise_achievements_application_id"), "enterprise_achievements", ["application_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_enterprise_achievements_application_id"), table_name="enterprise_achievements")
    op.drop_index(op.f("ix_enterprise_achievements_enterprise_id"), table_name="enterprise_achievements")
    op.drop_index(op.f("ix_enterprise_achievements_user_id"), table_name="enterprise_achievements")
    op.drop_table("enterprise_achievements")
