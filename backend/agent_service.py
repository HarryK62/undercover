"""The agent's service, as the backend reaches it."""

import logging
import os
from http import HTTPStatus
from typing import Any

import httpx
from fastapi import HTTPException

log = logging.getLogger(__name__)

# Not localhost: on Windows that tries IPv6 first and waits about two seconds.
DEFAULT_URL = "http://127.0.0.1:8002"
TIMEOUT = 10
# A round is recorded before the service answers, which on Supabase takes a while.
ROUND_TIMEOUT = 60


def url() -> str:
    return os.environ.get("UNDERCOVER_AGENT", DEFAULT_URL)


def resume_claim(claim_id: str) -> None:
    """Tell the service that a handler has answered on a claim it paused. If it can't be
    told, a sign-off has paid the claim, and the next dispatch works one sent back."""
    try:
        start(f"/claims/{claim_id}/resume", {})
    except HTTPException as error:
        log.warning(f"The agent didn't carry on with {claim_id}: {error.detail}")


def start(path: str, body: dict[str, Any], timeout: int = TIMEOUT) -> None:
    """Ask the service to start some work, and pass on its refusal."""
    try:
        response = httpx.post(f"{url()}{path}", json=body, timeout=timeout)
    except httpx.HTTPError as error:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "The agent's service isn't running. Start it, then try again.",
        ) from error
    if response.is_error:
        raise HTTPException(response.status_code, response.json()["detail"])
