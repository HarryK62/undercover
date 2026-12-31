import type { ClaimSummary, Status } from "./api";
import { day, decisionLabels, label, money, statusLabels } from "./format";
import { PageHeader, Pending, Stale } from "./Page";
import { RunPanel } from "./RunPanel";
import { StatusBadge } from "./StatusBadge";
import { useResource } from "./useResource";

const QUEUE_POLL_MS = 3000;
const STATUSES: Status[] = [
  "waiting",
  "in_progress",
  "awaiting_signoff",
  "sent_back",
  "decided",
  "needs_handler",
];

export function Queue() {
  const { data: claims, error } = useResource<ClaimSummary[]>(
    "/api/claims",
    QUEUE_POLL_MS,
  );

  if (claims === null) {
    return <Pending error={error} />;
  }

  return (
    <section>
      <Stale error={error} />
      <PageHeader
        title="Claims queue"
        aside={
          <ul className="counts" aria-label="Claims by status">
            {STATUSES.map((status) => (
              <li key={status} className={`count count-${status}`}>
                <span className="number">
                  {claims.filter((c) => c.status === status).length}
                </span>{" "}
                {statusLabels[status]}
              </li>
            ))}
          </ul>
        }
      >
        Every claim our customers have sent in, and how far each has got.
      </PageHeader>
      <RunPanel pollMs={QUEUE_POLL_MS} />
      <div className="panel">
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Customer</th>
              <th>Type</th>
              <th>Submitted</th>
              <th className="amount">Claimed</th>
              <th>Status</th>
              <th>Decision</th>
              <th className="amount">Approved payout</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td>
                  <a className="mono" href={`#/claims/${claim.claim_id}`}>
                    {claim.claim_id}
                  </a>
                  <div className="muted small">{claim.summary}</div>
                </td>
                <td>{claim.customer_name}</td>
                <td>{label(claim.claim_type)}</td>
                <td className="mono">{day(claim.submitted_on)}</td>
                <td className="amount mono">{money(claim.amount_claimed)}</td>
                <td>
                  <StatusBadge status={claim.status} />
                </td>
                <td>{claim.decision ? decisionLabels[claim.decision] : ""}</td>
                <td className="amount mono">
                  {claim.decision === "approve" && claim.payout !== null
                    ? money(claim.payout)
                    : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
