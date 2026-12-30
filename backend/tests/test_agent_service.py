"""The agent as the backend reaches it: by HTTP, and on AgentCore Runtime."""

import io
import json

import boto3
import httpx
import pytest
from botocore import exceptions as aws
from botocore.response import StreamingBody

from backend import agent_service
from backend.tests.test_runs import finish
from backend.tests.tokens import DANA

ARN = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/agent-x"
NOT_TAKEN = "The agent couldn't take this. Check that it's running, then try again."
UNKNOWN = "Reload the page to see whether it went through."


def start(client, agents=5):
    return client.post("/api/dispatches", json={"agents": agents}, headers=DANA)


class Runtime:
    """A stand-in for boto3: what it was asked, and the answer the test chooses."""

    def __init__(self):
        self.asked, self.clients = [], []
        self.reply = {"accepted": True}
        self.keys = self

    def __call__(self):
        return self

    def client(self, name, config):
        self.clients.append((name, config))
        return self

    def get_credentials(self):
        if isinstance(self.keys, Exception):
            raise self.keys
        return self.keys

    def get_frozen_credentials(self):
        return self

    def invoke_agent_runtime(self, **request):
        self.asked.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        body = self.reply
        if not isinstance(body, StreamingBody):
            text = body if isinstance(body, bytes) else json.dumps(body).encode()
            body = StreamingBody(io.BytesIO(text), len(text))
        return {"response": body}


@pytest.fixture
def runtime(monkeypatch):
    stand_in = Runtime()
    monkeypatch.setenv("UNDERCOVER_AGENT_RUNTIME", ARN)
    monkeypatch.setattr(boto3, "Session", stand_in)
    return stand_in


def test_a_dispatch_is_started_with_n(client, service):
    # The `service` fixture checks the address, the key and the timeout.
    assert (agent_service.TIMEOUT.connect, agent_service.TIMEOUT.read) == (5, 20)
    sent, _ = service
    reply = start(client)
    assert (reply.status_code, reply.json()) == (202, {"agents": 5})
    assert sent == [{"operation": "work_run", "run_id": 1}]
    run = client.get("/api/runs/1").json()
    assert (run["kind"], run["agents"]) == ("dispatch", 5)


@pytest.mark.parametrize("agents", [0, 26])
def test_n_is_from_1_to_25(client, service, agents):
    sent, _ = service
    assert start(client, agents).status_code == 422
    assert sent == []


def test_a_refusal_is_passed_on(client, service):
    _, replies = service
    replies.append(httpx.Response(200, json={"refused": "Already running."}))
    reply = start(client)
    assert (reply.status_code, reply.json()["detail"]) == (409, "Already running.")


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ConnectError("refused"),
        httpx.ConnectTimeout("no answer"),
        httpx.Response(401, json={"error": "This needs the agent's key"}),
        httpx.Response(500, json={"error": "Supabase is down"}),
    ],
)
def test_work_the_agent_didnt_take(client, service, reply):
    service[1].append(reply)
    said = start(client)
    assert (said.status_code, said.json()["detail"]) == (503, NOT_TAKEN)
    run = client.get("/api/dispatches/latest", headers=DANA).json()
    assert (run["status"], run["stop_reason"]) == ("stopped", NOT_TAKEN)


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ReadTimeout("slow"),
        httpx.RemoteProtocolError("cut off"),
        httpx.Response(200, content=b'{"accep'),
    ],
)
def test_an_answer_that_never_came(client, service, reply):
    service[1].append(reply)
    said = start(client)
    assert said.status_code == 504
    assert said.json()["detail"].endswith(UNKNOWN)


def test_the_agents_runtime_is_asked_in_a_new_session(client, service, runtime):
    for run_id in (1, 2):
        assert start(client).status_code == 202
        finish(client, run_id)
    assert service[0] == []
    first, second = runtime.asked
    assert json.loads(first["payload"]) == {"operation": "work_run", "run_id": 1}
    assert set(first) == {"agentRuntimeArn", "runtimeSessionId", "payload"}
    assert first["agentRuntimeArn"] == ARN
    assert len(first["runtimeSessionId"]) >= 33
    assert first["runtimeSessionId"] != second["runtimeSessionId"]
    name, config = runtime.clients[0]
    assert name == "bedrock-agentcore"
    assert config.retries == {"total_max_attempts": 1}
    assert (config.connect_timeout, config.read_timeout) == (5, 20)


def test_a_refusal_on_runtime_is_passed_on(client, runtime):
    runtime.reply = {"refused": "Already running."}
    reply = start(client)
    assert (reply.status_code, reply.json()["detail"]) == (409, "Already running.")


@pytest.mark.parametrize(
    "reply",
    [
        aws.EndpointConnectionError(endpoint_url="https://x"),
        aws.ConnectTimeoutError(endpoint_url="https://x"),
        aws.ClientError(
            {"Error": {"Code": "RuntimeClientError", "Message": "500"}}, "Invoke"
        ),
    ],
)
def test_work_the_runtime_didnt_take(client, runtime, reply):
    runtime.reply = reply
    said = start(client)
    assert (said.status_code, said.json()["detail"]) == (503, NOT_TAKEN)


@pytest.mark.parametrize(
    "keys",
    [None, aws.CredentialRetrievalError(provider="sso", error_msg="signed out")],
)
def test_without_aws_credentials_nothing_is_sent(client, runtime, keys):
    runtime.keys = keys
    assert start(client).status_code == 503
    assert runtime.asked == []


@pytest.mark.parametrize(
    "reply",
    [
        aws.ReadTimeoutError(endpoint_url="https://x"),
        aws.ConnectionClosedError(endpoint_url="https://x"),
        StreamingBody(io.BytesIO(b'{"accep'), 20),
        b'{"accep',
    ],
)
def test_an_answer_that_never_came_from_runtime(client, runtime, reply):
    runtime.reply = reply
    said = start(client)
    assert said.status_code == 504
    assert said.json()["detail"].endswith(UNKNOWN)


def test_the_agents_address_can_be_changed(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_AGENT", "https://agent.example.com")
    assert agent_service.url() == "https://agent.example.com"
