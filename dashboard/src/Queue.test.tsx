import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Reply, serve, summary } from "./fakeApi";
import { Queue } from "./Queue";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("lists the claims with where each stands", async () => {
  serve({
    "GET /api/claims": [
      summary(),
      summary({
        claim_id: "CLM-1002",
        customer_name: "Tom Becker",
        claim_type: "baggage",
        amount_claimed: 2310.5,
        status: "awaiting_signoff",
        decision: "approve",
        payout: 1250,
      }),
      summary({
        claim_id: "CLM-1003",
        customer_name: "Ana Ruiz",
        status: "needs_handler",
      }),
    ],
    "GET /api/dispatches/latest": null,
  });
  render(<Queue />);
  const row = (await screen.findByText("Tom Becker")).closest("tr");
  if (!row) throw new Error("no row");
  const cells = within(row);
  expect(cells.getByText("CLM-1002").getAttribute("href")).toBe(
    "#/claims/CLM-1002",
  );
  expect(cells.getByText("Baggage")).toBeDefined();
  expect(cells.getByText("$2,310.50")).toBeDefined();
  expect(cells.getByText("Waiting for sign-off")).toBeDefined();
  expect(cells.getByText("Approved")).toBeDefined();
  expect(cells.getByText("$1,250.00")).toBeDefined();

  const counts = within(screen.getByRole("list", { name: "Claims by status" }));
  expect(counts.getByText("Waiting").textContent).toBe("1 Waiting");
  expect(counts.getByText("Decided").textContent).toBe("0 Decided");
  expect(counts.getByText("Left for a handler").textContent).toBe(
    "1 Left for a handler",
  );
});

it("shows an approved payout only for an approval", async () => {
  serve({
    "GET /api/claims": [
      summary({ status: "decided", decision: "refer", payout: 0 }),
    ],
    "GET /api/dispatches/latest": null,
  });
  render(<Queue />);
  const row = (await screen.findByText("Maya Patel")).closest("tr");
  expect(
    screen.getByRole("columnheader", { name: "Approved payout" }),
  ).toBeDefined();
  expect(row?.lastElementChild?.textContent).toBe("");
});

it("shows an error when the queue can't load", async () => {
  serve({
    "GET /api/claims": new Reply(500, { detail: "The database is locked" }),
  });
  render(<Queue />);
  expect(await screen.findByText("The database is locked")).toBeDefined();
});

it("explains a failed request without a detail", async () => {
  serve({ "GET /api/claims": new Reply(502, {}) });
  render(<Queue />);
  expect(await screen.findByText("The request failed (502)")).toBeDefined();
});
