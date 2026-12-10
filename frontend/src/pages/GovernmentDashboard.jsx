import { useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { useAuth } from "../hooks/useAuth";
import { Link } from "react-router-dom";

function GovernmentDashboard() {
  const { user } = useAuth();
  const [analytics, setAnalytics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    apiClient
      .get("/api/v1/government/analytics")
      .then((data) => {
        if (active) setAnalytics(data);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Could not load regional surveillance analytics.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const overview = analytics?.overview || {};
  const regions = analytics?.regional_infrastructure || [];
  const diseaseTrends = analytics?.disease_surveillance || [];
  const specializations = analytics?.specialization_coverage || [];

  return (
    <div className="min-h-screen bg-slate-100 font-sans text-slate-800 p-8">
      <div className="max-w-7xl mx-auto space-y-6">
        <div className="bg-white p-6 rounded-2xl shadow-sm border border-slate-200 flex flex-col md:flex-row md:items-center justify-between gap-4 border-l-4 border-l-blue-800">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-bold text-slate-900">
                Government Health Authority Portal
              </h1>
              <Link className="text-sm font-medium text-blue-800 underline" to="/account">Account and workspaces</Link>
              {user?.vritan_id && (
                <span className="px-2.5 py-0.5 bg-blue-50 text-blue-800 text-xs font-mono font-bold rounded border border-blue-200">
                  {user.vritan_id}
                </span>
              )}
            </div>
            <p className="text-sm text-slate-500 mt-1 font-medium">
              Anonymized Regional Public Health Intelligence & Epidemiological Analytics Hub.
            </p>
          </div>

          <div className="bg-emerald-50 border border-emerald-200 px-4 py-2 rounded-xl text-xs text-emerald-800 font-semibold flex items-center gap-2">
            <span>🔒</span> Aggregate reporting with small-cohort suppression
          </div>
        </div>

        {loading && (
          <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
            Loading live anonymized surveillance analytics...
          </div>
        )}

        {error && (
          <p role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 font-semibold">
            {error}
          </p>
        )}

        {!loading && !error && (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
              <div className="p-5 bg-white rounded-2xl border border-slate-200 shadow-sm">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-500">Registered Hospitals</span>
                <h2 className="text-3xl font-extrabold text-slate-900 mt-2">{Number(overview.hospitals || 0).toLocaleString()}</h2>
                <p className="text-xs text-slate-500 mt-1 font-medium">{Number(overview.branches || 0)} active facility branches</p>
              </div>

              <div className="p-5 bg-white rounded-2xl border border-slate-200 shadow-sm">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-500">Pharmacies & Diagnostics</span>
                <h2 className="text-3xl font-extrabold text-slate-900 mt-2">
                  {Number(overview.pharmacies || 0)} / {Number(overview.laboratories || 0)}
                </h2>
                <p className="text-xs text-slate-500 mt-1 font-medium">Verified pharmacies / diagnostic labs</p>
              </div>

              <div className="p-5 bg-white rounded-2xl border border-slate-200 shadow-sm">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-500">Clinical Encounters</span>
                <h2 className="text-3xl font-extrabold text-blue-700 mt-2">{Number(overview.appointments || 0).toLocaleString()}</h2>
                <p className="text-xs text-slate-500 mt-1 font-medium">{Number(overview.prescriptions || 0)} prescriptions · {Number(overview.lab_orders || 0)} lab orders</p>
              </div>

              <div className="p-5 bg-white rounded-2xl border border-slate-200 shadow-sm">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-500">Verified Clinicians</span>
                <h2 className="text-3xl font-extrabold text-emerald-700 mt-2">{Number(overview.doctors_verified || 0).toLocaleString()}</h2>
                <p className="text-xs text-slate-500 mt-1 font-medium">{Number(overview.medical_records || 0)} anonymized record summaries</p>
              </div>
            </div>

            <div className="bg-white p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
              <div className="flex justify-between items-center">
                <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
                  <span>📈</span> Anonymized Condition & Diagnosis Distribution
                </h2>
                <span className="text-xs font-bold text-emerald-700 uppercase tracking-wider">Live Database Aggregation</span>
              </div>

              {diseaseTrends.length === 0 ? (
                <p className="text-sm text-slate-500">No anonymized diagnosis aggregates recorded yet.</p>
              ) : (
                <div className="overflow-x-auto border border-slate-200 rounded-xl">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-slate-100 text-slate-700 font-bold uppercase text-xs">
                      <tr>
                        <th className="p-3.5">Condition / Diagnosis Category</th>
                        <th className="p-3.5">Aggregated Cases</th>
                        <th className="p-3.5">Privacy Tier</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {diseaseTrends.map((d, i) => (
                        <tr key={i} className="hover:bg-slate-50 transition-colors">
                          <td className="p-3.5 font-bold text-slate-900">{d.condition}</td>
                          <td className="p-3.5 font-mono text-slate-700">{Number(d.cases).toLocaleString()}</td>
                          <td className="p-3.5">
                            <span className="px-2.5 py-0.5 bg-blue-50 text-blue-800 text-xs font-semibold rounded-full border border-blue-200">
                              Anonymized Count
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="bg-white p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
              <div className="flex justify-between items-center">
                <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
                  <span>🏥</span> Regional Healthcare Network Distribution
                </h2>
              </div>

              {regions.length === 0 ? (
                <p className="text-sm text-slate-500">No regional facilities available yet.</p>
              ) : (
                <div className="overflow-x-auto border border-slate-200 rounded-xl">
                  <table className="w-full text-left text-sm">
                    <thead className="bg-slate-100 text-slate-700 font-bold uppercase text-xs">
                      <tr>
                        <th className="p-3.5">City</th>
                        <th className="p-3.5">State</th>
                        <th className="p-3.5">Hospitals / Branches</th>
                        <th className="p-3.5">Doctors</th>
                        <th className="p-3.5">Pharmacies / Labs</th>
                        <th className="p-3.5">Appointments</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {regions.map((r, i) => (
                        <tr key={i} className="hover:bg-slate-50 transition-colors">
                          <td className="p-3.5 font-bold text-slate-900">{r.city}</td>
                          <td className="p-3.5 text-slate-600">{r.state}</td>
                          <td className="p-3.5 font-mono">{r.hospitals} / {r.branches}</td>
                          <td className="p-3.5 font-mono">{r.doctors}</td>
                          <td className="p-3.5 font-mono">{r.pharmacies} / {r.labs}</td>
                          <td className="p-3.5 font-mono text-slate-700">{r.appointments ?? "Withheld"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            {specializations.length > 0 && (
              <div className="bg-white p-6 rounded-2xl border border-slate-200 shadow-sm space-y-3">
                <h2 className="text-base font-bold text-slate-900">Clinical Specialization Coverage</h2>
                <div className="flex flex-wrap gap-2">
                  {specializations.map((sp) => (
                    <span key={sp.specialization} className="px-3 py-1.5 rounded-xl bg-slate-50 border border-slate-200 text-xs font-bold text-slate-700">
                      {sp.specialization}: <span className="text-emerald-700">{sp.doctors}</span>
                    </span>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export default GovernmentDashboard;
