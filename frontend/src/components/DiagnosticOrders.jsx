import { useEffect, useRef, useState } from "react";
import { diagnosticsApi, downloadDiagnosticReport } from "../api/diagnostics";
import { ClinicalResults, ResultComparison } from "./StructuredResults";

export function DiagnosticOrderCard({ order, children, showClinicalResults = true }) {
  const [error, setError] = useState("");
  const [downloading, setDownloading] = useState(false);

  async function download() {
    setError("");
    setDownloading(true);
    try {
      await downloadDiagnosticReport(order.report_url);
    } catch (err) {
      setError(err.message);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <article className="space-y-2 rounded-xl border border-slate-200 bg-white p-4">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold text-slate-900">{order.items.map((item) => item.test_name).join(", ")}</h3>
        <span className="rounded-full bg-sky-50 px-3 py-1 text-sm font-medium text-sky-900">{order.status}</span>
      </header>
      <p className="text-sm text-slate-600">{order.laboratory} · {order.priority}</p>
      {order.patient_name && <p className="text-sm text-slate-700">{order.patient_name} · {order.patient_reference}</p>}
      {order.created_at && <p className="text-sm text-slate-600">Ordered {new Date(order.created_at).toLocaleDateString()}</p>}
      {order.sample_type && <p className="text-sm text-slate-600">Sample collected · {order.sample_type}</p>}
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {order.report_url && (
        <button type="button" className="text-sm font-semibold text-blue-700 underline" disabled={downloading} onClick={download}>
          {downloading ? "Downloading…" : "Download report"}
        </button>
      )}
      {children}
      {showClinicalResults && order.report_url && <ClinicalResults orderId={order.order_uid} />}
    </article>
  );
}

export function ConsultationDiagnostics({ appointmentId }) {
  const [orders, setOrders] = useState([]);
  const [laboratories, setLaboratories] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [tests, setTests] = useState("");
  const [laboratoryId, setLaboratoryId] = useState("");
  const [priority, setPriority] = useState("Routine");
  const [sending, setSending] = useState(false);
  const [version, setVersion] = useState(0);
  const attempt = useRef(null);

  useEffect(() => {
    let current = true;
    async function load() {
      const [history, labs] = await Promise.allSettled([
        diagnosticsApi.appointmentOrders(appointmentId), diagnosticsApi.laboratories(appointmentId),
      ]);
      if (current) {
        setOrders(history.status === "fulfilled" ? history.value.items : []);
        setLaboratories(labs.status === "fulfilled" && history.status === "fulfilled" ? labs.value.items : []);
        setError(history.reason?.message || labs.reason?.message || "");
        setLoading(false);
      }
    }
    load();
    return () => { current = false; };
  }, [appointmentId, version]);

  async function submit(event) {
    event.preventDefault();
    if (sending) return;
    const names = [...new Set(tests.split("\n").map((name) => name.trim()).filter(Boolean))];
    if (!names.length || names.length > 20 || names.some((name) => name.length > 255)) {
      setError("Enter 1 to 20 test names of at most 255 characters, one per line.");
      return;
    }
    setError("");
    setSending(true);
    const request = {
      appointment_id: appointmentId, laboratory_id: Number(laboratoryId), priority,
      items: names.map((test_name) => ({ test_name, category: "Diagnostic" })),
    };
    const key = JSON.stringify(request);
    if (attempt.current?.key !== key) attempt.current = { key, id: crypto.randomUUID() };
    try {
      const saved = await diagnosticsApi.create({ ...request, request_id: attempt.current.id });
      setOrders((current) => [saved, ...current.filter((entry) => entry.order_uid !== saved.order_uid)]);
      setTests("");
      attempt.current = null;
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  }

  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5" aria-label="Consultation diagnostics">
      <header className="flex items-center justify-between gap-2">
        <h2 className="font-semibold text-slate-900">Diagnostic tests</h2>
        <button type="button" className="text-sm font-semibold text-blue-700" disabled={loading || sending} onClick={() => {
          setLoading(true);
          setVersion((current) => current + 1);
        }}>Refresh diagnostics</button>
      </header>
      {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
      {loading && <p role="status">Loading diagnostics…</p>}
      {!loading && !error && !laboratories.length && <p className="text-sm text-slate-600">No laboratories are available for this consultation.</p>}
      {laboratories.length > 0 && (
        <form className="grid gap-3" onSubmit={submit}>
          <label className="grid gap-1 text-sm font-medium">Laboratory
            <select className="rounded border p-2" value={laboratoryId} onChange={(event) => setLaboratoryId(event.target.value)} required>
              <option value="">Select laboratory</option>
              {laboratories.map((lab) => <option key={lab.id} value={lab.id}>{lab.name}</option>)}
            </select>
          </label>
          <label className="grid gap-1 text-sm font-medium">Test names, one per line
            <textarea className="rounded border p-2" value={tests} onChange={(event) => setTests(event.target.value)} required />
          </label>
          <label className="grid gap-1 text-sm font-medium">Priority
            <select className="rounded border p-2" value={priority} onChange={(event) => setPriority(event.target.value)}>
              {["Routine", "Urgent", "STAT"].map((value) => <option key={value}>{value}</option>)}
            </select>
          </label>
          <button className="w-fit rounded bg-blue-700 px-4 py-2 text-sm font-semibold text-white" disabled={sending}>
            {sending ? "Sending order…" : "Send diagnostic order"}
          </button>
        </form>
      )}
      {orders.map((order) => <DiagnosticOrderCard key={order.order_uid} order={order} />)}
      <ResultComparison appointmentId={appointmentId} />
    </section>
  );
}
