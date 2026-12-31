import json
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver
from psycopg import OperationalError
from pydantic import Field
from sqlalchemy import select

from agent import api, direct, harness, tools
from agent.tests.stubs import StubModel, calls, claim_graph, decision, timeouts
from agent.tests.test_sign_off import resume
from backend import db
from backend.tests.tokens import DANA


def work(llm, claim_id="CLM-1001", saver=None):
    graph = claim_graph(llm, saver or InMemorySaver())
    return harness.work_claim(claim_id, graph, None).line


def claim(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}").json()


def steps(client, claim_id="CLM-1001"):
    """What the claim agent did, after the security check."""
    every = client.get(f"/api/claims/{claim_id}/steps").json()
    return [s for s in every if s["kind"] != "check"]


def test_a_claim_is_declined(api_client):
    llm = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    assert work(llm) == "CLM-1001: decline $0.00 (decided)"
    assert claim(api_client)["decision"]["decision"] == "decline"
    assert steps(api_client)[1]["content"].startswith(
        'get_claim: {"claim_id": "CLM-1001"'
    )


def test_a_claim_under_the_limit_is_paid_by_the_graph(api_client):
    llm = calls(decision("approve", 420), reply="Approved $420.00.")
    assert work(llm) == "CLM-1001: approve $420.00 (decided)"
    assert claim(api_client)["payment"]["amount"] == 420.0
    recorded = [(s["kind"], s["content"]) for s in steps(api_client)]
    assert recorded[-2:] == [
        ("reply", "Approved $420.00."),
        ("payment", "Paid $420.00"),
    ]
    assert "pay_claim" not in {
        t.name for t in tools.claim_tools(direct, 1, remembers=False)
    }


def test_a_payout_over_the_limit_waits_for_sign_off(api_client):
    llm = calls(decision("approve", 1250), reply="Approved; it waits for sign-off.")
    assert work(llm) == "CLM-1001: approve $1,250.00 (awaiting_signoff)"
    assert claim(api_client)["payment"] is None
    assert "payment" not in {s["kind"] for s in steps(api_client)}


def test_steps_match_the_run(api_client):
    llm = calls(("get_claim", {}), decision("refer", 0), reply="Referred.")
    work(llm)
    recorded = steps(api_client)
    assert [s["kind"] for s in recorded] == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "reply",
    ]
    assert recorded[0]["content"] == "get_claim({})"
    assert recorded[1]["content"].startswith('get_claim: {"claim_id": ')
    assert recorded[1]["content"].endswith("…")
    assert len(recorded[1]["content"]) == 201
    assert recorded[2]["content"].startswith('record_decision({"decision": "refer"')
    assert recorded[4]["content"] == "Referred."


def test_sections_read_are_steps_of_their_own(api_client):
    llm = calls(
        ("read_section", {"document": "claims_manual", "number": 9}),
        ("read_section", {"document": "policy_wording", "number": 5}),
        ("read_section", {"document": "claims_manual", "number": 99}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    recorded = [(s["kind"], s["content"]) for s in steps(api_client)]
    assert [s for s in recorded if s[0] == "lookup"] == [
        ("lookup", "Claims manual: 9. Repeat claims"),
        ("lookup", "Policy wording: 5. Baggage and Personal Effects"),
    ]
    missing = [s for s in recorded if "Section 99" in s[1] and s[0] != "tool_call"]
    ((kind, text),) = missing
    assert kind == "refusal"
    assert text.startswith("read_section: Error")
    assert text.endswith("Section 99 of the claims_manual not found")
    assert claim(api_client)["decision"]["decision"] == "decline"


def test_read_tools(api_client):
    mine = calls(
        ("get_policy", {}),
        ("get_claim_history", {}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(mine)
    assert '"plan": "premium"' in mine.seen[1]
    assert "CLM-0412" in mine.seen[2]
    by_name: dict[str, Any] = {
        t.name: t for t in tools.claim_tools(direct, 1, remembers=False)
    }
    text = by_name["read_section"].invoke({"document": "claims_manual", "number": 10})
    assert '"title": "10. Meals without receipts"' in text
    assert "flat $35" in text
    found = by_name["search_documents"].invoke({"query": "meals"})
    assert '"title": "10. Meals without receipts"' in found


def test_each_lookup_is_a_step_that_says_where_it_came_from(api_client):
    llm = calls(
        ("lookup_term", {"term": "UNATTENDED"}),
        ("lookup_term", {"term": "submarine"}),
        ("describe_fields", {"record": "previous_claim"}),
        ("get_plan", {"plan": "premium"}),
        ("get_claim_rules", {}),
        ("search_reference_data", {"query": "strike lisbon"}),
        ("search_documents", {"query": "receipts"}),
        ("read_section", {"document": "claims_manual", "number": 9}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    lookups = [s for s in steps(api_client) if s["kind"] == "lookup"]
    found = [(s["content"], [f["file"] for f in s["sources"]]) for s in lookups]
    documents = ["policy_wording.md", "claims_manual.md"]
    searched = found.pop(6)
    assert re.fullmatch(r'Search for "receipts": \d+ sections', searched[0])
    assert searched[1] == documents
    assert found == [
        ("Term: Unattended", ["glossary.yaml"]),
        ("Term: submarine, which has no definition", ["glossary.yaml"]),
        ("The fields of a previous claim", ["data_dictionary.yaml"]),
        ("Plan: UnderCover Premium", ["plans.yaml"]),
        ("The claim rules", ["claim_rules.yaml"]),
        ('Search for "strike lisbon": 1 fact', ["reference_data.yaml"]),
        ("Claims manual: 9. Repeat claims", ["claims_manual.md"]),
    ]
    assert lookups[-1]["sources"][0] == {
        "file": "claims_manual.md",
        "system": "Claims operations",
        "owner": "Head of claims operations",
        "reviewed": "2026-09-01",
    }
    others = [s for s in steps(api_client) if s["kind"] != "lookup"]
    assert all(s["sources"] == [] for s in others)


def test_the_api_raises_a_refusal(api_client):
    with pytest.raises(api.Refused, match="Error 404: Claim CLM-0000 not found"):
        api.get_claim("CLM-0000")


def test_a_failing_model_puts_the_claim_back_then_leaves_it(api_client):
    first = work(calls(reply="x", failures=timeouts(9)))
    assert first == (
        "CLM-1001: failed (TimeoutError: The model timed out), back in the queue"
    )
    assert claim(api_client)["status"] == "waiting"
    last = steps(api_client)[-1]
    assert (last["kind"], last["content"]) == (
        "error",
        "TimeoutError: The model timed out",
    )
    second = work(calls(reply="x", failures=timeouts(9)))
    assert second.endswith("left for a handler")
    assert claim(api_client)["status"] == "needs_handler"
    assert work(calls(reply="x")) == "CLM-1001: skipped"
    assert claim(api_client)["status"] == "needs_handler"


def test_finishing_without_a_decision_is_a_failed_attempt(api_client):
    assert work(calls(reply="All done.")) == (
        "CLM-1001: failed (The agent finished without completing the claim), "
        "back in the queue"
    )
    assert claim(api_client)["status"] == "waiting"


def test_the_model_is_retried_after_a_failure(api_client):
    llm = calls(decision("decline", 0), reply="Declined.", failures=timeouts(2))
    assert work(llm) == "CLM-1001: decline $0.00 (decided)"
    assert claim(api_client)["attempts"] == 1


def test_a_model_going_in_circles_is_stopped(api_client, monkeypatch):
    monkeypatch.setattr(harness, "CLAIM_MODEL_CALLS", 2)
    llm = calls(("get_claim", {}), ("get_claim", {}), ("get_claim", {}), reply="x")
    assert "TooManyModelCalls: The agent made 2 model calls" in work(llm)
    assert claim(api_client)["status"] == "waiting"


def unreachable(*args):
    raise httpx.ConnectError("The backend can't be reached")


def test_a_retry_pays_an_earlier_approval_without_the_model(api_client, monkeypatch):
    real_pay = api.pay_claim
    monkeypatch.setattr(api, "pay_claim", unreachable)
    unpaid = calls(decision("approve", 300), reply="Approved.")
    assert work(unpaid).endswith("back in the queue")
    monkeypatch.setattr(api, "pay_claim", real_pay)
    retry = calls(reply="Never asked.")
    assert work(retry) == "CLM-1001: approve $300.00 (decided)"
    assert retry.seen == []
    assert claim(api_client)["attempts"] == 2


def test_a_payment_that_fails_on_the_network_is_retried(api_client, monkeypatch):
    real_pay = api.pay_claim
    failures = []

    def flaky(claim_id, amount):
        if len(failures) < 2:
            failures.append(amount)
            unreachable()
        return real_pay(claim_id, amount)

    monkeypatch.setattr(api, "pay_claim", flaky)
    assert work(calls(decision("approve", 300), reply="Approved.")) == (
        "CLM-1001: approve $300.00 (decided)"
    )
    assert failures == [300.0, 300.0]
    payments = [s for s in steps(api_client) if s["kind"] == "payment"]
    assert len(payments) == 1


def test_the_backend_is_reached_by_ip_address():
    assert api.backend().base_url.host == "127.0.0.1"


def test_the_model_comes_from_the_configuration(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    luna = harness.model({"model": "openai/gpt-6-luna", "reasoning_effort": "none"})
    assert (luna.model_name, luna.reasoning_effort) == ("openai/gpt-6-luna", "none")
    free = harness.model({"model": "openrouter/free", "reasoning_effort": "default"})
    assert (free.model_name, free.reasoning_effort) == ("openrouter/free", None)


def test_a_missing_key_stops_before_any_claim_is_started(api_client, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(KeyError):
        harness.model(api.get_current_configuration())
    assert claim(api_client)["status"] == "waiting"


def test_an_approval_uses_the_payout_tool(api_client):
    lines = [
        {
            "description": "Hotel night",
            "amount": 420,
            "quantity": 1,
            "kind": "expense",
            "nights": 0,
            "hours": 0,
        }
    ]
    payout = {"benefit": "trip_delay", "lines": lines, "paid_by_others": 0}
    llm = calls(
        ("calculate_payout", payout),
        decision("approve", 420),
        ("pay_claim", {"amount": 420}),
        reply="Approved $420.00.",
    )
    assert work(llm) == "CLM-1001: approve $420.00 (decided)"
    calculated = steps(api_client)[1]["content"]
    assert calculated.startswith('calculate_payout: {"calculation": [{"step": "Hotel')
    assert '"payout": 420.0' in calculated


def test_a_claim_is_traced_in_its_own_session(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    assert harness.traced("CLM-1001", "CLM-1001-1", 7) == {}
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    config: dict = dict(harness.traced("CLM-1001", "CLM-1001-1", 7))
    assert isinstance(config["callbacks"][0], harness.CallbackHandler)
    assert config["metadata"] == {
        "langfuse_session_id": "CLM-1001-1",
        "langfuse_tags": ["CLM-1001", "run-7"],
    }
    outside: dict = dict(harness.traced("CLM-1001", "CLM-1001-1", None))
    assert outside["metadata"]["langfuse_tags"] == ["CLM-1001"]


def test_each_attempt_is_traced_in_a_session_named_after_its_thread(
    api_client, monkeypatch
):
    sessions = []
    monkeypatch.setattr(
        harness,
        "traced",
        lambda claim_id, session, run_id: sessions.append(session) or {},
    )
    work(calls(reply="x", failures=timeouts(9)))
    work(calls(decision("decline", 0), reply="Declined."))
    first, second = sessions
    assert first.startswith("CLM-1001-1-")
    assert second == claim(api_client)["thread_id"]
    assert second.startswith("CLM-1001-2-")


class Roots(BaseCallbackHandler):
    """Records the session of each run that starts a trace, as Langfuse sees it."""

    def __init__(self) -> None:
        self.sessions: list[str] = []

    def on_chain_start(self, serialized, inputs, *, parent_run_id=None, **kwargs):
        if parent_run_id is None:
            self.sessions.append(kwargs["metadata"]["langfuse_session_id"])


def test_a_claim_worked_inside_another_graph_still_starts_its_own_trace(
    api_client, monkeypatch
):
    # Langfuse gives a trace its session only at the root, so a claim worked by the
    # dispatcher mustn't run as a child of the dispatcher's node.
    roots = Roots()
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setattr(harness, "CallbackHandler", lambda: roots)
    outer = RunnableLambda(
        lambda _: work(calls(decision("decline", 0), reply="Declined."))
    )
    outer.invoke(None, {"callbacks": [BaseCallbackHandler()]})
    assert roots.sessions == [claim(api_client)["thread_id"]]


def test_a_claim_stopped_partway_carries_on_from_its_last_step(api_client):
    saver = InMemorySaver()
    first = calls(
        ("get_claim", {}),
        ("get_claim_rules", {}),
        decision("decline", 0),
        reply="Declined.",
    )
    first.stop_at = 3
    with pytest.raises(KeyboardInterrupt):
        work(first, saver=saver)
    stopped = claim(api_client)
    assert (stopped["status"], stopped["attempts"]) == ("in_progress", 1)

    rest = calls(decision("decline", 0), reply="Declined.")
    assert work(rest, saver=saver) == "CLM-1001: decline $0.00 (decided)"
    finished = claim(api_client)
    assert finished["thread_id"] == stopped["thread_id"]
    assert finished["attempts"] == 1
    assert finished["decision"]["decision"] == "decline"
    assert rest.seen[0].startswith('{"rules": [')
    assert len(rest.seen) == 2
    calls_made = [s["content"] for s in steps(api_client) if s["kind"] == "tool_call"]
    assert calls_made[:2] == ["get_claim({})", "get_claim_rules({})"]
    assert len(calls_made) == 3


def test_a_failed_attempt_starts_afresh_on_a_new_thread(api_client):
    saver = InMemorySaver()
    failed = work(calls(("get_claim", {}), reply="All done."), saver=saver)
    assert failed.endswith("back in the queue")
    assert claim(api_client)["thread_id"] is None
    again = calls(decision("decline", 0), reply="Declined.")
    work(again, saver=saver)
    assert again.seen[0] == "Please work claim CLM-1001."
    assert claim(api_client)["thread_id"].startswith("CLM-1001-2-")


def test_without_database_url_progress_is_kept_in_memory(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    new_saver = harness.savers()
    assert isinstance(new_saver(), InMemorySaver)
    assert new_saver() is new_saver()


def test_each_claim_run_on_postgres_has_its_own_saver_on_one_pool(monkeypatch):
    # A saver holds a lock around every read and write.
    pools = []

    class Pool:
        def __init__(self, url, size):
            pools.append((url, size))

        def open(self):
            pass

        @contextmanager
        def connection(self):
            yield SimpleNamespace(execute=lambda statement: None)

    monkeypatch.setenv("DATABASE_URL", "postgresql://pooler/db")
    monkeypatch.setattr(harness, "postgres_pool", Pool)
    monkeypatch.setattr(harness.PostgresSaver, "setup", lambda self: None)
    new_saver = harness.savers()
    first: Any = new_saver()
    second: Any = new_saver()
    assert first is not second
    assert first.conn is second.conn
    assert pools == [("postgresql://pooler/db", 4)]


def test_the_postgres_checkpointer_has_its_own_small_pool():
    pool = harness.postgres_pool("postgresql://postgres.ref:secret@pooler:5432/db")
    assert pool.closed
    assert (pool.min_size, pool.max_size) == (1, 4)
    assert pool.kwargs == {
        "autocommit": True,
        "prepare_threshold": None,
        "row_factory": harness.dict_row,
        "options": "-c search_path=undercover",
    }


class Idle:
    """A connection of the pool's, which Supabase may have closed."""

    autocommit = True

    def __init__(self):
        self.tried = 0
        self.closed = False

    def execute(self, statement):
        self.tried += 1
        if self.closed:
            raise OperationalError("server closed the connection unexpectedly")


def test_a_connection_is_tried_only_after_a_while_idle(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(harness.time, "monotonic", lambda: clock[0])
    check: Any = harness.tries_idle_connections()
    connection = Idle()
    # A new one may have waited in the pool since it was opened.
    check(connection)
    assert connection.tried == 1
    for _ in range(3):
        clock[0] += harness.TRY_AFTER - 1
        check(connection)
    assert connection.tried == 1
    connection.closed = True
    clock[0] += harness.TRY_AFTER
    # The pool then discards it and takes another.
    with pytest.raises(OperationalError):
        check(connection)


def test_the_checkpointers_pool_tries_its_idle_connections(monkeypatch):
    check = object()
    monkeypatch.setattr(harness, "tries_idle_connections", lambda: check)
    pool = harness.postgres_pool("postgresql://postgres.ref:secret@pooler:5432/db")
    assert pool._check is check


def recorded(table):
    with db.session() as database:
        return [dict(row) for row in database.execute(select(table)).mappings()]


def test_each_model_call_is_recorded_with_its_cost(api_client):
    llm = calls(("get_claim", {}), decision("decline", 0), reply="Declined.", cost=0.02)
    work(llm)
    checked, *made = recorded(db.model_calls)
    assert checked["cost"] == 0
    assert [(c["cost"], c["input_tokens"], c["output_tokens"]) for c in made] == [
        (0.02, 100, 10)
    ] * 3
    assert {(c["claim_id"], c["run_id"]) for c in made} == {("CLM-1001", None)}


def test_a_failed_attempt_counts_towards_the_cost(api_client):
    work(calls(("get_claim", {}), reply="All done.", cost=0.02))
    assert claim(api_client)["status"] == "waiting"
    work(calls(decision("decline", 0), reply="Declined.", cost=0.02))
    # Two for each attempt, and its check.
    assert len(recorded(db.model_calls)) == 6
    assert len(recorded(db.work_periods)) == 2


def test_the_time_on_a_claim_leaves_out_the_wait_for_a_sign_off(
    api_client, monkeypatch
):
    clock = [datetime(2026, 12, 28, 9, tzinfo=UTC)]

    def tick():
        clock[0] += timedelta(seconds=5)
        return clock[0]

    monkeypatch.setattr(harness, "now", tick)
    saver = InMemorySaver()
    work(calls(decision("approve", 1250), reply="Waiting."), saver=saver)
    clock[0] += timedelta(hours=1)
    api_client.post("/api/claims/CLM-1001/sign-off", headers=DANA)
    graph = claim_graph(calls(reply="Never asked."), saver)
    resume("CLM-1001", graph)
    assert claim(api_client)["payment"]["amount"] == 1250.0
    assert [p["seconds"] for p in recorded(db.work_periods)] == [5.0, 5.0]


def test_a_turn_with_two_tools_sends_one_call_for_each_kind_of_record(
    api_client, monkeypatch
):
    # The claim agents share the backend's few connections, so each write counts.
    sent = []
    for name in ("record_model_call", "record_steps"):
        real = getattr(api, name)
        monkeypatch.setattr(
            api,
            name,
            lambda *a, _real=real, _name=name: sent.append(_name) or _real(*a),
        )
    both = AIMessage(
        content="",
        tool_calls=[
            {"name": "get_claim", "args": {}, "id": "a"},
            {"name": "get_policy", "args": {}, "id": "b"},
        ],
    )
    rest = calls(decision("decline", 0), reply="Declined.")
    llm = StubModel(messages=iter([both, *rest.messages]))
    work(llm)
    # The first is the check's.
    assert sent[1:3] == ["record_model_call", "record_steps"]
    assert sent.count("record_model_call") == 4
    kinds = [s["kind"] for s in steps(api_client)]
    assert kinds[:4] == ["tool_call", "tool_call", "tool_result", "tool_result"]


class Instructed(StubModel):
    """Keeps the system message of each call."""

    given: list[str] = Field(default_factory=list)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.given.append(messages[0].text)
        return super()._generate(messages, stop, run_manager, **kwargs)


def test_the_instructions_end_with_the_documents_contents(api_client):
    scripted = calls(decision("decline", 0), reply="Declined.")
    llm = Instructed(messages=scripted.messages)
    work(llm)
    used = api.get_current_configuration()
    assert llm.given[0].startswith(used["instructions"].rstrip())
    assert llm.given[0].endswith(used["contents"])
    assert "14. " in used["contents"]
    with db.session() as database:
        stored = database.execute(select(db.configurations.c.instructions)).scalar()
    assert "Contents of the claims manual" not in (stored or "")


def test_the_context_layers_tools_answer_the_model(api_client):
    llm = calls(
        ("lookup_term", {"term": "unattended"}),
        ("describe_fields", {"record": "claim"}),
        ("get_plan", {"plan": "premium"}),
        ("get_claim_rules", {}),
        ("search_reference_data", {"query": "strike lisbon"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    seen = [json.loads(text) for text in llm.seen[1:6]]
    assert seen[0]["term"] == "Unattended"
    assert seen[1]["record"] == "claim"
    assert seen[2]["name"] == "UnderCover Premium"
    assert len(seen[3]["rules"]) == 4
    assert "Lisbon" in seen[4]["facts"][0]["fact"]
    assert all(found["sources"] for found in seen)
