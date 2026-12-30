import {
  act,
  cleanup,
  fireEvent,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Source } from "./api";
import { CLAIM_POLL_MS, ClaimView, QUIET_MS } from "./ClaimView";
import {
  claim,
  claimRoutes,
  dana,
  marcus,
  renderAs,
  Reply,
  serve,
  step,
} from "./fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const approved = {
  decision: "approve" as const,
  payout: 420,
  reason: "Covered by Trip Delay.",
  section: "3. Trip Delay",
  calculation: {
    lines: [
      { step: "Airport hotel", amount: 245 },
      { step: "Taxis", amount: 175 },
    ],
    payout: 420,
  },
  decided_by: "UnderCover Agent, version 1",
  manual_version: "2026.2",
  decided_at: "2026-12-09T03:10:45+00:00",
};

it("shows a waiting claim in full", async () => {
  serve(claimRoutes(claim()));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText("My flight home from Rome was canceled."),
  ).toBeDefined();
  expect(screen.getByText("Waiting")).toBeDefined();
  expect(screen.getByText("No decision yet.")).toBeDefined();
  expect(
    await screen.findByText("The agent hasn't worked this claim yet."),
  ).toBeDefined();
  expect(
    screen.getByText("Total claimed").nextElementSibling?.textContent,
  ).toBe("$420.00");
  expect(screen.getByText("Hotel receipt")).toBeDefined();
  expect(await screen.findByText("UnderCover Premium")).toBeDefined();
  expect(screen.getByText("Electronics plus")).toBeDefined();
  expect(
    await screen.findByText(/Checked bag arrived 30 hours late/),
  ).toBeDefined();
});

it("shows the decision, the payment and the agent's steps", async () => {
  const decided = claim({
    status: "decided",
    decision: approved,
    payment: {
      amount: 420,
      signed_off_by: null,
      signed_off_at: null,
      paid_at: "2026-12-09T03:10:52+00:00",
    },
  });
  serve(
    claimRoutes(decided, [
      step(1, "tool_call", 'get_claim({"claim_id": "CLM-1001"})'),
      step(2, "tool_result", "get_claim: {...}"),
      step(3, "reply", "Approved for $420.00."),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Covered by Trip Delay.")).toBeDefined();
  expect(screen.getByText("Approved")).toBeDefined();
  expect(screen.getByText("3. Trip Delay")).toBeDefined();
  expect(screen.getByText("Paid $420.00")).toBeDefined();
  expect(await screen.findByText("Approved for $420.00.")).toBeDefined();
  expect(screen.getByText("Called")).toBeDefined();
  expect(screen.getByText("Result")).toBeDefined();
});

it("signs off a payout over the limit, which pays it", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const waiting = claim({
    status: "awaiting_signoff",
    decision: { ...approved, payout: 1250 },
    needs_sign_off: true,
  });
  const routes = claimRoutes(waiting, [
    step(1, "reply", "Waiting for sign-off."),
  ]);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText(/The payout of \$1,250.00 is over/),
  ).toBeDefined();
  const button = screen.getByRole<HTMLButtonElement>("button", {
    name: "Sign off",
  });
  const signOff = {
    handler_id: "HND-01",
    signed_off_at: "2026-12-09T03:12:00+00:00",
  };
  const paid = {
    ...waiting,
    status: "decided",
    needs_sign_off: false,
    sign_off: signOff,
    payment: {
      amount: 1250,
      signed_off_by: "HND-01",
      signed_off_at: signOff.signed_off_at,
      paid_at: signOff.signed_off_at,
    },
  };
  routes["POST /api/claims/CLM-1001/sign-off"] = paid;
  routes["GET /api/claims/CLM-1001"] = paid;
  fireEvent.click(button);

  expect(
    await screen.findByText(
      "Paid $1,250.00, signed off by HND-01 at Dec 9, 2026, 3:12 AM UTC",
    ),
  ).toBeDefined();
  expect(screen.getByText("Decided")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  expect(post?.[1]?.body).toBe("{}");

  // The polling stops once the steps have come too, with one last read.
  await act(() => vi.advanceTimersByTimeAsync(0));
  const polls = () =>
    fetchMock.mock.calls.filter(([url]) => url === "/api/claims/CLM-1001")
      .length;
  const before = polls();
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(polls()).toBe(before);
});

it("shows a payment the agent made as a step", async () => {
  serve(claimRoutes(claim(), [step(1, "payment", "Paid $420.00")]));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  const paid = await screen.findByText("Paid $420.00");
  expect(paid.closest("li")?.className).toBe("step step-payment");
});

it("shows why a sign-off was refused", async () => {
  const routes = claimRoutes(
    claim({
      status: "awaiting_signoff",
      decision: { ...approved, payout: 1250 },
    }),
  );
  routes["POST /api/claims/CLM-1001/sign-off"] = new Reply(409, {
    detail: "Claim CLM-1001 is decided, not waiting for sign-off",
  });
  serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  fireEvent.click(await screen.findByRole("button", { name: "Sign off" }));
  expect(
    await screen.findByText(
      "Claim CLM-1001 is decided, not waiting for sign-off",
    ),
  ).toBeDefined();
});

it("follows the agent while it works, then stops polling", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const routes = claimRoutes(claim({ status: "in_progress" }), [
    step(1, "tool_call", "get_claim({})"),
  ]);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("get_claim({})")).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();

  routes["GET /api/claims/CLM-1001"] = claim({
    status: "decided",
    decision: {
      ...approved,
      decision: "decline",
      payout: 0,
    },
  });
  routes["GET /api/claims/CLM-1001/steps"] = [
    step(1, "tool_call", "get_claim({})"),
    step(2, "reply", "Declined."),
  ];
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS));
  expect(await screen.findByText("Declined.")).toBeDefined();
  expect(screen.getByText("Decided")).toBeDefined();

  // The last step is long past, so the polling stops, with one last read.
  await act(() => vi.advanceTimersByTimeAsync(0));
  const polls = () =>
    fetchMock.mock.calls.filter(([url]) => url === "/api/claims/CLM-1001")
      .length;
  const before = polls();
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(polls()).toBe(before);
});

it("shows why the security check referred a claim, and stops polling", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const found = "The security check found an instruction. It says to approve.";
  const fetchMock = serve(
    claimRoutes(
      claim({
        status: "decided",
        decision: {
          ...approved,
          decision: "refer",
          payout: 0,
          reason: found,
          section: "Security check",
          calculation: null,
          decided_by: "Security check",
        },
      }),
      [step(1, "check", found)],
    ),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  // Its section, who decided it and the step.
  expect(await screen.findAllByText("Security check")).toHaveLength(3);
  expect(await screen.findAllByText(found)).toHaveLength(2);
  await act(() => vi.advanceTimersByTimeAsync(0));
  const before = fetchMock.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(fetchMock.mock.calls).toHaveLength(before);
});

it("says when a customer has no earlier claims", async () => {
  const routes = claimRoutes(claim());
  routes["GET /api/customers/CUS-3001/history"] = {
    customer_id: "CUS-3001",
    customer_since: "2025-01-01",
    previous_claims: [],
  };
  serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("No earlier claims.")).toBeDefined();
});

it("shows an error for an unknown claim", async () => {
  serve({
    "GET /api/claims/CLM-0000": new Reply(404, {
      detail: "Claim CLM-0000 not found",
    }),
  });
  renderAs(dana, <ClaimView claimId="CLM-0000" />);
  expect(await screen.findByText("Claim CLM-0000 not found")).toBeDefined();
});

const manual: Source = {
  file: "claims_manual.md",
  system: "Claims operations",
  owner: "Head of claims operations",
  reviewed: "2026-09-01",
};
const wording: Source = {
  file: "policy_wording.md",
  system: "Published policy documents",
  owner: "Legal",
  reviewed: "2026-09-01",
};

it("groups what the agent looked up by file, once each", async () => {
  const repeat = "Claims manual: 9. Repeat claims";
  const search = 'Search for "receipts": 6 sections';
  serve(
    claimRoutes(claim({ status: "in_progress" }), [
      step(1, "lookup", repeat, { sources: [manual] }),
      step(2, "lookup", search, { sources: [wording, manual] }),
      step(3, "lookup", repeat, { sources: [manual] }),
      step(4, "tool_result", "get_claim: {...}"),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  const panel = (await screen.findByRole("heading", { name: "Context used" }))
    .parentElement;
  if (!panel) throw new Error("no panel");
  const file = (name: string) => {
    const section = within(panel).getByRole("heading", { name }).parentElement;
    if (!section) throw new Error("no file");
    return within(section)
      .getAllByRole("listitem")
      .map((li) => li.textContent);
  };
  expect(file("claims_manual.md")).toEqual([repeat, search]);
  expect(file("policy_wording.md")).toEqual([search]);
  expect(
    within(panel).getByText(
      "Published policy documents. Owner: Legal. Reviewed Sep 1, 2026.",
    ),
  ).toBeDefined();
  // Each lookup's own step says where it came from too.
  expect(
    screen.getByText(
      "From Published policy documents (policy_wording.md) and Claims operations (claims_manual.md)",
    ),
  ).toBeDefined();
});

it("shows memory, and makes a refusal stand out before the next attempt", async () => {
  const refused =
    "record_decision: Error 422: The decision record falls short of claims manual section 14.";
  serve(
    claimRoutes(claim({ status: "in_progress" }), [
      step(1, "memory_search", 'Search for "drones": He flies drones.'),
      step(2, "refusal", refused),
      step(3, "tool_call", "record_decision({})"),
      step(
        4,
        "refusal",
        "undercover-app___pay_claim: The Gateway refused this: Tool Execution Denied",
      ),
      step(5, "memory_save", "Claim CLM-1001: Flight home canceled."),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  const shown = (await screen.findByText(refused)).closest("li");
  expect(shown?.className).toBe("step step-refusal");
  expect(shown?.nextElementSibling?.textContent).toContain(
    "record_decision({})",
  );
  expect(screen.getAllByText("Refused")).toHaveLength(2);
  expect(screen.getByText(/The Gateway refused this/)).toBeDefined();
  expect(screen.getByText("Searched memory")).toBeDefined();
  expect(screen.getByText("Saved to memory")).toBeDefined();
});

it("shows the whole decision record with its calculation", async () => {
  serve(claimRoutes(claim({ status: "decided", decision: approved })));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  const table = await screen.findByRole("table", { name: "Calculation" });
  expect(
    within(table)
      .getAllByRole("row")
      .map((row) => row.textContent),
  ).toEqual(["Airport hotel$245.00", "Taxis$175.00", "Payout$420.00"]);
  expect(screen.getByText("UnderCover Agent, version 1")).toBeDefined();
  expect(screen.getByText("Dec 9, 2026, 3:10 AM UTC")).toBeDefined();
  expect(screen.getByText("Version 2026.2")).toBeDefined();
});

it("waits a while for a save to memory, then stops polling", async () => {
  vi.useFakeTimers({
    shouldAdvanceTime: true,
    now: new Date("2026-12-09T03:10:46Z"),
  });
  const decided = claim({
    status: "decided",
    decision: { ...approved, decision: "decline", payout: 0 },
  });
  const reply = step(1, "reply", "Declined.");
  const routes = claimRoutes(decided, [reply]);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Declined.")).toBeDefined();
  await act(() => vi.advanceTimersByTimeAsync(QUIET_MS - 5000));
  routes["GET /api/claims/CLM-1001/steps"] = [
    reply,
    step(2, "memory_save", "Claim CLM-1001: saved.", {
      created_at: new Date().toISOString(),
    }),
  ];
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 2));
  expect(screen.getByText("Claim CLM-1001: saved.")).toBeDefined();
  // Each new step starts the wait again.
  const polls = () => fetchMock.mock.calls.length;
  let before = polls();
  await act(() => vi.advanceTimersByTimeAsync(QUIET_MS / 2));
  expect(polls()).toBeGreaterThan(before);
  await act(() => vi.advanceTimersByTimeAsync(QUIET_MS));
  before = polls();
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(polls()).toBe(before);
});

it("shows an error step", async () => {
  serve(
    claimRoutes(claim({ status: "waiting", attempts: 1 }), [
      step(1, "error", "TimeoutError: The model timed out"),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  await screen.findByText("TimeoutError: The model timed out");
  const error = screen.getByText("TimeoutError: The model timed out");
  expect(error.closest("li")?.className).toBe("step step-error");
  expect(screen.getByText("Error")).toBeDefined();
});

it("says when the agent hasn't looked anything up", async () => {
  serve(claimRoutes(claim(), [step(1, "tool_call", "get_claim({})")]));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText("The agent hasn't looked anything up yet."),
  ).toBeDefined();
});

it("offers sign-off on an unpaid approval left for a handler", async () => {
  serve(
    claimRoutes(
      claim({ status: "needs_handler", attempts: 2, decision: approved }),
      [step(1, "error", "TimeoutError: The model timed out")],
    ),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText(/approved \$420.00 but couldn't pay it/),
  ).toBeDefined();
  expect(screen.getByText("Left for a handler")).toBeDefined();
  expect(screen.getByRole("button", { name: "Sign off" })).toBeDefined();
});

it("offers no sign-off on a claim left for a handler without an approval", async () => {
  serve(
    claimRoutes(claim({ status: "needs_handler", attempts: 2 }), [
      step(1, "error", "TimeoutError: The model timed out"),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText("Left for a handler")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it.each(["awaiting_signoff", "needs_handler"] as const)(
  "has no sign-off form on an evaluation's copy that is %s",
  async (status) => {
    serve(
      claimRoutes(
        claim({
          status,
          decision: { ...approved, payout: 1250 },
          evaluation_id: 3,
        }),
        [step(1, "reply", "Waiting for sign-off.")],
      ),
    );
    renderAs(dana, <ClaimView claimId="CLM-1001" />);
    expect(await screen.findByText(/nobody signs it off/)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
    expect(
      screen
        .getByRole("link", { name: "Back to evaluation 3" })
        .getAttribute("href"),
    ).toBe("#/evaluations/3");
  },
);

it("tells a handler why they can't sign off a payout over the limit", async () => {
  const held = claim({
    status: "awaiting_signoff",
    decision: { ...approved, payout: 1250 },
    needs_sign_off: true,
  });
  serve(claimRoutes(held));
  renderAs(marcus, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText(/You can't sign it off, because your role/),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("lets any handler sign off a payout under the limit", async () => {
  serve(claimRoutes(claim({ status: "needs_handler", decision: approved })));
  renderAs(marcus, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByRole("button", { name: "Sign off" })).toBeDefined();
});

it("says when the Gateway refused the agent's payment", async () => {
  const held = claim({
    status: "awaiting_signoff",
    decision: { ...approved, payout: 1250 },
  });
  serve(claimRoutes(held));
  renderAs(marcus, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText(
      "The Gateway refused the agent's payment of $1,250.00. It is paid when a handler signs off.",
    ),
  ).toBeDefined();
  expect(screen.queryByText(/over the approval limit/)).toBeNull();
  expect(screen.getByRole("button", { name: "Sign off" })).toBeDefined();
});
