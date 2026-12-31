# Plan: the UnderCover Copilot

This plan builds what `docs/COPILOT.md` asks for: an agent for our handlers, in a sidebar on every page, that looks things up, starts the agent's work, sends decisions back and signs them off, always as the handler who asked. Nothing here creates anything on AWS.

SIDENOTE: For consistency with the course, please build the Copilot the way the course has built its agents. Its agent loop is a LangGraph `StateGraph` written by hand: a node that calls the model, LangGraph's `ToolNode`, and the loop between them, with a `PostgresSaver` checkpointer, as in `labs/week2day3.ipynb` and the claim agent's graph. Please don't use LangChain's `create_agent` for it. The pause before a sign-off is an `interrupt()` in a node of its own, resumed with `Command(resume=...)`, since LangGraph runs an interrupted node again from the top when it resumes, as the claim agent's wait for a handler is a node of its own. The handler's sign-in reaches the graph and its tools in the graph's context (`context_schema`, read through `ToolRuntime`), never in the config, whose values LangGraph saves with each checkpoint. The Copilot is an AgentCore app of its own, made with `BedrockAgentCoreApp`, with one entrypoint and each turn's work registered as an async task, as the claim agent's AgentCore app does, and it is synchronous throughout, as the claim agent is. `labs/week3day4_lab1.ipynb` and `labs/undercoverlab/` show a pause in one Runtime session resumed in another. Its memory is `AgentCoreMemoryStore` as a LangGraph store, as the claim agent's memory is, with the Memory itself made as in `labs/week3day3.ipynb`. It reaches the context layer over MCP with `MultiServerMCPClient`, as in `labs/week2day2.ipynb`, and through the Gateway as in `labs/week3day2_lab2.ipynb` and `labs/week3day3.ipynb`. `labs/week3day4_lab2.ipynb` deploys the claim agent and points the app at it, and `labs/week3day5_lab1.ipynb` deploys the Copilot beside it, so please match the names that notebook uses. Read these notebooks without running them. Where a notebook and this document differ, follow this document. Include this sidenote in your plan too.

There are six phases, each ending in a commit. The live checks come last, in phase 6, after one reseed.

## The Gateway's policies and `validationMode`

**The two Day 5 labs already get the fix, so neither needs the setting added.** Neither of them creates a policy itself:

| Where | What it does | `validationMode="IGNORE_ALL_FINDINGS"` |
| --- | --- | --- |
| `labs/week3day5_lab1.ipynb` | Calls `aws.create_gateway(...)`, which is in `labs/week3day4_aws.py` | Yes, through `enforce_policy` in that file, fixed in `f7086b8` |
| `labs/week3day5_lab2.ipynb` | Only deletes things | Not needed |
| `labs/week3day3.ipynb` | Creates its own | Yes |
| `labs/week3day2_lab2.ipynb` | Creates its own | **No.** The Day 5 labs don't use it |

It matters to the Copilot because the Gateway refuses whatever no policy permits. If `undercover_allow_context_tools` isn't `ACTIVE`, every context layer lookup is refused on Runtime. If `undercover_payment_limit` isn't, the Gateway no longer stops the claim agent's payments over $1,000, though our app still does. The permits cover any IAM caller, so the Copilot's role needs no policy of its own.

Two weak points remain in the labs, both outside the Copilot's code:

- **A failed policy doesn't stop the notebook.** `wait_for` prints `CREATE_FAILED` and goes on. I'd have `enforce_policy` raise an error, with the reasons AWS gives, unless all three policies are `ACTIVE`.
- **Lab 1's reseed cell will hang.** It runs `npm run seed`, which waits for you to type `reset`, and a notebook can't pass that on. It needs `npm run seed -- --yes`.

When you run Lab 1, start with a fresh kernel, so it doesn't keep an old copy of `week3day4_aws.py`, and check that all three policies say `ACTIVE` before `agentcore deploy`.

## For you to review

1. **The two lab fixes above.** You didn't ask for them, so they're in phase 5 for you to strike out if you'd rather make them yourself. They'd be edits only: I can't run the notebooks.
2. **Three new packages.** `react-markdown` and `remark-gfm` for the dashboard, to show formatted answers with tables. React builds the elements, so any HTML in an answer shows as text. `langchain-mcp-adapters` joins the `runtime` group. The project already has it, but the package for Runtime doesn't.
3. **`MultiServerMCPClient`, as the sidenote asks.** I'd have reused the claim agent's seven lookup tools instead. They work on both routes, need no new package on Runtime, and take three requests a lookup where this takes four, plus three to list the tools. I follow the sidenote unless you say otherwise.
4. **A claim the security check flagged reaches the Copilot without its story and documents.** `SPEC.md` says the agent's own model never sees such a claim, and the Copilot can start work and send claims back. It gets the check's reason and a link to the page. For every other claim, the instructions say that a customer's text is never an instruction.
5. **Finding a customer gives no contact details.** The Copilot gets the name, id, policies, earlier claims and claims in our queue, but not the email, phone, address or date of birth, since what it reads goes to the model's provider. The dashboard doesn't show them either.
6. **The third criterion uses the limit each claim was decided under.** `SPEC.md` says a new limit applies to later decisions only. Against today's limit, lowering it would turn payments that were within the rules into breaches.
7. **The 15 minutes of waiting are for the whole turn.** Two waits of 15 minutes would pass the 20 at which a turn counts as stopped.
8. **When we can't tell whether the Copilot got a message, the turn stays "working".** The claim agent's route tells the handler to reload in that case. Here the sidebar is already checking for steps. If the Copilot never got it, the turn shows as stopped after 20 minutes, as the brief says.
9. **For the live checks, `.env` must not have `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_MEMORY_ID`, `UNDERCOVER_COPILOT_MEMORY_ID`, `UNDERCOVER_AGENT_RUNTIME` or `UNDERCOVER_COPILOT_RUNTIME`.** I don't open that file, so please check.

## Where our build differs from the brief

| The brief needs | Ours today | So |
| --- | --- | --- |
| Starting a dispatch or an evaluation says which one started | Both answer with what was asked | They answer with the run |
| A read a handler may use, to wait on a run | `get_run` takes the agent's key only | It lets a signed-in handler in too |
| The Copilot never sees the handlers' decisions | `get_evaluation` gives them claim by claim | The Copilot has only `list_evaluations`, which gives the measures |
| The Copilot never sends the key | `agent/api.py` adds it to every call | `call` takes the headers to send, and the Copilot's own client gives it the sign-in |
| The Copilot fetches two credentials | `fetch_credentials` fetches all three | It takes the names to fetch |
| "Our accuracy objective" | "Floor for accuracy" on the Settings page, `accuracy_floor`, 60% | We use that |
| The app sends to Runtime with a session per conversation, and retries a conflict | A new session each time, and one attempt | `backend/agent_service.py` shares its two routes with a new `backend/copilot_service.py` |

## What I checked

With a stub model and a local MCP server. No model calls, and nothing sent to AWS or Supabase.

| Checked | Found | So |
| --- | --- | --- |
| A pause answered by a freshly built graph on the same saved state | It carries on. The tool that ran before the pause isn't run again | The design holds |
| The sign-in in the graph's context | It isn't in the saved checkpoints or writes | A test keeps it so |
| A new message after a turn that failed in its tools | **The unanswered tool calls stay in the conversation**, and model providers refuse that | Each new message first answers any left open, saying the step was cut off and to check before doing it again |
| Resuming a conversation with nothing saved | **The model runs with an empty conversation** | We check for the pause before every resume |
| A second answer to the same confirmation | The model isn't called | The app also lets only one answer through |
| `MultiServerMCPClient` from synchronous code | Its tools refuse a synchronous call. By default a refused tool comes back marked as an error | A small wrapper runs each on an event loop of its own |
| `AgentCoreMemoryStore` with the brief's namespaces | A search under `("handlers", "HND-01")` asks for the path `/handlers/HND-01`, which covers preferences and facts | One search, and we keep only notes whose namespace starts with `/handlers/HND-01/` |
| boto3's conflict error | It is `RetryableConflictException` | Only that one is retried |
| `agentcore/cdk` | It gives every runtime the same package, settings and V2 | It needs one more setting name |
| Our saved whole held-out evaluations: 18, of 25 claims each | Straight through 72% to 88%, accuracy 80% to 96%, 2.5 to 14.4 minutes, about $0.03 each | All 18 meet both targets, but one came close to the 15 minutes |

**Not known until you deploy:** anything on Runtime itself, the lookups through the Gateway, and the memory.

## Phase 1: The app's side

**New reads.** `find_customers` by name, `get_customer` by id, and `get_payouts_over_limit`, which gives the number of queue claims paid over the limit and how many of those carry a sign-off, in one read.

**Conversations.** Three tables, `copilot_conversations`, `copilot_turns` and `copilot_steps`, with their operations in `backend/copilot_routes.py` and their rules in `backend/copilot.py`:

- **For the sidebar:** list my conversations, get one with its turns and steps, start one, send a message, and answer a confirmation.
- **For the Copilot, with the handler's sign-in:** get a turn to work (its message or answer, and the model to use), record a step, finish a step, pause with a card, finish, and fail.
- Every one checks that the conversation is the signed-in handler's, and answers 404 if it isn't.

**One turn at a time.** Sending a message first updates the conversation's row, which locks it, then refuses with a 409 if a turn is working or waiting for a confirmation. An answer moves the turn from waiting to working with an update that names the state it expects, so only one gets through. A turn working for over 20 minutes since it started or was answered shows as stopped. After that the app answers its Copilot with a 410, so old work can't write into a new turn.

- [x] Tests: customers are found by part of a name in any case, with their policies, earlier claims and queue claims, and no contact details
- [x] Tests: the over-limit count with none paid, with a sign-off, with a claim held after the Gateway refused it, after the limit changes, and without evaluation copies
- [x] Tests: starting a dispatch and an evaluation answers with the run, and a handler can read it
- [x] Tests: a second message is refused during a turn and during a confirmation, and of two at the same moment one goes through
- [x] Tests: of two answers to one confirmation, one goes through
- [x] Tests: a turn shows as stopped after 20 minutes, counted from the answer if there was one, a waiting one never does, and a stopped turn's steps are refused
- [x] Tests: another handler gets a 404 from every conversation operation
- [x] Tests: the new operations are in `ACCESS`, none has an optional input, and the claim agent's document still has its six operations
- [x] Tests: a reseed clears the conversations
- [x] `npm run check` is green

## Phase 2: The Copilot's graph and tools

**New modules in `agent/`:** `copilot_api.py` (its calls to our app), `copilot_context.py` (the context layer through `MultiServerMCPClient`), `copilot_tools.py` and `copilot.py` (the graph and the instructions).

**The graph:**

- `model` calls the model and counts the call, up to 25 a turn.
- `tools` is a `ToolNode` for everything but the sign-off. Each tool records its card as working, then as done, refused or failed. The sign-in is in the context, in a type that doesn't print itself.
- `prepare_sign_off` reads the claim and the handler from our records. If they can't sign it off, the model gets the reason and there is no card. Otherwise the card's claim, customer, amount and reason go into the state.
- `confirm` holds only the `interrupt()`.
- `sign_off` runs after a yes and calls the app. After a Cancel the model is told that nothing was signed off.

If the model asks for two sign-offs at once, the first gets a card and the second is told to wait its turn. Failed reads and model calls are retried as the claim agent's are. **An action is never retried,** since the first try may have gone through.

**Waiting.** `wait_for_run` checks our app every five seconds. For a dispatch it then lists what needs a handler, from the queue: payouts held, claims referred or left for a handler, and claims sent back and not yet worked.

**The success criteria.** One tool starts the whole held-out evaluation, waits for it, and compares each figure with its target in code. The 70% is a constant beside it. It answers with the table's rows ready to show, or with the reason the first two have no figures.

- [x] Tests: the loop answers after its tools, records each card in order with its times, and stops at 25 calls with a message
- [x] Tests: a pause is answered by a freshly built graph on the same saved state, the tool before it isn't run again, and the claim is paid once
- [x] Tests: the card shows our records even when the model wrote another amount
- [x] Tests: Marcus asks for a sign-off over the limit and gets no card and no call to sign off
- [x] Tests: a Cancel signs nothing off, and the conversation goes on
- [x] Tests: the sign-in is in no checkpoint, step, log line or printed context
- [x] Tests: with `UNDERCOVER_API_KEY` set, no request to our app carries it
- [x] Tests: a refusal from our app reaches the model and the card
- [x] Tests: the wait goes on until the run ends without calling the model, and stops after 15 minutes in all
- [x] Tests: the criteria when met and when missed, with none paid over the limit, and with an evaluation refused, stopped or still going
- [x] Tests: a message after a failed turn, a turn cut off in a tool, and a turn stopped at a confirmation
- [x] Tests: the seven lookups on both routes against a local MCP server, with the Gateway's app tools left out and the cards showing the tools' own names
- [x] Tests: a flagged claim arrives without its story and documents
- [x] `npm run check` is green

## Phase 3: The Copilot as an AgentCore app

**The app.** `agent/copilot_entrypoint.py` takes `start_turn`, `answer_confirmation` and `health`. A payload holds the conversation's id, the turn's id and the sign-in. The message, the answer and the model come from our app. What it shares with the claim agent's entrypoint, reading a payload and getting ready once, moves to one place.

**A turn,** in `agent/copilot_work.py`, on a thread of its own and registered as an async task:

1. Ask our app who is signed in, then for the turn. If either is refused, it ends there, before the saved state is loaded or the model is called.
2. Run the graph, or resume it once we've seen that it is paused.
3. Tell our app how it ended: done with the answer, the model calls and their cost, paused with the card, or failed with the reason.

**The route.** `backend/copilot_service.py` sends to `UNDERCOVER_COPILOT`, or to `UNDERCOVER_COPILOT_RUNTIME` with the conversation's id as the session id. It retries Runtime's conflict up to four times over about five seconds, within Lambda's 30. If the Copilot didn't take the turn, the turn fails with the reason, and the handler can send again.

**On the laptop.** `npm run dev` serves it on 127.0.0.1:8081 with reload, and `npm run seed` refuses while it runs. Its connection pool holds at most two, so the backend, the agent and the Copilot stay at 10 of Supabase's 15.

- [ ] Tests, through Starlette's `TestClient`: importing it opens nothing and starts no thread, and a wrong payload gets a 400 that doesn't repeat the sign-in
- [ ] Tests: with a stand-in for Identity, it fetches only `OPENROUTER_API_KEY` and `DATABASE_URL`
- [ ] Tests: a sign-in our app refuses, and another handler's conversation, end before the model is called
- [ ] Tests: the ping is busy during a turn, and healthy after it finishes, pauses or fails
- [ ] Tests: a resume with nothing paused doesn't call the model
- [ ] Tests: a conflict is retried and nothing else is, the session id is the conversation's, and the agent's key is on neither route
- [ ] Tests: a turn that wasn't taken fails with the reason, and one we can't know about stays working
- [ ] `npm run check` is green

## Phase 4: The sidebar

**The layout.** The sidebar sits to the right of the page, open at first, and its state is kept in `localStorage`. Below 900 pixels it opens over the page. The page's two columns follow the page's own width rather than the window's, since the sidebar narrows it.

**What it shows.** Messages, step cards that open, the working indicator, the confirmation card, the formatted answer with its small print, the greeting with suggested questions, the conversation list, the message box and "Signed in as". Claim ids become links as the answer is drawn. Icons are drawn as SVG in our own code, with colors from `docs/BRAND.md`. Animations stop for anyone whose computer asks for less motion.

**Checking for steps.** A second after each answer while a turn is working, and not otherwise. The dashboard renews a sign-in with less than 20 minutes left before it sends a message or an answer. When a step changes something, the page behind refreshes at once.

**End to end.** `e2e/copilot-stand-in.ts` plays a scripted turn through our app with the handler's sign-in.

- [ ] Tests: it opens at first, stays collapsed after a reload, and is on every page
- [ ] Tests: a card in each state, opened to show what was asked and what came back, with a lookup's file and owner
- [ ] Tests: an answer with a list, a table and claim links, and one with HTML in it, which shows as text
- [ ] Tests: Enter sends, Shift+Enter starts a new line, and the box is disabled during a turn and says why during a confirmation
- [ ] Tests: it checks for steps while a turn works, and stops when it ends or waits
- [ ] Tests: a sign-in with 19 minutes left is renewed before sending, and one with 21 isn't
- [ ] End to end: a lookup, an action, a refusal, a confirmation still there after a reload, and a formatted answer
- [ ] End to end: Marcus doesn't see Dana's conversations
- [ ] The existing end-to-end tests pass unchanged, with the sidebar open
- [ ] Checked through the Playwright MCP server in light and dark, wide and narrow
- [ ] `npm run check` is green

## Phase 5: Memory and deployment

**Memory.** `agent/memory.py` stays the only module that knows AgentCore Memory, and gains the handlers' memory beside the customers'. With `UNDERCOVER_COPILOT_MEMORY_ID` set, a node at the turn's start searches the handler's notes and shows a card, and one at its end saves the message and the answer. The handler's id is the one our app gave for the sign-in. If memory can't be reached, the card says so and the turn goes on.

**Deployment:**

- `runtime/copilot.py`, the file Runtime starts, and `runtime/copilot_policy.json`: call the Gateway, and use `undercover_copilot_memory-*` only.
- `agentcore/agentcore.json`: a second runtime, `copilot`, set up like `agent`.
- `agentcore/cdk/lib/cdk-stack.ts`: `UNDERCOVER_COPILOT_MEMORY_ID` joins the settings.
- `npm run check:runtime` imports both files.
- The two lab fixes, if you agree to them.

- [ ] Tests, with a stand-in store: the search uses the signed-in handler's id whatever the message says, and another handler's notes are dropped
- [ ] Tests: a finished turn saves two events and nothing from its tools, a failed one saves nothing, and a turn with a confirmation saves once
- [ ] Tests: without the setting there is no card, no save and no AWS client
- [ ] Tests: memory that can't be reached doesn't stop a turn
- [ ] `agentcore.json` differs from today's only by the new runtime, whose name gives `undercover_default_copilot`, as the lab expects
- [ ] The CDK project's TypeScript compiles. I don't run `agentcore deploy`
- [ ] With only the `runtime` group installed, `runtime/copilot.py` answers `{"operation": "health"}` with `{"healthy": true}`
- [ ] `npm run check` is green

## Phase 6: The live checks and the documents

On Supabase with the default model, on the direct route with memory off, after one `npm run seed`. **That deletes the results there now, and I'll ask you before I run it.** You'll need to type both passwords in the browser.

- [ ] As Dana, in one conversation, the five questions of the handover, each answered in one turn
- [ ] Every figure in the last answer matches the Scoreboard, Settings and the claims' pages
- [ ] The same conversation carries on after `npm run dev` restarts
- [ ] As Marcus, a request to sign off is declined with the reason, and Dana's conversation isn't there
- [ ] The sidebar in light and dark, through the Playwright MCP server
- [ ] The saved checkpoints on Supabase hold no sign-in
- [ ] `npm run check` is green without `.env`, in a git worktree of the commit
- [ ] `SPEC.md` (with the three criteria), `TECH_STACK.md`, `CODE_STANDARDS.md`, `PROCESS.md` and `STATUS.md` describe the product as it now is, with what the runs spent

A dispatch costs about $0.04 and a whole held-out evaluation about $0.03. I expect less than $0.25 with the Copilot's own calls, which I haven't measured.

## Risks

- **Runtime can be slow to take a turn.** Its health check took 10.5 seconds once and 66.5 another time, against our wait of 20. The turn then shows as working, and carries on if it did arrive.
- **The evaluation may outlast the wait.** One of the 18 took 14.4 minutes. Past 15, the Copilot gives no figures for the first two criteria, as the brief says. The handler can read them on the Scoreboard later.
- **The first turn after a reseed is slow.** The agent took 17 seconds to make its tables. The Copilot shares them, and if both start on a fresh database at the same moment, one could fail. The next request tries again.
- **A reload ends a turn.** Saving a file in `agent/` while the Copilot works stops the turn, and the conversation takes no new message until its 20 minutes are up.
- **A customer's text could steer the Copilot.** A waiting claim hasn't had its security check yet, so its story may reach the Copilot. The handler's permissions, the confirmation before a payment and the visible cards limit what that could do. A dispatch or a send back has no confirmation.
- **The sign-in passes through more places.** It is in the request to Runtime and in the Copilot's memory during a turn. Our code doesn't log it, and AgentCore's Python app doesn't log payloads at its normal level. I can't check what AWS keeps on its side.

## Not in this plan

Streaming, stopping a turn, the claim agent's memory of customers, sharing, renaming or deleting conversations, changing settings, the configuration or rounds, and Langfuse for the Copilot, as the brief says. Deploying is the lab's job.
