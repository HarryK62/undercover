# Plan: the claims pilot

This plan builds what `docs/SPEC.md` asks for: a backend that holds the claims queue and enforces the rules, the UnderCover Agent that decides claims through the backend's API, and a dashboard where the handlers watch the queue, read each decision and sign off large payouts.

## Approach

The backend is the single source of truth and the only thing that enforces rules. The agent is a client of its API, like the dashboard. That keeps the $1,000 sign-off rule out of the model's hands: the agent can ask to pay any amount, and the backend refuses when the rule says no.

Main choices, and why:

- **SQLite through the standard library's `sqlite3`.** No ORM, so no new dependency in the main group. The database file is `undercover.db` at the repo root (already ignored by `*.db`), path overridable with `UNDERCOVER_DB` so tests and e2e get their own file. On startup the backend creates the tables and, if they are empty, seeds them from `data/`.
- **The seed reads a fixed list of files**: `claims.json`, `policies.json`, `customers.json`, `plans.json`, `handlers.json`, `company.json` and `policy_wording.md`. Nothing under `data/evals/` or `data/security/` is read, and a test asserts it. The claims manual is left out, as the spec says.
- **Each record is stored as its JSON** in a table keyed by its id, with separate columns only for what the backend queries or changes: a claim's status, its decision, its payment and its steps. This keeps the schema small and the API responses identical to the source data.
- **Claim states**: `waiting` (the seed's `open`), `in_progress`, `awaiting_signoff` and `decided`. A decline or a refer is `decided` at once. An approve is `decided` once paid; an approve over $1,000 is `awaiting_signoff` until a handler signs off, which releases the payment.
- **The agent's instructions live in the backend** (`backend/instructions.md`) and are served by the API, because the tech stack says the agent reaches its instructions only through the API, and the dashboard shows the same text read only.
- **Steps are recorded by the agent's run loop**, not by the model. `run()` streams the agent with `stream_mode="updates"` and posts each tool call, tool result and final reply to the backend. The model can't skip or fake a step, and the dashboard polls the steps while a claim is in progress.
- **The customer's history only.** The agent gets the customer's earlier claims, not their address, phone or date of birth, since it needs nothing else to decide.
- **The dashboard has three views** (queue, claim, instructions) with hash-based routing written in a few lines, so no router dependency is added.
- **No evaluation scoring in the pilot.** The spec says the handlers' decisions are for checking the agent, but scoring is the Week 2 Day 4 build, so the pilot only guarantees the agent can't see them. Say if you want a scoring script now.

## The API

Every operation has an `operation_id`, a one-line docstring and only required inputs. Amounts are US dollars as numbers with two decimals.

| Method and path | `operation_id` | Used by |
|---|---|---|
| `GET /api/health` | `health` | both |
| `GET /api/claims` | `list_claims` | dashboard, agent CLI |
| `GET /api/claims/{claim_id}` | `get_claim` | both |
| `GET /api/policies/{policy_id}` | `get_policy` | both |
| `GET /api/customers/{customer_id}/history` | `get_claim_history` | both |
| `GET /api/policy-wording` | `get_policy_wording` | agent |
| `GET /api/instructions` | `get_instructions` | both |
| `GET /api/handlers` | `list_handlers` | dashboard |
| `POST /api/claims/{claim_id}/start` | `start_claim` | agent run loop |
| `POST /api/claims/{claim_id}/steps` | `record_step` | agent run loop |
| `GET /api/claims/{claim_id}/steps` | `list_steps` | dashboard |
| `POST /api/claims/{claim_id}/decision` | `record_decision` | agent |
| `POST /api/claims/{claim_id}/payment` | `pay_claim` | agent |
| `POST /api/claims/{claim_id}/sign-off` | `sign_off` | dashboard |

`record_decision` takes `decision` (`approve`, `decline` or `refer`), `payout`, `reason` and `policy_section`. `pay_claim` takes `amount`, which must equal the approved payout; the backend refuses it with `409` when the claim isn't approved, the amount doesn't match, the claim is already paid, or the payout is over the company's `payout_approval_limit` and no handler has signed off. `sign_off` takes `handler_id` and pays the approved amount.

## Phases

### Phase 1: the database and the read API

Build `backend/db.py` (connection, schema, seed) and the read operations: `list_claims` (id, customer name, type, amount claimed, submitted date, status, and the decision and payout once there is one, in queue order), `get_claim` (the full claim with its decision and payment), `get_policy` (the policy with its plan's limits), `get_claim_history`, `get_policy_wording` and `list_handlers`. Unknown ids return `404`.

- [x] `uv run pytest backend` passes, with tests for every operation above, including a `404` for each kind of id.
- [x] A test seeds a fresh database and finds 25 claims, all `waiting`, in the order of `data/claims.json`.
- [x] A test proves the seed never opens a path under `data/evals/` or `data/security/`, and no claim id from `data/security/` is in the queue.
- [x] `get_claim_history` returns only earlier claims, with no address, phone, email or date of birth.
- [x] With `npm run dev:backend` running, `curl http://localhost:8000/api/claims` returns 25 claims and `curl http://localhost:8000/api/claims/CLM-1001` returns the Rome trip delay with its four documents.
- [x] `/openapi.json` shows an `operation_id` and a description (its docstring) for every route, and no optional parameters.
- [x] `npm run check:python` passes.

### Phase 2: decisions, payments, sign-off and steps

Add the write operations and the instructions: `start_claim`, `record_step`, `list_steps`, `record_decision`, `pay_claim`, `sign_off` and `get_instructions`, with `backend/instructions.md` holding the agent's instructions (how to work a claim, which tools to call in what order, how to work out the payout from section 10 of the wording, and that a decision is two or three sentences naming the section).

- [x] Tests walk each path through the states: decline and refer go straight to `decided`; an approve at or under $1,000 is `decided` after `pay_claim`; an approve over $1,000 is `awaiting_signoff`, `pay_claim` returns `409` and no payment is recorded, then `sign_off` pays it and the claim is `decided`.
- [x] Tests refuse: paying a claim that isn't approved, paying a different amount from the payout, paying twice, a payout above zero on a decline or refer, a decision on a claim that is already decided, and a sign-off by an unknown handler or on a claim not awaiting sign-off.
- [x] Steps come back from `list_steps` in the order they were recorded.
- [x] `curl -X POST .../api/claims/CLM-1001/payment` with an amount, before any decision, returns `409`.
- [x] `npm run check:python` passes with coverage at or above 80%.

### Phase 3: the UnderCover Agent

Replace the hello-world agent. Its tools are thin wrappers over the API: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision` and `pay_claim`. The model gets no tool for steps, sign-off or anything that would show it other claims. `run(claim_id, thread_id)` fetches the instructions, calls `start_claim`, streams the agent and posts each step, and returns the final reply. A backend refusal (such as the `409` on a large payout) goes back to the model as the tool's result, so it can explain rather than crash. `agent/__main__.py` gives `uv run -m agent` (every `waiting` claim in queue order) and `uv run -m agent CLM-1001` (one claim), printing each claim's id and outcome.

- [x] `uv run pytest agent` passes, using the stub model from the existing tests against a `TestClient` backend: one run that declines, one that approves and pays under the limit, and one that approves over the limit, tries to pay, gets the refusal and leaves the claim `awaiting_signoff`.
- [x] A test checks that the steps recorded for a run match the stub's tool calls and final reply.
- [x] A test checks the CLI works only `waiting` claims, in queue order.
- [x] With the backend running, `uv run -m agent CLM-1001` against the real model records a decision with a payout, a two or three sentence reason and a policy section, and the claim ends `decided` or `awaiting_signoff`. (This calls the model once; set `MODEL_NAME=openrouter/free` to run it free.) Run with the default model: approved for $420.00 and paid, decided.
- [x] `npm run check:python` passes.

### Phase 4: the dashboard, queue and claim views

Build the queue (a table of every claim with its status as a colored label, amount claimed, and decision and payout once decided), the claim view (story, items, documents, the policy and plan, the customer's history, then the decision, reason, policy section, payout and payment) and the instructions view (read only). Follow `docs/BRAND.md`: Instrument Sans, JetBrains Mono for ids and amounts, the brand colors with light and dark modes, rounded panels with no outlines, money as $1,250.00. Status colors: waiting Cerulean, in progress Coral, waiting for sign-off Marigold, decided Sea Green.

- [x] `vitest` tests cover the queue, the claim view with and without a decision, the instructions view, money formatting and the status labels, with `fetch` stubbed; coverage at or above 80%.
- [x] In the browser through the Playwright MCP server, with `npm run dev`: the queue shows 25 claims; clicking CLM-1001 opens its claim view; the browser's back button returns to the queue; the instructions view shows the text of `backend/instructions.md`. Screenshots in light and dark mode match the brand.
- [x] `npm run check:ts` passes.

### Phase 5: live progress and sign-off

While a claim is `in_progress`, the claim view polls `list_steps` and the claim every two seconds and shows each step as it lands (the tool called and a short form of its result, then the final reply); polling stops once the claim has left the queue and the agent's final reply is in, since the reply lands a moment after the decision. The queue polls too, so statuses change as the agent works. A claim `awaiting_signoff` shows a handler picker and a Sign off button that calls `sign_off`, then shows the payment.

- [x] `vitest` tests cover the steps list, polling stopping when the claim is decided, and the sign-off flow, including the error shown when the backend refuses.
- [x] Playwright tests in `e2e/` run against their own fresh database (set by `UNDERCOVER_DB` in `playwright.config.ts`, on ports 8001 and 5174) and cover: the queue loads; a claim opens; a claim put into `awaiting_signoff` through the API is signed off in the dashboard and shows as paid and `decided`. No e2e test calls a model.
- [x] In the browser through the Playwright MCP server: with the dashboard open on a waiting claim, `uv run -m agent <that claim>` makes the steps appear one by one and the status change without a reload. Checked on CLM-1003: approved for $3,750.00, payment refused, waiting for sign-off.
- [x] `npm run check:ts` and `npm run e2e` pass.

### Phase 6: the whole queue, and handover

Run the agent over the queue, fix whatever that turns up in the product (not by tuning against the handlers' answers, which stay unopened), and bring `docs/STATUS.md` up to date with what's built, the commands (`npm run dev`, `uv run -m agent`, `uv run -m agent CLM-1001`, `npm run check`) and how to start from a fresh database.

- [x] On a fresh database, `uv run -m agent` works all 25 claims and none is left `waiting` or `in_progress`. (This is 25 model calls; use `MODEL_NAME=openrouter/free` to run it free, or skip it if you'd rather not spend.) Run with the default model: 14 approved, 5 declined, 6 referred; 22 decided and 3 waiting for sign-off.
- [x] Every claim over $1,000 that the agent approved is `awaiting_signoff` with no payment recorded.
- [x] In the browser through the Playwright MCP server, the queue shows the outcomes and a few claim views show their reasons, sections and steps.
- [x] `docs/STATUS.md` is updated, and `npm run check` passes in full.

## Left for later

Not in the pilot, as the spec or the course schedule says: the claims manual, sign-in, real payments, messages to customers, scoring the agent against `data/evals/`, and any harness work beyond the tools above.
