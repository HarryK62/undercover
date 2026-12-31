from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from jwt import PyJWKClient
from openrouter.decisions import Decisions

from backend import agent_service
from backend.main import app
from backend.tests import tokens
from backend.tests.jev import Judge


@pytest.fixture(autouse=True)
def no_supabase(monkeypatch):
    """The tests never reach Supabase, whatever is in the environment."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def supabase_auth(monkeypatch):
    """The project's public keys are the tests' own, and nothing is fetched."""
    monkeypatch.setenv("VITE_SUPABASE_URL", tokens.SUPABASE)
    monkeypatch.setattr(PyJWKClient, "fetch_data", lambda self: tokens.JWKS)


@pytest.fixture(autouse=True)
def api_key(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_API_KEY", tokens.API_KEY)


@pytest.fixture(autouse=True)
def no_runtime(monkeypatch):
    """The agent is on this machine, so no test calls AWS."""
    monkeypatch.delenv("UNDERCOVER_AGENT", raising=False)
    monkeypatch.delenv("UNDERCOVER_AGENT_RUNTIME", raising=False)
    monkeypatch.delenv("UNDERCOVER_COPILOT", raising=False)
    monkeypatch.delenv("UNDERCOVER_COPILOT_RUNTIME", raising=False)


@pytest.fixture(autouse=True)
def judge(monkeypatch):
    """The judge gives every claim a B, unless a test says otherwise."""
    stub = Judge()
    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.setattr(Decisions, "create_async", stub.create_async)
    return stub


@pytest.fixture(autouse=True)
def told(monkeypatch):
    """The claims the backend told the agent about. The tests never
    reach a real agent."""
    claims = []
    monkeypatch.setattr(agent_service, "resume_claim", claims.append)
    return claims


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    """A client with the agent's key. A test of a handler's operation signs in."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    with TestClient(app, headers=tokens.AGENT) as test_client:
        yield test_client


def answered(sent, replies, payload):
    sent.append(payload)
    if isinstance(replies[-1], Exception):
        raise replies[-1]
    return replies[-1]


@pytest.fixture
def copilots():
    """The Copilot, as `service` is the agent."""
    return [], [httpx.Response(200, json={"accepted": True})]


@pytest.fixture(autouse=True)
def service(monkeypatch, copilots):
    """The agent, as a reply the test chooses, and the payloads it was sent. It takes
    all work unless a test says otherwise, and does none of it."""
    sent = []
    replies = [httpx.Response(200, json={"accepted": True})]

    def post(url, json, headers, timeout):
        if url == "http://127.0.0.1:8081/invocations":
            assert headers == {}
            asked, answers = copilots
            return answered(asked, answers, json)
        assert url == "http://127.0.0.1:8080/invocations"
        assert headers == {"Authorization": f"Bearer {tokens.API_KEY}"}
        assert timeout == agent_service.TIMEOUT
        return answered(sent, replies, json)

    monkeypatch.setattr(agent_service.httpx, "post", post)
    return sent, replies
