"""The API document an AgentCore Gateway makes the claim agent's tools from."""

import json

import pytest

from backend import main
from backend.tests.tokens import AGENT, DANA

PATH = "/api/agent/openapi.json"


@pytest.fixture
def document(client):
    return client.get(PATH).json()


def operations(document):
    return {
        operation["operationId"]: operation
        for methods in document["paths"].values()
        for operation in methods.values()
    }


def test_it_has_exactly_the_agents_operations(document):
    found = operations(document)
    assert set(found) == {
        "get_claim",
        "get_policy",
        "get_claim_history",
        "search_documents",
        "read_section",
        "calculate_payout",
        "record_decision",
        "pay_claim",
    }
    for name, operation in found.items():
        assert operation["description"] == getattr(main, name).__doc__


def test_it_has_nothing_the_gateway_would_refuse_or_misread(document):
    text = json.dumps(document)
    for unwanted in ("servers", "security", "anyOf", "oneOf", "allOf"):
        assert f'"{unwanted}' not in text
    assert "api-key" not in text.lower()
    named = {
        parameter["name"]
        for operation in operations(document).values()
        for parameter in operation.get("parameters", [])
    }
    assert named == {
        "claim_id",
        "policy_id",
        "customer_id",
        "query",
        "document_name",
        "number",
    }


def test_its_inputs_are_described_in_full(document):
    schemas = document["components"]["schemas"]
    assert set(schemas) == {"DecisionIn", "PaymentIn", "PayoutIn", "Line"}
    assert list(schemas["PaymentIn"]["properties"]) == ["amount"]


def test_it_takes_the_key_or_a_sign_in(client):
    with_key = client.get(PATH, headers=AGENT)
    del client.headers["X-API-Key"]
    assert client.get(PATH).status_code == 401
    assert client.get(PATH, headers=DANA).json() == with_key.json()
