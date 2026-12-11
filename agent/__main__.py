"""Work the claims queue.

`uv run -m agent` works every waiting claim, `uv run -m agent --cap 5` at most five,
and `uv run -m agent CLM-1001` works the claims named.
"""

import argparse
from uuid import uuid4

from agent.main import work_claim
from agent.queue import run_queue


def main(args: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="uv run -m agent")
    parser.add_argument("claim_ids", nargs="*", help="claims to work, such as CLM-1001")
    parser.add_argument(
        "--cap", type=int, default=0, help="work at most this many claims"
    )
    options = parser.parse_args(args)
    if options.claim_ids:
        for claim_id in options.claim_ids:
            print(work_claim(claim_id))
        return
    print(run_queue(options.cap, f"queue-{uuid4().hex[:8]}"))


if __name__ == "__main__":
    main()
