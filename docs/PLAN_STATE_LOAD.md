# Plan: load a claim's checkpoint once per resume

When the agent carries on with a claim, `carry_on` loads the thread's state with `get_state` to choose how to start, and then `invoke` loads it again. On Supabase a load is about three round trips (the checkpoint, then two queries for the messages, which LangGraph 1.2 keeps as deltas), so the first load costs about 0.75 seconds on every resume. This plan has `carry_on` choose its start from the claim alone, so the state is loaded once, by `invoke`.

The sign-off time is left as it is: this plan sets no timing target, measures no sign-off on Supabase, and leaves the timings and the unmet criteria in `docs/PLAN_DURABLE.md`, `docs/PLAN_ROUND_TRIPS.md` and `docs/STATUS.md` unchanged. Its criteria count checkpoint loads instead.

## What LangGraph does

Tried locally with LangGraph 1.2.12 and `InMemorySaver`, on a small graph that pauses with `interrupt()`:

| Started with | On a thread that is | What happened |
| --- | --- | --- |
| `Command(resume=...)` | paused | Carries on past the pause, as now |
| `Command(resume=...)` | stopped partway, after the pause | Carries on from where it stopped; the resume value is unused |
| `Command(resume=...)` | finished | Runs nothing |
| `None` | stopped partway | Carries on from where it stopped, as now |
| `None` | empty | Raises `EmptyInputError` before running or saving anything |

So a resume with the sign-off is safe whether the thread is still paused, was stopped after the pause, or has finished.

## Approach

`carry_on(claim, graph)` chooses how to start from the claim it is given, and calls `invoke` once:

- **A claim with a sign-off** resumes its thread with the sign-off and the payout, as it does now. If the thread was stopped after the pause, for example in `pay`, it carries on from there, and the backend treats a second payment as done.
- **A claim without one** carries on with `None`, from its last saved step.
- **A claim with nothing saved** can only be one stopped between `start_claim` and the graph's first checkpoint, a gap of one backend call. `invoke` raises `EmptyInputError` without running or saving anything, and `carry_on` starts the thread afresh, as `get_state` finding nothing does now. That costs a second load, on this path only.
- **A claim with no thread**, one left for a handler and then signed off, gets its `-sign-off` thread, which never pauses, so it is started like a claim without a sign-off: it carries on with `None` if a stopped try left steps there, and otherwise starts afresh after the `EmptyInputError`, which costs a second load on this rare path. (Changed while building: the plan first started such a thread afresh every time, but fresh input on a thread stopped in `pay` makes LangGraph drop the pending `pay` and start again at `begin`, which finds the claim paid and ends, so the payment step was never recorded. The phase 1 test caught it.)

`work_claim` already knows when it has just started a claim on a new thread, so it starts that thread afresh directly, without the `EmptyInputError` round. The code splits into `carry_on`, which chooses the start, and a small `run_thread(claim, graph, start)` that makes the one `invoke` in a fresh context, as now.

No new dependencies, and no backend or dashboard changes.

## Phases

### Phase 1: one load per resume

- [x] A test counts the checkpointer's `get_tuple` calls on a sign-off resumed through the service, with a counting `InMemorySaver`: 1, where today there are 2. `get_state` isn't called.
- [x] A test resumes a claim that was stopped in `pay` after its sign-off, with the sign-off: it is paid once, with one payment step.
- [x] A test carries on with a claim that `start_claim` started but whose thread has nothing saved: the claim is worked from the start in the same attempt, and its attempts stay at 1.
- [x] A test of a claim left for a handler, signed off, with steps already saved on its `-sign-off` thread: it is paid once, and the model isn't called.
- [x] Every existing test passes unchanged, including the stopped claim that carries on from its last step, the sign-off resumed through the service, the CLI paying a sign-off the service missed, and a stopped run finished by the next.
- [x] `npm run check` passes.

### Phase 2: the documents, and a check on Supabase

With your go-ahead (see the open question), I check the new start on Supabase's `PostgresSaver` with the stub model, without a reseed. I run `agent/tests/stubs.py`'s stub on two waiting claims from the scratchpad, as for the earlier restart check. CLM-1024 approved over the limit, signed off through the API and paid once. CLM-1023 stopped after its first steps, then carried on in a second process on the same thread at attempt 1.

- [x] If the check runs: both claims end as described, each with one decision and at most one payment. Ran, with your go-ahead: CLM-1024 paid once by the service with one payment step; CLM-1023 carried on at attempt 1 on thread `CLM-1023-1-f33880`, from its last saved step.
- [x] `docs/STATUS.md` and `docs/TECH_STACK.md` say a resume loads the checkpoint once and chooses its start from the claim. Their timings stay as they are.
- [x] `npm run check` passes without `.env`, in a git worktree of the commit.

## Open questions

- **The check on Supabase leaves stub decisions in the queue.** CLM-1023 and CLM-1024 would stay decided by the stub, not the real model, until the next reseed, and a real run would skip them. The tests cover every start with `InMemorySaver`, and `PostgresSaver` runs through the same LangGraph loop, so the check is a belt-and-braces one. I'd run it; tell me if you'd rather skip it or reseed afterwards.
- **The state is still loaded in full.** `invoke` loads the messages as well as the checkpoint, though `sign_off` and `pay` don't need them. Avoiding that would mean keeping the messages out of the claim graph's checkpoint, which is a bigger change than this one.
