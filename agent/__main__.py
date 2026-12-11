"""Work the claims queue: `uv run -m agent` for every waiting claim, or name one."""

import sys

from agent.main import request, work_claim


def waiting() -> list[str]:
    """Return the waiting claims, in queue order."""
    claims = request("GET", "/api/claims")
    return [c["claim_id"] for c in claims if c["status"] == "waiting"]


def main(claim_ids: list[str]) -> None:
    for claim_id in claim_ids or waiting():
        print(work_claim(claim_id))


if __name__ == "__main__":
    main(sys.argv[1:])
