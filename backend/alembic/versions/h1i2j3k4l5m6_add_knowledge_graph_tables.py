"""add knowledge graph tables

Revision ID: h1i2j3k4l5m6
Revises: g4h5i6j7k8l9
Create Date: 2026-05-26 12:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


revision: str = "h1i2j3k4l5m6"
down_revision: Union[str, None] = "g4h5i6j7k8l9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enable pg_trgm extension for fuzzy name search
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "graph_nodes",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("node_type", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("properties", JSONB, nullable=True, server_default="{}"),
        sa.Column("policy_id", sa.String(length=32), sa.ForeignKey("policies.id"), nullable=True),
        sa.Column("source_type", sa.String(length=20), nullable=False, server_default="extracted"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_graph_nodes_node_type"), "graph_nodes", ["node_type"])
    op.create_index(op.f("ix_graph_nodes_policy_id"), "graph_nodes", ["policy_id"])
    op.create_index(
        "idx_graph_nodes_name_trgm",
        "graph_nodes",
        ["name"],
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.create_index(
        "idx_graph_nodes_properties",
        "graph_nodes",
        ["properties"],
        postgresql_using="gin",
        postgresql_ops={"properties": "jsonb_path_ops"},
    )

    op.create_table(
        "graph_edges",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=32), sa.ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_id", sa.String(length=32), sa.ForeignKey("graph_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_type", sa.String(length=50), nullable=False),
        sa.Column("properties", JSONB, nullable=True, server_default="{}"),
        sa.Column("policy_id", sa.String(length=32), sa.ForeignKey("policies.id"), nullable=True),
        sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("bidirectional", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_graph_edges_source_id"), "graph_edges", ["source_id"])
    op.create_index(op.f("ix_graph_edges_target_id"), "graph_edges", ["target_id"])
    op.create_index(op.f("ix_graph_edges_relationship_type"), "graph_edges", ["relationship_type"])
    op.create_index(op.f("ix_graph_edges_policy_id"), "graph_edges", ["policy_id"])
    op.create_unique_constraint(
        "uq_graph_edges_source_target_type",
        "graph_edges",
        ["source_id", "target_id", "relationship_type"],
    )

    # Seed: insert active policies as graph nodes
    op.execute("""
        INSERT INTO graph_nodes (id, node_type, name, properties, policy_id, source_type)
        SELECT
            id,
            'policy',
            title,
            jsonb_build_object(
                'policy_type', policy_type,
                'level', level,
                'region', region,
                'issuing_authority', issuing_authority,
                'support_domain', support_domain,
                'applicable_target', applicable_target,
                'status', status
            ),
            id,
            'seed'
        FROM policies
        WHERE status = 'active'
        ON CONFLICT DO NOTHING
    """)

    # Seed: migrate existing policy_relationships into graph_edges
    op.execute("""
        INSERT INTO graph_edges (id, source_id, target_id, relationship_type, properties, weight)
        SELECT
            id,
            source_policy_id,
            target_policy_id,
            relationship_type,
            jsonb_build_object('description', description, 'source', 'legacy'),
            1.0
        FROM policy_relationships
        ON CONFLICT (source_id, target_id, relationship_type) DO NOTHING
    """)


def downgrade() -> None:
    op.drop_table("graph_edges")
    op.drop_index("idx_graph_nodes_name_trgm", table_name="graph_nodes")
    op.drop_index("idx_graph_nodes_properties", table_name="graph_nodes")
    op.drop_table("graph_nodes")
