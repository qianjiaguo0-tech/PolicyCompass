"""add material review_status fields

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-05-21 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "e2f3a4b5c6d7"
down_revision: Union[str, None] = "d1e2f3a4b5c6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("materials", sa.Column("review_status", sa.String(length=20), nullable=True))
    op.create_index(op.f("ix_materials_review_status"), "materials", ["review_status"])
    op.add_column("materials", sa.Column("review_detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_index(op.f("ix_materials_review_status"), table_name="materials")
    op.drop_column("materials", "review_detail")
    op.drop_column("materials", "review_status")
