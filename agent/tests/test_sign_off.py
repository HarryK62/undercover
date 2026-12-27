import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent import __main__ as cli
from agent import api, harness, service
from agent.tests.stubs import calls, decision
from backend import main

# Before the fixture that stops the service warming up when a test starts it.
warm_up = service.warm_up


def claim(client, claim_id="CLM-1003"):
    return client.get(f"/api/claims/{claim_id}").json()


def sign_off(client, claim_id="CLM-1003", handler_id="HND-01"):
    return client.post(
        f"/api/claims/{claim_id}/sign-off", json={"handler_id": handler_id}
    ).json()


def payments(client, claim_id="CLM-1003"):
    steps = client.get(f"/api/claims/{claim_id}/steps").json()
    return [s["content"] for s in steps if s["kind"] == "payment"]


def held(saver, claim_id="CLM-1003", payout=3750):
    """Work a claim the stub approves over the limit, so it waits for sign-off."""
    graph = harness.claim_graph(
        calls(decision("approve", payout), reply="Approved; waiting."), saver
    )
    return graph, harness.work_claim(claim_id, graph, None)


def through_the_service(monkeypatch, graph):
    """Send the backend's word of a sign-off to the agent's service, in the test."""
    monkeypatch.setattr(service, "graph", lambda: graph)
    monkeypatch.setattr(main, "notify_agent", service.carry_on_with)


def test_a_payout_over_the_limit_pauses_for_a_sign_off(api_client):
    graph, line = held(InMemorySaver())
    assert line == "CLM-1003: approve $3,750.00 (awaiting_signoff)"
    waiting = claim(api_client)
    assert waiting["needs_sign_off"] is True
    assert waiting["payment"] is None
    state = graph.get_state(harness.thread("CLM-1003", waiting["thread_id"]))
    assert state.next == ("sign_off",)
    # The payout comes with the sign-off, so the pause needn't read the claim.
    assert state.interrupts[0].value == {"claim_id": "CLM-1003"}


def test_a_sign_off_resumes_the_claim_and_pays_it_once(api_client, monkeypatch):
    graph, _ = held(InMemorySaver())
    through_the_service(monkeypatch, graph)
    statuses = []
    monkeypatch.setattr(
        service,
        "continue_claim",
        lambda read, g: (
            statuses.append(claim(api_client, read["claim_id"])["status"])
            or harness.continue_claim(read, g)
        ),
    )
    signed = sign_off(api_client)
    assert signed["status"] == "in_progress"
    assert statuses == ["in_progress"]
    paid = claim(api_client)
    assert paid["status"] == "decided"
    assert paid["payment"]["amount"] == 3750.0
    assert paid["payment"]["signed_off_by"] == "HND-01"
    assert paid["payment"]["signed_off_at"] == signed["sign_off"]["signed_off_at"]
    assert payments(api_client) == [
        f"Paid $3,750.00, signed off by HND-01 at {signed['sign_off']['signed_off_at']}"
    ]

    service.carry_on_with("CLM-1003")
    harness.carry_on(api.get_claim("CLM-1003"), graph, None)
    assert len(payments(api_client)) == 1


def test_a_sign_off_while_the_agent_is_away_is_paid_by_the_next_run(
    api_client, monkeypatch, told
):
    saver = InMemorySaver()
    held(saver)
    sign_off(api_client)
    assert told == ["CLM-1003"]
    assert claim(api_client)["status"] == "in_progress"

    monkeypatch.setattr(harness, "MAX_NUDGES", 0)
    monkeypatch.setattr(cli, "checkpointer", lambda: saver)
    models = iter([calls(reply="Nothing to do."), calls(reply="Never asked.")])
    monkeypatch.setattr(cli, "model", lambda: next(models))
    cli.main(["--cap", "1"])
    paid = claim(api_client)
    assert (paid["status"], paid["payment"]["signed_off_by"]) == ("decided", "HND-01")
    assert paid["attempts"] == 1


def test_a_claim_left_for_a_handler_is_paid_once_signed_off(api_client, monkeypatch):
    real_pay = api.pay_claim

    def unreachable(*args):
        raise httpx.ConnectError("The backend can't be reached")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    saver = InMemorySaver()
    for _ in range(2):
        graph = harness.claim_graph(
            calls(decision("approve", 300), reply="Approved."), saver
        )
        harness.work_claim("CLM-1001", graph, None)
    assert claim(api_client, "CLM-1001")["status"] == "needs_handler"
    monkeypatch.setattr(api, "pay_claim", real_pay)

    never = calls(reply="Never asked.")
    through_the_service(monkeypatch, harness.claim_graph(never, saver))
    sign_off(api_client, "CLM-1001", "HND-03")
    paid = claim(api_client, "CLM-1001")
    assert paid["status"] == "decided"
    assert paid["payment"]["signed_off_by"] == "HND-03"
    assert never.seen == []


def test_a_sign_off_reads_the_claim_once_on_the_way_to_the_payment(
    api_client, monkeypatch
):
    # On Supabase every backend call is a few round trips of about 250 ms each.
    graph, _ = held(InMemorySaver())
    through_the_service(monkeypatch, graph)
    sent = []

    class Recording(TestClient):
        def request(self, method, url, *args, **kwargs):
            sent.append(f"{method} {url}")
            return super().request(method, url, *args, **kwargs)

    monkeypatch.setattr(api, "backend", lambda: Recording(main.app))
    sign_off(api_client)
    assert sent == [
        "GET /api/claims/CLM-1003",
        "POST /api/claims/CLM-1003/payment",
        "POST /api/claims/CLM-1003/steps",
        "POST /api/claims/CLM-1003/work",
        "GET /api/claims/CLM-1003",
    ]
    assert claim(api_client)["payment"]["amount"] == 3750.0


def test_the_service_answers_at_once(api_client, monkeypatch):
    carried = []
    monkeypatch.setattr(service, "carry_on_with", carried.append)
    with TestClient(service.app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        response = client.post("/claims/CLM-1003/resume")
    assert (response.status_code, response.json()) == (202, {"claim_id": "CLM-1003"})
    assert carried == ["CLM-1003"]


def test_the_service_skips_a_claim_not_in_progress(api_client, monkeypatch):
    worked = []
    monkeypatch.setattr(service, "continue_claim", lambda *args: worked.append(args))
    service.carry_on_with("CLM-1001")
    assert worked == []


def test_the_service_carries_on_one_claim_at_a_time(api_client, monkeypatch):
    for claim_id in ("CLM-1001", "CLM-1002"):
        api_client.post(f"/api/claims/{claim_id}/start")
    events = []

    def slow(read, graph):
        events.append(f"start {read['claim_id']}")
        time.sleep(0.2)
        events.append(f"end {read['claim_id']}")

    monkeypatch.setattr(service, "graph", lambda: "graph")
    monkeypatch.setattr(service, "continue_claim", slow)
    threads = [
        threading.Thread(target=service.carry_on_with, args=(claim_id,))
        for claim_id in ("CLM-1001", "CLM-1002")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [e.split()[0] for e in events] == ["start", "end", "start", "end"]


def test_the_service_builds_its_graph_once(monkeypatch):
    built = []
    service.graph.cache_clear()
    monkeypatch.setattr(service, "model", lambda: "model")
    monkeypatch.setattr(service, "checkpointer", lambda: "saver")
    monkeypatch.setattr(
        service, "claim_graph", lambda llm, saver: built.append((llm, saver)) or "g"
    )
    assert service.graph() == service.graph() == "g"
    assert built == [("model", "saver")]
    service.graph.cache_clear()


def test_the_service_builds_its_graph_as_it_starts(monkeypatch):
    building, done = threading.Event(), threading.Event()

    def build():
        building.set()
        done.wait(5)
        return "graph"

    monkeypatch.setattr(service, "warm_up", warm_up)
    monkeypatch.setattr(service, "graph", build)
    with TestClient(service.app) as client:
        assert building.wait(5)
        # The service answers while the graph is still being built.
        assert client.get("/health").json() == {"status": "ok"}
        done.set()


def test_a_graph_that_fails_to_build_at_start_is_built_by_the_first_resume(
    api_client, monkeypatch
):
    graph, _ = held(InMemorySaver())
    builds = iter([OSError("Supabase is down"), graph])

    def build(llm, saver):
        built = next(builds)
        if isinstance(built, Exception):
            raise built
        return built

    service.graph.cache_clear()
    monkeypatch.setattr(service, "model", lambda: "model")
    monkeypatch.setattr(service, "checkpointer", lambda: "saver")
    monkeypatch.setattr(service, "claim_graph", build)
    warm_up()
    monkeypatch.setattr(main, "notify_agent", service.carry_on_with)
    sign_off(api_client)
    assert claim(api_client)["payment"]["amount"] == 3750.0
    service.graph.cache_clear()


class CountingSaver(InMemorySaver):
    """Counts how often a thread's checkpoint is loaded."""

    def __init__(self) -> None:
        super().__init__()
        self.loads = 0

    def get_tuple(self, config):
        self.loads += 1
        return super().get_tuple(config)


def test_a_resume_loads_the_checkpoint_once(api_client, monkeypatch):
    # On Supabase a load is about three round trips.
    saver = CountingSaver()
    graph, _ = held(saver)
    through_the_service(monkeypatch, graph)
    saver.loads = 0
    sign_off(api_client)
    assert claim(api_client)["payment"]["amount"] == 3750.0
    assert saver.loads == 1


def stop_once_paid(monkeypatch):
    """Stop the agent once, just after the backend has taken the payment."""
    real_pay = api.pay_claim
    stopped = []

    def pay_then_stop(claim_id, amount):
        paid = real_pay(claim_id, amount)
        if not stopped:
            stopped.append(claim_id)
            raise KeyboardInterrupt
        return paid

    monkeypatch.setattr(api, "pay_claim", pay_then_stop)


def test_a_claim_stopped_in_pay_after_its_sign_off_is_paid_once(
    api_client, monkeypatch
):
    graph, _ = held(InMemorySaver())
    sign_off(api_client)
    stop_once_paid(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        harness.carry_on(api.get_claim("CLM-1003"), graph, None)
    assert harness.continue_claim(api.get_claim("CLM-1003"), graph) == (
        "CLM-1003: approve $3,750.00 (decided)"
    )
    assert len(payments(api_client)) == 1


def test_a_claim_started_with_nothing_saved_is_worked_from_the_start(api_client):
    # As if stopped between start_claim and the graph's first checkpoint.
    api_client.post("/api/claims/CLM-1001/start")
    graph = harness.claim_graph(
        calls(decision("decline", 0), reply="Declined."), InMemorySaver()
    )
    assert (
        harness.work_claim("CLM-1001", graph, None)
        == "CLM-1001: decline $0.00 (decided)"
    )
    assert claim(api_client, "CLM-1001")["attempts"] == 1


def test_a_claim_left_for_a_handler_with_steps_saved_is_paid_once(
    api_client, monkeypatch
):
    real_pay = api.pay_claim

    def unreachable(*args):
        raise httpx.ConnectError("The backend can't be reached")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    saver = InMemorySaver()
    for _ in range(2):
        graph = harness.claim_graph(
            calls(decision("approve", 300), reply="Approved."), saver
        )
        harness.work_claim("CLM-1001", graph, None)
    monkeypatch.setattr(api, "pay_claim", real_pay)
    sign_off(api_client, "CLM-1001", "HND-03")
    never = calls(reply="Never asked.")
    graph = harness.claim_graph(never, saver)
    stop_once_paid(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        harness.carry_on(api.get_claim("CLM-1001"), graph, None)
    harness.continue_claim(api.get_claim("CLM-1001"), graph)
    assert claim(api_client, "CLM-1001")["payment"]["signed_off_by"] == "HND-03"
    assert len(payments(api_client, "CLM-1001")) == 1
    assert never.seen == []
