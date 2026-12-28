import { expect, test } from "@playwright/test";
import { AGENT } from "./agent";

test("starting a dispatch reaches the agent with N", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").fill("5");
  await page.getByRole("button", { name: "Start a dispatch" }).click();
  await expect(page.getByText("Starting…")).toBeVisible();
  await expect
    .poll(async () => {
      const received = await request.get(`${AGENT}/received`);
      return (await received.json()) as string[];
    })
    .toContain('POST /dispatches {"agents":5}');
});

test("the queue follows a dispatch to its summary", async ({
  page,
  request,
}) => {
  const run = (await (
    await request.post("/api/runs", {
      data: {
        kind: "dispatch",
        claim_set: null,
        tiny: false,
        agents: 5,
        model: "openai/gpt-6-luna",
        reasoning_effort: "low",
      },
    })
  ).json()) as { run_id: number };
  await page.goto("/");
  await expect(page.getByText("Current dispatch")).toBeVisible();
  const claims = page.getByRole("list", { name: "The dispatch's claims" });
  const worked = claims.getByRole("listitem").filter({ hasText: "CLM-1005" });
  await expect(worked).toContainText("Waiting");

  const claim = "/api/claims/CLM-1005";
  await request.post(`${claim}/start`);
  await request.post(`${claim}/model-calls`, {
    data: {
      run_id: run.run_id,
      input_tokens: 900,
      output_tokens: 60,
      cost: 0.0021,
      steps: [{ kind: "reply", content: "Declined." }],
    },
  });
  await request.post(`${claim}/decision`, {
    data: {
      decision: "decline",
      payout: 0,
      reason: "Not covered.",
      policy_section: "5. Baggage and Personal Effects",
    },
  });
  await expect(worked).toContainText("Decided");
  await expect(worked).toContainText("$0.0021");

  await request.post(`/api/runs/${String(run.run_id)}/finish`, {
    data: { status: "finished" },
  });
  await expect(page.getByText("Last dispatch")).toBeVisible();
  await expect(page.getByText(/1 declined/)).toBeVisible();
});
