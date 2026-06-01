from datetime import datetime
from typing import Optional
from uuid import uuid4

from sqlalchemy import Date, Float, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EnterpriseAchievement(Base):
    __tablename__ = "enterprise_achievements"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("users.id"), index=True)
    enterprise_id: Mapped[str] = mapped_column(String(32), ForeignKey("enterprises.id"), index=True)
    policy_id: Mapped[Optional[str]] = mapped_column(String(32), ForeignKey("policies.id"), nullable=True)
    application_id: Mapped[Optional[str]] = mapped_column(String(32), index=True, nullable=True)

    achievement_type: Mapped[str] = mapped_column(String(20), default="other")  # qualification / funding / certification / filing / other
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    grant_amount: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    granted_at: Mapped[Optional[datetime]] = mapped_column(Date, nullable=True)

    evidence: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
