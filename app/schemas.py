"""Pydantic request/response models for the match review API."""

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer


def iso_utc(value: datetime) -> str:
    """Serialize a datetime as an ISO-8601 UTC string ending in ``Z``."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


UtcDateTime = Annotated[datetime, PlainSerializer(iso_utc, when_used="json")]


class ReviewAction(str, Enum):
    ADOPT = "adopt"
    REJECT = "reject"
    LATER = "later"


class RejectReason(str, Enum):
    OFF_TOPIC = "off_topic"
    BAD_TIMING = "bad_timing"
    ALREADY_COOPERATING = "already_cooperating"
    OTHER = "other"


class ReviewStatus(str, Enum):
    PENDING = "pending"
    ADOPTED = "adopted"
    REJECTED = "rejected"


class ReviewRequest(BaseModel):
    """Body of ``POST /api/match/{match_id}/review``."""

    model_config = ConfigDict(extra="forbid")

    action: ReviewAction
    reject_reason: RejectReason | None = Field(default=None, description="reject 动作必填")
    note: str | None = Field(default=None, max_length=500)


class MatchRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    demand_id: uuid.UUID


class EnterpriseBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    industry: str
    scale_band: str
    region: str


class ScoreBreakdown(BaseModel):
    industry: int
    scale: int
    region: int
    capability: int
    timing: int
    subtotal: int


class PenaltyInfo(BaseModel):
    points: int
    reason: str | None = None


class ReviewSummary(BaseModel):
    review_id: uuid.UUID
    action: ReviewAction
    reject_reason: RejectReason | None = None
    note: str | None = None
    reviewer_employee_id: uuid.UUID
    reviewer_name: str | None = None
    reviewer_role: str
    reviewed_at: UtcDateTime


class CandidateItem(BaseModel):
    match_id: uuid.UUID
    run_id: uuid.UUID
    enterprise: EnterpriseBrief
    breakdown: ScoreBreakdown
    penalty: PenaltyInfo
    total_score: int
    reasons: list[str]
    review_status: ReviewStatus
    deferred_count: int
    reviewed_at: UtcDateTime | None = None
    last_review: ReviewSummary | None = None


class CandidateListResponse(BaseModel):
    run_id: uuid.UUID
    demand_id: uuid.UUID
    demand_title: str
    demand_status: str
    algorithm_version: str
    generated_at: UtcDateTime
    total: int
    returned: int
    items: list[CandidateItem]


class OpportunitySummary(BaseModel):
    opportunity_id: uuid.UUID
    origin: str
    stage: str
    status: str
    party_a_enterprise_id: uuid.UUID
    party_b_enterprise_id: uuid.UUID
    estimated_amount_cents: int
    created_at: UtcDateTime


class QueueRecordSummary(BaseModel):
    record_id: uuid.UUID
    system: str
    event: str


class AuditRecordSummary(BaseModel):
    audit_log_id: uuid.UUID
    system: str
    action: str


class ReviewResponse(BaseModel):
    review_id: uuid.UUID
    match_id: uuid.UUID
    action: ReviewAction
    match_status: ReviewStatus
    demand_status: str
    opportunity: OpportunitySummary | None = None
    queue_record: QueueRecordSummary
    audit_log: AuditRecordSummary
    reviewed_at: UtcDateTime


class ExcludedCombination(BaseModel):
    demand_id: uuid.UUID
    candidate_enterprise_id: uuid.UUID
    reason: str


class MatchRunResponse(BaseModel):
    run_id: uuid.UUID
    demand_id: uuid.UUID
    algorithm_version: str
    candidate_count: int
    excluded_count: int
    excluded_combinations: list[ExcludedCombination]
    created_at: UtcDateTime


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class HealthResponse(BaseModel):
    status: str
    service: str
    time: UtcDateTime
