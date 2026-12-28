import type { Configuration as Current, Version, VersionDiff } from "./api";
import { Diff } from "./Diff";
import { gradeText, modelName, percent, versionLabels, when } from "./format";
import { PageHeader, Pending, Stale } from "./Page";
import { Badge } from "./StatusBadge";
import { useResource } from "./useResource";

const VERSIONS_POLL_MS = 5000;

function VersionBadge({ version }: Readonly<{ version: Version }>) {
  const state = version.current ? "current" : version.state;
  return (
    <Badge kind={state}>
      {version.current ? "Current" : versionLabels[version.state]}
    </Badge>
  );
}

function VersionRow({ version }: Readonly<{ version: Version }>) {
  return (
    <tr>
      <td>
        <a href={`#/configuration/${String(version.version)}`}>
          Version {version.version}
        </a>
        <div className="muted small nowrap">{when(version.created_at)}</div>
      </td>
      <td>
        <VersionBadge version={version} />
      </td>
      <td>{modelName(version)}</td>
      <td className="amount">
        {version.held_out && percent(version.held_out.accuracy)}
      </td>
      <td className="amount">
        {version.held_out && gradeText(version.held_out.grade)}
      </td>
      <td className="wide">{version.reason}</td>
      <td>
        {version.round_id === null ? (
          "Our team"
        ) : (
          <a href={`#/improvement/${String(version.round_id)}`}>
            Improver, round {version.round_id}
          </a>
        )}
      </td>
      <td>{version.approved_by ?? "Our team"}</td>
    </tr>
  );
}

function CurrentVersion() {
  const { data, error } = useResource<Current>(
    "/api/configuration/current",
    null,
  );
  if (data === null) return <Pending error={error} />;
  return (
    <>
      <p className="muted">
        Version {data.version}, {modelName(data)}. Every dispatch and every
        evaluation started on the Scoreboard uses it.
      </p>
      <pre className="instructions">{data.instructions}</pre>
    </>
  );
}

export function Configuration() {
  const { data: versions, error } = useResource<Version[]>(
    "/api/configuration/versions",
    VERSIONS_POLL_MS,
  );
  if (versions === null) return <Pending error={error} />;
  return (
    <section>
      <Stale error={error} />
      <PageHeader title="Configuration">
        The claim agent&apos;s instructions, model and reasoning effort, kept in
        versions.
      </PageHeader>
      <div className="panel">
        <h2>Versions</h2>
        <table>
          <thead>
            <tr>
              <th>Version</th>
              <th>Status</th>
              <th>Model</th>
              <th className="amount">Held-out accuracy</th>
              <th className="amount">Held-out grade</th>
              <th>Reason</th>
              <th>Proposed by</th>
              <th>Approved by</th>
            </tr>
          </thead>
          <tbody>
            {versions.map((v) => (
              <VersionRow key={v.version} version={v} />
            ))}
          </tbody>
        </table>
      </div>
      <div className="panel">
        <h2>The current instructions</h2>
        <CurrentVersion key={versions.find((v) => v.current)?.version} />
      </div>
    </section>
  );
}

export function SetupChange({
  before,
  after,
}: Readonly<Pick<VersionDiff, "before" | "after">>) {
  const same = before !== null && modelName(before) === modelName(after);
  return (
    <dl>
      <dt>Model before</dt>
      <dd>{before ? modelName(before) : "None"}</dd>
      <dt>Model after</dt>
      <dd>
        {modelName(after)}
        {same && <span className="muted"> (no change)</span>}
      </dd>
    </dl>
  );
}

/** One version: why it was made and what it changed. */
export function VersionView({ version }: Readonly<{ version: string }>) {
  const path = `/api/configuration/versions/${version}`;
  const { data: used, error: usedError } = useResource<Current>(path, null);
  const { data: diff, error: diffError } = useResource<VersionDiff>(
    `${path}/diff`,
    null,
  );
  const { data: versions, error: listError } = useResource<Version[]>(
    "/api/configuration/versions",
    null,
  );
  const listed = versions?.find((v) => String(v.version) === version);
  if (used === null || diff === null || !listed) {
    return <Pending error={usedError ?? diffError ?? listError} />;
  }
  return (
    <section>
      <PageHeader
        title={`Version ${version}`}
        aside={<VersionBadge version={listed} />}
        back={{ href: "#/configuration", label: "the configuration" }}
      >
        {listed.reason}
      </PageHeader>
      {diff.based_on !== null && (
        <div className="panel">
          <h2>
            What changed from version {diff.based_on} to version {diff.version}
          </h2>
          <SetupChange before={diff.before} after={diff.after} />
          <Diff lines={diff.lines} />
        </div>
      )}
      <div className="panel">
        <h2>Instructions</h2>
        <p className="muted">{modelName(used)}</p>
        <pre className="instructions">{used.instructions}</pre>
      </div>
    </section>
  );
}
