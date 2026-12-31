import httpx
import pytest

from backend.tests.decisions import decide
from backend.tests.making import make_run
from backend.tests.tokens import DANA, PRIYA


def start(client, claim_id="CLM-1001"):
    return client.post(f"/api/claims/{claim_id}/start", json={"run_id": None})


def release(client, claim_id="CLM-1001"):
    return client.post(
        f"/api/claims/{claim_id}/release", json={"error": "The model timed out"}
    )


def dispatch(client, round_id=None, **changes):
    """Create a run: one of a round's evaluations as the agent does, or any other."""
    if round_id is None:
        return httpx.Response(200, json=make_run(**changes))
    body = {"claim_set": changes["claim_set"], "agents": 3, "round_id": round_id}
    return client.post("/api/runs", json=body)


def finish(client, run_id, status="finished", reason=None):
    body = {"status": status, "reason": reason}
    return client.post(f"/api/runs/{run_id}/finish", json=body)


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
    assert len(claims) == 25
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
    assert finish(client, run_id).status_code == 200
    shown = latest(client)
    assert shown["status"] == "finished"
    assert shown["finished_at"] >= shown["started_at"]
    summary = shown["summary"]
    assert len(summary.pop("waiting")) == 20
    assert summary == {
        "approved": 2,
        "declined": 1,
        "referred": 1,
        "held": [{"claim_id": "CLM-1002", "payout": 2240.0}],
        "sent_back": [],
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
    # A 410 tells the agent that its work on the run is over.
    for run_id in (first, 99):
        for path in ("finish", "heard"):
            body = {"status": "stopped", "reason": None}
            reply = client.post(f"/api/runs/{run_id}/{path}", json=body)
            assert reply.status_code == 410
            assert reply.json()["detail"] == f"Run {run_id} has ended"
    assert latest(client)["run_id"] == second
    assert latest(client)["status"] == "running"


def test_a_run_says_why_it_stopped(client):
    run_id = dispatch(client).json()["run_id"]
    assert latest(client)["stop_reason"] is None
    finish(client, run_id, "stopped", "The agent failed (ValueError).")
    assert latest(client)["stop_reason"] == "The agent failed (ValueError)."


def test_the_agent_gets_a_run_by_its_id(client):
    run = dispatch(client, agents=7).json()
    assert client.get("/api/runs/1").json() == run
    assert (run["kind"], run["agents"], run["status"]) == ("dispatch", 7, "running")
    assert client.get("/api/runs/2").status_code == 404


def test_the_agent_creates_only_a_rounds_evaluations(client):
    body = {"kind": "dispatch", "claim_set": None, "agents": 3, "round_id": None}
    assert client.post("/api/runs", json=body).status_code == 422
    assert latest(client) is None


def test_a_stopped_run_starts_no_more_claims(client):
    run_id = dispatch(client).json()["run_id"]
    of_run = {"run_id": run_id}
    path = "/api/claims/CLM-1001"
    assert client.post(f"{path}/start", json=of_run).status_code == 200
    start(client, "CLM-1002")
    finish(client, run_id, "stopped")
    call = {"input_tokens": 1, "output_tokens": 1, "cost": 1, "seconds": 1}
    for reply in (
        client.post("/api/claims/CLM-1003/start", json=of_run),
        client.post("/api/claims/CLM-1002/take", json=of_run | {"resuming": False}),
        client.post(f"{path}/model-calls", json=of_run | call | {"steps": []}),
    ):
        assert reply.status_code == 410
    assert client.get("/api/claims/CLM-1003").json()["status"] == "waiting"
    assert latest(client)["cost"] == 0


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
    paid = client.post("/api/claims/CLM-1001/sign-off", headers=PRIYA).json()
    assert paid["thread_id"] is None
    assert paid["status"] == "decided"
    assert paid["payment"]["signed_off_by"] == "HND-03"


def test_sign_off_needs_an_unpaid_approval(client):
    for _ in range(2):
        start(client)
        release(client)
    response = client.post("/api/claims/CLM-1001/sign-off", headers=DANA)
    assert response.status_code == 409


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/dispatches", {"agents": 4}),
        (
            "/api/evaluations",
            {"agents": 4, "claim_set": "held_out", "tiny": True},
        ),
    ],
)
def test_a_start_answers_with_the_run_a_handler_can_follow(client, path, body):
    started = client.post(path, json=body, headers=DANA).json()
    assert (started["run_id"], started["status"]) == (1, "running")
    assert started["agents"] == 4
    del client.headers["X-API-Key"]
    assert client.get("/api/runs/1", headers=DANA).json() == started
