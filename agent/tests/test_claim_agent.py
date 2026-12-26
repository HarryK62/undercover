import pytest

from agent import api, harness, tools
from agent.tests.stubs import calls, decision, timeouts


def work(llm, claim_id="CLM-1001"):
    return harness.work_claim(claim_id, harness.claim_agent(llm))


def claim(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}").json()


def steps(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}/steps").json()


def test_a_claim_is_declined(api_client):
    llm = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    assert work(llm) == "CLM-1001: decline $0.00 (decided)"
    assert claim(api_client)["decision"]["decision"] == "decline"
    assert steps(api_client)[1]["content"].startswith(
        'get_claim: {"claim_id": "CLM-1001"'
    )


def test_a_claim_is_approved_and_paid_under_the_limit(api_client):
    llm = calls(
        decision("approve", 420),
        ("pay_claim", {"amount": 420}),
        reply="Approved and paid $420.00.",
    )
    assert work(llm) == "CLM-1001: approve $420.00 (decided)"
    assert claim(api_client)["payment"]["amount"] == 420.0


def test_a_payout_over_the_limit_waits_for_sign_off(api_client):
    llm = calls(
        decision("approve", 1250),
        ("pay_claim", {"amount": 1250}),
        reply="Approved; the payment waits for sign-off.",
    )
    assert work(llm) == "CLM-1001: approve $1,250.00 (awaiting_signoff)"
    assert claim(api_client)["payment"] is None
    refusal = steps(api_client)[3]["content"]
    assert refusal.startswith("pay_claim: Error 409: A payout over $1,000.00")
    assert "sign-off" in refusal


def test_steps_match_the_run(api_client):
    llm = calls(("get_contents", {}), decision("refer", 0), reply="Referred.")
    work(llm)
    recorded = steps(api_client)
    assert [s["kind"] for s in recorded] == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "reply",
    ]
    assert recorded[0]["content"] == "get_contents({})"
    assert recorded[1]["content"].startswith("get_contents: [")
    assert recorded[1]["content"].endswith("…")
    assert len(recorded[1]["content"]) == 201
    assert recorded[2]["content"].startswith('record_decision({"decision": "refer"')
    assert recorded[4]["content"] == "Referred."


def test_sections_read_are_steps_of_their_own(api_client):
    llm = calls(
        ("read_section", {"document": "manual", "section": "9"}),
        ("read_section", {"document": "wording", "section": "5"}),
        ("read_section", {"document": "manual", "section": "99"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    recorded = [(s["kind"], s["content"]) for s in steps(api_client)]
    assert [s for s in recorded if s[0] == "read"] == [
        ("read", "Claims manual: 9. Repeat claims"),
        ("read", "Policy wording: 5. Baggage and Personal Effects"),
    ]
    missing = [s for s in recorded if "Section 99" in s[1] and s[0] != "tool_call"]
    assert missing == [
        ("tool_result", "read_section: Error 404: Section 99 of the manual not found")
    ]
    assert claim(api_client)["decision"]["decision"] == "decline"


def test_read_tools(api_client):
    assert '"plan": "premium"' in tools.get_policy.invoke({"policy_id": "POL-2001"})
    history = tools.get_claim_history.invoke({"customer_id": "CUS-3001"})
    assert "CLM-0412" in history
    text = tools.read_section.invoke({"document": "manual", "section": "10"})
    assert text.startswith("Claims manual: 10. Meals without receipts\n\n## 10.")
    assert "flat $35" in text
    found = tools.search_documents.invoke({"query": "meals"})
    assert '"title": "10. Meals without receipts"' in found


def test_a_search_is_recorded_as_a_step(api_client):
    llm = calls(
        ("search_documents", {"query": "wild animal"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    recorded = steps(api_client)
    assert recorded[0]["content"] == 'search_documents({"query": "wild animal"})'
    assert recorded[1]["content"].startswith('search_documents: [{"number": "7"')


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
    assert work(calls(reply="x")).startswith("CLM-1001: failed (Refused: Error 409")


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
    assert "ModelCallLimitExceededError" in work(llm)
    assert claim(api_client)["status"] == "waiting"


def test_a_retry_pays_an_earlier_approval(api_client):
    unpaid = calls(decision("approve", 300), reply="Approved.")
    assert work(unpaid).endswith("back in the queue")
    retry = calls(
        decision("approve", 500),
        ("pay_claim", {"amount": 300}),
        reply="Paid the earlier approval.",
    )
    assert work(retry) == "CLM-1001: approve $300.00 (decided)"
    refused = [
        s for s in steps(api_client) if s["content"].startswith("record_decision:")
    ]
    assert "already has a decision" in refused[-1]["content"]


def test_the_backend_is_reached_by_ip_address():
    assert api.backend().base_url.host == "127.0.0.1"


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = harness.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert harness.model().model_name == "openrouter/free"
    assert harness.model().reasoning_effort is None


def test_a_missing_key_stops_before_any_claim_is_started(api_client, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(KeyError):
        harness.model()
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
    assert harness.traced("CLM-1001", "CLM-1001-1") == {}
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    config: dict = dict(harness.traced("CLM-1001", "CLM-1001-1"))
    assert isinstance(config["callbacks"][0], harness.CallbackHandler)
    assert config["metadata"] == {
        "langfuse_session_id": "CLM-1001-1",
        "langfuse_tags": ["CLM-1001"],
    }


def test_each_attempt_is_traced_in_a_session_named_after_it(api_client, monkeypatch):
    sessions = []
    monkeypatch.setattr(
        harness, "traced", lambda claim_id, session: sessions.append(session) or {}
    )
    work(calls(reply="x", failures=timeouts(9)))
    work(calls(decision("decline", 0), reply="Declined."))
    assert sessions == ["CLM-1001-1", "CLM-1001-2"]
