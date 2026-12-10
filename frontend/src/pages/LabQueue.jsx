import { useEffect, useRef, useState } from "react";
import { diagnosticsApi, diagnosticStatuses } from "../api/diagnostics";
import { DiagnosticOrderCard } from "../components/DiagnosticOrders";
import { LaboratoryAffiliations } from "../components/LabAffiliations";
import { LabResults } from "../components/StructuredResults";
import LabSidebar from "../components/LabSidebar";

const button = "rounded bg-teal-700 px-3 py-2 text-sm font-semibold text-white disabled:opacity-50";

export default function LabQueue() {
  const [queue, setQueue] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState("");
  const [reload, setReload] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => {
    let current = true;
    diagnosticsApi.queue()
      .then((result) => { if (current) setQueue(result); })
      .catch((err) => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [reload]);

  async function run(action) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
      setQueue(await diagnosticsApi.queue());
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
      inFlight.current = false;
    }
  }

  function refresh() {
    setError("");
    setReload((current) => current + 1);
  }

  function transition(orderId, status, sampleType) {
    return run(() => diagnosticsApi.status(orderId, { status, sample_type: sampleType }));
  }

  const visible = queue?.items.filter((order) => !filter || order.status === filter);

  return (
    <div className="min-h-screen bg-slate-50">
      <LabSidebar currentPage="queue" />
      <main className="ml-64 space-y-5 p-6">
        <header className="flex items-center justify-between">
          <h1 className="text-2xl font-bold text-slate-900">Diagnostic order queue</h1>
          <button className="rounded border px-3 py-2 text-sm" type="button" onClick={refresh} disabled={busy}>Refresh</button>
        </header>
        <LaboratoryAffiliations />
        {error && <p role="alert" className="rounded bg-red-50 p-3 text-red-800">{error}</p>}
        {!queue && !error && <p role="status">Loading diagnostic orders…</p>}
        {queue && (
          <div className="flex flex-wrap gap-2" aria-label="Order statuses">
            {["", ...diagnosticStatuses].map((status) => (
              <button key={status} type="button" aria-pressed={filter === status} onClick={() => setFilter(status)}
                className="rounded border border-slate-300 bg-white px-3 py-2 text-sm aria-pressed:border-teal-700 aria-pressed:bg-teal-50">
                {status || "All"} ({status ? queue.counts[status] || 0 : queue.items.length})
              </button>
            ))}
          </div>
        )}
        {visible?.length === 0 && <p className="text-slate-600">No diagnostic orders in this view.</p>}
        {visible?.map((order) => (
          <DiagnosticOrderCard key={order.order_uid} order={order} showClinicalResults={false}>
            {order.status === "Ordered" && (
              <div className="flex gap-2">
                <button className={button} type="button" disabled={busy} onClick={() => transition(order.order_uid, "Accepted")}>Accept order</button>
                <button className="rounded border px-3 py-2 text-sm" type="button" disabled={busy} onClick={() => transition(order.order_uid, "Rejected")}>Reject order</button>
              </div>
            )}
            {order.status === "Accepted" && (
              <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
                event.preventDefault();
                const sample = new FormData(event.currentTarget).get("sample");
                transition(order.order_uid, "Collected", sample);
              }}>
                <label className="grid gap-1 text-sm">Sample type
                  <input className="rounded border p-2" name="sample" maxLength={100} required />
                </label>
                <button className={button} disabled={busy}>Record collection</button>
              </form>
            )}
            {order.status === "Collected" && (
              <button className={button} type="button" disabled={busy} onClick={() => transition(order.order_uid, "Processing")}>Start processing</button>
            )}
            {order.status === "Processing" && (
              <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => {
                event.preventDefault();
                const report = new FormData(event.currentTarget);
                run(() => diagnosticsApi.upload(order.order_uid, report));
              }}>
                <label className="grid gap-1 text-sm">Completed report
                  <input name="file" type="file" accept=".pdf,.jpg,.jpeg,.png" required />
                </label>
                <button className={button} disabled={busy}>{busy ? "Saving…" : "Upload completed report"}</button>
              </form>
            )}
            {order.status === "Completed" && <LabResults orderId={order.order_uid} />}
          </DiagnosticOrderCard>
        ))}
      </main>
    </div>
  );
}
