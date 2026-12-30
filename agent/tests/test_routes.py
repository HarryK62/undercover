"""The claim agent's tools and its payment, through a stand-in Gateway and directly."""

import asyncio
from concurrent.futures import ThreadPoolExecutor

import boto3
import httpx
import pytest
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.memory import InMemorySaver

from agent import __main__, api, direct, gateway, harness, tools
from agent.tests.stubs import calls, checker, claim_graph, decision
from agent.tests.test_sign_off import resume
from backend import agent_service
from backend.tests.tokens import DANA, MARCUS

LINE = {
    "description": "Hotel night",
    "amount": 420,
    "quantity": 1,
    "kind": "expense",
    "nights": 0,
    "hours": 0,
}
PAYOUT = {"benefit": "trip_delay", "lines": [LINE], "paid_by_others": 0}


@pytest.fixture(params=["direct", "gateway"])
def route(request):
    """Each route in turn, as the claim's page names its tools."""
    if request.param == "gateway":
        request.getfixturevalue("on_gateway")
        return gateway
    return direct


def work(llm, claim_id="CLM-1001", saver=None, check=None):
    graph = claim_graph(llm, saver or InMemorySaver(), check)
    return harness.work_claim(claim_id, graph, None)


def claim(client, claim_id="CLM-1001"):
    return client.get(f"/api/claims/{claim_id}").json()


def steps(client, claim_id="CLM-1001"):
    listed = client.get(f"/api/claims/{claim_id}/steps").json()
    return [(s["kind"], s["content"]) for s in listed]


def test_the_model_gets_the_same_tools_on_each_route():
    direct_tools = [
        convert_to_openai_tool(t) for t in tools.claim_tools(direct, 1, remembers=False)
    ]
    gateway_tools = [
        convert_to_openai_tool(t)
        for t in tools.claim_tools(gateway, 1, remembers=False)
    ]
    assert direct_tools == gateway_tools
    inputs = {
        t["function"]["name"]: list(t["function"]["parameters"]["properties"])
        for t in direct_tools
    }
    assert inputs["get_claim"] == []
    assert inputs["get_policy"] == []
    assert inputs["get_claim_history"] == []
    # Who decides is ours to say, not the model's.
    assert inputs["record_decision"] == ["decision", "payout", "reason", "section"]
    assert inputs["calculate_payout"] == ["benefit", "lines", "paid_by_others"]


def test_each_route_gives_the_claim_as_the_check_reads_it(api_client, route):
    llm = calls(("get_claim", {}), decision("decline", 0), reply="Declined.")
    check = checker()
    work(llm, check=check)
    assert llm.seen[1] == check.seen[0]


def test_a_claim_is_worked_and_paid_on_each_route(api_client, route):
    llm = calls(
        ("get_policy", {}),
        ("get_claim_history", {}),
        ("calculate_payout", PAYOUT),
        decision("approve", 420),
        reply="Approved.",
    )
    assert work(llm).line == "CLM-1001: approve $420.00 (decided)"
    assert '"plan": "premium"' in llm.seen[1]
    assert "CLM-0412" in llm.seen[2]
    assert claim(api_client)["payment"]["amount"] == 420.0
    assert steps(api_client)[-1] == ("payment", "Paid $420.00")
    named = [text for kind, text in steps(api_client) if kind == "tool_call"]
    assert named[0] == f"{route.shown('get_policy')}({{}})"


def test_the_tools_and_the_payment_go_through_the_gateway(api_client, on_gateway):
    llm = calls(
        ("get_claim", {}),
        ("get_policy", {}),
        ("get_claim_history", {}),
        ("calculate_payout", PAYOUT),
        decision("approve", 420),
        reply="Approved.",
    )
    work(llm)
    # Not the bookkeeping, nor the check's own read of the claim.
    called = [name.removeprefix("undercover-app___") for name, _ in on_gateway.called]
    assert called == [
        "get_claim",
        "get_policy",
        "get_claim_history",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    ]
    assert on_gateway.called[1][1] == {"policy_id": "POL-2001"}
    assert on_gateway.called[2][1] == {"customer_id": "CUS-3001"}


def test_a_refused_approval_is_put_right_on_each_route(api_client, route):
    llm = calls(
        decision("approve", 420),
        ("calculate_payout", PAYOUT),
        decision("approve", 400),
        decision("approve", 420),
        reply="Approved.",
    )
    llm.calculates = False
    assert work(llm).line == "CLM-1001: approve $420.00 (decided)"
    assert "section 14. It needs a calculation from this attempt" in llm.seen[1]
    assert "$420.00, not $400.00" in llm.seen[3]
    record = claim(api_client)["decision"]
    assert record["calculation"]["payout"] == 420.0
    assert record["calculation"]["lines"] == [{"step": "Hotel night", "amount": 420.0}]
    assert record["decided_by"] == "UnderCover Agent, version 1"
    # The page shows each refusal, then the agent's next attempt.
    recorded = route.shown("record_decision")
    told = [
        (kind, text.split(maxsplit=1)[0][: len(recorded)])
        for kind, text in steps(api_client)
        if text.startswith(recorded)
    ]
    assert told == [
        ("tool_call", recorded),
        ("refusal", recorded),
        ("tool_call", recorded),
        ("refusal", recorded),
        ("tool_call", recorded),
        ("tool_result", recorded),
    ]


def test_the_context_layer_answers_on_each_route(api_client, route):
    llm = calls(
        ("lookup_term", {"term": "carrier"}),
        ("read_section", {"document": "claims_manual", "number": 99}),
        decision("decline", 0),
        reply="Declined.",
    )
    assert work(llm).status == "decided"
    assert "An airline, railway" in llm.seen[1]
    assert llm.seen[2].startswith("Error")
    assert "Section 99 of the claims_manual not found" in llm.seen[2]


def test_the_context_layers_tools_have_a_target_of_their_own(api_client, on_gateway):
    work(calls(("get_claim_rules", {}), decision("decline", 0), reply="Declined."))
    assert on_gateway.called[0] == ("undercover-context___get_claim_rules", {})


def test_the_page_names_every_tool_as_its_route_does(api_client, route):
    llm = calls(
        ("get_claim", {}),
        ("lookup_term", {"term": "carrier"}),
        decision("decline", 0),
        reply="Declined.",
    )
    work(llm)
    called = [t.split("(")[0] for kind, t in steps(api_client) if kind == "tool_call"]
    if route is gateway:
        assert called == [
            "undercover-app___get_claim",
            "undercover-context___lookup_term",
            "undercover-app___record_decision",
        ]
    else:
        assert called == ["get_claim", "lookup_term", "record_decision"]


def test_the_context_layer_is_on_this_machine_unless_told(monkeypatch):
    asked = []
    monkeypatch.delenv("UNDERCOVER_CONTEXT")
    monkeypatch.setattr(
        direct.mcp_client, "call_tool", lambda url, *rest: asked.append(url) or "{}"
    )
    direct.call("get_claim_rules", {})
    assert asked == ["http://127.0.0.1:8006/mcp"]


def test_a_refusal_by_the_app_is_a_refusal_on_each_route(api_client, route):
    llm = calls(
        ("record_decision", {**decision("decline", 5)[1]}),
        decision("decline", 0),
        reply="Declined.",
    )
    assert work(llm).status == "decided"
    assert "422" in llm.seen[1]
    assert "section 14. It needs a payout of zero" in llm.seen[1]


def test_a_tool_the_gateway_refuses_doesnt_stop_the_claim(api_client, on_gateway):
    on_gateway.forbidden = {"undercover-app___get_policy"}
    llm = calls(("get_policy", {}), decision("decline", 0), reply="Declined.")
    assert work(llm).status == "decided"
    assert llm.seen[1].startswith("The Gateway refused this: Tool Execution Denied")
    ((kind, text),) = [s for s in steps(api_client) if "Gateway refused" in s[1]]
    assert kind == "refusal"
    assert text.startswith("undercover-app___get_policy: The Gateway refused")


@pytest.fixture
def held(api_client, on_gateway):
    """A claim approved within the app's limit, whose payment the Gateway refused."""
    api_client.put("/api/settings", json=raised(api_client), headers=DANA)
    saver = InMemorySaver()
    graph = claim_graph(calls(decision("approve", 1250), reply="Approved."), saver)
    outcome = harness.work_claim("CLM-1001", graph, None)
    assert outcome.line == "CLM-1001: approve $1,250.00 (awaiting_signoff)"
    return graph


def raised(client):
    """The settings, with the approval limit above the Gateway's."""
    settings = client.get("/api/settings", headers=DANA).json()["settings"]
    return {**settings, "approval_limit": 5000}


def test_a_payment_the_gateway_refuses_waits_for_a_sign_off(
    api_client, held, monkeypatch
):
    waiting = claim(api_client)
    assert (waiting["needs_sign_off"], waiting["payment"]) == (False, None)
    kind, text = steps(api_client)[-1]
    assert kind == "refusal"
    assert text.startswith("undercover-app___pay_claim: The Gateway refused this")

    monkeypatch.setattr(
        agent_service, "resume_claim", lambda claim_id: resume(claim_id, held)
    )
    # Within the app's own limit, so any handler may sign it off.
    signed = api_client.post("/api/claims/CLM-1001/sign-off", headers=MARCUS).json()
    assert (signed["status"], signed["payment"]["amount"]) == ("decided", 1250.0)
    again = api_client.post("/api/claims/CLM-1001/sign-off", headers=MARCUS)
    assert again.status_code == 409
    thread = harness.thread("CLM-1001", signed["thread_id"], None)
    assert held.get_state(thread).next == ()


def test_requests_are_signed_for_agentcore(api_client, on_gateway):
    gateway.call("get_claim", {"claim_id": "CLM-1001"})
    assert len(on_gateway.headers) == 3
    for headers in on_gateway.headers:
        scheme, credential = headers["authorization"].split(", ")[0].split(" ")
        assert scheme == "AWS4-HMAC-SHA256"
        assert credential.startswith("Credential=AKIDEXAMPLE/")
        assert credential.endswith("/eu-west-2/bedrock-agentcore/aws4_request")
        assert headers["x-amz-security-token"] == "a-session-token"


def test_the_gateway_needs_credentials(monkeypatch, on_gateway):
    monkeypatch.setattr(gateway.boto3, "Session", NoCredentials)
    with pytest.raises(RuntimeError, match="needs AWS credentials"):
        gateway.call("get_claim", {"claim_id": "CLM-1001"})


class NoCredentials:
    region_name = "eu-west-2"

    def __init__(self, botocore_session):
        pass

    def get_credentials(self):
        return None


def test_the_credentials_are_fetched_once_for_every_call(monkeypatch, on_gateway):
    made = []

    class Counted(boto3.Session):
        def __init__(self, **given):
            made.append(given["botocore_session"])
            super().__init__(**given)

    monkeypatch.setattr(gateway.boto3, "Session", Counted)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: gateway.Signed(), range(16)))
    gateway.call("get_claim", {"claim_id": "CLM-1001"})
    assert len(made) == 1
    assert made[0].get_config_variable("metadata_service_num_attempts") == 5


def test_credentials_that_couldnt_be_fetched_are_fetched_again(monkeypatch, on_gateway):
    with monkeypatch.context() as failing:
        failing.setattr(gateway.boto3, "Session", NoCredentials)
        with pytest.raises(RuntimeError, match="needs AWS credentials"):
            gateway.Signed()
    gateway.call("get_claim", {"claim_id": "CLM-1001"})
    assert len(on_gateway.headers) == 3


def test_a_gateway_that_cant_be_reached_is_tried_again(
    api_client, on_gateway, monkeypatch
):
    real, tries = gateway.mcp_client.call_tool, []

    def unreliable(url, *rest):
        tries.append(url)
        # Nothing listens on port 9.
        return real("http://127.0.0.1:9/mcp" if len(tries) < 3 else url, *rest)

    monkeypatch.setattr(gateway.mcp_client, "call_tool", unreliable)
    llm = calls(("get_policy", {}), decision("decline", 0), reply="Declined.")
    assert work(llm).status == "decided"
    assert len(tries) == 4
    assert claim(api_client)["attempts"] == 1


def test_a_server_that_is_down_raises_httpx_error():
    with pytest.raises(httpx.ConnectError):
        gateway.mcp_client.call_tool("http://127.0.0.1:9/mcp", "x", {})


@pytest.mark.parametrize("fault", [{"broken": "Internal error"}, {"status": 403}])
def test_any_other_error_from_the_gateway_fails_the_attempt(
    api_client, on_gateway, fault
):
    for name, value in fault.items():
        setattr(on_gateway, name, value)
    llm = calls(("get_policy", {}), reply="Never asked.")
    worked = work(llm)
    assert worked.status == "waiting"
    assert "Gateway refused" not in worked.line


def test_the_command_line_uses_settings_made_after_the_imports(
    api_client, on_gateway, monkeypatch
):
    models = iter([checker(), calls(decision("decline", 0), reply="Declined.")])
    monkeypatch.setattr(__main__, "model", lambda setup: next(models))
    __main__.main(["CLM-1001"])
    assert claim(api_client)["status"] == "decided"
    assert [name for name, _ in on_gateway.called] == [
        "undercover-app___record_decision"
    ]


def test_a_call_leaves_the_threads_event_loop_alone(api_client, on_gateway):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        gateway.call("get_claim", {"claim_id": "CLM-1001"})
        assert asyncio.get_event_loop() is loop
    finally:
        loop.close()
        asyncio.set_event_loop(None)


def test_the_backend_may_be_elsewhere(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_API", "https://app.example")
    assert api.backend().base_url.host == "app.example"
