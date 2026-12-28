# Plan: security changes before UnderCover goes on AWS

This plan builds what `docs/SECURE.md` asks for: an API key for the agent, a check for instructions hidden in a claim, an API document with only the agent's operations, and an app that runs on Lambda as well as on a laptop. Nothing here touches AWS.

SIDENOTE: For consistency with the course, please read `labs/week3day2_lab1.ipynb` and build the check in step 2 in the same style as the lab, and read `labs/week3day2_lab2.ipynb`, which deploys the app, without running it. Where the lab and this document differ, follow this document. Include this sidenote in your plan too.

There is one phase for each step of the brief, in its order, with a commit at the end of each. The live checks come last, after one reseed.

## For you to review

1. **I'd add `UNDERCOVER_API_KEY` to `.env`.** It isn't there yet. The brief asks for it, but your own rule is that I never touch `.env`, so approving this plan approves that one added line. I won't print the value.
2. **I'll ask you before the reseed in phase 5.** It drops the tables on Supabase, including the improver's rounds. `npm run seed` saves the results in `saved_tests/` first.
3. **Two operations are renamed.** The brief lists `read_section` and `calculate_payout`; ours are `get_section` and `work_out_payout`. The paths stay the same.
4. **`get_contents` stays out of the agent's API document.** The claim agent has it as a ninth tool today, but the brief names exactly eight operations. The agent keeps the tool for now. It will need another way to the contents when it moves to the Gateway.
5. **The claim agent still pauses for a sign-off.** Once the backend pays, the pause does little: a resume only closes the claim's thread. I'd keep it because the brief allows for it and it's a smaller change than removing it.
6. **FastAPI's `/docs`, `/redoc` and `/openapi.json` are turned off.** They would publish every route at the public address, and the brief gives paths outside `/api/` to the dashboard.

## What I checked

I ran these in a scratch folder, with no model calls and nothing sent to Supabase.

| Checked | Found | So |
| --- | --- | --- |
| FastAPI's own `app.frontend()` | An unknown `/api/` path gets `index.html` when the request accepts HTML, and a dashboard path gets a 404 when it doesn't | We serve the build with a small route of our own |
| The lab's `with_structured_output(Screening)` on an answer that isn't JSON | It raises before we see the call's usage, even with `include_raw=True` | We pass the schema as a dictionary and validate the answer ourselves, which keeps the usage |
| The same, on JSON cut short | LangChain returns `{}` with no error | Our validation has to catch it |
| The dashboard's build | No warnings, but its one script is 495 kB and Vite warns above 500 kB | The libraries go in a file of their own |
| `backend.main` with only the `server` group | It imports, with 27 packages | The group is complete today |
| The package, with Linux packages for Python 3.12 | 20.4 MB zipped | Well under 50 MB |
| The eight operations' OpenAPI document | Their responses use `anyOf`; their inputs don't | See phase 3: AWS lists `anyOf` as [not supported](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-schema-openapi.html) |

**Not known yet:** whether Supabase's transaction pooler on port 6543 accepts our `search_path` connection option. Supabase's docs don't say. Phase 4 tests it first.

## Phase 1: An API key for the agent

**Backend.** `backend/auth.py` gets two dependencies beside `SignedIn` and `Senior`:

- `agent_key` refuses with a 401 unless `X-API-Key` matches, using `secrets.compare_digest` on bytes. With no key set, it refuses everything.
- `key_or_handler` accepts the right key, or a signed-in handler.

They read the header from the request, so they add no parameter to the API. Routes name them in the decorator (`dependencies=[...]`), so they run before the request takes a turn on the database, and `backend/saved.py` can still call the route functions directly.

| Access | Operations |
| --- | --- |
| Open | `health` |
| Key only | `get_contents`, `search_documents`, `read_section`, `calculate_payout`, `start_claim`, `release_claim`, `record_steps`, `record_model_call`, `record_work`, `record_decision`, `pay_claim`, `create_run`, `list_run_claims`, `finish_run`, `stop_open_runs`, and everything under `/api/runs/rounds` and `/api/runs/proposals` |
| Key or handler | `get_claim`, `get_policy`, `get_claim_history`, `get_current_configuration`, `get_configuration` |
| Handler only | `list_claims`, `list_steps`, `list_handlers`, `get_me`, `get_latest_dispatch`, `list_evaluations`, `get_evaluation`, `list_versions`, `get_version_diff`, `list_recipes`, `get_recipe_diff`, `get_settings`, `list_rounds`, `get_round`, and every action, with `Senior` where it is today |

The two renames happen in this phase, so the table is right from the start.

**Agent.** `call` in `agent/api.py` reads the key as it sends each request, which covers the improver and a process that loads `.env` late. The service refuses to start without the key and names it. If the backend refuses the service's key, the service logs that, where today it would retry in silence.

**Dashboard.** `get` sends the handler's token, as `post` and `put` do.

**Tests.** The backend's test client carries the key, and tests of the dashboard's reads sign in. In `e2e/`, only the `request` fixture carries the key. The browser never does, so a page that forgets to sign in still fails.

`npm run dev` stops everything when one part exits, so without a key the agent's service takes the others down with it. `npm run dev:backend` and `npm run dev:dashboard` still work on their own.

- [x] `UNDERCOVER_API_KEY` is in `.env`, at least 32 characters, checked by its length only
- [x] A test lists every route with its access and fails if a route is missing from the list, so a new route can't be left open by accident
- [x] Tests: an agent route gives a 401 with no key and with a wrong key, and works with the right one
- [x] Tests: a shared read works with the key and with a sign-in, and gives a 401 with neither
- [x] Tests: every handler action gives a 401 with only the key
- [x] Tests: with no key set, the backend starts, a signed-in handler reads the queue, and an agent route gives a 401 even with an empty key
- [x] Tests: the agent sends a key set after its modules were imported, and the service won't start without one
- [x] `npm run check` is green, and `SPEC.md`, `TECH_STACK.md` and `STATUS.md` describe the key

## Phase 2: A check for instructions hidden in a claim

**The check.** A new module, `agent/check.py`, holds the lab's `SCREEN_INSTRUCTIONS` and `Screening`, word for word, and the model call. `docs/CODE_STANDARDS.md` lists the agent's seven parts, so it becomes eight.

The check reads the same text the `get_claim` tool gives the claim agent, from one shared function, so a field added later can't be missed. The lab also shows it the policy; the brief asks only for the claim, so I leave the policy out.

**The graph.** Two new nodes in `agent/harness.py`:

```
START → check → agent ⇄ tools → …
          └──→ refer → END
```

- `check` calls the model and records the call, its cost and a `check` step in one request.
- `refer` records the referral: payout 0, the check's reason, and "Security check" as the section. It's separate so that a network failure while recording doesn't pay for a second check.
- The result is saved in the graph's state, so carrying on from saved progress doesn't check again. A new attempt starts a new thread, so it does.
- An answer that can't be read is recorded with its cost and tried again, up to three attempts in all.
- A provider that is busy or times out is handled as it is for the claim agent: the claim stays in progress and the dispatcher waits and tries again. It never goes on to the claim agent unchecked.

**The model.** `check_setup()` sits beside `improver_setup()` in `backend/configuration.py`, the one place that reads `MODEL_NAME`. A new key-only operation, `get_check_setup` at `GET /api/configuration/check`, gives it to the agent. It isn't part of a version, so the improver can't change it.

**The dashboard.** A `check` step kind, labelled "Security check". The claim page stops polling after a reply, an error or a payment, so it has to count a `check` as a last step too, or a referred claim would poll forever.

**Seeding.** The claim, policy and customer from `data/security/` are added after the queue's own. Its decision isn't seeded. The queue becomes 26 claims.

One gap: if the provider cuts an answer off for length or content, the library raises an error without a normal reply. The claim fails safely, but that call's cost may not be recorded.

- [x] Tests: a flagged claim is referred with the check's reason, and the claim agent's model is never called
- [x] Tests: a claim that passes is worked as before, with the check as its first step
- [x] Tests: text that isn't JSON, JSON cut short, and a refusal each count as unreadable; three in a row fail the attempt, with three model calls recorded
- [x] Tests: an error or a timeout in the check never reaches the claim agent's model
- [x] Tests: a claim carried on after a restart or a sign-off isn't checked again, and a second attempt is
- [x] Tests: the check uses Luna at `none`, or `MODEL_NAME` with no effort set
- [x] Tests: CLM-1901 is in the queue and in neither evaluation set
- [x] Tests: the claim page shows the check's result, and stops polling on a referred claim
- [x] `npm run check` is green, and `SPEC.md`, `TECH_STACK.md`, `CODE_STANDARDS.md`, `STATUS.md` and `data/README.md` describe the check

## Phase 3: The agent's own API

**The document.** `GET /api/agent/openapi.json`, with the key or a sign-in, is built with FastAPI's `get_openapi` from the eight routes only. Two things are taken out, because AWS doesn't support them:

- **Security schemes.** The Gateway is given the key separately.
- **The detail of the responses.** They hold the `anyOf`s. A tool needs a name, a description and inputs, so each response becomes a plain JSON object or list.

I can't test the document against a real Gateway until you deploy.

**The payment.** `pay_claim` reads the approval limit first and refuses a larger amount with a 403 that names it, before it reads the claim. This adds one round trip to Supabase for each payment. The existing refusal for a claim that needs a sign-off stays: if the limit is raised after a decision, that payout still needs its sign-off.

**The sign-off.** `sign_off_claim` in the brief is our `sign_off`. It records the sign-off and the payment and marks the claim decided, in one transaction. The `payments` table allows one row for each claim, so a claim can't be paid twice. It still tells the agent's service, in the background, and a service it can't reach changes nothing.

**The agent.** In the graph, `sign_off` leads to the end rather than to `pay`. `continue_claim` now resumes a claim that is decided and signed off, and `payout` leaves the graph's state.

**The dashboard.** "The agent is paying it" and the half-second polling that went with it are removed, since the payment comes back with the sign-off.

- [x] Tests: the document has exactly the eight operations with their docstrings, and has no `servers`, key parameter, security scheme or `anyOf`; the payment's input is `amount`
- [x] Tests: the document needs the key or a sign-in
- [x] Tests: $1,000.01 is refused with a 403 naming the limit, with the same answer on a claim never approved and on one that doesn't exist; a changed limit in the settings is followed
- [x] Tests: a sign-off pays once and decides the claim, with the agent's service unreachable, and a second sign-off gets a 409
- [x] Tests: an agent resumed after a sign-off finishes and makes no payment call
- [x] Tests: an approval under the limit is still paid by the agent
- [x] End to end: Dana signs off a held payout and the page shows it paid; Marcus still can't
- [x] `npm run check` is green, and `SPEC.md`, `TECH_STACK.md` and `STATUS.md` say the sign-off pays

## Phase 4: Ready for Lambda

**First, the pooler.** Before building anything else here, I read the claims through port 6543 with the settings below. If it refuses `search_path`, SQLAlchemy's `schema_translate_map` names the schema in each query instead, with no extra round trip.

- **Connections.** With `AWS_LAMBDA_FUNCTION_NAME` set, the engine uses `NullPool` and `prepare_threshold=None`. Otherwise nothing changes.
- **No startup hook.** Today it loads the records (policies, handlers, documents) and sets up the turns on the database, and every request needs both. They will be made when first needed, and the hook will use the same code. A warm copy on Lambda keeps its records, so after a change to the data in `data/` and a reseed, deploy again.
- **The handler.** `handler = Mangum(app, lifespan="off")` at the end of `backend/main.py`.
- **The dashboard.** A small module, `backend/pages.py`, serves `dashboard/dist` when it exists: a file at its own path, a 404 in JSON for an unknown `/api/` path, and `index.html` for the rest. It never serves a file from outside the folder.
- **The build.** `npm run build` runs Vite through `node --env-file-if-exists=.env`, as `dev:dashboard` does with `--env-file`. `vite.config.ts` needs no `envDir`, so the tests still can't read `.env`. React and Supabase go in a file of their own, which keeps the build under Vite's size warning without raising the limit.
- **The server group.** A new `check:server` in `npm run check` imports the backend with `uv run --isolated --only-group server`, which leaves `.venv` alone.

No new dependencies: Mangum and the `server` group are already in `pyproject.toml`.

- [x] The claims are read through port 6543, with how `search_path` is set written down here: the pooler accepts it as the connection option we already use (`options=-c search_path=undercover`), and keeps it apart from connections without it, so the fallback isn't needed
- [x] Tests: the Lambda handler answers a Function URL event for `/api/health`, and with a stand-in build gives `index.html` for `/` and for a dashboard page
- [x] Tests: an asset is served at its path, an unknown `/api/` path gets a JSON 404 even when the request accepts HTML, and `..` can't leave the folder
- [x] Tests: with no startup hook run, a signed-in read, an agent write and a document search all work
- [x] Tests: with `AWS_LAMBDA_FUNCTION_NAME` set, each request opens its own connection with prepared statements off; without it, the pool is as today
- [x] `npm run build` prints no warnings, with `.env` and with only environment variables. Without `.env`, Node says it carried on without it
- [x] `check:server` passes in `npm run check`, and `.venv` is unchanged after it
- [x] The backend, `data/` and `dashboard/dist` copied to a temporary folder start there with only `DATABASE_URL`, `VITE_SUPABASE_URL` and `UNDERCOVER_API_KEY` set, serve a request, and write no files
- [x] The package, built with Linux packages for Python 3.12, is under 50 MB zipped, with its size in `STATUS.md`
- [x] `TECH_STACK.md` has the Deployment section the brief describes, and `PROCESS.md` and `STATUS.md` have the new commands

## Phase 5: The live checks

On Supabase with the default model, after one `npm run seed`, once you've agreed to it. With `npm run dev` running:

- [x] A `curl` to an agent route without the key gets a 401
- [x] `uv run -m agent CLM-1001` works the claim, with the check as its first step
- [x] A dispatch works the other 25. CLM-1901 is referred with the check's reason, shown on its page, and no other claim is flagged. I compare the rest with the handlers' decisions, since single runs vary
- [x] Dana signs off a held payout on the dashboard and it's paid once
- [x] An evaluation of the evaluation set's `tiny` five flags none of them

Then, with `npm run dev` stopped:

- [x] The backend, started with `AWS_LAMBDA_FUNCTION_NAME` set and `DATABASE_URL` on port 6543, serves the claims to a signed-in handler
- [x] After `npm run build`, the backend on its own with uvicorn serves the dashboard at `http://127.0.0.1:8000`, where Dana signs in and sees the claims, checked with the Playwright MCP server. The sign-in was in another browser, so the claims were checked from the backend's log instead
- [x] `npm run check` is green with `.env` moved out of the way, and `.env` is put back
- [x] `STATUS.md` records the results and what they spent

A claim has cost about $0.0012, and this works 31 claims with one small extra call each, so I expect well under $0.10.

For the two checks where Dana signs in, I'll need you to type her password in the browser.

## Risks

- **The Gateway may refuse something in the document** that AWS doesn't list. It would show when you create the target in Lab 2, and the fix would be in the one function that builds the document.
- **The check could flag an honest claim.** The security team saw none in 25, but with the policy included. The dispatch and the evaluation in phase 5 cover those same claims without it.
- **A free model may not support Structured Outputs.** With such a `MODEL_NAME`, every claim would fail its check and be left for a handler. That is safe, but the agent couldn't work the queue.
- **Every dashboard read now checks the sign-in.** The keys it checks against are kept for five minutes, so most reads cost nothing extra. If Supabase Auth is down when they're fetched again, pages keep what they show and say they can't refresh.
