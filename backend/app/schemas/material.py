from datetime import date, datetime

from pydantic import BaseModel, Field


class MaterialResponse(BaseModel):
    id: str
    user_id: str
    entity_id: str
    entity_type: str
    category: str
    material_type: str | None = None
    file_name: str
    file_path: str
    file_size: int | None = None
    ocr_content: str | None = None
    extracted_data: dict | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    status: str
    review_status: str | None = None
    review_detail: dict | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class MaterialUploadResponse(BaseModel):
    id: str
    file_name: str
    category: str
    status: str
    review_status: str | None = None
    extracted_data: dict | None = None


class MaterialRouteCandidate(BaseModel):
    material_template_id: str
    material_template_name: str
    material_template_category: str | None = None
    confidence: float
    reason: str = ""


class MaterialBatchRouteItem(BaseModel):
    material_id: str
    file_name: str
    route_status: str
    review_status: str | None = None
    material_template_id: str | None = None
    material_template_name: str | None = None
    material_template_category: str | None = None
    confidence: float = 0.0
    reason: str = ""
    candidates: list[MaterialRouteCandidate] = Field(default_factory=list)


class MaterialBatchRouteResponse(BaseModel):
    uploaded_count: int
    auto_matched_count: int
    needs_confirm_count: int
    unmatched_count: int
    items: list[MaterialBatchRouteItem] = Field(default_factory=list)
    agents: list[dict] = Field(default_factory=list)


class MaterialReviewStatusResponse(BaseModel):
    id: str
    review_status: str
    review_detail: dict | None = None
    extracted_data: dict | None = None
    file_name: str
