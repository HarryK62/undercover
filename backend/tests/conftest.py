from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from backend import agent_service
from backend.main import app


@pytest.fixture(autouse=True)
def no_supabase(monkeypatch):
    """The tests never reach Supabase, whatever is in the environment."""
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def told(monkeypatch):
    """The claims the backend told the agent's service about. The tests never
    reach a real agent."""
    claims = []
    monkeypatch.setattr(agent_service, "resume_claim", claims.append)
    return claims


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    with TestClient(app) as test_client:
        yield test_client
