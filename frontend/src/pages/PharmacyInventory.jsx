import { useMemo, useState } from "react";
import { AlertCircle, CheckCircle2, Package, PlusCircle, Search } from "lucide-react";
import PharmacySidebar from "../components/PharmacySidebar";
import { apiClient } from "../api/client";
import { PHARMACY_API_BASE, usePharmacyPortal } from "../hooks/usePharmacyPortal";

const stockFields = [
  ["medicine_name", "Medicine name", "text"],
  ["strength", "Product strength", "text"],
  ["batch_number", "Batch number", "text"],
  ["expires_on", "Expiry date", "date"],
  ["quantity", "Units received", "number"],
];

const inputClass =
  "mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20";

export default function PharmacyInventory() {
  const { queue, inventory, busy, error, message, setMessage, refresh, run } = usePharmacyPortal();
  const [search, setSearch] = useState("");

  const filteredBatches = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return inventory;
    return inventory.filter((b) =>
      `${b.medicine_name} ${b.strength} ${b.batch_number}`.toLowerCase().includes(q)
    );
  }, [inventory, search]);

  function receive(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    return run(async () => {
      await apiClient.post(PHARMACY_API_BASE + "/inventory/batches", {
        ...fields,
        quantity: Number(fields.quantity),
      });
      form.reset();
      setMessage("Inventory batch recorded.");
      await refresh();
    });
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <PharmacySidebar currentPage="inventory" />
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-6xl space-y-6">
          <header className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <p className="text-xs font-bold uppercase tracking-wider text-blue-700">
              Stock &amp; Lot Control
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
              Inventory &amp; Batch Management
            </h1>
            <p className="mt-1 text-sm text-slate-500">
              Record incoming medicine batches and monitor available unexpired stock across your dispensary.
            </p>
          </header>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
              <span>{error}</span>
            </div>
          )}
          {message && (
            <div
              role="status"
              className="flex items-start gap-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              <span>{message}</span>
            </div>
          )}

          {queue && !queue.fulfillment_enabled ? (
            <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
              Inventory and dispensing are awaiting database setup.
            </div>
          ) : (
            <>
              <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
                <div className="mb-4 flex items-center gap-2.5">
                  <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-50 text-blue-700">
                    <PlusCircle className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-bold text-slate-900">Receive New Batch</h2>
                    <p className="text-xs text-slate-500">
                      Add verified supplier stock lots with batch number and expiry date.
                    </p>
                  </div>
                </div>

                <form onSubmit={receive} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6 lg:items-end">
                  {stockFields.map(([name, label, type]) => (
                    <label key={name} className="text-xs font-semibold text-slate-700">
                      {label}
                      <input
                        name={name}
                        type={type}
                        min={type === "number" ? 1 : undefined}
                        className={inputClass}
                        required
                      />
                    </label>
                  ))}
                  <button
                    className="inline-flex h-[42px] items-center justify-center rounded-xl bg-blue-700 px-4 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-800 disabled:opacity-50"
                    disabled={busy}
                  >
                    Receive batch
                  </button>
                </form>
              </section>

              <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
                <div className="mb-4 flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
                  <div className="flex items-center gap-2">
                    <Package className="h-5 w-5 text-slate-500" />
                    <h2 className="text-base font-bold text-slate-900">
                      Recorded Stock Batches ({filteredBatches.length})
                    </h2>
                  </div>
                  <div className="relative w-full sm:w-72">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <input
                      type="text"
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Filter by medicine or batch..."
                      className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs text-slate-800 focus:border-blue-500 focus:bg-white focus:outline-none"
                    />
                  </div>
                </div>

                {filteredBatches.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-sm text-slate-500">
                    No batches recorded.
                  </p>
                ) : (
                  <div className="overflow-x-auto rounded-xl border border-slate-200">
                    <table className="w-full text-left text-sm">
                      <thead className="bg-slate-50 text-xs font-bold uppercase text-slate-600">
                        <tr>
                          <th className="px-4 py-3">Medicine</th>
                          <th className="px-4 py-3">Strength</th>
                          <th className="px-4 py-3">Batch Number</th>
                          <th className="px-4 py-3">Quantity</th>
                          <th className="px-4 py-3">Expires On</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {filteredBatches.map((batch) => (
                          <tr key={batch.id} className="hover:bg-slate-50/80">
                            <td className="px-4 py-3 font-semibold text-slate-900">
                              {batch.medicine_name}
                            </td>
                            <td className="px-4 py-3 text-slate-600">{batch.strength}</td>
                            <td className="px-4 py-3 font-mono text-xs text-slate-700">
                              {batch.batch_number}
                            </td>
                            <td className="px-4 py-3">
                              <span
                                className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                  batch.quantity <= 10
                                    ? "bg-amber-50 text-amber-800"
                                    : "bg-emerald-50 text-emerald-800"
                                }`}
                              >
                                {batch.quantity} units
                              </span>
                            </td>
                            <td className="px-4 py-3 font-mono text-xs text-slate-600">
                              {batch.expires_on}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </main>
    </div>
  );
}
