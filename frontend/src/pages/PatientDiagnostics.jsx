import { useCallback, useEffect, useState } from "react";
import { diagnosticsApi } from "../api/diagnostics";
import { DiagnosticOrderCard } from "../components/DiagnosticOrders";
import { useAuth } from "../hooks/useAuth";

export default function PatientDiagnostics() {
  const { activeProfile } = useAuth();
  const profile = activeProfile?.id;
  const [result, setResult] = useState(null);
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((current) => current + 1), []);

  useEffect(() => {
    let current = true;
    diagnosticsApi.patientOrders()
      .then((data) => { if (current) setResult({ profile, version, items: data.items }); })
      .catch((err) => { if (current) setResult({ profile, version, error: err.message }); });
    return () => { current = false; };
  }, [profile, version]);

  const current = result?.profile === profile && result?.version === version ? result : null;
  return (
    <section className="space-y-4">
      <header className="flex items-center justify-between gap-3">
        <h1 className="text-2xl font-bold text-slate-900">Diagnostic history</h1>
        <button type="button" className="rounded border border-slate-300 px-4 py-2 text-sm" onClick={reload} disabled={!current}>Refresh</button>
      </header>
      {!current && <p role="status">Loading diagnostic orders…</p>}
      {current?.error && <p role="alert" className="text-red-800">{current.error}</p>}
      {current?.items?.length === 0 && <p className="text-slate-600">No diagnostic orders yet.</p>}
      {current?.items?.map((order) => <DiagnosticOrderCard key={order.order_uid} order={order} />)}
    </section>
  );
}
