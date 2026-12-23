import { Outlet } from "react-router-dom";
import { Download, Lock } from "lucide-react";
import GovernmentSidebar from "./GovernmentSidebar";
import { GovernmentSurveillanceProvider } from "../context/GovernmentSurveillanceContext";
import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";
import { useAuth } from "../hooks/useAuth";

function GovernmentShell() {
  const { user } = useAuth();
  const {
    surveillance,
    loading,
    exporting,
    error,
    actionMsg,
    dimension,
    granularity,
    scenario,
    setScenario,
    filters,
    demoLoading,
    fetchSurveillance,
    handleLoadScenario,
    handleExportReport,
  } = useGovernmentSurveillance();

  const jurisdiction = surveillance?.jurisdiction || {};

  return (
    <div className="min-h-screen bg-slate-50 font-sans text-slate-800">
      <GovernmentSidebar />
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-7xl space-y-6">
          {/* Top Portal Header */}
          <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 border-l-4 border-l-blue-800 bg-white p-5 shadow-sm lg:flex-row lg:items-center md:p-6">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl font-bold text-slate-900 md:text-2xl">
                  Government Health Authority Portal
                </h1>
                {user?.vritan_id && (
                  <span className="rounded border border-blue-200 bg-blue-50 px-2.5 py-0.5 font-mono text-xs font-bold text-blue-800">
                    {user.vritan_id}
                  </span>
                )}
                {jurisdiction?.level && (
                  <span className="rounded border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-bold uppercase text-indigo-800">
                    Jurisdiction: {jurisdiction.level}
                    {jurisdiction.state
                      ? ` (${jurisdiction.state}${
                          jurisdiction.district ? ` / ${jurisdiction.district}` : ""
                        })`
                      : ""}
                  </span>
                )}
              </div>
              <p className="mt-1 text-sm font-medium text-slate-500">
                Automated Clinical Disease Surveillance, Outbreak Response &amp; Resource Intelligence Hub.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => handleExportReport("csv")}
                disabled={exporting}
                className="inline-flex items-center gap-1.5 rounded-xl bg-slate-800 px-3 py-2 text-xs font-bold text-white shadow-sm transition hover:bg-slate-900 disabled:opacity-60"
              >
                <Download className="h-3.5 w-3.5" />
                {exporting ? "Exporting..." : "Export CSV"}
              </button>
              <button
                type="button"
                onClick={() => handleExportReport("json")}
                disabled={exporting}
                className="inline-flex items-center gap-1.5 rounded-xl bg-slate-700 px-3 py-2 text-xs font-bold text-white shadow-sm transition hover:bg-slate-800 disabled:opacity-60"
              >
                <Download className="h-3.5 w-3.5" />
                JSON
              </button>
              <div className="flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-semibold text-emerald-800">
                <Lock className="h-3.5 w-3.5" />
                <span>k &ge; {surveillance?.minimum_cohort || 5} Suppression</span>
              </div>
            </div>
          </div>

          {surveillance?.synthetic_warning && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-amber-300 bg-amber-50 px-5 py-3 text-xs font-bold text-amber-950">
              <span>
                {surveillance.synthetic_warning} — Processed via VRITAN clinical extraction &amp; episode deduplication.
              </span>
              <span className="font-mono font-semibold text-amber-800">
                Last Processed:{" "}
                {surveillance.last_successful_processing_at
                  ? new Date(surveillance.last_successful_processing_at).toLocaleString()
                  : "N/A"}
              </span>
            </div>
          )}

          <div className="rounded-xl border border-blue-200 bg-blue-50 px-5 py-3 text-xs font-medium text-blue-900">
            <strong>Surveillance Scope Notice:</strong>{" "}
            {surveillance?.disclaimer ||
              "Near-real-time clinical surveillance reported by participating VRITAN healthcare facilities only. Figures do not represent total population-wide disease prevalence."}
          </div>

          {actionMsg && (
            <p className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm font-semibold text-emerald-900">
              {actionMsg}
            </p>
          )}

          {error && (
            <p
              role="alert"
              className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm font-semibold text-amber-900"
            >
              {error}
            </p>
          )}

          {!loading && (
            <div className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm md:flex-row md:items-center">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  Surveillance Dataset &amp; Scenario Workspace
                </h2>
                <p className="text-xs text-slate-500">
                  Switch cleanly between isolated clinical datasets across all authority views.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <select
                  aria-label="Active Surveillance Scenario"
                  value={scenario}
                  onChange={(e) => {
                    const nextScen = e.target.value;
                    setScenario(nextScen);
                    fetchSurveillance(dimension, granularity, nextScen, filters);
                  }}
                  className="rounded-xl border border-slate-300 bg-white px-3 py-2 font-bold text-slate-800"
                >
                  <option value="live">Live Facility Consultations Only</option>
                  <option value="nipah_449">Synthetic: 449 Nipah National Scenario</option>
                  <option value="hyd_356_ap">Synthetic: 356 Hyderabad + AP Scenario</option>
                  <option value="multi_disease_2026">
                    Synthetic: Multi-Disease Progression (Dengue/Malaria/TB/Cholera)
                  </option>
                </select>
                {user?.role === "admin" && (
                  <>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("nipah_449")}
                      disabled={!!demoLoading}
                      className="rounded-xl bg-amber-600 px-3 py-2 font-bold text-white hover:bg-amber-700 disabled:opacity-60"
                    >
                      {demoLoading === "nipah_449" ? "Seeding..." : "Load 449 Nipah"}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("hyd_356_ap")}
                      disabled={!!demoLoading}
                      className="rounded-xl bg-orange-600 px-3 py-2 font-bold text-white hover:bg-orange-700 disabled:opacity-60"
                    >
                      {demoLoading === "hyd_356_ap" ? "Seeding..." : "Load 356 Hyd + AP"}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("multi_disease_2026")}
                      disabled={!!demoLoading}
                      className="rounded-xl bg-indigo-600 px-3 py-2 font-bold text-white hover:bg-indigo-700 disabled:opacity-60"
                    >
                      {demoLoading === "multi_disease_2026" ? "Seeding..." : "Load Multi-Disease"}
                    </button>
                  </>
                )}
              </div>
            </div>
          )}

          {loading ? (
            <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600 shadow-sm">
              Loading live anonymized surveillance analytics...
            </div>
          ) : (
            <Outlet />
          )}
        </div>
      </main>
    </div>
  );
}

export default function GovernmentLayout() {
  return (
    <GovernmentSurveillanceProvider>
      <GovernmentShell />
    </GovernmentSurveillanceProvider>
  );
}
