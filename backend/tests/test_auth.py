import asyncio
import re
import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt import PyJWKClient, PyJWKClientConnectionError

from backend import auth, main
from backend.tests.tokens import AGENT, API_KEY, DANA, EMAILS, MARCUS, token

EMAIL = EMAILS["HND-01"]
KEY = "the agent's key"
EITHER = "the key or a handler"
SIGN_IN = "a signed-in handler"
# Who may use each operation. A new one has to be added here.
ACCESS = {
    "health": "anyone",
    **dict.fromkeys(
        (
            "calculate_payout",
            "start_claim",
            "take_claim",
            "claim_heard",
            "release_claim",
            "record_steps",
            "record_model_call",
            "record_work",
            "record_decision",
            "pay_claim",
            "create_run",
            "list_run_claims",
            "finish_run",
            "run_heard",
            "get_round_work",
            "get_review",
            "round_heard",
            "start_improving",
            "get_improver_view",
            "record_improver_call",
            "record_proposal",
            "check_evaluations",
            "settle_round",
            "finish_round",
            "get_check_setup",
            "hold_claim",
        ),
        KEY,
    ),
    **dict.fromkeys(
        (
            "get_claim",
            "get_policy",
            "get_claim_history",
            "get_current_configuration",
            "get_configuration",
            "get_agent_document",
            "get_run",
        ),
        EITHER,
    ),
    **dict.fromkeys(
        (
            "list_claims",
            "list_steps",
            "list_handlers",
            "get_me",
            "get_latest_dispatch",
            "list_evaluations",
            "get_evaluation",
            "list_versions",
            "get_version_diff",
            "list_recipes",
            "get_recipe_diff",
            "get_settings",
            "list_rounds",
            "get_round",
            "sign_off",
            "send_back_claim",
            "start_dispatch",
            "start_evaluation",
            "update_settings",
            "start_round",
            "stop_round",
            "approve_proposal",
            "reject_proposal",
            "find_customers",
            "get_customer",
            "check_sign_off",
            "check_amendment",
            "amend_claim",
            "check_settlement",
            "settle_claim",
            "get_payouts_over_limit",
            "list_conversations",
            "get_conversation",
            "start_conversation",
            "send_message",
            "answer_confirmation",
            "get_turn_work",
            "record_copilot_step",
            "end_copilot_step",
            "pause_turn",
            "finish_turn",
            "fail_turn",
        ),
        SIGN_IN,
    ),
}
# Every action a handler takes. Each needs a signed-in handler.
ACTIONS = [
    ("POST", "/api/claims/CLM-1001/sign-off"),
    ("POST", "/api/claims/CLM-1001/send-back"),
    ("POST", "/api/claims/CLM-1001/amendment/check"),
    ("POST", "/api/claims/CLM-1001/amendment"),
    ("POST", "/api/claims/CLM-1001/settlement/check"),
    ("POST", "/api/claims/CLM-1001/settlement"),
    ("POST", "/api/dispatches"),
    ("POST", "/api/evaluations"),
    ("PUT", "/api/settings"),
    ("POST", "/api/rounds"),
    ("POST", "/api/rounds/1/stop"),
    ("POST", "/api/proposals/1/approve"),
    ("POST", "/api/proposals/1/reject"),
    ("POST", "/api/copilot/conversations"),
    ("POST", "/api/copilot/conversations/1/turns"),
    ("POST", "/api/copilot/conversations/1/turns/1/answer"),
]


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture
def stranger(client):
    """A client that sends nothing to say who it is."""
    del client.headers["X-API-Key"]
    return client


def operations():
    """Each operation's id, method and a path to try it at."""
    for path, methods in main.app.openapi()["paths"].items():
        for method, operation in methods.items():
            yield operation["operationId"], method, re.sub(r"{\w+}", "1", path)


def test_every_operation_lets_in_only_those_it_should(stranger, service):
    found = list(operations())
    assert {name for name, _, _ in found} == set(ACCESS)
    for name, method, path in found:
        access = ACCESS[name]
        for headers, allowed in (
            ({}, False),
            ({"X-API-Key": "wrong"}, False),
            (AGENT, access in {KEY, EITHER}),
            (DANA, access in {SIGN_IN, EITHER}),
        ):
            reply = stranger.request(method, path, headers=headers)
            refused = reply.status_code == 401
            assert refused != (allowed or access == "anyone"), (name, headers)


def test_the_right_key_works(stranger):
    path = "/api/claims/CLM-1001/start"
    assert stranger.post(path).status_code == 401
    wrong = stranger.post(path, headers={"X-API-Key": f"{API_KEY}x"})
    assert (wrong.status_code, wrong.json()["detail"]) == (
        401,
        "This needs the agent's API key",
    )
    started = stranger.post(path, headers=AGENT, json={"run_id": None})
    assert started.json()["status"] == "in_progress"


def test_a_shared_read_takes_the_key_or_a_sign_in(stranger):
    path = "/api/claims/CLM-1001"
    assert stranger.get(path).status_code == 401
    assert stranger.get(path, headers=bearer("x")).status_code == 401
    read = stranger.get(path, headers=AGENT)
    assert read.status_code == 200
    assert read.json() == stranger.get(path, headers=DANA).json()


@pytest.mark.parametrize("unset", [None, ""])
def test_with_no_key_set_only_handlers_get_in(stranger, monkeypatch, unset):
    if unset is None:
        monkeypatch.delenv("UNDERCOVER_API_KEY")
    else:
        monkeypatch.setenv("UNDERCOVER_API_KEY", unset)
    assert len(stranger.get("/api/claims", headers=DANA).json()) == 26
    assert stranger.get("/api/claims/CLM-1001", headers=DANA).status_code == 200
    for key in ({}, {"X-API-Key": ""}, AGENT):
        assert stranger.get("/api/configuration/check", headers=key).status_code == 401
        assert stranger.get("/api/claims/CLM-1001", headers=key).status_code == 401


def test_a_sign_in_finds_its_handler(client):
    assert client.get("/api/me", headers=DANA).json() == {
        "handler_id": "HND-01",
        "name": "Dana Whitfield",
        "role": "Senior Claims Handler",
        "can_approve_over_limit": True,
    }
    marcus = client.get("/api/me", headers=MARCUS).json()
    assert (marcus["handler_id"], marcus["can_approve_over_limit"]) == ("HND-02", False)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        bearer("not-a-token"),
        bearer(token(EMAIL, exp=time.time() - 60)),
        bearer(token(EMAIL, aud="anon")),
        bearer(token(EMAIL, key=ec.generate_private_key(ec.SECP256R1()))),
        bearer(
            token(EMAIL, key="a shared secret of thirty-two bytes", algorithm="HS256")
        ),
        bearer(token(EMAIL, key=None, algorithm="none")),
        bearer(token("someone@example.com")),
    ],
    ids=[
        "no token",
        "nonsense",
        "expired",
        "another audience",
        "another key",
        "a shared secret",
        "unsigned",
        "not a handler",
    ],
)
def test_a_bad_sign_in_is_refused(client, headers):
    reply = client.get("/api/me", headers=headers)
    assert reply.status_code == 401
    assert reply.json()["detail"]


@pytest.mark.parametrize(("method", "path"), ACTIONS)
def test_every_action_needs_a_sign_in(client, service, told, method, path):
    # The client has the agent's key, which never stands in for a handler.
    assert client.headers["X-API-Key"] == API_KEY
    assert client.request(method, path).status_code == 401
    assert client.request(method, path, headers=bearer("x")).status_code == 401
    assert (service[0], told) == ([], [])


def test_the_keys_are_fetched_without_a_turn_on_the_database(client, monkeypatch):
    """A slow fetch must not keep others from the database, nor sign anyone out."""
    turns = asyncio.Semaphore(1)
    monkeypatch.setattr(main.app.state, "turns", turns)
    held = []

    def slow(self):
        held.append(turns.locked())
        raise PyJWKClientConnectionError("Timed out")

    monkeypatch.setattr(PyJWKClient, "fetch_data", slow)
    auth.project_keys.cache_clear()
    reply = client.post("/api/claims/CLM-1003/sign-off", headers=DANA)
    assert reply.status_code == 503
    assert set(held) == {False}
    assert auth.project_keys("http://supabase.test").timeout == 5
