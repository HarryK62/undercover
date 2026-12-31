import { cleanup, fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Claim, Handler } from "./api";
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

const PATH = "/api/claims/CLM-1001/settlement";
const WHY = "The hotel was his choice.";
const referral = {
  ...approved,
  decision: "refer" as const,
  payout: 0,
  reason: "Nobody can say why the flight was canceled.",
  calculation: null,
};
const referred = claim({ status: "decided", decision: referral });
const toAmend = {
  lines: [{ line: 1, step: "Taxis", amount: 175 }],
  payout: 125,
};

const button = (name: string) =>
  screen.getByRole<HTMLButtonElement>("button", { name, hidden: true });
const fill = (
  name: string | RegExp,
  value: string,
  within_ = document.body,
) => {
  fireEvent.change(within(within_).getByLabelText(name), { target: { value } });
};

async function show(held: Claim = referred, handler: Handler = marcus) {
  const routes = claimRoutes(held);
  const fetchMock = serve(routes);
  renderAs(handler, <ClaimView claimId="CLM-1001" />);
  await screen.findByText(referral.reason);
  const sent = (path: string) =>
    fetchMock.mock.calls
      .filter(([url, init]) => url === path && init?.method === "POST")
      .map(([, init]) => JSON.parse(init?.body as string) as unknown);
  return { routes, sent };
}

it("declines a referral, and keeps the agent's decision beside it", async () => {
  const { routes, sent } = await show();
  fireEvent.click(button("Decline"));
  expect(button("Decline").disabled).toBe(true);
  fill(/^Your reason/, ` ${WHY} `);
  fill("Section of the policy wording", "9. General Exclusions");
  const asked = {
    decision: "decline",
    covered: null,
    section: "9. General Exclusions",
    reason: WHY,
  };
  routes[`POST ${PATH}/check`] = {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    amount: 0,
    reason: WHY,
    decision: "decline",
    section: asked.section,
    calculation: null,
  };
  fireEvent.click(button("Decline"));
  const dialog = await screen.findByRole("dialog", {
    name: "Decline CLM-1001?",
    hidden: true,
  });
  expect(within(dialog).getByText(asked.section)).toBeDefined();
  expect(sent(`${PATH}/check`)).toEqual([asked]);
  expect(sent(PATH)).toEqual([]);

  const declined = claim({
    status: "decided",
    decision: { ...referral, decision: "decline", reason: WHY },
    amendment: {
      decision: referral,
      calculation: null,
      amended_by: "Marcus Oyelaran",
      amended_at: "2026-12-31T03:12:00+00:00",
    },
  });
  routes[`POST ${PATH}`] = declined;
  routes["GET /api/claims/CLM-1001"] = declined;
  fireEvent.click(button("Decline the claim"));
  expect(
    await screen.findByRole("heading", { name: "Settled: Referred" }),
  ).toBeDefined();
  expect(sent(PATH)).toEqual([{ ...asked, payout: 0 }]);
  expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
});

it("approves what the handler covers, once they have seen the payout", async () => {
  const { routes, sent } = await show();
  fireEvent.click(button("Approve"));
  const hotel = screen.getByRole("group", { name: "Airport hotel" });
  const taxis = screen.getByRole("group", { name: "Taxis" });
  // The claim says it was a hotel, but not for how long.
  expect(within(hotel).getByLabelText<HTMLInputElement>("Nights").value).toBe(
    "",
  );
  fill("Nights", "1", hotel);
  expect(within(taxis).queryByLabelText("Nights")).toBeNull();
  fireEvent.click(button("Leave out Taxis"));
  fill("Already paid or refunded by others", "20");
  fill(/^Your reason/, WHY);
  routes[`POST ${PATH}/check`] = {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    amount: 225,
    reason: WHY,
    decision: "approve",
    section: approved.section,
    calculation: {
      lines: [
        { step: "Airport hotel", amount: 245 },
        { step: "Less what others have paid or refunded", amount: -20 },
      ],
      payout: 225,
    },
  };
  fireEvent.click(button("Work out the payout"));
  const dialog = await screen.findByRole("dialog", {
    name: "Approve and pay $225.00?",
    hidden: true,
  });
  expect(within(dialog).getByText("-$20.00")).toBeDefined();
  const asked = {
    decision: "approve",
    covered: {
      benefit: "trip_delay",
      lines: [
        {
          description: "Airport hotel",
          amount: 245,
          kind: "hotel",
          quantity: 1,
          nights: 1,
          hours: 0,
        },
      ],
      paid_by_others: 20,
    },
    section: approved.section,
    reason: WHY,
  };
  expect(sent(`${PATH}/check`)).toEqual([asked]);
  routes[`POST ${PATH}`] = referred;
  fireEvent.click(button("Approve and pay"));
  await vi.waitFor(() => {
    expect(sent(PATH)).toEqual([{ ...asked, payout: 225 }]);
  });
});

it("asks how many of a kind there are, and lets the benefit change", async () => {
  const { sent } = await show();
  fireEvent.click(button("Approve"));
  fill("Paid under", "baggage");
  const hotel = screen.getByRole("group", { name: "Airport hotel" });
  fill("Kind", "electronics", hotel);
  expect(within(hotel).getByLabelText<HTMLInputElement>("Quantity").value).toBe(
    "1",
  );
  fill("Kind", "meals_without_receipts", hotel);
  fill("Hours", "30", hotel);
  fill("Covered", "90", hotel);
  fill(/^Your reason/, WHY);
  fireEvent.click(button("Work out the payout"));
  // Our app refuses it, and what was typed is still there.
  expect((await screen.findByRole("alert")).textContent).toContain("Not found");
  expect(within(hotel).getByLabelText<HTMLInputElement>("Hours").value).toBe(
    "30",
  );
  expect(sent(`${PATH}/check`)).toMatchObject([
    {
      covered: {
        benefit: "baggage",
        lines: [
          { amount: 90, kind: "meals_without_receipts", hours: 30, nights: 0 },
          { amount: 175, kind: "expense" },
        ],
      },
    },
  ]);
  fireEvent.click(button("Cancel"));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(button("Approve")).toBeDefined();
});

it("offers a senior handler to amend a calculation or decline it", async () => {
  const worked = claim({ ...referred, to_amend: toAmend });
  await show(worked, dana);
  expect(button("Amend and approve")).toBeDefined();
  expect(button("Decline")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  cleanup();
  await show(worked, marcus);
  expect(button("Approve")).toBeDefined();
  expect(
    screen.queryByRole("button", { name: "Amend and approve" }),
  ).toBeNull();
});

it("leaves the section to say for a claim the security check referred", async () => {
  const check = "UnderCover's security check";
  const flagged = { ...referral, section: check, decided_by: check };
  await show(claim({ status: "decided", decision: flagged }));
  fireEvent.click(button("Decline"));
  const section = screen.getByLabelText<HTMLInputElement>(
    "Section of the policy wording",
  );
  expect(section.value).toBe("");
});

it("isn't offered on an evaluation's copy, or a claim that isn't referred", async () => {
  await show(claim({ ...referred, evaluation_id: 3 }));
  expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
  cleanup();
  await show(
    claim({
      status: "decided",
      decision: { ...referral, decision: "decline" },
    }),
  );
  expect(screen.queryByRole("button", { name: "Decline" })).toBeNull();
});

it("says why a decision was refused", async () => {
  const { routes } = await show();
  fireEvent.click(button("Decline"));
  fill(/^Your reason/, WHY);
  const detail = "Claim CLM-1001 isn't referred to a handler";
  routes[`POST ${PATH}/check`] = new Reply(409, { detail });
  fireEvent.click(button("Decline"));
  expect(await screen.findByText(detail)).toBeDefined();
});
