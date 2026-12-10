import { useState } from "react";
import { affiliationApi } from "../api/diagnostics";

const button = "rounded border border-slate-300 px-3 py-2 text-sm font-semibold disabled:opacity-50";
const input = "rounded border border-slate-300 p-2 text-sm";
const actions = {
  Active: [["suspend", "Suspend"], ["terminate", "Terminate"]],
  Suspended: [["reactivate", "Reactivate"], ["terminate", "Terminate"]],
  Pending: [["terminate", "Withdraw request"]],
};

function AffiliationCard({ item, children }) {
  return (
    <article className="space-y-2 rounded border border-slate-200 p-3 text-sm">
      <h3 className="font-semibold">{item.laboratory} · {item.branch}</h3>
      <p>{item.organization} · {item.status}{item.inherited ? " (organization affiliation)" : ""}</p>
      {children}
      {item.history.length > 0 && (
        <details>
          <summary className="cursor-pointer">Affiliation history</summary>
          <ul className="mt-1 text-slate-600">
            {item.history.map((entry, index) => (
              <li key={entry.event + "-" + index}>{entry.event} · {entry.at ? new Date(entry.at).toLocaleString() : "—"}</li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

export function BranchAffiliations() {
  const [branches, setBranches] = useState(null);
  const [branch, setBranch] = useState("");
  const [records, setRecords] = useState(null);
  const [lab, setLab] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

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
      const { items } = await affiliationApi.branches();
      setBranches(items);
      if (items.length === 1) {
        setBranch(String(items[0].id));
        setRecords(await affiliationApi.branch(items[0].id));
      }
    });
  }

  function select(id) {
    setBranch(id);
    setLab("");
    setRecords(null);
    if (id) run(async () => setRecords(await affiliationApi.branch(id)));
  }

  function manage(id, action) {
    run(async () => {
      await affiliationApi.manage(branch, id, action);
      setLab("");
      setRecords(await affiliationApi.branch(branch));
    });
  }

  const existing = new Set((records?.items || []).filter((item) => !["Rejected", "Terminated"].includes(item.status)).map(
    (item) => item.laboratory_id
  ));
  const options = records?.laboratories.filter((laboratory) => !existing.has(laboratory.id)) || [];

  return (
    <section className="space-y-3 rounded-lg border bg-white p-5" aria-label="Branch laboratory affiliations">
      <h2 className="font-semibold">Branch laboratory affiliations</h2>
      {!branches && <button type="button" className={button} onClick={load} disabled={busy}>Manage branch affiliations</button>}
      {busy && <p role="status" className="text-sm">Updating affiliations…</p>}
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {branches?.length === 0 && <p className="text-sm">No branches are assigned to this account.</p>}
      {branches?.length > 0 && (
        <label className="flex flex-wrap items-center gap-2 text-sm">Branch
          <select className={input} value={branch} disabled={busy} onChange={(event) => select(event.target.value)}>
            <option value="">Select branch</option>
            {branches.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.organization}</option>)}
          </select>
        </label>
      )}
      {options.length > 0 && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
          event.preventDefault();
          manage(lab, "request");
        }}>
          <label className="grid gap-1 text-sm">Laboratory for affiliation
            <select className={input} value={lab} onChange={(event) => setLab(event.target.value)} required disabled={busy}>
              <option value="">Select laboratory</option>
              {options.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <button className={button} disabled={busy}>Request affiliation</button>
        </form>
      )}
      {records?.items.length === 0 && <p className="text-sm">No affiliations for this branch.</p>}
      {records?.items.map((item) => (
        <AffiliationCard key={item.laboratory_id} item={item}>
          <div className="flex flex-wrap gap-2">
            {(actions[item.status] || []).map(([action, label]) => (
              <button key={action} type="button" className={button} disabled={busy} onClick={() => manage(item.laboratory_id, action)}>
                {label}
              </button>
            ))}
          </div>
        </AffiliationCard>
      ))}
    </section>
  );
}

export function LaboratoryAffiliations() {
  const [items, setItems] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function load(id, decision) {
    setBusy(true);
    setError("");
    try {
      if (id) await affiliationApi.decide(id, decision);
      setItems((await affiliationApi.laboratory()).items);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-3 rounded-lg border bg-white p-5" aria-label="Laboratory affiliation requests">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="font-semibold">Laboratory affiliation requests</h2>
        <button type="button" className={button} onClick={() => load()} disabled={busy}>
          {items ? "Refresh affiliations" : "View affiliation requests"}
        </button>
      </div>
      {busy && <p role="status" className="text-sm">Updating affiliations…</p>}
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {items?.length === 0 && <p className="text-sm">No branch affiliations for this laboratory.</p>}
      {items?.map((item) => (
        <AffiliationCard key={item.id} item={item}>
          {item.status === "Pending" && (
            <div className="flex gap-2">
              <button type="button" className={button} disabled={busy} onClick={() => load(item.id, "accept")}>Accept affiliation</button>
              <button type="button" className={button} disabled={busy} onClick={() => load(item.id, "reject")}>Reject affiliation</button>
            </div>
          )}
        </AffiliationCard>
      ))}
    </section>
  );
}
