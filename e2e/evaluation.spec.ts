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
