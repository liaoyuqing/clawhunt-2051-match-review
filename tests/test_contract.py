"""Request contract and documented boundary behaviour."""

from app.models import DEMAND_STATUS_CLOSED, Demand


def test_missing_action_returns_422_envelope(client, seed):
    response = client.post(
        "/api/match/%s/review" % seed.candidate("示例乙公司").id,
        json={"note": "缺少动作"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["error"]["code"] == "request_validation_failed"
    assert isinstance(body["error"]["details"], list)


def test_unknown_field_returns_422(client, seed):
    response = client.post(
        "/api/match/%s/review" % seed.candidate("示例乙公司").id,
        json={"action": "adopt", "extra": 1},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "request_validation_failed"


def test_note_longer_than_500_chars_returns_422(client, seed):
    response = client.post(
        "/api/match/%s/review" % seed.candidate("示例乙公司").id,
        json={"action": "reject", "reject_reason": "other", "note": "详" * 501},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "request_validation_failed"


def test_unknown_match_returns_404(client, seed):
    response = client.post(
        "/api/match/00000000-0000-0000-0000-000000000001/review",
        json={"action": "adopt"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "match_candidate_not_found"


def test_review_on_closed_demand_returns_409(client, session, seed):
    demand = session.get(Demand, seed.demand.id)
    demand.status = DEMAND_STATUS_CLOSED
    session.commit()

    response = client.post(
        "/api/match/%s/review" % seed.candidate("示例乙公司").id,
        json={"action": "reject", "reject_reason": "bad_timing"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "demand_closed"
