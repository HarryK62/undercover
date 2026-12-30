"""Asking the agent for work in the tests, as the backend does."""

import time

from agent import entrypoint
from backend.tests.tokens import API_KEY

BEARER = {"Authorization": f"Bearer {API_KEY}"}


def ask(agent, operation, headers=BEARER, **inputs):
    """Send a payload to the agent's app, and return its status and answer."""
    payload = {"operation": operation, **inputs}
    reply = agent.post("/invocations", json=payload, headers=headers)
    return reply.status_code, reply.json()


def wait_for(done, seconds=30):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, "Timed out"
        time.sleep(0.02)


def idle():
    """Whether all of the agent's work has ended."""
    return entrypoint.app.get_current_ping_status() == "Healthy"
