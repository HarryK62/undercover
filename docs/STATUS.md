# Status

The claims pilot, built from `docs/PLAN.md`.

## Built so far

- `backend/`: FastAPI on SQLite. On startup it creates `undercover.db` at the repo root (or the file in `UNDERCOVER_DB`) and seeds it from `data/` if it is empty. It never reads `data/evals/`. Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `list_handlers`, `get_instructions`, `list_steps`. Write operations: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off`.
- Claim states: `waiting`, `in_progress`, `awaiting_signoff`, `decided`. A decline or referral is decided at once, an approval once it is paid. `pay_claim` refuses a payout over the $1,000 limit (from `data/company.json`) with a 409; `sign_off` by a handler pays it.
- The agent's instructions are `backend/instructions.md`, served by `get_instructions`.
- `agent/`: the UnderCover Agent, LangChain's `create_agent` on OpenRouter. It fetches its instructions from the backend, marks the claim in progress, and records every tool call, tool result and its final reply as steps. Its tools: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision`, `pay_claim`. A backend refusal goes back to the model as the tool's result.
- `dashboard/`: React, Vite and TypeScript, with hash routes for the queue (`#/`), a claim (`#/claims/CLM-1001`) and the agent's instructions (`#/instructions`, read only). The queue polls every 3 seconds. A claim view polls the claim and the agent's steps every 2 seconds until the claim has left the queue and the agent has replied. A claim waiting for sign-off has a handler picker and a Sign off button. Fonts and colors follow `docs/BRAND.md`, in light and dark mode.
- `e2e/`: Playwright tests of the queue, opening a claim, a handler's sign-off and the instructions. They start their own backend on port 8001, on a fresh database in the system temp folder, and their own dashboard on port 5174, so a running `npm run dev` is never touched. No e2e test calls a model.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000 and the dashboard on port 5173.
- `uv run -m agent`: work every waiting claim, in queue order. Needs the backend running and `OPENROUTER_API_KEY` in `.env`; set `MODEL_NAME=openrouter/free` to run free.
- `uv run -m agent CLM-1001`: work one claim. Use this to retry a claim left in progress.
- `npm run check`: every check.

To start again from the seed data, stop the backend and delete `undercover.db`.
