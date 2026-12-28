// The tests that run evaluations are in one file, so they take turns: a new evaluation
// clears the Scoreboard's form.
import type { APIRequestContext } from "@playwright/test";
import { AGENT } from "./agent";
import { expect, test } from "./test";

test("starting an evaluation reaches the agent with the set and N", async ({
  page,
  request,
}) => {
  await page.goto("/#/scoreboard");
  await page.getByLabel("Set").selectOption("Held-out set");
  await page.getByLabel(/^Claims/).selectOption("tiny");
  await page.getByLabel("Claim agents at once").fill("5");
  await page.getByRole("button", { name: "Start an evaluation" }).click();
  await expect(page.getByText("Starting…")).toBeVisible();
  await expect
    .poll(async () => {
      const received = await request.get(`${AGENT}/received`);
      return (await received.json()) as string[];
    })
    .toContain(
      'POST /evaluations {"agents":5,"claim_set":"held_out","tiny":true}',
    );
});

test("the scoreboard shows an evaluation and opens to its claims", async ({
  page,
  request,
}) => {
  const run = (await (
    await request.post("/api/runs", {
      data: {
        kind: "evaluation",
        claim_set: "evaluation",
        tiny: true,
        agents: 5,
        round_id: null,
      },
    })
  ).json()) as { run_id: number };
  const copy = `EV${String(run.run_id)}`;
  // The handlers declined the first, approved $825 on the second and $50 on the
  // third. The other two are never decided.
  for (const [claim, decision, payout] of [
    ["CLM-1015", "approve", 2000],
    ["CLM-1021", "approve", 785],
    ["CLM-1007", "approve", 50],
  ]) {
    const path = `/api/claims/${copy}-${String(claim)}`;
    await request.post(`${path}/start`);
    await request.post(`${path}/model-calls`, {
      data: {
        run_id: run.run_id,
        input_tokens: 900,
        output_tokens: 60,
        cost: 0.005,
        seconds: 3,
        steps: [{ kind: "reply", content: "Done." }],
      },
    });
    await request.post(`${path}/work`, {
      data: {
        run_id: run.run_id,
        started_at: "2026-12-28T10:00:00+00:00",
        seconds: 20,
      },
    });
    await request.post(`${path}/decision`, {
      data: {
        decision,
        payout,
        reason: claim === "CLM-1007" ? "The judge fails." : "The reason.",
        policy_section: "5. Baggage and Personal Effects",
      },
    });
  }
  await request.post(`/api/runs/${String(run.run_id)}/finish`, {
    data: { status: "finished" },
  });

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
