"""GET /api/match/runs/{id}/candidates 的返回结构与排序。"""

def test_candidates_contain_breakdown_penalty_and_reasons(client, seed):
    response = client.get("/api/match/runs/%s/candidates" % seed.run.id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["run_id"] == str(seed.run.id)
    assert body["demand_id"] == str(seed.demand.id)
    assert body["demand_title"] == seed.demand.title
    assert body["total"] == 4
    assert body["returned"] == 4

    for item in body["items"]:
        breakdown = item["breakdown"]
        assert set(breakdown) == {"industry", "scale", "region", "capability", "timing", "subtotal"}
        assert breakdown["subtotal"] == (
            breakdown["industry"]
            + breakdown["scale"]
            + breakdown["region"]
            + breakdown["capability"]
            + breakdown["timing"]
        )
        assert 0 <= breakdown["industry"] <= 30
        assert 0 <= breakdown["scale"] <= 20
        assert 0 <= breakdown["region"] <= 15
        assert 0 <= breakdown["capability"] <= 25
        assert 0 <= breakdown["timing"] <= 10
        assert item["total_score"] == breakdown["subtotal"] - item["penalty"]["points"]
        assert isinstance(item["penalty"]["points"], int)
        if item["penalty"]["points"] > 0:
            assert item["penalty"]["reason"]
        assert item["reasons"]
        assert all(isinstance(reason, str) and reason for reason in item["reasons"])
        assert item["review_status"] == "pending"
        assert item["enterprise"]["name"].startswith("示例")

    scores = [item["total_score"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True)


def test_status_filter_returns_only_requested_status(client, session, seed):
    target = seed.candidate("示例乙公司")
    assert client.post(
        "/api/match/%s/review" % target.id,
        json={"action": "adopt"},
        headers=seed.headers(seed.owner),
    ).status_code == 200

    adopted = client.get("/api/match/runs/%s/candidates?status=adopted" % seed.run.id).json()
    assert adopted["total"] == 1
    assert adopted["items"][0]["match_id"] == str(target.id)
    assert adopted["items"][0]["review_status"] == "adopted"
    assert adopted["items"][0]["last_review"]["action"] == "adopt"

    pending = client.get("/api/match/runs/%s/candidates?status=pending" % seed.run.id).json()
    assert pending["total"] == 3


def test_pagination_limits_and_offsets(client, seed):
    first_page = client.get("/api/match/runs/%s/candidates?limit=2&offset=0" % seed.run.id).json()
    second_page = client.get("/api/match/runs/%s/candidates?limit=2&offset=2" % seed.run.id).json()
    assert first_page["total"] == 4
    assert first_page["returned"] == 2
    assert second_page["returned"] == 2
    first_ids = {item["match_id"] for item in first_page["items"]}
    second_ids = {item["match_id"] for item in second_page["items"]}
    assert not (first_ids & second_ids)


def test_unknown_run_returns_404_with_envelope(client):
    response = client.get("/api/match/runs/00000000-0000-0000-0000-000000000000/candidates")
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["error"]["code"] == "match_run_not_found"
    assert set(body["error"].keys()) == {"code", "message", "details"}


def test_invalid_status_filter_returns_422(client, seed):
    response = client.get("/api/match/runs/%s/candidates?status=unknown" % seed.run.id)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "request_validation_failed"


def test_healthz_and_request_id_header(client):
    response = client.get("/healthz", headers={"X-Request-Id": "req-2051"})
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["time"].endswith("Z")
    assert response.headers["X-Request-Id"] == "req-2051"
