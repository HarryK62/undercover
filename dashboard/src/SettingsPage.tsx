import { useState } from "react";
import type {
  AllowedModel,
  SettingChange,
  SettingName,
  Settings,
  SettingsView,
} from "./api";
import { put } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { errorText } from "./errors";
import { money, when } from "./format";
import { useHandler } from "./handler";
import { Empty, PageHeader, Pending } from "./Page";
import type { Draft } from "./settingFields";
import {
  draftOf,
  FIELDS,
  fromInput,
  inWords,
  NAMES,
  range,
  settingsOf,
} from "./settingFields";
import type { Theme } from "./theme";
import { readTheme, saveTheme } from "./theme";
import { useResource } from "./useResource";

const MEASURES: {
  name: string;
  floor?: SettingName;
  noise: SettingName;
  tolerance: SettingName;
}[] = [
  {
    name: "Accuracy",
    floor: "accuracy_floor",
    noise: "accuracy_noise",
    tolerance: "accuracy_tolerance",
  },
  {
    name: "Judge's grade, 0 to 3",
    floor: "grade_floor",
    noise: "grade_noise",
    tolerance: "grade_tolerance",
  },
  {
    name: "Cost per claim",
    noise: "cost_noise",
    tolerance: "cost_tolerance",
  },
  {
    name: "Model's time per claim",
    noise: "time_noise",
    tolerance: "time_tolerance",
  },
];

interface Editing {
  draft: Draft;
  allowed: boolean;
  onChange: (name: SettingName, text: string) => void;
}

function SettingInput({
  name,
  draft,
  allowed,
  onChange,
}: Readonly<Editing & { name: SettingName }>) {
  const { label, unit } = FIELDS[name];
  const wrong = fromInput(name, draft[name]) === null;
  return (
    <span className="setting">
      {unit === "money" && <span className="muted">$</span>}
      <input
        className="mono"
        inputMode="decimal"
        aria-label={label}
        aria-invalid={wrong}
        readOnly={!allowed}
        value={draft[name]}
        onChange={(event) => {
          onChange(name, event.target.value);
        }}
      />
      <span className="muted unit">{unit === "percent" && "%"}</span>
    </span>
  );
}

function Rules(editing: Readonly<Editing>) {
  return (
    <div className="panel">
      <h2>When a new version is kept</h2>
      <p className="muted">
        On the held-out claims, a new version must reach every floor, improve at
        least one measure by more than its noise, and make none worse by more
        than its tolerance. Accuracy and the grade are compared by difference,
        cost and time as a share of the old value.
      </p>
      <table className="inputs">
        <thead>
          <tr>
            <th>Measure</th>
            <th className="amount">Floor</th>
            <th className="amount">Noise</th>
            <th className="amount">Tolerance</th>
          </tr>
        </thead>
        <tbody>
          {MEASURES.map(({ name, floor, noise, tolerance }) => (
            <tr key={name}>
              <td>{name}</td>
              <td className="amount">
                {floor ? (
                  <SettingInput name={floor} {...editing} />
                ) : (
                  <span className="muted">None</span>
                )}
              </td>
              <td className="amount">
                <SettingInput name={noise} {...editing} />
              </td>
              <td className="amount">
                <SettingInput name={tolerance} {...editing} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Limits(editing: Readonly<Editing>) {
  const rows: [SettingName, string][] = [
    [
      "approval_limit",
      "A payout over this waits for a senior handler. A change applies to later decisions.",
    ],
    ["round_limit", "Covers the improver, its evaluations and the judge."],
    ["agents", "More agents finish sooner and wait longer for the database."],
  ];
  return (
    <div className="panel">
      <h2>Limits</h2>
      <table className="inputs limits">
        <tbody>
          {rows.map(([name, help]) => (
            <tr key={name}>
              <td>
                {FIELDS[name].label}
                <div className="muted small">{help}</div>
              </td>
              <td className="amount">
                <SettingInput name={name} {...editing} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ConfirmChanges({
  saved,
  wanted,
  onSaved,
  onCancel,
}: Readonly<{
  saved: Settings;
  wanted: Settings;
  onSaved: () => void;
  onCancel: () => void;
}>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = () => {
    setBusy(true);
    put<SettingsView>("/api/settings", wanted).then(
      onSaved,
      (reason: unknown) => {
        setError(errorText(reason));
        setBusy(false);
      },
    );
  };
  return (
    <ConfirmDialog
      title="Change these settings?"
      action="Change settings"
      busy={busy}
      onConfirm={save}
      onCancel={onCancel}
    >
      <ul className="changes">
        {NAMES.filter((name) => saved[name] !== wanted[name]).map((name) => (
          <li key={name}>
            {FIELDS[name].label}: {inWords(name, saved[name])} to{" "}
            <strong>{inWords(name, wanted[name])}</strong>
          </li>
        ))}
      </ul>
      <p className="muted">Your name is recorded with each change.</p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
    </ConfirmDialog>
  );
}

function Form({
  saved,
  onSaved,
}: Readonly<{ saved: Settings; onSaved: () => void }>) {
  const allowed = useHandler().can_approve_over_limit;
  const [draft, setDraft] = useState(() => draftOf(saved));
  const [confirming, setConfirming] = useState(false);
  const wanted = settingsOf(draft);
  const wrong = NAMES.filter((name) => fromInput(name, draft[name]) === null);
  const changed =
    wanted !== null && NAMES.some((name) => wanted[name] !== saved[name]);
  const editing: Editing = {
    draft,
    allowed,
    onChange: (name, text) => {
      setDraft({ ...draft, [name]: text });
    },
  };
  return (
    <>
      <Limits {...editing} />
      <Rules {...editing} />
      {allowed ? (
        <div className="save">
          <button
            type="button"
            disabled={!changed}
            onClick={() => {
              setConfirming(true);
            }}
          >
            Save changes
          </button>
          {wrong.map((name) => (
            <span key={name} className="error">
              {FIELDS[name].label} must be {range(name)}.
            </span>
          ))}
        </div>
      ) : (
        <p className="notice">
          You can see these settings but not change them. It takes a handler who
          can sign off payouts over the limit.
        </p>
      )}
      {confirming && wanted && (
        <ConfirmChanges
          saved={saved}
          wanted={wanted}
          onSaved={onSaved}
          onCancel={() => {
            setConfirming(false);
          }}
        />
      )}
    </>
  );
}

function Models({ models }: Readonly<{ models: AllowedModel[] }>) {
  return (
    <div className="panel">
      <h2>Models the claim agent may use</h2>
      <p className="muted">
        Set by our IT team in a file. Prices are in dollars per million tokens.
      </p>
      <table>
        <thead>
          <tr>
            <th>Model</th>
            <th>Reasoning efforts</th>
            <th className="amount">Input price</th>
            <th className="amount">Output price</th>
          </tr>
        </thead>
        <tbody>
          {models.map((m) => (
            <tr key={m.model}>
              <td className="mono">{m.model}</td>
              <td>{m.reasoning_efforts.join(", ")}</td>
              <td className="amount mono">{money(m.input_price)}</td>
              <td className="amount mono">{money(m.output_price)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Changes({ changes }: Readonly<{ changes: SettingChange[] }>) {
  return (
    <div className="panel">
      <h2>Latest changes</h2>
      {changes.length === 0 ? (
        <Empty>No setting has been changed yet.</Empty>
      ) : (
        <table>
          <thead>
            <tr>
              <th>Setting</th>
              <th className="amount">From</th>
              <th className="amount">To</th>
              <th>Changed by</th>
              <th>When</th>
            </tr>
          </thead>
          <tbody>
            {changes.map((c) => (
              <tr key={`${c.name} ${c.changed_at}`}>
                <td>{FIELDS[c.name].label}</td>
                <td className="amount mono">{inWords(c.name, c.old)}</td>
                <td className="amount mono">{inWords(c.name, c.new)}</td>
                <td>{c.changed_by}</td>
                <td>{when(c.changed_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

const THEMES: [Theme, string][] = [
  ["system", "Same as the computer"],
  ["light", "Light"],
  ["dark", "Dark"],
];

function Appearance() {
  const [theme, setTheme] = useState(readTheme);
  return (
    <div className="panel">
      <h2>Appearance</h2>
      <fieldset>
        <legend className="muted">For this browser only</legend>
        {THEMES.map(([value, name]) => (
          <label key={value}>
            <input
              type="radio"
              name="theme"
              checked={theme === value}
              onChange={() => {
                saveTheme(value);
                setTheme(value);
              }}
            />{" "}
            {name}
          </label>
        ))}
      </fieldset>
    </div>
  );
}

export function SettingsPage() {
  const { data, error, refresh } = useResource<SettingsView>(
    "/api/settings",
    null,
  );
  if (data === null) return <Pending error={error} />;
  return (
    <section>
      <PageHeader title="Settings">
        The limits our claims work to, and the rule that decides whether a new
        version of the claim agent is kept.
      </PageHeader>
      <Form
        key={JSON.stringify(data.settings)}
        saved={data.settings}
        onSaved={refresh}
      />
      <Changes changes={data.changes} />
      <Models models={data.models} />
      <Appearance />
    </section>
  );
}
