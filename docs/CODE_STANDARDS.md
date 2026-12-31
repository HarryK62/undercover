# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.
7. One module for each way out: the claim agent's own calls to the backend are in `agent/api.py`, its tools and its payment go through `agent/gateway.py` or `agent/direct.py`, one for each route, every MCP call, to the Gateway or the context layer, is in `agent/mcp_client.py`, the Copilot's lookups through `MultiServerMCPClient` are in `agent/copilot_context.py`, the customers' and the handlers' memories are in `agent/memory.py`, the calls to the backend from the improver are in `agent/improver_api.py` and from the Copilot in `agent/copilot_api.py`, every call to the agent from the backend is in `backend/agent_service.py`, on either route, and every one to the Copilot in `backend/copilot_service.py`, AgentCore Identity is in `agent/identity.py`, every call to the judge is in `backend/judge.py`, and the dashboard's Supabase client is in `dashboard/src/auth.ts`. A new outside service gets a module of its own.
8. The agent has fifteen parts: `api.py`, `direct.py`, `gateway.py`, `mcp_client.py`, `memory.py`, `tools.py`, `check.py`, `harness.py`, `dispatcher.py`, `improver.py`, `improver_api.py`, `work.py`, `identity.py`, `requests.py` and `entrypoint.py`. The Copilot, beside it in `agent/`, is a part of its own with six: `copilot.py`, `copilot_tools.py`, `copilot_context.py`, `copilot_api.py`, `copilot_work.py` and `copilot_entrypoint.py`. Rules that must hold live in code or the backend, not in a prompt.
9. Instructions for an agent state goals and what it has to work from, not a list of steps. The improver's recipe is data it follows, so it may be one.
10. The files in `context/` other than its code belong to data governance: never change their content. Only the context layer reads them, and seeding.
