"""The Copilot as the backend reaches it: by HTTP, and on AgentCore Runtime."""

import json

import boto3
import httpx
import pytest
from botocore import exceptions as aws

from backend import agent_service, copilot_service, db
from backend.tests.test_agent_service import ARN, Runtime
from backend.tests.test_copilot import ANSWER as DONE
from backend.tests.test_copilot import CARD, begin, place, post, send, shown
from backend.tests.tokens import DANA

SIGN_IN = DANA["Authorization"].removeprefix("Bearer ")
NOT_TAKEN = "The Copilot couldn't take this. Check that it's running, then try again."


@pytest.fixture
def runtime(monkeypatch):
    stand_in = Runtime()
    monkeypatch.setenv("UNDERCOVER_COPILOT_RUNTIME", ARN)
    monkeypatch.setattr(boto3, "Session", stand_in)
    return stand_in


@pytest.fixture
def waits(monkeypatch):
    waited = []
    monkeypatch.setattr(agent_service.time, "sleep", waited.append)
    return waited


def client_error(code):
    return aws.ClientError({"Error": {"Code": code, "Message": "No"}}, "Invoke")


def test_each_message_and_answer_goes_with_the_sign_in(client, copilots):
    # The `copilots` fixture checks the address, and that no key is sent.
    sent, _ = copilots
    started = begin(client)
    post(client, f"{place(started)}/finish", DONE)
    send(client, started)
    second = {"turn_id": 2, **shown(client, started)}["turn_id"]
    path = place(started).rpartition("/")[0]
    post(client, f"{path}/{second}/pause", CARD)
    post(client, f"{path}/{second}/answer", {"confirmed": True})
    assert [payload["operation"] for payload in sent] == [
        "start_turn",
        "start_turn",
        "answer_confirmation",
    ]
    assert sent[-1] == {
        "operation": "answer_confirmation",
        "conversation_id": started["conversation_id"],
        "turn_id": second,
        "sign_in": SIGN_IN,
    }


def test_the_sign_in_isnt_kept(client):
    started = begin(client)
    assert SIGN_IN not in json.dumps(shown(client, started))
    assert SIGN_IN.encode() not in db.db_path().read_bytes()


@pytest.mark.parametrize(
    ("reply", "said"),
    [
        (httpx.ConnectError("refused"), NOT_TAKEN),
        (httpx.Response(500, json={"error": "No"}), NOT_TAKEN),
        (httpx.Response(200, json={"refused": "Sign in again."}), "Sign in again."),
    ],
)
def test_a_turn_that_wasnt_taken_fails_with_the_reason(client, copilots, reply, said):
    sent, replies = copilots
    replies.append(reply)
    (turn,) = begin(client)["turns"]
    assert (turn["state"], turn["error"]) == ("failed", said)
    replies.pop()
    conversation = client.get("/api/copilot/conversations", headers=DANA).json()[0]
    assert send(client, conversation).json()["turns"][-1]["state"] == "working"


@pytest.mark.parametrize(
    "reply",
    [httpx.ReadTimeout("slow"), httpx.Response(200, content=b'{"accep')],
)
def test_a_turn_we_cant_know_about_stays_working(client, copilots, reply):
    copilots[1].append(reply)
    (turn,) = begin(client)["turns"]
    assert (turn["state"], turn["error"]) == ("working", None)


def test_its_runtime_has_a_session_for_each_conversation(client, runtime, copilots):
    started = begin(client)
    post(client, f"{place(started)}/finish", DONE)
    send(client, started)
    other = begin(client)
    assert copilots[0] == []
    assert [request["runtimeSessionId"] for request in runtime.asked] == [
        started["conversation_id"],
        started["conversation_id"],
        other["conversation_id"],
    ]
    first = runtime.asked[0]
    assert first["agentRuntimeArn"] == ARN
    assert json.loads(first["payload"])["sign_in"] == SIGN_IN
    assert "the-tests-api-key" not in str(first)


def test_a_conflict_on_runtime_is_tried_again(client, runtime, waits):
    replies = [client_error("RetryableConflictException")] * 2
    answer = runtime.invoke_agent_runtime

    def invoke(**request):
        runtime.reply = replies.pop() if replies else {"accepted": True}
        return answer(**request)

    runtime.invoke_agent_runtime = invoke
    assert begin(client)["turns"][0]["state"] == "working"
    assert (len(runtime.asked), waits) == (3, [0.5, 1])


def test_a_conflict_that_goes_on_fails_the_turn(client, runtime, waits):
    runtime.reply = client_error("RetryableConflictException")
    (turn,) = begin(client)["turns"]
    assert (turn["state"], turn["error"]) == ("failed", NOT_TAKEN)
    assert (len(runtime.asked), sum(waits)) == (5, 5)


@pytest.mark.parametrize(
    "reply",
    [
        client_error("ConflictException"),
        client_error("RuntimeClientError"),
        aws.ReadTimeoutError(endpoint_url="https://x"),
    ],
)
def test_nothing_else_on_runtime_is_tried_again(client, runtime, waits, reply):
    runtime.reply = reply
    begin(client)
    assert (len(runtime.asked), waits) == (1, [])


def test_the_copilots_address_can_be_changed(monkeypatch):
    assert copilot_service.url() == "http://127.0.0.1:8081"
    monkeypatch.setenv("UNDERCOVER_COPILOT", "https://copilot.example.com")
    assert copilot_service.url() == "https://copilot.example.com"
