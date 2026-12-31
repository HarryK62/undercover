import { auth, signOut } from "./auth";

export type Status =
  | "waiting"
  | "in_progress"
  | "awaiting_signoff"
  | "sent_back"
  | "decided"
  | "needs_handler";
export type DecisionKind = "approve" | "decline" | "refer";
export type StepKind =
  | "check"
  | "tool_call"
  | "tool_result"
  | "lookup"
  | "memory_search"
  | "memory_save"
  | "refusal"
  | "reply"
  | "error"
  | "payment"
  | "sent_back"
  | "amended";
export type RunStatus = "running" | "finished" | "stopped";

export interface ClaimSummary {
  claim_id: string;
  customer_name: string;
  claim_type: string;
  summary: string;
  amount_claimed: number;
  submitted_on: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
}

export interface Item {
  description: string;
  category: string;
  amount: number;
}

export interface ClaimDocument {
  name: string;
  type: string;
  content: string;
}

export interface Calculation {
  lines: { step: string; amount: number }[];
  payout: number;
}

export interface Decision {
  decision: DecisionKind;
  payout: number;
  reason: string;
  section: string;
  /** How an approval's payout was worked out, or null for the others. */
  calculation: Calculation | null;
  /** Who or what made it, such as "UnderCover Agent, version 1". */
  decided_by: string;
  manual_version: string;
  decided_at: string;
}

export interface Payment {
  amount: number;
  signed_off_by: string | null;
  signed_off_at: string | null;
  paid_at: string;
}

export interface SignOff {
  handler_id: string;
  signed_off_at: string;
}

/** A decision a handler sent back, with the note the agent decides it again by. */
export interface SentBack {
  sent_back_id: number;
  decision: Decision;
  note: string;
  sent_by: string;
  sent_at: string;
}

/** What the agent had recorded on a claim a handler then amended or settled. */
export interface Amendment {
  decision: Decision;
  /** The agent's calculation, if it had made one. */
  calculation: Calculation | null;
  amended_by: string;
  amended_at: string;
}

/** The amounts a handler may lower or leave out, without the deductions. */
export interface Amendable {
  lines: { line: number; step: string; amount: number }[];
  payout: number;
}

/** A decision or a payment to confirm, from our records. */
export interface Confirmation {
  claim_id: string;
  customer_name: string;
  amount: number;
  reason: string;
  /** Only for an amended payout: what it was, and the lines that change. */
  was?: number;
  changes?: { step: string; was: number; now: number }[];
  /** Only for a claim the agent referred: the handler's decision on it. */
  decision?: "approve" | "decline";
  section?: string;
  calculation?: Calculation | null;
}

export interface Claim {
  claim_id: string;
  policy_id: string;
  customer_id: string;
  claim_type: string;
  submitted_on: string;
  incident_date: string;
  incident_location: string;
  summary: string;
  story: string;
  items: Item[];
  amount_claimed: number;
  documents: ClaimDocument[];
  status: Status;
  attempts: number;
  thread_id: string | null;
  decision: Decision | null;
  needs_sign_off: boolean;
  sign_off: SignOff | null;
  payment: Payment | null;
  sent_back: SentBack[];
  amendment: Amendment | null;
  /** Null unless a handler may still amend the payout. */
  to_amend: Amendable | null;
  /** The evaluation this copy was made for, if it is one. */
  evaluation_id: number | null;
}

export interface Policy {
  policy_id: string;
  plan: string;
  add_ons: string[];
  purchased_on: string;
  trip: {
    destination: string;
    departs_on: string;
    returns_on: string;
    trip_cost: number;
  };
  travelers: string[];
  plan_details: { name: string; deductible: number };
}

export interface ClaimHistory {
  customer_id: string;
  customer_since: string;
  previous_claims: {
    claim_id: string;
    filed_on: string;
    claim_type: string;
    summary: string;
    outcome: string;
    amount_paid: number;
  }[];
}

export interface Handler {
  handler_id: string;
  name: string;
  role: string;
  can_approve_over_limit: boolean;
}

/** A file of the context layer, and where it comes from. */
export interface Source {
  file: string;
  system: string;
  owner: string;
  reviewed: string;
}

export interface Step {
  step_id: number;
  kind: StepKind;
  content: string;
  /** The files a lookup's answer came from. No other step has any. */
  sources: Source[];
  created_at: string;
}

/** What a dispatch and an evaluation both record. */
export interface Run {
  run_id: number;
  agents: number;
  version: number;
  model: string;
  reasoning_effort: string;
  status: RunStatus;
  /** Why it stopped, if it did. */
  stop_reason: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface DispatchClaim {
  claim_id: string;
  summary: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
  cost: number;
  seconds: number;
}

export interface DispatchSummary {
  approved: number;
  declined: number;
  referred: number;
  held: { claim_id: string; payout: number }[];
  sent_back: string[];
  left_for_handler: string[];
  in_progress: string[];
  waiting: string[];
}

export interface Dispatch extends Run {
  claims: DispatchClaim[];
  summary: DispatchSummary | null;
  cost: number;
}

export type ClaimSet = "evaluation" | "held_out";

export interface Grade {
  score: number;
  letter: "F" | "C" | "B" | "A";
  /** How likely the agent gave the handler's grounds, and named their section. */
  same_grounds: number;
  same_section: number;
}

export interface Scores {
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  /** The average of the claims the judge graded, or null if it graded none. */
  grade: number | null;
  graded: number;
  cost_per_claim: number;
  seconds_per_claim: number;
  model_seconds_per_claim: number;
}

export interface EvaluationSummary extends Run {
  claim_set: ClaimSet;
  tiny: boolean;
  claim_count: number;
  judge_cost: number;
  scores: Scores | null;
}

export interface EvaluationClaim {
  claim_id: string;
  copy_of: string;
  summary: string;
  status: Status;
  decision: DecisionKind | null;
  payout: number | null;
  reason: string | null;
  handler_decision: DecisionKind;
  handler_payout: number;
  right: boolean | null;
  mistake_cost: number | null;
  grade: Grade | null;
  cost: number;
  seconds: number;
}

export interface Evaluation extends EvaluationSummary {
  claims: EvaluationClaim[];
}

export interface Configuration {
  version: number;
  instructions: string;
  model: string;
  reasoning_effort: string;
}

export type VersionState = "under_test" | "kept" | "rolled_back" | "stopped";

export interface Version {
  version: number;
  model: string;
  reasoning_effort: string;
  reason: string;
  state: VersionState;
  current: boolean;
  based_on: number | null;
  approved_by: string | null;
  created_at: string;
  /** The round it was proposed in, or null for our team's first version. */
  round_id: number | null;
  /** The average of the held-out evaluations its rounds ran. */
  held_out: Averages | null;
}

/** The averages of a version's evaluations on one set. */
export interface Averages {
  runs: number;
  decision_accuracy: number;
  accuracy: number;
  cost_of_mistakes: number;
  straight_through: number;
  grade: number;
  cost_per_claim: number;
  seconds_per_claim: number;
  model_seconds_per_claim: number;
}

export interface Recipe {
  version: number;
  recipe: string;
  reason: string;
  approved_by: string | null;
  created_at: string;
  round_id: number | null;
}

export interface RecipeDiff {
  version: number;
  based_on: number | null;
  lines: DiffLine[];
}

export interface DiffLine {
  kind: "added" | "removed" | "same" | "gap";
  text: string;
}

export interface Setup {
  model: string;
  reasoning_effort: string;
}

export interface VersionDiff {
  version: number;
  based_on: number | null;
  before: Setup | null;
  after: Setup;
  lines: DiffLine[];
}

export interface AllowedModel {
  model: string;
  reasoning_efforts: string[];
  input_price: number;
  output_price: number;
}

export type SettingName =
  | "approval_limit"
  | "accuracy_floor"
  | "grade_floor"
  | "accuracy_noise"
  | "grade_noise"
  | "cost_noise"
  | "time_noise"
  | "accuracy_tolerance"
  | "grade_tolerance"
  | "cost_tolerance"
  | "time_tolerance"
  | "round_limit"
  | "agents";
export type Settings = Record<SettingName, number>;

export interface SettingChange {
  name: SettingName;
  old: number;
  new: number;
  changed_by: string;
  changed_at: string;
}

export interface SettingsView {
  settings: Settings;
  changes: SettingChange[];
  models: AllowedModel[];
}

export type Stage =
  | "first_evaluations"
  | "improving"
  | "change_waiting"
  | "evaluations"
  | "recipe_waiting"
  | "finished"
  | "stopped";
export type RoundVerdict = "kept" | "rolled_back" | "stopped";

export interface Round {
  round_id: number;
  stage: Stage;
  /** How many of a stage's evaluations have started. */
  progress: { started: number; planned: number } | null;
  recipe_version: number;
  settings: Settings;
  base_version: number;
  version: number | null;
  tried: Setup | null;
  reason: string | null;
  verdict: RoundVerdict | null;
  why: string | null;
  before: Averages | null;
  after: Averages | null;
  note: string | null;
  cost: number;
  started_by: string;
  started_at: string;
  finished_at: string | null;
}

export interface Proposal {
  proposal_id: number;
  kind: "change" | "recipe";
  based_on: number;
  before: Setup | null;
  after: Setup | null;
  lines: DiffLine[];
  reason: string;
  created_at: string;
  decision: "approved" | "rejected" | null;
  decision_reason: string | null;
  decided_by: string | null;
  decided_at: string | null;
}

export interface RoundDetail extends Round {
  proposals: Proposal[];
}

/** A request the backend refused, with why in its message. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function read<T>(response: Response): Promise<T> {
  const body = (await response.json()) as unknown;
  if (!response.ok) {
    const detail = (body as { detail?: unknown }).detail;
    throw new ApiError(
      typeof detail === "string"
        ? detail
        : `The request failed (${String(response.status)})`,
      response.status,
    );
  }
  return body as T;
}

/** Send a request as the signed-in handler. If the backend no longer accepts the
 * sign-in, sign out, which brings back the sign-in page. */
async function signed(path: string, init: RequestInit): Promise<Response> {
  const { data } = await auth.getSession();
  const response = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${data.session?.access_token ?? ""}`,
    },
  });
  if (response.status === 401) await signOut();
  return response;
}

/** Read a record as the signed-in handler. */
export async function get<T>(path: string): Promise<T> {
  return read<T>(await signed(path, {}));
}

export async function getMe(): Promise<Handler> {
  return get<Handler>("/api/me");
}

/** Take an action as the signed-in handler. */
export async function post<T>(path: string, body: object): Promise<T> {
  return read<T>(
    await signed(path, { method: "POST", body: JSON.stringify(body) }),
  );
}

/** Replace a record as the signed-in handler. */
export async function put<T>(path: string, body: object): Promise<T> {
  return read<T>(
    await signed(path, { method: "PUT", body: JSON.stringify(body) }),
  );
}
