import { expect, test } from "@playwright/test";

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

test("a handler signs off a payout over the limit", async ({
  page,
  request,
}) => {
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
    page.getByText("Paid $1,500.00, signed off by HND-01"),
  ).toBeVisible();
  await expect(page.getByText("Decided", { exact: true })).toBeVisible();
});

test("the agent's instructions are shown read only", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Agent instructions" }).click();
  await expect(page.getByText(/You are the UnderCover Agent/)).toBeVisible();
});
