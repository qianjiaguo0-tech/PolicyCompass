from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ApplicationCreate(BaseModel):
    entity_id: str
    entity_type: str
    policy_id: str


class ApplicationMaterialGenerateRequest(BaseModel):
    entity_id: str
    entity_type: str = "enterprise"
    policy_id: str
    allow_incomplete: bool = False


class ApplicationFormFillRequest(BaseModel):
    entity_id: str | None = None
    entity_type: str = "enterprise"
    attachment_url: str | None = None
    attachment_title: str | None = None


class GeneratedApplicationFile(BaseModel):
    name: str
    file_id: str
    file_type: str
    download_url: str
    local_path: str | None = None
    variant: str | None = None


class ApplicationFormFillResponse(BaseModel):
    application_id: str
    status: str
    message: str
    template_title: str
    template_role: str
    filled_fields_count: int
    pending_fields_count: int
    agent_mode: str | None = None
    confidence: float | None = None
    filled_fields: list[dict] = Field(default_factory=list)
    need_user_confirm_fields: list[dict] = Field(default_factory=list)
    evidence_report: dict | None = None
    generated_files: list[GeneratedApplicationFile]


class ApplicationFormAnalyzeResponse(BaseModel):
    policy_id: str
    template_title: str
    template_role: str
    file_name: str
    source_path: str
    analyzer_mode: str
    summary: str
    section_count: int
    field_count: int
    sections: list[dict[str, Any]] = Field(default_factory=list)
    official_materials_found: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    field_evidence_matrix: dict[str, Any] | None = None
    raw_analysis: dict[str, Any] = Field(default_factory=dict)


class ApplicationResponse(BaseModel):
    id: str
    user_id: str
    entity_id: str
    entity_type: str
    policy_id: str
    status: str
    material_package: dict | None = None
    pre_review_result: dict | None = None
    pre_review_type: str | None = None
    redirect_url: str | None = None
    estimated_review_stage: str | None = None
    estimated_result_date: datetime | None = None
    actual_result: str | None = None
    reject_reason: str | None = None
    result_screenshot_url: str | None = None
    grant_amount: float | None = None
    estimated_amount_min: float | None = None
    estimated_amount_max: float | None = None
    estimated_amount_text: str | None = None
    estimated_amount_confidence: float | None = None
    estimated_amount_explain: dict | None = None
    estimated_amount_version: str | None = None
    progress_logs: dict | None = None
    policy_title: str | None = None
    policy_agency: str | None = None
    policy_amount: str | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FeedbackRequest(BaseModel):
    result: str  # passed / rejected / returned
    reject_reason: str | None = None
    grant_amount: float | None = None


class FieldEvidenceFeedbackRequest(BaseModel):
    field_label: str
    target_id: str | None = None
    status: str
    note: str | None = None
    source_name: str | None = None
    evidence: str | None = None
    material_id: str | None = None
    material_file_name: str | None = None


class PreReviewRequest(BaseModel):
    review_type: str  # ai / expert
