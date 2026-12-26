def start(client, claim_id="CLM-1001"):
    return client.post(f"/api/claims/{claim_id}/start")


def release(client, claim_id="CLM-1001"):
    return client.post(
        f"/api/claims/{claim_id}/release", json={"error": "The model timed out"}
    )


def decide(client, claim_id, decision, payout):
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": decision,
            "payout": payout,
            "reason": "Covered.",
            "policy_section": "3. Trip Delay",
        },
    )


def todos(*statuses):
    return {
        "todos": [
            {"content": f"Work CLM-100{i}", "status": s}
            for i, s in enumerate(statuses, 1)
        ]
    }


def test_no_run_yet(client):
    response = client.get("/api/runs/latest")
    assert response.status_code == 200
    assert response.json() is None


def test_a_run_with_its_todos_and_summary(client):
    run = client.post("/api/runs", json={"cap": 5}).json()
    assert (run["cap"], run["todos"], run["summary"]) == (5, [], None)
    path = f"/api/runs/{run['run_id']}"
    client.put(f"{path}/todos", json=todos("pending", "pending"))
    second = todos("completed", "left_for_handler", "in_progress")
    assert client.put(f"{path}/todos", json=second).status_code == 200
    client.post(f"{path}/finish", json={"summary": "Worked three claims."})

    latest = client.get("/api/runs/latest").json()
    assert latest["run_id"] == run["run_id"]
    assert latest["todos"] == second["todos"]
    assert latest["summary"] == "Worked three claims."
    assert latest["finished_at"]


def test_latest_run_is_the_newest(client):
    client.post("/api/runs", json={"cap": 0})
    newest = client.post("/api/runs", json={"cap": 2}).json()
    assert client.get("/api/runs/latest").json()["run_id"] == newest["run_id"]


def test_todos_are_checked(client):
    run_id = client.post("/api/runs", json={"cap": 0}).json()["run_id"]
    bad = client.put(f"/api/runs/{run_id}/todos", json=todos("skipped"))
    assert bad.status_code == 422
    assert client.put("/api/runs/999/todos", json=todos("pending")).status_code == 404
    response = client.post("/api/runs/999/finish", json={"summary": "x"})
    assert response.status_code == 404
    assert client.post("/api/runs", json={"cap": -1}).status_code == 422


def test_a_claim_failing_twice_is_left_for_a_handler(client):
    start(client)
    claim = release(client).json()
    assert (claim["status"], claim["attempts"]) == ("waiting", 1)
    start(client)
    claim = release(client).json()
    assert (claim["status"], claim["attempts"]) == ("needs_handler", 2)
    assert start(client).status_code == 409
    steps = client.get("/api/claims/CLM-1001/steps").json()
    assert [(s["kind"], s["content"]) for s in steps] == [
        ("error", "The model timed out"),
        ("error", "The model timed out"),
    ]


def test_release_only_a_claim_in_progress(client):
    assert release(client).status_code == 409
    start(client)
    decide(client, "CLM-1001", "decline", 0)
    assert release(client).status_code == 409


def test_a_run_leaves_claims_in_progress_for_the_agent_to_carry_on(client):
    thread_id = start(client).json()["thread_id"]
    client.post("/api/runs", json={"cap": 0})
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["attempts"]) == ("in_progress", 1)
    assert claim["thread_id"] == thread_id
    assert client.get("/api/claims/CLM-1001/steps").json() == []


def test_a_claim_is_never_decided_twice(client):
    start(client)
    decide(client, "CLM-1001", "approve", 300)
    response = decide(client, "CLM-1001", "approve", 500)
    assert response.status_code == 409
    assert "already has a decision" in response.json()["detail"]
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["decision"]["payout"] == 300.0


def test_a_retry_pays_an_earlier_approval(client):
    start(client)
    decide(client, "CLM-1001", "approve", 300)
    release(client)
    assert start(client).json()["decision"]["payout"] == 300.0
    paid = client.post("/api/claims/CLM-1001/payment", json={"amount": 300}).json()
    assert paid["status"] == "decided"


def test_a_handler_signs_off_an_approval_left_for_them(client):
    start(client)
    decide(client, "CLM-1001", "approve", 300)
    release(client)
    start(client)
    assert release(client).json()["status"] == "needs_handler"
    claim = client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-03"}
    ).json()
    assert claim["status"] == "in_progress"
    assert claim["thread_id"] is None
    paid = client.post("/api/claims/CLM-1001/payment", json={"amount": 300}).json()
    assert paid["status"] == "decided"
    assert paid["payment"]["signed_off_by"] == "HND-03"


def test_sign_off_needs_an_unpaid_approval(client):
    for _ in range(2):
        start(client)
        release(client)
    response = client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
    )
    assert response.status_code == 409
