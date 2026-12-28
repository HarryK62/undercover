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
TIMEOUT = 5
# A round is recorded before the service answers, which on Supabase takes a while.
ROUND_TIMEOUT = 60


def url() -> str:
    return os.environ.get("UNDERCOVER_AGENT", DEFAULT_URL)


def resume_claim(claim_id: str) -> None:
    """Tell the service to carry on with a claim. The backend doesn't wait for the
    payment, and if the service can't be reached, the next dispatch picks the claim
    up."""
    try:
        httpx.post(f"{url()}/claims/{claim_id}/resume", timeout=TIMEOUT)
    except httpx.HTTPError as error:
        log.warning(f"The agent wasn't told about {claim_id}: {error}")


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
