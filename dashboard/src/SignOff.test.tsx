import { cleanup, fireEvent, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ClaimView } from "./ClaimView";
import { approved, claim, claimRoutes, dana, renderAs, serve } from "./fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("sends a decision back with a note, then shows it", async () => {
  const held = claim({
    status: "awaiting_signoff",
    decision: { ...approved, payout: 1250 },
    needs_sign_off: true,
  });
  const routes = claimRoutes(held);
  const fetchMock = serve(routes);
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  fireEvent.click(await screen.findByRole("button", { name: "Send back" }));
  const send = () =>
    screen.getByRole<HTMLButtonElement>("button", {
      name: "Send back to the agent",
      hidden: true,
    });
  const note = screen.getByLabelText<HTMLTextAreaElement>("Note for the agent");
  expect(note.maxLength).toBe(1000);
  expect(send().disabled).toBe(true);
  fireEvent.change(note, { target: { value: " Leave out the taxis. " } });
  const sent = claim({
    status: "sent_back",
    sent_back: [
      {
        sent_back_id: 1,
        decision: { ...approved, payout: 1250 },
        note: "Leave out the taxis.",
        sent_by: "Dana Whitfield",
        sent_at: "2026-12-09T03:12:00+00:00",
      },
    ],
  });
  routes["POST /api/claims/CLM-1001/send-back"] = sent;
  routes["GET /api/claims/CLM-1001"] = sent;
  fireEvent.click(send());
  expect(
    await screen.findByText(
      "Dana Whitfield on Dec 9, 2026, 3:12 AM UTC: Leave out the taxis.",
    ),
  ).toBeDefined();
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  expect(post?.[0]).toBe("/api/claims/CLM-1001/send-back");
  expect(post?.[1]?.body).toBe('{"note":"Leave out the taxis."}');
  expect(screen.getByText(/the next dispatch will/)).toBeDefined();
  expect(screen.getByText("Covered by Trip Delay.")).toBeDefined();
  expect(screen.queryByRole("button", { name: "Sign off" })).toBeNull();
});

it("offers no send back on a claim left for a handler", async () => {
  serve(claimRoutes(claim({ status: "needs_handler", decision: approved })));
  renderAs(dana, <ClaimView claimId="CLM-1001" />);
  expect(await screen.findByRole("button", { name: "Sign off" })).toBeDefined();
  expect(screen.queryByRole("button", { name: "Send back" })).toBeNull();
});
