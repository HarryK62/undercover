import { decide } from "./decide";
import { askedBy, endRun } from "./agent";
import { expect, test } from "./test";

test("a dispatch that stops says why, and another can start", async ({
  page,
  request,
}) => {
  await page.goto("/");
  await page.getByLabel("Claim agents at once").fill("5");
  const { operation, run_id: id } = await askedBy(request, () =>
    page.getByRole("button", { name: "Start a dispatch" }).click(),
  );
  expect(operation).toBe("work_run");
  const run = await request.get(`/api/runs/${String(id)}`);
  expect(await run.json()).toMatchObject({
    kind: "dispatch",
    agents: 5,
    status: "running",
  });

  await expect(page.getByText("Current dispatch")).toBeVisible();
  const refusal = page.getByText(/^A dispatch is already running\./);
  await page.getByRole("button", { name: "Start a dispatch" }).click();
  await expect(refusal).toBeVisible();
  await page.goto("/#/scoreboard");
  await page.getByRole("button", { name: "Start an evaluation" }).click();
  await expect(refusal).toBeVisible();

  await page.goto("/");
  await endRun(request, id, "stopped", "The agent failed (ValueError).");
  await expect(page.getByText("Last dispatch")).toBeVisible();
  await expect(page.getByText("The agent failed (ValueError).")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Start a dispatch" }),
  ).toBeEnabled();
});

test("the queue follows a dispatch to its summary", async ({
  page,
  request,
}) => {
  await page.goto("/");
  const run = await askedBy(request, () =>
    page.getByRole("button", { name: "Start a dispatch" }).click(),
  );
  await expect(page.getByText("Current dispatch")).toBeVisible();
  const claims = page.getByRole("list", { name: "The dispatch's claims" });
  const worked = claims.getByRole("listitem").filter({ hasText: "CLM-1005" });
  await expect(worked).toContainText("Waiting");

  const claim = "/api/claims/CLM-1005";
  await request.post(`${claim}/start`, { data: { run_id: null } });
  await request.post(`${claim}/model-calls`, {
    data: {
      run_id: run.run_id,
      input_tokens: 900,
      output_tokens: 60,
      cost: 0.0021,
      seconds: 3,
      steps: [{ kind: "reply", content: "Declined.", sources: [] }],
    },
  });
  await decide(request, claim, {
    decision: "decline",
    payout: 0,
    reason: "Not covered.",
    section: "5. Baggage and Personal Effects",
  });
  await expect(worked).toContainText("Decided");
  await expect(worked).toContainText("$0.0021");

  await endRun(request, run.run_id, "finished");
  await expect(page.getByText("Last dispatch")).toBeVisible();
  await expect(page.getByText(/1 declined/)).toBeVisible();
});
