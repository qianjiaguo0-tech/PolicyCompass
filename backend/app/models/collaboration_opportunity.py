from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class CollaborationOpportunity(Base):
    __tablename__ = "collaboration_opportunities"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    match_result_id: Mapped[Optional[str]] = mapped_column(String(32), ForeignKey("match_results.id"), nullable=True)

    level: Mapped[str] = mapped_column(String(20), default="normal")
    collab_type: Mapped[str] = mapped_column(String(50))
    policy_title: Mapped[str] = mapped_column(String(255))
    partner_name: Mapped[str] = mapped_column(String(255))
    partner_info: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    description: Mapped[str] = mapped_column(Text)
    match_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    blocker: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expected_return: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(30), default="pending_response")
    status_label: Mapped[str] = mapped_column(String(50), default="待响应")

    collaboration_mode: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    lead_party: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    my_role: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    partner_role: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    consortium_members: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    implicit_tags: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    milestones: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    risk_suggestions: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    recommended_actions: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
