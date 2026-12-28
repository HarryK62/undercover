import asyncio
import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt import PyJWKClient, PyJWKClientConnectionError

from backend import auth, main
from backend.tests.tokens import DANA, EMAILS, MARCUS, token

EMAIL = EMAILS["HND-01"]
# Every action a handler takes. Each needs a signed-in handler.
ACTIONS = [
    ("POST", "/api/claims/CLM-1001/sign-off"),
    ("POST", "/api/dispatches"),
    ("POST", "/api/evaluations"),
    ("PUT", "/api/settings"),
    ("POST", "/api/rounds"),
    ("POST", "/api/rounds/1/stop"),
    ("POST", "/api/proposals/1/approve"),
    ("POST", "/api/proposals/1/reject"),
]


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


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
