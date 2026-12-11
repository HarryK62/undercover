# Tech stack

- `backend/`: FastAPI and SQLite. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount.
- `agent/`: the UnderCover Agent, built on LangChain's `create_agent` on OpenRouter, with no other agent framework. It reaches claims, the documents and its instructions only through the backend's API. It is two agents:
  - the queue agent (entry point `run_queue(cap, llm, claim_llm)`), which plans the run as a to-do list stored in the backend and hands each claim to a claim agent through its `work_claim` tool;
  - the claim agent (entry point `work_claim(claim_id, agent)`), which works one claim from a clean start and looks up the sections of the policy wording and the claims manual it needs.
  The code is in three modules: `agent/api.py` (every backend call), `agent/tools.py` (every tool, reading its claim or run through LangChain's `context_schema` and `ToolRuntime`) and `agent/harness.py` (the model, the middleware and both agents). Both agents use LangChain's `ModelRetryMiddleware`, `ToolRetryMiddleware`, `ToolErrorMiddleware` and `ModelCallLimitMiddleware`; the claim agent also uses a middleware of our own that records its steps. They use `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
