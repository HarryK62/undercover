import type { APIRequestContext } from "@playwright/test";
import { AGENT } from "./agent";
import { expect, test } from "./test";

/** Play the improver's part through the API, up to a proposal that waits. */
async function propose(request: APIRequestContext) {
  const post = async (path: string, data?: object) => {
    const response = await request.post(`/api/runs${path}`, { data });
    expect(response.ok(), await response.text()).toBe(true);
    return (await response.json()) as Record<string, unknown>;
  };
  const round = await post("/rounds", { handler_id: "HND-01" });
  const id = String(round.round_id);
  // The current version needs its scores first.
  for (const claim_set of round.sets as string[]) {
    const run = await post("", {
      kind: "evaluation",
      claim_set,
      tiny: false,
      agents: 25,
      round_id: round.round_id,
    });
    await post(`/${String(run.run_id)}/finish`, { status: "finished" });
  }
  await post(`/rounds/${id}/improving`);
  await post(`/rounds/${id}/proposals`, {
    kind: "change",
    instructions: "Check every exclusion before approving.",
    model: "openai/gpt-6-luna",
    reasoning_effort: "medium",
    reason: "It approves claims our handlers refer.",
  });
}

test("a handler rejects and approves the improver's proposals", async ({
  page,
  request,
}) => {
  await propose(request);
  const received = async () =>
    (await (await request.get(`${AGENT}/received`)).json()) as string[];

  await page.getByRole("link", { name: "Improvement" }).click();
  await expect(page.getByRole("status")).toHaveText(
    "A change is waiting for approval",
  );
  await expect(
    page.getByText("Check every exclusion before approving."),
  ).toBeVisible();

  // The stand-in records what it's sent and decides nothing, so the proposal
  // still waits.
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByLabel("Reason for the improver").fill("Too short.");
  await page.getByRole("button", { name: "Reject proposal" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(await received()).toContain(
    'POST /proposals/1/decision {"decision":"rejected","reason":"Too short.","handler_id":"HND-01"}',
  );

  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Approve and evaluate" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(await received()).toContain(
    'POST /proposals/1/decision {"decision":"approved","reason":null,"handler_id":"HND-01"}',
  );

  await page.getByRole("button", { name: "Stop the round" }).click();
  await page.getByRole("button", { name: "Stop round" }).click();
  await expect(page.getByText("No round is open")).toBeVisible();
  await expect(page.getByText("Stopped by Dana Whitfield.")).toBeVisible();
  await page.getByRole("button", { name: "Start a round" }).click();
  await page.getByRole("button", { name: "Start round" }).click();
  await expect.poll(received).toContain('POST /rounds {"handler_id":"HND-01"}');
});
