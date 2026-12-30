# Plan: sending claims back, and the agent on AgentCore Runtime

This plan builds what `docs/RUNTIME.md` asks for: a senior handler can send a large approval back to the agent with a note, the agent becomes an AgentCore app that runs the same way on a laptop and on Runtime, and the app keeps one run at a time. It also takes the saving of results out of `npm run seed`. Nothing here creates anything on AWS, and `agentcore/` and `runtime/` stay as the platform team wrote them.

SIDENOTE: For consistency with the course, please read `labs/week3day4_lab2.ipynb`, which deploys the agent on AgentCore Runtime and points the app at it, without running it. Where the notebook and this document differ, follow this document. The pause in step 1 was in the course's build for self-improvement, before the security build took it out: `git show week2day5-end:agent/harness.py` has its `wait_for_sign_off` node, and `git show week2day5-end:agent/service.py` its `resume_claim` route. Lab 1's `agentcore dev` also serves on port 8080, so stop it before `npm run dev`. Include this sidenote in your plan too.

(Here that branch is only on the remote, so it's `git show origin/week2day5-end:...`.)

Phase 0 is the change to seeding. Phases 1 to 4 are the brief's four steps, in its order. Each ends with a commit. The live checks come last, after one reseed.

## For you to review

1. **Only the saving goes from `npm run seed`.** I read "the saved changes" as the step that writes results to `saved_tests/`. The same commit also made a reset ask first, refuse while the app is running, and check that it left a fresh start. I keep those three, since nothing is kept once the saving is gone. Tell me if you want them out too.
2. **The reseed in the live checks deletes the results on Supabase for good.** The newest saved file is `saved_tests/2026-12-30-072202.json`. The old command couldn't save them then anyway: phases 2 and 4 change the tables, and it refuses to save from tables of an earlier version. I'll ask you before I run it.
3. **Our build already has the pause and `resume_claim`,** so phase 1 changes them rather than bringing them back. The table below lists what differs.
4. **The save to memory moves to the end of a claim's work.** Today it comes before the pause, so a decision that is later sent back would already be remembered. It also ends a known gap, where a claim approved in one attempt and finished in another could be saved twice.
5. **Any handler who can sign a claim off can send it back.** The brief asks for "the same check on the handler as the sign-off". Ours lets any handler sign off a payment within the limit that the Gateway refused, so they could send that back too. Over the limit it is Dana only.
6. **A claim left for a handler with an unpaid approval can still be signed off, but not sent back.** The brief allows a sign-off only while a claim waits for one. Holding to that would leave these claims with no way to be paid.
7. **`bedrock-agentcore` stays on 1.24,** as `>=1.24,<1.25`. That is the version the brief's experiments ran on Runtime, and it fits our `boto3`. The latest, 1.30.0, would also move `boto3` from 1.43 to 1.45, and I can't test it on Runtime.
8. **The first commit takes in what you have staged:** the moves of `agentcore/` and `runtime/` out of `setup/`, with `docs/RUNTIME.md` and this plan. I leave your changes to `labs/week3day4_lab1.ipynb` alone.
9. **For the live checks, `.env` must not have `UNDERCOVER_GATEWAY_URL`, `UNDERCOVER_MEMORY_ID`, `UNDERCOVER_AGENT` or `UNDERCOVER_AGENT_RUNTIME`.** I don't open that file, so please check.

## Where our build differs from the brief

| The brief says | Ours today | So |
| --- | --- | --- |
| An approval over the limit ends the agent's work | It pauses in a `sign_off` node, and a sign-off ends the thread | We keep the node and give it a second way out, back to the agent |
| A copy doesn't pause | It pauses, and its thread is then deleted | It ends without pausing |
| `resume_claim` refuses a claim that isn't paused | It accepts any claim, and finds out later | It checks before it answers |
| A sent-back claim's graph "forgets the earlier decision" | The graph's state holds no decision. It reads the app's | The app clearing the decision is enough |
| The app calls the agent with a 10-second timeout | 5 seconds, and 60 for a round | 10 for everything, since the app now records a round itself |
| A timeout tells the handler to reload the page | It says the agent's service isn't running | We add the timeout's own message |
| The end-to-end backend blanks `DATABASE_URL` and `MODEL_NAME` | It doesn't | We blank them, and `UNDERCOVER_AGENT_RUNTIME` |
| Files such as `backend/database.py` and `improvement.py`, and `create_dispatch` | `backend/db.py`, `rounds.py`, `round_routes.py`, and `create_run` | We follow the intent in our files |

## What I checked

In a scratch folder, with no model calls and nothing sent to AWS or Supabase.

| Checked | Found | So |
| --- | --- | --- |
| A paused graph resumed with a note, on our LangGraph | It goes back to the agent, pauses again on the new decision, and can be sent back again | One node handles both answers |
| Carrying on a paused thread with no answer | It stays paused, and nothing runs | A dispatch must give the note itself |
| Work that failed just after the note was given | It carries on with the note already in the conversation | The note is given once |
| Resuming a thread with nothing saved | **The agent runs from the start with an empty conversation** | We check for the pause before every resume |
| Eight starts at once on SQLite | A check and then an insert let up to 6 through. With an update of one row first, exactly 1 | That is our lock. Postgres holds the same row lock, which only the live check exercises |
| FastAPI's background tasks | They run before the request's database connection is given back | A route that calls the agent finishes with the database first |
| `BedrockAgentCoreApp` (1.30.0) under Starlette's `TestClient` | Errors, ping and headers are as the brief describes. A payload that is a list reaches our code | We check the payload's shape ourselves |
| `requires_api_key` with no token in the request | It creates an identity on AWS | Tests always use a stand-in for it |
| boto3's errors | No credentials, or no region, is an error of its own, raised before anything is sent | It counts as work not taken |
| The agent's modules with only the packages planned for the `runtime` group | They import, without FastAPI | That is the group's list |
| `agentcore/` and `runtime/` | I found nothing that stops the agent working. Git ignores `agentcore/.env.local` | Neither folder changes |

**Not known until you deploy:** anything about Runtime itself, such as fetching the credentials from Identity and how long the first request takes there.

## Phase 0: Seeding without the save

- `backend/saved.py` goes, with the save and the `--no-save` option in `backend/seed.py`. `--yes` stays.
- `saved_tests/` stays, with its seven files: six saved results and an `agentcore.json`. Its line in `.gitignore` stays too, or the files would show up to be committed. Only the comment above it changes.
- In `backend/tests/test_seed.py`, the checks of the saved file go, and so does the test that results which can't be read aren't deleted, because that behavior goes. The other tests stay.
- `docs/PROCESS.md` and `docs/STATUS.md` stop mentioning the save. The earlier plans stay as they were written.

- [x] Tests: a reset asks first, starts again and writes no file, and any other answer deletes nothing
- [x] Tests: `--yes` doesn't ask, `--no-save` is refused as unknown, and a reset still works on tables from an earlier version
- [x] Nothing in `backend/` mentions `saved_tests` but the test that a reset writes nothing there, and the folder's seven files are unchanged, by their checksums before and after
- [x] `npm run check` is green

## Phase 1: The claim approval comes back

**The graph.** `sign_off` still does nothing before its `interrupt()`. A copy that would wait ends instead. `remember` moves after the payment or the sign-off, and stays straight after a decline or a referral by the agent.

**`resume_claim`.** Before it answers, it reads the claim from the app and its thread's state, and refuses with the reason if there is no interrupt waiting. It uses the current version, where today it takes whichever graph was built first, because after a send back the graph calls the model again. The work runs beside anything else and outside any run.

**The sign-off.** It moves the claim on with an update that names the status it expects, and only the caller whose update changed a row goes on. It commits, gives its connection back, and then asks the agent. A failed or timed-out call logs a warning.

- [x] Tests: an approval over the limit, and a payment the Gateway refused, each pause with their place saved
- [x] Tests: a copy over the limit ends without a pause, leaves no thread behind, and scores as it does today
- [x] Tests: a resume after a sign-off ends the work and saves the claim to a stand-in memory once, and nothing is saved before the sign-off
- [x] Tests: `resume_claim` refuses a claim that isn't paused, has ended or has nothing saved, without calling the model
- [x] Tests: two sign-offs at the same moment pay once, and a sign-off answers with the claim when the call to the agent fails or times out
- [x] `docs/STATUS.md` lists the known gap: a claim whose sign-off never reached the agent isn't saved to memory
- [x] `npm run check` is green

## Phase 2: Sign off or send back

**The app.**

- A new status, `sent_back`, and a table of the decisions sent back, each with its note, who sent it back and when. A claim carries the list. The text the model and the security check read leaves it out.
- `send_back_claim`, for handlers, moves the claim with the same kind of update as the sign-off, so only one of the two can happen. In one transaction it keeps the decision, clears it and its calculation, and records the note as a step of a new kind. A new approval therefore needs a new calculation.
- `take_claim`, for the agent's key, moves a claim from sent back to in progress, for the first caller only. It also refuses a claim in progress whose resume was heard from in the last five minutes.
- `claim_heard`, for the agent's key, is the resume's word every minute.
- `start_claim` takes only a waiting claim, with the same kind of update. A claim agent that loses to another skips the claim, where today the refusal would count as a failed attempt.

**The agent.** `sign_off` gives the graph the note as a message from the handler, sets the count of model calls back to zero and goes to the agent. The message's wording, with how to treat the note, is in the agent's code. A resume goes through the dispatcher's own path for claims outside a run, so it waits for a busy provider as a dispatch does.

**Three cases the brief doesn't cover:**

- **A handler is quicker than the agent.** A claim shows as waiting for sign-off a few seconds before its graph pauses, since the agent still writes its closing reply. If it's sent back in that time, the resume is refused, the graph pauses all the same, and the next dispatch gives it the note.
- **The work after a note fails.** A failed attempt starts again on a new thread, which would lose the note. The new attempt's first message carries every note on the claim.
- **A claim moves on while its earlier work is ending.** An attempt puts a claim back in the queue only if it failed itself, so it can't undo a resume that has just started in another session.

**The page.** Send back sits beside Sign off, with a required note of up to 1,000 characters. Each decision sent back shows with its note under the current one. A sent-back claim says that the next dispatch will work it if the agent hasn't started. The queue and a dispatch's summary show the new status.

**The instructions.** `claim.md` changes only its line that a decision "can't be changed afterwards".

- [x] Tests: a send back is refused for a copy, a claim that isn't waiting (409), a handler who can't sign it off (403), and a note that is empty or too long (422)
- [x] Tests: a sign-off and a send back at the same moment, where one goes through and the other gets a 409
- [x] Tests: the decision is kept with its note, and a claim can be sent back twice
- [x] Tests: the resume and a dispatch both ask for a sent-back claim, and one gets it
- [x] Tests: a dispatch started during a resume leaves its claim alone, and takes it once the resume has been quiet for five minutes
- [x] Tests: after a note, a new decision within the limit is paid, one over it waits again, and an approval without a new calculation is refused
- [x] Tests: the model gets the note once, with the handler's name and how to treat it, and has its 30 calls again
- [x] Tests: a send back the agent never received is worked by the next dispatch, with the note
- [x] Tests: each of the three cases above
- [x] Tests: the agent's API document still has exactly its six operations, and the new ones are in `ACCESS`
- [x] End to end: a claim is sent back on its page, which shows the decision, the note and who sent it
- [x] `npm run check` is green, and `SPEC.md` describes the send back

## Phase 3: The agent as an AgentCore app

**The modules.** `agent/service.py` goes. In its place:

- `agent/entrypoint.py`: the AgentCore app, the payloads, the key and getting ready.
- `agent/work.py`: the work itself, each piece on a thread of its own and registered as an async task until it ends, however it ends.
- `agent/identity.py`: AgentCore Identity, as a new outside service gets a module of its own.

**A request.** The entrypoint checks the key, then the payload, then gets ready, then runs the operation. The operations are `start_dispatch`, `start_evaluation`, `start_round`, `decide_proposal`, `resume_claim` and `health`. Phase 4 replaces the four that start work. The health check skips the key but still gets ready.

**Getting ready.** Once in a process, behind a lock: on Runtime, reseed the random numbers and fetch the credentials. Then check the key, open the pool, and stop the runs and rounds left running, until phase 4 takes that out. A failure answers that request with the error, and the next one tries again.

**The app's side.** `backend/agent_service.py` stays the one module that reaches the agent, by HTTP or, with `UNDERCOVER_AGENT_RUNTIME` set, by boto3. Each call ends in one of four ways:

| What happened | The handler gets |
| --- | --- |
| Accepted | What they get today |
| Refused | A 409 with the agent's reason |
| Not taken: never sent, never connected, or an error answer | A 503 that says the agent couldn't take it |
| Unknown: a timeout, or an answer cut off | A 504 that says to reload the page to see whether it went through |

**The rest.** The checkpoint pool prepares no statements. `npm run dev` serves the agent on 8080 with reload. `npm run seed` looks for it there, at `/ping`. The `runtime` group is `bedrock-agentcore`, `boto3`, `httpx`, `langchain`, `langchain-openai`, `langfuse`, `langgraph-checkpoint-aws`, `langgraph-checkpoint-postgres`, `mcp`, `psycopg-pool` and `psycopg[binary]`. `boto3` joins `server`. Ruff, pyright and the pre-commit hook cover `runtime/`. The end-to-end stand-in moves to `/invocations` and `/ping`.

- [x] Tests, through Starlette's `TestClient`: importing the agent opens nothing and starts no thread
- [x] Tests: with stand-ins for Identity, the first request on Runtime fetches each credential once, and a failure is tried again by the next request
- [x] Tests: each operation accepts work and refuses it, and an unknown operation, a missing or wrong input, or a payload that isn't an object gets a 400 that says what is wrong
- [x] Tests: the ping is busy during work, and healthy after it finishes or fails
- [x] Tests: no key and a wrong key get a 401 off Runtime and go through on it, and the health check needs none
- [x] Tests, on both of the app's routes: the payload, an acceptance, a refusal, a failed connection, an error answer, a timeout and a cut-off answer. The laptop route sends the key, and the Runtime route a new session id of at least 33 characters, no key and one attempt
- [x] Tests: missing AWS credentials count as not taken
- [x] `npm run check:runtime` imports `runtime.main` with only the `runtime` group, and is part of `npm run check`
- [x] With `npm run dev` stopped, `uv run --env-file .env --isolated --only-group runtime python -m runtime.main` answers `{"operation": "health"}` with `{"healthy": true}`. It opens the pool on Supabase and changes no claims, but it would mark any run left running as stopped
- [x] `npm run check` is green

## Phase 4: The app keeps one run at a time

**Starting work.** In a short transaction, the app updates its one-row lock table, stops any work that has gone quiet, refuses with a 409 if something is still going, and creates the run or the round, or records the review. It commits, gives the connection back, and asks the agent for `work_run`, `work_round` or `carry_round_on`. As now, a second round is also refused while one waits for a handler's review.

**When the agent didn't take it,** the app undoes it: the run or the round is stopped with the reason, or the review is cleared. Approving a proposal saves a new version or recipe straight away, so clearing that review deletes it too. No run can have used it yet. After a timeout, nothing is undone.

**Going quiet.** Runs and rounds get the time they were last heard from, set when they start or a review is recorded, and runs get a reason for stopping. While it works, the agent tells the app every minute, and a round's word covers its evaluation. After five minutes without it, the next start marks the work "The agent stopped answering". If the agent comes back, after a laptop's sleep for example, the app tells it the run has stopped, and it starts no more claims.

**What goes.** `OneAtATime`, `stop_open_runs`, `create_round` and `record_proposal_decision` as the agent's operations, and stopping everything when the agent gets ready. `create_run` stays for a round's evaluations only. A failure stops its own run or round by id, and stopping a round stops its running evaluation. The agent refuses a run that isn't running and a round that isn't open.

**The end-to-end tests.** They share one database, so two files starting work at once would now refuse each other. They run one file at a time, and each test ends the work it started, through the app's address and with the key, as the agent would. (This plan first had the stand-in do that, but then a test couldn't look at work while it was going.)

- [x] Tests: a second start is refused, naming what is going, during a dispatch, an evaluation and a working round, and allowed while a round waits for a review
- [x] Tests: of two starts at the same moment, one goes through
- [x] Tests: work quiet for five minutes is stopped with its reason at the next start, a round with its evaluation, and an evaluation is never stopped without its round
- [x] Tests: a start the agent didn't take is stopped with the reason, and the next start goes through
- [x] Tests: a review the agent didn't take is cleared, its new version or recipe is gone, and the proposal can be reviewed again
- [x] Tests: a timeout leaves the run, the round or the review as it is
- [x] Tests: a failed run stops only itself, and a run the app has stopped starts no more claims
- [x] Tests: a resume runs beside a dispatch
- [x] Tests: each start uses one database connection at a time, and holds none while it waits for the agent
- [x] End to end: the app creates the runs, rounds and reviews, and the dashboard shows why a run or a round stopped
- [x] `npm run check` is green, and `SPEC.md`, `TECH_STACK.md` with its Deployment section, `PROCESS.md`, `CODE_STANDARDS.md` and `STATUS.md` describe the product as it now is

## The live checks

On Supabase with the default model, on the direct route with memory off, after one `npm run seed`, once you've agreed to it. With `npm run dev` running:

- [x] A dispatch at N=25 works the queue, and starting another while it runs is refused on the dashboard
- [x] Dana sends one claim over the limit back with a note. The agent decides it again, and the page shows both decisions and the note, checked through the Playwright MCP server
- [x] Dana signs off another. It is paid, and the agent's work on it ends
- [x] An evaluation of the evaluation set's five `tiny` claims
- [x] `runtime/main.py` answers the health check on the laptop, with `npm run dev` stopped
- [x] `npm run check` is green without `.env`, in a git worktree of the commit, so your `.env` isn't touched
- [x] `STATUS.md` records the results and what they spent

The last run like this cost $0.05 for the models, so I expect less than $0.15. You'll need to type Dana's password in the browser.

## Risks

- **The first request may take longer than 10 seconds on the laptop.** Getting ready opens the pool and checks the checkpoint tables on Supabase, at 250 to 560 ms a round trip. The work would still start, but the handler would be told to reload the page. I'll measure it in phase 3, and tell you if it's a problem.
- **A reload ends the agent's work.** The brief asks for reload in `npm run dev`, so saving a file in `agent/` during a dispatch stops it, and new starts are refused for up to five minutes.
- **The lock is tested on SQLite only.** The live checks on Supabase try a second start by hand, which is not the same as two at one moment.
- **A note could talk the agent into a wrong payout.** The message tells it to check the note against the wording and the manual, and anything over the limit still waits for a sign-off. A payout within the limit is paid without one, as today.
- **`boto3` makes the app's package bigger.** It is 20.2 MB zipped now. I'll measure it in phase 3 against Lambda's 50 MB limit for a direct upload.

## Not in this plan

A Runtime session for each claim, Langfuse on Runtime, and stopping a session from the dashboard, as the brief says. Deploying is the lab's job.
