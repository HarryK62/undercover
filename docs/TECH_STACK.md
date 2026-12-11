# Tech stack

- `backend/`: FastAPI and SQLite. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: the UnderCover Agent, built on LangChain's `create_agent` on OpenRouter, with no other agent framework. It reaches claims, the documents and its instructions only through the backend's API. It is two agents:
  - the queue agent (`agent/queue.py`, entry point `run_queue(cap, thread_id)`), which plans the run as a to-do list stored in the backend and hands each claim to a claim agent through its `work_claim` tool;
  - the claim agent (`agent/main.py`, entry point `run(claim_id, thread_id)`), which works one claim on a fresh thread and looks up the sections of the policy wording and the claims manual it needs.
  Both use LangChain's `ModelRetryMiddleware` and `ToolRetryMiddleware`; the claim agent also uses `ModelCallLimitMiddleware`, and the queue agent a middleware of our own that sends it back to work claims it missed. They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
