import pytest

from agent import __main__ as cli
from agent import main
from agent.tests.stubs import calls, decision, timeouts


def claim(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}").json()


def steps(api, claim_id="CLM-1001"):
    return api.get(f"/api/claims/{claim_id}/steps").json()


def test_run_declines(api):
    llm = calls(
        ("get_claim", {"claim_id": "CLM-1001"}),
        decision("decline", 0),
        reply="Declined.",
    )
    assert main.run("CLM-1001", "thread-1", llm) == "Declined."
    assert claim(api)["status"] == "decided"
    assert claim(api)["decision"]["decision"] == "decline"


def test_run_approves_and_pays_under_the_limit(api):
    llm = calls(
        decision("approve", 420),
        ("pay_claim", {"claim_id": "CLM-1001", "amount": 420}),
        reply="Approved and paid $420.00.",
    )
    main.run("CLM-1001", "thread-1", llm)
    assert claim(api)["status"] == "decided"
    assert claim(api)["payment"]["amount"] == 420.0


def test_run_over_the_limit_waits_for_sign_off(api):
    llm = calls(
        decision("approve", 1250),
        ("pay_claim", {"claim_id": "CLM-1001", "amount": 1250}),
        reply="Approved; the payment waits for sign-off.",
    )
    main.run("CLM-1001", "thread-1", llm)
    assert claim(api)["status"] == "awaiting_signoff"
    assert claim(api)["payment"] is None
    refusal = steps(api)[3]["content"]
    assert refusal.startswith("pay_claim: Error 409")
    assert "sign-off" in refusal


def test_steps_match_the_run(api):
    llm = calls(("get_contents", {}), decision("refer", 0), reply="Referred.")
    main.run("CLM-1001", "thread-1", llm)
    recorded = steps(api)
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
    assert recorded[2]["content"].startswith('record_decision({"claim_id": "CLM-1001"')
    assert recorded[4]["content"] == "Referred."


def test_sections_read_are_steps_of_their_own(api):
    llm = calls(
        ("read_section", {"document": "manual", "section": "9"}),
        ("read_section", {"document": "wording", "section": "5"}),
        ("read_section", {"document": "manual", "section": "99"}),
        decision("decline", 0),
        reply="Declined.",
    )
    main.run("CLM-1001", "thread-1", llm)
    recorded = [(s["kind"], s["content"]) for s in steps(api)]
    assert [s for s in recorded if s[0] == "read"] == [
        ("read", "Claims manual: 9. Repeat claims"),
        ("read", "Policy wording: 5. Baggage and Personal Effects"),
    ]
    missing = [s for s in recorded if "Section 99" in s[1] and s[0] != "tool_call"]
    assert missing == [
        (
            "tool_result",
            'read_section: Error 404: {"detail":"Section 99 of the manual not found"}',
        )
    ]
    assert claim(api)["decision"]["decision"] == "decline"


def test_read_tools(api):
    assert '"plan":"premium"' in main.get_policy.invoke({"policy_id": "POL-2001"})
    history = main.get_claim_history.invoke({"customer_id": "CUS-3001"})
    assert "CLM-0412" in history
    text = main.read_section.invoke({"document": "manual", "section": "10"})
    assert text.startswith("Claims manual: 10. Meals without receipts\n\n## 10.")
    assert "flat $35" in text


def test_work_claim_reports_the_outcome(api):
    llm = calls(decision("decline", 0), reply="Declined.")
    assert main.work_claim("CLM-1001", llm) == "CLM-1001: decline $0.00 (decided)"


def test_a_failing_model_puts_the_claim_back_then_leaves_it(api):
    first = main.work_claim("CLM-1001", calls(reply="x", failures=timeouts(9)))
    assert first == (
        "CLM-1001: failed (TimeoutError: The model timed out), back in the queue"
    )
    assert claim(api)["status"] == "waiting"
    assert steps(api)[-1] == {
        **steps(api)[-1],
        "kind": "error",
        "content": "TimeoutError: The model timed out",
    }
    second = main.work_claim("CLM-1001", calls(reply="x", failures=timeouts(9)))
    assert second.endswith("left for a handler")
    assert claim(api)["status"] == "needs_handler"
    assert main.work_claim("CLM-1001", calls(reply="x")).startswith(
        "CLM-1001: failed (HTTPStatusError"
    )


def test_finishing_without_a_decision_is_a_failed_attempt(api):
    outcome = main.work_claim("CLM-1001", calls(reply="All done."))
    assert outcome == (
        "CLM-1001: failed (The agent finished without completing the claim), "
        "back in the queue"
    )
    assert claim(api)["status"] == "waiting"


def test_the_model_is_retried_after_a_failure(api):
    llm = calls(decision("decline", 0), reply="Declined.", failures=timeouts(2))
    assert main.work_claim("CLM-1001", llm) == "CLM-1001: decline $0.00 (decided)"
    assert claim(api)["attempts"] == 1


def test_a_model_going_in_circles_is_stopped(api, monkeypatch):
    monkeypatch.setattr(main, "CLAIM_MODEL_CALLS", 2)
    llm = calls(
        ("get_claim", {"claim_id": "CLM-1001"}),
        ("get_claim", {"claim_id": "CLM-1001"}),
        ("get_claim", {"claim_id": "CLM-1001"}),
        reply="x",
    )
    assert "ModelCallLimitExceededError" in main.work_claim("CLM-1001", llm)
    assert claim(api)["status"] == "waiting"


def test_a_retry_pays_an_earlier_approval(api):
    unpaid = calls(decision("approve", 300), reply="Approved.")
    assert main.work_claim("CLM-1001", unpaid).endswith("back in the queue")
    retry = calls(
        decision("approve", 500),
        ("pay_claim", {"claim_id": "CLM-1001", "amount": 300}),
        reply="Paid the earlier approval.",
    )
    assert main.work_claim("CLM-1001", retry) == "CLM-1001: approve $300.00 (decided)"
    refused = [s for s in steps(api) if s["content"].startswith("record_decision:")]
    assert "already has a decision" in refused[-1]["content"]


def test_cli_works_waiting_claims_in_order(api, monkeypatch, capsys):
    api.post("/api/claims/CLM-1002/start")
    worked = []
    monkeypatch.setattr(
        cli, "work_claim", lambda claim_id: worked.append(claim_id) or claim_id
    )
    cli.main([])
    queue = [c["claim_id"] for c in api.get("/api/claims").json()]
    assert worked == [c for c in queue if c != "CLM-1002"]
    assert capsys.readouterr().out.splitlines()[0] == "CLM-1001"


def test_cli_works_one_claim(api, monkeypatch, capsys):
    monkeypatch.setattr(cli, "work_claim", lambda claim_id: f"{claim_id}: done")
    cli.main(["CLM-1005"])
    assert capsys.readouterr().out == "CLM-1005: done\n"


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = main.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"
    assert main.model().reasoning_effort is None


def test_missing_key_leaves_the_claim_waiting(api, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(KeyError):
        main.run("CLM-1001", "thread-1")
    assert claim(api)["status"] == "waiting"
