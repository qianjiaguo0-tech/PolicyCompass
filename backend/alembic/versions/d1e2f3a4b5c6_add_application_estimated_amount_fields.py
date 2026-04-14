"""add application estimated amount fields

Revision ID: d1e2f3a4b5c6
Revises: c8d9e0f1a2b3
Create Date: 2026-04-14 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d1e2f3a4b5c6"
down_revision: Union[str, None] = "c8d9e0f1a2b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("applications", sa.Column("estimated_amount_min", sa.Float(), nullable=True))
    op.add_column("applications", sa.Column("estimated_amount_max", sa.Float(), nullable=True))
    op.add_column("applications", sa.Column("estimated_amount_text", sa.String(length=100), nullable=True))
    op.add_column("applications", sa.Column("estimated_amount_confidence", sa.Float(), nullable=True))
    op.add_column("applications", sa.Column("estimated_amount_explain", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("applications", sa.Column("estimated_amount_version", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("applications", "estimated_amount_version")
    op.drop_column("applications", "estimated_amount_explain")
    op.drop_column("applications", "estimated_amount_confidence")
    op.drop_column("applications", "estimated_amount_text")
    op.drop_column("applications", "estimated_amount_max")
    op.drop_column("applications", "estimated_amount_min")
