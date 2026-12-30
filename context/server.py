"""The context layer: an MCP server with what the business means by its data and how its
work is done. `uv run -m context` serves it on the laptop, and AWS Lambda calls
`handler`. Every tool only reads, and every answer names the files it came from."""

import json
from collections.abc import Iterable
from typing import Annotated, Any, Literal

from mangum import Mangum
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import StringConstraints

from context import files

Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def answer(found: dict[str, Any], sources: Iterable[str]) -> str:
    """An answer as JSON, with the source of each file it came from."""
    named = [files.SOURCES[file] for file in sources]
    return json.dumps({**found, "sources": named}, ensure_ascii=False)


def lookup_term(term: Query) -> str:
    """Look up a term the policy wording defines, with the sections it comes from."""
    terms = files.GLOSSARY["terms"]
    found = [t for t in terms if t["term"].casefold() == term.casefold()]
    if found:
        return answer(found[0], ["glossary.yaml"])
    known = {
        "message": f"The glossary doesn't define {term!r}. These are its terms.",
        "terms": [t["term"] for t in terms],
    }
    return answer(known, ["glossary.yaml"])


def describe_fields(record: Literal["claim", "policy", "previous_claim"]) -> str:
    """Get what each field means in a claim, a policy or a previous claim."""
    (found,) = [r for r in files.DICTIONARY["records"] if r["record"] == record]
    return answer(found, ["data_dictionary.yaml"])


def get_plan(plan: Literal["economy", "premium", "first"]) -> str:
    """Get a plan's limits, waiting periods and deductible, and the add-ons."""
    (found,) = [p for p in files.PLANS["plans"] if p["plan"] == plan]
    shared = {name: files.PLANS[name] for name in ("deductible_applies_to", "add_ons")}
    return answer({**found, **shared}, ["plans.yaml"])


def get_claim_rules() -> str:
    """Get the rules for every claim: filing, look-back, repeat claims and meals."""
    return answer({"rules": files.CLAIM_RULES["rules"]}, ["claim_rules.yaml"])


def search_reference_data(query: Query) -> str:
    """Find outside events, places and products whose facts contain every word given."""
    words = query.lower().split()
    facts = [
        {"topic": topic["topic"], "fact": fact}
        for topic in files.REFERENCE_DATA["topics"]
        for fact in topic["facts"]
        if all(word in fact.lower() for word in words)
    ]
    return answer({"facts": facts}, ["reference_data.yaml"])


def excerpts(section: files.Section, words: list[str]) -> list[str]:
    """The paragraphs with every word or, when the words are spread over the section,
    those with any word its title lacks."""
    paragraphs = [p.strip() for p in section["text"].split("\n\n")[1:]]
    whole = [p for p in paragraphs if all(word in p.lower() for word in words)]
    rest = [word for word in words if word not in section["title"].lower()]
    return whole or [p for p in paragraphs if any(word in p.lower() for word in rest)]


def search_documents(query: Query) -> str:
    """Find sections of both documents with every word given; one or two are best."""
    words = query.lower().split()
    matches = []
    for section in files.SECTIONS:
        if all(word in section["text"].lower() for word in words):
            found = {name: section[name] for name in ("document", "number", "title")}
            file = f"{section['document']}.md"
            matches.append(
                {**found, "file": file, "excerpts": excerpts(section, words)}
            )
    # A search that finds nothing still looked in both.
    searched = [f"{name}.md" for name in files.DOCUMENTS]
    named = [file for file in searched if any(m["file"] == file for m in matches)]
    return answer({"sections": matches}, named or searched)


def read_section(document: files.Document, number: int) -> str:
    """Read one numbered section of the policy wording or the claims manual."""
    for section in files.SECTIONS:
        if (section["document"], section["number"]) == (document, number):
            return answer({**section}, [f"{document}.md"])
    raise ToolError(f"Section {number} of the {document} not found")


TOOLS = (
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
)


def build_server(**settings: Any) -> FastMCP:
    """Build the server, stateless and answering in JSON."""
    server = FastMCP(
        "undercover-context", stateless_http=True, json_response=True, **settings
    )
    for tool in TOOLS:
        server.add_tool(
            tool,
            annotations=ToolAnnotations(readOnlyHint=True),
            structured_output=False,
        )
    return server


def handler(event: Any, context: Any) -> dict[str, Any]:
    """Answer one request on AWS Lambda. A server's sessions can only be started once,
    and Mangum starts them for each request, so each has a server of its own. The
    Function URL's IAM auth guards it, and its host isn't one FastMCP knows."""
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = build_server(transport_security=security).streamable_http_app()
    return Mangum(app, lifespan="auto")(event, context)
