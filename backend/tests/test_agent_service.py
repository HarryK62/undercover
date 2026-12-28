import httpx
import pytest

from backend import agent_service


@pytest.fixture
def service(monkeypatch):
    """The agent's service, as a reply the test chooses, and what it was sent."""
    sent = []
    replies = [httpx.Response(202, json={})]

    def post(url, json, timeout):
        sent.append((url, json))
        if isinstance(replies[-1], Exception):
            raise replies[-1]
        return replies[-1]

    monkeypatch.setattr(agent_service.httpx, "post", post)
    return sent, replies


def test_a_dispatch_is_started_with_n(client, service):
    sent, _ = service
    reply = client.post("/api/dispatches", json={"agents": 5})
    assert (reply.status_code, reply.json()) == (202, {"agents": 5})
    assert sent == [("http://127.0.0.1:8002/dispatches", {"agents": 5})]


@pytest.mark.parametrize("agents", [0, 26])
def test_n_is_from_1_to_25(client, service, agents):
    sent, _ = service
    reply = client.post("/api/dispatches", json={"agents": agents})
    assert reply.status_code == 422
    assert sent == []


def test_a_refusal_is_passed_on(client, service):
    _, replies = service
    replies.append(httpx.Response(409, json={"detail": "Already running."}))
    reply = client.post("/api/dispatches", json={"agents": 3})
    assert (reply.status_code, reply.json()["detail"]) == (409, "Already running.")


def test_a_service_that_isnt_running_is_said_so(client, service):
    _, replies = service
    replies.append(httpx.ConnectError("refused"))
    reply = client.post("/api/dispatches", json={"agents": 3})
    assert reply.status_code == 503
    assert "isn't running" in reply.json()["detail"]
    assert client.get("/api/dispatches/latest").json() is None
