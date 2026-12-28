import pytest
from fastapi.testclient import TestClient
from jwt import PyJWKClient
from openrouter.decisions import Decisions

from agent import api, dispatcher, harness, service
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
def judge(monkeypatch):
    """The judge gives every claim a B, unless a test says otherwise."""
    stub = Judge()
    monkeypatch.delenv("MODEL_NAME", raising=False)
    monkeypatch.setattr(Decisions, "create_async", stub.create_async)
    return stub


@pytest.fixture(autouse=True)
def told(monkeypatch):
    """The claims the backend told the agent's service about. The tests never
    reach a real agent."""
    claims = []
    monkeypatch.setattr(agent_service, "resume_claim", claims.append)
    return claims


@pytest.fixture(autouse=True)
def service_ready(monkeypatch):
    """The service is ready, without building a real graph when a test starts it."""
    monkeypatch.setattr(service, "get_ready", lambda: None)
    service.ready.set()


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    """What a test looks at the backend with, as Dana and with the agent's key. The
    agent's own client has neither, so its requests must bring the key."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    monkeypatch.setattr(api, "backend", lambda: TestClient(app))
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)
    monkeypatch.setattr(dispatcher, "FIRST_WAIT", 0)
    with TestClient(app, headers=tokens.DANA | tokens.AGENT) as client:
        yield client
