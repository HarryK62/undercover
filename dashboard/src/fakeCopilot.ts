import type { Conversation, CopilotStep, Turn } from "./copilotApi";

export const CONVERSATION = "copilot-1";
export const ALL = "/api/copilot/conversations";
export const ONE = `${ALL}/${CONVERSATION}`;

export function card(overrides: Partial<CopilotStep> = {}): CopilotStep {
  return {
    step_id: 1,
    tool: "get_claim",
    kind: "claims",
    about: "CLM-1012",
    asked: '{"claim_id": "CLM-1012", "agents": 3}',
    state: "done",
    result: "status: awaiting signoff",
    sources: [],
    seconds: 1.24,
    ...overrides,
  };
}

export function turn(overrides: Partial<Turn> = {}): Turn {
  return {
    turn_id: 1,
    message: "What needs me?",
    state: "done",
    steps: [],
    confirmation: null,
    answer: "Nothing does.",
    error: null,
    model_calls: 2,
    cost: 0.0031,
    seconds: 9.42,
    ...overrides,
  };
}

export const atWork: Partial<Turn> = { state: "working", answer: null };

export const waiting: Partial<Turn> = {
  state: "waiting",
  answer: null,
  confirmation: {
    claim_id: "CLM-1003",
    customer_name: "Maya Patel",
    amount: 3750,
    reason: "Covered by Emergency Medical.",
  },
};

export function talk(...turns: Partial<Turn>[]): Conversation {
  return {
    conversation_id: CONVERSATION,
    title: "What needs me?",
    created_at: "2026-12-31T10:00:00.000+00:00",
    turns: turns.map((each, at) => turn({ turn_id: at + 1, ...each })),
  };
}
