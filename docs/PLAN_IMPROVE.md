# Plan: an improver for the claim agent, and handlers who sign in

This plan builds what `docs/IMPROVE.md` asks for: handlers who sign in, the claim agent's configuration in versions, a Settings page, a judge for the explanations, an improver that works in rounds a handler approves, and a dashboard that looks like enterprise software.

SIDENOTE: For consistency with the course, please read `labs/week2day5.ipynb` and build the judge, the configuration's versions and the improver in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## Before phase 1: the swarm

`docs/IMPROVE.md` builds on the dispatcher, evaluations and the Scoreboard from `docs/SWARM.md`, which this repo doesn't have yet. We build the swarm here first, from `docs/PLAN_SWARM.md`, and this plan starts when that one is done. It relies on:

- `agent/dispatcher.py`, and the one harness function its worker calls
- `backend/agent_service.py`, and `start_dispatch` and `start_evaluation`
- runs that record their set, N, model, reasoning effort, cost and time, with a result for each claim
- evaluations that work copies of the claims, and tables for the held-out claims and the handlers' decisions
- the one-run lock in `agent/service.py`

I'll correct any name here that differs once the swarm is in, and put its measured cost per claim beside the $0.50 limit.

The brief cites rules 7, 13 and 14 of `docs/CODE_STANDARDS.md`, which has 6. `docs/PLAN_SWARM.md` proposes the few that are needed, and this build follows those.

## Approach

### Sign-in

- **The backend checks a token; it never sees a password.** The dashboard signs in with `signInWithPassword` and sends the access token as a bearer token with each action. A new module, `backend/auth.py`, checks it with `PyJWKClient` and the audience `authenticated`, accepting only asymmetric algorithms (your project signs with ES256, as your lab run shows). It then finds the handler by the token's email.
- **Two FastAPI dependencies carry the rule.** `SignedIn` gives the handler or refuses with 401. `Senior` builds on it and refuses with 403, saying why, when the handler can't approve over the limit. An action takes one or the other in its signature, so a missing check is easy to see.
- **The key lookup gets a 5 second timeout.** PyJWT's default is 30 seconds, and it holds a lock while it fetches, so one slow fetch would hold up every action.
- **`handler_id` leaves the sign-off's body.** The handler comes from the token only.
- **`.env` reaches Vite through the process.** `dev:dashboard` becomes `node --env-file=.env node_modules/vite/bin/vite.js dashboard`. Vite reads `VITE_` names from its own environment, which I checked in its source, so `vite.config.ts` needs no `envDir`, and the unit and end-to-end tests can't pick up `.env` by accident. Names without `VITE_` never reach the browser.

### Versions and settings

- **A version is one row:** its instructions, model, reasoning effort, reason, who proposed and approved it, when, the round, the version it was based on, and its state (`under_test`, `kept`, `rolled_back` or `stopped`). The current version is the latest one kept, so there is no separate pointer to fall out of step.
- **A diff compares a version with the one it was based on.** If version 2 is rolled back, version 3 starts from version 1, and comparing it with version 2 would show changes nobody made. The page names both versions.
- **The backend works out diffs** with `difflib.unified_diff`, returned as typed lines (added, removed, unchanged), so one dashboard component shows versions, recipes and proposals.
- **The agent's operation holds no scores.** `get_configuration` returns only the version, instructions, model and reasoning effort. The dashboard's `list_versions` has the scores, and `agent/api.py` has no function for it.
- **The approval limit is saved on each decision.** A new limit applies to decisions recorded after it, so `record_decision` stores the limit it used, and `needs_sign_off`, `pay_claim` and `sign_off` read it from there. Otherwise raising the limit would release payouts already waiting.
- **Settings are one validated record, with a history** of what changed, who changed it and when. The defaults are the lab's, from a new `data/improvement.json`:

| Setting | Accuracy | Grade | Cost per claim | Time per claim |
| --- | --- | --- | --- | --- |
| Floor | 0.6 | 1.0 | | |
| Noise | 0.1 | 0.15 | 15% | 15% |
| Tolerance | 0.1 | 0.15 | 100% | 25% |

  The spending limit is $0.50 a round, the agents at once 25, and the approval limit $1,000. "Accuracy" is the lab's `accuracy`: the decision matches and the payout is within a dollar.
- **The models allowed** are in `data/models.json`, with the lab's three models, their reasoning efforts and numeric prices.
- **`MODEL_NAME`** is applied in one place in the backend. When it's set, that model at `default` is the only one allowed, its price is 0 and the judge is off.

### The judge

- **`backend/judge.py` holds the only call to Jev,** with the lab's model, rubric and three questions. It passes `server_url` on each call and `retries=None`. Left unset, the SDK retries with backoff for up to an hour.
- **Grading has a deadline of its own.** The SDK's 10 second timeout goes to `httpx`, which applies it to each stage of a request rather than to the whole of it. `finish_run` therefore stops waiting after 12 seconds and leaves the rest as not graded. The agent's client waits 30.
- **No database connection is held while grading.** The backend has 4. `finish_run` reads what it needs, gives the connection back, grades in parallel, then writes every grade in one statement.
- **Not graded and F are different.** An undecided claim gets F and 0 without a call. A failed call, or a reply without probabilities, is not graded and stays out of the average.

### The rule

`backend/verdict.py` holds the lab's `compare` and `keep_or_roll_back` as plain functions of the scores and the round's settings, with no database, so tests can check them by hand.

- **Values are rounded before they are compared.** In floating point `0.7 + 0.1` is `0.7999999999999999`, so the lab's code would count 0.7 to 0.8 as more than the noise of 0.1. It is exactly the noise, so it shouldn't count.
- **Only graded runs count towards a version's scores.** The brief says a version without a grade is rolled back. I read that strictly: a new version needs both held-out runs graded. A current version whose first evaluations have no grade stops the round before the improver spends anything.

### The improver

- **`agent/improver.py`** builds the lab's agent: `create_agent`, the four tools with the lab's names, and `HumanInTheLoopMiddleware` on the two propose tools. **`agent/improver_api.py`** is its client. `agent/api.py` stays without the scores.
- **A model that isn't allowed never reaches a handler.** The middleware takes a `when` condition for each tool. A proposal outside the models allowed doesn't pause; the tool runs and returns the refusal. The backend checks as well.
- **The cap on model calls covers the round.** Each approval starts a new run of the graph on the same thread, so the cap is `thread_limit`; `run_limit` would start again at every approval.
- **Each model call's cost is recorded before the pause.** The recorder is a small middleware placed so that it runs before the approval step, and a test checks a cost isn't counted again on resume.
- **The checkpointer** is a `PostgresSaver` of the improver's own on the process's shared pool, so the service still has at most 4 connections.
- **`run_evaluation` runs three evaluations** through the dispatcher in a fresh `contextvars.Context`. The backend estimates all three before the first starts, so a round doesn't pay for one it can't finish, and checks again as each begins.

A round moves through these stages, which the backend stores and the page shows:

`first_evaluations` → `improving` → `change_waiting` → `evaluations` → `improving` → `recipe_waiting` → `finished`, or `stopped` from any of them.

What happens at the edges:

| Situation | Result |
| --- | --- |
| The improver proposes nothing | The round finishes with no version tried |
| It ends without evaluating an approved version | The version is rolled back as not evaluated |
| The evaluations don't fit in what's left, or are cut short | The version is rolled back, saying so |
| The first evaluations are cut short by the limit | The round stops and the current version stays |
| The limit is spent after the verdict | The verdict stands, and the round finishes with no new recipe |
| The service restarts while the round is working | The round is marked stopped, and a verdict already given stands |
| The service restarts while a proposal is waiting | The round is still waiting and can be approved |

- **An approval names its proposal,** so an approval from an out of date page can't approve a newer one. The service takes the one-run lock first, then records the decision and the handler, answers, and resumes in the background. If the lock is taken, it refuses, says what is running, and nothing is recorded.
- **Stopping works through the backend's refusals.** After a stop, the backend refuses to start a claim or record a model call for the round. The harness treats that refusal as the end of the claim rather than something for the model to read. Each claim agent can have one model call in hand, whose cost isn't recorded.
- **The spending limit can be passed slightly.** No claim starts once the limit is spent, but up to 25 may already be in hand and they finish. The credit limit on the OpenRouter key is the hard stop.
- **An estimate needs an earlier cost.** After a reseed no claim has one, so the first evaluation starts without an estimate, with the limit still applying to each claim.
- **The improver's instructions** wrap the recipe and state goals. They list what our claim agent works from, which is more than the lab's sees: the manual, the customer's history and the search tools.

### The dashboard

Phase 1 builds the shared parts: the page header, buttons, status badge, table styles, the confirmation dialog on the native `<dialog>`, and loading, empty and error states. Later pages then start with them, and phase 6 is a polish rather than a rebuild. The theme is a `data-theme` attribute on the page, set before the first paint. Polling keeps the last data on screen while it refreshes, so nothing jumps.

### Where the lab and the brief differ

| | Lab | This build |
| --- | --- | --- |
| Version 1's reasoning effort | `medium` | `low` |
| The improver's reasoning effort | `high` in your copy, `medium` in the committed one | `medium` |
| Judge timeout | 60 seconds | 10 seconds, no retries |
| A claim with no decision | the judge is asked | F, without asking |
| Current version's scores | every run | whole-set evaluations that rounds ran |

## The API changes

| Method and path | `operation_id` | Who | Change |
| --- | --- | --- | --- |
| `GET /api/me` | `get_me` | signed in | new: the handler and what they may do |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off` | signed in | no body; the handler comes from the token |
| `POST /api/dispatches`, `POST /api/evaluations` | `start_dispatch`, `start_evaluation` | signed in | record the current version |
| `GET /api/configuration/versions/{version}` | `get_configuration` | agent | new, replaces `get_instructions`: no scores |
| `GET /api/configuration/current` | `get_current_configuration` | agent | new: no scores |
| `GET /api/configuration/versions` | `list_versions` | dashboard | new: every version with its held-out scores |
| `GET /api/configuration/versions/{version}/diff` | `get_version_diff` | dashboard | new |
| `GET /api/recipes`, `GET /api/recipes/{version}/diff` | `list_recipes`, `get_recipe_diff` | dashboard | new |
| `GET /api/settings` | `get_settings` | dashboard | new: settings, models allowed, last changes |
| `PUT /api/settings` | `update_settings` | senior | new |
| `GET /api/rounds`, `GET /api/rounds/{round_id}` | `list_rounds`, `get_round` | dashboard | new: includes a waiting proposal and its diff |
| `POST /api/rounds` | `start_round` | senior | new: passed to the service |
| `POST /api/rounds/{round_id}/stop` | `stop_round` | senior | new |
| `POST /api/proposals/{proposal_id}/approve`, `.../reject` | `approve_proposal`, `reject_proposal` | senior | new: passed to the service; a rejection needs a reason |
| under `/api/runs/rounds` | `create_round`, `get_improver_view`, `record_proposal`, `record_proposal_decision`, `record_improver_call`, `check_evaluations`, `settle_round`, `finish_round` | agent's service | new |

The agent's service gains `start_round` and `decide_proposal`. Its own writes stay open until Week 3, as the brief says.

New tables: `configurations`, `recipes`, `settings`, `setting_changes`, `rounds` and `proposals`. New columns: `handlers.email`; `decisions.approval_limit`; `reason` and `reference` on the handlers' decisions; version, round and judge cost on runs; and grade, letter and the two checks on an evaluation's results.

## New dependencies

- `@supabase/supabase-js`, for the dashboard.
- `pyjwt[crypto]`, into the main dependencies. It's only in the `server` group today.

Both are named in the brief. `openrouter` is already there, and the chart and the dialog need nothing new.

## How I'll check the work

- **Tests** use a stub model, a stub judge and tokens signed with a key made in the test. They never reach a model, the judge or Supabase.
- **Browser checks in phases 1 to 5** run on a scratch SQLite file, with real Supabase sign-ins. A script in the scratchpad starts the servers without `DATABASE_URL`, so your Supabase data isn't touched while the tables change. No model is called: test data is played in through the API.
- **`npm run check` without `.env`** runs in a git worktree of the commit, as in earlier plans, because your rules say never to touch `.env`.

## Phases

### Phase 1: handlers sign in

`backend/auth.py`, the handlers' emails, the sign-in page, the signed-in handler in the header with a way to sign out, sign-off by the signed-in handler, and `can_approve_over_limit` set to `false` for Marcus Oyelaran and Priya Raman. The shared dashboard parts. The Auth stand-in for the end-to-end tests, written with `node:crypto`.

- [ ] Backend tests: a valid token finds its handler. These get 401: no token, an expired one, a wrong audience, a key that isn't the project's, an `HS256` or unsigned token, and an email that isn't a handler's.
- [ ] A test goes through every action a handler takes and finds each refused without a token. Later phases add their actions to its list.
- [ ] Tests: Marcus's sign-off over the limit gets 403 with a reason and records nothing; Dana's records HND-01 and the time; a `handler_id` sent in the body has no effect.
- [ ] `vitest`: a page shows the sign-in form without a session; a wrong password shows a message that says what to do; a 401 on an action returns to the sign-in page; Marcus sees why he can't sign off in place of the button.
- [ ] End to end: every spec signs in through the stand-in, which answers the browser's cross-origin checks, and the sign-off spec shows Dana's name on the claim.
- [ ] In the browser with real Supabase: Dana and Marcus each sign in, reload and stay signed in, and sign out. The built files contain neither `HANDLER_PASSWORD` nor its value.
- [ ] `npm run check` passes in a worktree without `.env`.

### Phase 2: the configuration in versions, and Settings

The tables and seeding for versions, recipes and settings; `data/improvement.json`, `data/models.json` and `backend/instructions/recipe.md` with the lab's first recipe; claim agents built from their run's version; the Configuration page in place of Instructions; the Settings page with the appearance.

- [ ] After seeding, version 1 has the text of `claim.md`, `openai/gpt-6-luna` and `low`, and recipe 1 matches the lab's `RECIPE`.
- [ ] Tests: a dispatch and an evaluation each record the current version; with a second version kept, the stub model receives that version's instructions and the run records its model; a run on an older version still uses that one.
- [ ] Tests: `get_configuration` returns exactly its four fields, and `test_the_agent_cant_read_the_scoreboard` still passes, extended to the new operations.
- [ ] A test of the diff: one line added and one removed come back as such, and a version based on version 1 is compared with version 1 when version 2 was rolled back.
- [ ] Tests: raising the limit from $1,000 to $2,000 leaves a $1,500 approval already recorded waiting, and the next $1,500 approval is paid without a sign-off.
- [ ] Tests: a change records the handler, the time, and the old and new values; Marcus gets 403; an accuracy floor of 1.2, a negative noise and 0 or 26 agents at once get 422.
- [ ] With `MODEL_NAME` set, a test finds it the only model allowed, at `default` and a price of 0.
- [ ] End to end: change the spending limit through the confirmation dialog and see it after a reload; switch the theme, reload, and it stays.
- [ ] In the browser: the Configuration and Settings pages in light and dark mode, and Settings as Marcus, read only with the reason.
- [ ] `npm run check` passes in a worktree without `.env`.

### Phase 3: the judge

`backend/judge.py`, the handlers' reasons and references seeded from `data/evals/`, grading as part of `finish_run`, the average grade on the Scoreboard, and each claim's grade and two checks on an evaluation's page.

- [ ] Tests: probabilities of 0.4 for C, 0.35 for B and 0.25 for A give the letter C with a score of 1.85, which rounding would call B.
- [ ] Tests: an undecided claim gets F and 0 and the judge isn't called; a claim whose call fails shows as not graded, and the average of 3, 1 and one not graded is 2.
- [ ] A test with 25 claims and a judge that never answers finishes within 20 seconds with every claim not graded. The deadline is shortened in the test and asserted as a constant.
- [ ] A test finds the judge called with `server_url` from the environment, a 10 second timeout and `retries=None`, and no database connection checked out during the calls.
- [ ] Tests: the judge's cost is recorded apart from the claim agent's; with `MODEL_NAME` set the judge isn't called; `get_claim` on a copy holds no reason, reference or grade.
- [ ] The judge's own check from the lab, once, live, for a fraction of a cent: the handler's reason on CLM-1001 gets a B or an A, and another claim's reason gets an F.
- [ ] End to end: an evaluation played through the API with the judge's stand-in shows its average grade, a letter, both checks and a claim not graded.
- [ ] `npm run check` passes in a worktree without `.env`.

### Phase 4: the improver

`backend/verdict.py`, the rounds and proposals in the backend, `agent/improver.py`, `agent/improver_api.py` and the service's part. No page yet: the tests drive rounds through the API.

- [ ] Tests of the rule, with measures worked out by hand: kept on accuracy alone; kept on cost, 0.0010 to 0.0008; rolled back on a missed floor, on time 25% and a little more worse, and on nothing beyond the noise; accuracy 0.7 to 0.8 isn't an improvement; no grade is rolled back.
- [ ] A test finds a version's scores leave out evaluations from the Scoreboard, `tiny` ones, stopped ones and ones not graded.
- [ ] A test searches the whole of `read_results` for every held-out claim id, reason and reference and finds none, and finds the held-out scores. It has the wrong claims and the five right ones with the lowest grades, each with the two checks.
- [ ] A full round on the stub: three first evaluations, a proposal that changes nothing while it waits, a rejection whose reason the improver receives, a second proposal approved, three evaluations, a verdict, and a recipe approved. The round's record has every field the brief lists.
- [ ] Tests: a proposal outside the models allowed returns to the improver with no pause and no proposal recorded; an approval during a dispatch gets 409 naming the dispatch, with nothing recorded, and works afterwards; an approval of an earlier proposal gets 409.
- [ ] Tests: evaluations that would go over the limit are refused and the version is rolled back; an evaluation cut short shows as stopped and starts no more claims; the estimate for a model with no runs uses the larger price ratio.
- [ ] Tests: a round stopped before its verdict leaves the current version; one stopped after keeps it; nothing is recorded for a stopped round; a second round is refused while one is open; settings changed during a round don't affect it.
- [ ] Tests: a new service on the same checkpointer resumes a waiting round, and marks a working one stopped.
- [ ] Tests: the cap on model calls holds across two approvals, a call's cost is counted once across a pause, and each row of the table of edges above has a test.
- [ ] A test finds the improver has only its four tools, and that no operation in its client changes a setting, the models allowed, the sets or the judge.
- [ ] With the Langfuse keys set, a test finds the improver's config has the round's session, and its evaluations' claims are tagged with the round and the run.
- [ ] `npm run check:python` passes in a worktree without `.env`.

### Phase 5: the Improvement page

Start and stop, where the round has got to, the proposal with its diff and the approve and reject forms, the rounds so far, the chart in SVG, and the recipe's versions, using the same diff view as the Configuration page.

- [ ] `vitest`: each stage shows in words, with the count for evaluations ("2 of 3"); a rejection needs a reason; each action asks for confirmation; a 409 shows what is running; Marcus sees the page with the reason he can't act.
- [ ] `vitest`: the chart shows each version tried with its held-out accuracy and grade, has a text alternative, and shows an empty state with none.
- [ ] End to end: the test plays a proposal in through the API, approves it on the page after the dialog, and the service's stand-in receives the proposal and Dana's id. A rejection sends its reason.
- [ ] In the browser: every stage played in through the API, in light and dark mode, with no movement on the page over three polls.
- [ ] `npm run check` passes in a worktree without `.env`.

### Phase 6: the look, the live runs and the documents

Bring the Queue, claim and Scoreboard pages up to the standard of the new ones, then the live runs, then the documents.

- [ ] Every page has the same header, spacing, tables and buttons at 1280 and 1440 pixels wide. The existing pages' tests pass without a change to what they check.
- [ ] With your go-ahead, one `npm run seed` on Supabase. The Supabase MCP server shows 25 claims, version 1, recipe 1 and no rounds.
- [ ] Signed in as Dana, two rounds from the Improvement page on the default model. I reject the first proposal with a reason, approve the next one, and approve the rest. Each stage shows as it happens, and afterwards the rounds show the scores before and after, the verdict and the cost.
- [ ] The Configuration page shows the versions and their diffs. Through Langfuse's API, each round's improver traces are in one session.
- [ ] I report how far version 1's two held-out runs differed on each measure, beside the noise and tolerance.
- [ ] A dispatch at N=25 on the current version. Marcus can't sign off a waiting payout or change a setting, on the page or through the API. Dana signs off the same payout and it is paid.
- [ ] Screenshots of every page in light and dark mode, reviewed once by a fresh subagent against `docs/BRAND.md` and point 8 of the brief, and what it finds is fixed.
- [ ] I report what the live checks spent, against the brief's $1.
- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/CODE_STANDARDS.md`, `docs/STATUS.md` and `data/README.md` describe the product as it now is.
- [ ] `npm run check` passes in a worktree without `.env`, and I report the results.

## Risks

- **$0.50 may not cover the first round.** It runs six evaluations, 150 claims, so it needs a claim to cost under about $0.0033. Your lab run cost $0.0003 to $0.0006 a claim, but the product's agent makes more model calls, and this repo has no figure for it on Luna yet. The swarm's live runs will give one. If it's too high, I'll tell you before the rounds rather than change the limit.
- **The live checks come to about 250 claims:** 150 in round 1, 75 in round 2 and 25 in the dispatch. Staying under $1 needs a claim to cost under about $0.004, before the improver and the judge.
- **25 claims is a small set.** One claim moves accuracy by 4 points. In your lab run version 2's two held-out runs scored 0.84 and 0.92, so a lucky version can still be kept. The brief accepts this, and the report on version 1's two runs will show how much it matters.
- **Reading needs no sign-in at the API.** The brief asks for a check on every action and leaves the agent's calls open until Week 3. Until then anyone who can reach port 8000 can read claims and the handlers' decisions, and the service's writes, including a recorded approval, are open too. That's fine on your machine and not on the internet.
- **The Decisions endpoint is in alpha** and may change. Only `backend/judge.py` would need to.
