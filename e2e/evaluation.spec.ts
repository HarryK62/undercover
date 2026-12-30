import { decide } from "./decide";
import type { APIRequestContext } from "@playwright/test";
import { askedBy, endRun } from "./agent";
import { expect, test } from "./test";

test("the scoreboard shows an evaluation and opens to its claims", async ({
  page,
  request,
}) => {
  await page.goto("/#/scoreboard");
  await page.getByLabel("Set").selectOption("Evaluation set");
  await page.getByLabel(/^Claims/).selectOption("tiny");
  await page.getByLabel("Claim agents at once").fill("5");
  const run = await askedBy(request, () =>
    page.getByRole("button", { name: "Start an evaluation" }).click(),
  );
  expect(run.operation).toBe("work_run");
  const created = await request.get(`/api/runs/${String(run.run_id)}`);
  expect(await created.json()).toMatchObject({
    kind: "evaluation",
    claim_set: "evaluation",
    tiny: true,
    agents: 5,
  });
  const copy = `EV${String(run.run_id)}`;
  // The handlers declined the first, approved $825 on the second and $50 on the
  // third. The other two are never decided.
  for (const [claim, decision, payout] of [
    ["CLM-1015", "approve", 2000],
    ["CLM-1021", "approve", 785],
    ["CLM-1007", "approve", 50],
  ] as const) {
    const path = `/api/claims/${copy}-${claim}`;
    await request.post(`${path}/start`, { data: { run_id: null } });
    await request.post(`${path}/model-calls`, {
      data: {
        run_id: run.run_id,
        input_tokens: 900,
        output_tokens: 60,
        cost: 0.005,
        seconds: 3,
        steps: [{ kind: "reply", content: "Done.", sources: [] }],
      },
    });
    await request.post(`${path}/work`, {
      data: {
        run_id: run.run_id,
        started_at: "2026-12-28T10:00:00+00:00",
        seconds: 20,
      },
    });
    await decide(request, path, {
      decision,
      payout,
      reason: claim === "CLM-1007" ? "The judge fails." : "The reason.",
      section: "5. Baggage and Personal Effects",
    });
  }
  await endRun(request, run.run_id, "finished");

  await page.goto("/#/scoreboard");
  const name = `Evaluation ${String(run.run_id)}`;
  const row = page.getByRole("row").filter({ hasText: name });
  // Right decisions: 1021, 1007, and 1017, which the handler referred too.
  await expect(row).toContainText("Finished");
  for (const measure of ["60%", "40%", "$2,090.00", "$0.0030", "12.0 s"]) {
    await expect(row).toContainText(measure);
  }
  // Two graded 1.85, two never decided and one the judge failed on.
  await expect(row).toContainText("0.93");

  await row.getByRole("link", { name }).click();
  const wrong = page.getByRole("row").filter({ hasText: "CLM-1015" });
  await expect(wrong).toContainText("Miss: wrong decision, costs $2,000.00");
  await expect(
    page.getByRole("row").filter({ hasText: "CLM-1021" }),
  ).toContainText("Miss: payout $40.00 out");
  await expect(wrong).toContainText("C 1.85");
  await expect(wrong).toContainText("Same grounds: yes");
  await expect(wrong).toContainText("Same section: no");
  await expect(
    page.getByRole("row").filter({ hasText: "CLM-1007" }),
  ).toContainText("Not graded");

  await wrong.getByRole("link").click();
  await expect(page.getByText("nobody signs it off")).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign off" })).toHaveCount(0);
  await page.getByRole("link", { name: `Back to evaluation` }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
});

interface RoundWork {
  sets: string[];
  version: number | null;
}

/** Post to the backend as the improver does. */
async function improver(
  request: APIRequestContext,
  path: string,
  data?: object,
) {
  const reply = await request.post(`/api/runs${path}`, { data });
  expect(reply.ok(), await reply.text()).toBe(true);
  return (await reply.json()) as Record<string, number>;
}

/** The round as the agent gets it once it has been asked to work it. */
async function roundWork(request: APIRequestContext, id: number) {
  const reply = await request.get(`/api/runs/rounds/${String(id)}`);
  expect(reply.ok(), await reply.text()).toBe(true);
  return (await reply.json()) as RoundWork;
}

async function propose(request: APIRequestContext, id: number) {
  await improver(request, `/rounds/${String(id)}/proposals`, {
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
  await page.goto("/#/improvement");
  await page.getByRole("button", { name: "Start a round" }).click();
  const { operation, round_id: id } = await askedBy(request, () =>
    page.getByRole("button", { name: "Start round" }).click(),
  );
  expect(operation).toBe("work_round");
  const waiting = page.getByRole("status");
  await expect(waiting).toHaveText(/^Evaluating the current version/);

  // The improver's part. The current version needs its scores first.
  for (const claim_set of (await roundWork(request, id)).sets) {
    const body = { claim_set, agents: 25, round_id: id };
    const run = await improver(request, "", body);
    await endRun(request, run.run_id, "finished");
  }
  await improver(request, `/rounds/${String(id)}/improving`);
  await propose(request, id);
  await expect(waiting).toHaveText("A change is waiting for approval");
  await expect(
    page.getByText("Check every exclusion before approving."),
  ).toBeVisible();

  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.getByLabel("Reason for the improver").fill("Too short.");
  const rejected = await askedBy(request, () =>
    page.getByRole("button", { name: "Reject proposal" }).click(),
  );
  expect(rejected.operation).toBe("carry_round_on");
  const review = await request.get(
    `/api/runs/rounds/${String(id)}/proposals/${String(rejected.proposal_id)}`,
  );
  expect(await review.json()).toEqual({
    decision: "rejected",
    reason: "Too short.",
  });
  await expect(waiting).toHaveText("The improver is working");

  await propose(request, id);
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  const approved = await askedBy(request, () =>
    page.getByRole("button", { name: "Approve and evaluate" }).click(),
  );
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(approved).toEqual({
    ...rejected,
    proposal_id: rejected.proposal_id + 1,
  });
  expect((await roundWork(request, id)).version).toBe(2);

  await page.getByRole("button", { name: "Stop the round" }).click();
  await page.getByRole("button", { name: "Stop round" }).click();
  await expect(page.getByText("No round is open")).toBeVisible();
  await expect(page.getByText("Stopped by Dana Whitfield.")).toBeVisible();
});
