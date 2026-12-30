import contextlib
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from agent import api, harness, service
from agent.tests.stubs import calls, claim_graph, decision
from backend import agent_service, main
from backend.tests.test_configuration import add_version
from backend.tests.tokens import signed_in

# Before the fixture that stops the service getting ready when a test starts it.
get_ready = service.get_ready
real_graphs = service.graphs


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


def next_node(graph, client):
    thread = claim(client)["thread_id"]
    return graph.get_state(harness.thread("CLM-1003", thread, None)).next


def resume(claim_id, graph):
    """What the agent's service does when it is asked to resume a claim."""
    service.carry_on_with(harness.answered(claim_id, graph), lambda: graph)


def through_the_service(monkeypatch, graph):
    """Have a sign-off resume the claim, in the test."""

    def told(claim_id):
        with contextlib.suppress(harness.CantResume):
            resume(claim_id, graph)

    monkeypatch.setattr(agent_service, "resume_claim", told)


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


@pytest.fixture
def paying(monkeypatch):
    """The payments the agent asked for, which it still makes."""
    asked = []
    real_pay = api.pay_claim

    def pay(claim_id, amount):
        asked.append((claim_id, amount))
        return real_pay(claim_id, amount)

    monkeypatch.setattr(api, "pay_claim", pay)
    return asked


def test_a_sign_off_pays_the_claim_and_the_agent_only_finishes(
    api_client, monkeypatch, paying
):
    saver = InMemorySaver()
    graph, _ = held(saver)
    through_the_service(monkeypatch, graph)
    signed = sign_off(api_client)
    assert signed["status"] == "decided"
    assert signed["payment"]["amount"] == 3750.0
    assert signed["payment"]["signed_off_by"] == "HND-01"
    assert signed["payment"]["signed_off_at"] == signed["sign_off"]["signed_off_at"]
    assert claim(api_client) == signed

    # The agent resumed and reached the end, without paying.
    state = graph.get_state(harness.thread("CLM-1003", signed["thread_id"], None))
    assert state.next == ()
    assert state.values["signed_off_by"] == "HND-01"
    # Its work has ended, so there is nothing to resume.
    with pytest.raises(harness.CantResume, match="CLM-1003 isn't paused"):
        harness.answered("CLM-1003", graph)
    assert (paying, payments(api_client)) == ([], [])
    assert claim(api_client) == signed


def test_a_sign_off_while_the_agent_is_away_still_pays(api_client, told, paying):
    held(InMemorySaver())
    signed = sign_off(api_client)
    assert told == ["CLM-1003"]
    assert (signed["status"], signed["payment"]["amount"]) == ("decided", 3750.0)
    # So the next dispatch leaves it out.
    run_id = api.create_run("dispatch", None, False, 1)["run_id"]
    assert "CLM-1003" not in api.list_run_claims(run_id)
    assert paying == []


def test_a_sign_off_after_the_saved_progress_is_lost_works_nothing(
    api_client, monkeypatch, paying
):
    # As when the service restarts with its checkpoints in memory.
    held(InMemorySaver())
    never = calls(reply="Never asked.")
    empty = claim_graph(never, InMemorySaver())
    through_the_service(monkeypatch, empty)
    signed = sign_off(api_client)
    with pytest.raises(harness.CantResume, match="CLM-1003 isn't paused"):
        harness.answered("CLM-1003", empty)
    assert claim(api_client) == signed
    assert (never.seen, paying) == ([], [])


def test_a_claim_left_for_a_handler_is_paid_by_the_sign_off(api_client, monkeypatch):
    asked = []

    def unreachable(*args):
        asked.append(args)
        raise httpx.ConnectError("The backend can't be reached")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    saver = InMemorySaver()
    for _ in range(2):
        graph = claim_graph(calls(decision("approve", 300), reply="Approved."), saver)
        harness.work_claim("CLM-1001", graph, None)
    assert claim(api_client, "CLM-1001")["status"] == "needs_handler"

    asked.clear()
    never = calls(reply="Never asked.")
    through_the_service(monkeypatch, claim_graph(never, saver))
    sign_off(api_client, "CLM-1001", "HND-03")
    paid = claim(api_client, "CLM-1001")
    assert paid["status"] == "decided"
    assert paid["payment"]["signed_off_by"] == "HND-03"
    assert (never.seen, asked) == ([], [])


def test_a_resume_after_a_sign_off_sends_three_requests(api_client, monkeypatch):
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
        "POST /api/claims/CLM-1003/work",
        "GET /api/claims/CLM-1003",
    ]
    assert claim(api_client)["payment"]["amount"] == 3750.0


@pytest.fixture
def agent(monkeypatch):
    """The agent's service, on a graph the test chooses."""
    graphs = []
    monkeypatch.setattr(service, "graphs", lambda: lambda: graphs[-1])
    with TestClient(service.app) as client:
        yield client, graphs


def test_the_service_takes_a_paused_claim(api_client, agent):
    client, graphs = agent
    graph, _ = held(InMemorySaver())
    graphs.append(graph)
    sign_off(api_client)
    assert client.get("/health").json() == {"status": "ok"}
    response = client.post("/claims/CLM-1003/resume")
    assert (response.status_code, response.json()) == (202, {"claim_id": "CLM-1003"})
    assert next_node(graph, api_client) == ()
    # Its work has ended, so it isn't paused any more.
    assert client.post("/claims/CLM-1003/resume").status_code == 409


def test_the_service_refuses_a_claim_that_isnt_paused(api_client, agent):
    client, graphs = agent
    never = calls(reply="Never asked.")
    graphs.append(claim_graph(never, InMemorySaver()))
    held(InMemorySaver())
    for claim_id, why in (
        ("CLM-1001", "Claim CLM-1001 has no answer from a handler"),
        ("CLM-1003", "Claim CLM-1003 has no answer from a handler"),
    ):
        refused = client.post(f"/claims/{claim_id}/resume")
        assert (refused.status_code, refused.json()["detail"]) == (409, why)
    sign_off(api_client)
    # Signed off, with nothing saved on its thread.
    refused = client.post("/claims/CLM-1003/resume")
    assert refused.json()["detail"] == "Claim CLM-1003 isn't paused for a handler"
    assert claim(api_client, "CLM-1001")["status"] == "waiting"
    assert never.seen == []


def test_a_resume_waits_for_a_claim_still_being_worked(api_client):
    # A handler may sign off just before the agent has finished with the claim.
    graph, _ = held(InMemorySaver())
    sign_off(api_client)
    resuming = threading.Thread(target=resume, args=("CLM-1003", graph))
    with harness.in_hand.hold("CLM-1003", wait=False):
        assert harness.work_claim("CLM-1003", graph, None).line == "CLM-1003: skipped"
        resuming.start()
        resuming.join(0.3)
        assert resuming.is_alive()
        assert next_node(graph, api_client) == ("sign_off",)
    resuming.join(10)
    assert next_node(graph, api_client) == ()


def test_a_claim_signed_off_as_its_graph_pauses_is_left_for_the_resume(api_client):
    # The sign-off comes in just before the agent looks at how the claim ended.
    graph, _ = held(InMemorySaver())
    result = harness.attempt("CLM-1003", lambda: sign_off(api_client) and None, None)
    assert result.status == "decided"
    assert next_node(graph, api_client) == ("sign_off",)
    resume("CLM-1003", graph)
    assert next_node(graph, api_client) == ()


def test_a_claim_signed_off_before_the_agents_last_reply_just_ends(
    api_client, monkeypatch, paying
):
    real = api.record_decision

    def signed_at_once(**arguments):
        made = real(**arguments)
        sign_off(api_client)
        return made

    monkeypatch.setattr(api, "record_decision", signed_at_once)
    graph, line = held(InMemorySaver())
    assert line == "CLM-1003: approve $3,750.00 (decided)"
    assert (next_node(graph, api_client), paying) == ((), [])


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

    def build(llm, check, used, savers, evaluation):
        built.append((llm, check, used["instructions"], savers))
        return lambda: used["instructions"]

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
    api_client, monkeypatch, nothing_built, agent
):
    graph, _ = held(InMemorySaver())
    builds = iter([OSError("Supabase is down"), graph])

    def build(llm, check, used, savers, evaluation):
        built = next(builds)
        if isinstance(built, Exception):
            raise built
        return lambda: built

    client, _ = agent
    monkeypatch.setattr(service, "graphs", real_graphs)
    monkeypatch.setattr(service, "claim_graphs", build)
    get_ready()
    sign_off(api_client)
    assert client.post("/claims/CLM-1003/resume").status_code == 202
    assert next_node(graph, api_client) == ()


def test_a_resume_uses_the_current_version(api_client, monkeypatch, nothing_built):
    built = []
    monkeypatch.setattr(
        service, "claim_graphs", lambda _, __, used, *___, **____: built.append(used)
    )
    service.graphs()
    add_version(instructions="The second version.")
    service.graphs()
    assert [used["version"] for used in built] == [1, 2]


class CountingSaver(InMemorySaver):
    """Counts how often a thread's checkpoint is loaded."""

    def __init__(self) -> None:
        super().__init__()
        self.loads = 0

    def get_tuple(self, config):
        self.loads += 1
        return super().get_tuple(config)


def test_a_resume_loads_the_checkpoint_twice(api_client, monkeypatch):
    # To see that the claim is paused, and to carry on. On Supabase a load is about
    # three round trips.
    saver = CountingSaver()
    graph, _ = held(saver)
    through_the_service(monkeypatch, graph)
    saver.loads = 0
    sign_off(api_client)
    assert claim(api_client)["payment"]["amount"] == 3750.0
    assert saver.loads == 2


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


def test_a_claim_stopped_in_pay_is_paid_once(api_client, monkeypatch):
    saver = InMemorySaver()
    graph = claim_graph(calls(decision("approve", 300), reply="Approved."), saver)
    stop_once_paid(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        harness.work_claim("CLM-1001", graph, None)
    # As if the claim was read just before the payment was recorded.
    read = {**api.get_claim("CLM-1001"), "status": "in_progress"}
    harness.carry_on(read, graph, None)
    assert claim(api_client, "CLM-1001")["status"] == "decided"
    assert payments(api_client, "CLM-1001") == ["Paid $300.00"]


def test_a_claim_started_with_nothing_saved_is_worked_from_the_start(api_client):
    # As if stopped between start_claim and the graph's first checkpoint.
    api_client.post("/api/claims/CLM-1001/start")
    graph = claim_graph(
        calls(decision("decline", 0), reply="Declined."), InMemorySaver()
    )
    line = harness.work_claim("CLM-1001", graph, None).line
    assert line == "CLM-1001: decline $0.00 (decided)"
    assert claim(api_client, "CLM-1001")["attempts"] == 1
