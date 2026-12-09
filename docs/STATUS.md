# Status

The claims pilot, built from `docs/PLAN.md`.

## Built so far

- `backend/`: FastAPI on SQLite. On startup it creates `undercover.db` at the repo root (or the file in `UNDERCOVER_DB`) and seeds it from `data/` if it is empty. It never reads `data/evals/`. Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `list_handlers`.
- `agent/`: still the hello-world skeleton.
- `dashboard/`: still the hello-world page.
- `e2e/`: one test of that page.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000 and the dashboard on port 5173.
- `npm run check`: every check.

To start again from the seed data, stop the backend and delete `undercover.db`.
