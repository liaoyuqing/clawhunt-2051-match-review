"""AC2: reject 未选原因，或选 other 未填 note，返回 422。"""

from sqlalchemy import func, select

from app.models import AiReviewQueueRecord, AuditLog, Demand, MatchCandidate, Opportunity


def _review_url(seed) -> str:
    return "/api/match/%s/review" % seed.candidate("示例乙公司").id


def _assert_error(body: dict, code: str) -> None:
    assert set(body.keys()) == {"error"}
    assert set(body["error"].keys()) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert body["error"]["message"]


def test_reject_without_reason_returns_422(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "reject"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    _assert_error(response.json(), "review_reject_reason_required")
    assert response.json()["error"]["details"]["field"] == "reject_reason"


def test_reject_other_without_note_returns_422(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "reject", "reject_reason": "other"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    _assert_error(response.json(), "review_note_required")


def test_reject_other_with_blank_note_returns_422(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "reject", "reject_reason": "other", "note": "   "},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    _assert_error(response.json(), "review_note_required")


def test_reject_with_unknown_reason_returns_422(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "reject", "reject_reason": "not_a_reason"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    _assert_error(response.json(), "request_validation_failed")


def test_adopt_with_reject_reason_returns_422(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt", "reject_reason": "off_topic"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 422, response.text
    _assert_error(response.json(), "reject_reason_not_allowed")


def test_valid_reject_marks_candidate_without_creating_opportunity(client, session, seed):
    candidate = seed.candidate("示例乙公司")
    response = client.post(
        _review_url(seed),
        json={"action": "reject", "reject_reason": "off_topic", "note": "行业方向不匹配"},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["match_status"] == "rejected"
    assert body["opportunity"] is None
    assert body["demand_status"] == "matching"
    assert body["queue_record"]["event"] == "reject"
    assert body["audit_log"]["action"] == "match.review.reject"

    session.expire_all()
    assert session.get(Demand, seed.demand.id).status == "matching"
    assert session.get(MatchCandidate, candidate.id).review_status == "rejected"
    assert session.scalar(select(func.count()).select_from(Opportunity)) == 0


def test_rejected_requests_write_no_audit_or_queue_rows(client, session, seed):
    headers = seed.headers(seed.owner)
    for payload in (
        {"action": "reject"},
        {"action": "reject", "reject_reason": "other"},
        {"action": "adopt", "reject_reason": "off_topic"},
    ):
        response = client.post(_review_url(seed), json=payload, headers=headers)
        assert response.status_code == 422, response.text

    session.expire_all()
    assert session.scalar(select(func.count()).select_from(AuditLog)) == 0
    assert session.scalar(select(func.count()).select_from(AiReviewQueueRecord)) == 0
    assert session.scalar(select(func.count()).select_from(Opportunity)) == 0
    assert session.get(MatchCandidate, seed.candidate("示例乙公司").id).review_status == "pending"
