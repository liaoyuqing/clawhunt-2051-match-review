"""HTTP endpoints for match candidates, review and rerun."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_ai_review_queue, get_audit_recorder
from app.errors import forbidden, not_found
from app.integrations.audit import AuditPort
from app.integrations.gw_queue import AiReviewQueuePort
from app.models import (
    MATCH_STATUS_PENDING,
    Demand,
    Employee,
    MatchCandidate,
    MatchReview,
    MatchRun,
)
from app.schemas import (
    AuditRecordSummary,
    CandidateItem,
    CandidateListResponse,
    EnterpriseBrief,
    ExcludedCombination,
    MatchRunCreate,
    MatchRunResponse,
    OpportunitySummary,
    PenaltyInfo,
    QueueRecordSummary,
    ReviewAction,
    ReviewRequest,
    ReviewResponse,
    ReviewStatus,
    ReviewSummary,
    ScoreBreakdown,
)
from app.services import matching
from app.services.review import load_reviewer, submit_review

router = APIRouter(prefix="/api/match", tags=["match-review"])


def _reviewer_id(request: Request) -> uuid.UUID | None:
    raw = request.headers.get("X-Employee-Id")
    if not raw:
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _list_candidates(
    session: Session,
    run: MatchRun,
    status: ReviewStatus | None,
    limit: int,
    offset: int,
) -> CandidateListResponse:
    conditions = [MatchCandidate.run_id == run.id, MatchCandidate.deleted_at.is_(None)]
    if status is not None:
        conditions.append(MatchCandidate.review_status == status.value)

    total = session.scalar(select(func.count()).select_from(MatchCandidate).where(*conditions)) or 0
    candidates = session.scalars(
        select(MatchCandidate)
        .where(*conditions)
        .order_by(MatchCandidate.total_score.desc(), MatchCandidate.created_at.asc())
        .limit(limit)
        .offset(offset)
    ).unique().all()

    candidate_ids = [candidate.id for candidate in candidates]
    reviews_by_candidate: dict[uuid.UUID, MatchReview] = {}
    if candidate_ids:
        review_rows = session.scalars(
            select(MatchReview)
            .where(MatchReview.candidate_id.in_(candidate_ids), MatchReview.deleted_at.is_(None))
            .order_by(MatchReview.created_at.desc())
        ).all()
        for row in review_rows:
            reviews_by_candidate.setdefault(row.candidate_id, row)

    reviewer_ids = {row.reviewer_employee_id for row in reviews_by_candidate.values()}
    reviewer_names: dict[uuid.UUID, str] = {}
    if reviewer_ids:
        for employee in session.scalars(select(Employee).where(Employee.id.in_(reviewer_ids))).all():
            reviewer_names[employee.id] = employee.name

    items: list[CandidateItem] = []
    for candidate in candidates:
        last = reviews_by_candidate.get(candidate.id)
        last_review = None
        if last is not None:
            last_review = ReviewSummary(
                review_id=last.id,
                action=ReviewAction(last.action),
                reject_reason=last.reject_reason,
                note=last.note,
                reviewer_employee_id=last.reviewer_employee_id,
                reviewer_name=reviewer_names.get(last.reviewer_employee_id),
                reviewer_role=last.reviewer_role,
                reviewed_at=last.created_at,
            )
        items.append(
            CandidateItem(
                match_id=candidate.id,
                run_id=candidate.run_id,
                enterprise=EnterpriseBrief.model_validate(candidate.enterprise),
                breakdown=ScoreBreakdown(
                    industry=candidate.industry_score,
                    scale=candidate.scale_score,
                    region=candidate.region_score,
                    capability=candidate.capability_score,
                    timing=candidate.timing_score,
                    subtotal=(
                        candidate.industry_score
                        + candidate.scale_score
                        + candidate.region_score
                        + candidate.capability_score
                        + candidate.timing_score
                    ),
                ),
                penalty=PenaltyInfo(points=candidate.penalty, reason=candidate.penalty_reason),
                total_score=candidate.total_score,
                reasons=list(candidate.reasons or []),
                review_status=ReviewStatus(candidate.review_status),
                deferred_count=candidate.deferred_count,
                reviewed_at=candidate.reviewed_at,
                last_review=last_review,
            )
        )

    return CandidateListResponse(
        run_id=run.id,
        demand_id=run.demand_id,
        demand_title=run.demand.title,
        demand_status=run.demand.status,
        algorithm_version=run.algorithm_version,
        generated_at=run.created_at,
        total=total,
        returned=len(items),
        items=items,
    )


@router.get("/runs/{run_id}/candidates", response_model=CandidateListResponse)
def list_candidates(
    run_id: uuid.UUID,
    status: Annotated[ReviewStatus | None, Query(description="按复核状态过滤")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    session: Session = Depends(get_db),
) -> CandidateListResponse:
    """Return the candidate list of one run, with breakdown, penalty and reasons."""
    run = session.get(MatchRun, run_id)
    if run is None or run.deleted_at is not None:
        raise not_found("match_run_not_found", "匹配运行不存在。", {"run_id": str(run_id)})
    return _list_candidates(session, run, status, limit, offset)


@router.post("/{match_id}/review", response_model=ReviewResponse)
def review_match(
    match_id: uuid.UUID,
    payload: ReviewRequest,
    request: Request,
    session: Session = Depends(get_db),
    queue: AiReviewQueuePort = Depends(get_ai_review_queue),
    audit: AuditPort = Depends(get_audit_recorder),
) -> ReviewResponse:
    """Adopt, reject or defer one candidate match."""
    outcome = submit_review(
        session,
        match_id=match_id,
        payload=payload,
        reviewer_id=_reviewer_id(request),
        request_id=_request_id(request),
        queue=queue,
        audit=audit,
    )
    opportunity = OpportunitySummary(**outcome.opportunity) if outcome.opportunity else None
    return ReviewResponse(
        review_id=outcome.review_id,
        match_id=outcome.match_id,
        action=ReviewAction(outcome.action),
        match_status=ReviewStatus(outcome.match_status),
        demand_status=outcome.demand_status,
        opportunity=opportunity,
        queue_record=QueueRecordSummary(
            record_id=outcome.queue_result.record_id,
            system=outcome.queue_result.system,
            event=outcome.queue_result.event,
        ),
        audit_log=AuditRecordSummary(
            audit_log_id=outcome.audit_result.audit_log_id,
            system=outcome.audit_result.system,
            action=outcome.audit_result.action,
        ),
        reviewed_at=outcome.reviewed_at,
    )


@router.post("/runs", response_model=MatchRunResponse, status_code=201)
def create_run(
    payload: MatchRunCreate,
    request: Request,
    session: Session = Depends(get_db),
    employee_header: Annotated[str | None, Header(alias="X-Employee-Id")] = None,
) -> MatchRunResponse:
    """Rerun matching for one demand (used by the scheduler and by the tests)."""
    demand = session.get(Demand, payload.demand_id)
    if demand is None or demand.deleted_at is not None:
        raise not_found("demand_not_found", "需求不存在。", {"demand_id": str(payload.demand_id)})
    reviewer = load_reviewer(session, _reviewer_id(request))
    if (
        not reviewer.is_active
        or reviewer.org_id != demand.org_id
        or reviewer.site_id != demand.site_id
    ):
        raise forbidden("employee_not_authorized", "当前员工不能为该需求触发匹配。")

    outcome = matching.create_run(session, demand=demand, actor_id=reviewer.id)
    session.commit()
    return MatchRunResponse(
        run_id=outcome.run_id,
        demand_id=outcome.demand_id,
        algorithm_version=outcome.algorithm_version,
        candidate_count=outcome.candidate_count,
        excluded_count=outcome.excluded_count,
        excluded_combinations=[
            ExcludedCombination(
                demand_id=outcome.demand_id,
                candidate_enterprise_id=enterprise_id,
                reason="rejected_previously",
            )
            for enterprise_id in outcome.excluded_enterprise_ids
        ],
        created_at=outcome.created_at,
    )
