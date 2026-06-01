from datetime import datetime
from uuid import uuid4

from sqlalchemy import ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PolicyRelationship(Base):
    __tablename__ = "policy_relationships"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    source_policy_id: Mapped[str] = mapped_column(String(32), ForeignKey("policies.id"), index=True)
    target_policy_id: Mapped[str] = mapped_column(String(32), ForeignKey("policies.id"), index=True)
    relationship_type: Mapped[str] = mapped_column(String(20))  # prerequisite / complement / upgrade
    description: Mapped[str] = mapped_column(String(500), default="")

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
