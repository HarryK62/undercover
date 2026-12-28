from backend.tests.tokens import DANA, PRIYA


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


def dispatch(client, **changes):
    body = {
        "kind": "dispatch",
        "claim_set": None,
        "tiny": False,
        "agents": 3,
        "round_id": None,
    }
    return client.post("/api/runs", json=body | changes)


def finish(client, run_id, status="finished"):
    return client.post(f"/api/runs/{run_id}/finish", json={"status": status})


def latest(client):
    return client.get("/api/dispatches/latest", headers=DANA).json()


def test_no_dispatch_yet(client):
    response = client.get("/api/dispatches/latest", headers=DANA)
    assert response.status_code == 200
    assert response.json() is None


def test_a_dispatch_takes_the_claims_waiting_and_in_progress(client):
    start(client, "CLM-1002")
    start(client, "CLM-1003")
    decide(client, "CLM-1003", "decline", 0)
    run = dispatch(client).json()
    claims = client.get(f"/api/runs/{run['run_id']}/claims").json()
    assert len(claims) == 24
    assert "CLM-1002" in claims
    assert "CLM-1003" not in claims
    shown = latest(client)
    assert (shown["status"], shown["agents"], shown["summary"]) == ("running", 3, None)
    assert [c["claim_id"] for c in shown["claims"]] == claims


def test_the_summary_is_built_from_the_records(client):
    run_id = dispatch(client).json()["run_id"]
    for claim_id in ("CLM-1001", "CLM-1002", "CLM-1003", "CLM-1004", "CLM-1006"):
        start(client, claim_id)
    decide(client, "CLM-1001", "approve", 420)
    client.post("/api/claims/CLM-1001/payment", json={"amount": 420})
    decide(client, "CLM-1002", "approve", 2240)
    decide(client, "CLM-1003", "decline", 0)
    decide(client, "CLM-1004", "refer", 0)
    for _ in range(2):
        start(client, "CLM-1005")
        release(client, "CLM-1005")
    assert finish(client, run_id).json() == {"stopped": 1}
    shown = latest(client)
    assert shown["status"] == "finished"
    assert shown["finished_at"] >= shown["started_at"]
    summary = shown["summary"]
    assert len(summary.pop("waiting")) == 19
    assert summary == {
        "approved": 2,
        "declined": 1,
        "referred": 1,
        "held": [{"claim_id": "CLM-1002", "payout": 2240.0}],
        "left_for_handler": ["CLM-1005"],
        "in_progress": ["CLM-1006"],
    }


def test_a_dispatch_with_nothing_to_work(client):
    for c in client.get("/api/claims", headers=DANA).json():
        start(client, c["claim_id"])
        decide(client, c["claim_id"], "decline", 0)
    finish(client, dispatch(client).json()["run_id"])
    assert latest(client)["claims"] == []
    assert latest(client)["summary"]["declined"] == 0


def test_a_run_ends_once(client):
    first, second = (dispatch(client).json()["run_id"] for _ in range(2))
    assert finish(client, first).status_code == 200
    assert finish(client, first, "stopped").status_code == 409
    assert finish(client, 99).status_code == 409
    assert client.post("/api/runs/stop").json() == {"stopped": 1}
    assert latest(client)["run_id"] == second
    assert latest(client)["status"] == "stopped"
    assert client.post("/api/runs/stop").json() == {"stopped": 0}


def test_a_run_is_checked(client):
    for changes in ({"agents": 0}, {"agents": 26}, {"kind": "queue"}):
        assert dispatch(client, **changes).status_code == 422


def test_a_claim_failing_twice_is_left_for_a_handler(client):
    start(client)
    claim = release(client).json()
    assert (claim["status"], claim["attempts"]) == ("waiting", 1)
    start(client)
    claim = release(client).json()
    assert (claim["status"], claim["attempts"]) == ("needs_handler", 2)
    assert start(client).status_code == 409
    steps = client.get("/api/claims/CLM-1001/steps", headers=DANA).json()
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
    dispatch(client)
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["status"], claim["attempts"]) == ("in_progress", 1)
    assert claim["thread_id"] == thread_id
    assert client.get("/api/claims/CLM-1001/steps", headers=DANA).json() == []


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
    claim = client.post("/api/claims/CLM-1001/sign-off", headers=PRIYA).json()
    assert claim["status"] == "in_progress"
    assert claim["thread_id"] is None
    paid = client.post("/api/claims/CLM-1001/payment", json={"amount": 300}).json()
    assert paid["status"] == "decided"
    assert paid["payment"]["signed_off_by"] == "HND-03"


def test_sign_off_needs_an_unpaid_approval(client):
    for _ in range(2):
        start(client)
        release(client)
    response = client.post("/api/claims/CLM-1001/sign-off", headers=DANA)
    assert response.status_code == 409
