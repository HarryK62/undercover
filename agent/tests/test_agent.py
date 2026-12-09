import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import main
from backend.main import app


class StubModel(GenericFakeChatModel):
    """A chat model that gives scripted replies in place of a real model."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "backend", lambda: TestClient(app))
    with TestClient(app) as client:
        yield client


def calls(*tool_calls, reply):
    """Script a model that makes each tool call in turn, then replies."""
    messages = [
        AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": str(i)}])
        for i, (name, args) in enumerate(tool_calls)
    ]
    return StubModel(messages=iter([*messages, AIMessage(content=reply)]))


def decision(kind, payout):
    return (
        "record_decision",
        {
            "claim_id": "CLM-1001",
            "decision": kind,
            "payout": payout,
            "reason": "The reason.",
            "policy_section": "3. Trip Delay",
        },
    )


def test_run_declines(api):
    llm = calls(
        ("get_claim", {"claim_id": "CLM-1001"}),
        decision("decline", 0),
        reply="Declined.",
    )
    assert main.run("CLM-1001", "thread-1", llm) == "Declined."
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["decision"]["decision"] == "decline"


def test_run_approves_and_pays_under_the_limit(api):
    llm = calls(
        decision("approve", 420),
        ("pay_claim", {"claim_id": "CLM-1001", "amount": 420}),
        reply="Approved and paid $420.00.",
    )
    main.run("CLM-1001", "thread-1", llm)
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "decided"
    assert claim["payment"]["amount"] == 420.0


def test_run_over_the_limit_waits_for_sign_off(api):
    llm = calls(
        decision("approve", 1250),
        ("pay_claim", {"claim_id": "CLM-1001", "amount": 1250}),
        reply="Approved; the payment waits for sign-off.",
    )
    main.run("CLM-1001", "thread-1", llm)
    claim = api.get("/api/claims/CLM-1001").json()
    assert claim["status"] == "awaiting_signoff"
    assert claim["payment"] is None
    steps = api.get("/api/claims/CLM-1001/steps").json()
    refusal = steps[3]["content"]
    assert refusal.startswith("pay_claim: Error 409")
    assert "sign-off" in refusal


def test_steps_match_the_run(api):
    llm = calls(
        ("get_policy_wording", {}),
        decision("refer", 0),
        reply="Referred.",
    )
    main.run("CLM-1001", "thread-1", llm)
    steps = api.get("/api/claims/CLM-1001/steps").json()
    assert [s["kind"] for s in steps] == [
        "tool_call",
        "tool_result",
        "tool_call",
        "tool_result",
        "reply",
    ]
    assert steps[0]["content"] == "get_policy_wording({})"
    assert steps[1]["content"].startswith("get_policy_wording: {")
    assert steps[1]["content"].endswith("…")
    assert len(steps[1]["content"]) == 201
    assert steps[2]["content"].startswith('record_decision({"claim_id": "CLM-1001"')
    assert steps[4]["content"] == "Referred."


def test_read_tools(api):
    assert '"plan":"premium"' in main.get_policy.invoke({"policy_id": "POL-2001"})
    history = main.get_claim_history.invoke({"customer_id": "CUS-3001"})
    assert "CLM-0412" in history


def test_cli_works_waiting_claims_in_order(api, monkeypatch, capsys):
    api.post("/api/claims/CLM-1002/start")
    worked = []

    def fake_run(claim_id, thread_id):
        worked.append(claim_id)
        if claim_id == "CLM-1001":
            api.post("/api/claims/CLM-1001/start")
            api.post(
                "/api/claims/CLM-1001/decision",
                json={
                    "decision": "approve",
                    "payout": 1250,
                    "reason": "r",
                    "policy_section": "s",
                },
            )

    monkeypatch.setattr(cli, "run", fake_run)
    cli.main([])
    queue = [c["claim_id"] for c in api.get("/api/claims").json()]
    assert worked == [c for c in queue if c != "CLM-1002"]
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "CLM-1001: approve $1,250.00 (awaiting_signoff)"
    assert lines[1] == "CLM-1003: waiting, no decision recorded"


def test_cli_works_one_claim(api, monkeypatch, capsys):
    worked = []
    monkeypatch.setattr(cli, "run", lambda claim_id, _: worked.append(claim_id))
    cli.main(["CLM-1005"])
    assert worked == ["CLM-1005"]
    assert capsys.readouterr().out == "CLM-1005: waiting, no decision recorded\n"


def test_model_name(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    assert main.model().model_name == "openai/gpt-6-luna"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    assert main.model().model_name == "openrouter/free"


def test_missing_key_leaves_the_claim_waiting(api, monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(KeyError):
        main.run("CLM-1001", "thread-1")
    assert api.get("/api/claims/CLM-1001").json()["status"] == "waiting"
