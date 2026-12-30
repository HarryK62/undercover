import type { APIRequestContext } from "@playwright/test";

// The key the agent's side sends the tests' backend, and the backend the agent.
export const API_KEY = "the-e2e-tests-api-key";
// Where the e2e tests' stand-in for the agent listens.
export const AGENT_PORT = 8003;
export const AGENT = `http://127.0.0.1:${String(AGENT_PORT)}`;

/** What the backend has asked the agent for, as an operation with its inputs. */
export async function received(request: APIRequestContext): Promise<object[]> {
  const reply = await request.get(`${AGENT}/received`);
  return (await reply.json()) as object[];
}
