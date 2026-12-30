"""The claim agent's memory of each customer, with a stand-in for AgentCore Memory."""

import json
from collections.abc import Iterable

import pytest
from botocore.exceptions import EndpointConnectionError
from httpx import ConnectError
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore, Op, PutOp, Result, SearchItem, SearchOp

from agent import api, harness, memory
from agent import work as agent_work
from agent.tests.stubs import calls, checker, claim_graph, decision, screening
from agent.tests.test_sign_off import resume
from backend.tests.tokens import DANA

OLIVER = "/customers/CUS-3005"


class Memory(BaseStore):
    """AgentCore Memory as its store presents it: what was saved and searched for, and
    the memories a search finds under a customer's path."""

    def __init__(self) -> None:
        self.saved: list[tuple[tuple[str, ...], str, str]] = []
        self.searched: list[tuple[tuple[str, ...], str | None]] = []
        self.memories: list[tuple[str, str]] = []
        self.down = False

    def batch(self, ops: Iterable[Op]) -> list[Result]:
        if self.down:
            raise EndpointConnectionError(endpoint_url="https://bedrock-agentcore")
        return [self.do(op) for op in ops]

    async def abatch(self, ops: Iterable[Op]) -> list[Result]:
        return self.batch(ops)

    def do(self, op: Op) -> Result:
        if isinstance(op, PutOp):
            assert op.value
            message = op.value["message"]
            self.saved.append((op.namespace, message.type, message.text))
            return None
        assert isinstance(op, SearchOp)
        self.searched.append((op.namespace_prefix, op.query))
        path = "/" + "/".join(op.namespace_prefix) + "/"
        return [
            SearchItem(
                namespace=op.namespace_prefix,
                key=str(i),
                value={"content": text, "namespaces": [namespace]},
                created_at=None,  # pyright: ignore[reportArgumentType]
                updated_at=None,  # pyright: ignore[reportArgumentType]
            )
            for i, (namespace, text) in enumerate(self.memories)
            if namespace.startswith(path)
        ]


@pytest.fixture
def remembered(monkeypatch):
    stand_in = Memory()
    monkeypatch.setattr(memory, "store", lambda: stand_in)
    return stand_in


def work(llm, claim_id="CLM-1005", saver=None, check=None, evaluation=False):
    graph = claim_graph(llm, saver or InMemorySaver(), check, evaluation)
    return graph, harness.work_claim(claim_id, graph, None)


def claim(client, claim_id="CLM-1005"):
    return client.get(f"/api/claims/{claim_id}").json()


@pytest.mark.parametrize(
    ("kind", "payout", "said"),
    [
        ("approve", 243, "approve, payout $243.00, under 3. Trip Delay. The reason."),
        ("decline", 0, "decline, payout $0.00, under 3. Trip Delay. The reason."),
        ("refer", 0, "refer, payout $0.00, under 3. Trip Delay. The reason."),
    ],
)
def test_the_claim_and_its_decision_are_saved(
    api_client, remembered, kind, payout, said
):
    _, outcome = work(calls(decision(kind, payout), reply="Done."))
    assert outcome.status == "decided"
    (first, second) = remembered.saved
    assert first[:2] == (("CUS-3005", "CLM-1005"), "human")
    assert second == (
        ("CUS-3005", "CLM-1005"),
        "ai",
        f"Decision on claim CLM-1005: {said}",
    )
    worked = claim(api_client)
    for part in ("summary", "claim_type", "incident_date", "incident_location"):
        assert worked[part] in first[2]
    assert all(item["description"] in first[2] for item in worked["items"])
    for _, _, text in remembered.saved:
        assert worked["story"][:40] not in text
        assert all(d["content"][:40] not in text for d in worked["documents"])


def test_nothing_is_saved_for_a_claim_the_check_referred(api_client, remembered):
    flagged = checker(screening("It gives orders."))
    _, outcome = work(calls(reply="Never asked."), "CLM-1901", check=flagged)
    assert outcome.status == "decided"
    assert remembered.saved == []


def test_nothing_is_saved_without_a_decision(api_client, remembered):
    _, outcome = work(calls(reply="All done."))
    assert "without completing the claim" in outcome.line
    assert remembered.saved == []


def test_an_evaluation_has_no_memory(api_client, remembered):
    graph = claim_graph(calls(reply="x"), InMemorySaver(), evaluation=True)
    assert graph.store is None
    body = {"kind": "evaluation", "claim_set": "evaluation", "tiny": True}
    api_client.post("/api/runs", json={**body, "agents": 1, "round_id": None})
    for evaluation in (True, False):
        # A copy worked by name has a graph with a memory, and still saves nothing.
        copy = "EV1-CLM-1015" if evaluation else "EV1-CLM-1021"
        llm = calls(decision("decline", 0), reply="Declined.")
        assert work(llm, copy, evaluation=evaluation)[1].status == "decided"
    assert remembered.saved == []


def test_a_claim_is_saved_once_it_is_signed_off(api_client, remembered):
    saver = InMemorySaver()
    graph, outcome = work(
        calls(decision("approve", 3750), reply="Waiting."), "CLM-1003", saver
    )
    assert outcome.status == "awaiting_signoff"
    # The decision isn't final until a handler has signed it off.
    assert remembered.saved == []
    api_client.post("/api/claims/CLM-1003/sign-off", headers=DANA)
    resume("CLM-1003", graph)
    assert claim(api_client, "CLM-1003")["status"] == "decided"
    assert len(remembered.saved) == 2


def test_a_claim_stopped_before_its_payment_is_saved_once(
    api_client, remembered, monkeypatch
):
    def stopped(*_):
        raise KeyboardInterrupt

    real = harness.direct.call
    monkeypatch.setattr(
        harness.direct,
        "call",
        lambda name, given: stopped() if name == "pay_claim" else real(name, given),
    )
    saver = InMemorySaver()
    with pytest.raises(KeyboardInterrupt):
        work(calls(decision("approve", 243), reply="Approved."), saver=saver)
    assert remembered.saved == []
    monkeypatch.setattr(harness.direct, "call", real)
    _, outcome = work(calls(reply="Never asked."), saver=saver)
    assert outcome.line == "CLM-1005: approve $243.00 (decided)"
    assert len(remembered.saved) == 2


def test_a_claim_paid_by_its_second_attempt_is_saved_once(
    api_client, remembered, monkeypatch
):
    real = api.pay_claim

    def unreachable(*_):
        raise ConnectError("The backend can't be reached")

    monkeypatch.setattr(api, "pay_claim", unreachable)
    _, outcome = work(calls(decision("approve", 243), reply="Approved."))
    assert (outcome.status, remembered.saved) == ("waiting", [])
    monkeypatch.setattr(api, "pay_claim", real)
    assert work(calls(reply="Never asked."))[1].status == "decided"
    assert len(remembered.saved) == 2


def test_a_search_is_of_the_claims_customer_without_its_own_summary(
    api_client, remembered
):
    remembered.memories = [
        (f"{OLIVER}/claims/CLM-1005/", "He lost a drone."),
        (f"{OLIVER}/claims/CLM-1006/", "A summary of this very claim."),
        (f"{OLIVER}/facts/", "He flies drones."),
        ("/customers/CUS-3001/facts/", "Somebody else's."),
    ]
    llm = calls(
        ("search_memory", {"query": "drones"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm, "CLM-1006")
    assert json.loads(llm.seen[1]) == ["He lost a drone.", "He flies drones."]
    assert remembered.searched == [(("customers", "CUS-3005"), "drones")]


def names(graph):
    """The tools a graph's claim agent has."""
    return set(graph.nodes["tools"].bound.func.__self__.tool_node.tools_by_name)


def test_the_tool_is_there_only_with_memory_and_outside_evaluations(
    api_client, remembered, monkeypatch
):
    with_memory = names(claim_graph(calls(reply="x"), InMemorySaver()))
    in_evaluation = names(claim_graph(calls(reply="x"), InMemorySaver(), None, True))
    monkeypatch.setattr(memory, "store", lambda: None)
    without = names(claim_graph(calls(reply="x"), InMemorySaver()))
    assert with_memory - without == {"search_memory"}
    assert in_evaluation == without
    assert len(without) == 12


def test_the_agent_keeps_a_versions_two_graphs_apart(
    api_client, remembered, monkeypatch
):
    monkeypatch.setattr(agent_work, "built", {})
    monkeypatch.setattr(agent_work, "model", lambda used: calls(reply="x"))
    monkeypatch.setattr(agent_work, "shared_savers", lambda: InMemorySaver)
    dispatch, evaluation = agent_work.graphs(1), agent_work.graphs(1, evaluation=True)
    assert "search_memory" in names(dispatch())
    assert "search_memory" not in names(evaluation())
    assert agent_work.graphs(1) is dispatch
    assert agent_work.graphs(1, evaluation=True) is evaluation


@pytest.mark.parametrize("kind", ["dispatch", "evaluation"])
def test_a_run_uses_the_graph_for_its_kind(api_client, monkeypatch, kind):
    asked = []
    monkeypatch.setattr(agent_work, "graphs", lambda *given: asked.append(given))
    monkeypatch.setattr(agent_work, "dispatch", lambda *_: False)
    claim_set = "evaluation" if kind == "evaluation" else None
    agent_work.work_through(api.create_run(kind, claim_set, bool(claim_set), 1))
    assert asked == [(1, kind == "evaluation")]


def test_a_claim_is_decided_and_paid_when_memory_cant_be_reached(
    api_client, remembered, caplog
):
    remembered.down = True
    llm = calls(
        ("search_memory", {"query": "drones"}),
        decision("approve", 243),
        reply="Approved.",
    )
    _, outcome = work(llm)
    assert outcome.line == "CLM-1005: approve $243.00 (decided)"
    assert llm.seen[1].startswith("Memory can't be searched: Could not connect")
    assert claim(api_client)["payment"]["amount"] == 243.0
    assert "CLM-1005: not saved to memory" in caplog.text


def test_the_store_is_the_memory_in_the_environment(monkeypatch):
    asked = []
    monkeypatch.setattr(
        memory, "AgentCoreMemoryStore", lambda **given: asked.append(given) or "store"
    )
    assert memory.store() is None
    monkeypatch.setenv("UNDERCOVER_MEMORY_ID", "claims-abc")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-2")
    assert memory.store() == "store"
    assert asked == [{"memory_id": "claims-abc", "region_name": "eu-west-2"}]


def test_memory_isnt_named_as_the_gateways(api_client, remembered, on_gateway):
    llm = calls(
        ("search_memory", {"query": "drones"}), decision("decline", 0), reply="Done."
    )
    work(llm)
    steps = api_client.get("/api/claims/CLM-1005/steps").json()
    called = [s["content"] for s in steps if s["kind"] == "tool_call"]
    assert called[0] == 'search_memory({"query": "drones"})'
    assert called[1].startswith("undercover-app___record_decision(")


def test_the_page_shows_each_search_and_save(api_client, remembered):
    remembered.memories = [(f"{OLIVER}/facts/", "He flies drones.")]
    llm = calls(
        ("search_memory", {"query": "drones"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    steps = api_client.get("/api/claims/CLM-1005/steps").json()
    kinds = [s["kind"] for s in steps]
    assert kinds == [
        "check",
        "tool_call",
        "memory_search",
        "tool_call",
        "tool_result",
        "reply",
        "memory_save",
    ]
    assert steps[2]["content"] == 'Search for "drones": He flies drones.'
    saved = "\n".join(text for _, _, text in remembered.saved)
    assert steps[-1]["content"] == saved
