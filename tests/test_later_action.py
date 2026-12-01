"""later：保留在待复核列表，不生成商机，不改需求状态。"""

from sqlalchemy import func, select

from app.models import Demand, MatchCandidate, MatchReview, Opportunity


def test_later_keeps_candidate_pending(client, session, seed):
    candidate = seed.candidate("示例戊公司")
    response = client.post(
        "/api/match/%s/review" % candidate.id,
        json={"action": "later", "note": "下周再确认"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["action"] == "later"
    assert body["match_status"] == "pending"
    assert body["opportunity"] is None
    assert body["demand_status"] == "matching"

    session.expire_all()
    refreshed = session.get(MatchCandidate, candidate.id)
    assert refreshed.review_status == "pending"
    assert refreshed.deferred_count == 1
    assert session.get(Demand, seed.demand.id).status == "matching"
    assert session.scalar(select(func.count()).select_from(Opportunity)) == 0

    listing = client.get("/api/match/runs/%s/candidates" % seed.run.id).json()
    item = next(i for i in listing["items"] if i["match_id"] == str(candidate.id))
    assert item["review_status"] == "pending"
    assert item["deferred_count"] == 1
    assert item["last_review"]["action"] == "later"
    assert item["last_review"]["note"] == "下周再确认"

    reviews = session.scalars(select(MatchReview).where(MatchReview.candidate_id == candidate.id)).all()
    assert len(reviews) == 1
    assert reviews[0].action == "later"


def test_later_twice_increments_deferred_count(client, session, seed):
    candidate = seed.candidate("示例戊公司")
    for expected in (1, 2):
        response = client.post(
            "/api/match/%s/review" % candidate.id,
            json={"action": "later"},
            headers=seed.headers(seed.owner),
        )
        assert response.status_code == 200, response.text
        session.expire_all()
        assert session.get(MatchCandidate, candidate.id).deferred_count == expected

    adopt = client.post(
        "/api/match/%s/review" % candidate.id,
        json={"action": "adopt"},
        headers=seed.headers(seed.owner),
    )
    assert adopt.status_code == 200, adopt.text
    assert adopt.json()["match_status"] == "adopted"
