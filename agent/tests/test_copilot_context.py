"""The Copilot's lookups in the context layer, on both routes."""

import json

import pytest

from agent import api, copilot_context, copilot_tools
from agent.tests.handlers import Talk, results, says
from context.server import TOOLS

LOOKUPS = [
    ("lookup_term", {"term": "Deductible"}, "glossary.yaml"),
    ("describe_fields", {"record": "claim"}, "data_dictionary.yaml"),
    ("get_plan", {"plan": "premium"}, "plans.yaml"),
    ("get_claim_rules", {}, "claim_rules.yaml"),
    ("search_reference_data", {"query": "rome"}, "reference_data.yaml"),
    ("search_documents", {"query": "deductible"}, "policy_wording.md"),
    ("read_section", {"document": "claims_manual", "number": 14}, "claims_manual.md"),
]


@pytest.fixture(autouse=True)
def fresh():
    copilot_context.lookups.cache_clear()
    yield
    copilot_context.lookups.cache_clear()


@pytest.fixture(params=["direct", "gateway"])
def route(request, api_client):
    if request.param == "gateway":
        request.getfixturevalue("on_gateway")
    return request.param


def test_the_seven_lookups_are_the_same_on_both_routes(route):
    found = copilot_context.lookups()
    assert [tool.name for tool in found] == [tool.__name__ for tool in TOOLS]
    assert not {tool.name for tool in found} & api.OPERATIONS


def test_each_lookup_answers_with_its_source(route, api_client):
    talk = Talk(api_client)
    llm = says([(name, given) for name, given, _ in LOOKUPS], "There.")
    talk.ask("Look it all up", llm)
    assert [step["tool"] for step in talk.turn()["steps"]] == [
        name for name, _, _ in LOOKUPS
    ]
    for (_, _, file), step, told in zip(
        LOOKUPS, talk.turn()["steps"], results(llm), strict=True
    ):
        assert (step["kind"], step["state"]) == ("context", "done")
        assert file in [source["file"] for source in step["sources"]]
        assert json.loads(told)["sources"]


def test_a_lookup_that_is_refused_says_why(route, api_client):
    talk = Talk(api_client)
    wrong = ("read_section", {"document": "claims_manual", "number": 99})
    llm = says(wrong, "There is none.")
    talk.ask("Read section 99", llm)
    assert "Section 99 of the claims_manual not found" in results(llm)[0]
    assert talk.cards() == [("read_section", "claims_manual, section 99", "refused")]


def test_the_gateways_policy_can_refuse_a_lookup(api_client, on_gateway):
    on_gateway.forbidden.add("undercover-context___get_claim_rules")
    talk = Talk(api_client)
    llm = says(("get_claim_rules", {}), "Refused.")
    talk.ask("What are the rules?", llm)
    assert "Tool Execution Denied" in results(llm)[0]
    assert talk.cards()[0][2] == "refused"


def test_every_request_to_the_gateway_is_signed(api_client, on_gateway):
    Talk(api_client).ask("Look", says(("get_claim_rules", {}), "There."))
    assert on_gateway.headers
    for headers in on_gateway.headers:
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256")
    assert all(name.startswith("undercover-context") for name, _ in on_gateway.called)


def test_the_tools_are_listed_once(api_client, on_gateway):
    copilot_context.lookups()
    asked = len(on_gateway.headers)
    copilot_context.lookups()
    assert len(on_gateway.headers) == asked


def test_a_context_layer_that_is_down_is_asked_again(api_client, monkeypatch):
    working = copilot_context.connection()
    down = {**working, "url": "http://127.0.0.1:9/mcp"}
    monkeypatch.setattr(copilot_context, "connection", lambda: down)
    with pytest.raises(Exception, match="connect"):
        copilot_tools.every_tool()
    monkeypatch.setattr(copilot_context, "connection", lambda: working)
    assert len(copilot_tools.every_tool()) == len(copilot_tools.OURS) + 7
