"""AC1: adopt 后生成商机，需求条目状态变为 connecting。"""

import uuid

from sqlalchemy import func, select

from app.models import (
    AiReviewQueueRecord,
    AuditLog,
    Demand,
    MatchCandidate,
    MatchReview,
    Opportunity,
)


def test_adopt_creates_opportunity_and_moves_demand_to_connecting(client, session, seed):
    candidate = seed.candidate("示例乙公司")
    response = client.post(
        "/api/match/%s/review" % candidate.id,
        json={"action": "adopt"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["action"] == "adopt"
    assert body["match_status"] == "adopted"
    assert body["demand_status"] == "connecting"
    assert body["reviewed_at"].endswith("Z")

    opportunity_body = body["opportunity"]
    assert opportunity_body is not None
    assert opportunity_body["origin"] == "ai_match"
    assert opportunity_body["stage"] == "staff_follow_up"
    assert opportunity_body["party_a_enterprise_id"] == str(seed.buyer.id)
    assert opportunity_body["party_b_enterprise_id"] == str(seed.enterprises["乙"].id)

    session.expire_all()
    demand = session.get(Demand, seed.demand.id)
    assert demand.status == "connecting"

    stored = session.get(Opportunity, uuid.UUID(opportunity_body["opportunity_id"]))
    assert stored is not None
    assert stored.origin == "ai_match"
    assert stored.stage == "staff_follow_up"
    assert stored.status == "open"
    assert stored.party_a_enterprise_id == seed.buyer.id
    assert stored.party_b_enterprise_id == seed.enterprises["乙"].id
    assert stored.estimated_amount_cents == 12_000_000

    refreshed = session.get(MatchCandidate, candidate.id)
    assert refreshed.review_status == "adopted"

    reviews = session.scalars(
        select(MatchReview).where(MatchReview.candidate_id == candidate.id)
    ).all()
    assert len(reviews) == 1
    assert reviews[0].action == "adopt"
    assert reviews[0].reviewer_employee_id == seed.owner.id
    assert reviews[0].reviewer_role == "member_manager"

    audits = session.scalars(select(AuditLog).where(AuditLog.target_id == candidate.id)).all()
    assert len(audits) == 1
    assert audits[0].action == "match.review.adopt"

    queue_rows = session.scalars(
        select(AiReviewQueueRecord).where(AiReviewQueueRecord.candidate_id == candidate.id)
    ).all()
    assert len(queue_rows) == 1
    assert queue_rows[0].event == "adopt"
    assert queue_rows[0].payload["candidate_enterprise_id"] == str(seed.enterprises["乙"].id)


def test_business_manager_can_adopt(client, session, seed):
    candidate = seed.candidate("示例丙公司")
    response = client.post(
        "/api/match/%s/review" % candidate.id,
        json={"action": "adopt"},
        headers=seed.headers(seed.business_manager),
    )
    assert response.status_code == 200, response.text
    assert response.json()["opportunity"]["origin"] == "ai_match"
    session.expire_all()
    assert session.get(Demand, seed.demand.id).status == "connecting"


def test_supervisor_can_adopt(client, session, seed):
    candidate = seed.candidate("示例丁公司")
    response = client.post(
        "/api/match/%s/review" % candidate.id,
        json={"action": "adopt"},
        headers=seed.headers(seed.supervisor),
    )
    assert response.status_code == 200, response.text
    assert response.json()["match_status"] == "adopted"


def test_second_adopt_on_same_match_is_rejected_with_409(client, session, seed):
    candidate = seed.candidate("示例乙公司")
    headers = seed.headers(seed.owner)
    first = client.post("/api/match/%s/review" % candidate.id, json={"action": "adopt"}, headers=headers)
    assert first.status_code == 200, first.text

    second = client.post("/api/match/%s/review" % candidate.id, json={"action": "adopt"}, headers=headers)
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "match_already_reviewed"

    session.expire_all()
    count = session.scalar(select(func.count()).select_from(Opportunity))
    assert count == 1
