"""Review business rules: adopt, reject, later.

Order of checks: identity (401) -> authorization (403) -> payload validation
(422) -> state machine (409). Authorization runs before payload validation so
an unauthorized employee never learns whether their payload would have been
accepted.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import conflict, forbidden, not_found, unauthenticated, unprocessable
from app.integrations.audit import AuditEvent, AuditPort, AuditRecordResult
from app.integrations.gw_queue import AiReviewQueuePort, QueueWriteRequest, QueueWriteResult
from app.models import (
    DEMAND_STATUS_CLOSED,
    DEMAND_STATUS_CONNECTING,
    MATCH_STATUS_ADOPTED,
    MATCH_STATUS_PENDING,
    MATCH_STATUS_REJECTED,
    OPPORTUNITY_ORIGIN_AI_MATCH,
    OPPORTUNITY_STAGE_STAFF_FOLLOW_UP,
    OPPORTUNITY_STATUS_OPEN,
    ROLE_BUSINESS_MANAGER,
    ROLE_MEMBER_MANAGER,
    ROLE_SUPERVISOR,
    Demand,
    Employee,
    MatchCandidate,
    MatchReview,
    Opportunity,
    now_utc,
)
from app.schemas import RejectReason, ReviewAction, ReviewRequest

TERMINAL_STATUSES = (MATCH_STATUS_ADOPTED, MATCH_STATUS_REJECTED)


@dataclass(frozen=True)
class ReviewOutcome:
    review_id: uuid.UUID
    match_id: uuid.UUID
    action: str
    match_status: str
    demand_status: str
    opportunity: dict | None
    queue_result: QueueWriteResult
    audit_result: AuditRecordResult
    reviewed_at: datetime


def load_reviewer(session: Session, employee_id: uuid.UUID | None) -> Employee:
    """Resolve the acting employee from the request header."""
    if employee_id is None:
        raise unauthenticated(
            "reviewer_identity_missing",
            "请求头 X-Employee-Id 缺失或不是合法的员工标识。",
        )
    employee = session.get(Employee, employee_id)
    if employee is None or employee.deleted_at is not None:
        raise unauthenticated("reviewer_not_found", "当前员工不存在或已删除。")
    return employee


def authorize_reviewer(demand: Demand, reviewer: Employee) -> str:
    """Return the acting role, or raise 403.

    Allowed: the member manager who owns the demand, any business manager, any
    supervisor -- the latter two must belong to the same org and site as the
    demand.
    """
    if not reviewer.is_active:
        raise forbidden("reviewer_not_authorized", "当前员工已停用，不能复核匹配结果。")
    if reviewer.org_id != demand.org_id or reviewer.site_id != demand.site_id:
        raise forbidden(
            "reviewer_not_authorized",
            "当前员工不属于该需求所属的组织与站点，不能复核。",
        )
    if reviewer.role == ROLE_MEMBER_MANAGER and reviewer.id == demand.owner_employee_id:
        return reviewer.role
    if reviewer.role in (ROLE_BUSINESS_MANAGER, ROLE_SUPERVISOR):
        return reviewer.role
    raise forbidden(
        "reviewer_not_authorized",
        "只有需求负责的会员经理、商机经理或主管可以复核该需求。",
        {"reviewer_role": reviewer.role},
    )


def _validate_payload(payload: ReviewRequest) -> None:
    if payload.action is ReviewAction.REJECT:
        if payload.reject_reason is None:
            raise unprocessable(
                "review_reject_reason_required",
                "驳回必须选择原因：off_topic、bad_timing、already_cooperating 或 other。",
                {"field": "reject_reason", "allowed": [reason.value for reason in RejectReason]},
            )
        if payload.reject_reason is RejectReason.OTHER and not (payload.note and payload.note.strip()):
            raise unprocessable(
                "review_note_required",
                "驳回原因为 other 时必须填写 note。",
                {"field": "note"},
            )
        return
    if payload.reject_reason is not None:
        raise unprocessable(
            "reject_reason_not_allowed",
            "只有 reject 动作可以携带 reject_reason。",
            {"field": "reject_reason"},
        )


def load_candidate(session: Session, match_id: uuid.UUID) -> MatchCandidate:
    candidate = session.get(MatchCandidate, match_id)
    if candidate is None or candidate.deleted_at is not None:
        raise not_found("match_candidate_not_found", "候选组合不存在。", {"match_id": str(match_id)})
    return candidate


def submit_review(
    session: Session,
    *,
    match_id: uuid.UUID,
    payload: ReviewRequest,
    reviewer_id: uuid.UUID | None,
    request_id: str | None,
    queue: AiReviewQueuePort,
    audit: AuditPort,
) -> ReviewOutcome:
    candidate = load_candidate(session, match_id)
    demand = session.get(Demand, candidate.demand_id)
    if demand is None or demand.deleted_at is not None:
        raise not_found("demand_not_found", "候选组合对应的需求不存在。")
    reviewer = load_reviewer(session, reviewer_id)
    role = authorize_reviewer(demand, reviewer)
    _validate_payload(payload)

    if candidate.review_status in TERMINAL_STATUSES:
        raise conflict(
            "match_already_reviewed",
            "该候选组合已完成复核，不能再次复核。",
            {"match_status": candidate.review_status},
        )
    if demand.status == DEMAND_STATUS_CLOSED:
        raise conflict("demand_closed", "需求已关闭，不能继续复核。")

    note = payload.note.strip() if payload.note else None
    now = now_utc()
    review = MatchReview(
        org_id=demand.org_id,
        site_id=demand.site_id,
        created_by=reviewer.id,
        candidate_id=candidate.id,
        demand_id=demand.id,
        candidate_enterprise_id=candidate.candidate_enterprise_id,
        action=payload.action.value,
        reject_reason=payload.reject_reason.value if payload.reject_reason else None,
        note=note,
        reviewer_employee_id=reviewer.id,
        reviewer_role=role,
    )
    session.add(review)

    opportunity_payload: dict | None = None
    if payload.action is ReviewAction.ADOPT:
        existing = session.scalar(select(Opportunity).where(Opportunity.candidate_id == candidate.id))
        if existing is not None:
            raise conflict("opportunity_exists", "该候选组合已生成商机。")
        candidate.review_status = MATCH_STATUS_ADOPTED
        candidate.reviewed_at = now
        opportunity = Opportunity(
            org_id=demand.org_id,
            site_id=demand.site_id,
            created_by=reviewer.id,
            demand_id=demand.id,
            candidate_id=candidate.id,
            origin=OPPORTUNITY_ORIGIN_AI_MATCH,
            party_a_enterprise_id=demand.buyer_enterprise_id,
            party_b_enterprise_id=candidate.candidate_enterprise_id,
            stage=OPPORTUNITY_STAGE_STAFF_FOLLOW_UP,
            status=OPPORTUNITY_STATUS_OPEN,
            estimated_amount_cents=demand.budget_cents,
        )
        session.add(opportunity)
        session.flush()
        demand.status = DEMAND_STATUS_CONNECTING
        demand.updated_at = now
        opportunity_payload = {
            "opportunity_id": str(opportunity.id),
            "origin": opportunity.origin,
            "stage": opportunity.stage,
            "status": opportunity.status,
            "party_a_enterprise_id": str(opportunity.party_a_enterprise_id),
            "party_b_enterprise_id": str(opportunity.party_b_enterprise_id),
            "estimated_amount_cents": opportunity.estimated_amount_cents,
            "created_at": opportunity.created_at,
        }
    elif payload.action is ReviewAction.REJECT:
        candidate.review_status = MATCH_STATUS_REJECTED
        candidate.reviewed_at = now
    else:
        candidate.review_status = MATCH_STATUS_PENDING
        candidate.deferred_count += 1
        candidate.reviewed_at = now

    candidate.updated_at = now
    session.flush()

    queue_result = queue.write_back(
        QueueWriteRequest(
            candidate_id=candidate.id,
            review_id=review.id,
            event=payload.action.value,
            org_id=demand.org_id,
            site_id=demand.site_id,
            actor_id=reviewer.id,
            payload={
                "match_id": str(candidate.id),
                "run_id": str(candidate.run_id),
                "demand_id": str(demand.id),
                "candidate_enterprise_id": str(candidate.candidate_enterprise_id),
                "action": payload.action.value,
                "reject_reason": review.reject_reason,
                "note": note,
                "reviewer_employee_id": str(reviewer.id),
            },
        )
    )
    audit_result = audit.record(
        AuditEvent(
            action="match.review.%s" % payload.action.value,
            target_type="match_candidate",
            target_id=candidate.id,
            org_id=demand.org_id,
            site_id=demand.site_id,
            actor_id=reviewer.id,
            request_id=request_id,
            detail={
                "demand_id": str(demand.id),
                "run_id": str(candidate.run_id),
                "candidate_enterprise_id": str(candidate.candidate_enterprise_id),
                "action": payload.action.value,
                "reject_reason": review.reject_reason,
                "note": note,
                "reviewer_role": role,
            },
        )
    )
    session.commit()

    return ReviewOutcome(
        review_id=review.id,
        match_id=candidate.id,
        action=payload.action.value,
        match_status=candidate.review_status,
        demand_status=demand.status,
        opportunity=opportunity_payload,
        queue_result=queue_result,
        audit_result=audit_result,
        reviewed_at=now,
    )
