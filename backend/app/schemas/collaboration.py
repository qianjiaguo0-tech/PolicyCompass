from datetime import datetime

from pydantic import BaseModel


class CollaborationMilestone(BaseModel):
    step: str
    owner: str | None = None
    eta: str | None = None
    status: str | None = None


class CollaborationOpportunityListItem(BaseModel):
    id: str
    level: str
    type: str
    policyTitle: str
    partnerName: str
    partnerInfo: str | None = None
    description: str
    matchReason: str | None = None
    blocker: str | None = None
    expectedReturn: str
    status: str
    statusLabel: str
    updatedAt: datetime


class CollaborationOpportunityDetail(CollaborationOpportunityListItem):
    collaborationMode: str | None = None
    collaborationModeLabel: str | None = None
    leadParty: str | None = None
    myRole: str | None = None
    partnerRole: str | None = None
    consortiumMembers: list[str] = []
    implicitTags: list[str] = []
    milestones: list[CollaborationMilestone] = []
    riskSuggestions: list[str] = []
    recommendedActions: list[str] = []
    applicationId: str | None = None
