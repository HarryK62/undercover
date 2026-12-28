# Plan: a swarm of claim agents and a scoreboard

This plan builds what `docs/SWARM.md` asks for: a dispatcher with no model in place of the queue agent, runs started from the dashboard, the cost and time of every claim, and evaluations scored against our handlers' decisions. `docs/PLAN_IMPROVE.md` builds on it, and starts once it's done.

SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Approach

### The dispatcher

`agent/dispatcher.py` is the lab's graph: `list_claims`, a `fan_out` that returns one `Send` for each claim, and `work_claim`, with `max_concurrency` set to N. It has no checkpointer. Its worker calls one function in the harness with a claim's id and its run, and that is the only place it touches the claim agent.

- **Rate limits and timeouts** pass through the harness without settling the claim, and the worker's `RetryPolicy` waits and calls it again. The claim is still in progress, so it carries on from its last saved step, as the same attempt.
- **Those two errors leave the graph's own retry policy.** It already retries a failed model call three times. Left in, a claim could make nine tries, each with a 120 second timeout. Other network errors are still retried there. `uv run -m agent CLM-1001` goes through the dispatcher's worker too, so it gets the same waits.
- **Any other error** releases the claim as today. If the backend puts it back to `waiting`, the worker tries it once more straight away, within its own place in the N.
- **LangGraph's `error_handler` needs a catch around it.** I tested the installed version, 1.2.12, with a stand-in worker at N of 1, 4 and 25. When the retries run out, the handler runs and every other claim is worked, but `invoke` still raises the original error at the end. So the dispatcher catches those two errors around `invoke`, and finishes the run from the backend's records. If the records show a claim that was never reached, the run is marked stopped.
- **A claim is never worked twice at once.** The service keeps one set of the claims in hand, used by the dispatcher's worker and by a resume after a sign-off. A dispatch skips a claim the other has, and a resume waits for it.

### Saving progress with 25 at once

- **Each claim run gets its own `PostgresSaver`** on the process's shared pool, since a saver holds a lock around every read and write. The instructions are read once a run, and the graph is compiled for each claim.
- **Fewer writes for each step.** The backend and the service have 4 connections each, and a round trip to Supabase takes about 250 ms from here. Recording cost as one more call to the backend would add to a queue 25 agents share. So `record_model_call` saves a model call's tokens, its cost and its steps together, and `record_steps` saves the results of one turn's tools together, in place of one call a step.

### Cost and time

- **Two tables, each with an optional run.** `model_calls` has the tokens and OpenRouter's `usage.cost` for each call. `work_periods` has the start and length of each stretch of work on a claim, sent once when the stretch ends. A wait for a sign-off falls between two stretches, so it's never counted, and neither is a wait before a retry.
- **A run's totals are sums over its own rows,** failed attempts included. The payment after a sign-off is a stretch with no run, unless a dispatch makes it.
- **A killed process loses the time of the stretch it was in.** Its model calls are already recorded.

### Runs

- **The `runs` table is reshaped:** kind (dispatch or evaluation), set, whether it's `tiny`, N, model, reasoning effort, status (`running`, `finished` or `stopped`), and its times. The cap, the to-do list and the written summary go. A `run_claims` table holds each run's claims, in the order it works them. Where each stands is read from the claim itself.
- **The summary is built by the backend from its records** whenever it's read, so it can't disagree with them.
- **The service creates the run, not the backend.** The backend passes on N and the set, and the service takes the lock, answers 202 or refuses with 409, then creates the run through the backend. If the service can't be reached, the backend answers 503 and the dashboard says it isn't running.
- **A sign-off is still paid during a dispatch.** Today one lock covers all the service's work. It becomes the lock on runs only, and a resume runs beside a dispatch.
- **After a restart** the service marks any run still running as stopped. `npm run dev` may start it before the backend is up, so it keeps trying, and refuses starts until it has done it.

### Evaluations

- **A copy is a claim with a run.** `claims` gains an `evaluation_id`, empty for the queue's own claims. A copy's id is new, such as `EV3-CLM-1001`, and is written into its record too. The queue, a dispatch and a sign-off all leave copies out.
- **A copy held for a sign-off counts as finished,** and its saved progress is deleted. One under the limit is paid on the copy, as the claim graph always does.
- **The handlers' decisions** are seeded into a table of their own with the decision, the payout and `tiny`, and the held-out claims into another. No claim operation reads either. All 25 held-out claims already have their policies and customers in the seed data.
- **`backend/scoring.py` holds the lab's measures** as plain functions, and the backend applies them to its own records. `agent/api.py` gets no function for the scores or for asking for a run, and `test_the_agent_cant_read_the_scoreboard` checks its function names.

## The API changes

| Method and path | `operation_id` | Change |
| --- | --- | --- |
| `POST /api/dispatches` | `start_dispatch` | new: takes N, 1 to 25; asks the service |
| `GET /api/dispatches/latest` | `get_latest_dispatch` | new, replaces `get_latest_run`: claims, summary, cost and time |
| `POST /api/evaluations` | `start_evaluation` | new: takes the set, `tiny` and N; asks the service |
| `GET /api/evaluations` | `list_evaluations` | new: newest first, with every measure |
| `GET /api/evaluations/{run_id}` | `get_evaluation` | new: each claim beside the handler's decision |
| `POST /api/runs` | `create_run` | replaces `start_run`; makes the copies for an evaluation |
| `GET /api/runs/{run_id}/claims` | `list_run_claims` | new: the ids of a run's claims, for the dispatcher |
| `POST /api/runs/{run_id}/finish` | `finish_run` | takes finished or stopped, no summary |
| `POST /api/runs/stop` | `stop_open_runs` | new: marks runs left running as stopped |
| `POST /api/claims/{claim_id}/model-calls` | `record_model_call` | new: tokens, cost and steps |
| `POST /api/claims/{claim_id}/steps` | `record_steps` | replaces `record_step`: takes a list |
| `POST /api/claims/{claim_id}/work` | `record_work` | new: a stretch of work, once it has ended |
| `PUT /api/runs/{run_id}/todos` | `update_todos` | removed |
| `POST /dispatches`, `POST /evaluations` (agent's service) | `start_dispatch`, `start_evaluation` | new: 202, or 409 while a run is going |

`GET /api/instructions` (`get_instructions`) no longer takes a name, as there is one agent with instructions.

No new dependencies.

## The code standards

`docs/CODE_STANDARDS.md` has 6 rules, and the briefs cite rules up to 14 that this repo has never had. I propose adding only what these two builds need, continuing from 6. You approve them with this plan, and phase 5 adds them:

> 7. One module for each way out: every call to the backend from the agent is in `agent/api.py`, every call to the agent's service from the backend is in `backend/agent_service.py`. A new outside service gets a module of its own.
> 8. The agent has five parts: `api.py`, `tools.py`, `harness.py`, `dispatcher.py` and `service.py`. Rules that must hold live in code or the backend, not in a prompt.
> 9. Instructions for an agent state goals and what it has to work from, not a list of steps.

Where a brief cites rule 7 or 13, I'll follow new rules 7 and 8, and for rule 14, new rule 9. The improver's build then adds its own modules to them.

## How I'll check the work

- **Tests** use a stub model and never reach a model or Supabase.
- **Browser checks in phases 1 to 4** run on a scratch SQLite file, started by a script in the scratchpad without `DATABASE_URL`, with test data played in through the API. Your Supabase data isn't touched until phase 5.
- **`npm run check` without `.env`** runs in a git worktree of the commit, because your rules say never to touch `.env`.

## Phases

### Phase 1: GPT-6 Luna, and the cost and time of every claim

The new default model, `model_calls`, `work_periods`, `record_model_call`, `record_steps` and `record_work`. The queue agent stays for now.

- [x] Tests: the default is `openai/gpt-6-luna` at `low`; with `MODEL_NAME` set, that model runs with no reasoning effort.
- [x] Tests: a stub claim with three model calls of known cost has their sum and tokens; a failed attempt's calls are counted; a claim worked by id has no run.
- [x] A test holds a claim for a sign-off, moves the clock an hour, signs it off, and finds the hour left out of its time.
- [x] A test counts the backend calls for one model turn with two tools: one for the model call and one for both results. The claim page shows the same steps as before.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 2: the dispatcher in place of the queue agent

`agent/dispatcher.py`, a saver for each claim run, and the reshaped runs. Remove the queue agent and its middleware, `queue.md`, the to-do list with its end-to-end test, and `uv run -m agent` without a claim id.

- [x] A test works 12 claims at N=4 and finds never more than 4 at once, and 4 at some point, oldest submitted first.
- [x] Tests: a claim that hits a rate limit once carries on as the same attempt on the same thread, with one decision; one that never stops hitting it stays in progress, the other claims are all worked, and the run finishes.
- [x] Tests: a claim that fails is tried once more in the same dispatch; one that fails twice is left for a handler; neither stops the others.
- [x] A test stops a dispatch partway with `KeyboardInterrupt`. The next one carries on the claims in progress as the same attempts, and each claim has one decision and at most one payment.
- [x] Tests: a claim already in hand is skipped; each claim run has a saver of its own, and all share one pool of at most 4.
- [x] `uv run -m agent CLM-1001` works one claim, through `main` on the stub, and without a claim id it exits with a message.
- [x] A search finds nothing left of the queue agent, `write_todos` or `queue.md` in the product. The instructions page shows the claim agent's.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 3: starting a dispatch from the dashboard

`backend/agent_service.py`, the service's starts and its one-run lock, and the run panel.

- [x] Tests: a second start gets 409 with one run recorded; N of 0 or 26 gets 422; with the service down the start gets 503 and records nothing.
- [x] A test signs off a claim during a dispatch and finds it paid before the dispatch ends.
- [x] Tests: a service that starts marks a running run as stopped, does so once a backend that was down comes up, and refuses a start until then.
- [x] A test builds the summary for claims approved, declined, referred, held for a sign-off, left for a handler and still in progress, and matches it to one written by hand.
- [x] `vitest`: N starts at 3 and stays within 1 to 25; the panel shows each claim, the summary, the cost and the time; a refusal shows its reason.
- [x] End to end: starting a dispatch with N=5 reaches the service's stand-in with 5, and the panel follows a dispatch the test plays through the API.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 4: evaluations and the Scoreboard

The handlers' decisions and the held-out claims seeded, the copies, `backend/scoring.py`, and the Scoreboard and evaluation pages.

- [x] Tests of each measure against values worked out by hand: a wrongful decline ($1,500), a wrongful approval held for a sign-off (its payout), a needless referral ($50), a right approval $40 out, one $1 out, and an undecided claim counted as a referral.
- [x] A test runs an evaluation on the stub and finds the queue's claims and counts unchanged. A dispatch afterwards works no copies, and `tiny` works five.
- [x] Tests: a copy over the limit counts as finished, its checkpoints are gone, and signing it off gets 409.
- [x] Tests: `get_claim` on a copy holds nothing from the handlers' decisions, and `test_the_agent_cant_read_the_scoreboard` passes.
- [x] A test stops an evaluation partway and finds it shown as stopped.
- [x] `vitest` and end to end: starting an evaluation reaches the stand-in with the set and N. One played through the API shows on the Scoreboard with every measure and opens to its claims, with the misses marked in words as well as color. A copy's page has no sign-off form.
- [x] In the browser: the Queue, Scoreboard and evaluation pages in light and dark mode.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 5: the live runs and the documents

- [x] With your go-ahead, one `npm run seed` on Supabase. The Supabase MCP server shows 25 claims waiting, 25 held-out claims, 50 handlers' decisions and no runs.
- [x] A dispatch at N=3, stopped partway by killing every process listening on port 8002. After `npm run dev` starts again the run shows as stopped, and a dispatch at N=25 carries on the claims in progress as the same attempts and works the rest. Their start times show them running together.
- [x] I report the run's time against the sum of its claims' times, and time per claim at N=3 and N=25 for claims worked from the start, with where the time goes if N=25 is slower.
- [x] (After a fix: the first N=25 dispatch left the backend stuck, with its threads all waiting for a connection. It was stopped, and the next one finished.) No claim fails for want of a connection, and `pg_stat_activity` shows at most 12 connections as postgres during the dispatch.
- [x] A held claim is signed off on the dashboard, and I report how long it takes to be paid, against five seconds. **It took 8 seconds, so the five-second target isn't met.**
- [x] An evaluation of the evaluation set at N=25 and one of the held-out set's `tiny` claims at N=5 show every measure, with the queue's counts the same before and after.
- [x] Through Langfuse's API, the claims of the N=25 dispatch are found by its tag, each in a session of its own.
- [x] I report what the runs spent and the cost per claim, which `docs/PLAN_IMPROVE.md` needs for its $0.50 limit.
- [x] `docs/SPEC.md` (its Rules unchanged), `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md` and `docs/STATUS.md` describe the product as it now is.
- [x] `npm run check` passes in a worktree without `.env`, and I report the results.

## Risks

- **A sign-off will probably miss five seconds.** It takes about 7 today, and `docs/STATUS.md` already records that as not met. Nothing here makes it faster, and it may be slower during a dispatch, when it shares connections. I'll report the figure rather than tick the box if it misses.
- **N=25 may be slower for each claim.** My rough estimate: 25 claims of about ten model turns, with two backend writes a turn at about a second each, is some 500 seconds of database work over 4 connections, or about two minutes. That could set the run's time instead of the slowest claim. The brief keeps us to 4 connections, so phase 5 measures it first. If it's bad, the next step is fewer round trips for each write, which I'd bring to you as its own change.
- **Supabase is reseeded twice in all,** once here and once for the improver's build. Each clears the claims, the runs and the checkpoints, and I'll ask before each one.
- **The live runs** work about 55 claims: 25 dispatched, 25 evaluated and 5 `tiny`. I have no cost per claim for Luna in the product yet. The lab's $0.0003 to $0.0006 is a floor, since the product's agent makes more calls.
