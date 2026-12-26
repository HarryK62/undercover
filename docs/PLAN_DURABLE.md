# Plan: approvals that wait, and work that survives a restart

This plan builds what `docs/DURABLE.md` asks for: the payout rules in the backend with a tool for the claim agent, every claim traced in Langfuse, our records on Supabase, a claim agent that waits for a handler's sign-off and carries on after it, work that survives a restart, and nothing decided or paid twice.

SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Approach

Today the claim agent is LangChain's `create_agent` with nothing saved: if the process stops, the claim's work is gone, and an approval over the limit ends the agent's part in the claim. This build rewrites the claim agent as a LangGraph graph like the one in the Week 2 Day 3 lab, saves its state in Supabase after every step, and has it pause for a sign-off with `interrupt()` and carry on when a handler signs off.

Main choices, and why:

- **The graph follows the lab's shape.** A `ClaimState` TypedDict with `messages: Annotated[list, add_messages]` and a count of model calls, plain node functions, conditional edge functions named `after_agent` and so on, and a `StateGraph` built with `add_node` and `add_edge` and compiled with the checkpointer. The claim id reaches the tools through the graph's `context_schema`, as it does now; I checked that LangGraph's `ToolNode` passes it to `ToolRuntime` in a hand-written graph. The nodes:
  - `agent` calls the model with the claim tools bound, as the lab's agent node does. It records each tool call and the reply as steps on the claim (the job of the `RecordSteps` middleware today) and counts model calls in the state; past 30 it raises, which fails the attempt.
  - `tools` runs the tool calls with `ToolNode` and records each result, or a `read` step for a section read. A backend refusal goes back to the model as the tool's result, as it does now.
  - `finish` runs when the model stops calling tools. It reads the claim from the backend: with no decision, it raises and the attempt fails, as today; a decline or referral ends the graph; an unpaid approval goes on to `sign_off` if the backend says the claim needs one, or straight to `pay`.
  - `sign_off` does nothing but call `interrupt()` with the claim and the payout, and return the handler's answer. LangGraph runs an interrupted node again from the top on resume, as the lab shows, so nothing else goes in it.
  - `pay` calls the backend's `pay_claim` with the approved payout and records a `payment` step. It is its own node, as in the lab, so a restart in the middle of it reruns only the payment, which the backend treats as done the second time.

  The graph also starts at the routing in `finish` when the claim already has an unpaid approval from an earlier attempt, so the model isn't asked to decide again. Paying after `finish`, rather than inside the tool step that records the decision, means the agent's short reply is on the claim before any pause. The lab's `decide` node, which turns the agent's work into a decision with structured output, is not used: the brief keeps every step recorded on the claim, and the decision stays the agent's `record_decision` tool.
- **The graph never applies the limit.** The claim gains a `needs_sign_off` field from the backend: true for an unpaid approval over the limit with no sign-off yet. `finish` routes on that. If the graph paid anyway, the backend still refuses a payout over the limit without a sign-off.
- **Retries become LangGraph retry policies.** The middleware goes with `create_agent`. The `agent` node gets a `RetryPolicy` for failed model calls, and `tools` and `pay` get one for backend calls that fail on the network, with the same counts and backoff as today. I'll give each its own `retry_on`: LangGraph's default doesn't retry an `OSError`, and `TimeoutError`, which a slow model raises, is one.
- **One thread for each attempt.** `start_claim` gives the claim a new thread id when it counts an attempt, such as `CLM-1008-1-3f9a2c`: the claim, the attempt and a short random part, so a thread id is never used twice, even after a reseed. The backend stores it on the claim. A claim that is stopped partway keeps its thread and its attempt count, and carries on from its last checkpoint. A claim that fails with an error is released as today, the backend clears its thread, and its next attempt starts afresh on a new thread.
- **Carrying on.** One function, `carry_on(claim_id)`, picks up a claim that is `in_progress`. With a sign-off recorded, it resumes the claim's thread with `Command(resume=...)` and the sign-off from the backend. Without one, it resumes the thread with `None`: a thread that stopped partway carries on from its last step, and one still paused at the sign-off just pauses again, which I checked. A claim with no thread (a claim left for a handler whose unpaid approval a handler has now signed off) runs on a new thread, which goes straight to `pay`. The agent's service and `uv run -m agent` both use it. `work_claim` calls it for a claim already in progress, and starts a new attempt only for a waiting claim.
- **What counts as stopped, and what as failed.** An exception inside the graph is a failure: `work_claim` catches it, records an `error` step and releases the claim, as today. Ctrl-C or a killed process raises nothing `work_claim` catches, so the claim stays `in_progress` with its thread, and the next run carries on from the node that was running, which I checked with `durability="sync"`. `start_run` stops releasing claims left in progress, since that would count them as failed attempts.
- **A stopped queue run is finished by the next one.** The queue agent stays on `create_agent` but gets the Postgres checkpointer in place of `InMemorySaver`, on thread `run-<run_id>`, with `durability="sync"`. `uv run -m agent` first carries on with every claim in progress. Then, if the latest run never finished, it resumes that run's thread with that run's cap, rebuilding the claims it has worked from the `work_claim` calls in its saved messages, and finishes the run. Otherwise it starts a new run. A stopped run is finished with its own cap and no new run starts, so a run capped at five never works more than five claims.
- **Nothing happens twice.** `record_decision` with the same decision and payout as the one recorded returns the claim; a different decision is still refused with `409`. `pay_claim` with the amount already paid returns the claim; a different amount is still refused. Both check for a repeat before they check the claim's status, since a repeat arrives after the first call has moved the claim on.
- **A sign-off records who and when, and no longer pays.** It saves the handler and the time in a new `sign_offs` table and sets the claim to `in_progress`, shown as in progress until the agent pays it. It commits explicitly and only then tells the agent's service, in a background task with a short timeout. The explicit commit matters: I checked that FastAPI runs a background task before the database dependency commits. If the service can't be reached, the backend logs it and the sign-off stands. `pay_claim` copies the sign-off onto the payment, so the payment records who signed off and when from the backend's own record, never from what the agent sends.
- **The agent's service.** `agent/service.py`, a small FastAPI app on `UNDERCOVER_AGENT` or `http://127.0.0.1:8002`, with `resume_claim`, which answers `202` at once and runs `carry_on` in the background, one claim at a time, and `health`. It builds the graph on its first request rather than at startup, so it doesn't fail when `npm run dev` starts it before the backend is up. It is the fourth part of the agent beside `api.py`, `tools.py` and `harness.py`.
- **The database: SQLAlchemy Core.** `backend/db.py` defines the tables once with SQLAlchemy's `Table`, and every query is built with Core, so each is written once for SQLite and Postgres. The backend uses `DATABASE_URL` when it's in its environment, and the SQLite file otherwise. On Postgres the connection sets `search_path=undercover`, so the tables, the checkpointer's included, live in their own schema with unqualified names. The pool holds at most 4 connections (`pool_size=4, max_overflow=0`). The one SQLite-only query, `json_extract` in `list_claims`, gives way to a `customer_id` column on claims.
- **The checkpointer.** LangGraph's synchronous `PostgresSaver` on a `psycopg_pool.ConnectionPool` of at most 4 connections (it takes a pool as well as a connection), with the settings from the lab: `autocommit=True`, `prepare_threshold=0`, `row_factory=dict_row` and `search_path=undercover`. `setup()` runs when the agent starts. Without `DATABASE_URL` (the tests, or a run without Supabase) the agent uses `InMemorySaver`, so a run still works but its progress doesn't outlast the process. At the most that is 4 connections for the backend, 4 for the service and 4 for a run of `uv run -m agent`: 12.
- **`.env` for `npm run dev`.** `dev:backend` and `dev:agent` run with `uv run --env-file .env`. uv stops with an error when the file is missing, so `npm run dev` now needs `.env`; `npm run check` and the e2e servers never use it.
- **Reseeding.** `npm run seed` runs `uv run --env-file .env -m backend.seed`. On Postgres it drops the `undercover` schema, checkpoints included, recreates it and seeds it; on SQLite it does the same to the file. Every claim starts again from attempt 0, and the random part of the thread ids keeps old checkpoints and Langfuse sessions from mixing with new ones. Reseeding wipes the data, so I'll ask you each time before I run it.
- **The payout rules.** `backend/payout.py` holds the rules from `labs/week2day1_payout.py`, reading the plans, add-ons and deductible list from the database and the approval limit and meal allowance from `data/company.json` as stored, in place of reading files and constants. The backend seeds the add-ons and the deductible list with the plans. A new operation, `work_out_payout`, works out the payout on a claim's own policy. The line fields lose their defaults (`quantity`, `nights`, `hours`, and `paid_by_others`), because the API has no optional inputs. The claim agent's `calculate_payout` tool calls it, with the lab's Google-style docstring, and its instructions say to use it and record the payout it returns.
- **Tracing.** Langfuse's `CallbackHandler` goes in the config of every invoke of the claim graph, the first and each resume, with `langfuse_session_id` set to the thread id, which names the claim and its thread, and the claim id as a tag. So the work before and after a sign-off sits in one session. The handler is added only when the Langfuse keys are set, so the tests and `npm run check` need no Langfuse. The queue agent isn't traced, so the claim traces don't nest inside it. `uv run -m agent` flushes Langfuse before it exits.
- **The claim agent's instructions.** `pay_claim` goes from the tools and from `backend/instructions/claim.md`. The instructions say to work out an approval's payout with `calculate_payout`, that the system pays an approval once it's decided, and that a payout over the limit waits for a handler.

## The API changes

| Method and path | `operation_id` | Change |
| --- | --- | --- |
| `POST /api/claims/{claim_id}/payout` | `work_out_payout` | new: takes `benefit`, `lines` and `paid_by_others`; returns the calculation, the payout and `needs_sign_off`, on the claim's policy |
| `POST /api/claims/{claim_id}/start` | `start_claim` | now also gives the claim a new thread id |
| `POST /api/claims/{claim_id}/release` | `release_claim` | now also clears the claim's thread id |
| `POST /api/claims/{claim_id}/decision` | `record_decision` | a repeat of the recorded decision and payout returns the claim |
| `POST /api/claims/{claim_id}/payment` | `pay_claim` | a repeat of the payment returns the claim; copies the sign-off onto the payment |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off` | records the handler and time, sets the claim to `in_progress` and tells the agent; no longer pays |
| `POST /api/runs` | `start_run` | no longer releases claims left in progress |
| `POST /claims/{claim_id}/resume` (agent's service) | `resume_claim` | new: carries on with a claim, in the background |
| `GET /health` (agent's service) | `health` | new |

`Claim` gains `thread_id`, `needs_sign_off` and `sign_off` (`{handler_id, signed_off_at}` or `null`). `Payment` gains `signed_off_at`. Step kinds gain `payment`.

## New dependencies

`sqlalchemy` moves into the main dependencies: it's only in the `server` group today, so `uv sync` doesn't install it. `psycopg-pool`, already installed through `langgraph-checkpoint-postgres`, is declared because the agent imports it. Nothing else is new: FastAPI, uvicorn, Langfuse, psycopg and the Postgres checkpointer are already in `pyproject.toml`.

## Phases

### Phase 1: the payout rules and tracing

Add `backend/payout.py` and `work_out_payout`, seed the add-ons and the deductible list, and add `calculate_payout` to the claim agent's tools and its instructions. Trace each claim in Langfuse, with the session named after the claim and its attempt; the thread ids come in phase 3, and the session name takes their form then.

- [x] Backend tests of `work_out_payout`: a suitcase and three T-shirts on an Economy policy with $100 paid by the airline; electronics with and without Electronics Plus; cash over $100; a hotel for six travelers (three rooms) and for two (one room) over two nights; meals without receipts for a 30-hour delay; the deductible on a benefit it applies to and not on one it doesn't; Trip Cancellation capped at the trip cost; a total that goes below zero; and `needs_sign_off` either side of the limit.
- [x] A test changes the stored approval limit and finds `needs_sign_off` follows it.
- [x] `work_out_payout` returns `422` for a line missing `quantity`, and `404` for an unknown claim.
- [x] A one-off check in the scratchpad gives the same lines to `labs/week2day1_payout.py` and to the operation for five claims from the queue, and the results match.
- [x] An agent test runs a stub that calls `calculate_payout` and then approves the payout it returned; the decision is recorded with that payout, and the steps include the calculation.
- [x] A test checks the claim agent's invoke config has the Langfuse handler and a `langfuse_session_id` naming the claim and attempt when the Langfuse keys are set, and no handler when they aren't.
- [x] `backend/instructions/claim.md` names `calculate_payout`.
- [x] `npm run check:python` passes.

### Phase 2: our records on Supabase

Rewrite `backend/db.py` and the queries in `backend/main.py` with SQLAlchemy Core, and add the `customer_id` column, the `undercover` schema on Postgres and the pool of 4. Add `backend/seed.py` and `npm run seed`, and run `npm run dev:backend` with `--env-file .env`. The tests stay on SQLite: the test fixtures remove `DATABASE_URL` from the environment, so they can never reach Supabase.

- [x] Every existing backend and agent test passes unchanged on SQLite, apart from the seed test, which opened the SQLite file itself and now uses `db.session()`.
- [x] A test checks the engine is SQLite without `DATABASE_URL`, and that with a Postgres URL it is a `postgresql+psycopg` engine with `search_path=undercover` and a pool of 4 with no overflow (built, not connected).
- [x] A test seeds twice and finds 25 claims, not 50, and `npm run seed`'s `main` starts again from the seed data.
- [x] With your go-ahead, `npm run seed` against Supabase prints what it loaded, and through the Supabase MCP server the `undercover` schema has every table, with 25 claims, and nothing of ours is in `public`.
- [x] With `npm run dev` running on Supabase, `curl http://127.0.0.1:8000/api/claims` lists 25 claims, and `GET /api/claims/CLM-1001` matches the SQLite backend's answer.
- [x] `npm run check:python` passes without `.env`, in a git worktree of the commit (your rules say never to touch `.env`, so I don't move it).

### Phase 3: the claim agent as a durable graph

Replace the claim agent's `create_agent` with the graph above, without the `sign_off` node yet: in this phase an approval over the limit ends at `awaiting_signoff`, and the sign-off still pays, so the product keeps working between phases. Remove `pay_claim` from the tools and the instructions. Add the thread id to `start_claim` and `release_claim`, the repeat rules to `record_decision` and `pay_claim`, the Postgres checkpointer for both agents, `carry_on`, and the start of `uv run -m agent` that carries on with claims in progress and finishes a stopped run. `start_run` stops releasing claims.

- [x] Backend tests: `start_claim` sets a new thread id on each attempt, starting with the claim id and the attempt; `release_claim` clears it; a repeated decision with the same decision and payout returns the claim with the first decision unchanged, and a different one is refused with `409`; a repeated payment returns the claim, and a payment of a different amount is refused; `start_run` leaves a claim in progress as it is.
- [x] A test runs a claim under the limit on the stub: it is decided and paid once by the `pay` node, and the steps include a `payment` step.
- [x] A test stops a claim partway: the stub raises `KeyboardInterrupt` after the claim's first tool calls. The claim is `in_progress` with one attempt. A new graph on the same checkpointer carries on with a stub scripted only for the rest; the claim ends with the same thread id, one attempt and one decision, and the stub was never asked for the steps already done.
- [x] A test has the stub raise an error on every call: the claim goes back to `waiting` with its thread cleared and an `error` step, and its next attempt runs on a new thread with a fresh conversation.
- [x] A test approves a claim, makes `pay` fail on the network twice and then succeed, and the retry policy pays it once.
- [x] A test has the stub time out once and then answer, and the `agent` node's retry policy carries on (the retry delay set to zero in the test).
- [x] A test has a stub that never stops calling tools: the graph stops after 30 model calls and the attempt fails.
- [x] A test stops the queue agent partway through a run with a cap of 2, after its first claim; the next `uv run -m agent` (called through `main`) carries on with the run, works one more claim, finishes the run with a summary, and starts no new run.
- [x] The existing claim and queue agent tests pass, changed only where `pay_claim` is gone and the payment is the graph's.
- [x] A test checks the checkpointer is `PostgresSaver` on a pool of at most 4 with the lab's settings when `DATABASE_URL` is set (built, not connected), and `InMemorySaver` without it.
- [x] `npm run check:python` passes without `.env`, in a git worktree of the commit.
- [ ] Moved to phase 5, after its first reseed: Supabase was seeded before the new `thread_id` column, and a reseed now would be a fourth. A claim stopped partway with the stub model in one process carries on in another from the Postgres checkpoint.

### Phase 4: waiting for a sign-off

Add the `sign_off` node and route an approval over the limit to it. Add the `sign_offs` table, the new `sign_off`, `needs_sign_off` on the claim, and the sign-off copied onto the payment. Add `agent/service.py` and `npm run dev:agent`, and start it from `npm run dev`. The backend tells the service after each sign-off. On the claim page, show who signed off and when, show the claim in progress after a sign-off, and keep polling until it's paid. The e2e backend points `UNDERCOVER_AGENT` at a stand-in on port 8003, `e2e/agent-stand-in.mjs`, which records the requests it gets, so the e2e tests never reach the service `npm run dev` starts.

- [x] A test runs a claim over the limit on the stub: the graph stops at `sign_off` with the payout in the interrupt, the claim is `awaiting_signoff` with `needs_sign_off` true and no payment, and the checkpoint's `next` is `sign_off`.
- [x] A test signs it off through the backend, with the backend's call to the agent routed to the service in the test: the claim is `in_progress` straight after the sign-off, then `decided` and paid once, with the handler and the sign-off time on the payment. Resuming it a second time pays nothing more.
- [x] A test signs off while the service can't be reached: the sign-off stands and the claim is `in_progress`; the next `uv run -m agent` (through `main`) carries on with it and pays it.
- [x] A test signs off a claim left for a handler with an unpaid approval: the agent pays it on a new thread without calling the model.
- [x] Backend tests: `sign_off` records the handler and time and no longer pays, and the sign-off is committed before the agent is told; `pay_claim` still refuses a payout over the limit with no sign-off with `409`; a handler without the authority is still refused with `403`; a second sign-off is refused with `409`.
- [x] A test of the service: `resume_claim` answers `202`, and two claims sent at once are carried on one after the other.
- [x] `vitest` tests cover the sign-off shown with the handler and time, a claim in progress after a sign-off, and the `payment` step.
- [x] The e2e sign-off test signs off a claim over the limit on the claim page, sees it in progress, and finds that the stand-in on port 8003 received `POST /claims/<claim_id>/resume`.
- [x] `npm run dev` starts the backend, the agent's service and the dashboard on Windows, and `curl http://127.0.0.1:8002/health` answers.
- [x] `npm run check` passes without `.env`, in a git worktree of the commit.

### Phase 5: a live run on Supabase, and the documents

With your go-ahead, reseed Supabase. Start `npm run dev` and run `uv run -m agent --cap 5` on the default model. Sign off the held claim on the dashboard with the Playwright MCP server. Then, with your go-ahead for a second reseed, the restart test. Then update the documents.

- [x] After reseeding, a claim stopped partway with the stub model in one process carries on in another from the Postgres checkpoint (moved from phase 3).
- [x] `uv run -m agent --cap 5` works five claims, and an approval over the limit is `awaiting_signoff` with its thread paused at `sign_off`. If none of the five is over the limit, I say so and run CLM-1008 on its own, a $2,240 approval in the last run.
- [ ] Signed off on the dashboard through the Playwright MCP server, the held claim shows as paid within five seconds, with the handler and the time.
  Not met. Both held claims showed as paid with the handler and the time, but 19 and 14 seconds after the sign-off, and 18 seconds on the second run. Each round trip to Supabase from here takes about 250 ms, and the resume made dozens of them. After `docs/PLAN_ROUND_TRIPS.md`, a sign-off is paid about 7 seconds after the request starts, and shows on the claim page 6.7 seconds after the click.
- [x] During the run, `SELECT count(*) FROM pg_stat_activity WHERE usename = 'postgres'` through the Supabase MCP server stays at 12 or below. I take the count before the run too, since Supabase's own services may hold some connections as postgres.
- [x] Through Langfuse's API, the held claim's session has traces from before the sign-off and after it.
- [x] After reseeding again, I stop `uv run -m agent --cap 5` once a claim's first steps show on the dashboard. The claim is `in_progress`. The next `uv run -m agent` carries on with it on the same thread id, with its attempts unchanged and one decision, and finishes the stopped run.
- [x] `docs/SPEC.md` describes the agent waiting for a sign-off and carrying on after a restart, with its Rules unchanged. `docs/TECH_STACK.md` covers Supabase and SQLAlchemy Core, the graph, the checkpointer, the agent's service and Langfuse. `docs/PROCESS.md` says what `npm run dev` starts, that it needs `.env`, and how to reseed. `docs/STATUS.md` describes what's built, the commands and the live run.
- [x] `npm run check` passes without `.env`, in a git worktree of the commit.

## Open questions

- **`docs/SPEC.md` has no section on working the queue.** The brief asks me to update one. The nearest is "The pilot", which says what the agent does on each claim, so I'll update that. Tell me if you'd rather have a new section.
- **The service and a run can reach the same claim.** If a handler signs off while `uv run -m agent` is starting, both may carry on with that claim. The payment can't happen twice, but the claim page could show a step twice. Working claims side by side is the swarm build, so I'd leave it until then.
- **A step can be recorded twice.** If the agent is stopped after a node records its steps but before the checkpoint is saved, the node runs again on restart and records them again. The decision and the payment are safe; only the list of steps repeats.
- **The live runs cost money.** Five claims on DeepSeek V4.1 Flash, twice, should cost cents. `MODEL_NAME=openrouter/free` runs them free, though a free model may not finish five claims.
