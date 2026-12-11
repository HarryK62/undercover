# Status

The claims pilot is built, from `docs/PLAN.md`. All six phases are done.

The harness (`docs/PLAN_HARNESS.md`) is being built. Done so far: phase 1, the backend's runs, to-do lists and failed attempts; phase 2, the claims manual and the wording served by section (`get_contents`, `get_section`); phase 3, the claim agent, which looks up sections, retries failed model calls and puts a failed claim back in the queue (`work_claim`), on DeepSeek V4.1 Flash by default.; phase 4, the queue agent (`agent/queue.py`): `uv run -m agent` works the whole queue, `uv run -m agent --cap 5` at most five claims, and `uv run -m agent CLM-1001` one claim. Phase 5, the dashboard: the run's to-do list on the queue page, "What the agent read" and sign-off for an unpaid approval left for a handler on the claim page, and both sets of instructions.

## What's built

- `backend/`: FastAPI on SQLite. On startup it creates `undercover.db` at the repo root (or the file in `UNDERCOVER_DB`) and seeds it from a fixed list of files in `data/` if it is empty. It never reads `data/evals/` or `data/security/`.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history` (earlier claims only, no contact details), `get_policy_wording`, `list_handlers`, `get_instructions`, `list_steps`.
  - Write operations: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off`.
  - Claim states: `waiting`, `in_progress`, `awaiting_signoff`, `decided`. A decline or referral is decided at once, an approval once it is paid. `pay_claim` refuses a payout over the $1,000 limit (from `data/company.json`) with a 409, whoever calls it; `sign_off` by a handler pays it.
- `backend/instructions.md`: the agent's instructions, served by `get_instructions` and shown read only in the dashboard.
- `agent/`: the UnderCover Agent, LangChain's `create_agent` on OpenRouter. It fetches its instructions from the backend, marks the claim in progress, and records every tool call, a short preview of every tool result, and its final reply as steps. Its tools: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision`, `pay_claim`. A backend refusal goes back to the model as the tool's result.
- `dashboard/`: React, Vite and TypeScript, with hash routes for the queue (`#/`), a claim (`#/claims/CLM-1001`) and the agent's instructions (`#/instructions`). The queue polls every 3 seconds. A claim view polls the claim and the agent's steps every 2 seconds until the claim has left the queue and the agent has replied. A claim waiting for sign-off has a handler picker and a Sign off button. Fonts and colors follow `docs/BRAND.md`, in light and dark mode.
- `e2e/`: Playwright tests of the queue, opening a claim, a handler's sign-off and the instructions. They start their own backend on port 8001, on a fresh database in the system temp folder, and their own dashboard on port 5174, so a running `npm run dev` is never touched. No e2e test calls a model.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000 and the dashboard on http://localhost:5173.
- `uv run -m agent`: work every waiting claim, in queue order. Needs the backend running and `OPENROUTER_API_KEY` in `.env`; set `MODEL_NAME=openrouter/free` to run free. About a minute a claim with the default model.
- `uv run -m agent CLM-1001`: work one claim. Use this to retry a claim left in progress.
- `npm run check`: every check.

To start again from the seed data, stop the backend and delete `undercover.db`.

## Last full run

On a fresh database with the default model, `uv run -m agent` worked all 25 claims: 14 approved, 5 declined, 6 referred. CLM-1003 ($3,750.00), CLM-1008 ($2,240.00) and CLM-1011 ($1,110.00) are waiting for sign-off with no payment; $4,679.00 was paid on the other approvals. The decisions have not been scored against the handlers' decisions; that is the evaluation work for a later build.
