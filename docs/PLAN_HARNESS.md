# Plan: the agent's harness

This plan builds what `docs/HARNESS.md` asks for: one run that works the whole queue (or a capped part of it), a to-do list the team can watch, a fresh subagent for each claim, the claims manual looked up section by section, failures put right without a person stepping in, DeepSeek V4.1 Flash as the default model, and two sets of instructions on the instructions page.

## Approach

The pilot's run loop in `agent/__main__.py` did the organizing: it listed the waiting claims and called `run()` on each in turn. This build moves that job to a second agent, the queue agent, and keeps the code around it for the things a model must not be trusted with: the cap, the count of attempts, putting a failed claim back, and refusing to decide or pay twice.

Main choices, and why:

- **Two agents, both LangChain's `create_agent`.** The queue agent plans and works the queue; the claim agent is the pilot's agent, reworked, and works one claim. The queue agent reaches the claim agent through a tool, `work_claim(claim_id)`, which starts a claim agent on a new thread, waits for it and returns one line: `CLM-1004: approve $215.00 (decided)` or `CLM-1004: failed (timeout), back in the queue`. That is the whole subagent pattern: no new framework, as the brief asks, and the queue agent's context grows by one line a claim instead of by every tool result. `deepagents` is in `pyproject.toml` for the labs, but we don't use it in the product.
- **The rules live in code and the backend, not in the prompt.** The cap is counted inside `work_claim`, which refuses a claim past it. Attempts are counted by the backend. The backend already refuses a second payment; it will now also refuse a second decision. The instructions tell the agents what to do, and the code makes sure the important parts happen even if a model gets them wrong.
- **Our own `write_todos` tool, not LangChain's `TodoListMiddleware`.** The middleware keeps the list in the agent's state with three statuses (`pending`, `in_progress`, `completed`). We need a fourth, left for a handler, and the list has to reach the dashboard. A tool that sends the whole list to the backend on every change does both in a few lines. The queue agent rewrites the whole list each time, the same pattern as the middleware, so the stored list is always the agent's latest plan.
- **A run is a record in the backend.** A new `runs` table holds the run's cap, its to-do list, when it started and finished, and the final summary for the handlers. The dashboard reads the latest run.
- **Failures are handled at three levels.**
  1. A model call that fails with a timeout or a provider error is retried with backoff by LangChain's `ModelRetryMiddleware`. A backend call that fails on the network is retried by `ToolRetryMiddleware`. An error the backend returns on purpose, such as the 409 on a large payout, still goes back to the model to read, as in the pilot.
  2. A claim agent that still fails, runs past a limit on model calls (`ModelCallLimitMiddleware`, so a confused model can't loop forever), or finishes without recording a decision, is a failed attempt. `work_claim` catches the error, records it as an `error` step on the claim, and calls the backend's new `release_claim`. The backend puts the claim back to `waiting` after a first failed attempt and to a new status, `needs_handler` (shown as "Left for a handler"), after a second. `work_claim` then returns the failure as its one line, so the queue agent carries on. One bad claim never stops the run.
  3. Before the queue agent finishes, a small middleware of our own (`after_model`) checks with the backend for waiting claims the run should still work: claims it put back for a retry, and any waiting claims while the cap isn't reached. If there are any, it adds a message naming them and sends the queue agent back to work. The instructions also ask the agent to check, but the middleware makes sure.
- **No claim is decided or paid twice.** `record_decision` now refuses a claim that already has a decision (today it replaces one). `pay_claim` already refuses a second payment. A retried claim may already have a decision, for example an approval whose payment failed; the claim agent sees the decision in `get_claim` and only pays it.
- **A handler can pay a claim left for them.** If an approval was recorded but its payment failed twice, the claim is `needs_handler` with an unpaid approval. `sign_off` now accepts such a claim as well as one `awaiting_signoff`, and the claim page offers the Sign off button for it. The authority to sign off is still needed only for a payout over the limit.
- **Nothing is left stuck in progress.** Besides `release_claim` after every failure, `start_run` puts back any claim left `in_progress` by a run that was killed, counting it as a failed attempt.
- **Retries happen in the same run, and the cap counts claims, not attempts.** A run capped at five works at most five different claims; a retry of one of those five doesn't use up the cap.
- **Claims are worked one at a time.** If the queue model asks for several claims in one message, LangGraph would run them in parallel threads. `work_claim` holds a lock so they run in turn. Running claims in parallel is the swarm build in Week 2, so we don't build it now.
- **The manual and the wording, looked up by section.** The backend seeds `data/claims_manual.md` as well as the wording, and serves both by section: `get_contents` lists each document's numbered sections, and `get_section` returns one. The claim agent loses `get_policy_wording` and gets `get_contents` and `read_section(document, section)` in its place, so it reads the table of contents and then only what the claim needs, as a handler does. The `##` sections are the right size: the manual's longest, section 7 (interpretation notes), is about 3,000 characters. The endpoint for the whole wording goes, since nothing uses it any more.
- **What the agent read is its own kind of step.** The run loop records a `read_section` result as a `read` step, such as "Claims manual 9. Repeat claims", in place of the usual `tool_result`. The claim page lists those steps under "What the agent read", and they still appear in order in the steps.
- **Two instruction files.** `backend/instructions/queue.md` and `backend/instructions/claim.md`, served by `get_instructions` with the name in the path. The claim instructions are rewritten from the wording and the manual: which sections to look up for which kind of claim, the checks from manual section 4, repeat claims, meals without receipts, wild animals, and that a referral says what is needed. I write them from `data/policy_wording.md` and `data/claims_manual.md` only. I won't open `data/evals/`.
- **The model.** `DEFAULT_MODEL` becomes `deepseek/deepseek-v4.1-flash` with low reasoning effort; `MODEL_NAME` still overrides it. Both agents use the same model.
- **Reseeding.** The database gets a new table and a new column, and `CREATE TABLE IF NOT EXISTS` won't add a column to an existing table, so the existing `undercover.db` must be deleted before the live run in phase 6. The tests and e2e already use fresh databases. Deleting the file is destructive, so I'll ask you before I do it.

## The API changes

| Method and path | `operation_id` | Change |
|---|---|---|
| `POST /api/runs` | `start_run` | new: takes `cap` (a number, or 0 for no cap), puts back claims left in progress, returns the run |
| `GET /api/runs/latest` | `get_latest_run` | new: the latest run with its to-do list, or `null` before the first run |
| `PUT /api/runs/{run_id}/todos` | `update_todos` | new: replaces the run's to-do list |
| `POST /api/runs/{run_id}/finish` | `finish_run` | new: takes the summary for the handlers |
| `POST /api/claims/{claim_id}/release` | `release_claim` | new: takes `error`; puts an `in_progress` claim back to `waiting`, or to `needs_handler` on its second failed attempt |
| `GET /api/documents` | `get_contents` | new: the sections of the wording and the manual |
| `GET /api/documents/{document}/sections/{section}` | `get_section` | new: one section, by document (`wording` or `manual`) and number |
| `GET /api/instructions/{name}` | `get_instructions` | now takes `queue` or `claim` |
| `POST /api/claims/{claim_id}/decision` | `record_decision` | now refuses a claim that already has a decision |
| `POST /api/claims/{claim_id}/start` | `start_claim` | now counts an attempt, and refuses a claim that is `needs_handler` |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off` | now also pays an unpaid approval on a claim left for a handler |
| `GET /api/policy-wording` | `get_policy_wording` | removed |

A to-do item is `{"content": "...", "status": "pending" | "in_progress" | "completed" | "left_for_handler"}`. Step kinds gain `read` and `error`. Claim states gain `needs_handler`.

## Phases

### Phase 1: runs, to-do lists and failed attempts in the backend

Add the `runs` table and the four run operations, the `attempts` column on claims, `release_claim`, the `needs_handler` status, and the stricter `start_claim` and `record_decision`. Add `read` and `error` to the step kinds.

- [x] `uv run pytest backend` passes, with tests for each new operation and change below.
- [x] A test starts a run with a cap of 5, replaces its to-do list twice, finishes it with a summary, and `get_latest_run` returns the cap, the second list, the summary and a finish time. Before any run, `get_latest_run` returns `null`.
- [x] A test checks `update_todos` refuses an unknown status with `422`, and an unknown run with `404`.
- [x] A test releases a claim after its first attempt and finds it `waiting`; starts and releases it again and finds it `needs_handler`; and `start_claim` then refuses it with `409`.
- [x] A test checks `release_claim` refuses a claim that isn't `in_progress` with `409`.
- [x] A test leaves a claim `in_progress`, starts a run, and finds the claim `waiting` with one attempt counted.
- [x] A test checks `record_decision` refuses a second decision on a claim still `in_progress` (an approval waiting for payment), and the first decision stands.
- [x] A test approves a claim under the limit, fails it twice so it is `needs_handler` with no payment, and `sign_off` pays it and the claim is `decided`. `sign_off` still refuses a `needs_handler` claim with no approval.
- [x] `npm run check:python` passes.

### Phase 2: the claims manual and the wording by section

Seed `claims_manual.md` into `documents`, split both documents into their `##` sections, and add `get_contents` and `get_section`. (`get_policy_wording` goes in phase 3 with the agent's tool that calls it, so the pilot's agent keeps working between phases.) Update `docs/SPEC.md`: the manual moves out of "Not for now", with a line on how decisions use it.

- [x] A test checks `get_contents` lists the wording's 12 sections and the manual's 14, each with its number and title, and no section text.
- [x] A test checks `get_section` for manual section 10 returns "10. Meals without receipts" and its text, and nothing from section 11; and returns `404` for section 99 and for a document that doesn't exist.
- [x] The seed test's list of files now includes `claims_manual.md`, and it still proves nothing under `data/evals/` or `data/security/` is opened.
- [x] With `npm run dev:backend` running on a fresh database, `curl http://localhost:8000/api/documents/manual/sections/9` returns "9. Repeat claims".
- [x] `docs/SPEC.md` no longer lists the manual under "Not for now".
- [x] `npm run check:python` passes.

### Phase 3: the claim agent

Rework `agent/main.py` into the claim agent, and remove `get_policy_wording` from the backend. Its tools: `get_claim`, `get_policy`, `get_claim_history`, `get_contents`, `read_section`, `record_decision` and `pay_claim`. Add `ModelRetryMiddleware`, `ToolRetryMiddleware` for network errors on the backend tools, and `ModelCallLimitMiddleware`; give the model a timeout. Record `read_section` results as `read` steps. Add `work_claim(claim_id)`, the function that runs a claim agent on a fresh thread, records an `error` step and releases the claim on any failure (including a run that ends without a decision), and returns the one-line outcome. Write `backend/instructions/claim.md` from the wording and the manual. Change the default model.

- [ ] `uv run pytest agent` passes with the stub model, including the pilot's tests updated for the new tools.
- [ ] A test runs a claim whose stub reads manual section 9 and wording section 5 and declines; the steps include two `read` steps naming those sections, and the decision is recorded.
- [ ] A test has the stub model raise on every call: `work_claim` returns a failure line, the claim is `waiting` with an `error` step, and a second failure leaves it `needs_handler`.
- [ ] A test has the stub model reply without deciding: `work_claim` treats it as a failed attempt and the claim goes back to `waiting`.
- [ ] A test has the stub model fail once and then succeed, and the retry middleware lets the claim be decided (the retry delay set to zero in the test).
- [ ] A test retries a claim that was approved under the limit but not paid: the second attempt pays it, and the decision isn't replaced.
- [ ] A test checks the default model is `deepseek/deepseek-v4.1-flash` with low reasoning effort, and that `MODEL_NAME` overrides it.
- [ ] `backend/instructions/claim.md` names `get_contents` and `read_section`, and nothing in it comes from `data/evals/`.
- [ ] `npm run check:python` passes.

### Phase 4: the queue agent

Add `run_queue(cap, thread_id)`: it starts a run with the backend, then runs the queue agent with the tools `list_waiting_claims`, `write_todos` and `work_claim`, the retry middleware and the check for missed claims, and finishes the run with the agent's final reply as the summary. Write `backend/instructions/queue.md`: list the waiting claims, plan them as a to-do list in the order you choose, keep the list up to date, work each claim, mark claims left for a handler, check for anything missed, then write a short summary. Change the command line:

- `uv run -m agent` works the whole queue.
- `uv run -m agent --cap 5` works at most five claims and leaves the rest waiting.
- `uv run -m agent CLM-1001` works one claim through `work_claim`, without the queue agent.

Each prints the one-line outcomes and the summary.

- [ ] A test runs the queue agent with a stub that writes a to-do list, works three claims and finishes; the stored list and the summary match, and the three claims are decided.
- [ ] A test runs with a cap of 2 while the stub asks for three claims: the third `work_claim` is refused with a message that the cap is reached, and the third claim stays `waiting`.
- [ ] A test has one claim's agent fail on every call: the run still works the claims after it, the failed claim is retried in the same run, and after its second failure it is `needs_handler` and the run finishes.
- [ ] A test has the stub try to finish while a claim within the cap is still waiting: the check for missed claims sends it back with a message naming the claim, and the claim is worked before the run finishes.
- [ ] A test checks the cap counts claims, not attempts: with a cap of 2 and one retry, two claims are worked.
- [ ] Tests check the command line's three forms call the right function with the right cap.
- [ ] `npm run check:python` passes.

### Phase 5: the dashboard

On the queue page, add a "Current run" panel above the queue: the run's cap and start time, its to-do list with a label for each status, and the summary once it's finished. It polls with the queue. Add the `needs_handler` status to the labels and counts (Raspberry, the brand's alert color). On the claim page, add "What the agent read", listing the `read` steps, show `error` steps in the steps in Raspberry, and offer the Sign off button on a claim left for a handler with an unpaid approval. The instructions page shows both sets of instructions under "Running the queue" and "Working a claim".

- [ ] `vitest` tests cover: the to-do list with each of its four statuses, the panel before any run, the finished run's summary, the new status label, the sections read on a claim, an error step, the Sign off button on a claim left for a handler with an unpaid approval (and not on one without), and both instructions.
- [ ] An e2e test starts a run, sets a to-do list through the API, and the queue page shows the list; it updates an item to done and the page shows it ticked off without reloading.
- [ ] An e2e test records a `read` step on a claim through the API and the claim page lists it under "What the agent read".
- [ ] The instructions e2e test finds both headings.
- [ ] I check the queue, a claim and the instructions in the browser with the Playwright MCP server, in light and dark mode.
- [ ] `npm run check:ts` and `npm run e2e` pass.

### Phase 6: a live run and the documents

With your go-ahead, delete `undercover.db` to reseed. Start `npm run dev`, and run `uv run -m agent --cap 5` on the default model while I watch the dashboard. Then update `docs/TECH_STACK.md` (the two agents, the middleware, the default model) and `docs/STATUS.md` (what's built, the commands, the result of the run).

- [ ] After reseeding, `uv run -m agent --cap 5` works five claims on its own and prints a summary. Twenty claims stay `waiting`.
- [ ] In the browser, the queue page shows the to-do list filling in and items ticked off during the run, and the summary at the end.
- [ ] Each of the five claims shows its steps, including the sections the agent read, and ends `decided`, `awaiting_signoff` or `needs_handler`, never `in_progress`.
- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md` and `docs/STATUS.md` describe the product as it now is.
- [ ] `npm run check` passes.

## Open questions

- **The live run costs money.** Five claims on DeepSeek V4.1 Flash should cost cents. Set `MODEL_NAME=openrouter/free` if you'd rather run it free, though a free model may not finish five claims within its daily allowance.
