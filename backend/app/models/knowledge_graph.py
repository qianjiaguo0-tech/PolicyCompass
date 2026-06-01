from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import Boolean, Float, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class GraphNode(Base):
    __tablename__ = "graph_nodes"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    node_type: Mapped[str] = mapped_column(String(50), index=True)
    name: Mapped[str] = mapped_column(String(500))
    properties: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, default=dict)
    policy_id: Mapped[Optional[str]] = mapped_column(String(32), ForeignKey("policies.id"), nullable=True, index=True)
    source_type: Mapped[str] = mapped_column(String(20), default="extracted")

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    outbound_edges = relationship(
        "GraphEdge", foreign_keys="GraphEdge.source_id", back_populates="source_node", lazy="selectin"
    )
    inbound_edges = relationship(
        "GraphEdge", foreign_keys="GraphEdge.target_id", back_populates="target_node", lazy="selectin"
    )


class GraphEdge(Base):
    __tablename__ = "graph_edges"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    source_id: Mapped[str] = mapped_column(String(32), ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    target_id: Mapped[str] = mapped_column(String(32), ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    relationship_type: Mapped[str] = mapped_column(String(50), index=True)
    properties: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, default=dict)
    policy_id: Mapped[Optional[str]] = mapped_column(String(32), ForeignKey("policies.id"), nullable=True, index=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    bidirectional: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())

    source_node = relationship("GraphNode", foreign_keys=[source_id], back_populates="outbound_edges")
    target_node = relationship("GraphNode", foreign_keys=[target_id], back_populates="inbound_edges")
