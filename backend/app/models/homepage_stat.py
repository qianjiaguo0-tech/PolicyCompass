from datetime import datetime
from uuid import uuid4

from sqlalchemy import Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class HomePageStat(Base):
    __tablename__ = "homepage_stats"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    total_policies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_enterprises: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_materials: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ai_processing_time_saved_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_rate: Mapped[str] = mapped_column(String(20), nullable=False, default="0%")
    top_categories: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
