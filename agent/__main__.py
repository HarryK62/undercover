"""Work the claims named, outside any dispatch: `uv run -m agent CLM-1001`.

The dashboard starts a dispatch of the whole queue.
"""

import argparse
import logging
import sys

from dotenv import load_dotenv
from langfuse import get_client

from agent import api
from agent.dispatcher import dispatch
from agent.harness import claim_graphs, model, savers


def main(args: list[str]) -> None:
    parser = argparse.ArgumentParser(prog="uv run -m agent")
    parser.add_argument("claim_ids", nargs="+", help="claims to work, such as CLM-1001")
    claims = parser.parse_args(args).claim_ids
    used = api.get_current_configuration()
    checker = model(api.get_check_setup())
    graphs = claim_graphs(model(used), checker, used["instructions"], savers())
    dispatch(graphs, agents=1, run_id=None, claims=claims)


if __name__ == "__main__":
    load_dotenv(override=True)
    logging.basicConfig(format="%(message)s", stream=sys.stdout)
    logging.getLogger("agent").setLevel(logging.INFO)
    try:
        main(sys.argv[1:])
    finally:
        get_client().flush()
