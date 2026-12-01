"""AC3: 被 reject 的候选在重跑匹配时不再出现。"""

import uuid

from sqlalchemy import select

from app.models import DEMAND_STATUS_MATCHING, Demand, MatchReview, now_utc


def _rerun(client, seed, demand_id=None) -> dict:
    response = client.post(
        "/api/match/runs",
        json={"demand_id": str(demand_id or seed.demand.id)},
        headers=seed.headers(seed.owner),
    )
    assert response.status_code == 201, response.text
    return response.json()


def _candidate_names(client, run_id: str) -> list[str]:
    response = client.get("/api/match/runs/%s/candidates" % run_id)
    assert response.status_code == 200, response.text
    return [item["enterprise"]["name"] for item in response.json()["items"]]


def test_rejected_candidate_is_excluded_from_rerun(client, session, seed):
    rejected = seed.candidate("示例乙公司")
    review = client.post(
        "/api/match/%s/review" % rejected.id,
        json={"action": "reject", "reject_reason": "off_topic", "note": "行业方向不匹配"},
        headers=seed.headers(seed.owner),
    )
    assert review.status_code == 200, review.text

    rerun = _rerun(client, seed)
    assert rerun["excluded_count"] == 1
    assert [row["candidate_enterprise_id"] for row in rerun["excluded_combinations"]] == [
        str(seed.enterprises["乙"].id)
    ]
    assert rerun["candidate_count"] == 3

    names = _candidate_names(client, rerun["run_id"])
    assert "示例乙公司" not in names
    assert set(names) == {"示例丙公司", "示例丁公司", "示例戊公司"}

    original = client.get("/api/match/runs/%s/candidates" % seed.run.id).json()
    assert "示例乙公司" in [item["enterprise"]["name"] for item in original["items"]]
    rejected_item = next(i for i in original["items"] if i["enterprise"]["name"] == "示例乙公司")
    assert rejected_item["review_status"] == "rejected"


def test_rejections_accumulate_across_reruns(client, session, seed):
    first = seed.candidate("示例乙公司")
    assert client.post(
        "/api/match/%s/review" % first.id,
        json={"action": "reject", "reject_reason": "bad_timing"},
        headers=seed.headers(seed.owner),
    ).status_code == 200

    run_two = _rerun(client, seed)
    names_two = _candidate_names(client, run_two["run_id"])
    second_id = None
    response = client.get("/api/match/runs/%s/candidates" % run_two["run_id"]).json()
    for item in response["items"]:
        if item["enterprise"]["name"] == "示例丙公司":
            second_id = item["match_id"]
    assert second_id is not None
    assert "示例丙公司" in names_two

    assert client.post(
        "/api/match/%s/review" % second_id,
        json={"action": "reject", "reject_reason": "already_cooperating", "note": "已与兄弟单位合作"},
        headers=seed.headers(seed.owner),
    ).status_code == 200

    run_three = _rerun(client, seed)
    assert run_three["excluded_count"] == 2
    assert run_three["candidate_count"] == 2
    names_three = _candidate_names(client, run_three["run_id"])
    assert names_three == ["示例丁公司", "示例戊公司"] or set(names_three) == {"示例丁公司", "示例戊公司"}
    assert "示例乙公司" not in names_three
    assert "示例丙公司" not in names_three


def test_rejection_filter_is_scoped_to_one_demand(client, session, seed):
    rejected = seed.candidate("示例乙公司")
    assert client.post(
        "/api/match/%s/review" % rejected.id,
        json={"action": "reject", "reject_reason": "off_topic"},
        headers=seed.headers(seed.owner),
    ).status_code == 200

    other_demand = Demand(
        id=uuid.uuid5(uuid.NAMESPACE_URL, "clawhunt-2051/demand-second"),
        org_id=seed.org_id,
        site_id=seed.site_id,
        created_by=seed.owner.id,
        title="示例需求：二期设备扩容",
        buyer_enterprise_id=seed.buyer.id,
        owner_employee_id=seed.owner.id,
        status=DEMAND_STATUS_MATCHING,
        budget_cents=8_000_000,
    )
    session.add(other_demand)
    session.commit()

    rerun = _rerun(client, seed, demand_id=other_demand.id)
    assert rerun["excluded_count"] == 0
    assert rerun["candidate_count"] == 4
    assert "示例乙公司" in _candidate_names(client, rerun["run_id"])


def test_rerun_requires_an_employee_header(client, seed):
    response = client.post("/api/match/runs", json={"demand_id": str(seed.demand.id)})
    assert response.status_code == 401, response.text
    assert response.json()["error"]["code"] == "reviewer_identity_missing"


def test_soft_deleted_review_row_still_excludes_candidate(client, session, seed):
    """过滤锚定候选自身的 review_status，复核记录软删后该组合仍被排除。"""
    rejected = seed.candidate("示例乙公司")
    assert client.post(
        "/api/match/%s/review" % rejected.id,
        json={"action": "reject", "reject_reason": "off_topic", "note": "行业方向不匹配"},
        headers=seed.headers(seed.owner),
    ).status_code == 200

    reviews = session.scalars(
        select(MatchReview).where(MatchReview.candidate_id == rejected.id)
    ).all()
    assert len(reviews) == 1
    reviews[0].deleted_at = now_utc()
    session.commit()

    rerun = _rerun(client, seed)
    assert rerun["excluded_count"] == 1
    assert rerun["candidate_count"] == 3
    assert "示例乙公司" not in _candidate_names(client, rerun["run_id"])
