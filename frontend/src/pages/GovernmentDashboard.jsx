import { Link } from "react-router-dom";
import { ArrowRight, Building2, Download, Lock, Map, ShieldAlert, TrendingUp } from "lucide-react";
import { useAuth } from "../hooks/useAuth";
import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";

export default function GovernmentDashboard() {
  const { user } = useAuth();
  const {
    surveillance,
    resources,
    analytics,
    dimension,
    granularity,
    scenario,
    setScenario,
    filters,
    demoLoading,
    exporting,
    fetchSurveillance,
    handleLoadScenario,
    handleExportReport,
  } = useGovernmentSurveillance();

  const survSummary = surveillance?.summary || {};
  const stateRows = surveillance?.state_breakdown || [];
  const diseaseBreakdown = surveillance?.disease_breakdown || [];
  const alerts = surveillance?.alerts || [];
  const resSummary = resources?.summary || {};
  const overview = analytics?.overview || {};
  const jurisdiction = surveillance?.jurisdiction || {};

  const activeAlerts = alerts.filter(
    (a) => !["closed", "withdrawn_after_correction", "resolved"].includes(a.status)
  );

  return (
    <div className="space-y-6">
      {/* Overview Header */}
      <header className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 border-l-4 border-l-blue-800 bg-white p-5 shadow-sm lg:flex-row lg:items-center">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-bold text-slate-900 md:text-2xl">
              Public Health Overview
            </h1>
            {user?.vritan_id && (
              <span className="rounded border border-blue-200 bg-blue-50 px-2 py-0.5 font-mono text-xs font-bold text-blue-800">
                {user.vritan_id}
              </span>
            )}
            {jurisdiction?.level && (
              <span className="rounded border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-xs font-bold uppercase text-indigo-800">
                {jurisdiction.level}
                {jurisdiction.state
                  ? ` (${jurisdiction.state}${
                      jurisdiction.district ? ` / ${jurisdiction.district}` : ""
                    })`
                  : ""}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs font-medium text-slate-500">
            Clinical Disease Surveillance, Outbreak Response &amp; Resource Intelligence Hub.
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
      </header>

      {/* Scenario Switcher & Scope Notice */}
      <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex flex-col justify-between gap-3 md:flex-row md:items-center">
          <div>
            <h2 className="text-sm font-bold text-slate-900">Active Surveillance Dataset</h2>
            <p className="text-xs text-slate-500">
              Switch isolated datasets across all Government Authority views.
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

        {surveillance?.synthetic_warning && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs font-semibold text-amber-950">
            {surveillance.synthetic_warning} — Processed via VRITAN clinical extraction &amp; episode deduplication.
          </div>
        )}
      </section>

      {/* Executive KPI Strip */}
      <section className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
        <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-emerald-800">Confirmed Cases</span>
          <div className="mt-1 text-2xl font-extrabold text-emerald-900" data-testid="kpi-confirmed-cases">
            {Number(survSummary.confirmed_cases || 0).toLocaleString()}
          </div>
        </div>
        <div className="rounded-2xl border border-amber-200 bg-amber-50 p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-amber-800">Suspected / Pending</span>
          <div className="mt-1 text-2xl font-extrabold text-amber-900">
            {Number(survSummary.suspected_cases || 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-amber-700">
            {Number(survSummary.pending_verification || 0)} awaiting verification
          </div>
        </div>
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-slate-600">Ruled Out</span>
          <div className="mt-1 text-2xl font-extrabold text-slate-800">
            {Number(survSummary.ruled_out_cases || 0).toLocaleString()}
          </div>
          <div className="text-[11px] text-slate-500">
            {Number(survSummary.historical_cases || 0)} historical excluded
          </div>
        </div>
        <div className="rounded-2xl border border-rose-200 bg-rose-50 p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-rose-800">Active Alerts</span>
          <div className="mt-1 text-2xl font-extrabold text-rose-900">{activeAlerts.length}</div>
          <div className="text-[11px] text-rose-700">{alerts.length} total threshold events</div>
        </div>
        <div className="rounded-2xl border border-blue-200 bg-blue-50 p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-blue-800">Geo Completeness</span>
          <div className="mt-1 text-2xl font-extrabold text-blue-900">
            {Number(survSummary.reporting_completeness_pct ?? 100)}%
          </div>
          <div className="text-[11px] text-blue-700">
            {Number(survSummary.unknown_geo_cases || 0)} unknown geo
          </div>
        </div>
        <div className="rounded-2xl border border-indigo-200 bg-indigo-50 p-4 shadow-sm">
          <span className="text-[11px] font-bold uppercase text-indigo-800">Active Branches</span>
          <div className="mt-1 text-2xl font-extrabold text-indigo-900">
            {Number(resSummary.active_branches || overview.hospitals || 0)}
          </div>
          <div className="text-[11px] text-indigo-700">
            {Number(resSummary.verified_doctors || 0)} verified clinicians
          </div>
        </div>
      </section>

      {/* Portal Section Navigation Cards */}
      <section className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        <Link
          to="/government/surveillance"
          className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-blue-300 hover:shadow-md"
        >
          <div>
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-700">
              <Map className="h-5 w-5" />
            </div>
            <h2 className="mt-3 text-base font-bold text-slate-900">Geographical Surveillance</h2>
            <p className="mt-1 text-xs text-slate-500">
              Interactive India choropleth map, residence/treatment/exposure dimensions, and state-to-locality drill-down.
            </p>
          </div>
          <span className="mt-4 inline-flex items-center gap-1 text-xs font-bold text-blue-700 group-hover:underline">
            Explore map &amp; tables <ArrowRight className="h-3.5 w-3.5" />
          </span>
        </Link>

        <Link
          to="/government/trends"
          className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-indigo-300 hover:shadow-md"
        >
          <div>
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-50 text-indigo-700">
              <TrendingUp className="h-5 w-5" />
            </div>
            <h2 className="mt-3 text-base font-bold text-slate-900">Trends &amp; Forecasts</h2>
            <p className="mt-1 text-xs text-slate-500">
              Timeline playback scrubber, ICD-coded disease burden thresholds, and short-term statistical projections.
            </p>
          </div>
          <span className="mt-4 inline-flex items-center gap-1 text-xs font-bold text-indigo-700 group-hover:underline">
            View progression &amp; models <ArrowRight className="h-3.5 w-3.5" />
          </span>
        </Link>

        <Link
          to="/government/outbreaks"
          className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-rose-300 hover:shadow-md"
        >
          <div>
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-rose-50 text-rose-700">
              <ShieldAlert className="h-5 w-5" />
            </div>
            <h2 className="mt-3 text-base font-bold text-slate-900">Outbreak Response</h2>
            <p className="mt-1 text-xs text-slate-500">
              Acknowledge threshold alerts, assign response officers, log field findings, and issue human-verified declarations.
            </p>
          </div>
          <span className="mt-4 inline-flex items-center gap-1 text-xs font-bold text-rose-700 group-hover:underline">
            Manage {alerts.length} alerts <ArrowRight className="h-3.5 w-3.5" />
          </span>
        </Link>

        <Link
          to="/government/resources"
          className="group flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-emerald-300 hover:shadow-md"
        >
          <div>
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-700">
              <Building2 className="h-5 w-5" />
            </div>
            <h2 className="mt-3 text-base font-bold text-slate-900">Resources &amp; Facilities</h2>
            <p className="mt-1 text-xs text-slate-500">
              Track regional hospital branches, diagnostic lab demand, pharmacy stock batches, and facility contributions.
            </p>
          </div>
          <span className="mt-4 inline-flex items-center gap-1 text-xs font-bold text-emerald-700 group-hover:underline">
            Inspect capacity &amp; facilities <ArrowRight className="h-3.5 w-3.5" />
          </span>
        </Link>
      </section>

      {/* Executive Summary Tables */}
      <section className="grid gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">
              Leading State / UT Aggregates ({dimension})
            </h2>
            <Link to="/government/surveillance" className="text-xs font-bold text-blue-700 hover:underline">
              Full drill-down
            </Link>
          </div>
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">State</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {stateRows.length === 0 ? (
                  <tr>
                    <td colSpan="3" className="p-3 text-slate-500">
                      No state aggregates yet.
                    </td>
                  </tr>
                ) : (
                  stateRows.slice(0, 6).map((row) => (
                    <tr key={row.state} className="hover:bg-slate-50">
                      <td className="p-2.5 font-bold text-slate-900">{row.state}</td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {Number(row.confirmed_cases).toLocaleString()}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">
                        {Number(row.suspected_cases).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-bold text-slate-900">Monitored Disease Summary</h2>
            <Link to="/government/trends" className="text-xs font-bold text-blue-700 hover:underline">
              Trends &amp; forecast
            </Link>
          </div>
          <div className="overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">Disease</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {diseaseBreakdown.length === 0 ? (
                  <tr>
                    <td colSpan="3" className="p-3 text-slate-500">
                      No disease episodes in active filter.
                    </td>
                  </tr>
                ) : (
                  diseaseBreakdown.slice(0, 6).map((d) => (
                    <tr key={d.disease_code} className="hover:bg-slate-50">
                      <td className="p-2.5 font-bold text-slate-900">
                        {d.disease_name}{" "}
                        <span className="font-normal text-slate-500">({d.disease_code})</span>
                      </td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {d.confirmed_cases}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">{d.suspected_cases}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
  );
}
