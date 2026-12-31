import type { Source } from "./api";

export type CopilotKind =
  "claims" | "customers" | "context" | "work" | "memory" | "action";
export type StepState = "working" | "done" | "refused" | "failed";
export type TurnState = "working" | "waiting" | "done" | "failed" | "stopped";

export interface CopilotStep {
  step_id: number;
  tool: string;
  kind: CopilotKind;
  /** Its main input, in a few words. */
  about: string;
  /** Everything it was asked, as JSON. */
  asked: string;
  state: StepState;
  result: string | null;
  sources: Source[];
  seconds: number;
}

export interface Confirmation {
  claim_id: string;
  customer_name: string;
  amount: number;
  reason: string;
}

export interface Turn {
  turn_id: number;
  message: string;
  state: TurnState;
  steps: CopilotStep[];
  confirmation: Confirmation | null;
  answer: string | null;
  error: string | null;
  model_calls: number;
  cost: number;
  seconds: number;
}

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  created_at: string;
}

export interface Conversation extends ConversationSummary {
  turns: Turn[];
}

export const CONVERSATIONS = "/api/copilot/conversations";
