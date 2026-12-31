# Process

`uv sync` and `npm install` at the repo root install everything, including a git pre-commit hook. `npm run dev` starts the backend (port 8000), the agent (port 8080, which Lab 1's `agentcore dev` uses too, so stop that first), the Copilot (port 8081), the context layer (port 8006) and the dashboard (port 5173). It needs `.env`, which points the backend and the agent at Supabase. `npm run seed` drops our tables on Supabase and loads them again from `data/` and `context/`, which starts the queue again, clears the agent's checkpoints and the Copilot's conversations, and takes the configuration, the recipe and the settings back to version 1 with no rounds. It keeps nothing, so it asks first. Stop `npm run dev` before it, or it refuses, and start it again afterwards, as the backend keeps the policies and documents in memory and the agent keeps the versions it has loaded. The agent reloads when a file in `agent/` changes, which ends any work it is doing, and new work can't start until that has been quiet for five minutes. The Copilot reloads too, and a conversation whose turn it ended takes no new message until 20 minutes after the turn started.

`npm run build` builds the dashboard into `dashboard/dist`, which the backend then serves at http://127.0.0.1:8000.

`npm run check` runs every check:

- Python: ruff (lint and format), pyright, and pytest with 80% coverage
- TypeScript: ESLint, Prettier, tsc, and vitest with 80% coverage
- Playwright end-to-end tests
- The backend's import with only the `server` group's packages, as on a server (`npm run check:server`)
- The context layer's import with only the `context` group's packages, as on Lambda (`npm run check:context`)
- The two files Runtime starts, with only the `runtime` group's packages (`npm run check:runtime`)

The pre-commit hook runs the format, lint, type and unit test checks on every commit.

## Planning

When asked to plan, as in "Please plan the pilot", write the plan to `docs/PLAN.md` and write no code.

- Split the work into phases, usually 5 or 6, each building on the last.
- Give each phase detailed success criteria that you can verify yourself: tests that pass, commands and their output, API calls and their responses, and pages you check in the browser with the Playwright MCP server. Write each one as a checkbox.
- Then stop and wait until you are asked to implement the plan.

## Implementing

When asked to implement the plan, as in "Please implement the plan for the pilot", build every phase in order without stopping. For each phase:

1. Build it, with tests.
2. Check every success criterion and fix whatever fails.
3. Tick off its criteria in `docs/PLAN.md` and update `docs/STATUS.md`.
4. Commit. The pre-commit hook runs the checks; if it fails, fix the problem and commit again.

When the last phase is done, run `npm run check` and report the results.

## Rules

- Add tests with each change. Tests never call a model, the judge or Supabase Auth; use a stub or a stand-in.
- Outside a plan, commit each change once you have checked it.
- Run `npm run check` before you hand work over.
- Never use `git commit --no-verify`.
- Never lower a threshold, turn off a rule or exclude a file to get a green run. If a rule looks wrong, stop and ask.
- Keep `docs/STATUS.md` up to date.
- Never push.
- For a live check with the real model, dispatch the queue from the queue page, or start an evaluation of the five `tiny` claims from the Scoreboard, which works copies and needs no reseed. Only use the whole set when the change calls for it. A round of improvement runs up to six whole evaluations, so start one only to check the improver. Its spending limit is on the Settings page.
- Don't open `data/evals/` unless you're asked to.
- Everything must work on Windows: write `package.json` scripts as `uv run` commands or `.mjs` files.
