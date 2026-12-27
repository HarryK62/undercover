"""Work the claims queue.

`uv run -m agent` works every waiting claim, `uv run -m agent --cap 5` at most five,
and `uv run -m agent CLM-1001` works the claims named. A run first carries on with
any claim left in progress, and finishes a run that was stopped.
"""

import argparse
import logging
import sys

from dotenv import load_dotenv
from langfuse import get_client

from agent.harness import checkpointer, claim_graph, model, run_queue, work_claim


def main(args: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="uv run -m agent")
    parser.add_argument("claim_ids", nargs="*", help="claims to work, such as CLM-1001")
    parser.add_argument(
        "--cap", type=int, default=0, help="work at most this many claims"
    )
    options = parser.parse_args(args)
    saver = checkpointer()
    if not options.claim_ids:
        run_queue(options.cap, model(), model(), saver)
        return
    graph = claim_graph(model(), saver)
    for claim_id in options.claim_ids:
        work_claim(claim_id, graph, None)


if __name__ == "__main__":
    load_dotenv(override=True)
    logging.basicConfig(format="%(message)s", stream=sys.stdout)
    logging.getLogger("agent").setLevel(logging.INFO)
    try:
        main(sys.argv[1:])
    finally:
        get_client().flush()
