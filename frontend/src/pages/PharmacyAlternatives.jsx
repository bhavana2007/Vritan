import { useState } from "react";
import { AlertCircle, CheckCircle2, RefreshCw } from "lucide-react";
import PharmacySidebar from "../components/PharmacySidebar";
import { medicinesApi } from "../api/medicines";
import { usePharmacyPortal } from "../hooks/usePharmacyPortal";

export default function PharmacyAlternatives() {
  const { altRequests, busy, error, message, setMessage, refresh, run } = usePharmacyPortal();
  const [reviewReasons, setReviewReasons] = useState({});

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <PharmacySidebar currentPage="alternatives" />
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-5xl space-y-6">
          <header className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <p className="text-xs font-bold uppercase tracking-wider text-blue-700">
              Therapeutic Equivalence Review
            </p>
            <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
              Patient Substitution Requests
            </h1>
            <p className="mt-1 text-sm text-slate-500">
              Review equivalent brand substitution requests submitted with explicit patient consent before QR dispensing.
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

          {altRequests.length === 0 ? (
            <section className="flex flex-col items-center justify-center rounded-2xl border border-slate-200 bg-white px-6 py-16 text-center shadow-sm">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600">
                <RefreshCw className="h-6 w-6" />
              </div>
              <h2 className="mt-4 text-base font-bold text-slate-900">
                No pending substitution requests
              </h2>
              <p className="mt-1 max-w-md text-sm text-slate-500">
                All patient-consented brand substitution requests have been reviewed. New requests will appear here automatically.
              </p>
            </section>
          ) : (
            <section className="space-y-4">
              {altRequests.map((req) => (
                <div
                  key={req.request_uid}
                  className="space-y-4 rounded-2xl border border-amber-200 bg-white p-5 shadow-sm"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                        Request {req.request_uid}
                      </p>
                      <h2 className="mt-1 text-base font-bold text-slate-900">
                        {req.original_medicine_name} &rarr; {req.proposed_product_name}
                      </h2>
                      {req.proposed_manufacturer && (
                        <p className="mt-0.5 text-xs text-slate-600">
                          Manufacturer: {req.proposed_manufacturer}
                        </p>
                      )}
                    </div>
                    <span className="rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-xs font-bold text-amber-800">
                      {req.status}
                    </span>
                  </div>

                  <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                    <input
                      type="text"
                      value={reviewReasons[req.request_uid] || ""}
                      onChange={(e) =>
                        setReviewReasons({ ...reviewReasons, [req.request_uid]: e.target.value })
                      }
                      placeholder="Pharmacist verification note..."
                      className="flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-blue-600 focus:outline-none"
                    />
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          run(async () => {
                            await medicinesApi.reviewAlternativeRequest(req.request_uid, {
                              decision: "APPROVED",
                              reason:
                                reviewReasons[req.request_uid] ||
                                "Verified therapeutically equivalent by pharmacist",
                            });
                            setMessage("Substitution request approved.");
                            await refresh();
                          })
                        }
                        className="rounded-xl bg-emerald-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-emerald-700 disabled:opacity-50"
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          run(async () => {
                            await medicinesApi.reviewAlternativeRequest(req.request_uid, {
                              decision: "REJECTED",
                              reason:
                                reviewReasons[req.request_uid] ||
                                "Rejected during pharmacist verification",
                            });
                            setMessage("Substitution request rejected.");
                            await refresh();
                          })
                        }
                        className="rounded-xl bg-red-600 px-4 py-2 text-xs font-bold text-white transition hover:bg-red-700 disabled:opacity-50"
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </section>
          )}
        </div>
      </main>
    </div>
  );
}
