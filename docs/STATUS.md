# Status

The claims pilot is built, from `docs/PLAN.md`, the agent's harness, from `docs/PLAN_HARNESS.md`, durable state, from `docs/PLAN_DURABLE.md`, and fewer round trips to Supabase between a sign-off and its payment, from `docs/PLAN_ROUND_TRIPS.md`. Every phase of each is done. Loading a claim's checkpoint once per resume, from `docs/PLAN_STATE_LOAD.md`, is done too. The swarm, from `docs/PLAN_SWARM.md`, is done. The database speedup, from `docs/PLAN_DB_SPEED.md`, is done. The improver, from `docs/PLAN_IMPROVE.md`, is done, with its live rounds below. The security changes before UnderCover goes on AWS, from `docs/PLAN_SECURE.md`, are done, with their live checks below: phase 1, the agent's API key, phase 2, the check for instructions hidden in a claim, phase 3, the agent's own API document and a sign-off that pays, and phase 4, an app that runs on Lambda. The context layer, memory and the Gateway for the claim agent, from `docs/PLAN_CONTEXT.md`, are being built: phase 1, tools from the Gateway, phase 2, the context layer, phase 3, a complete decision record, phase 4, memory of each customer, and phase 5, every step on the claim page, are done.

The Copilot for our handlers, from `docs/PLAN_COPILOT.md`, is built. Its live checks as Dana and as Marcus are done. The deployed product is left: its memory, its lookups through the Gateway and AgentCore Runtime haven't been tried.

## What's built

- `backend/`: FastAPI with SQLAlchemy Core, on Supabase's Postgres when `DATABASE_URL` is in its environment (in the `undercover` schema, with at most 4 connections) and otherwise on SQLite. A claim is read in one query, with its decision, payment, sign-off and the approval limit; operations that only read run in autocommit, without a transaction, as does `record_model_call`; a connection is pinged only after 30 seconds idle; `start_claim`, `record_decision`, `sign_off` and `pay_claim` reply from what they wrote rather than reading the claim again. On Supabase each query, `BEGIN` and `COMMIT` is a round trip of 250 to 560 ms. What never changes while the backend runs (the documents, plans, policies, customers and handlers) is loaded at startup, or on Lambda at the first request, and kept in memory, by `backend/records.py`, so restart the backend after changing any of it. Requests wait for a turn on the database before they take a thread, so a busy dispatch can't block the backend. `npm run dev` passes `.env`; the tests never do. On startup it creates the tables (on SQLite, `undercover.db` at the repo root or the file in `UNDERCOVER_DB`) and seeds them from a fixed list of files in `data/` if they are empty, including the policy wording and the claims manual. From `data/evals/` it loads the held-out claims and the handlers' decisions into tables of their own, which no operation on a claim reads. The security team's claim, CLM-1901, with its policy and customer from `data/security/`, comes last in the queue, which makes it 26 claims. Its handler's decision isn't loaded, so it is in neither evaluation set.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history` (earlier claims only, no contact details), `list_handlers`, `list_steps`, `list_run_claims`, `get_latest_dispatch` (its claims, cost and summary, built from our records in one query).
  - `calculate_payout` applies UnderCover's payout rules (`backend/payout.py`, from `labs/week2day1_payout.py`) to the lines of an approved claim, on the claim's own policy, with the approval limit from the settings. It keeps the latest calculation on the claim, and a new attempt clears it.
  - `record_decision` refuses a record that falls short of claims manual section 14, with a 422 that says what it needs, and an approval whose payout isn't its calculation's. A record holds the calculation, who made it ("UnderCover Agent, version 1" or "Security check") and the manual's version. In the tests, `backend/tests/decisions.py`, `e2e/decide.ts` and the agent's `StubModel` put a matching calculation on file before an approval.
  - Write operations: `start_claim` (counts an attempt and gives it a thread id, on a waiting claim only), `take_claim`, `claim_heard`, `release_claim`, `record_steps`, `record_model_call`, `record_work`, `record_decision`, `pay_claim`, `hold_claim`, `sign_off`, `send_back_claim`, `create_run` (one of a round's evaluations), `run_heard`, `finish_run`. A claim worked in a run is only started or taken while the run is going, which costs one more query.
  - `backend/starting.py` starts the agent's work, one piece at a time: a dispatch with N claim agents at once, 1 to 25, an evaluation of one of the two labelled sets, whole or its five `tiny` claims, a round of the improver, or what follows a handler's review of a proposal. In a short transaction it updates the one row of `start_lock`, stops work gone quiet, refuses with a 409 that names what is going, and creates the run or the round or records the review. Then, with no connection held, it asks the agent.
  - If the agent didn't take the work, the handler gets a 409 with the agent's reason or a 503, and the start is undone: the run or the round is stopped with the reason, or the review is cleared and the version or recipe it saved is deleted. When we can't know, after a timeout or an answer cut off, the handler gets a 504 that says to reload the page, and the start stands.
  - The agent speaks of its work every minute (`run_heard`, `round_heard`), and a round's word covers its evaluation. After five minutes without it the next start marks the work "The agent stopped answering." Until someone starts something, quiet work still shows as running. If the agent comes back, every request for that run or round gets a 410, so it starts no more claims.
  - `backend/agent_service.py` is the way to the agent, by HTTP with the key, or with `boto3` when `UNDERCOVER_AGENT_RUNTIME` is set, in a new session for each request. That route has only been tested with stand-ins.
  - An evaluation works copies of the claims, with ids such as `EV3-CLM-1001`. The queue and dispatches leave copies out, nobody can sign one off, and one held for a sign-off counts as finished. `list_evaluations` and `get_evaluation` score them against the handlers' decisions with the lab's measures, in `backend/scoring.py`. A claim the agent didn't decide counts as a referral.
  - Handlers sign in with Supabase Auth. `backend/auth.py` checks the access token on every request from the dashboard against the project's public keys, and finds the handler by the token's email. `get_me` says who is signed in. Only Dana Whitfield can sign off a payout over the limit.
  - The agent's side sends `UNDERCOVER_API_KEY` as `X-API-Key` with every request. The operations only it calls need the key, five reads that the dashboard shares take the key or a sign-in, and only `health` is open. The key never stands in for a handler. With no key set the backend starts and refuses every request that needs it, and the agent won't get ready. `ACCESS` in `backend/tests/test_auth.py` lists who may use each operation, and a new one has to be added there.
  - The claim agent's instructions, model and reasoning effort are kept in versions, in `backend/configuration.py`, with the operations in `backend/routes.py`: `get_current_configuration`, `get_configuration`, `list_versions`, `get_version_diff`, `list_recipes` and `get_recipe_diff`. `get_check_setup` gives the agent the security check's model, which is no part of a version. The current version is the latest one kept. Version 1 and the improver's first recipe are seeded from `backend/instructions/`. Each run records its version, and the models allowed are in `data/models.json`. `MODEL_NAME` replaces them all with one free model.
  - `get_settings` and `update_settings`, in `backend/settings.py`: the approval limit, the floors, noise and tolerances a new version is judged by, the spending limit and the number of claim agents in a round. They start from `data/improvement.json` and `data/company.json`. Only a senior handler can change one, and each change is recorded. A decision keeps the approval limit it was made under.
  - An evaluation's scores also give the model's own time per claim, which the distance to the database doesn't change.
  - `backend/pages.py` serves the dashboard's build from `dashboard/dist` when it exists: each file at its path, and `index.html` for any other path outside `/api/`. Without it the backend is the API alone.
  - `handler` in `backend/main.py` runs the app on AWS Lambda, without its startup hook. With `AWS_LAMBDA_FUNCTION_NAME` set, each request opens its own connection, with prepared statements off. Its Linux packages for Python 3.12 are 38 MB zipped and 103 MB unzipped, under Lambda's limits of 50 and 250; before `boto3` joined them, the whole package was 20.2 MB and 73 MB. Nothing has been deployed yet. A sign-off there pays the claim, but a dispatch, an evaluation and a round can't start, until `UNDERCOVER_AGENT_RUNTIME` or `UNDERCOVER_AGENT` names an agent it can reach.
  - FastAPI's own `/docs`, `/redoc` and `/openapi.json` are off.
  - `backend/judge.py` holds the only call to the judge, Jev, through OpenRouter's Decisions endpoint. `finish_run` grades a finished evaluation's claims in parallel against the handlers' reasons, within 12 seconds and without holding a connection, then saves the grades and the judge's cost. A claim the agent didn't decide is an F without asking; one the judge couldn't grade shows as not graded and stays out of the average. With `MODEL_NAME` set, the judge is off. `OPENROUTER_ORIGIN` points it elsewhere, for the e2e tests.
  - Claim states: `waiting`, `in_progress`, `awaiting_signoff`, `sent_back`, `decided`, `needs_handler`. A decline or referral is decided at once, an approval once it is paid. A claim says whether it needs a sign-off, and shows the sign-off once there is one.
  - `pay_claim` refuses any amount over the approval limit in the settings, $1,000 to start with, with a 403 that names the limit, before it reads the claim. So an approval made before the limit was lowered can't be paid by the agent either: its attempts fail and it is left for a handler. One held under a lower limit than today's still needs its sign-off, a 409. Recording the same decision again, or paying the same amount again, changes nothing; a different decision or amount is refused.
  - `sign_off` marks the claim decided, records the handler and the time and pays it, in one transaction, and only while the claim still has the status it was read with, so of two at the same moment one goes through. It gives its connection back and then asks the agent to resume the claim, which ends its paused work. Whatever happens to that call, the claim is paid, and a failure is logged.
  - `send_back_claim` lets a handler who could sign a waiting claim off send it back instead, with a note of up to 1,000 characters. In one transaction it keeps the decision with its note in `sent_back`, clears it and its calculation, and adds a step. Then it asks the agent to resume the claim. A claim left for a handler can't be sent back.
  - `take_claim` moves a claim sent back to in progress, for the first caller only: the resume, or a dispatch if the resume never reached the agent. While a resume works a claim it calls `claim_heard` every minute, and a dispatch leaves the claim alone until it has been quiet for five minutes.
  - `hold_claim` moves an approved, unpaid claim in progress to waiting for a sign-off, for a payment the Gateway refused. Such a claim says it doesn't need a sign-off for its amount, so any handler can sign it off, and its page says that the Gateway refused.
  - `get_agent_document`, at `GET /api/agent/openapi.json`, gives the API document of the claim agent's six operations, for an AgentCore Gateway (`backend/agent_document.py`). It needs the key or a sign-in.
  - `amend_claim`, with `check_amendment` before it, lets a handler who may approve over the limit lower lines of a claim's calculation or leave them out, with a reason. `amend` in `backend/payout.py` works out the payout again: the lines already keep to their limits, the deductions come off as before and the maximum holds. It works on an approval waiting for a handler, and on a referral with a calculation, from its own attempt or from the decision last sent back. In one transaction it keeps the agent's decision in `amendments`, puts the handler's in its place, and records the sign-off and the payment. The payout sent must be the one they confirmed. A referral amended this way stays in the claim agent's memory of the customer as a referral. The claim page has a form for it, and the Copilot's `amend_payout` uses the same card as a sign-off.
  - `settle_claim`, with `check_settlement` before it, records a handler's own decision on a claim the agent referred: a decline, or an approval of what they cover, which `calculate` in `backend/payout.py` works out as it does for the agent. It covers no more than was claimed, and a payout over the limit takes a handler who may approve over it. It is saved as an amendment is, with the agent's referral kept in `amendments`, where a referral without a calculation has a JSON null for one. The claim page has forms for both, and the Copilot has `approve_claim` and `decline_claim`, confirmed on a card. A claim the security check flagged keeps its story and documents from the Copilot after a handler decides it.
  - A failed attempt is released: the claim goes back to `waiting`, or to `needs_handler` after its second failure. A claim left in progress by a run that was stopped stays in progress, for the next dispatch to carry on with.
- The Copilot's side of the app: `backend/copilot.py` keeps the handlers' conversations, with their turns and steps, and `backend/copilot_routes.py` has their operations, each for the signed-in handler's own conversations only. One turn at a time: a second message gets a 409 while the Copilot works or waits for a confirmation. A turn that has worked for over 20 minutes reads as stopped, and its Copilot then gets a 410. `find_customers`, `get_customer` (`backend/customers.py`, without contact details) and `get_payouts_over_limit` are its new reads, a handler can now read `get_run`, and `start_dispatch` and `start_evaluation` answer with the run they started.
- `backend/instructions/claim.md`: the claim agent's instructions, written from the policy wording and the claims manual, as version 1 of the configuration. The claim agent works out payouts with `calculate_payout` and never pays a claim itself.
- `backend/rounds.py` and `backend/round_routes.py`: the improver's rounds, their proposals, what they may spend, and what the improver may read, which for the held-out set is the scores only. `backend/verdict.py` is our rule, which keeps a version or rolls it back. A version's scores are the averages of the whole-set evaluations its rounds ran.
- `agent/`: the UnderCover Agent on OpenRouter, as a claim agent, a security check, a dispatcher and an improver, in fourteen modules. Each run's claim agents are built from the version it recorded, GPT-6 Luna with low reasoning effort in version 1. Each model call's tokens, cost and time, and each stretch of work on a claim, are recorded with the backend.
  - `agent/api.py` is the only module that calls the backend: one function per operation, with the base URL and each path written once. It reads the key as it sends each request. A refused request raises `Refused`.
  - `agent/direct.py` and `agent/gateway.py` are the two routes for the claim agent's tools and its payment. The Gateway's is used when `UNDERCOVER_GATEWAY_URL` is set, and `agent/mcp_client.py` makes its calls. A tool the Gateway refuses is recorded on the claim, and the model sees the refusal. The AWS credentials that sign its calls are fetched once in a process, with up to 5 tries. They used to be fetched for each call, which on Runtime is a request that sometimes fails: on 31 December 2026, in the first dispatch there, that left 25 of the 26 claims for a handler, with "The Gateway needs the AWS CLI's credentials and region". With the fix, the same dispatch on Runtime at N=25 worked all 26 claims in 49 s for $0.0375, with no errors: 23 decided and three waiting for a sign-off, and 22 of the 25 labelled claims matched the handlers' decision and payout.
  - `agent/tools.py` holds every tool. The claim agent's tools read their claim, its policy and its customer from LangChain's `ToolRuntime` context (`ClaimContext`), so a claim agent can only touch its own claim: `get_claim`, `get_policy`, `get_claim_history`, `calculate_payout`, `record_decision`, and the context layer's seven. It has no tool that starts a run.
  - `agent/memory.py` is the memory of each customer, in AgentCore Memory, on when `UNDERCOVER_MEMORY_ID` is set. Once a claim's work is done, after its payment or its sign-off, the claim and its decision are saved, without the story or the documents, and `search_memory` searches the claim's own customer. An evaluation, and a claim the check refers, have none of it. If AgentCore can't be reached, the claim is still decided and paid. Saving has been run on the real AgentCore Memory; the agent hasn't yet searched it in a real run.
  - `agent/check.py` holds the security check, from the Week 3 Day 2 lab: its instructions, the two fields it answers with, and how its answer is read. It runs on GPT-6 Luna with no reasoning, or on `MODEL_NAME`.
  - `agent/harness.py` builds the claim agent as a LangGraph graph. It starts with a `check` node, which has the security check read the claim as the claim agent would, and records the result as a `check` step with what the call cost. A claim it flags goes to `refer`, which records a referral with the check's reason under "Security check", and the claim agent's model never sees it. An answer that can't be read is tried three times in all, then the attempt fails. If the provider cuts an answer off for length or content, the library raises before we see its cost, so that call's cost isn't recorded. Work carried on from saved progress isn't checked again; a new attempt is. Then come the `agent` and `tools` nodes until a decision is recorded, then `pay` for an approval, or `sign_off`, which pauses the graph until a handler signs off. An evaluation's copy ends there without a pause. `remember` comes last, when there is a memory. The graph records every tool call, a preview of every result, each lookup (as a `lookup` step, with the files it came from), each search of memory and save to it, each refusal, the reply and the payment on the claim. Model calls and backend calls that fail on the network are retried with backoff, a backend refusal goes back to the model to read, and the claim agent stops after 30 model calls. `work_claim` turns any other failure, or finishing without a decision, into an `error` step and releases the claim. A rate limit or a timeout passes through it with the claim still in progress.
  - `agent/dispatcher.py` is a LangGraph graph with no model, as in the Week 2 Day 4 lab. It lists the run's claims, in progress and waiting, oldest submitted first, and sends each to a claim agent, with up to N at once. A claim that finds the provider busy waits 5, 10 and 20 seconds and carries on as the same attempt, and is left in progress if it is still busy. A claim that fails goes back to the queue and is tried once more in the same dispatch. No error stops the others.
  - The claim agent saves a checkpoint after every step, on Supabase when `DATABASE_URL` is set and in memory otherwise. Each claim run has a `PostgresSaver` of its own, on one pool of at most 4 connections. Carrying on with a claim loads its checkpoint once: the start is chosen from the claim, not from the saved state.
  - `agent/improver.py` is the improver, a LangChain `create_agent` on GPT-6 Luna at medium reasoning effort, built as in the Week 2 Day 5 lab. It follows the round's recipe with four tools: `read_results`, `propose_change`, `run_evaluation` and `propose_recipe`. The two propose tools pause it until a handler decides, and its progress is saved as the claim agent's is, so a waiting round survives a restart. It makes at most 20 model calls a round, and none once the round has spent its limit. A proposal that isn't allowed goes back to it without reaching a handler.
  - `agent/improver_api.py` is its client for the backend, kept apart from the claim agent's. When a round has been stopped or has spent its limit the backend answers 410, which raises `Stopped`: nothing is tried again, and the evaluation in hand ends as stopped.
  - `agent/entrypoint.py` is the agent's AgentCore app, on port 8080, and `runtime/main.py`, our platform team's, is what AgentCore Runtime starts. The backend posts it payloads that name an operation. It checks the key off Runtime, gets ready on its first request, and answers that it has taken the work, or why it can't. Its health check gets it ready like any other request. The first one took 6.1 s on the laptop on 30 December, as it opens the checkpointer's pool on Supabase and checks its tables. The first one after a reseed took 17.1 s, as it also makes those tables again. The backend waits 20 seconds, as it does on Runtime, so on a slower connection a handler could still be told to reload the page though the work has started. If the agent is stuck, a start, a sign-off or a claim sent back waits that long too.
  - `agent/work.py` does the work in the background. It gets a run, or a round with a handler's review, from the backend by its id, and refuses one that has ended. When its work fails it stops only that run or round, with the reason. A sign-off has already paid its claim, so its resume only ends the claim's graph. A claim sent back is decided again, with the note as a message whose wording is in `agent/harness.py`, and a new attempt's first message carries every note. A resume of a claim whose graph isn't paused is refused. A claim is never worked twice at once: a dispatch skips a claim being resumed, and a resume waits for a claim still being worked. It builds a graph for each version, once for dispatches and once for evaluations, on one shared pool of connections.
  - `agent/identity.py` fetches the agent's credentials from AgentCore Identity on Runtime. It has only been tested with stand-ins.
  - Each claim's work is traced in Langfuse when its keys are in `.env`, in a session named after the claim's thread, such as `CLM-1008-1-386912`, so the work before and after a sign-off or a restart is in one session.
- The Copilot, an agent for our handlers, in the `agent` package beside the claim agent:
  - `agent/copilot_api.py` is its client for our app. Each request carries the handler's sign-in and never the agent's key.
  - `agent/copilot_context.py` gives it the context layer's seven lookups with `MultiServerMCPClient`, through the Gateway when its address is set. It leaves out the Gateway's app tools, which act as the agent.
  - `agent/copilot_tools.py` has its other tools, the wait for a run, the check of the three success criteria, and the card our app keeps for each call. A read is tried again when our app can't be reached, an action never.
  - `agent/copilot.py` is its graph, by hand: a `model` node, a `tools` node and the loop between them, at most 25 model calls a turn. For a sign-off, `prepare_sign_off` has our app check that the handler may sign the claim off and say what it would pay (`check_sign_off`), `confirm` holds only the `interrupt()`, and `sign_off` pays, unless the claim has changed since the handler saw the card. A new message first closes any tool call a failed or stopped turn left open.
- `context/`: the context layer, an MCP server over data governance's seven files, with `uv run -m context` on port 8006 and `context.server.handler` for Lambda. Its seven tools are in `docs/TECH_STACK.md`. It hasn't been deployed.
- `dashboard/`: React, Vite and TypeScript, with hash routes for the queue (`#/`), a claim (`#/claims/CLM-1001`), the Scoreboard (`#/scoreboard`), an evaluation (`#/evaluations/3`), the Improvement page (`#/improvement`), one of its rounds (`#/improvement/1`) or recipes (`#/improvement/recipes/2`), the configuration (`#/configuration`), one of its versions with what it changed (`#/configuration/2`) and the settings (`#/settings`), where each browser also chooses light, dark or the computer's mode. The queue page starts a dispatch with N claim agents, shows the backend's refusal if something is already going, and shows the latest one above the queue, with where each claim stands, its cost and time, the summary, and why it stopped if it did, and polls every 3 seconds. The Scoreboard and an evaluation's page say why one stopped too. A claim view shows the whole decision record with its calculation, the context used by file, and every step, starting with the security check's, with refusals set apart. It polls every 2 seconds, until the claim has left the queue, the agent's work has come to an end and 30 seconds have passed since its last step, as a save to memory comes after the reply. A claim waiting for sign-off, or left for a handler with an unpaid approval, has a Sign off button; after a sign-off the page shows who signed off and when, and then the payment. The Improvement page starts and stops a round, says where it has got to, and shows a waiting proposal with its diff for a senior handler to approve or reject. It charts each version's held-out accuracy and grade, lists the rounds and the recipe's versions, and polls every 3 seconds. A page that can't refresh keeps what it shows and says so. Fonts and colors follow `docs/BRAND.md`, in light and dark mode.
  - `agent/copilot_entrypoint.py` is its AgentCore app, on port 8081, and `agent/copilot_work.py` works each turn on a thread of its own, as a task of that app. It first asks our app who is signed in and for the turn, and goes no further if either is refused. It fetches only `OPENROUTER_API_KEY` and `DATABASE_URL`, and its pool holds 2 connections. `agent/requests.py` has what the two apps share.
  - `backend/copilot_service.py` sends it each message and each answer with the handler's sign-in, at `UNDERCOVER_COPILOT` or on the runtime in `UNDERCOVER_COPILOT_RUNTIME`, with the conversation's id as the session's. A conflict from Runtime is tried again for about 5 seconds, for both agents. A turn it didn't take fails with the reason.
  - `agent/memory.py` also keeps the handlers' memory, when `UNDERCOVER_COPILOT_MEMORY_ID` is set. A `recall` node searches the signed-in handler's notes as a turn starts, on a card, and a `remember` node saves the message and the answer once it's answered. If memory can't be reached, the turn goes on. It hasn't been tried on AWS yet.
  - `runtime/copilot.py` is what AgentCore Runtime starts for it, as the `copilot` runtime in `agentcore/agentcore.json`, with `runtime/copilot_policy.json` as its permissions. It hasn't been deployed yet.
- The Copilot's sidebar, on every page of the dashboard:
  - `Copilot.tsx` is the sidebar, open until the handler closes it to a tab, over the page below 900 pixels. `useConversation.ts` reads the conversation a second after each answer while a turn works, sends messages and answers, and has the page behind refresh once a step has changed something. `remember.ts` keeps in the browser whether it's open and each handler's conversation.
  - `CopilotTurn.tsx`, `StepCard.tsx` and `MessageBox.tsx` show a turn, its cards and its confirmation, and the box. `Answer.tsx` formats an answer with `react-markdown` and `remark-gfm`: HTML shows as text, claim ids link to their pages, other links show as text and no picture is loaded.
  - `renewSignIn` in `auth.ts` renews a sign-in with under 20 minutes left before anything is sent.
- `e2e/`: Playwright tests of the Copilot's sidebar, the queue, opening a claim, a handler's sign-off paying a claim, a handler sending one back, the current version, changing a setting, rejecting and approving an improver's proposal, the appearance, a dispatch that stops with its reason while an evaluation is refused, a dispatch followed to its summary, an evaluation on the Scoreboard and opened to its claims, and a claim with a lookup, a refusal and a complete decision. They start their own backend on port 8001, on a fresh SQLite database in the system temp folder, their own dashboard on port 5174, and a stand-in for the agent on port 8003 (`e2e/agent-stand-in.ts`) that records what the backend sends it and does no work, so each test plays the agent's part and ends what it started, and others for Supabase Auth on port 8004 the judge on port 8005 and the Copilot on port 8007 (`e2e/copilot-stand-in.ts`), which plays scripted turns through our app with the handler's sign-in, so a running `npm run dev` is never touched. The files run one at a time, as the app allows one piece of work at a time. No e2e test calls a model.

## Commands

- `uv sync` and `npm install`: install everything.
- `npm run dev`: start the backend on port 8000, the agent on port 8080 and the Copilot on port 8081, all with reload, the context layer on port 8006 and the dashboard on http://localhost:5173. Needs `.env`, with `UNDERCOVER_API_KEY` in it.
- `npm run seed`: start the database again from the seed data, on Supabase if `DATABASE_URL` is in `.env`. This also clears the agent's checkpoints. It refuses while `npm run dev` is running, shows what the database holds, and asks you to type `reset`, as it keeps nothing. `npm run seed -- --yes` doesn't ask. It also resets a database whose tables are from an earlier version of the code. The files in `saved_tests/`, which Git ignores, are results from when it saved them. Handlers' sign-ins and Langfuse's traces are left as they are.
- `uv run -m agent CLM-1001`: work the claims named, outside any dispatch. Needs the backend running and `OPENROUTER_API_KEY` in `.env`; set `MODEL_NAME=openrouter/free` to run free.
- `npm run build`: build the dashboard into `dashboard/dist`, with the Supabase address and publishable key from `.env`, or from the environment if there is no `.env`, which it says. The backend serves it from then on, at http://127.0.0.1:8000. `npm run dev` ignores it on port 5173.
- `uv run --env-file .env -m uvicorn backend.main:app`: run the backend on its own, with the built dashboard.
- `npm run check`: every check, with `npm run check:server`, `npm run check:context` and `npm run check:runtime`, which import the backend, the context layer and the agent with only the `server`, the `context` or the `runtime` group's packages, each in an environment of its own.
- `uv run -m context`: serve the context layer on its own, at http://127.0.0.1:8006/mcp.

On Windows, stopping `npm run dev` can leave the backend's worker process running; check that nothing is still listening on ports 8000, 8080 and 8081.

## Amending a payout

Built on 31 December 2026, after the handover on AWS: Dana sent CLM-1011 back to have the shoes left out, the agent found the wording covers them and referred the claim, and nobody could then do anything with it. On AWS the same day, Dana amended CLM-1011 on its page and it paid $920.00, with the referral kept on record. After a reseed, Dana amended it to $920.00 again through the Copilot's `amend_payout`, with the real model.

After `deploy_app` in Lab 1, run the Part 5 cell that sets `UNDERCOVER_AGENT_RUNTIME` and `UNDERCOVER_COPILOT_RUNTIME` again. `deploy_app` clears both, and until then the app can't reach the claim agent or the Copilot.

## Deciding a referred claim

Built on 31 December 2026: Dana told the Copilot to decline CLM-1010, which the agent had referred, and no handler had a way to. On AWS the same day, Dana declined CLM-1010 through the Copilot, which looked section 9 of the wording up, asked them to confirm and recorded it, with the referral kept. It wrote a fuller reason than Dana gave, which the card showed before they confirmed. Dana then approved two more referrals: CLM-1019 through the Copilot, for $210.00, and CLM-1017 on its page, for $290.00.

## The Copilot's live checks

On 31 December 2026, after one reseed, on Supabase with GPT-6 Luna, on the direct route with memory off, signed in as Dana in one conversation:

| Asked | Tools | Time | Copilot's cost |
| --- | --- | --- | --- |
| Work the queue with 10 agents and tell me what needs me | `start_dispatch`, `wait_for_run` | 4 min 20 s | $0.0004 |
| Why does CLM-1008 need me? | `get_claim` | 18.0 s | $0.0002 |
| Send it back with a note | `send_back_claim` | 22.6 s | $0.0003 |
| Sign off on another one | `list_claims`, `sign_off` | 43.3 s | $0.0005 |
| Are we meeting the success criteria we agreed? | `check_success_criteria` | 3 min 46 s | $0.0002 |

- **The dispatch:** 26 claims, 17 approved, 5 declined and 4 referred, with 3 held for sign-off. CLM-1008 was sent back, decided again and is held again. CLM-1011 was paid $1,150.00 with Dana's sign-off, from a card that was still there after a reload.
- **The success criteria:** all three met. 84% straight through against 70%, 84% accuracy against 60%, and 1 of 1 payouts over the limit signed off. The figures match the Scoreboard, the settings and the claim's page.
- **After `npm run dev` restarted,** the conversation carried on and knew what it had done, without a lookup.
- **As Marcus,** a request to sign off CLM-1003 was refused with "Marcus Oyelaran can't sign off payouts over the limit", and nothing was paid. Dana's conversation isn't in Marcus's list, and asking the app for it by its id gets a 404.
- **A closed connection failed Marcus's first try.** The app had been idle, Supabase had closed the checkpointer's connection, and the turn ended with `OperationalError`. The checkpointer's pool, which the claim agent uses too, now tries a connection last taken 30 seconds ago or more before using it. With a connection cut on purpose on Supabase, a read failed without the check and worked with it.
- **The sign-in** is in none of the Copilot's checkpoints, turns or steps, nor in the logs.
- **Spend:** $0.0754 for the claim agent's 352 model calls, $0.0007 for the judge and $0.0018 for the Copilot's, up to Dana's last question. The follow-up after the restart cost $0.0001 and Marcus's turn $0.0004.

## Last run

### The agent as an AgentCore app

On 30 December 2026, on Supabase, after a reseed, with GPT-6 Luna at low reasoning effort, on the direct route with memory off:

| Run | N | Claims | Run time | Model cost |
| --- | --- | --- | --- | --- |
| 1, dispatch | 25 | 26 | 192 s | $0.0394 |
| CLM-1008, sent back | 1 | 1 | not recorded | $0.0012 |
| 2, evaluation set's `tiny` | 5 | 5 | 72 s | $0.0072 |

- **Spend:** $0.0478 for the models, and $0.0001 for the judge.
- **One at a time:** a second dispatch, started on the dashboard while the first ran, was refused with "A dispatch is already running. Try again when it has finished." That was a second start by hand, so two at one moment haven't been tried on Postgres.
- **The first start got a 504, though its work went on.** The agent took 17.1 s to answer and the backend waited 10, which is 20 since. The reseed had dropped the checkpointer's tables, and making them again takes about 20 more statements at 250 to 560 ms each. That cause is worked out from the checkpointer's code, not timed. With the tables there, getting ready took 5.1 and 5.6 s in two tries, and fetching the run about 1 s more. The longer wait would have just covered it, but hasn't been tried live.
- **Sent back:** Dana sent CLM-1008 back with a note. The agent read the claim and the wording again and approved the same $2,240, with a new reason. The page shows both decisions and the note, and the claim waits for a sign-off again.
- **Sign-off:** Dana signed off CLM-1011. It has one sign-off and one payment, of $1,150, and its graph has ended.
- **Decisions:** of the 25 labelled claims in the queue, 22 matched the handlers' decision and 21 the payout too. CLM-1018 ($330), CLM-1019 ($210) and CLM-1023 ($61) were approved where the handlers referred them, and CLM-1022 was approved at $70 instead of $155. All five of `tiny` matched. CLM-1901 was referred. These are single runs.
- **Waiting for a sign-off:** CLM-1003 ($3,750) and CLM-1008 ($2,240).
- **Not run:** AgentCore Runtime and AgentCore Identity, which have only been tested with stand-ins.

### The improver's live rounds

On 28 December 2026, on Supabase, after a second reseed, which cleared the runs in the sections below. The claim agent and the improver both ran on GPT-6 Luna, with 25 claim agents at once.

| Round | Tried | Held-out accuracy | Held-out grade | Model's time per claim | Verdict | Cost |
| --- | --- | --- | --- | --- | --- | --- |
| 5 | Version 3 | 88% to 94% | 1.44 to 1.53 | 12.9 to 15.2 s | rolled back | $0.1869 |
| 6 | Version 4 | 88% to 90% | 1.44 to 1.41 | 12.9 to 13.3 s | rolled back | $0.0906 |

- **Neither change was kept,** because nothing improved by more than the noise, so version 1 is still current. In round 5 the first proposal was rejected with a reason and the next one followed it. Both rounds' new recipes were approved, and round 6 followed the first of them.
- **Rounds 1, 2 and 4 were stopped by two faults, both fixed:** the service and a round set up the checkpointer's tables at once on a new database, and Postgres gives no row count for an insert, so every model call looked refused. The tests run on SQLite, where neither happens. Round 3, version 2 and recipe 2 don't exist: a check that was rolled back used those numbers.
- **Dispatch:** 25 claims at N=25 in 149 s for $0.0302, with no error steps. 22 were decided and three waited for a sign-off. Marcus was refused a sign-off and a change of setting, on the page and through the API. Dana signed off CLM-1008 and it was paid 8 seconds later. CLM-1003 and CLM-1011 still wait.
- **Langfuse:** each round's improver traces are in one session. Langfuse Cloud removed `GET /api/public/traces` on 16 November 2026, so read `GET /api/public/v2/observations` instead.
- **Cost:** $0.31 recorded for all of it, $0.007 of that the judge. A few calls refused in rounds 2 and 4 weren't recorded.

How far two held-out evaluations of the same version differed:

| Measure | Version 1 | Version 3 | Version 4 | Noise | Tolerance |
| --- | --- | --- | --- | --- | --- |
| Accuracy | 0 points | 4 points | 12 points | 10 points | 10 points |
| Judge's grade | 0.01 | 0.12 | 0.09 | 0.15 | 0.15 |
| Cost per claim | 2% | 2% | 3% | 15% | 100% |
| Model's time per claim | 3% | 5% | 10% | 15% | 25% |
| Whole time per claim | 5% | 2% | 3% | not compared | not compared |

Version 4's two runs differed by more than the noise setting for accuracy. The rule compares averages of two runs, which vary less than single runs do. The cost of mistakes also varied a lot, $100 and $1,600 for version 3, and the rule doesn't look at it.

### The swarm

On 28 December 2026, on Supabase, after the first reseed, with GPT-6 Luna at low reasoning effort:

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

### The security changes

On 29 December 2026, on Supabase, after a reseed, with GPT-6 Luna at low reasoning effort:

| Run | N | Claims | Run time | Model cost |
| --- | --- | --- | --- | --- |
| CLM-1001 on its own | 1 | 1 | not recorded | $0.0014 |
| 1, dispatch | 8 | 25 | 214 s | $0.0319 |
| 2, evaluation set's `tiny` | 5 | 5 | 79 s | $0.0061 |

- **Spend:** $0.0394 for the models, and $0.0001 for the judge.
- **The check:** it is the first step of the claims looked at. CLM-1901 was referred with its reason, which its page shows, and has no other step. No other claim was flagged, in the queue or in `tiny`.
- **Decisions:** 23 of the 25 labelled claims in the queue matched the handlers, and all five of `tiny`. CLM-1019 ($210) and CLM-1025 ($71) were approved and paid where the handlers referred them, as in earlier runs. These are single runs.
- **Sign-off:** Dana signed off CLM-1011 on the dashboard. It has one sign-off and one payment, of $1,150, and the agent's service then ended its thread without paying.
- **Keys:** an agent route gave a 401 without the key and with a wrong one.
- **The built dashboard:** the backend on its own served it at http://127.0.0.1:8000. The sign-in page was checked with Playwright. The sign-in itself was in another browser, and checked from the backend's log, where the claims were read with a 200.
- **Lambda mode:** the same browser then read the claims, and a claim's page, from the backend with `AWS_LAMBDA_FUNCTION_NAME` set, the startup hook off and port 6543. From the laptop, the first request took 18 s, as it opens connections and reads the policies, documents and handlers, and a later claim took 4 s. AWS stops a Lambda function after 3 s unless its timeout is raised, so set it to 30 s when the function is created, in `us-east-1` as the lab requires. This hasn't been measured on AWS.

### The context layer, memory and the Gateway

On 30 December 2026, on Supabase, after a reseed, with GPT-6 Luna at low reasoning effort, on the direct route with memory off. The results before it are in `saved_tests/2026-12-30-020316.json`. The Gateway and memory were run afterwards, in the Week 3 Day 3 lab, below.

| Run | N | Claims | Run time | Model cost |
| --- | --- | --- | --- | --- |
| CLM-1001, CLM-1005 and CLM-1006 on their own | 1 | 3 | not recorded | $0.0054 |
| 1, dispatch | 25 | 23 | 166 s | $0.0385 |
| 2, evaluation set's `tiny` | 5 | 5 | 90 s | $0.0082 |

- **Spend:** $0.0522 for the models, and $0.0001 for the judge.
- **Records:** all 31 decisions have who made them and the manual's version, and every approval has its calculation. Nothing was refused, so a real refusal hasn't been seen on the page, and the lab's refusals below came from its own calls, not from a claim's run.
- **Decisions:** of the 25 labelled claims in the queue, 22 matched the handlers' decision and 21 the payout too. All five of `tiny` matched. CLM-1018 ($330), CLM-1023 ($61) and CLM-1025 ($71) were approved and paid where the handlers referred them, and CLM-1022 was paid $70 instead of $155. Each has been wrong in the same way in an earlier run. The run before this one matched 23. These are single runs.
- **The check:** CLM-1901 was referred, with no other step. No other claim was flagged.
- **The page:** Dana saw the tool calls, the lookups with their sources, the context used and the calculation on CLM-1005 and CLM-1006.
- **Searches:** 96 of the 119 document searches found nothing. `search_documents` looked for an exact phrase then, and the model often sends a list of keywords. It now finds the sections that contain every word, wherever they are in it, and its description asks for one or two. On the same 119 searches, 64 would find nothing. In run 3, a second evaluation of `tiny` with the new search and description, but the old instructions, the agent searched 12 times and 1 found nothing, where run 2 searched 19 times and 17 did. It got all five right again, in 78 s and for $0.0087, with $0.0001 for the judge.
- **Waiting for a sign-off:** CLM-1003 ($3,750), CLM-1008 ($2,240) and CLM-1011 ($1,150).
- **After a reset,** the command line and the agent's service can both try to create the checkpoint tables. The service lost once, logged "The claim graph wasn't built at start", and built it with its first claim.

**Through the Gateway, with memory on.** The same day, after another reseed, in `labs/week3day3.ipynb`, with the real Gateway, Policy and Memory:

- **Claims:** CLM-1005 ($243), CLM-1006 ($425) and CLM-1002 ($580) were approved and paid, each in one attempt. Every tool call has its Gateway name, such as `undercover-app___get_claim`, and nothing was refused.
- **Refusals:** the lab's own payment above $1,000 was refused by the Gateway, which named `undercover_payment_limit`. Its referral with a payout got through the Gateway and was refused by the app with a 422, for falling short of claims manual section 14.
- **Memory:** each claim and its decision were saved, between the reply and the payment. The agent didn't search the memory on any of the three, CLM-1006 included, though its customer, CUS-3005, is also CLM-1005's. So `search_memory` hasn't been seen in a real run.
- **Searches:** 2 of the 13 document searches found nothing.
- **The policies:** as the lab had them, all three ended as `CREATE_FAILED`, as AWS found the permits "Overly Permissive" and the forbid "Overly Restrictive". The lab's cell now creates them with `validationMode="IGNORE_ALL_FINDINGS"`, after deleting any that failed, as it finds them by name. The rules themselves are the same.

### Known gaps

- **After `npm run dev` restarts or the agent reloads during a dispatch,** the dispatch still shows as running, and a new start is refused until it has been quiet for five minutes.
- **A claim whose sign-off never reached the agent isn't saved to memory.** That is when the call failed, when the claim was signed off in the few seconds before its graph paused, or when it was left for a handler after its last attempt failed. The sign-off and the payment stand.

### Not met

- **A sign-off is paid in 6 to 8 seconds, not five.** What is left is about 11 round trips, so it depends on the distance to Supabase, in Ireland. At the 250 ms a round trip took on 26 December it should be about 3 seconds.
- **A claim still takes about three times as long at N=25 as at N=3.** The claims still wait for the database, now for the checkpointer's connections as well as the backend's.

### Where our names differ

- **The lab's links to a claim** are `/claims/CLM-1005`. The dashboard uses `/#/claims/CLM-1005`, so the lab's link opens the queue.
- **`context/data_dictionary.yaml`** describes `customer_name`, `copy_of` and sign-off fields on the decision, which `get_claim` doesn't give that way (the sign-off is on the claim). It says `waiting_for_sign_off` and `left_for_handler` for our `awaiting_signoff` and `needs_handler`, and names copies `CLM-1005-E2`, where ours are `EV3-CLM-1005`. The file is data governance's, so it is left as it is.
