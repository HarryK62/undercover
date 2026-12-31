import os
import threading

import pytest
from fastapi.testclient import TestClient
from jwt import PyJWKClient
from openrouter.decisions import Decisions

from agent import api, copilot_entrypoint, dispatcher, entrypoint, harness
from agent import gateway as gateway_route
from agent.tests import standin
from backend import agent_service, copilot_service
from backend.main import app
from backend.tests import tokens
from backend.tests.jev import Judge
from context.server import build_server


@pytest.fixture(autouse=True)
def no_supabase(monkeypatch):
    """The tests never reach Supabase, whatever is in the environment."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(scope="session")
def context_layer():
    """The context layer itself, on a port of the tests' own, and its address."""
    with standin.served(build_server().streamable_http_app()) as url:
        yield url


@pytest.fixture(autouse=True)
def direct_route(monkeypatch, context_layer):
    """The agent's tools go to the app and the context layer themselves, whatever is in
    the environment."""
    for name in ("UNDERCOVER_API", "UNDERCOVER_GATEWAY_URL", "UNDERCOVER_MEMORY_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("UNDERCOVER_CONTEXT", context_layer)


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
    """The claims the backend told the agent about. The tests never
    reach a real agent."""
    claims = []
    monkeypatch.setattr(agent_service, "resume_claim", claims.append)
    return claims


@pytest.fixture(autouse=True)
def off_runtime(monkeypatch):
    """The agent runs as on a laptop, and nothing calls AWS, whatever is in the
    environment."""
    for name in list(os.environ):
        if name.startswith(
            ("AGENTCORE_CREDENTIAL_", "UNDERCOVER_AGENT", "UNDERCOVER_COPILOT")
        ):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def agent_ready(monkeypatch):
    """The agent is ready, without opening anything. A test of getting ready clears
    this."""
    ready = threading.Event()
    ready.set()
    monkeypatch.setattr(entrypoint, "ready", ready)
    return ready


@pytest.fixture(autouse=True)
def copilot_ready(monkeypatch):
    """The Copilot is ready too, as `agent_ready` has the agent."""
    ready = threading.Event()
    ready.set()
    monkeypatch.setattr(copilot_entrypoint, "ready", ready)
    return ready


@pytest.fixture(autouse=True)
def copilots_turns(monkeypatch):
    """The turns our app asked the Copilot for. A test works them itself."""
    asked = []
    monkeypatch.setattr(copilot_service, "start", lambda *turn: asked.append(turn))
    return asked


@pytest.fixture
def agent():
    """The agent's AgentCore app."""
    with TestClient(entrypoint.app) as client:
        yield client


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


@pytest.fixture
def on_gateway(api_client, context_layer, monkeypatch, tmp_path):
    """The agent's tools go through a stand-in Gateway, signed with made-up
    credentials."""
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "a-made-up-secret")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "a-session-token")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-2")
    gateway_route.credentials_and_region.cache_clear()
    with standin.gateway(api_client, context_layer) as (gateway, url):
        monkeypatch.setenv("UNDERCOVER_GATEWAY_URL", url)
        yield gateway
    gateway_route.credentials_and_region.cache_clear()
