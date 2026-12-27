import { expect, test } from "@playwright/test";
import { AGENT } from "./agent";

test("the queue shows every claim", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(25);
  await expect(page.getByText("Maya Patel")).toBeVisible();
});

test("a claim opens from the queue and back", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "CLM-1002" }).click();
  await expect(page).toHaveURL(/#\/claims\/CLM-1002$/);
  await expect(page.getByRole("heading", { name: "Story" })).toBeVisible();
  await expect(page.getByText("UnderCover Premium")).toBeVisible();
  await page.goBack();
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
});

test("a handler's sign-off reaches the agent", async ({ page, request }) => {
  const claim = "/api/claims/CLM-1003";
  expect((await request.post(`${claim}/start`)).ok()).toBe(true);
  const decided = await request.post(`${claim}/decision`, {
    data: {
      decision: "approve",
      payout: 1500,
      reason: "Covered by Emergency Medical.",
      policy_section: "7. Emergency Medical",
    },
  });
  expect(decided.ok()).toBe(true);
  const refused = await request.post(`${claim}/payment`, {
    data: { amount: 1500 },
  });
  expect(refused.status()).toBe(409);

  await page.goto("/#/claims/CLM-1003");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  await page.getByLabel("Handler").selectOption({ label: "Dana Whitfield" });
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(
    page.getByText(/^Signed off by HND-01 at .* The agent is paying it\.$/),
  ).toBeVisible();
  await expect(page.getByText("In progress", { exact: true })).toBeVisible();

  // The backend tells the agent's service (here its stand-in) to carry on.
  await expect
    .poll(async () => {
      const received = await request.get(`${AGENT}/received`);
      return (await received.json()) as string[];
    })
    .toContain("POST /claims/CLM-1003/resume");
});

test("the agent's instructions are shown read only", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Agent instructions" }).click();
  await expect(
    page.getByRole("heading", { name: "Running the queue" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Working a claim" }),
  ).toBeVisible();
  await expect(page.getByText(/You are the UnderCover Agent/)).toHaveCount(2);
});

test("the queue shows the run's to-do list as it is ticked off", async ({
  page,
  request,
}) => {
  const run = (await (
    await request.post("/api/runs", { data: { cap: 2 } })
  ).json()) as { run_id: number };
  const todos = `/api/runs/${String(run.run_id)}/todos`;
  const plan = (first: string) => ({
    todos: [
      { content: "Work CLM-1005", status: first },
      { content: "Work CLM-1006", status: "pending" },
    ],
  });
  expect((await request.put(todos, { data: plan("in_progress") })).ok()).toBe(
    true,
  );

  await page.goto("/");
  await expect(page.getByText("Current run")).toBeVisible();
  await expect(page.getByLabel("Work CLM-1005: In progress")).toBeVisible();
  await expect(page.getByLabel("Work CLM-1006: To do")).toBeVisible();

  await request.put(todos, { data: plan("completed") });
  await expect(page.getByLabel("Work CLM-1005: Done")).toBeVisible();
});

test("a claim lists the sections the agent read", async ({ page, request }) => {
  const recorded = await request.post("/api/claims/CLM-1004/steps", {
    data: {
      steps: [{ kind: "read", content: "Claims manual: 9. Repeat claims" }],
    },
  });
  expect(recorded.ok()).toBe(true);
  await page.goto("/#/claims/CLM-1004");
  const reads = page.locator(".panel", {
    has: page.getByRole("heading", { name: "What the agent read" }),
  });
  await expect(
    reads.getByText("Claims manual: 9. Repeat claims"),
  ).toBeVisible();
});
