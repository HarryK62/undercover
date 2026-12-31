import { useState } from "react";
import type { Claim, Decision, Item } from "./api";
import { DecisionForm } from "./DecisionForm";
import { label } from "./format";
import { useConfirmed } from "./useConfirmed";

const BENEFITS = [
  "trip_cancellation",
  "trip_interruption",
  "trip_delay",
  "baggage_delay",
  "baggage",
  "passport",
  "emergency_medical",
];
/** The kinds of line, which decide its limit. Some have a limit for each item, night
 * or stretch of 24 hours, so they need to know how many. */
const KINDS: Record<string, { count?: "quantity" | "nights" | "hours" }> = {
  item: { count: "quantity" },
  electronics: { count: "quantity" },
  cash: {},
  expense: {},
  hotel: { count: "nights" },
  meals_without_receipts: { count: "hours" },
};
/** The most characters a section may have, as the backend checks. */
const LONGEST_SECTION = 200;

interface Row {
  description: string;
  claimed: number;
  amount: string;
  kind: string;
  count: string;
}

function kindOf(item: Item, claimType: string): string {
  if (item.category === "electronics") return "electronics";
  if (item.category === "accommodation") return "hotel";
  return claimType.startsWith("baggage") ? "item" : "expense";
}

/** One thing is the usual, but nights and hours are for the handler to say. */
const firstCount = (kind: string) =>
  KINDS[kind].count === "quantity" ? "1" : "";

const rowsOf = (claim: Claim): Row[] =>
  claim.items.map((item) => {
    const kind = kindOf(item, claim.claim_type);
    return {
      description: item.description,
      claimed: item.amount,
      amount: String(item.amount),
      kind,
      count: firstCount(kind),
    };
  });

function lineOf(row: Row) {
  const { count } = KINDS[row.kind];
  return {
    description: row.description,
    amount: Number(row.amount),
    kind: row.kind,
    quantity: 1,
    nights: 0,
    hours: 0,
    ...(count ? { [count]: Number(row.count) } : {}),
  };
}

function CoveredItem({
  row,
  onChange,
}: Readonly<{ row: Row; onChange: (row: Row) => void }>) {
  const { count } = KINDS[row.kind];
  const covered = Number(row.amount) > 0;
  return (
    <fieldset className="covered">
      <legend>{row.description}</legend>
      <label className="field">
        Covered
        <input
          type="number"
          min={0}
          max={row.claimed}
          step="0.01"
          required
          value={row.amount}
          onChange={(event) => {
            onChange({ ...row, amount: event.target.value });
          }}
        />
      </label>
      <label className="field">
        Kind
        <select
          value={row.kind}
          onChange={(event) => {
            const kind = event.target.value;
            onChange({ ...row, kind, count: firstCount(kind) });
          }}
        >
          {Object.keys(KINDS).map((kind) => (
            <option key={kind} value={kind}>
              {label(kind)}
            </option>
          ))}
        </select>
      </label>
      {count && covered && (
        <label className="field">
          {label(count)}
          <input
            type="number"
            min={count === "hours" ? 0.5 : 1}
            step={count === "hours" ? 0.5 : 1}
            required
            value={row.count}
            onChange={(event) => {
              onChange({ ...row, count: event.target.value });
            }}
          />
        </label>
      )}
      <button
        type="button"
        className="secondary"
        aria-label={`Leave out ${row.description}`}
        onClick={() => {
          onChange({ ...row, amount: "0" });
        }}
      >
        Leave out
      </button>
    </fieldset>
  );
}

/** A handler's own decision on a claim the agent referred to them. For an approval
 * they say what is covered, and our app works out the payout, which they confirm. */
export function Settle({
  claim,
  referral,
  canApprove,
  onAnswered,
}: Readonly<{
  claim: Claim;
  referral: Decision;
  /** Whether to offer an approval, as well as a decline. */
  canApprove: boolean;
  onAnswered: () => void;
}>) {
  const [choice, setChoice] = useState<"approve" | "decline" | null>(null);
  const [benefit, setBenefit] = useState(claim.claim_type);
  const [rows, setRows] = useState(() => rowsOf(claim));
  const [others, setOthers] = useState("0");
  // The security check has no section of the wording to start from, only its name.
  const [section, setSection] = useState(
    referral.section === referral.decided_by ? "" : referral.section,
  );
  const [reason, setReason] = useState("");
  const decision = useConfirmed(
    `/api/claims/${claim.claim_id}/settlement`,
    onAnswered,
  );

  if (choice === null) {
    return (
      <div className="actions">
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setChoice("decline");
          }}
        >
          Decline
        </button>
        {canApprove && (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setChoice("approve");
            }}
          >
            Approve
          </button>
        )}
      </div>
    );
  }
  const approves = choice === "approve";
  const check = () => {
    const lines = rows.filter((row) => Number(row.amount) > 0).map(lineOf);
    const covered = { benefit, lines, paid_by_others: Number(others) };
    decision.check({
      decision: choice,
      covered: approves ? covered : null,
      section: section.trim(),
      reason: reason.trim(),
    });
  };
  return (
    <DecisionForm
      name={approves ? "Approve the claim" : "Decline the claim"}
      action={approves ? "Work out the payout" : "Decline"}
      reason={reason}
      onReason={setReason}
      onCheck={check}
      onCancel={() => {
        setChoice(null);
        decision.clear();
      }}
      decision={decision}
    >
      <p>
        {approves
          ? "Say what is covered. Our limits and the deductible come off it, and the agent's referral stays on the claim."
          : "Nothing is paid, and the agent's referral stays on the claim."}
      </p>
      {approves && (
        <>
          <label className="field">
            Paid under
            <select
              value={benefit}
              onChange={(event) => {
                setBenefit(event.target.value);
              }}
            >
              {BENEFITS.map((each) => (
                <option key={each} value={each}>
                  {label(each)}
                </option>
              ))}
            </select>
          </label>
          {rows.map((row, i) => (
            <CoveredItem
              key={`${String(i)} ${row.description}`}
              row={row}
              onChange={(changed) => {
                setRows(rows.with(i, changed));
              }}
            />
          ))}
          <label className="field">
            Already paid or refunded by others
            <input
              type="number"
              min={0}
              step="0.01"
              required
              value={others}
              onChange={(event) => {
                setOthers(event.target.value);
              }}
            />
          </label>
        </>
      )}
      <label className="field">
        Section of the policy wording
        <input
          required
          maxLength={LONGEST_SECTION}
          value={section}
          onChange={(event) => {
            setSection(event.target.value);
          }}
        />
      </label>
    </DecisionForm>
  );
}
