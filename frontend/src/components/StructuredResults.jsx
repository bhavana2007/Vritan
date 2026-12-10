import { useState } from "react";
import { diagnosticsApi } from "../api/diagnostics";

const button = "rounded border border-slate-300 px-3 py-2 text-sm font-semibold disabled:opacity-50";
const input = "w-full rounded border border-slate-300 p-2";
const clinicalNote = "Flags compare results with the laboratory’s reference information. They do not provide a diagnosis.";

function date(value) {
  return value ? new Date(value).toLocaleDateString() : "—";
}

function reference(parameter) {
  const { reference_low: low, reference_high: high, reference_text: text } = parameter;
  let range = "";
  if (low != null && high != null) range = `${low} – ${high}`;
  else if (low != null) range = `≥ ${low}`;
  else if (high != null) range = `≤ ${high}`;
  return [range, text].filter(Boolean).join(" · ") || "—";
}

function source(parameter) {
  if (parameter.source === "manual") return "Manual";
  return parameter.uncertain ? "AI-extracted · initially uncertain" : "AI-extracted";
}

function VersionDetails({ version }) {
  return (
    <div className="space-y-3">
      <p className="text-sm">{version.status} · Version {version.version}{version.finalized_at && ` · Laboratory reviewed ${date(version.finalized_at)}`}</p>
      {version.change_reason && <p className="text-sm">Correction: {version.change_reason}</p>}
      {version.panels.map((panel) => (
        <div className="overflow-x-auto" key={panel.item_id}>
          <table className="w-full text-left text-sm">
            <caption className="py-2 text-left font-semibold">{panel.test_name}</caption>
            <thead className="border-b"><tr><th>Parameter</th><th>Result</th><th>Reference range</th><th>Flag</th><th>Source</th></tr></thead>
            <tbody>{panel.parameters.map((parameter) => (
              <tr key={parameter.name} className="border-b">
                <th scope="row" className="py-2 font-medium">{parameter.name}</th>
                <td>{parameter.numeric_value ?? parameter.text_value} {parameter.unit}</td>
                <td>{reference(parameter)}</td>
                <td className={parameter.flag && parameter.flag !== "Normal" ? "font-medium text-amber-900" : ""}>{parameter.flag || "—"}</td>
                <td>{source(parameter)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

function VersionHistory({ versions }) {
  if (!versions.length) return <p className="text-sm">No structured results have been finalized yet.</p>;
  return (
    <div className="space-y-3">
      <VersionDetails version={versions[0]} />
      <p className="text-sm text-slate-600">{clinicalNote}</p>
      {versions.slice(1).map((version) => (
        <details key={version.version} className="rounded border p-2">
          <summary className="cursor-pointer text-sm">Previous version {version.version}</summary>
          <VersionDetails version={version} />
        </details>
      ))}
    </div>
  );
}

export function ClinicalResults({ orderId }) {
  const [state, setState] = useState(null);

  async function open() {
    setState({ loading: true });
    try {
      setState(await diagnosticsApi.results(orderId));
    } catch (err) {
      setState({ error: err.message });
    }
  }

  return (
    <section className="space-y-3" aria-label="Structured results">
      <button type="button" className={button} onClick={open} disabled={state?.loading}>
        {state?.loading ? "Loading results…" : state?.versions ? "Refresh results" : "View structured results"}
      </button>
      {state?.error && <p role="alert" className="text-red-800">{state.error}</p>}
      {state?.versions && <VersionHistory versions={state.versions} />}
    </section>
  );
}

export function ResultComparison({ appointmentId }) {
  const [state, setState] = useState(null);

  async function open() {
    setState({ loading: true });
    try {
      setState(await diagnosticsApi.resultHistory(appointmentId));
    } catch (err) {
      setState({ error: err.message });
    }
  }

  const groups = new Map();
  for (const order of state?.items || []) {
    for (const panel of order.panels) {
      for (const parameter of panel.parameters) {
        const key = JSON.stringify([panel.test_name, parameter.name, parameter.unit, parameter.numeric_value != null]);
        if (!groups.has(key)) groups.set(key, { panel: panel.test_name, parameter: parameter.name, readings: [] });
        groups.get(key).readings.push({ order, parameter });
      }
    }
  }

  return (
    <section className="space-y-2" aria-label="Diagnostic result comparison">
      <button type="button" className={button} onClick={open} disabled={state?.loading}>
        {state?.loading ? "Loading result history…" : "Compare results over time"}
      </button>
      {state?.error && <p role="alert" className="text-red-800">{state.error}</p>}
      {state?.items?.length === 0 && <p className="text-sm">No finalized results from your diagnostic orders.</p>}
      {state?.items?.length > 0 && <p className="text-sm text-slate-600">{clinicalNote}</p>}
      {[...groups].map(([key, group]) => (
        <div key={key} className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="py-2 text-left font-semibold">{group.panel} · {group.parameter}</caption>
            <thead><tr><th>Order date</th><th>Result</th><th>Reference range</th><th>Flag</th><th>Reviewed source</th></tr></thead>
            <tbody>{group.readings.map(({ order, parameter }, index) => (
              <tr key={order.order_uid + "-" + index} className="border-t">
                <td className="py-2">{date(order.ordered_at)}</td>
                <td>{parameter.numeric_value ?? parameter.text_value} {parameter.unit}</td>
                <td>{reference(parameter)}</td><td>{parameter.flag || "—"}</td><td>{source(parameter)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </section>
  );
}

function blankParameter() {
  return { key: crypto.randomUUID(), kind: "numeric", name: "", value: "", unit: "", low: "", high: "",
    referenceText: "", flag: "", source: "manual", uncertain: false };
}

function editorPanels(choices, saved) {
  return choices.map((panel) => ({
    ...panel,
    parameters: saved?.panels.find((candidate) => candidate.item_id === panel.id)?.parameters.map((parameter) => ({
      key: crypto.randomUUID(),
      kind: parameter.numeric_value == null ? "text" : "numeric",
      name: parameter.name, value: parameter.numeric_value ?? parameter.text_value,
      unit: parameter.unit || "", low: parameter.reference_low ?? "", high: parameter.reference_high ?? "",
      referenceText: parameter.reference_text || "", flag: parameter.flag || "", source: parameter.source,
      uncertain: parameter.uncertain,
    })) || [blankParameter()],
  }));
}

function encodePanels(panels) {
  return panels.map((panel) => ({
    item_id: panel.id,
    parameters: panel.parameters.filter((item) => item.name.trim() || item.value.trim()).map((item) => ({
      name: item.name,
      numeric_value: item.kind === "numeric" ? item.value || null : null,
      text_value: item.kind === "text" ? item.value || null : null,
      unit: item.unit.trim() || null,
      reference_low: item.kind === "numeric" ? item.low.trim() || null : null,
      reference_high: item.kind === "numeric" ? item.high.trim() || null : null,
      reference_text: item.referenceText.trim() || null,
      flag: item.flag || null,
      source: item.source,
      uncertain: item.source === "ai_extracted" && item.uncertain,
    })),
  })).filter((panel) => panel.parameters.length);
}

function ParameterEditor({ item, change, remove }) {
  function field(label, key, options = {}) {
    return (
      <label className="grid gap-1 text-sm">{label}
        <input className={input} value={item[key]} onChange={(event) => change({
          [key]: event.target.value,
          ...(["value", "low", "high"].includes(key) ? { flag: "" } : {}),
        })} {...options} />
      </label>
    );
  }

  return (
    <div className="grid gap-2 rounded border bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-4">
      {field("Parameter name", "name", { maxLength: 120 })}
      <label className="grid gap-1 text-sm">Result format
        <select className={input} value={item.kind} onChange={(event) => change({ kind: event.target.value, flag: "" })}>
          <option value="numeric">Numeric</option><option value="text">Text</option>
        </select>
      </label>
      {field("Result value", "value", { inputMode: item.kind === "numeric" ? "decimal" : "text", maxLength: 500 })}
      {field("Unit", "unit", { maxLength: 50 })}
      {item.kind === "numeric" && field("Reference low", "low", { inputMode: "decimal" })}
      {item.kind === "numeric" && field("Reference high", "high", { inputMode: "decimal" })}
      {field("Reference description", "referenceText", { maxLength: 500 })}
      <label className="grid gap-1 text-sm">Flag
        <select className={input} value={item.flag} onChange={(event) => change({ flag: event.target.value })}>
          <option value="">Use supplied range when available</option>
          {["Normal", "Low", "High", "Abnormal", "Critical"].map((flag) => <option key={flag}>{flag}</option>)}
        </select>
      </label>
      <label className="grid gap-1 text-sm">Value source
        <select className={input} value={item.source} onChange={(event) => change({ source: event.target.value, uncertain: false })}>
          <option value="manual">Manual</option><option value="ai_extracted">AI-extracted</option>
        </select>
      </label>
      {item.source === "ai_extracted" && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={item.uncertain} onChange={(event) => change({ uncertain: event.target.checked })} />
          Uncertain extraction
        </label>
      )}
      <button type="button" className={button + " self-end"} onClick={remove}>Remove parameter</button>
    </div>
  );
}

export function LabResults({ orderId }) {
  const [choices, setChoices] = useState(null);
  const [versions, setVersions] = useState([]);
  const [panels, setPanels] = useState([]);
  const [reason, setReason] = useState("");
  const [editing, setEditing] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const latest = versions[0];
  const savedDraft = latest?.status === "Draft";
  const needsReview = savedDraft && latest.panels.some(
    (panel) => panel.parameters.some((parameter) => parameter.source === "ai_extracted")
  );

  async function run(action) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  function load() {
    run(async () => {
      const data = await diagnosticsApi.resultWorkspace(orderId);
      const current = data.versions[0];
      setChoices(data.panels);
      setVersions(data.versions);
      setPanels(editorPanels(data.panels, current));
      setReason(current?.change_reason || "");
      setEditing(!current || current.status === "Draft");
      setDirty(false);
      setReviewed(false);
    });
  }

  function update(panelId, revise) {
    setPanels((current) => current.map((panel) => panel.id === panelId
      ? { ...panel, parameters: revise(panel.parameters) }
      : panel));
    setDirty(true);
    setReviewed(false);
  }

  function save(event) {
    event.preventDefault();
    run(async () => {
      const draft = await diagnosticsApi.saveResult(orderId, {
        version: latest?.version || 0, revision: savedDraft ? latest.revision : 0,
        panels: encodePanels(panels), change_reason: reason || null,
      });
      setVersions((all) => [draft, ...all.filter((version) => version.version !== draft.version)]);
      setPanels(editorPanels(choices, draft));
      setDirty(false);
      setReviewed(false);
    });
  }

  function finalize() {
    run(async () => {
      const result = await diagnosticsApi.finalizeResult(orderId, latest.version, {
        revision: latest.revision, reviewed_ai_values: reviewed,
      });
      setVersions((all) => [result, ...all.slice(1)]);
      setEditing(false);
    });
  }

  return (
    <section className="space-y-3" aria-label="Laboratory result workspace">
      <button type="button" className={button} onClick={load} disabled={busy}>
        {dirty ? "Discard unsaved edits and reload" : choices ? "Reload structured results" : "Open structured results"}
      </button>
      {error && <p role="alert" className="text-red-800">{error}</p>}
      {busy && <p role="status" className="text-sm">Working…</p>}
      {choices && !editing && latest && (
        <>
          <button type="button" className={button} onClick={() => {
            setEditing(true);
            setReason("");
          }}>Start correction</button>
          <VersionHistory versions={versions} />
        </>
      )}
      {choices && editing && (
        <form onSubmit={save} className="space-y-3">
          <h4 className="font-semibold">{latest && (!savedDraft || latest.version > 1) ? "Correction draft" : "Result draft"}</h4>
          {latest && (!savedDraft || latest.version > 1) && (
            <label className="grid gap-1 text-sm">Correction reason (visible to patient and ordering doctor)
              <textarea className={input} value={reason} maxLength={500} required onChange={(event) => {
                setReason(event.target.value); setDirty(true);
              }} />
            </label>
          )}
          {panels.map((panel) => (
            <fieldset key={panel.id} className="space-y-2 rounded border p-3" disabled={busy}>
              <legend className="font-semibold">{panel.test_name}</legend>
              {panel.parameters.map((item) => (
                <ParameterEditor key={item.key} item={item}
                  change={(patch) => update(panel.id, (rows) => rows.map((row) => row.key === item.key ? { ...row, ...patch } : row))}
                  remove={() => update(panel.id, (rows) => rows.filter((row) => row.key !== item.key))} />
              ))}
              <button type="button" className={button} onClick={() => update(panel.id, (rows) => [...rows, blankParameter()])}>
                Add parameter
              </button>
            </fieldset>
          ))}
          <button className={button} disabled={busy}>Save result draft</button>
        </form>
      )}
      {editing && savedDraft && (
        <div className="flex flex-wrap items-center gap-3">
          {needsReview && <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={reviewed} onChange={(event) => setReviewed(event.target.checked)} />
            I reviewed all AI-extracted values against the original report
          </label>}
          <button type="button" className={button} onClick={finalize} disabled={busy || dirty || (needsReview && !reviewed)}>
            Finalize results
          </button>
        </div>
      )}
    </section>
  );
}
