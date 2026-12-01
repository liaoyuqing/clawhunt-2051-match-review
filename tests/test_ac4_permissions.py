"""AC4: 非授权员工复核返回 403。"""

import uuid

from sqlalchemy import func, select

from app.models import AiReviewQueueRecord, AuditLog, Demand, MatchCandidate, Opportunity


def _review_url(seed) -> str:
    return "/api/match/%s/review" % seed.candidate("示例乙公司").id


def _assert_forbidden(response) -> None:
    assert response.status_code == 403, response.text
    body = response.json()
    assert set(body.keys()) == {"error"}
    assert body["error"]["code"] == "reviewer_not_authorized"
    assert body["error"]["message"]


def test_member_manager_who_does_not_own_the_demand_is_forbidden(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers=seed.headers(seed.outsider_member),
    )
    _assert_forbidden(response)
    assert response.json()["error"]["details"]["reviewer_role"] == "member_manager"


def test_supervisor_from_another_org_is_forbidden(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers=seed.headers(seed.other_org_supervisor),
    )
    _assert_forbidden(response)


def test_inactive_employee_is_forbidden(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers=seed.headers(seed.inactive_manager),
    )
    _assert_forbidden(response)


def test_missing_employee_header_is_unauthenticated(client, seed):
    response = client.post(_review_url(seed), json={"action": "adopt"})
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "reviewer_identity_missing"


def test_malformed_employee_header_is_unauthenticated(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers={"X-Employee-Id": "not-a-uuid"},
    )
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "reviewer_identity_missing"


def test_unknown_employee_is_unauthenticated(client, seed):
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers={"X-Employee-Id": str(uuid.uuid4())},
    )
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "reviewer_not_found"


def test_forbidden_review_has_no_side_effects(client, session, seed):
    candidate = seed.candidate("示例乙公司")
    response = client.post(
        _review_url(seed),
        json={"action": "adopt"},
        headers=seed.headers(seed.outsider_member),
    )
    assert response.status_code == 403, response.text

    session.expire_all()
    assert session.scalar(select(func.count()).select_from(Opportunity)) == 0
    assert session.scalar(select(func.count()).select_from(AuditLog)) == 0
    assert session.scalar(select(func.count()).select_from(AiReviewQueueRecord)) == 0
    assert session.get(Demand, seed.demand.id).status == "matching"
    assert session.get(MatchCandidate, candidate.id).review_status == "pending"
