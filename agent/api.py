"""The UnderCover backend's API: one function for each operation the agent uses."""

from typing import Any, Literal, TypedDict

import httpx

# Not localhost: on Windows that tries IPv6 first and waits about two seconds a request.
BACKEND_URL = "http://127.0.0.1:8000"

DecisionKind = Literal["approve", "decline", "refer"]
DocumentName = Literal["wording", "manual"]
StepKind = Literal["tool_call", "tool_result", "read", "reply", "error", "payment"]
InstructionsName = Literal["queue", "claim"]


class Todo(TypedDict):
    content: str
    status: Literal["pending", "in_progress", "completed", "left_for_handler"]


class Step(TypedDict):
    kind: StepKind
    content: str


class Refused(Exception):
    """The backend refused a request, with its status code and reason."""


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    return httpx.Client(base_url=BACKEND_URL, timeout=30)


def _call(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
) -> Any:
    """Send one request to the backend and return its JSON, or raise Refused."""
    with backend() as client:
        response = client.request(method, f"/api{path}", json=body, params=params)
    if response.is_error:
        raise Refused(f"Error {response.status_code}: {response.json()['detail']}")
    return response.json()


def list_claims() -> list[dict[str, Any]]:
    return _call("GET", "/claims")


def get_claim(claim_id: str) -> dict[str, Any]:
    return _call("GET", f"/claims/{claim_id}")


def get_policy(policy_id: str) -> dict[str, Any]:
    return _call("GET", f"/policies/{policy_id}")


def get_claim_history(customer_id: str) -> dict[str, Any]:
    return _call("GET", f"/customers/{customer_id}/history")


def get_contents() -> list[dict[str, Any]]:
    return _call("GET", "/documents")


def search_documents(query: str) -> list[dict[str, Any]]:
    return _call("GET", "/documents/search", params={"query": query})


def get_section(document: DocumentName, number: str) -> dict[str, Any]:
    return _call("GET", f"/documents/{document}/sections/{number}")


def get_instructions(name: InstructionsName) -> str:
    return _call("GET", f"/instructions/{name}")["text"]


def start_claim(claim_id: str) -> dict[str, Any]:
    return _call("POST", f"/claims/{claim_id}/start")


def release_claim(claim_id: str, error: str) -> dict[str, Any]:
    return _call("POST", f"/claims/{claim_id}/release", {"error": error})


def record_steps(claim_id: str, steps: list[Step]) -> list[dict[str, Any]]:
    return _call("POST", f"/claims/{claim_id}/steps", {"steps": steps})


def record_model_call(
    claim_id: str,
    run_id: int | None,
    usage: dict[str, Any],
    steps: list[Step],
) -> list[dict[str, Any]]:
    body = {
        "run_id": run_id,
        "input_tokens": usage.get("prompt_tokens", 0),
        "output_tokens": usage.get("completion_tokens", 0),
        "cost": usage.get("cost") or 0,
        "steps": steps,
    }
    return _call("POST", f"/claims/{claim_id}/model-calls", body)


def record_work(
    claim_id: str, run_id: int | None, started_at: str, seconds: float
) -> dict[str, Any]:
    body = {"run_id": run_id, "started_at": started_at, "seconds": seconds}
    return _call("POST", f"/claims/{claim_id}/work", body)


def record_decision(
    claim_id: str,
    decision: DecisionKind,
    payout: float,
    reason: str,
    policy_section: str,
) -> dict[str, Any]:
    body = {
        "decision": decision,
        "payout": payout,
        "reason": reason,
        "policy_section": policy_section,
    }
    return _call("POST", f"/claims/{claim_id}/decision", body)


def work_out_payout(
    claim_id: str, benefit: str, lines: list[dict[str, Any]], paid_by_others: float
) -> dict[str, Any]:
    body = {"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others}
    return _call("POST", f"/claims/{claim_id}/payout", body)


def pay_claim(claim_id: str, amount: float) -> dict[str, Any]:
    return _call("POST", f"/claims/{claim_id}/payment", {"amount": amount})


def start_run(cap: int) -> dict[str, Any]:
    return _call("POST", "/runs", {"cap": cap})


def get_latest_run() -> dict[str, Any] | None:
    return _call("GET", "/runs/latest")


def update_todos(run_id: int, todos: list[Todo]) -> dict[str, Any]:
    return _call("PUT", f"/runs/{run_id}/todos", {"todos": todos})


def finish_run(run_id: int, summary: str) -> dict[str, Any]:
    return _call("POST", f"/runs/{run_id}/finish", {"summary": summary})
