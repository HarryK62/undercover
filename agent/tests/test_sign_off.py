import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, harness, service
from agent.dispatcher import dispatch
from agent.tests.stubs import calls, checker, claim_graph, decision
from backend import agent_service, main
from backend.tests.tokens import signed_in

# Before the fixture that stops the service getting ready when a test starts it.
get_ready = service.get_ready


def claim(client, claim_id="CLM-1003"):
    return client.get(f"/api/claims/{claim_id}").json()


def sign_off(client, claim_id="CLM-1003", handler_id="HND-01"):
    return client.post(
        f"/api/claims/{claim_id}/sign-off", headers=signed_in(handler_id)
    ).json()


def payments(client, claim_id="CLM-1003"):
    steps = client.get(f"/api/claims/{claim_id}/steps").json()
    return [s["content"] for s in steps if s["kind"] == "payment"]


def held(saver, claim_id="CLM-1003", payout=3750):
    """Work a claim the stub approves over the limit, so it waits for sign-off."""
    graph = claim_graph(
        calls(decision("approve", payout), reply="Approved; waiting."), saver
    )
    return graph, harness.work_claim(claim_id, graph, None).line


def through_the_service(monkeypatch, graph):
    """Send the backend's word of a sign-off to the agent's service, in the test."""
    monkeypatch.setattr(service, "graphs", lambda: lambda: graph)
    monkeypatch.setattr(agent_service, "resume_claim", service.carry_on_with)


def test_a_payout_over_the_limit_pauses_for_a_sign_off(api_client):
    graph, line = held(InMemorySaver())
    assert line == "CLM-1003: approve $3,750.00 (awaiting_signoff)"
    waiting = claim(api_client)
    assert waiting["needs_sign_off"] is True
    assert waiting["payment"] is None
    state = graph.get_state(harness.thread("CLM-1003", waiting["thread_id"], None))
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
        lambda claim_id, g: (
            statuses.append(claim(api_client, claim_id)["status"])
            or harness.continue_claim(claim_id, g)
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


def test_a_sign_off_while_the_agent_is_away_is_paid_by_the_next_dispatch(
    api_client, told
):
    saver = InMemorySaver()
    held(saver)
    sign_off(api_client)
    assert told == ["CLM-1003"]
    assert claim(api_client)["status"] == "in_progress"

    never = calls(reply="Never asked.")
    graphs = harness.claim_graphs(never, checker(), "Instructions.", lambda: saver)
    assert dispatch(graphs, agents=1, run_id=None, claims=["CLM-1003"])
    paid = claim(api_client)
    assert (paid["status"], paid["payment"]["signed_off_by"]) == ("decided", "HND-01")
    assert paid["attempts"] == 1
    assert never.seen == []


def test_a_claim_left_for_a_handler_is_paid_once_signed_off(api_client, monkeypatch):
    real_pay = api.pay_claim

    def unreachable(*args):
        raise httpx.ConnectError("The backend can't be reached")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    saver = InMemorySaver()
    for _ in range(2):
        graph = claim_graph(calls(decision("approve", 300), reply="Approved."), saver)
        harness.work_claim("CLM-1001", graph, None)
    assert claim(api_client, "CLM-1001")["status"] == "needs_handler"
    monkeypatch.setattr(api, "pay_claim", real_pay)

    never = calls(reply="Never asked.")
    through_the_service(monkeypatch, claim_graph(never, saver))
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
    never = calls(reply="Never asked.")
    graph = claim_graph(never, InMemorySaver())
    monkeypatch.setattr(service, "graphs", lambda: lambda: graph)
    service.carry_on_with("CLM-1001")
    assert claim(api_client, "CLM-1001")["status"] == "waiting"
    assert never.seen == []


def test_a_resume_waits_for_a_claim_still_being_worked(api_client, monkeypatch):
    # A handler may sign off just before the agent's graph has paused.
    graph, _ = held(InMemorySaver())
    sign_off(api_client)
    monkeypatch.setattr(service, "graphs", lambda: lambda: graph)
    resume = threading.Thread(target=service.carry_on_with, args=("CLM-1003",))
    with harness.in_hand.hold("CLM-1003", wait=False):
        assert harness.work_claim("CLM-1003", graph, None).line == "CLM-1003: skipped"
        resume.start()
        resume.join(0.3)
        assert resume.is_alive()
        assert claim(api_client)["payment"] is None
    resume.join(10)
    assert claim(api_client)["payment"]["amount"] == 3750.0
    assert len(payments(api_client)) == 1


def test_a_claim_signed_off_as_its_graph_pauses_is_left_for_the_resume(api_client):
    # The sign-off comes in just before the agent looks at how the claim ended.
    graph, _ = held(InMemorySaver())
    result = harness.attempt("CLM-1003", lambda: sign_off(api_client) and None, None)
    assert result.status == "in_progress"
    waiting = claim(api_client)
    assert waiting["thread_id"]
    harness.continue_claim("CLM-1003", graph)
    assert claim(api_client)["payment"]["amount"] == 3750.0


@pytest.fixture
def nothing_built(monkeypatch):
    """The service as it starts, with its models and checkpointers stubbed."""
    monkeypatch.setattr(service, "built", {})
    monkeypatch.setattr(service, "model", lambda used: used["model"])
    monkeypatch.setattr(service, "savers", object)
    service.shared_savers.cache_clear()
    yield
    service.shared_savers.cache_clear()


def test_the_service_builds_each_versions_graph_once(monkeypatch, nothing_built):
    versions = {
        n: {"version": n, "model": f"model-{n}", "instructions": f"Version {n}."}
        for n in (1, 2)
    }
    built = []

    def build(llm, check, instructions, savers):
        built.append((llm, check, instructions, savers))
        return lambda: instructions

    monkeypatch.setattr(api, "get_current_configuration", lambda: versions[1])
    monkeypatch.setattr(api, "get_configuration", versions.get)
    monkeypatch.setattr(api, "get_check_setup", lambda: {"model": "the check's"})
    monkeypatch.setattr(service, "claim_graphs", build)
    assert service.graphs() is service.graphs(1) is service.graphs()
    assert service.graphs(2) is service.graphs(2)
    assert service.graphs(2)() == "Version 2."
    assert [made[:3] for made in built] == [
        ("model-1", "the check's", "Version 1."),
        ("model-2", "the check's", "Version 2."),
    ]
    # One pool of connections for them all.
    assert built[0][3] is built[1][3]


def test_the_service_builds_its_graph_as_it_starts(api_client, monkeypatch):
    building, done = threading.Event(), threading.Event()

    def build():
        building.set()
        done.wait(5)
        return "graph"

    monkeypatch.setattr(service, "get_ready", get_ready)
    monkeypatch.setattr(service, "graphs", build)
    with TestClient(service.app) as client:
        assert building.wait(5)
        # The service answers while the graph is still being built.
        assert client.get("/health").json() == {"status": "ok"}
        done.set()


def test_a_graph_that_fails_to_build_at_start_is_built_by_the_first_resume(
    api_client, monkeypatch, nothing_built
):
    graph, _ = held(InMemorySaver())
    builds = iter([OSError("Supabase is down"), graph])

    def build(llm, check, instructions, savers):
        built = next(builds)
        if isinstance(built, Exception):
            raise built
        return lambda: built

    monkeypatch.setattr(service, "claim_graphs", build)
    get_ready()
    monkeypatch.setattr(agent_service, "resume_claim", service.carry_on_with)
    sign_off(api_client)
    assert claim(api_client)["payment"]["amount"] == 3750.0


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
    read = api.get_claim("CLM-1003")
    stop_once_paid(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        harness.carry_on(read, graph, None)
    # As if the claim was read just before the payment was recorded.
    harness.carry_on(read, graph, None)
    assert claim(api_client)["status"] == "decided"
    assert len(payments(api_client)) == 1


def test_a_claim_started_with_nothing_saved_is_worked_from_the_start(api_client):
    # As if stopped between start_claim and the graph's first checkpoint.
    api_client.post("/api/claims/CLM-1001/start")
    graph = claim_graph(
        calls(decision("decline", 0), reply="Declined."), InMemorySaver()
    )
    line = harness.work_claim("CLM-1001", graph, None).line
    assert line == "CLM-1001: decline $0.00 (decided)"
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
        graph = claim_graph(calls(decision("approve", 300), reply="Approved."), saver)
        harness.work_claim("CLM-1001", graph, None)
    monkeypatch.setattr(api, "pay_claim", real_pay)
    sign_off(api_client, "CLM-1001", "HND-03")
    never = calls(reply="Never asked.")
    graph = claim_graph(never, saver)
    read = api.get_claim("CLM-1001")
    stop_once_paid(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        harness.carry_on(read, graph, None)
    harness.carry_on(read, graph, None)
    assert claim(api_client, "CLM-1001")["payment"]["signed_off_by"] == "HND-03"
    assert len(payments(api_client, "CLM-1001")) == 1
    assert never.seen == []
