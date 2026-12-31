import type { APIRequestContext, Page } from "@playwright/test";
import { MARCUS } from "./auth";
import { decide } from "./decide";
import { expect, signIn, test } from "./test";

/** Have a claim held for a handler's sign-off, as the agent leaves it. */
async function hold(request: APIRequestContext, claimId: string) {
  const claim = `/api/claims/${claimId}`;
  const started = await request.post(`${claim}/start`, {
    data: { run_id: null },
  });
  expect(started.ok(), await started.text()).toBe(true);
  await decide(request, claim, {
    decision: "approve",
    payout: 1500,
    reason: "Covered by Emergency Medical.",
    section: "7. Emergency Medical",
  });
}

async function ask(page: Page, message: string) {
  const box = page.getByLabel("Ask the Copilot");
  await box.fill(message);
  await box.press("Enter");
}

test("the Copilot looks things up and gives a formatted answer", async ({
  page,
  request,
}) => {
  await hold(request, "CLM-1022");
  await expect(page.getByText("Hello, Dana.")).toBeVisible();
  await ask(page, "Why does CLM-1022 need me?");

  const copilot = page.getByRole("complementary", { name: "Copilot" });
  const looked = copilot.getByRole("button", { name: /get_claim CLM-1022/ });
  await expect(looked).toContainText("Working");
  await expect(copilot.getByLabel("Ask the Copilot")).toBeDisabled();
  await expect(looked).toContainText("Done in");

  const section = copilot.getByRole("button", { name: /read_policy_section/ });
  await expect(section).toContainText("Done in");
  await section.click();
  await expect(
    copilot.getByText(
      "From Policy administration (policy_wording.md), owned by Head of product",
    ),
  ).toBeVisible();

  await expect(copilot.getByRole("listitem").last()).toHaveText(
    "It is covered",
  );
  await expect(copilot.getByRole("cell", { name: "$1,500.00" })).toBeVisible();
  await expect(copilot.getByText(/^3 model calls, \$0\.0042, /)).toBeVisible();
  await copilot.getByRole("link", { name: "CLM-1022" }).click();
  await expect(page).toHaveURL(/#\/claims\/CLM-1022$/);
  await expect(copilot.getByText("It is over the limit")).toBeVisible();
});

test("an action shows on the page behind, and a refusal says why", async ({
  page,
  request,
}) => {
  await hold(request, "CLM-1023");
  await page.goto("/#/claims/CLM-1023");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  await ask(page, "Send CLM-1023 back");
  await expect(
    page.getByText(/^Dana Whitfield on .*: Check the hospital's dates\.$/),
  ).toBeVisible();
  const cards = page.getByRole("button", { name: /send_back_claim/ });
  await expect(cards.first()).toContainText("Done in");
  await expect(cards.last()).toContainText("Refused");
  await expect(page.getByText("I sent CLM-1023 back once.")).toBeVisible();
});

test("a confirmation waits through a reload, and then pays", async ({
  page,
  request,
}) => {
  await hold(request, "CLM-1024");
  await ask(page, "Sign off CLM-1024");
  const card = page.getByRole("region", { name: "Confirm the payment" });
  await expect(card).toContainText("$1,500.00");
  await page.reload();
  await expect(card).toContainText("Covered by Emergency Medical.");
  await expect(
    page.getByPlaceholder("Answer the confirmation above first."),
  ).toBeDisabled();

  await card.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText(/^I haven't signed it off/)).toBeVisible();
  const claim = async () =>
    (await (await request.get("/api/claims/CLM-1024")).json()) as object;
  expect(await claim()).toMatchObject({ status: "awaiting_signoff" });

  await ask(page, "Sign off CLM-1024");
  await card.getByRole("button", { name: "Sign off and pay" }).click();
  await expect(page.getByText(/is signed off and paid\.$/)).toBeVisible();
  expect(await claim()).toMatchObject({
    payment: { amount: 1500 },
    sign_off: { handler_id: "HND-01" },
  });
});

test("a handler sees only their own conversations", async ({ page }) => {
  await ask(page, "Greet Dana");
  await expect(page.getByText("Hello.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Earlier conversations" }).click();
  const earlier = page.getByRole("list", { name: "Earlier conversations" });
  await expect(earlier.getByRole("listitem").first()).toContainText(
    "Greet Dana",
  );

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, MARCUS);
  await expect(page.getByText("Hello, Marcus.")).toBeVisible();
  await page.getByRole("button", { name: "Earlier conversations" }).click();
  await expect(
    page.getByText("You have no earlier conversations."),
  ).toBeVisible();
});
