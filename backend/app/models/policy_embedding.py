from datetime import datetime
from typing import Optional

from sqlalchemy import ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PolicyEmbedding(Base):
    __tablename__ = "policy_embeddings"

    policy_id: Mapped[str] = mapped_column(String(32), ForeignKey("policies.id"), primary_key=True)
    search_text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(64), index=True)
    embedding_json: Mapped[list[float]] = mapped_column(JSONB)
    embedding_model: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
