"""add policy relationships table

Revision ID: g4h5i6j7k8l9
Revises: f3a4b5c6d7e8
Create Date: 2026-05-23 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "g4h5i6j7k8l9"
down_revision: Union[str, None] = "f3a4b5c6d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "policy_relationships",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("source_policy_id", sa.String(length=32), sa.ForeignKey("policies.id"), nullable=False),
        sa.Column("target_policy_id", sa.String(length=32), sa.ForeignKey("policies.id"), nullable=False),
        sa.Column("relationship_type", sa.String(length=20), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_policy_relationships_source_policy_id"), "policy_relationships", ["source_policy_id"])
    op.create_index(op.f("ix_policy_relationships_target_policy_id"), "policy_relationships", ["target_policy_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_policy_relationships_target_policy_id"), table_name="policy_relationships")
    op.drop_index(op.f("ix_policy_relationships_source_policy_id"), table_name="policy_relationships")
    op.drop_table("policy_relationships")
