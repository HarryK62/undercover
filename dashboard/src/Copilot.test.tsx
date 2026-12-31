import {
  act,
  cleanup,
  createEvent,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { Answer } from "./Answer";
import { Copilot } from "./Copilot";
import type { Turn } from "./copilotApi";
import { dana, renderAs, Reply, serve } from "./fakeApi";
import { ALL, atWork, card, ONE, talk, waiting } from "./fakeCopilot";
import { saveConversation } from "./remember";
import { useResource } from "./useResource";

let routes: Record<string, unknown>;
let fetched: ReturnType<typeof serve>;

beforeEach(() => {
  vi.useFakeTimers();
  routes = {};
  fetched = serve(routes);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  localStorage.clear();
});

function wait(ms = 0) {
  return act(() => vi.advanceTimersByTimeAsync(ms));
}

const sidebar = () => <Copilot onClose={() => undefined} />;

/** The sidebar with a conversation the handler had before. */
async function reopened(...turns: Partial<Turn>[]) {
  routes[`GET ${ONE}`] = talk(...turns);
  saveConversation(dana.handler_id, "copilot-1");
  renderAs(dana, sidebar());
  await wait();
}

function requests(route: string) {
  return fetched.mock.calls.filter(
    ([path, init]) => `${init?.method ?? "GET"} ${path}` === route,
  );
}

const box = () =>
  screen.getByRole<HTMLTextAreaElement>("textbox", {
    name: "Ask the Copilot",
  });

function write(text: string) {
  fireEvent.change(box(), { target: { value: text } });
}

function press(name: string) {
  fireEvent.click(screen.getByRole("button", { name }));
}

it("greets the handler by first name and asks a suggested question", async () => {
  routes[`POST ${ALL}`] = talk(atWork);
  renderAs(dana, sidebar());
  expect(screen.getByText("Hello, Dana.")).toBeDefined();
  expect(screen.getByText("Signed in as Dana Whitfield")).toBeDefined();
  press("Are we meeting the success criteria we agreed?");
  await wait();
  const [[, init]] = requests(`POST ${ALL}`);
  expect(init?.body).toBe(
    '{"message":"Are we meeting the success criteria we agreed?"}',
  );
  expect(screen.getByText("The Copilot is working")).toBeDefined();
});

it("sends with Enter, and starts a new line with Shift+Enter", async () => {
  await reopened({});
  routes[`POST ${ONE}/turns`] = talk({}, atWork);
  write("  ");
  fireEvent.keyDown(box(), { key: "Enter" });
  write("First line");
  const newLine = createEvent.keyDown(box(), { key: "Enter", shiftKey: true });
  fireEvent(box(), newLine);
  expect(newLine.defaultPrevented).toBe(false);
  fireEvent.keyDown(box(), { key: "Enter", isComposing: true });
  await wait();
  expect(requests(`POST ${ONE}/turns`)).toHaveLength(0);

  fireEvent.keyDown(box(), { key: "Enter" });
  await wait();
  expect(requests(`POST ${ONE}/turns`)).toHaveLength(1);
  expect(box().disabled).toBe(true);
});

it("shows a message at once, before our app has saved it", async () => {
  renderAs(dana, sidebar());
  routes[`POST ${ALL}`] = talk(atWork);
  press("Work the queue and tell me what needs me.");
  expect(screen.queryByText("Hello, Dana.")).toBeNull();
  expect(
    screen.getByText("Work the queue and tell me what needs me."),
  ).toBeDefined();
  expect(screen.getByText("The Copilot is working")).toBeDefined();
  await wait();
  // Then the saved turn stands in its place.
  expect(
    screen.queryByText("Work the queue and tell me what needs me."),
  ).toBeNull();
  expect(screen.getByText("What needs me?")).toBeDefined();
});

it("keeps a message our app didn't take, and says why", async () => {
  await reopened({});
  const why = "The Copilot is still working on your last message.";
  routes[`POST ${ONE}/turns`] = new Reply(409, { detail: why });
  write("And now?");
  press("Send");
  await wait();
  expect(screen.getByRole("alert").textContent).toBe(why);
  expect(box().value).toBe("And now?");
});

it("shows a card in each state", async () => {
  const steps = [
    card({ step_id: 1, state: "working", result: null, seconds: 3.7 }),
    card({ step_id: 2 }),
    card({
      step_id: 3,
      tool: "sign_off",
      kind: "action",
      state: "refused",
      result: "Your role doesn't allow it.",
    }),
    card({ step_id: 4, state: "failed", result: "Failed. TimeoutError" }),
  ];
  await reopened({ ...atWork, steps });
  const cards = screen.getAllByRole("listitem");
  expect(cards.map((each) => each.className)).toEqual([
    "card card-claims card-working",
    "card card-claims card-done",
    "card card-action card-refused",
    "card card-claims card-failed",
  ]);
  const tops = cards.map((each) => within(each).getByRole("button"));
  expect(tops.map((top) => top.textContent)).toEqual([
    "get_claim CLM-1012Working 3 s",
    "get_claim CLM-1012Done in 1.2 s",
    "sign_off CLM-1012Refused",
    "get_claim CLM-1012Failed",
  ]);
  // The reason shows without opening the card.
  expect(cards[2].querySelector(".card-why")?.textContent).toBe(
    "Your role doesn't allow it.",
  );
  // A card at work is enough to say that the Copilot is working.
  expect(screen.queryByText("The Copilot is working")).toBeNull();
});

it("opens a card to show what was asked and what came back", async () => {
  const source = {
    file: "plans.yaml",
    system: "Policy administration",
    owner: "Head of product",
    reviewed: "2026-09-01",
  };
  await reopened({
    steps: [
      card({ kind: "context", sources: [source] }),
      card({ step_id: 2, tool: "list_claims", about: "", asked: "{}" }),
      card({ step_id: 3, tool: "odd", about: "", asked: "not JSON" }),
    ],
  });
  const [first, second, third] = screen.getAllByRole("listitem");
  const top = within(first).getByRole("button");
  expect(top.getAttribute("aria-expanded")).toBe("false");
  expect(first.querySelector<HTMLElement>(".card-more")?.hidden).toBe(true);
  fireEvent.click(top);
  expect(top.getAttribute("aria-expanded")).toBe("true");
  expect(first.querySelector<HTMLElement>(".card-more")?.hidden).toBe(false);
  expect(
    [...first.querySelectorAll("pre")].map((each) => each.textContent),
  ).toEqual(["claim_id: CLM-1012\nagents: 3", "status: awaiting signoff"]);
  expect(
    within(first).getByText(
      "From Policy administration (plans.yaml), owned by Head of product",
    ),
  ).toBeDefined();
  expect(second.querySelector("pre")?.textContent).toBe("Nothing");
  expect(third.querySelector("pre")?.textContent).toBe("not JSON");
});

it("checks for steps while a turn works, and stops when it ends", async () => {
  await reopened(atWork);
  expect(requests(`GET ${ONE}`)).toHaveLength(1);
  await wait(999);
  expect(requests(`GET ${ONE}`)).toHaveLength(1);
  routes[`GET ${ONE}`] = talk({ ...atWork, steps: [card()] });
  await wait(1);
  expect(requests(`GET ${ONE}`)).toHaveLength(2);
  expect(screen.getByText("The Copilot is working")).toBeDefined();
  routes[`GET ${ONE}`] = talk({ steps: [card()] });
  await wait(1000);
  expect(screen.getByText("Nothing does.")).toBeDefined();
  expect(screen.getByText("2 model calls, $0.0031, 9.4 s")).toBeDefined();
  await wait(10_000);
  expect(requests(`GET ${ONE}`)).toHaveLength(3);
});

it("goes on checking after a request that failed", async () => {
  await reopened(atWork);
  routes[`GET ${ONE}`] = new Reply(503, { detail: "Busy" });
  await wait(1000);
  expect(screen.getByRole("alert").textContent).toBe("Busy");
  routes[`GET ${ONE}`] = talk({});
  await wait(1000);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByText("Nothing does.")).toBeDefined();
});

it("shows a confirmation, and doesn't check while it waits", async () => {
  await reopened(waiting);
  await wait(10_000);
  expect(requests(`GET ${ONE}`)).toHaveLength(1);
  const asked = screen.getByRole("region", { name: "Confirm the payment" });
  expect(asked.textContent).toContain("Sign off and pay $3,750.00?");
  expect(asked.textContent).toContain("Maya Patel");
  expect(asked.textContent).toContain("Covered by Emergency Medical.");
  expect(box().disabled).toBe(true);
  expect(box().placeholder).toBe("Answer the confirmation above first.");
});

it("shows what an amended payout was, and what changes", async () => {
  const { confirmation } = waiting;
  if (!confirmation) throw new Error("nothing to confirm");
  const changes = [
    { step: "Dress shoes", was: 230, now: 0 },
    { step: "Shirts", was: 340, now: 300.5 },
  ];
  await reopened({
    ...waiting,
    confirmation: { ...confirmation, was: 4020, changes },
  });
  const asked = screen.getByRole("region", { name: "Confirm the payment" });
  expect(asked.textContent).toContain("Approve and pay $3,750.00?");
  expect(asked.textContent).toContain("Worked out as$4,020.00");
  expect(asked.textContent).toContain("Dress shoes: $230.00 left out");
  expect(asked.textContent).toContain("Shirts: $340.00 to $300.50");
  expect(screen.getByRole("button", { name: "Approve and pay" })).toBeDefined();
});

it("shows a decision on a referral, with its section and calculation", async () => {
  const { confirmation } = waiting;
  if (!confirmation) throw new Error("nothing to confirm");
  const decided = { ...confirmation, section: "9. General Exclusions" };
  await reopened({
    ...waiting,
    confirmation: {
      ...decided,
      amount: 0,
      decision: "decline",
      calculation: null,
    },
  });
  const decline = screen.getByRole("region", { name: "Confirm the decline" });
  expect(decline.textContent).toContain(`Decline ${confirmation.claim_id}?`);
  expect(decline.textContent).toContain("Section9. General Exclusions");
  expect(decline.textContent).not.toContain("$");
  expect(
    screen.getByRole("button", { name: "Decline the claim" }),
  ).toBeDefined();
  cleanup();
  const lines = [{ step: "Dental exam", amount: 290 }];
  await reopened({
    ...waiting,
    confirmation: {
      ...decided,
      decision: "approve",
      calculation: { lines, payout: 3750 },
    },
  });
  const approve = screen.getByRole("region", { name: "Confirm the payment" });
  expect(approve.textContent).toContain("Approve and pay $3,750.00?");
  expect(approve.textContent).toContain("Dental exam$290.00");
});

it.each([
  ["Sign off and pay", true],
  ["Cancel", false],
])("sends the answer to a confirmation: %s", async (name, confirmed) => {
  await reopened({}, waiting);
  const path = `POST ${ONE}/turns/2/answer`;
  routes[path] = talk({}, atWork);
  press(name);
  await wait();
  const [[, init]] = requests(path);
  expect(init?.body).toBe(JSON.stringify({ confirmed }));
  expect(
    screen.queryByRole("region", { name: "Confirm the payment" }),
  ).toBeNull();
  routes[`GET ${ONE}`] = talk({}, { answer: "All right." });
  await wait(1000);
  expect(screen.getByText("All right.")).toBeDefined();
});

it.each([
  [{ state: "failed", error: "It went wrong (ValueError)." }, "went wrong"],
  [{ state: "stopped" }, "The Copilot stopped working on this."],
] as [Partial<Turn>, string][])(
  "says why a turn ended early, and takes a new message",
  async (ended, said) => {
    await reopened({ ...ended, answer: null });
    expect(screen.getByRole("alert").textContent).toContain(said);
    expect(box().disabled).toBe(false);
  },
);

it("opens an earlier conversation, and starts a new one", async () => {
  routes[`GET ${ALL}`] = [talk()];
  routes[`GET ${ONE}`] = talk({});
  renderAs(dana, sidebar());
  press("Earlier conversations");
  await wait();
  const list = within(
    screen.getByRole("list", { name: "Earlier conversations" }),
  );
  fireEvent.click(list.getByRole("button", { name: /What needs me\?/ }));
  await wait();
  expect(screen.getByText("Nothing does.")).toBeDefined();
  press("New conversation");
  expect(screen.getByText("Hello, Dana.")).toBeDefined();
});

it("says so when there are no earlier conversations", async () => {
  routes[`GET ${ALL}`] = [];
  renderAs(dana, sidebar());
  press("Earlier conversations");
  await wait();
  expect(screen.getByText("You have no earlier conversations.")).toBeDefined();
});

it("starts afresh when a reseed has deleted the conversation", async () => {
  saveConversation(dana.handler_id, "copilot-1");
  renderAs(dana, sidebar());
  await wait();
  expect(screen.getByText("Hello, Dana.")).toBeDefined();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("has the page refresh once a step has changed something", async () => {
  function APage() {
    const { data } = useResource<string>("/api/page", null);
    return <p>{data}</p>;
  }
  routes["GET /api/page"] = "Held";
  render(<APage />);
  const doing = (state: "working" | "done", kind: "claims" | "action") =>
    talk({ ...atWork, steps: [card({ state, kind })] });
  await reopened({ ...atWork, steps: [card({ state: "working" })] });
  routes[`GET ${ONE}`] = doing("done", "claims");
  await wait(1000);
  routes[`GET ${ONE}`] = doing("working", "action");
  await wait(1000);
  expect(requests("GET /api/page")).toHaveLength(1);
  routes["GET /api/page"] = "Paid";
  routes[`GET ${ONE}`] = doing("done", "action");
  await wait(1000);
  expect(screen.getByText("Paid")).toBeDefined();
  await wait(1000);
  expect(requests("GET /api/page")).toHaveLength(2);
});

it("formats an answer, with a link for each claim that has a page", () => {
  const text = [
    "Look at **CLM-1012**, `EV3-CLM-1001` and CLM-0412:",
    "",
    "- One",
    "- Two",
    "",
    "| Claim | Payout |",
    "| --- | --- |",
    "| CLM-1003 | $3,750.00 |",
  ].join("\n");
  const { container } = render(<Answer text={text} />);
  const links = screen.getAllByRole("link");
  expect(links.map((link) => link.getAttribute("href"))).toEqual([
    "#/claims/CLM-1012",
    "#/claims/EV3-CLM-1001",
    "#/claims/CLM-1003",
  ]);
  expect(container.querySelector("strong")?.textContent).toBe("CLM-1012");
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(screen.getByRole("cell", { name: "$3,750.00" })).toBeDefined();
});

it("shows HTML as text, and neither fetches a picture nor links elsewhere", () => {
  const text =
    'An <img src="https://x.example/a.png"> tag.\n\n' +
    "![A picture](https://x.example/b.png) [Pay here](https://x.example) " +
    "[A claim](#/claims/CLM-1012)";
  const { container } = render(<Answer text={text} />);
  expect(container.querySelector("img")).toBeNull();
  expect(container.textContent).toContain(
    'An <img src="https://x.example/a.png"> tag.',
  );
  expect(container.textContent).toContain("Pay here");
  expect(screen.getAllByRole("link")).toHaveLength(1);
});
