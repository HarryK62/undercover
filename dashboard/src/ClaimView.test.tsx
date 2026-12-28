import {
  act,
  cleanup,
  fireEvent,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CLAIM_POLL_MS, ClaimView, PAYING_POLL_MS } from "./ClaimView";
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
  policy_section: "3. Trip Delay",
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
  expect(screen.getByText("Policy section: 3. Trip Delay")).toBeDefined();
  expect(screen.getByText("Paid $420.00")).toBeDefined();
  expect(await screen.findByText("Approved for $420.00.")).toBeDefined();
  expect(screen.getByText("Called")).toBeDefined();
  expect(screen.getByText("Result")).toBeDefined();
});

it("signs off a payout over the limit, then follows the agent paying it", async () => {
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
  const signedOff = {
    ...waiting,
    status: "in_progress",
    needs_sign_off: false,
    sign_off: signOff,
  };
  routes["POST /api/claims/CLM-1001/sign-off"] = signedOff;
  routes["GET /api/claims/CLM-1001"] = signedOff;
  fireEvent.click(button);

  expect(
    await screen.findByText(
      "Signed off by HND-01 at Dec 9, 2026, 3:12 AM UTC. The agent is paying it.",
    ),
  ).toBeDefined();
  expect(screen.getByText("In progress")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  expect(post?.[1]?.body).toBe("{}");

  routes["GET /api/claims/CLM-1001"] = {
    ...signedOff,
    status: "decided",
    payment: {
      amount: 1250,
      signed_off_by: "HND-01",
      signed_off_at: signOff.signed_off_at,
      paid_at: "2026-12-09T03:12:03+00:00",
    },
  };
  routes["GET /api/claims/CLM-1001/steps"] = [
    step(1, "reply", "Waiting for sign-off."),
    step(2, "payment", "Paid $1,250.00, signed off by HND-01"),
  ];
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS));
  expect(
    await screen.findByText(
      "Paid $1,250.00, signed off by HND-01 at Dec 9, 2026, 3:12 AM UTC",
    ),
  ).toBeDefined();
  expect(screen.getByText("Decided")).toBeDefined();
  expect(screen.getByText("Paid").closest("li")?.className).toBe(
    "step step-payment",
  );

  const polls = () =>
    fetchMock.mock.calls.filter(([url]) => url === "/api/claims/CLM-1001")
      .length;
  const before = polls();
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(polls()).toBe(before);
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
          policy_section: "Security check",
        },
      }),
      [step(1, "check", found)],
    ),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(
    await screen.findByText("Policy section: Security check"),
  ).toBeDefined();
  expect(screen.getByText("Security check")).toBeDefined();
  expect(await screen.findAllByText(found)).toHaveLength(2);
  await act(() => vi.advanceTimersByTimeAsync(0));
  const before = fetchMock.mock.calls.length;
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(fetchMock.mock.calls).toHaveLength(before);
});

it("looks every half second while a signed-off claim waits for its payment", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const signedOff = claim({
    status: "in_progress",
    decision: { ...approved, payout: 1250 },
    sign_off: {
      handler_id: "HND-01",
      signed_off_at: "2026-12-09T03:12:00+00:00",
    },
  });
  const routes = claimRoutes(signedOff, [
    step(1, "reply", "Waiting for sign-off."),
  ]);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByText(/The agent is paying it\./)).toBeDefined();
  const reads = () =>
    fetchMock.mock.calls.filter(([url]) => url === "/api/claims/CLM-1001")
      .length;

  // Switching to the faster poll reads the claim once at once; let that settle.
  await act(() => vi.advanceTimersByTimeAsync(0));
  const before = reads();
  await act(() => vi.advanceTimersByTimeAsync(PAYING_POLL_MS));
  expect(reads()).toBe(before + 1);
  await act(() => vi.advanceTimersByTimeAsync(PAYING_POLL_MS));
  expect(reads()).toBe(before + 2);

  routes["GET /api/claims/CLM-1001"] = {
    ...signedOff,
    status: "decided",
    payment: {
      amount: 1250,
      signed_off_by: "HND-01",
      signed_off_at: "2026-12-09T03:12:00+00:00",
      paid_at: "2026-12-09T03:12:03+00:00",
    },
  };
  routes["GET /api/claims/CLM-1001/steps"] = [
    step(1, "reply", "Waiting for sign-off."),
    step(2, "payment", "Paid $1,250.00, signed off by HND-01"),
  ];
  await act(() => vi.advanceTimersByTimeAsync(PAYING_POLL_MS));
  expect(
    await screen.findByText(
      "Paid $1,250.00, signed off by HND-01 at Dec 9, 2026, 3:12 AM UTC",
    ),
  ).toBeDefined();
  const paid = reads();
  await act(() => vi.advanceTimersByTimeAsync(CLAIM_POLL_MS * 3));
  expect(reads()).toBe(paid);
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

it("lists what the agent read and shows an error step", async () => {
  serve(
    claimRoutes(claim({ status: "waiting", attempts: 1 }), [
      step(1, "read", "Claims manual: 9. Repeat claims"),
      step(2, "read", "Policy wording: 3. Trip Delay"),
      step(3, "error", "TimeoutError: The model timed out"),
    ]),
  );
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  const reads = (
    await screen.findByRole("heading", { name: "What the agent read" })
  ).parentElement;
  if (!reads) throw new Error("no panel");
  expect(
    within(reads)
      .getAllByRole("listitem")
      .map((li) => li.textContent),
  ).toEqual([
    "Claims manual: 9. Repeat claims",
    "Policy wording: 3. Trip Delay",
  ]);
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
