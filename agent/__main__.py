"""Work the claims queue: `uv run -m agent` for every waiting claim, or name one."""

import sys
from uuid import uuid4

from agent.main import request, run


def waiting() -> list[str]:
    """Return the waiting claims, in queue order."""
    claims = request("GET", "/api/claims")
    return [c["claim_id"] for c in claims if c["status"] == "waiting"]


def outcome(claim_id: str) -> str:
    """Describe where a claim stands after the agent has worked it."""
    claim = request("GET", f"/api/claims/{claim_id}")
    decision = claim["decision"]
    if decision is None:
        return f"{claim_id}: {claim['status']}, no decision recorded"
    payout = f"${decision['payout']:,.2f}"
    return f"{claim_id}: {decision['decision']} {payout} ({claim['status']})"


def main(claim_ids: list[str]) -> None:
    for claim_id in claim_ids or waiting():
        run(claim_id, f"{claim_id}-{uuid4().hex[:8]}")
        print(outcome(claim_id))


if __name__ == "__main__":
    main(sys.argv[1:])
