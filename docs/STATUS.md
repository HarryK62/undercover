# Status

The claims pilot is built, from `docs/PLAN.md`, and the agent's harness, from `docs/PLAN_HARNESS.md`. All six phases of each are done. Durable state, from `docs/PLAN_DURABLE.md`, is under way: phases 1 to 4 of 5 (the payout rules and tracing, our records on Supabase, the claim agent as a durable LangGraph graph, and waiting for a sign-off) are done; the live run and the documents are still to do.

## What's built

- `backend/`: FastAPI with SQLAlchemy Core, on Supabase's Postgres when `DATABASE_URL` is in its environment (in the `undercover` schema, with at most 4 connections) and otherwise on SQLite. `npm run dev` passes `.env`; the tests never do. On startup it creates the tables (on SQLite, `undercover.db` at the repo root or the file in `UNDERCOVER_DB`) and seeds them from a fixed list of files in `data/` if they are empty, including the policy wording and the claims manual. It never reads `data/evals/` or `data/security/`.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history` (earlier claims only, no contact details), `get_contents`, `get_section` and `search_documents` (the wording and the manual by numbered section, and the sections and paragraphs that mention a word or phrase), `list_handlers`, `get_instructions` (`queue` or `claim`), `list_steps`, `get_latest_run`.
  - `work_out_payout` applies UnderCover's payout rules (`backend/payout.py`, from `labs/week2day1_payout.py`) to the lines of an approved claim, on the claim's own policy, with the approval limit from `data/company.json`.
  - Write operations: `start_claim` (counts an attempt), `release_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off`, `start_run`, `update_todos`, `finish_run`.
  - Claim states: `waiting`, `in_progress`, `awaiting_signoff`, `decided`, `needs_handler`. A decline or referral is decided at once, an approval once it is paid. `pay_claim` refuses a payout over the $1,000 limit (from `data/company.json`) with a 409, whoever calls it; `sign_off` by a handler pays it. A claim can't be decided twice or paid twice.
  - A failed attempt is released: the claim goes back to `waiting`, or to `needs_handler` after its second failure. `start_run` releases any claim left in progress by a run that was killed. `sign_off` also pays an unpaid approval on a claim left for a handler.
- `backend/instructions/`: `queue.md` for the queue agent and `claim.md` for the claim agent, written from the policy wording and the claims manual. Both are shown read only in the dashboard.
- `agent/`: the UnderCover Agent, LangChain's `create_agent` on OpenRouter, as two agents in three modules. DeepSeek V4.1 Flash with low reasoning effort is the default; `MODEL_NAME` overrides it.
  - `agent/api.py` is the only module that calls the backend: one function per operation, with the base URL and each path written once. A refused request raises `Refused`.
  - `agent/tools.py` holds every tool. The claim agent's tools read their claim from LangChain's `ToolRuntime` context (`ClaimContext`), so a claim agent can only touch its own claim: `get_claim`, `get_policy`, `get_claim_history`, `get_contents`, `search_documents`, `read_section`, `calculate_payout`, `record_decision`, `pay_claim`. The queue agent's tools read the run from `RunContext`: `list_waiting_claims`, `write_todos` and `work_claim`, which counts the cap (claims, not attempts) and hands the claim to a claim agent.
  - Each claim's work is traced in Langfuse when its keys are in `.env`, in a session named after the claim and its attempt, such as `CLM-1001-1`.
  - `agent/harness.py` builds and runs the agents. The claim agent is built once per run and works each claim from a clean start. A middleware records every tool call, a preview of every result, each section read (as a `read` step) and the reply on the claim. Failed model calls and backend calls that fail on the network are retried with backoff, a backend refusal goes back to the model to read, and a claim agent stops after 30 model calls. `work_claim` turns any failure, or finishing without completing the claim, into an `error` step and releases the claim. The queue agent works the run one tool call at a time, and is sent back, at most three times, while waiting claims it should still work remain. The run ends with its summary for the handlers.
- `dashboard/`: React, Vite and TypeScript, with hash routes for the queue (`#/`), a claim (`#/claims/CLM-1001`) and the agent's instructions (`#/instructions`). The queue page shows the latest run's to-do list and summary above the queue, and polls every 3 seconds. A claim view lists what the agent read and every step, and polls every 2 seconds until the claim has left the queue and the agent has replied or failed. A claim waiting for sign-off, or left for a handler with an unpaid approval, has a handler picker and a Sign off button. Fonts and colors follow `docs/BRAND.md`, in light and dark mode.
- `e2e/`: Playwright tests of the queue, opening a claim, a handler's sign-off, both instructions, a run's to-do list being ticked off and the sections read on a claim. They start their own backend on port 8001, on a fresh database in the system temp folder, and their own dashboard on port 5174, so a running `npm run dev` is never touched. No e2e test calls a model.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000 and the dashboard on http://localhost:5173. Needs `.env`.
- `npm run seed`: start the database again from the seed data, on Supabase if `DATABASE_URL` is in `.env`.
- `uv run -m agent`: work the whole queue. Needs the backend running and `OPENROUTER_API_KEY` in `.env`; set `MODEL_NAME=openrouter/free` to run free. About two minutes a claim.
- `uv run -m agent --cap 5`: work at most five claims and leave the rest waiting. Use this for trials.
- `uv run -m agent CLM-1001`: work one claim, without the queue agent.
- `npm run check`: every check.

To start again from the seed data, run `npm run seed`. On Windows, stopping `npm run dev` can leave the backend's worker process running; check that nothing is still listening on port 8000.

## Last run

After reseeding, `uv run -m agent --cap 5` (with the model as set in `.env`, or the default) worked five claims in about eight minutes with no failures: CLM-1001 approved and paid $420.00; CLM-1008 approved $2,240.00 and CLM-1011 approved $1,150.00, both waiting for sign-off; CLM-1018 referred for proof of value of the jacket; CLM-1010 declined. The other 20 claims are waiting. Each claim agent read six to nine sections of the wording and the manual. The decisions have not been scored against the handlers' decisions; that is the evaluation work for a later build.
