from datetime import date, datetime

from pydantic import BaseModel


class AchievementResponse(BaseModel):
    id: str
    enterprise_id: str
    policy_id: str | None = None
    application_id: str | None = None
    achievement_type: str
    title: str
    description: str | None = None
    grant_amount: float | None = None
    granted_at: date | None = None
    evidence: dict | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
