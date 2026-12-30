# Plan: the context layer, memory and the Gateway for the claim agent

This plan builds what `docs/CONTEXT.md` asks for: the claim agent works through the Gateway's tools, reads the business's definitions and rules from a context layer, writes complete decision records, and remembers each customer. Nothing here creates anything on AWS.

SIDENOTE: For consistency with the course, please read `labs/week3day3.ipynb`, which deploys the app and the context layer, creates the Gateway and the memory, and runs the agent against them, without running it. Where the notebook and this document differ, follow this document. Include this sidenote in your plan too.

There is one phase for each step of the brief, in its order, with a commit at the end of each. The live checks come last, after one reseed.

## For you to review

1. **I'd rename `policy_section` to `section` on a decision.** The data dictionary calls it `decision.section`, and the lab sends `section`. With our name, the agent would look up a field it can't find, and the lab's `record_decision` call would be refused for a missing field rather than under section 14. It touches about 20 files, and the reseed is needed anyway.
2. **I'd call the documents `policy_wording` and `claims_manual`, with the section number as an integer.** The brief says to keep today's inputs, but ours are `wording`, `manual` and a string, and the lab calls `read_section(document="claims_manual", number=14)`. The names also match the files.
3. **`get_contents` goes.** It's one of the agent's tools but isn't on the Gateway, so the two routes would differ. The brief says the instructions "still" end with the documents' contents, but in our build they don't, so I add that. The contents are added when the agent loads a version and never stored in it, so the improver can't change them.
4. **The agent needs `UNDERCOVER_API`.** The lab runs it with that set to the app on Lambda, but our agent has `http://127.0.0.1:8000` fixed in the code. I add the setting, with today's address as the default.
5. **Three changes to the dependencies.** `langgraph-checkpoint-aws` is new. `pyyaml` and `mcp` are installed already through other packages, and become direct dependencies.
6. **I'll ask you before the reseed in the live checks.** It drops the tables on Supabase, after saving the results in `saved_tests/`. From phase 2 until then, `npm run dev` won't work against Supabase, because the tables will be from before the change.
7. **For the live checks, `.env` must not have `UNDERCOVER_GATEWAY_URL` or `UNDERCOVER_MEMORY_ID`.** I don't open that file, so please check. This plan adds nothing to it.

## What I checked

I ran these in a scratch folder against local stand-ins, with no model calls and nothing sent to AWS or Supabase.

| Checked | Found | So |
| --- | --- | --- |
| `mcp` 1.30's own client against `MultiServerMCPClient` | The adapter lists the tools before a call, in a session of its own: six requests where the plain client sends three | We use the plain client |
| A tool's error with the plain client | It comes back as a result with `isError` set | We raise `Refused` from it, so it can't look like a success |
| A Gateway refusal (`McpError`) and a server that is down | Both arrive inside nested `ExceptionGroup`s | We unwrap them, or the graph's retry on `httpx.TransportError` would never match |
| A new event loop for each call | The main thread keeps its own loop | The bridge from synchronous code works this way |
| FastMCP under Mangum, a new server for each request, with a Function URL's host | Two requests in one process both succeed | We build the Lambda handler this way |
| `langgraph-checkpoint-aws` 1.3.2, newer than the brief's 1.2.4 | It fits our packages with nothing else changed. Its source has the calls the brief describes, and each search result lists its namespaces | We can leave out the current claim's summary by its namespace |
| `context/` against `data/` | The two documents differ only by their front matter, and the plans hold the same values | Payouts don't change |

**Not known until you deploy:** how the real Gateway words an error from the app, and whether it changes the JSON it passes on, such as `420.0` to `420`.

## Phase 1: Tools from the Gateway

**The routes.** Each has a module, with the same two functions, one that calls an operation and one that gives its name as the claim page shows it:

- `agent/direct.py`: the app through `agent/api.py` with the key.
- `agent/gateway.py`: MCP over streamable HTTP, signed with SigV4 for `bedrock-agentcore`, calling `undercover-app___<operation>`.
- `agent/mcp_client.py`: one MCP call from synchronous code, used by the Gateway now and by the direct route to the context layer in phase 2.

`claim_graphs` picks the route when it builds a graph, so a process that loads `.env` late still gets the right one.

**The tools.** `ClaimContext` also holds the claim's policy, its customer and the configuration's version, so `get_claim`, `get_policy` and `get_claim_history` take nothing from the model, and `calculate_payout` takes no id. The tools and the payment use the route. Everything else, the security check's read included, still goes straight to the app.

**Refusals.** `Refused` says whether the Gateway made it. Only an MCP error that starts "Tool Execution Denied" counts as one. Any other, such as a bad signature, fails the attempt as an error does today.

**A refused payment.** A new key-only operation, `hold_claim` at `POST /api/claims/{claim_id}/hold`, moves an approved, unpaid claim in progress to waiting for sign-off, and does nothing if it's already there. The `pay` node then goes on to `sign_off`, where the graph pauses as it does today.

The sign-off panel can tell the two cases apart without a new field: a claim that waits though `needs_sign_off` is false was refused by the Gateway. Any handler can sign that one off, since the payout is within the app's own limit.

- [x] Tests, on both routes with stand-ins: the model gets the same tools, names and inputs, and `get_claim` gives the same text, which is also what the check reads
- [x] Tests: the payment goes through the stand-in Gateway, and the bookkeeping never does
- [x] Tests: a refusal by the app reaches the model as a refusal on each route, never as a success
- [x] Tests: a tool the Gateway refuses is recorded on the claim as the Gateway's, and the work goes on
- [x] Tests: with the approval limit raised, a payment the Gateway refuses leaves the claim waiting for sign-off, the panel says why, and a handler's sign-off pays it once
- [x] Tests: `hold_claim` needs the key, refuses a claim that isn't approved, unpaid and in progress, and isn't in the agent's API document
- [x] Tests: requests are signed for `bedrock-agentcore`, with made-up credentials
- [x] Tests: a Gateway that can't be reached is tried again, and other MCP errors fail the attempt
- [x] Tests: settings made after the imports are used, and the main thread keeps its event loop
- [x] `npm run check` is green, and the docs describe the two routes

## Phase 2: The context layer

**The server.** `context/server.py` has the seven tools, `context/files.py` reads and splits the files once at import, and `context/__main__.py` serves on port 8006. The seven files aren't edited. An unknown term gets the glossary's list as an answer, and a section that doesn't exist is an error, which the model sees as a refusal. Each answer has a `sources` list, with the file, its system, owner and review date.

**On Lambda.** `context.server.handler` builds a new server for each request from the files already read. The `context` group is `mcp`, `mangum` and `pyyaml`, and `npm run check:context` imports the server with only those.

**The agent.** It gets the seven context tools on both routes. On the direct route they go to `UNDERCOVER_CONTEXT`, or `http://127.0.0.1:8006/mcp`, unsigned.

**The app.**

- Seeding reads the plans and the two documents from `context/`. The documents table keeps each one's text without its front matter, and its version in a new column.
- `search_documents`, `read_section` and `get_contents` go, which leaves six operations in the agent's API document.
- The two operations that give the agent its configuration also give the documents' contents, and the agent puts them at the end of its instructions.
- `claim.md` stops naming `get_contents` and names the context tools.
- Nothing imports `context/` or reads it outside seeding, so the app's package doesn't need it.

- [x] Tests call each tool on the real files, including a term in another case, an unknown term, a plan and a record that don't exist, a search with words in any order, and section 99, and each answer names its source
- [x] Tests: no section holds front matter, and the wording has 12 sections and the manual 14
- [x] Tests: every tool is read-only, with a one-line docstring and no optional inputs
- [x] Tests: the Lambda handler lists the tools and then calls one, in one process, with a Function URL's host
- [x] Tests: seeding opens nothing in `data/` that moved to `context/`, and keeps the versions 2026.1 and 2026.2
- [x] Tests: every payout test gives the same amounts as before
- [x] Tests: the agent's API document has exactly the six operations
- [x] Tests: the instructions the model gets end with both documents' contents, and the stored version and the improver's view don't have them
- [ ] `uv run -m context` answers a tool list and a call at `http://127.0.0.1:8006/mcp`, and `npm run dev` starts it with the rest
- [x] `npm run check` is green, with `check:context` in it and `context/` under ruff, pyright and coverage

## Phase 3: A complete decision record

**The calculation.** `calculate_payout` saves its result in a new column on the claim, which a new attempt clears. `read_claim` already reads that row, so checking a decision costs no extra round trip, and saving adds one to each calculation.

**The checks.** `record_decision` runs the request's own checks before it reads the claim: a blank reason, section or maker, an approval that pays nothing, and a decline or a referral that pays something. Our payout checks come after the claim is read today, so they move. Then, for an approval, it checks for a calculation from this attempt with an equal payout, to the cent. Each refusal is a 422 that names section 14 and says what is missing. Sending the same decision again after a restart still changes nothing.

**The record.** It gains `calculation`, `decided_by` and `manual_version`. The agent fills in "UnderCover Agent, version 1" or "Security check", and the model never sees that field.

**The tests' helpers.** Each suite gets one: `backend/tests/decisions.py`, `e2e/decide.ts`, and in the agent's stubs one that puts a matching calculation on file before a scripted approval. No existing test's payout changes.

- [x] Tests: each request check gives a 422 naming section 14, with the same answer on a claim that doesn't exist
- [x] Tests: an approval is refused with no calculation, with one from an earlier attempt, and with another payout
- [x] Tests: after such a refusal the agent calculates, tries again and succeeds
- [x] Tests: a complete approval has its calculation, and a decline and the check's referral have none
- [x] Tests: the maker and the manual's version are on every record, and neither is an input the model sees
- [x] Tests: the count of round trips for `record_decision` is unchanged
- [x] `policy_section` is gone from the code, and the judge and the Scoreboard still read the section
- [x] `npm run check` is green

## Phase 4: Memory of each customer

**The store.** `agent/memory.py` is the only module that knows AgentCore. When `UNDERCOVER_MEMORY_ID` is set, the graph is compiled with an `AgentCoreMemoryStore` as its store.

**Saving.** A new `remember` node runs once the claim agent has finished with a decision on record, before the payment or the wait for a sign-off. It writes two events: the claim (summary, benefit, date, place and items) and the decision. The story and documents are never included. The check's `refer` path skips it. If a claim approved in one attempt is finished in another, it may be saved twice in the same session, which I accept rather than keep a record of saves.

**Searching.** `search_memory(query)` searches `/customers/<this customer>` and leaves out this claim's own summary.

**Evaluations.** The service builds its graphs by version and by whether the run is an evaluation, so an evaluation's graph has no store, no tool and no saves. The improver's rounds run evaluations, so they have none either.

**When AgentCore fails.** A save logs a warning and the claim goes on. A search gives the model the error as a refusal.

**The instructions.** `claim.md` says what memory is for, and that the claim history in our records is what counts for repeat claims. The improver's list of the agent's tools is in `agent/improver.py`, as we have no `improver.md`, so I change it there.

- [x] Tests, with a stand-in store: an approval, a decline and a referral by the claim agent each save the two events under the customer and the claim, with no story or documents in them
- [x] Tests: nothing is saved for a claim the check referred, or for an evaluation's copy
- [x] Tests: a claim carried on after a restart or a sign-off isn't saved again
- [x] Tests: a search covers only the claim's customer, and leaves out its own summary
- [x] Tests: no memory tool with memory off or in an evaluation, including when the service runs a dispatch and an evaluation of one version
- [x] Tests: with AgentCore failing, the claim keeps its decision and is paid, and a search is a refusal
- [x] `npm run check` is green

## Phase 5: Every step on the claim page

**The steps.** The new kinds are `lookup`, in place of `read`, `memory_search`, `memory_save` and `refusal`. Every step also carries `sources`, a list that is empty except on a lookup, kept as JSON in a new column. A tool call has the Gateway's name on that route.

**The page.** A Context used panel replaces "What the agent read", with each lookup once under its file and that file's source. The decision panel shows the whole record, with the calculation line by line. Refusals stand out, in the colors of `docs/BRAND.md`, and the Gateway's say so.

**Polling.** The page stops polling today as soon as the agent has replied on a decided claim. The save to memory comes after that, so the page would miss it. It will keep polling for 30 seconds after the last new step.

- [x] Tests cover each kind of step, on the backend, in the agent and on the page
- [x] Tests: tool calls have the Gateway's names on that route and their own on the direct one
- [x] Tests: the section 14 refusal shows, followed by the agent's next attempt
- [x] Tests: the Context used panel lists a repeated lookup once, and a search that found both documents under each
- [x] Tests: the decision panel shows a calculation, and says who decided, when, and under which manual version
- [x] Tests: a memory save that arrives after the reply appears, and polling then stops
- [x] End to end: a claim with lookups, a refusal and a complete decision shows all of them
- [x] `npm run check` is green, and `SPEC.md`, `TECH_STACK.md` with its Deployment section, `PROCESS.md`, `CODE_STANDARDS.md`, `STATUS.md` and `data/README.md` describe the product as it now is

## The live checks

On Supabase with the default model, on the direct route with memory off, after one `npm run seed`, once you've agreed to it. With `npm run dev` running:

- [ ] `uv run -m agent CLM-1001` records a complete decision, with no memory tool and no Gateway names in its steps
- [ ] `uv run -m agent CLM-1005`, then `uv run -m agent CLM-1006`
- [ ] A dispatch at N=25 works the other 23. CLM-1901 is referred by the check. I compare the rest with the handlers' decisions and earlier runs, since single runs vary
- [ ] An evaluation of the evaluation set's five `tiny` claims
- [ ] Dana sees the tool calls, the lookups with their sources, the Context used panel and the decision with its calculation, if it has one, on CLM-1005 and CLM-1006, checked through the Playwright MCP server
- [ ] `npm run check` is green without `.env`, in a git worktree of the commit, so your `.env` isn't touched
- [ ] `STATUS.md` records the results and what they spent

The last live run worked the same 31 claims for $0.04. The agent now looks up more, so I expect more than that, but still under $0.15.

You'll need to type Dana's password in the browser.

## Where the lab and the data dictionary won't match

- **The lab's links to a claim** are `/claims/CLM-1005`. Our dashboard uses `/#/claims/CLM-1005`, so the lab's link opens the queue.
- **The data dictionary** describes a few things our claims don't have: `customer_name`, `copy_of`, sign-off fields on the decision (ours are on the claim), the statuses `waiting_for_sign_off` and `left_for_handler` (ours are `awaiting_signoff` and `needs_handler`), and copies named `CLM-1005-E2` (ours are `EV3-CLM-1005`). The files are data governance's, so I leave them and list this in `STATUS.md`.

## Risks

- **The first real run through the Gateway is in the lab.** If its errors or JSON differ from the stand-in's, the fix should be in `agent/gateway.py` alone.
- **A Gateway call takes about 0.75 seconds,** by the brief's measure. The agent makes most of its calls that way, so claims will take longer than on the direct route.
- **More tools may change decisions.** The agent goes from 8 tools to 12, or 13 with memory. The dispatch and the evaluation would show a large drop, but not a small one.
- **A customer's summary and item descriptions do reach memory.** The brief asks for them, and the check has read them first, but they are still the customer's words.
