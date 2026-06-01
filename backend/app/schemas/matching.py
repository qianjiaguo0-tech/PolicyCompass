from datetime import datetime

from pydantic import BaseModel, Field


class MatchCalculateRequest(BaseModel):
    entity_type: str
    entity_id: str
    policy_ids: list[str] | None = None
    use_llm_judge: bool = False


class GapItem(BaseModel):
    condition_id: str | None = None
    dimension: str | None = None
    current_value: str | None = None
    required_value: str | None = None
    gap_desc: str | None = None
    suggestion: str | None = None


class MatchResultResponse(BaseModel):
    id: str
    entity_id: str
    entity_type: str
    policy_id: str
    match_score: float
    match_status: str
    estimated_amount: float | None = None
    gap_list: dict | None = None
    growth_path: dict | None = None
    collaboration_matches: dict | None = None
    calculated_at: datetime

    model_config = {"from_attributes": True}


class GapAnalysisBlocker(BaseModel):
    type: str
    severity: str
    dimension: str | None = None
    current_value: str | None = None
    required_value: str | None = None
    gap_desc: str
    suggestion: str | None = None


class GapAnalysisResponse(BaseModel):
    entity_id: str
    enterprise_name: str | None = None
    policy: dict
    status: str
    summary: dict = Field(default_factory=dict)
    blockers: list[GapAnalysisBlocker] = Field(default_factory=list)
    ready_items: list[str] = Field(default_factory=list)
    policy_requirements: dict = Field(default_factory=dict)
    evidence: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(default_factory=list)


class GrowthPathResponse(BaseModel):
    entity_id: str
    current_certifications: list[str] = Field(default_factory=list)
    recommended_path: list[dict] = Field(default_factory=list)
    quick_wins: list[dict] = Field(default_factory=list)
    summary: dict = Field(default_factory=dict)


class RagMatchRequest(BaseModel):
    description: str  # enterprise situation in natural language
    entity_type: str = "enterprise"
    top_k: int = 5


class RagPolicyItem(BaseModel):
    policy_id: str
    title: str
    agency: str
    policy_type: str
    region: str
    match_score: float
    match_reason: str
    key_evidence: list[str] = []
    gaps: list[str] = []
    suggested_actions: list[str] = []
    estimated_amount: str = ""


class RagMatchResponse(BaseModel):
    policies: list[RagPolicyItem]
    summary: str  # overall analysis of the enterprise situation
