"""SQLAlchemy 2.0 models.

Every business table carries the platform ledger columns: id (UUID), org_id,
site_id, created_at, created_by, updated_at, deleted_at (soft delete).
Timestamps are UTC; money is stored as integer cents.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

ROLE_MEMBER_MANAGER = "member_manager"
ROLE_BUSINESS_MANAGER = "business_manager"
ROLE_SUPERVISOR = "supervisor"
ROLE_ALL = (ROLE_MEMBER_MANAGER, ROLE_BUSINESS_MANAGER, ROLE_SUPERVISOR)

DEMAND_STATUS_DRAFT = "draft"
DEMAND_STATUS_MATCHING = "matching"
DEMAND_STATUS_CONNECTING = "connecting"
DEMAND_STATUS_CLOSED = "closed"

MATCH_STATUS_PENDING = "pending"
MATCH_STATUS_ADOPTED = "adopted"
MATCH_STATUS_REJECTED = "rejected"

REVIEW_ACTION_ADOPT = "adopt"
REVIEW_ACTION_REJECT = "reject"
REVIEW_ACTION_LATER = "later"

OPPORTUNITY_ORIGIN_AI_MATCH = "ai_match"
OPPORTUNITY_STAGE_STAFF_FOLLOW_UP = "staff_follow_up"
OPPORTUNITY_STATUS_OPEN = "open"


def now_utc() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class LedgerMixin:
    """Columns shared by every business table."""

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=now_utc, onupdate=now_utc
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Employee(LedgerMixin, Base):
    """平台员工；role 决定其可复核的范围。"""

    __tablename__ = "employees"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Enterprise(LedgerMixin, Base):
    """企业主体（示例数据，全部虚构）。"""

    __tablename__ = "enterprises"

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    industry: Mapped[str] = mapped_column(String(64), nullable=False)
    scale_band: Mapped[str] = mapped_column(String(32), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    capability_tags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)


class Demand(LedgerMixin, Base):
    """需求条目。"""

    __tablename__ = "demands"

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    buyer_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id"), nullable=False, index=True
    )
    owner_employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=DEMAND_STATUS_MATCHING
    )
    budget_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    buyer_enterprise: Mapped[Enterprise] = relationship(
        foreign_keys=[buyer_enterprise_id], lazy="joined"
    )


class MatchRun(LedgerMixin, Base):
    """一次匹配运行；重跑会生成新的 run。"""

    __tablename__ = "match_runs"

    demand_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("demands.id"), nullable=False, index=True
    )
    algorithm_version: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    excluded_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    demand: Mapped[Demand] = relationship(lazy="joined")


class MatchCandidate(LedgerMixin, Base):
    """一条候选组合（match_id 即本表主键）。"""

    __tablename__ = "match_candidates"
    __table_args__ = (UniqueConstraint("run_id", "candidate_enterprise_id", name="uq_match_run_candidate"),)

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("match_runs.id"), nullable=False, index=True
    )
    demand_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("demands.id"), nullable=False, index=True
    )
    candidate_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id"), nullable=False, index=True
    )
    industry_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    scale_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    region_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    capability_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timing_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    penalty: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    penalty_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    reasons: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    review_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MATCH_STATUS_PENDING, index=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deferred_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    enterprise: Mapped[Enterprise] = relationship(lazy="joined")


class MatchReview(LedgerMixin, Base):
    """一次复核动作的留痕。"""

    __tablename__ = "match_reviews"

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("match_candidates.id"), nullable=False, index=True
    )
    demand_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("demands.id"), nullable=False, index=True
    )
    candidate_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reject_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reviewer_employee_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("employees.id"), nullable=False, index=True
    )
    reviewer_role: Mapped[str] = mapped_column(String(32), nullable=False)


class Opportunity(LedgerMixin, Base):
    """采纳后生成的商机。"""

    __tablename__ = "opportunities"
    __table_args__ = (UniqueConstraint("candidate_id", name="uq_opportunity_candidate"),)

    demand_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("demands.id"), nullable=False, index=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("match_candidates.id"), nullable=False, index=True
    )
    origin: Mapped[str] = mapped_column(String(32), nullable=False, default=OPPORTUNITY_ORIGIN_AI_MATCH)
    party_a_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id"), nullable=False
    )
    party_b_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("enterprises.id"), nullable=False
    )
    stage: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OPPORTUNITY_STAGE_STAFF_FOLLOW_UP
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=OPPORTUNITY_STATUS_OPEN
    )
    estimated_amount_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AuditLog(LedgerMixin, Base):
    """审计日志（本地接口桩落库，正式实现替换为 S2-AUDIT 客户端）。"""

    __tablename__ = "audit_logs"

    actor_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


class AiReviewQueueRecord(LedgerMixin, Base):
    """AI 复核队列回写记录（本地接口桩落库，正式实现替换为 S5-GW 客户端）。"""

    __tablename__ = "ai_review_queue_records"

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("match_candidates.id"), nullable=False, index=True
    )
    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("match_reviews.id"), nullable=False, index=True
    )
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
