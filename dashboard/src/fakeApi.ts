import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { createElement } from "react";
import { vi } from "vitest";
import type {
  Averages,
  Claim,
  ClaimSummary,
  Dispatch,
  Evaluation,
  EvaluationClaim,
  Handler,
  Policy,
  Proposal,
  RoundDetail,
  Settings,
  Step,
  Version,
} from "./api";
import { SignedInHandler } from "./handler";

/** A response with a status other than 200. */
export class Reply {
  constructor(
    readonly status: number,
    readonly body: unknown,
  ) {}
}

/** Stub fetch with routes keyed by "METHOD /path"; tests can change them. */
export function serve(routes: Record<string, unknown>) {
  const fetchMock = vi.fn((input: string, init?: RequestInit) => {
    const route = routes[`${init?.method ?? "GET"} ${input}`];
    let reply = new Reply(200, route);
    if (route instanceof Reply) reply = route;
    if (route === undefined) reply = new Reply(404, { detail: "Not found" });
    return Promise.resolve(Response.json(reply.body, { status: reply.status }));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function summary(overrides: Partial<ClaimSummary> = {}): ClaimSummary {
  return {
    claim_id: "CLM-1001",
    customer_name: "Maya Patel",
    claim_type: "trip_delay",
    summary: "Flight home canceled",
    amount_claimed: 420,
    submitted_on: "2026-06-24",
    status: "waiting",
    decision: null,
    payout: null,
    ...overrides,
  };
}

export function claim(overrides: Partial<Claim> = {}): Claim {
  return {
    claim_id: "CLM-1001",
    policy_id: "POL-2001",
    customer_id: "CUS-3001",
    claim_type: "trip_delay",
    submitted_on: "2026-06-24",
    incident_date: "2026-06-18",
    incident_location: "Rome, Italy",
    summary: "Flight home canceled",
    story: "My flight home from Rome was canceled.",
    items: [
      { description: "Airport hotel", category: "accommodation", amount: 245 },
      { description: "Taxis", category: "transport", amount: 175 },
    ],
    amount_claimed: 420,
    documents: [
      {
        name: "Hotel receipt",
        type: "receipt",
        content: "One night, $245.00.",
      },
    ],
    status: "waiting",
    attempts: 0,
    thread_id: null,
    decision: null,
    needs_sign_off: false,
    sign_off: null,
    payment: null,
    sent_back: [],
    amendment: null,
    to_amend: null,
    evaluation_id: null,
    ...overrides,
  };
}

export function dispatch(overrides: Partial<Dispatch> = {}): Dispatch {
  return {
    run_id: 1,
    agents: 3,
    version: 1,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    status: "running",
    stop_reason: null,
    started_at: "2026-12-28T10:00:00.000+00:00",
    finished_at: null,
    claims: [],
    summary: null,
    cost: 0,
    ...overrides,
  };
}

export function evaluationClaim(
  overrides: Partial<EvaluationClaim> = {},
): EvaluationClaim {
  return {
    claim_id: "EV3-CLM-1001",
    copy_of: "CLM-1001",
    summary: "Flight home canceled",
    status: "decided",
    decision: "approve",
    payout: 420,
    reason: "Covered.",
    handler_decision: "approve",
    handler_payout: 420,
    right: true,
    mistake_cost: 0,
    grade: { score: 2.1, letter: "B", same_grounds: 0.93, same_section: 0.41 },
    cost: 0.0012,
    seconds: 9.42,
    ...overrides,
  };
}

export function evaluation(overrides: Partial<Evaluation> = {}): Evaluation {
  return {
    run_id: 3,
    claim_set: "evaluation",
    tiny: false,
    agents: 25,
    version: 1,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    status: "finished",
    stop_reason: null,
    started_at: "2026-12-28T10:00:00.000+00:00",
    finished_at: "2026-12-28T10:01:05.000+00:00",
    claim_count: 25,
    judge_cost: 0.0011,
    scores: {
      decision_accuracy: 0.84,
      accuracy: 0.76,
      cost_of_mistakes: 3591,
      straight_through: 0.8,
      grade: 1.92,
      graded: 24,
      cost_per_claim: 0.0031,
      seconds_per_claim: 21.5,
      model_seconds_per_claim: 13.4,
    },
    claims: [evaluationClaim()],
    ...overrides,
  };
}

export const policy: Policy = {
  policy_id: "POL-2001",
  plan: "premium",
  add_ons: ["electronics_plus"],
  purchased_on: "2026-04-22",
  trip: {
    destination: "Rome, Italy",
    departs_on: "2026-06-10",
    returns_on: "2026-06-18",
    trip_cost: 3100,
  },
  travelers: ["Maya Patel"],
  plan_details: { name: "UnderCover Premium", deductible: 50 },
};

export const history = {
  customer_id: "CUS-3001",
  customer_since: "2023-04-11",
  previous_claims: [
    {
      claim_id: "CLM-0412",
      filed_on: "2024-08-19",
      claim_type: "baggage_delay",
      summary: "Checked bag arrived 30 hours late",
      outcome: "approved",
      amount_paid: 140,
    },
  ],
};

export const dana: Handler = {
  handler_id: "HND-01",
  name: "Dana Whitfield",
  role: "Senior Claims Handler",
  can_approve_over_limit: true,
};

export const marcus: Handler = {
  handler_id: "HND-02",
  name: "Marcus Oyelaran",
  role: "Claims Handler",
  can_approve_over_limit: false,
};

/** Show a page as it looks to a signed-in handler. */
export function renderAs(handler: Handler, page: ReactNode) {
  return render(createElement(SignedInHandler, { value: handler }, page));
}

/** What Supabase Auth sends back for a sign-in. */
export const session = {
  access_token: "a-token",
  token_type: "bearer",
  expires_in: 3600,
  expires_at: 4102444800,
  refresh_token: "a-refresh-token",
  user: { id: "user-1", aud: "authenticated", email: "dana@example.com" },
};

export const SIGN_IN = `POST ${import.meta.env.VITE_SUPABASE_URL}/auth/v1/token?grant_type=password`;

export function step(
  step_id: number,
  kind: Step["kind"],
  content: string,
  overrides: Partial<Step> = {},
): Step {
  return {
    step_id,
    kind,
    content,
    sources: [],
    created_at: "2026-12-09T03:10:45+00:00",
    ...overrides,
  };
}

export const approved = {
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

/** The routes a claim view needs, for claim CLM-1001. */
export function claimRoutes(current: Claim, steps: Step[] = []) {
  return {
    "GET /api/claims/CLM-1001": current,
    "GET /api/claims/CLM-1001/steps": steps,
    "GET /api/policies/POL-2001": policy,
    "GET /api/customers/CUS-3001/history": history,
  } as Record<string, unknown>;
}

export function version(overrides: Partial<Version> = {}): Version {
  return {
    version: 1,
    model: "openai/gpt-6-luna",
    reasoning_effort: "low",
    reason: "The first version, as our team wrote it.",
    state: "kept",
    current: true,
    based_on: null,
    approved_by: null,
    created_at: "2026-12-28T10:00:00+00:00",
    round_id: null,
    held_out: averages(),
    ...overrides,
  };
}

export function averages(overrides: Partial<Averages> = {}): Averages {
  return {
    runs: 2,
    decision_accuracy: 0.8,
    accuracy: 0.76,
    cost_of_mistakes: 900,
    straight_through: 0.8,
    grade: 1.5,
    cost_per_claim: 0.0012,
    seconds_per_claim: 130,
    model_seconds_per_claim: 13.4,
    ...overrides,
  };
}

export const settings: Settings = {
  approval_limit: 1000,
  accuracy_floor: 0.6,
  grade_floor: 1,
  accuracy_noise: 0.1,
  grade_noise: 0.15,
  cost_noise: 0.15,
  time_noise: 0.15,
  accuracy_tolerance: 0.1,
  grade_tolerance: 0.15,
  cost_tolerance: 1,
  time_tolerance: 0.25,
  round_limit: 0.5,
  agents: 25,
};

export function proposal(overrides: Partial<Proposal> = {}): Proposal {
  const luna = { model: "openai/gpt-6-luna", reasoning_effort: "low" };
  return {
    proposal_id: 4,
    kind: "change",
    based_on: 1,
    before: luna,
    after: { ...luna, reasoning_effort: "medium" },
    lines: [{ kind: "added", text: "Check every exclusion." }],
    reason: "It approves claims our handlers refer.",
    created_at: "2026-12-28T10:05:00+00:00",
    decision: null,
    decision_reason: null,
    decided_by: null,
    decided_at: null,
    ...overrides,
  };
}

export function round(overrides: Partial<RoundDetail> = {}): RoundDetail {
  return {
    round_id: 1,
    stage: "improving",
    progress: null,
    recipe_version: 1,
    settings,
    base_version: 1,
    version: null,
    tried: null,
    reason: null,
    verdict: null,
    why: null,
    before: null,
    after: null,
    note: null,
    cost: 0.0912,
    started_by: "Dana Whitfield",
    started_at: "2026-12-28T10:00:00.000+00:00",
    finished_at: null,
    proposals: [],
    ...overrides,
  };
}

/** The routes the Improvement page needs, with one round. */
export function improvementRoutes(
  one: RoundDetail | null,
): Record<string, unknown> {
  return {
    "GET /api/rounds": one ? [one] : [],
    "GET /api/rounds/1": one,
    "GET /api/configuration/versions": [version()],
    "GET /api/recipes": [
      {
        version: 1,
        recipe: "1. Call read_results.",
        reason: "The first recipe, from our team's lab.",
        approved_by: null,
        created_at: "2026-12-28T10:00:00+00:00",
        round_id: null,
      },
    ],
    "GET /api/recipes/1/diff": { version: 1, based_on: null, lines: [] },
  };
}

/** The routes the configuration pages need, with a second version rolled back. */
export function configurationRoutes(): Record<string, unknown> {
  const luna = { model: "openai/gpt-6-luna", reasoning_effort: "low" };
  const first = {
    version: 1,
    instructions: "You are the UnderCover Agent.",
    ...luna,
  };
  const path = "GET /api/configuration/versions";
  return {
    "GET /api/configuration/current": first,
    [path]: [
      version({
        version: 2,
        reason: "Adds a rule for repeat claims.",
        state: "rolled_back",
        current: false,
        based_on: 1,
        approved_by: "Dana Whitfield",
      }),
      version(),
    ],
    [`${path}/1`]: first,
    [`${path}/2`]: { ...first, version: 2, instructions: "The new text." },
    [`${path}/2/diff`]: {
      version: 2,
      based_on: 1,
      before: luna,
      after: { ...luna, reasoning_effort: "medium" },
      lines: [
        { kind: "removed", text: "You are the UnderCover Agent." },
        { kind: "added", text: "The new text." },
        { kind: "gap", text: "" },
        { kind: "same", text: "The end." },
      ],
    },
  };
}
