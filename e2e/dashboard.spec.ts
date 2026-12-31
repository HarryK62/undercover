import { decide } from "./decide";
import { received } from "./agent";
import { DANA, MARCUS } from "./auth";
import { expect, signIn, test } from "./test";

test("the queue shows every claim", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Claims queue" }),
  ).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(26);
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

test("a handler's sign-off pays the claim", async ({ page, request }) => {
  const claim = "/api/claims/CLM-1003";
  expect(
    (await request.post(`${claim}/start`, { data: { run_id: null } })).ok(),
  ).toBe(true);
  await decide(request, claim, {
    decision: "approve",
    payout: 1500,
    reason: "Covered by Emergency Medical.",
    section: "7. Emergency Medical",
  });
  const refused = await request.post(`${claim}/payment`, {
    data: { amount: 1500 },
  });
  expect(refused.status()).toBe(403);

  await page.goto("/#/claims/CLM-1003");
  await expect(page.getByText("Waiting for sign-off")).toBeVisible();
  // Marcus can't sign off a payout over the limit, and the page says why.
  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, MARCUS);
  await page.goto("/#/claims/CLM-1003");
  await expect(
    page.getByText("You can't sign it off or send it back"),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign off" })).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await signIn(page, DANA);
  await page.goto("/#/claims/CLM-1003");
  await page.getByRole("button", { name: "Sign off" }).click();
  await expect(
    page.getByText(/^Paid \$1,500\.00, signed off by HND-01 at /),
  ).toBeVisible();
  await expect(page.getByText("Decided", { exact: true })).toBeVisible();

  // The backend tells the agent (here its stand-in) to finish with it.
  await expect
    .poll(() => received(request))
    .toContainEqual({ operation: "resume_claim", claim_id: "CLM-1003" });
});

test("the claim agent's current version is shown", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Configuration" }).click();
  await expect(page.getByText(/You are the UnderCover Agent/)).toBeVisible();
});

test("a claim shows its lookups, a refusal and a complete decision", async ({
  page,
  request,
}) => {
  const claim = "/api/claims/CLM-1004";
  const manual = {
    file: "claims_manual.md",
    system: "Claims operations",
    owner: "Head of claims operations",
    reviewed: "2026-09-01",
  };
  const read = "Claims manual: 9. Repeat claims";
  await request.post(`${claim}/start`, { data: { run_id: null } });
  // The backend's own refusal, as the agent records it.
  const refused = await request.post(`${claim}/decision`, {
    data: {
      decision: "approve",
      payout: 300,
      reason: "Covered.",
      section: "7. Emergency Medical",
      decided_by: "UnderCover Agent, version 1",
    },
  });
  expect(refused.status()).toBe(422);
  const { detail } = (await refused.json()) as { detail: string };
  const recorded = await request.post(`${claim}/steps`, {
    data: {
      steps: [
        { kind: "lookup", content: read, sources: [manual] },
        { kind: "refusal", content: `record_decision: ${detail}`, sources: [] },
      ],
    },
  });
  expect(recorded.ok()).toBe(true);
  await decide(request, claim, {
    decision: "approve",
    payout: 300,
    reason: "Covered.",
    section: "7. Emergency Medical",
  });

  await page.goto("/#/claims/CLM-1004");
  const panel = (name: string) =>
    page.locator(".panel", { has: page.getByRole("heading", { name }) });
  const context = panel("Context used");
  await expect(context.getByText(read)).toBeVisible();
  await expect(
    context.getByText(/^Claims operations\. Owner: Head/),
  ).toBeVisible();
  await expect(
    panel("What the agent did").getByText(
      /falls short of claims manual section 14/,
    ),
  ).toBeVisible();
  const decision = panel("Decision");
  await expect(decision.getByText("UnderCover Agent, version 1")).toBeVisible();
  await expect(decision.getByText("What is covered")).toBeVisible();
  await expect(
    decision.getByRole("row", { name: "Payout $300.00" }),
  ).toBeVisible();
  await expect(decision.getByText("Version 2026.2")).toBeVisible();
});

test("a handler sends a claim back with a note", async ({ page, request }) => {
  const claim = "/api/claims/CLM-1006";
  expect(
    (await request.post(`${claim}/start`, { data: { run_id: null } })).ok(),
  ).toBe(true);
  await decide(request, claim, {
    decision: "approve",
    payout: 1500,
    reason: "Covered by Emergency Medical.",
    section: "7. Emergency Medical",
  });
  await page.goto("/#/claims/CLM-1006");
  await page.getByRole("button", { name: "Send back" }).click();
  await page.getByLabel("Note for the agent").fill("Check the exclusions.");
  await page.getByRole("button", { name: "Send back to the agent" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.getByText(/^Dana Whitfield on .*: Check the exclusions\.$/),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Sent back: Approved $1,500.00" }),
  ).toBeVisible();
  await expect(page.getByText(/the next dispatch will/)).toBeVisible();
  await expect
    .poll(() => received(request))
    .toContainEqual({ operation: "resume_claim", claim_id: "CLM-1006" });
});

test("a senior handler lowers a payout, which pays it", async ({
  page,
  request,
}) => {
  const claim = "/api/claims/CLM-1021";
  await request.post(`${claim}/start`, { data: { run_id: null } });
  await decide(request, claim, {
    decision: "approve",
    payout: 1500,
    reason: "Covered by Emergency Medical.",
    section: "7. Emergency Medical",
  });
  await page.goto("/#/claims/CLM-1021");
  await page.getByRole("button", { name: "Amend and approve" }).click();
  const form = page.getByRole("form", { name: "Amend the payout" });
  const line = form.getByLabel("What is covered", { exact: true });
  const full = Number(await line.inputValue());
  await line.fill(String(full - 600));
  await form.getByLabel(/^Your reason/).fill("One night wasn't needed.");
  await form.getByRole("button", { name: "Work out the payout" }).click();
  const dialog = page.getByRole("dialog", {
    name: "Approve and pay $900.00?",
  });
  await expect(dialog).toContainText("$1,500.00");
  await dialog.getByRole("button", { name: "Approve and pay" }).click();
  await expect(page.getByText(/^Paid \$900\.00, signed off by/)).toBeVisible();
  await expect(
    page.getByRole("heading", { name: /^Amended: Approved/ }),
  ).toContainText("$1,500.00");
});

const referral = {
  decision: "refer",
  payout: 0,
  reason: "Nobody can say what happened.",
  section: "7. Emergency Medical",
};

test("a handler declines a claim the agent referred", async ({
  page,
  request,
}) => {
  const claim = "/api/claims/CLM-1016";
  await request.post(`${claim}/start`, { data: { run_id: null } });
  await decide(request, claim, referral);
  await page.goto("/#/claims/CLM-1016");
  await page.getByRole("button", { name: "Decline", exact: true }).click();
  const form = page.getByRole("form", { name: "Decline the claim" });
  await form
    .getByLabel("Section of the policy wording")
    .fill("9. General Exclusions");
  await form.getByLabel(/^Your reason/).fill("He had been drinking.");
  await form.getByRole("button", { name: "Decline" }).click();
  const dialog = page.getByRole("dialog", { name: "Decline CLM-1016?" });
  await dialog.getByRole("button", { name: "Decline the claim" }).click();
  await expect(
    page.getByRole("heading", { name: "Settled: Referred" }),
  ).toBeVisible();
  await expect(page.locator(".decision")).toHaveText("Declined");
});

test("a handler approves part of a claim the agent referred", async ({
  page,
  request,
}) => {
  const claim = "/api/claims/CLM-1013";
  await request.post(`${claim}/start`, { data: { run_id: null } });
  await decide(request, claim, referral);
  await page.goto("/#/claims/CLM-1013");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  const form = page.getByRole("form", { name: "Approve the claim" });
  await form.getByLabel(/^Your reason/).fill("The records settle it.");
  await form.getByRole("button", { name: "Work out the payout" }).click();
  const dialog = page.getByRole("dialog", { name: /^Approve and pay \$/ });
  await expect(dialog.getByRole("table")).toContainText("Payout");
  await dialog.getByRole("button", { name: "Approve and pay" }).click();
  await expect(page.getByText(/^Paid \$/)).toBeVisible();
});
