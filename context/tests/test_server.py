"""The context layer's tools, called as MCP tools on the real files."""

import asyncio
import json

import pytest
from mcp.types import ListToolsResult

from context import files, server

WORDING = {
    "file": "policy_wording.md",
    "system": "Published policy documents",
    "owner": "Legal",
    "reviewed": "2026-09-01",
}
MANUAL = {
    "file": "claims_manual.md",
    "system": "Claims operations",
    "owner": "Head of claims operations",
    "reviewed": "2026-09-01",
}


def event(method, params, number=1):
    """A Function URL's event for one MCP request."""
    body = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
    return {
        "version": "2.0",
        "rawPath": "/mcp",
        "rawQueryString": "",
        "headers": {
            "host": "abc123.lambda-url.us-east-1.on.aws",
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        },
        "requestContext": {
            "http": {
                "method": "POST",
                "path": "/mcp",
                "sourceIp": "192.0.2.1",
                "protocol": "HTTP/1.1",
            }
        },
        "body": json.dumps(body),
        "isBase64Encoded": False,
    }


@pytest.fixture
def send():
    """Send Function URL events to the Lambda handler, on an event loop of the test's
    own, as Mangum asks for the thread's."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def ask(method, params):
        reply = server.handler(event(method, params), None)
        assert reply["statusCode"] == 200
        return json.loads(reply["body"])["result"]

    yield ask
    asyncio.set_event_loop(None)
    loop.close()


@pytest.fixture
def call(send):
    """Call a tool and give its answer."""

    def ask(tool, **arguments):
        result = send("tools/call", {"name": tool, "arguments": arguments})
        assert not result["isError"], result
        return json.loads(result["content"][0]["text"])

    return ask


@pytest.fixture
def refused(send):
    """Call a tool that refuses, and give what it says."""

    def ask(tool, **arguments):
        result = send("tools/call", {"name": tool, "arguments": arguments})
        assert result["isError"]
        return result["content"][0]["text"]

    return ask


def test_the_handler_answers_twice_in_one_process(send):
    listed = send("tools/list", {})
    assert len(listed["tools"]) == 7
    called = send("tools/call", {"name": "get_plan", "arguments": {"plan": "first"}})
    assert "UnderCover First" in called["content"][0]["text"]


def test_every_tool_only_reads_and_has_no_optional_inputs(send):
    listed = ListToolsResult.model_validate(send("tools/list", {})).tools
    inputs = {t.name: list(t.inputSchema["properties"]) for t in listed}
    assert inputs == {
        "lookup_term": ["term"],
        "describe_fields": ["record"],
        "get_plan": ["plan"],
        "get_claim_rules": [],
        "search_reference_data": ["query"],
        "search_documents": ["query"],
        "read_section": ["document", "number"],
    }
    for tool in listed:
        assert tool.annotations
        assert tool.annotations.readOnlyHint
        assert tool.description
        assert "\n" not in tool.description.strip()
        assert tool.inputSchema.get("required", []) == inputs[tool.name]


@pytest.mark.parametrize("term", ["Unattended", "unattended", " UNATTENDED "])
def test_a_term_is_found_whatever_its_case(call, term):
    found = call("lookup_term", term=term)
    assert found["term"] == "Unattended"
    assert found["definition"].startswith("Out of your sight")
    assert found["sections"] == [5]
    assert found["sources"] == [
        {
            "file": "glossary.yaml",
            "system": "The policy wording, version 2026.1",
            "owner": "Legal",
            "reviewed": "2026-09-01",
        }
    ]


def test_an_unknown_term_gets_the_glossarys_terms(call):
    found = call("lookup_term", term="Submarine")
    assert "doesn't define 'Submarine'" in found["message"]
    assert "Carrier" in found["terms"]
    assert len(found["terms"]) == len(files.GLOSSARY["terms"])
    assert found["sources"][0]["file"] == "glossary.yaml"


@pytest.mark.parametrize("record", ["claim", "policy", "previous_claim"])
def test_fields_are_described(call, record):
    found = call("describe_fields", record=record)
    assert found["record"] == record
    assert all(field["meaning"] for field in found["fields"])
    assert found["sources"][0]["system"] == "The data catalog"


def test_a_plan_comes_with_the_add_ons(call):
    found = call("get_plan", plan="economy")
    assert (found["deductible"], found["baggage_max"]) == (100.0, 750.0)
    assert found["deductible_applies_to"] == ["baggage", "emergency_medical"]
    assert len(found["add_ons"]) == 3
    assert "plans" not in found
    assert found["sources"][0]["owner"] == "Product"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_plan", {"plan": "platinum"}),
        ("describe_fields", {"record": "handler"}),
        ("read_section", {"document": "evals", "number": 1}),
        ("search_documents", {"query": " "}),
        ("search_reference_data", {"query": ""}),
        ("lookup_term", {}),
    ],
)
def test_what_doesnt_exist_or_is_missing_is_refused(refused, tool, arguments):
    assert "validation error" in refused(tool, **arguments)


def test_the_claim_rules(call):
    found = call("get_claim_rules")
    assert [rule["rule"] for rule in found["rules"]] == [
        "filing_window",
        "pre_existing_look_back",
        "repeat_claims",
        "meals_without_receipts",
    ]
    assert found["sources"][0]["file"] == "claim_rules.yaml"


def test_reference_data_is_found_by_words_in_any_order(call):
    found = call("search_reference_data", query="strike LISBON")
    assert found == call("search_reference_data", query="Lisbon strike")
    (fact,) = found["facts"]
    assert fact["topic"] == "events"
    assert "air traffic controllers" in fact["fact"]
    assert found["sources"][0]["system"] == "Outside data providers"
    nothing = call("search_reference_data", query="Lisbon volcano")
    assert nothing["facts"] == []
    assert nothing["sources"] == found["sources"]


def test_a_search_finds_the_paragraphs_that_mention_a_phrase(call):
    found = call("search_documents", query="WILD ANIMAL")
    (match,) = found["sections"]
    assert (match["document"], match["number"], match["file"]) == (
        "claims_manual",
        7,
        "claims_manual.md",
    )
    (excerpt,) = match["excerpts"]
    assert excerpt.startswith("**Wild animals.** A loss caused by a wild animal")
    assert found["sources"] == [MANUAL]


def test_a_search_takes_its_words_in_any_order(call):
    found = call("search_documents", query="animal  WILD")
    assert found == call("search_documents", query="wild animal")
    assert len(found["sections"]) == 1


def test_a_search_finds_words_spread_over_a_section(call):
    found = call("search_documents", query="receipts flat meals")["sections"]
    (match,) = [
        m for m in found if (m["document"], m["number"]) == ("claims_manual", 10)
    ]
    # Its title has two of the words, so the paragraph with the third is given.
    assert match["excerpts"]
    assert all("flat" in excerpt.lower() for excerpt in match["excerpts"])
    # One word that isn't there is enough to find nothing.
    assert call("search_documents", query="meals submarine")["sections"] == []


def test_a_search_matches_a_section_title(call):
    found = call("search_documents", query="repeat claims")["sections"]
    assert [m for m in found if m["number"] == 9] == [
        {
            "document": "claims_manual",
            "number": 9,
            "title": "9. Repeat claims",
            "file": "claims_manual.md",
            "excerpts": [],
        }
    ]


def test_a_search_names_both_documents_when_it_finds_both_or_neither(call):
    assert call("search_documents", query="receipts")["sources"] == [WORDING, MANUAL]
    nothing = call("search_documents", query="submarine")
    assert nothing == {"sections": [], "sources": [WORDING, MANUAL]}


def test_a_section_is_read(call):
    found = call("read_section", document="claims_manual", number=10)
    assert found["title"] == "10. Meals without receipts"
    assert found["text"].startswith("## 10. Meals without receipts\n")
    assert "flat $35" in found["text"]
    assert "## 11." not in found["text"]
    assert found["sources"] == [MANUAL]


def test_a_section_that_doesnt_exist_is_an_error(refused):
    said = refused("read_section", document="claims_manual", number=99)
    assert "Section 99 of the claims_manual not found" in said


def test_the_documents_are_split_at_their_numbered_headings():
    numbers = {
        document: [s["number"] for s in files.SECTIONS if s["document"] == document]
        for document in files.DOCUMENTS
    }
    assert numbers == {
        "policy_wording": list(range(1, 13)),
        "claims_manual": list(range(1, 15)),
    }
    for section in files.SECTIONS:
        assert "reviewed:" not in section["text"]
        assert "---\n" not in section["text"]


def test_every_file_names_its_source():
    assert len(files.SOURCES) == 7
    for source in files.SOURCES.values():
        assert set(source) == {"file", "system", "owner", "reviewed"}
