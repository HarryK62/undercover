import type { APIRequestContext } from "@playwright/test";
import { expect } from "@playwright/test";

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

/** What the backend asks of the agent once a handler has acted. */
export async function askedBy(
  request: APIRequestContext,
  act: () => Promise<void>,
): Promise<{ operation: string } & Record<string, number>> {
  const before = (await received(request)).length;
  await act();
  await expect
    .poll(async () => (await received(request)).length)
    .toBeGreaterThan(before);
  return (await received(request))[before] as Awaited<
    ReturnType<typeof askedBy>
  >;
}

/** End a run, as the agent does. The stand-in does no work of its own. */
export async function endRun(
  request: APIRequestContext,
  runId: number,
  status: "finished" | "stopped",
  reason: string | null = null,
) {
  const reply = await request.post(`/api/runs/${String(runId)}/finish`, {
    data: { status, reason },
  });
  expect(reply.ok(), await reply.text()).toBe(true);
}
