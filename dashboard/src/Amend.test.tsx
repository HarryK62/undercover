import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim } from "./api";
import { ClaimView } from "./ClaimView";
import {
  approved,
  claim,
  claimRoutes,
  dana,
  marcus,
  renderAs,
  Reply,
  serve,
} from "./fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const CLAIM = "/api/claims/CLM-1001";
const WHY = "The shoes aren't covered.";
const lines = [
  { line: 1, step: "Suitcase", amount: 1100 },
  { line: 2, step: "Dress shoes", amount: 230 },
];
const referred = {
  ...approved,
  decision: "refer" as const,
  payout: 0,
  reason: "Nothing excludes the shoes.",
  calculation: null,
};
const toAmend = claim({
  status: "decided",
  decision: referred,
  to_amend: { lines, payout: 1280 },
});

const hidden = (name: string) =>
  screen.getByRole<HTMLButtonElement>("button", { name, hidden: true });

async function open(held: Claim = toAmend) {
  const routes = claimRoutes(held);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Amend and approve" }),
  );
  const sent = (path: string) =>
    fetchMock.mock.calls
      .filter(([url, init]) => url === path && init?.method === "POST")
      .map(([, init]) => JSON.parse(init?.body as string) as unknown);
  return { routes, sent };
}

const why = (text: string) => {
  fireEvent.change(screen.getByLabelText(/^Your reason/), {
    target: { value: text },
  });
};

it("leaves a line out, shows what is left, and pays it", async () => {
  const { routes, sent } = await open();
  expect(hidden("Work out the payout").disabled).toBe(true);
  fireEvent.click(
    screen.getByRole("button", { name: "Leave out Dress shoes" }),
  );
  expect(screen.getByLabelText<HTMLInputElement>("Dress shoes").value).toBe(
    "0",
  );
  why(` ${WHY} `);
  routes[`POST ${CLAIM}/amendment/check`] = {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    amount: 1050,
    reason: WHY,
    was: 1280,
    changes: [{ step: "Dress shoes", was: 230, now: 0 }],
  };
  fireEvent.click(hidden("Work out the payout"));
  const dialog = await screen.findByRole("dialog", {
    name: "Approve and pay $1,050.00?",
    hidden: true,
  });
  expect(within(dialog).getByText("$1,280.00")).toBeDefined();
  expect(
    within(dialog).getByText("Dress shoes: $230.00 left out"),
  ).toBeDefined();
  const asked = { changes: [{ line: 2, amount: 0 }], reason: WHY };
  expect(sent(`${CLAIM}/amendment/check`)).toEqual([asked]);
  expect(sent(`${CLAIM}/amendment`)).toEqual([]);

  const paid = claim({
    status: "decided",
    decision: { ...approved, payout: 1050, reason: WHY },
    amendment: {
      decision: referred,
      calculation: { lines, payout: 1280 },
      amended_by: "Dana Whitfield",
      amended_at: "2026-12-31T03:12:00+00:00",
    },
  });
  routes[`POST ${CLAIM}/amendment`] = paid;
  routes[`GET ${CLAIM}`] = paid;
  fireEvent.click(hidden("Approve and pay"));
  expect(
    await screen.findByText("Dana Whitfield on Dec 31, 2026, 3:12 AM UTC"),
  ).toBeDefined();
  expect(sent(`${CLAIM}/amendment`)).toEqual([{ ...asked, payout: 1050 }]);
  expect(
    screen.getByRole("heading", { name: /^Amended: Referred/ }).textContent,
  ).toContain("worked out as $1,280.00");
  expect(screen.getByText("Nothing excludes the shoes.")).toBeDefined();
  expect(screen.queryByRole("form", { name: "Amend the payout" })).toBeNull();
});

it("says why an amendment is refused, and keeps what was typed", async () => {
  const { routes } = await open();
  fireEvent.change(screen.getByLabelText("Dress shoes"), {
    target: { value: "99.5" },
  });
  why(WHY);
  const refused = "Claim CLM-1001 has no unpaid calculation to amend";
  routes[`POST ${CLAIM}/amendment/check`] = new Reply(409, { detail: refused });
  fireEvent.click(hidden("Work out the payout"));
  expect(await screen.findByText(refused)).toBeDefined();
  expect(screen.getByLabelText<HTMLInputElement>("Dress shoes").value).toBe(
    "99.5",
  );
});

it("goes back from the payout, and from the form, with nothing paid", async () => {
  const { routes, sent } = await open();
  why(WHY);
  routes[`POST ${CLAIM}/amendment/check`] = {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    amount: 1280,
    reason: WHY,
    was: 1280,
    changes: [],
  };
  fireEvent.click(hidden("Work out the payout"));
  const dialog = await screen.findByRole("dialog", { hidden: true });
  expect(within(dialog).getByText("None")).toBeDefined();
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Cancel", hidden: true }),
  );
  expect(screen.queryByRole("dialog", { hidden: true })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByLabelText("Dress shoes")).toBeNull();
  expect(sent(`${CLAIM}/amendment`)).toEqual([]);
});

it("isn't offered to a handler who can't, or with nothing to amend", async () => {
  serve(claimRoutes(toAmend));
  renderAs(marcus, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Nothing excludes the shoes.")).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Amend and approve" }),
  ).toBeNull();
  cleanup();
  serve(claimRoutes(claim({ status: "decided", decision: referred })));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Nothing excludes the shoes.")).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Amend and approve" }),
  ).toBeNull();
});
