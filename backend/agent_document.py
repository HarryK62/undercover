"""The API document of the claim agent's own operations. An AgentCore Gateway makes a
tool of each operation in the document it is given, so this one holds no others."""

import json
import re
from collections.abc import Sequence
from typing import Any

from fastapi.openapi.utils import get_openapi
from starlette.routing import BaseRoute

OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "search_documents",
    "read_section",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}


def plain(operation: dict[str, Any]) -> dict[str, Any]:
    """An operation without what the Gateway doesn't support: security schemes, as it
    is given the key separately, and `anyOf`, which only the replies use. A tool needs
    no more of a reply than whether it is a list."""
    reply = operation["responses"]["200"]
    schema = reply["content"]["application/json"]["schema"]
    kind = {"type": "array", "items": {"type": "object"}}
    if schema.get("type") != "array":
        kind = {"type": "object"}
    content = {"application/json": {"schema": kind}}
    kept = {name: part for name, part in operation.items() if name != "security"}
    return {**kept, "responses": {"200": {**reply, "content": content}}}


def used_by(value: Any, schemas: dict[str, Any]) -> dict[str, Any]:
    """The schemas a part of the document refers to, and those they refer to."""
    names = re.findall(r'"#/components/schemas/(\w+)"', json.dumps(value))
    found = {name: schemas[name] for name in names}
    return found | used_by(found, schemas) if found else {}


def agent_document(routes: Sequence[BaseRoute]) -> dict[str, Any]:
    """Describe the claim agent's operations. It has no `servers`, as the deployment
    adds the app's address."""
    ours = [r for r in routes if getattr(r, "operation_id", None) in OPERATIONS]
    document = get_openapi(title="UnderCover claims", version="1.0.0", routes=ours)
    paths = {
        path: {method: plain(operation) for method, operation in methods.items()}
        for path, methods in document["paths"].items()
    }
    schemas = used_by(paths, document["components"]["schemas"])
    return {
        "openapi": document["openapi"],
        "info": document["info"],
        "paths": paths,
        "components": {"schemas": schemas},
    }
