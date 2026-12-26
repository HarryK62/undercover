# Plan: fewer round trips to Supabase when a sign-off is paid

On Supabase, a claim signed off on the dashboard is paid 14 to 19 seconds later, against the five seconds `docs/PLAN_DURABLE.md` asked for. This plan cuts the round trips to Supabase between a sign-off and its payment, from about 55 to about 14, so the payment follows the sign-off in about 3.5 seconds. It also makes the claim page poll every 500 ms while a signed-off claim waits for its payment. With the connection ping kept, as you decided, I expect the page to show the payment about 5.5 seconds after the click: much nearer the five seconds, but probably not under them.

## Where the time goes

Measured on Supabase from here, read only, on 26 December 2026:

| What | Time |
| --- | --- |
| One round trip | about 250 ms |
| One query, with the pool's ping and a transaction, as the backend runs every request today | 1,021 ms (4 round trips) |
| The same query without the ping | 751 ms (3) |
| The same query in autocommit, without the ping | 249 ms (1) |
| `build_claim`, as `get_claim` runs it today | 2,048 ms (8) |

So every request pays a ping, a `BEGIN` and a `COMMIT`, reads included, and a claim is read with four or five queries (the claim, its decision, payment and sign-off, and the company settings for the limit).

Counted locally, a sign-off and its payment take these requests and statements:

| Step | Backend requests | Round trips today | After this plan |
| --- | --- | --- | --- |
| The sign-off request, after it saves the sign-off | the rest of `sign_off` (update, commit, then four queries in a new transaction for its reply) | about 8 | 2 |
| The service and the graph reading the claim | 5 × `get_claim` (the service, `work_claim`, `carry_on`, the `sign_off` node running again on resume, the `pay` node) | about 35 | 2 (one `get_claim`) |
| The checkpointer | `get_state`, the resume's `get_tuple`, and the writes after `sign_off` | about 4 | about 4 |
| The payment, up to its commit | `pay_claim`: ping, `BEGIN`, 7 statements, `COMMIT` | about 8 | 6 |
| **From sign-off to payment** | | **about 55 (14 s measured)** | **about 14 (3.5 s)** |

The first sign-off after `npm run dev` starts also waits while the service builds its graph, opens its pool and checks the checkpoint tables, which is why it took 18 to 19 seconds rather than 14.

## Approach

- **One query for a claim.** `build_claim` reads the claim with its decision, payment and sign-off, and the approval limit from the company settings, in one `SELECT` with outer joins and a scalar subquery, as `list_claims` already does for the queue. Every operation that returns a claim gets this for free.
- **Reads without a transaction.** The `GET` operations take their connection in autocommit, so a read is the ping and its one query. Writes keep their transaction. A claim read is one statement, so it can't see half of a write; a read of two statements, such as `list_steps`, could see a step land between them, which does no harm on these screens.
- **Writes reply from what they know.** `sign_off` and `pay_claim` check the claim from that one row, make their change, and build their reply from the row and the change, without reading the claim again. `sign_off` still commits before it tells the agent's service.
- **One claim read on resume.** `carry_on` takes the claim rather than its id. A new `continue_claim(claim, graph)` holds `work_claim`'s failure handling and outcome line. `work_claim` reads the claim once (or uses what `start_claim` returns) and calls it, and the service hands on the claim it has already read. The resume value carries the payout along with the sign-off. The `sign_off` node no longer reads the claim: it pauses with just the claim id, and returns the handler and the payout into `ClaimState`. The `pay` node pays the payout from the state when it's there, and reads the claim only when it isn't, as on the way straight to `pay` for an approval under the limit. The graph keeps its shape, so a thread paused before this change resumes as before.
- **The service warms up when it starts.** It builds the graph in a background thread at startup, so the first sign-off doesn't wait for the pool and the checkpoint tables. It still starts when Supabase or the backend is down, and if building fails, the first resume tries again.
- **The claim page polls every 500 ms while a signed-off claim waits for its payment**, that is, while the claim has a sign-off and no payment, and every 2 seconds otherwise, as now. It stops polling once the claim is paid and the payment step is shown, as now. A read is then the ping and one query, so the faster poll costs Supabase two round trips for the claim and three for its steps every half second, for the few seconds before the payment.
- **The ping stays**, as you decided: every request still checks its connection first, so a connection Supabase's pooler has closed while idle is replaced rather than failing a request. It costs a round trip a request, about a second from the click to the page showing the payment.

No new dependencies.

## Phases

### Phase 1: one query for a claim, and reads without a transaction

Build the joined read, autocommit reads, and the replies of `sign_off` and `pay_claim` from what they know.

- [x] A new `backend/tests/test_round_trips.py` counts the statements and transactions of each request through SQLAlchemy's events, and passes: `get_claim` makes 1 statement and no transaction; `sign_off` makes 4 (the claim, the handler, the sign-off, the status) in one transaction; `pay_claim` makes 3 (the claim, the payment, the status) in one; a repeat payment makes 1.
- [x] Every existing backend test passes unchanged.
- [x] With `npm run dev` on Supabase, the median of five `GET /api/claims/CLM-1011` is under 600 ms, from 1.5 to 2 s. Measured: 517 ms.
- [x] `npm run check` passes.

### Phase 2: one claim read on resume

Build `continue_claim`, `carry_on` on a claim, the payout in the resume value and the state, and the service handing on its claim.

- [x] A test of a sign-off resumed through the service shows these backend calls, in order: `GET` the claim, `POST` the payment, `POST` the payment step, `GET` the claim for the outcome. Today there are five `GET`s before the payment.
- [x] A test pauses a held claim with the interrupt value `{"claim_id": ...}` and the thread waiting at `sign_off`. This replaces the assertion in `test_a_payout_over_the_limit_pauses_for_a_sign_off` that the value carries the payout, since the payout now comes with the resume.
- [x] An approval under the limit, which reaches `pay` with no payout in the state, is paid once with the payout `pay` reads. (Changed while building: a thread paused before this change is saved exactly as one paused after it, since the old `sign_off` node wrote nothing before it paused, and the payout now comes with the resume either way. Only the interrupt value differs. Phase 4 checks a real one, CLM-1011.)
- [x] Every other agent test passes, including the CLI paying a sign-off the service missed. (Changed while building: the three service tests that stood in for `work_claim` now stand in for `continue_claim`, which takes the claim the service read, and one test passes `carry_on` the claim rather than its id. Their assertions are unchanged.)
- [x] `npm run check` passes.

### Phase 3: no waiting after a sign-off

Build the service's warm-up and the claim page's faster poll.

- [x] A vitest test signs off a claim and finds the page reading the claim again after 500 ms, and again 500 ms later, while the claim is in progress with a sign-off and no payment. Once the payment and its step come back, polling stops.
- [x] The existing vitest tests pass unchanged, including the claim page polling every 2 seconds while the agent works an unsigned claim (`CLAIM_POLL_MS`).
- [x] A test starts the service and finds the graph being built in the background, with `/health` answering before the build finishes.
- [x] A test fails the first build, and the next resume builds the graph and pays the claim.
- [x] `npm run check` passes.

### Phase 4: a live run on Supabase, and the documents

CLM-1011 is still waiting for sign-off on Supabase from the last run, on a thread paused before this change. I sign it off first. Then, with your go-ahead, I reseed, run `uv run -m agent --cap 5` on the default model (cents; the last two runs held CLM-1008 and CLM-1011), and sign off the claims it holds. I time each sign-off with a script in the scratchpad that signs off through the API and reads the claim every 100 ms until it is paid.

- [x] CLM-1011, paused before this change, is paid once after its sign-off, with the handler and the time.
- [ ] From the start of the sign-off request to the payment showing on `get_claim` takes 4 seconds or less, both for the first sign-off after `npm run dev` starts and for a later one. Today it is 14 to 19 seconds.
  Not met: 7.0 seconds for CLM-1011, the first sign-off after a start, and 7.0 for CLM-1008, the first after the next start, from 14 to 19. I didn't time a later one with the script; the dashboard sign-off below was the later one. The 4 seconds was wrong by the plan's own numbers, which put 3.5 seconds after the sign-off is saved, about 1.25 seconds into the request. And the plan undercounted the checkpointer: loading a thread's state is about 3 round trips (the checkpoint, then two for the messages, which this LangGraph version stores as deltas), and a resume loads it twice, once in `get_state` and once in the resume itself. The first use of each query on a pooled connection also costs a round trip more, since `prepare_threshold=0` has psycopg prepare every statement first.
- [ ] Signed off on the dashboard through the Playwright MCP server, the claim shows as paid with the handler and the time within 6 seconds of the click. I report the time I measure; I expect about 5.5 seconds.
  Not met: 6.7 seconds for CLM-1011 on the second run, timed in the browser from the click; the sign-off itself showed after 2.9 seconds.
- [x] `pg_stat_activity` for `postgres` stays at 12 or below during the run.
- [x] `docs/STATUS.md` has the new timings in "Last run", `docs/TECH_STACK.md` says reads run in autocommit and a claim is one query, the claim page's faster poll is in the dashboard's description, and the five-second note in `docs/PLAN_DURABLE.md` has the new numbers.
- [x] `npm run check` passes without `.env`, in a git worktree of the commit.

## Open questions

- **Five seconds from the click is probably still missed, by about half a second.** With the ping kept, the click to the payment showing on the page is about 5.5 seconds: about 1.25 seconds until the sign-off is saved, 3.5 more until the payment is committed, and up to half a second for the next poll, plus its own read. The remaining ways to go under five are dropping the ping (about a second) and a Supabase region nearer here (every round trip shorter). Neither is in this plan.
- **Recording a step is out of scope.** `record_step` reads the claim and then inserts the step, in a transaction: 5 round trips for every step of every claim. One insert, with the foreign key catching an unknown claim, would make whole runs faster, but it isn't on the way to the payment, so I've left it out.
