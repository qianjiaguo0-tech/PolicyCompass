"""add homepage stats table and seed

Revision ID: f1a2b3c4d5e6
Revises: c2f1d9b7a001
Create Date: 2026-03-24 12:20:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "c2f1d9b7a001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "homepage_stats",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("total_policies", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("matched_enterprises", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generated_materials", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ai_processing_time_saved_hours", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("success_rate", sa.String(length=20), nullable=False, server_default="0%"),
        sa.Column("top_categories", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    table = sa.table(
        "homepage_stats",
        sa.column("id", sa.String(32)),
        sa.column("total_policies", sa.Integer()),
        sa.column("matched_enterprises", sa.Integer()),
        sa.column("generated_materials", sa.Integer()),
        sa.column("ai_processing_time_saved_hours", sa.Integer()),
        sa.column("success_rate", sa.String(20)),
        sa.column("top_categories", postgresql.JSONB(astext_type=sa.Text())),
    )

    op.bulk_insert(
        table,
        [
            {
                "id": "hps0000000000000000000000000001",
                "total_policies": 10564,
                "matched_enterprises": 1342,
                "generated_materials": 45890,
                "ai_processing_time_saved_hours": 12850,
                "success_rate": "98.5%",
                "top_categories": [
                    {"name": "高新认定", "value": 35},
                    {"name": "专精特新", "value": 25},
                    {"name": "算力补贴", "value": 20},
                    {"name": "人才引进", "value": 15},
                    {"name": "其他", "value": 5},
                ],
            }
        ],
    )


def downgrade() -> None:
    op.drop_table("homepage_stats")
