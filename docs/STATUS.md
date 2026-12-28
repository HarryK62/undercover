# Status

The claims pilot is built, from `docs/PLAN.md`, the agent's harness, from `docs/PLAN_HARNESS.md`, durable state, from `docs/PLAN_DURABLE.md`, and fewer round trips to Supabase between a sign-off and its payment, from `docs/PLAN_ROUND_TRIPS.md`. Every phase of each is done. Loading a claim's checkpoint once per resume, from `docs/PLAN_STATE_LOAD.md`, is done too. The swarm, from `docs/PLAN_SWARM.md`, is being built: the dispatcher has replaced the queue agent and is started from the queue page, the Scoreboard runs and scores evaluations, and the live runs below are done. The database speedup, from `docs/PLAN_DB_SPEED.md`, is done. The improver, from `docs/PLAN_IMPROVE.md`, is being built: handlers now sign in, the claim agent's configuration is kept in versions, and a senior handler can change the settings.

## What's built

- `backend/`: FastAPI with SQLAlchemy Core, on Supabase's Postgres when `DATABASE_URL` is in its environment (in the `undercover` schema, with at most 4 connections) and otherwise on SQLite. A claim is read in one query, with its decision, payment, sign-off and the approval limit; operations that only read run in autocommit, without a transaction, as does `record_model_call`; a connection is pinged only after 30 seconds idle; `start_claim`, `record_decision`, `sign_off` and `pay_claim` reply from what they wrote rather than reading the claim again. On Supabase each query, `BEGIN` and `COMMIT` is a round trip of 250 to 560 ms. What never changes while the backend runs (the documents, plans, policies, customers and handlers) is loaded at startup and kept in memory, by `backend/records.py`, so restart the backend after changing any of it. Requests wait for a turn on the database before they take a thread, so a busy dispatch can't block the backend. `npm run dev` passes `.env`; the tests never do. On startup it creates the tables (on SQLite, `undercover.db` at the repo root or the file in `UNDERCOVER_DB`) and seeds them from a fixed list of files in `data/` if they are empty, including the policy wording and the claims manual. From `data/evals/` it loads the held-out claims and the handlers' decisions into tables of their own, which no operation on a claim reads. It never reads `data/security/`.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history` (earlier claims only, no contact details), `get_contents`, `get_section` and `search_documents` (the wording and the manual by numbered section, and the sections and paragraphs that mention a word or phrase), `list_handlers`, `list_steps`, `list_run_claims`, `get_latest_dispatch` (its claims, cost and summary, built from our records in one query).
  - `work_out_payout` applies UnderCover's payout rules (`backend/payout.py`, from `labs/week2day1_payout.py`) to the lines of an approved claim, on the claim's own policy, with the approval limit from the settings.
  - Write operations: `start_claim` (counts an attempt and gives it a thread id), `release_claim`, `record_steps`, `record_model_call`, `record_work`, `record_decision`, `pay_claim`, `sign_off`, `create_run`, `finish_run`, `stop_open_runs`.
  - `start_dispatch` asks the agent's service to start a dispatch with N claim agents at once, 1 to 25, through `backend/agent_service.py`, and passes on its refusal, or says the service isn't running. `start_evaluation` does the same for an evaluation of one of the two labelled sets, whole or its five `tiny` claims.
  - An evaluation works copies of the claims, with ids such as `EV3-CLM-1001`. The queue and dispatches leave copies out, nobody can sign one off, and one held for a sign-off counts as finished. `list_evaluations` and `get_evaluation` score them against the handlers' decisions with the lab's measures, in `backend/scoring.py`. A claim the agent didn't decide counts as a referral.
  - Handlers sign in with Supabase Auth. `backend/auth.py` checks the access token on every action a handler takes (`sign_off`, `start_dispatch`, `start_evaluation`) against the project's public keys, and finds the handler by the token's email. Reads and the agent's own calls need no sign-in. `get_me` says who is signed in. Only Dana Whitfield can sign off a payout over the limit.
  - The claim agent's instructions, model and reasoning effort are kept in versions, in `backend/configuration.py`, with the operations in `backend/routes.py`: `get_current_configuration`, `get_configuration`, `list_versions`, `get_version_diff`, `list_recipes` and `get_recipe_diff`. The current version is the latest one kept. Version 1 and the improver's first recipe are seeded from `backend/instructions/`. Each run records its version, and the models allowed are in `data/models.json`. `MODEL_NAME` replaces them all with one free model.
  - `get_settings` and `update_settings`, in `backend/settings.py`: the approval limit, the floors, noise and tolerances a new version is judged by, the spending limit and the number of claim agents in a round. They start from `data/improvement.json` and `data/company.json`. Only a senior handler can change one, and each change is recorded. A decision keeps the approval limit it was made under.
  - An evaluation's scores also give the model's own time per claim, which the distance to the database doesn't change.
  - Claim states: `waiting`, `in_progress`, `awaiting_signoff`, `decided`, `needs_handler`. A decline or referral is decided at once, an approval once it is paid. A claim says whether it needs a sign-off, and shows the sign-off once there is one.
  - `pay_claim` refuses a payout over the approval limit, $1,000 to start with, with a 409, whoever calls it, until a handler has signed off; the payment then records who signed off and when. Recording the same decision again, or paying the same amount again, changes nothing; a different decision or amount is refused.
  - `sign_off` records the handler and the time, puts the claim back in progress, commits, and then tells the agent's service to carry on with it. If the service can't be reached, the sign-off still stands and the next dispatch pays the claim.
  - A failed attempt is released: the claim goes back to `waiting`, or to `needs_handler` after its second failure. A claim left in progress by a run that was stopped stays in progress, for the next dispatch to carry on with.
- `backend/instructions/claim.md`: the claim agent's instructions, written from the policy wording and the claims manual, as version 1 of the configuration. The claim agent works out payouts with `calculate_payout` and never pays a claim itself.
- `agent/`: the UnderCover Agent on OpenRouter, as a claim agent and a dispatcher, in five modules. Each run's claim agents are built from the version it recorded, GPT-6 Luna with low reasoning effort in version 1. Each model call's tokens, cost and time, and each stretch of work on a claim, are recorded with the backend.
  - `agent/api.py` is the only module that calls the backend: one function per operation, with the base URL and each path written once. A refused request raises `Refused`.
  - `agent/tools.py` holds every tool. The claim agent's tools read their claim from LangChain's `ToolRuntime` context (`ClaimContext`), so a claim agent can only touch its own claim: `get_claim`, `get_policy`, `get_claim_history`, `get_contents`, `search_documents`, `read_section`, `calculate_payout`, `record_decision`. It has no tool that starts a run.
  - `agent/harness.py` builds the claim agent as a LangGraph graph: `agent` and `tools` nodes until a decision is recorded, then `pay` for an approval, or `sign_off` first, which pauses the graph until a handler signs off. The graph records every tool call, a preview of every result, each section read (as a `read` step), the reply and the payment on the claim. Model calls and backend calls that fail on the network are retried with backoff, a backend refusal goes back to the model to read, and the claim agent stops after 30 model calls. `work_claim` turns any other failure, or finishing without a decision, into an `error` step and releases the claim. A rate limit or a timeout passes through it with the claim still in progress.
  - `agent/dispatcher.py` is a LangGraph graph with no model, as in the Week 2 Day 4 lab. It lists the run's claims, in progress and waiting, oldest submitted first, and sends each to a claim agent, with up to N at once. A claim that finds the provider busy waits 5, 10 and 20 seconds and carries on as the same attempt, and is left in progress if it is still busy. A claim that fails goes back to the queue and is tried once more in the same dispatch. No error stops the others.
  - The claim agent saves a checkpoint after every step, on Supabase when `DATABASE_URL` is set and in memory otherwise. Each claim run has a `PostgresSaver` of its own, on one pool of at most 4 connections. Carrying on with a claim loads its checkpoint once: the start is chosen from the claim, not from the saved state.
  - `agent/service.py` is the agent's service on port 8002. It works one dispatch or evaluation at a time, in the background, and refuses a second start with a 409. As it starts it marks any run a stopped process left running as stopped, and refuses starts until it has. The backend also calls it after a sign-off, and it reads the claim once and resumes that claim's graph with the sign-off and the payout, which pays the claim without reading it again. A claim is never worked twice at once: a dispatch skips a claim being resumed, and a resume waits for a claim still being worked. The service builds a graph for each version, once, on one shared pool of connections, and the first in the background as it starts, so the first sign-off doesn't wait for the checkpointer's pool.
  - Each claim's work is traced in Langfuse when its keys are in `.env`, in a session named after the claim's thread, such as `CLM-1008-1-386912`, so the work before and after a sign-off or a restart is in one session.
- `dashboard/`: React, Vite and TypeScript, with hash routes for the queue (`#/`), a claim (`#/claims/CLM-1001`), the Scoreboard (`#/scoreboard`), an evaluation (`#/evaluations/3`) the configuration (`#/configuration`), one of its versions with what it changed (`#/configuration/2`) and the settings (`#/settings`), where each browser also chooses light, dark or the computer's mode. The queue page starts a dispatch with N claim agents, and shows the latest one above the queue, with where each claim stands, its cost and time, and the summary, and polls every 3 seconds. A claim view lists what the agent read and every step, and polls every 2 seconds, or every half second while a signed-off claim waits for its payment, until the claim has left the queue and the agent has replied, failed or paid it. A claim waiting for sign-off, or left for a handler with an unpaid approval, has a Sign off button; after a sign-off the page shows who signed off and when, and then the payment. Fonts and colors follow `docs/BRAND.md`, in light and dark mode.
- `e2e/`: Playwright tests of the queue, opening a claim, a handler's sign-off reaching the agent, the current version, changing a setting, the appearance, starting a dispatch and an evaluation, a dispatch followed to its summary, an evaluation on the Scoreboard and opened to its claims, and the sections read on a claim. They start their own backend on port 8001, on a fresh SQLite database in the system temp folder, their own dashboard on port 5174, and a stand-in for the agent's service on port 8003 (`e2e/agent-stand-in.ts`) that records what the backend sends it, so a running `npm run dev` is never touched. No e2e test calls a model.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000, the agent's service on port 8002 and the dashboard on http://localhost:5173. Needs `.env`.
- `npm run seed`: start the database again from the seed data, on Supabase if `DATABASE_URL` is in `.env`. This also clears the agent's checkpoints, so stop `npm run dev` first and start it again afterwards.
- `uv run -m agent CLM-1001`: work the claims named, outside any dispatch. Needs the backend running and `OPENROUTER_API_KEY` in `.env`; set `MODEL_NAME=openrouter/free` to run free.
- `npm run check`: every check.

On Windows, stopping `npm run dev` can leave the backend's worker process running; check that nothing is still listening on ports 8000 and 8002.

## Last run

On 28 December 2026, on Supabase, after one reseed, with GPT-6 Luna at low reasoning effort:

| Run | N | Claims | Ended | Run time | Sum of claims' times | Average per claim | Model cost |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1, dispatch | 3 | 25 | stopped on purpose, 6 done | 241 s until found stopped | 502 s | 84 s | $0.0087 |
| 2, dispatch | 25 | 19 | stopped, backend stuck | 256 s until found stopped | not recorded | not recorded | $0.0032 |
| 3, dispatch | 25 | 18 | finished | 296 s | 4,051 s | 225 s | $0.0185 |
| 4, evaluation set | 25 | 25 | finished | 434 s | 9,429 s | 377 s | $0.0297 |
| 5, held-out `tiny` | 5 | 5 | finished | 120 s | 486 s | 97 s | $0.0060 |

- **Recovery:** the agent's service was killed during run 1. Run 2 showed that 18 claims at once could leave every one of FastAPI's threads waiting for a connection, with none left to finish the requests that had one. Requests now wait for a turn before they take a thread. Run 3 carried on the 18 claims in progress. All 25 were decided on their first attempt, with no error steps and no claim paid twice.
- **Scores:** 88% decision accuracy and accuracy on the evaluation set, with $342 in mistakes: CLM-1019, CLM-1023 and CLM-1025 were approved where the handler referred them. All five held-out `tiny` claims were right. These are single runs, so expect them to vary.
- **Cost:** about $0.0012 a claim, and $0.066 for all five runs.
- **Connections:** at most 10 as `postgres`, against a limit of 12.
- **Langfuse:** each run's claims were found by its tag, each in a session of its own.

### After the database speedup

The same day, after `docs/PLAN_DB_SPEED.md`, with a round trip still at 565 ms and no reseed:

| | Before | After |
| --- | --- | --- |
| Evaluation set at N=25, run time | 434 s | 160 s |
| Average per claim at N=25 | 377 s | 129 s |
| A dashboard read during that run, median | 18 s | 3 s |
| Sign-off to payment, nothing else running | 8 s | 6 s |

- **Where a claim's time goes at N=25,** from Langfuse's traces, before and after: the model 14 and 13 s, the backend and tools 329 and 68 s, the checkpointer 15 and 34 s. A claim's own time also has a few seconds outside its trace.
- **At N=3** the five `tiny` claims of the evaluation set averaged 44 s: 12 s the model, 16 s the backend and tools, 14 s the checkpointer.
- **Scores:** 92% decision accuracy and 84% accuracy on the evaluation set, with $329 in mistakes. CLM-1023 and CLM-1025 were wrong again. CLM-1004 and CLM-1022 had the wrong payout this time, because the model left out an item it had counted before. CLM-1019 was right this time. The five `tiny` claims were all right.
- No failed claims, 9 connections as `postgres`, and $0.036 for the two evaluations. CLM-1011 was signed off and paid once.

### Not met

- **A sign-off is paid in 6 seconds, not five.** What is left is about 11 round trips, so it depends on the distance to Supabase, in Ireland. At the 250 ms a round trip took on 26 December it should be about 3 seconds.
- **A claim still takes about three times as long at N=25 as at N=3.** The claims still wait for the database, now for the checkpointer's connections as well as the backend's.
