import type { Version } from "./api";
import { gradeText, percent, versionLabels } from "./format";

const WIDTH = 480;
const HEIGHT = 190;
const LEFT = 44;
const RIGHT = 16;
const TOP = 26;
const BOTTOM = 40;
/** With more versions than this, only the first and last are labeled. */
const LABELED = 8;

interface Point {
  version: number;
  value: number;
  state: string;
  kept: boolean;
}

/** One measure of each version tried. Two measures are two charts, as their scales
 * differ. */
function Chart({
  name,
  points,
  ticks,
  show,
}: Readonly<{
  name: string;
  points: Point[];
  ticks: number[];
  show: (value: number) => string;
}>) {
  const top = ticks[ticks.length - 1];
  const step = (WIDTH - LEFT - RIGHT) / points.length;
  const x = (i: number) => LEFT + step * (i + 0.5);
  const y = (value: number) =>
    HEIGHT - BOTTOM - (value / top) * (HEIGHT - TOP - BOTTOM);
  const labeled = (i: number) =>
    points.length <= LABELED || i === 0 || i === points.length - 1;
  const said = points
    .map((p) => `version ${String(p.version)} ${show(p.value)}, ${p.state}`)
    .join("; ");
  return (
    <figure className="chart">
      <figcaption>{name}</figcaption>
      <svg
        viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
        role="img"
        aria-label={`${name}: ${said}`}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              className="grid"
              x1={LEFT}
              x2={WIDTH - RIGHT}
              y1={y(tick)}
              y2={y(tick)}
            />
            <text
              className="tick"
              x={LEFT - 8}
              y={y(tick) + 4}
              textAnchor="end"
            >
              {show(tick)}
            </text>
          </g>
        ))}
        {points.map((p, i) => (
          <g key={p.version}>
            <title>{`Version ${String(p.version)}: ${show(p.value)}, ${p.state}`}</title>
            {/* A target bigger than the mark, for the pointer. */}
            <rect
              x={x(i) - step / 2}
              y={TOP}
              width={step}
              height={HEIGHT - TOP - BOTTOM}
              fill="transparent"
            />
            <circle
              className={p.kept ? "kept" : "not-kept"}
              cx={x(i)}
              cy={y(p.value)}
              r={6}
            />
            {labeled(i) && (
              <>
                <text className="value" x={x(i)} y={y(p.value) - 12}>
                  {show(p.value)}
                </text>
                <text className="tick" x={x(i)} y={HEIGHT - 18}>
                  {`v${String(p.version)}`}
                </text>
              </>
            )}
          </g>
        ))}
      </svg>
    </figure>
  );
}

function pointsOf(versions: Version[], measure: "accuracy" | "grade"): Point[] {
  return versions
    .flatMap((v) =>
      v.held_out
        ? {
            version: v.version,
            value: v.held_out[measure],
            state: versionLabels[v.state].toLowerCase(),
            kept: v.state === "kept",
          }
        : [],
    )
    .sort((a, b) => a.version - b.version);
}

/** Each version's average scores on the held-out claims, oldest first. */
export function ScoreChart({ versions }: Readonly<{ versions: Version[] }>) {
  const accuracy = pointsOf(versions, "accuracy");
  if (accuracy.length === 0) {
    return (
      <p className="muted empty">
        No version has held-out scores yet. The first round measures the current
        one.
      </p>
    );
  }
  return (
    <>
      <div className="charts">
        <Chart
          name="Accuracy"
          points={accuracy}
          ticks={[0, 0.5, 1]}
          show={percent}
        />
        <Chart
          name="Judge's grade, 0 to 3"
          points={pointsOf(versions, "grade")}
          ticks={[0, 1, 2, 3]}
          show={(value) =>
            Number.isInteger(value) ? String(value) : gradeText(value)
          }
        />
      </div>
      <p className="key muted small">
        <span className="dot kept" /> Kept
        <span className="dot not-kept" /> Not kept
      </p>
    </>
  );
}
