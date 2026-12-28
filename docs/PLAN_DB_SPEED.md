# Plan: fewer trips to Supabase during a run

At N=25 a claim takes 377 seconds, against 84 at N=3, and a signed-off claim is paid after 8 seconds, against the five we want. This plan cuts the backend's round trips to Supabase in a 25-claim run by about 70%, keeping to 4 connections in each process and changing nothing the claim agent sees. It comes before `docs/PLAN_IMPROVE.md`, which will run many evaluations.

## Where the time goes

Measured from here on 28 December 2026, read only:

| What | Time |
| --- | --- |
| Opening a TCP connection to Supabase (one network round trip) | 583 ms |
| One statement on an open connection | 565 ms |
| Postgres's own time to read a claim | 0.1 ms |
| A backend read of one query, with the pool's ping | 1,115 ms (2 round trips) |
| The same without the ping | 558 ms (1) |
| A transaction around one statement | 1,691 ms (3) |

So it is all distance. Postgres itself is idle. On 26 December a round trip took about 250 ms. I don't know why it has doubled.

The backend's log of the 25-claim evaluation gives the requests. The round trips are my count from the code:

| Requests | Number | Round trips now | After this plan |
| --- | --- | --- | --- |
| The policy wording and the claims manual: sections, contents, search | 495 | 1,065 | 0 |
| Policies and claim histories | 100 | 252 | 0 |
| `record_model_call` | 150 | 750 | 300 |
| `record_steps` | 139 | 278 | 139 |
| `get_claim` | 139 | 278 | 139 |
| `record_decision`, `start_claim`, `work_out_payout`, `pay_claim`, `record_work` | 108 | 617 | 364 |
| **Total** | **1,131** | **about 3,240** | **about 940** |

3,240 round trips of 560 ms over 4 connections is 454 seconds. The run took 434, so the backend's round trips explain nearly all of it. More than 40% of them read documents and records that never change while the app runs.

## Approach

- **Keep what never changes in memory.** At startup the backend loads the policy wording, the claims manual, the company settings, the plans, the policies, the customers and the handlers, and answers from memory. Only `npm run seed` changes them, and `docs/PROCESS.md` already says to stop the app for that. The claims, decisions, payments and steps are always read from the database. The handlers' decisions and the held-out claims are not loaded.
- **Ping only a connection that has been idle.** You chose to keep the ping, because Supabase's pooler closes idle connections. A connection used in the last 30 seconds is taken as good, and an older one is still pinged. That keeps the protection where it matters and drops the ping during a run.
- **`record_model_call` without a transaction.** It writes the cost and then the steps, so `BEGIN` and `COMMIT` are two of its five round trips. As two statements in autocommit, a crash between them would keep the cost and lose the steps shown for one model call. The claim's progress isn't affected, because that is in the checkpoint.
- **Writes reply from what they know.** `start_claim` and `record_decision` read the claim again to build their reply. They will build it from the row they read and the change they made, as `sign_off` and `pay_claim` do. `work_out_payout` only reads, so it needs no transaction. Decisions, payments and sign-offs keep theirs.
- **The dashboard waits for one answer before asking again.** It polls every few seconds whether or not the last request has come back, so on a busy database its requests pile up in the same queue as the agents'.

No new dependencies, tables or reseed.

## What to expect

- **The backend's share of a 25-claim run falls from about 450 to about 130 seconds** at today's 560 ms, or about 60 at 250 ms.
- **The run won't fall that far.** The agent's checkpointer has its own 4 connections, and I haven't measured it. It may be the next limit, so phase 3 measures it. Its writes are what let a claim survive a restart, so this plan leaves them alone.
- **A sign-off should be paid in about 6 seconds at 560 ms a trip, and about 3 at 250.** It takes about 14 round trips now, and three of them are pings. This plan alone meets five seconds only when a trip takes less than about 450 ms.

## Decisions

1. **The ping:** ping only connections idle for 30 seconds or more. Agreed on 28 December 2026.
2. **`record_model_call`:** no transaction. Agreed on 28 December 2026.
3. **The Supabase project stays in `eu-west-1`,** in Ireland, as this is an experiment. A project in Sydney would bring a round trip down to some tens of milliseconds, if the speed ever matters more.

## Phases

### Phase 1: what never changes, from memory

- [x] `backend/tests/test_round_trips.py` shows no statements for `get_section`, `get_contents`, `search_documents`, `get_policy`, `get_claim_history` and `list_handlers`, and one, with no transaction, for `work_out_payout`.
- [x] Those operations return the same replies as before, and every existing test of them passes with its assertions unchanged. One test in `test_payout.py` changes the company settings while the backend runs, so its setup will change them before the backend starts, and one in `test_write.py` swaps in a junior handler where the handlers are read, so it will swap one into the records in memory.
- [x] A test shows that a backend started on another database serves that database's records.
- [x] A test shows the handlers' decisions and the held-out claims are not among the records loaded.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 2: fewer round trips for each request

- [x] A test with a fake clock shows a connection used under 30 seconds ago isn't pinged and an older one is, and that a dead idle connection is replaced without failing the request.
- [x] `test_round_trips.py` shows `record_model_call` making 2 statements and no transaction, `start_claim` 2 in one transaction, and `record_decision` no second read of the claim.
- [x] `start_claim` and `record_decision` reply exactly as `get_claim` does straight afterwards, for an approval under the limit, one over it, a decline and a referral.
- [x] `vitest`: a page doesn't ask again while a request is still out, and asks again after an answer or an error.
- [x] `npm run check` passes in a worktree without `.env`.

### Phase 3: measured on Supabase

This works copies of the claims, so it needs no reseed. It should cost about $0.04.

- [x] I measure the round trip first, since every figure depends on it.
- [x] An evaluation of the evaluation set at N=25 finishes with no failed claims. I report its run time and time per claim against 434 and 377 seconds, and the time a dashboard read takes during it against 18 seconds.
- [x] An evaluation of the five `tiny` claims at N=3 gives the time per claim to compare with.
- [x] I report how many of the remaining seconds are the model, the backend and the checkpointer.
- [x] Supabase shows at most 12 connections as `postgres` during the N=25 run.
- [x] A held claim (CLM-1003 or CLM-1011) is signed off on the dashboard and paid once, and I report the time against five seconds. **It took 6 seconds, so five isn't met.**
- [ ] `docs/TECH_STACK.md` and `docs/STATUS.md` are updated, and `npm run check` passes in a worktree without `.env`.

## Risks

- **Editing seed records in Supabase by hand** would no longer show until the backend restarts.
- **The pooler could close a connection used in the last 30 seconds.** That request would fail. The agent retries network errors but not a 500 from the backend, so the claim would count a failed attempt. Nothing suggests the pooler closes connections that quickly, and phase 3 would show it.
- **The scores will vary** between evaluations. Phase 3 is about speed, but I'll report the accuracy too, in case something has changed.
