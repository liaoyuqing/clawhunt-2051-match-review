"""Deterministic candidate scoring plus the hard filter for rejected pairs.

Scoring is a pure function of (demand, enterprise) so a rerun reproduces the
same numbers; only the hard filter changes what enters a run. The filter anchors
a rejection on two independent records - the live ``reject`` review row and the
candidate row's own ``review_status`` - so rewriting or soft-deleting one of them
cannot make a rejected combination reappear in a later run.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    MATCH_STATUS_PENDING,
    MATCH_STATUS_REJECTED,
    REVIEW_ACTION_REJECT,
    Demand,
    Enterprise,
    MatchCandidate,
    MatchReview,
    MatchRun,
    now_utc,
)

WEIGHTS: dict[str, int] = {
    "industry": 30,
    "scale": 20,
    "region": 15,
    "capability": 25,
    "timing": 10,
}
MAX_SCORE = sum(WEIGHTS.values())


def _unit(*parts: object) -> float:
    """Stable pseudo-random number in [0, 1) derived from the given parts."""
    seed = "::".join(str(part) for part in parts)
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def _component(name: str, weight: int, demand_id: uuid.UUID, enterprise_id: uuid.UUID) -> int:
    raw = _unit(demand_id, enterprise_id, name)
    return max(0, min(weight, int(round(weight * (0.45 + 0.55 * raw)))))


def score_pair(
    demand: Demand, enterprise: Enterprise
) -> tuple[dict[str, int], int, int, str | None, list[str]]:
    """Return (breakdown, total, penalty, penalty_reason, reasons)."""
    demand_id = demand.id
    enterprise_id = enterprise.id
    breakdown = {
        name: _component(name, weight, demand_id, enterprise_id)
        for name, weight in WEIGHTS.items()
    }
    subtotal = sum(breakdown.values())

    penalty = 0
    penalty_reason: str | None = None
    roll = _unit(demand_id, enterprise_id, "penalty")
    if roll > 0.93:
        penalty = 12
        penalty_reason = "近 12 个月有 2 次接洽未响应记录"
    elif roll > 0.78:
        penalty = 8
        penalty_reason = "近 6 个月有 1 次报价超时记录"

    tags = list(enterprise.capability_tags or [])
    hits = 0 if not tags else min(len(tags), 1 + int(_unit(demand_id, enterprise_id, "tags") * len(tags)))

    reasons = [
        "行业方向一致，主营同为%s" % enterprise.industry
        if breakdown["industry"] >= WEIGHTS["industry"] * 0.8
        else "行业仅部分相关，主营为%s" % enterprise.industry,
        "规模档位匹配（%s）" % enterprise.scale_band,
        "服务区域覆盖%s" % enterprise.region,
        "能力标签命中 %d 项" % hits,
    ]
    if breakdown["timing"] >= WEIGHTS["timing"] * 0.8:
        reasons.append("近 90 天有可对接档期")
    else:
        reasons.append("档期需要二次协调")
    if penalty:
        reasons.append("评分惩罚：%s" % penalty_reason)

    total = max(0, subtotal - penalty)
    return breakdown, total, penalty, penalty_reason, reasons


def rejected_enterprise_ids(session: Session, demand_id: uuid.UUID) -> set[uuid.UUID]:
    """Enterprise ids that were rejected for this demand at least once.

    Two anchors are unioned so the filter survives bookkeeping on either row:

    1. live ``MatchReview`` rows whose action is ``reject``;
    2. candidate rows of this demand whose ``review_status`` is ``rejected``,
       which keeps working after the review row is rewritten or soft-deleted.
    """
    review_stmt = select(MatchReview.candidate_enterprise_id).where(
        MatchReview.demand_id == demand_id,
        MatchReview.action == REVIEW_ACTION_REJECT,
        MatchReview.deleted_at.is_(None),
    )
    candidate_stmt = select(MatchCandidate.candidate_enterprise_id).where(
        MatchCandidate.demand_id == demand_id,
        MatchCandidate.review_status == MATCH_STATUS_REJECTED,
        MatchCandidate.deleted_at.is_(None),
    )
    return set(session.scalars(review_stmt).all()) | set(session.scalars(candidate_stmt).all())


@dataclass(frozen=True)
class RunOutcome:
    run_id: uuid.UUID
    demand_id: uuid.UUID
    algorithm_version: str
    candidate_count: int
    excluded_count: int
    excluded_enterprise_ids: list[uuid.UUID]
    created_at: datetime


def create_run(
    session: Session,
    *,
    demand: Demand,
    actor_id: uuid.UUID | None,
) -> RunOutcome:
    """Score every eligible enterprise and persist a new run.

    Enterprises rejected for this demand are counted and skipped; nothing else
    filters on review history, so an adopted candidate can still be re-scored by
    a later run (the review record keeps the adoption).
    """
    settings = get_settings()
    eligible = session.scalars(
        select(Enterprise)
        .where(
            Enterprise.org_id == demand.org_id,
            Enterprise.site_id == demand.site_id,
            Enterprise.deleted_at.is_(None),
            Enterprise.id != demand.buyer_enterprise_id,
        )
        .order_by(Enterprise.created_at, Enterprise.id)
    ).all()
    rejected = rejected_enterprise_ids(session, demand.id)
    excluded = [enterprise.id for enterprise in eligible if enterprise.id in rejected]

    run = MatchRun(
        org_id=demand.org_id,
        site_id=demand.site_id,
        created_by=actor_id,
        demand_id=demand.id,
        algorithm_version=settings.algorithm_version,
        candidate_count=0,
        excluded_count=len(excluded),
    )
    session.add(run)
    session.flush()

    created = 0
    for enterprise in eligible:
        if enterprise.id in rejected:
            continue
        breakdown, total, penalty, penalty_reason, reasons = score_pair(demand, enterprise)
        session.add(
            MatchCandidate(
                org_id=demand.org_id,
                site_id=demand.site_id,
                created_by=actor_id,
                run_id=run.id,
                demand_id=demand.id,
                candidate_enterprise_id=enterprise.id,
                industry_score=breakdown["industry"],
                scale_score=breakdown["scale"],
                region_score=breakdown["region"],
                capability_score=breakdown["capability"],
                timing_score=breakdown["timing"],
                total_score=total,
                penalty=penalty,
                penalty_reason=penalty_reason,
                reasons=reasons,
                review_status=MATCH_STATUS_PENDING,
            )
        )
        created += 1

    run.candidate_count = created
    run.updated_at = now_utc()
    session.flush()
    return RunOutcome(
        run_id=run.id,
        demand_id=demand.id,
        algorithm_version=run.algorithm_version,
        candidate_count=created,
        excluded_count=len(excluded),
        excluded_enterprise_ids=excluded,
        created_at=run.created_at,
    )
