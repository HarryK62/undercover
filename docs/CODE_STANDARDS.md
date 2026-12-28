# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One module for each way out: every call to the backend from the agent is in `agent/api.py`, every call to the agent's service from the backend is in `backend/agent_service.py`. A new outside service gets a module of its own.
8. The agent has five parts: `api.py`, `tools.py`, `harness.py`, `dispatcher.py` and `service.py`. Rules that must hold live in code or the backend, not in a prompt.
9. Instructions for an agent state goals and what it has to work from, not a list of steps.
