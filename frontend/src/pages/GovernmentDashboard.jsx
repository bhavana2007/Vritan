import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiClient } from "../api/client";
import IndiaSurveillanceMap from "../components/IndiaSurveillanceMap";
import { useAuth } from "../hooks/useAuth";

function formatSuppressed(val, suppressed) {
  if (val === null || val === undefined || suppressed) {
    return "Suppressed (< 5)";
  }
  return Number(val).toLocaleString();
}

export default function GovernmentDashboard() {
  const { user } = useAuth();
  const [analytics, setAnalytics] = useState(null);
  const [surveillance, setSurveillance] = useState(null);
  const [resources, setResources] = useState(null);
  const [loading, setLoading] = useState(true);
  const [survLoading, setSurvLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState("");
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [actionMsg, setActionMsg] = useState("");

  // Dimension, Scenario, Granularity & Surveillance Filters
  const [dimension, setDimension] = useState("residential");
  const [granularity, setGranularity] = useState("daily");
  const [scenario, setScenario] = useState("nipah_449");
  const [filters, setFilters] = useState({
    disease: "",
    state: "",
    district: "",
    mandal: "",
    classification: "",
    outcome: "",
    date_field: "diagnosis_date",
    date_from: "",
    date_to: "",
    facility_name: "",
    include_synthetic: true,
  });

  // Timeline playback state
  const [isPlaying, setIsPlaying] = useState(false);
  const [playbackIdx, setPlaybackIdx] = useState(-1); // -1 means Live All Periods

  // Outbreak response workflow drawer/form state
  const [selectedAlert, setSelectedAlert] = useState(null);
  const [alertNotes, setAlertNotes] = useState("");
  const [alertAssigneeId, setAlertAssigneeId] = useState("");
  const [alertBusy, setAlertBusy] = useState(false);

  const buildQueryParams = useCallback((dim, gran, scen, activeFilters) => {
    const params = new URLSearchParams();
    params.set("dimension", dim);
    params.set("granularity", gran);
    params.set("scenario", scen);
    params.set("include_synthetic", activeFilters.include_synthetic ? "true" : "false");
    if (activeFilters.disease) params.set("disease", activeFilters.disease);
    if (activeFilters.state) params.set("state", activeFilters.state);
    if (activeFilters.district) params.set("district", activeFilters.district);
    if (activeFilters.mandal) params.set("mandal", activeFilters.mandal);
    if (activeFilters.classification) params.set("classification", activeFilters.classification);
    if (activeFilters.outcome) params.set("outcome", activeFilters.outcome);
    if (activeFilters.date_field) params.set("date_field", activeFilters.date_field);
    if (activeFilters.date_from) params.set("date_from", activeFilters.date_from);
    if (activeFilters.date_to) params.set("date_to", activeFilters.date_to);
    if (activeFilters.facility_name) params.set("facility_name", activeFilters.facility_name);
    return params;
  }, []);

  const fetchSurveillance = useCallback(async (dim, gran, scen, activeFilters) => {
    setSurvLoading(true);
    setPlaybackIdx(-1);
    setIsPlaying(false);
    try {
      const params = buildQueryParams(dim, gran, scen, activeFilters);
      const resParams = new URLSearchParams();
      if (activeFilters.state) resParams.set("state", activeFilters.state);
      if (activeFilters.district) resParams.set("district", activeFilters.district);

      const [survRes, resRes] = await Promise.allSettled([
        apiClient.get(`/api/v1/government/surveillance/overview?${params.toString()}`),
        apiClient.get(`/api/v1/government/surveillance/resources?${resParams.toString()}`),
      ]);
      if (survRes.status === "fulfilled") {
        setSurveillance(survRes.value);
      } else {
        throw survRes.reason;
      }
      if (resRes.status === "fulfilled") {
        setResources(resRes.value);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load clinical surveillance overview.");
    } finally {
      setSurvLoading(false);
    }
  }, [buildQueryParams]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.allSettled([
      apiClient.get("/api/v1/government/analytics"),
      apiClient.get("/api/v1/government/surveillance/overview?dimension=residential&granularity=daily&scenario=nipah_449&include_synthetic=true"),
      apiClient.get("/api/v1/government/surveillance/resources"),
    ])
      .then(([analyticsRes, survRes, resRes]) => {
        if (!active) return;
        if (analyticsRes.status === "fulfilled") setAnalytics(analyticsRes.value);
        if (survRes.status === "fulfilled") setSurveillance(survRes.value);
        else setError(survRes.reason instanceof Error ? survRes.reason.message : "Could not load clinical surveillance analytics.");
        if (resRes.status === "fulfilled") setResources(resRes.value);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  const frames = surveillance?.progression?.timeline_frames || [];
  useEffect(() => {
    if (!isPlaying || frames.length === 0) return;
    const timer = setInterval(() => {
      setPlaybackIdx((prev) => {
        if (prev + 1 >= frames.length) {
          setIsPlaying(false);
          return frames.length - 1;
        }
        return prev + 1;
      });
    }, 1100);
    return () => clearInterval(timer);
  }, [isPlaying, frames.length]);

  const activePlaybackFrame = playbackIdx >= 0 && playbackIdx < frames.length ? frames[playbackIdx] : null;

  const handleLoadScenario = async (scenarioKey) => {
    setDemoLoading(scenarioKey);
    setActionMsg("");
    setError("");
    try {
      const res = await apiClient.post("/api/v1/government/surveillance/demo/load", { scenario_key: scenarioKey });
      setScenario(scenarioKey);
      setActionMsg(
        `Synthetic scenario "${scenarioKey}" processed cleanly: ${res?.total_confirmed ?? res?.confirmed ?? 0} confirmed cases (${res?.notice || "NOT A REAL OUTBREAK"}).`
      );
      await fetchSurveillance(dimension, granularity, scenarioKey, filters);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load synthetic scenario.");
    } finally {
      setDemoLoading("");
    }
  };

  const handleMapDrillDown = useCallback(({ state, district, mandal }) => {
    const nextFilters = { ...filters, state: state || "", district: district || "", mandal: mandal || "" };
    setFilters(nextFilters);
    fetchSurveillance(dimension, granularity, scenario, nextFilters);
  }, [filters, dimension, granularity, scenario, fetchSurveillance]);

  const handleOpenAlert = async (alertUid) => {
    setError("");
    try {
      const detail = await apiClient.get(`/api/v1/government/surveillance/alerts/${encodeURIComponent(alertUid)}`);
      setSelectedAlert(detail);
      setAlertAssigneeId("");
      setAlertNotes("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load alert investigation history.");
    }
  };

  const handleAlertAction = async (alertUid, action) => {
    setAlertBusy(true);
    setError("");
    try {
      const defaultNotes = {
        start_investigation: "Epidemiological investigation initiated by public health desk.",
        investigation_update: "Field team case validation in progress.",
        response_action: "Containment and facility advisory action dispatched.",
        resource_request: "Requested diagnostic kits and isolation supply allocation.",
        verify_human: "Aggregate surveillance cluster reviewed and verified by authorized officer.",
        declare_outbreak: "Formal public health outbreak declaration issued after human verification.",
        resolve: "Cluster response objectives met; situation stabilized.",
        close: "Investigation closed and archived.",
      };
      const payload = {
        action,
        notes: alertNotes.trim() || defaultNotes[action] || undefined,
      };
      if (action === "assign") {
        const uidNum = parseInt(alertAssigneeId, 10);
        if (!uidNum || uidNum <= 0) {
          throw new Error("Enter a valid numeric Officer User ID to assign this alert.");
        }
        payload.assigned_to_user_id = uidNum;
      }
      await apiClient.post(`/api/v1/government/surveillance/alerts/${encodeURIComponent(alertUid)}/manage`, payload);
      await handleOpenAlert(alertUid);
      await fetchSurveillance(dimension, granularity, scenario, filters);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Alert workflow action failed.");
    } finally {
      setAlertBusy(false);
    }
  };

  const handleExportReport = async (format) => {
    setExporting(true);
    setError("");
    try {
      const params = buildQueryParams(dimension, granularity, scenario, filters);
      params.set("format", format);
      const blob = await apiClient.request(
        `/api/v1/government/surveillance/report/export?${params.toString()}`,
        { method: "GET", responseType: "blob" }
      );
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = format === "json" ? "vritan_surveillance_report.json" : "vritan_surveillance_report.csv";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to export surveillance report.");
    } finally {
      setExporting(false);
    }
  };

  const overview = analytics?.overview || {};
  const regions = analytics?.regional_infrastructure || [];
  const diseaseTrends = analytics?.disease_surveillance || [];
  const specializations = analytics?.specialization_coverage || [];

  const survSummary = surveillance?.summary || {};
  const stateRows = surveillance?.state_breakdown || [];
  const districtRows = surveillance?.district_breakdown || [];
  const mandalRows = surveillance?.mandal_breakdown || [];
  const localityRows = surveillance?.locality_breakdown || [];
  const diseaseBreakdown = surveillance?.disease_breakdown || [];
  const referrals = surveillance?.cross_jurisdiction_referrals || [];
  const facilityRows = surveillance?.facility_contributions || [];
  const progSeries = surveillance?.progression?.series || [];
  const forecast = surveillance?.forecast || {};
  const alerts = surveillance?.alerts || [];
  const diseases = surveillance?.diseases || [];
  const jurisdiction = surveillance?.jurisdiction || {};
  const resSummary = resources?.summary || {};
  const resRegions = resources?.regional_resources || [];

  return (
    <div className="min-h-screen bg-slate-100 font-sans text-slate-800 p-4 md:p-8">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Top Portal Header */}
        <div className="bg-white p-5 md:p-6 rounded-2xl shadow-sm border border-slate-200 flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-l-4 border-l-blue-800">
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-xl md:text-2xl font-bold text-slate-900">
                Government Health Authority Portal
              </h1>
              <Link className="text-sm font-medium text-blue-800 underline" to="/account">Account and workspaces</Link>
              {user?.vritan_id && (
                <span className="px-2.5 py-0.5 bg-blue-50 text-blue-800 text-xs font-mono font-bold rounded border border-blue-200">
                  {user.vritan_id}
                </span>
              )}
              {jurisdiction?.level && (
                <span className="px-2.5 py-0.5 bg-indigo-50 text-indigo-800 text-xs font-bold rounded border border-indigo-200 uppercase">
                  Jurisdiction: {jurisdiction.level}
                  {jurisdiction.state ? ` (${jurisdiction.state}${jurisdiction.district ? ` / ${jurisdiction.district}` : ""})` : ""}
                </span>
              )}
            </div>
            <p className="text-sm text-slate-500 mt-1 font-medium">
              Automated Clinical Disease Surveillance, Outbreak Response &amp; Resource Intelligence Hub.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => handleExportReport("csv")}
              disabled={exporting}
              className="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-900 text-white text-xs font-bold shadow-sm transition disabled:opacity-60"
            >
              {exporting ? "Exporting..." : "⬇ Export CSV Report"}
            </button>
            <button
              type="button"
              onClick={() => handleExportReport("json")}
              disabled={exporting}
              className="px-3 py-2 rounded-xl bg-slate-700 hover:bg-slate-800 text-white text-xs font-bold shadow-sm transition disabled:opacity-60"
            >
              ⬇ JSON Report
            </button>
            <div className="bg-emerald-50 border border-emerald-200 px-3 py-2 rounded-xl text-xs text-emerald-800 font-semibold flex items-center gap-1.5">
              <span>🔒</span> k ≥ {surveillance?.minimum_cohort || 5} Suppression
            </div>
          </div>
        </div>

        {/* Synthetic Warning & Coverage Scope Banners */}
        {surveillance?.synthetic_warning && (
          <div className="bg-amber-50 border border-amber-300 text-amber-950 px-5 py-3.5 rounded-2xl text-xs font-bold flex flex-wrap items-center justify-between gap-2">
            <span>⚠️ {surveillance.synthetic_warning} — Processed via VRITAN clinical extraction &amp; episode deduplication.</span>
            <span className="font-mono font-semibold text-amber-800">
              Last Processed: {surveillance.last_successful_processing_at ? new Date(surveillance.last_successful_processing_at).toLocaleString() : "N/A"}
            </span>
          </div>
        )}

        <div className="bg-blue-50 border border-blue-200 text-blue-900 px-5 py-3 rounded-xl text-xs font-medium">
          <strong>Surveillance Scope Notice:</strong>{" "}
          {surveillance?.disclaimer ||
            "Near-real-time clinical surveillance reported by participating VRITAN healthcare facilities only. Figures do not represent total population-wide disease prevalence."}
        </div>

        {actionMsg && (
          <p className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900 font-semibold">
            {actionMsg}
          </p>
        )}

        {error && (
          <p role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 font-semibold">
            {error}
          </p>
        )}

        {loading && (
          <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-600">
            Loading live anonymized surveillance analytics...
          </div>
        )}

        {!loading && (
          <>
            {/* Scenario Switcher & Seed Controls */}
            <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-sm flex flex-col md:flex-row md:items-center justify-between gap-4">
              <div>
                <h2 className="text-sm font-bold text-slate-900">Synthetic Scenario Switcher &amp; Live Clinical Workspace</h2>
                <p className="text-xs text-slate-500">Switch cleanly between isolated clinical datasets without mixing or deleting existing records.</p>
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
                  className="border border-slate-300 rounded-xl px-3 py-2 bg-white font-bold text-slate-800"
                >
                  <option value="live">Live Facility Consultations Only</option>
                  <option value="nipah_449">Synthetic: 449 Nipah National Scenario</option>
                  <option value="hyd_356_ap">Synthetic: 356 Hyderabad + AP Scenario</option>
                  <option value="multi_disease_2026">Synthetic: Multi-Disease Progression (Dengue/Malaria/TB/Cholera)</option>
                </select>
                {user?.role === "admin" && (
                  <>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("nipah_449")}
                      disabled={!!demoLoading}
                      className="px-3 py-2 rounded-xl bg-amber-600 hover:bg-amber-700 text-white font-bold disabled:opacity-60"
                    >
                      {demoLoading === "nipah_449" ? "Seeding..." : "Load 449 Nipah"}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("hyd_356_ap")}
                      disabled={!!demoLoading}
                      className="px-3 py-2 rounded-xl bg-orange-600 hover:bg-orange-700 text-white font-bold disabled:opacity-60"
                    >
                      {demoLoading === "hyd_356_ap" ? "Seeding..." : "Load 356 Hyd + AP"}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleLoadScenario("multi_disease_2026")}
                      disabled={!!demoLoading}
                      className="px-3 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-bold disabled:opacity-60"
                    >
                      {demoLoading === "multi_disease_2026" ? "Seeding..." : "Load Multi-Disease"}
                    </button>
                  </>
                )}
              </div>
            </div>

            {/* Interactive Map, Dimension Switcher & Multi-Filter Control Card */}
            <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-5">
              <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-slate-200 pb-4">
                <div>
                  <h2 className="text-lg font-bold text-slate-900">1. Interactive Geographical Surveillance &amp; Dimensions</h2>
                  <p className="text-xs text-slate-500">
                    Click states or districts on the choropleth to drill down. Switch independently between Residence, Treatment &amp; Exposure.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  {[
                    { id: "residential", label: "🏠 Patient Residence" },
                    { id: "treatment", label: "🏥 Treatment Facility" },
                    { id: "exposure", label: "📍 Verified Exposure Clusters" },
                  ].map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => {
                        setDimension(tab.id);
                        fetchSurveillance(tab.id, granularity, scenario, filters);
                      }}
                      className={`px-3.5 py-2 rounded-xl text-xs font-bold transition border ${
                        dimension === tab.id
                          ? "bg-blue-700 text-white border-blue-700 shadow-sm"
                          : "bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100"
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Filters Toolbar */}
              <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-6 gap-3 text-xs">
                <select
                  aria-label="Filter Disease"
                  value={filters.disease}
                  onChange={(e) => setFilters({ ...filters, disease: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2 bg-white"
                >
                  <option value="">All Monitored Diseases</option>
                  {diseases.map((d) => (
                    <option key={d.code} value={d.name}>{d.name}</option>
                  ))}
                </select>
                <input
                  type="text"
                  aria-label="Filter State"
                  value={filters.state}
                  onChange={(e) => setFilters({ ...filters, state: e.target.value })}
                  placeholder="State / UT"
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <input
                  type="text"
                  aria-label="Filter District"
                  value={filters.district}
                  onChange={(e) => setFilters({ ...filters, district: e.target.value })}
                  placeholder="District"
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <input
                  type="text"
                  aria-label="Filter Mandal"
                  value={filters.mandal}
                  onChange={(e) => setFilters({ ...filters, mandal: e.target.value })}
                  placeholder="Mandal / Subdistrict"
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <select
                  aria-label="Filter Classification"
                  value={filters.classification}
                  onChange={(e) => setFilters({ ...filters, classification: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2 bg-white"
                >
                  <option value="">All Classifications</option>
                  <option value="confirmed">Confirmed</option>
                  <option value="probable">Probable</option>
                  <option value="suspected">Suspected</option>
                  <option value="ruled_out">Ruled Out</option>
                  <option value="historical">Historical</option>
                </select>
                <select
                  aria-label="Filter Outcome"
                  value={filters.outcome}
                  onChange={(e) => setFilters({ ...filters, outcome: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2 bg-white"
                >
                  <option value="">All Outcomes</option>
                  <option value="Under Treatment">Under Treatment</option>
                  <option value="Hospitalized">Hospitalized</option>
                  <option value="Recovered">Recovered</option>
                  <option value="Referred">Referred</option>
                  <option value="Deceased">Deceased</option>
                </select>
                <select
                  aria-label="Date Field"
                  value={filters.date_field}
                  onChange={(e) => setFilters({ ...filters, date_field: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2 bg-white"
                >
                  <option value="diagnosis_date">Date: Diagnosis</option>
                  <option value="onset_date">Date: Symptom Onset</option>
                  <option value="confirmation_date">Date: Confirmation</option>
                  <option value="reporting_date">Date: Reporting</option>
                  <option value="appointment_date">Date: Appointment</option>
                </select>
                <input
                  type="date"
                  aria-label="Date From"
                  value={filters.date_from}
                  onChange={(e) => setFilters({ ...filters, date_from: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <input
                  type="date"
                  aria-label="Date To"
                  value={filters.date_to}
                  onChange={(e) => setFilters({ ...filters, date_to: e.target.value })}
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <input
                  type="text"
                  aria-label="Filter Facility"
                  value={filters.facility_name}
                  onChange={(e) => setFilters({ ...filters, facility_name: e.target.value })}
                  placeholder="Reporting Facility"
                  className="border border-slate-300 rounded-lg px-2.5 py-2"
                />
                <label className="flex items-center gap-2 font-semibold text-slate-700 px-2">
                  <input
                    type="checkbox"
                    checked={filters.include_synthetic}
                    onChange={(e) => setFilters({ ...filters, include_synthetic: e.target.checked })}
                  />
                  Include Synthetic
                </label>
                <button
                  type="button"
                  onClick={() => fetchSurveillance(dimension, granularity, scenario, filters)}
                  disabled={survLoading}
                  className="bg-blue-700 hover:bg-blue-800 text-white font-bold rounded-lg px-3 py-2 transition disabled:opacity-60"
                >
                  {survLoading ? "Applying..." : "Apply Filters"}
                </button>
              </div>

              {/* KPI Strip */}
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-4">
                <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200">
                  <span className="text-[11px] font-bold uppercase text-emerald-800">Confirmed Cases</span>
                  <div className="text-2xl font-extrabold text-emerald-900 mt-1" data-testid="kpi-confirmed-cases">
                    {Number(survSummary.confirmed_cases || 0).toLocaleString()}
                  </div>
                </div>
                <div className="p-4 rounded-xl bg-amber-50 border border-amber-200">
                  <span className="text-[11px] font-bold uppercase text-amber-800">Suspected / Pending</span>
                  <div className="text-2xl font-extrabold text-amber-900 mt-1">
                    {Number(survSummary.suspected_cases || 0).toLocaleString()}
                  </div>
                  <div className="text-[11px] text-amber-700">{Number(survSummary.pending_verification || 0)} awaiting clinical verification</div>
                </div>
                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200">
                  <span className="text-[11px] font-bold uppercase text-slate-600">Ruled Out</span>
                  <div className="text-2xl font-extrabold text-slate-800 mt-1">
                    {Number(survSummary.ruled_out_cases || 0).toLocaleString()}
                  </div>
                  <div className="text-[11px] text-slate-500">{Number(survSummary.historical_cases || 0)} historical excluded</div>
                </div>
                <div className="p-4 rounded-xl bg-rose-50 border border-rose-200">
                  <span className="text-[11px] font-bold uppercase text-rose-800">Unknown Geo</span>
                  <div className="text-2xl font-extrabold text-rose-900 mt-1">
                    {Number(survSummary.unknown_geo_cases || 0).toLocaleString()}
                  </div>
                </div>
                <div className="p-4 rounded-xl bg-blue-50 border border-blue-200">
                  <span className="text-[11px] font-bold uppercase text-blue-800">Geo Completeness</span>
                  <div className="text-2xl font-extrabold text-blue-900 mt-1">
                    {Number(survSummary.reporting_completeness_pct ?? 100)}%
                  </div>
                </div>
                <div className="p-4 rounded-xl bg-indigo-50 border border-indigo-200">
                  <span className="text-[11px] font-bold uppercase text-indigo-800">Teleconsultations</span>
                  <div className="text-2xl font-extrabold text-indigo-900 mt-1">
                    {Number(survSummary.teleconsultation_cases || 0).toLocaleString()}
                  </div>
                </div>
              </div>

              {/* Leaflet Choropleth India Map (Country -> State -> District -> Mandal Drill-Down) */}
              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="font-bold text-slate-700">Drill-Down Scope:</span>
                    <button
                      type="button"
                      onClick={() => handleMapDrillDown({ state: "", district: "", mandal: "" })}
                      className={`px-2.5 py-1 rounded-lg border font-bold ${!filters.state ? "bg-blue-700 text-white border-blue-700" : "bg-white text-slate-700 border-slate-300 hover:bg-slate-50"}`}
                    >
                      All India
                    </button>
                    {filters.state && (
                      <>
                        <span className="text-slate-400">›</span>
                        <button
                          type="button"
                          onClick={() => handleMapDrillDown({ state: filters.state, district: "", mandal: "" })}
                          className={`px-2.5 py-1 rounded-lg border font-bold ${filters.state && !filters.district ? "bg-blue-700 text-white border-blue-700" : "bg-white text-slate-700 border-slate-300 hover:bg-slate-50"}`}
                        >
                          {filters.state}
                        </button>
                      </>
                    )}
                    {filters.district && (
                      <>
                        <span className="text-slate-400">›</span>
                        <button
                          type="button"
                          onClick={() => handleMapDrillDown({ state: filters.state, district: filters.district, mandal: "" })}
                          className={`px-2.5 py-1 rounded-lg border font-bold ${filters.district && !filters.mandal ? "bg-blue-700 text-white border-blue-700" : "bg-white text-slate-700 border-slate-300 hover:bg-slate-50"}`}
                        >
                          {filters.district}
                        </button>
                      </>
                    )}
                    {filters.mandal && (
                      <>
                        <span className="text-slate-400">›</span>
                        <span className="px-2.5 py-1 rounded-lg border border-indigo-300 bg-indigo-50 text-indigo-900 font-bold">
                          {filters.mandal}
                        </span>
                      </>
                    )}
                  </div>
                </div>
                <IndiaSurveillanceMap
                  rows={{ state: stateRows, district: districtRows, mandal: mandalRows }}
                  selection={{ state: filters.state, district: filters.district, mandal: filters.mandal }}
                  frame={activePlaybackFrame}
                  onDrill={handleMapDrillDown}
                  loading={survLoading}
                />
              </div>

              {/* Reconciled Tables */}
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 mb-2">State / UT Distribution ({dimension})</h3>
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-64">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">State</th>
                          <th className="p-2.5">Confirmed</th>
                          <th className="p-2.5">Suspected</th>
                          <th className="p-2.5">Ruled Out</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {stateRows.length === 0 ? (
                          <tr><td colSpan="4" className="p-3 text-slate-500">No state aggregates yet.</td></tr>
                        ) : stateRows.map((row) => (
                          <tr key={row.state} className="hover:bg-slate-50 cursor-pointer" onClick={() => handleMapDrillDown({ state: row.state, district: "", mandal: "" })}>
                            <td className="p-2.5 font-bold text-blue-900 underline-offset-2 hover:underline">{row.state}</td>
                            <td className="p-2.5 font-mono text-emerald-700 font-bold">{Number(row.confirmed_cases).toLocaleString()}</td>
                            <td className="p-2.5 font-mono text-amber-700">{Number(row.suspected_cases).toLocaleString()}</td>
                            <td className="p-2.5 font-mono text-slate-600">{Number(row.ruled_out_cases).toLocaleString()}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <h3 className="text-sm font-bold text-slate-900 mb-2">District Breakdown ({dimension})</h3>
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-64">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">District (State)</th>
                          <th className="p-2.5">Confirmed</th>
                          <th className="p-2.5">Suspected</th>
                          <th className="p-2.5">Unknown Geo</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {districtRows.length === 0 ? (
                          <tr><td colSpan="4" className="p-3 text-slate-500">No district aggregates yet.</td></tr>
                        ) : districtRows.map((row) => (
                          <tr key={`${row.state}-${row.district}`} className="hover:bg-slate-50 cursor-pointer" onClick={() => handleMapDrillDown({ state: row.state, district: row.district, mandal: "" })}>
                            <td className="p-2.5 font-semibold text-blue-900">{row.district} <span className="text-slate-500">({row.state})</span></td>
                            <td className="p-2.5 font-mono text-emerald-700 font-bold">{Number(row.confirmed_cases).toLocaleString()}</td>
                            <td className="p-2.5 font-mono text-amber-700">{Number(row.suspected_cases).toLocaleString()}</td>
                            <td className="p-2.5 font-mono text-rose-700">{Number(row.unknown_geo_cases).toLocaleString()}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 mb-2">Mandal / Subdistrict Drilldown</h3>
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-60">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">Mandal (District)</th>
                          <th className="p-2.5">Confirmed</th>
                          <th className="p-2.5">Suspected</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {mandalRows.map((row) => (
                          <tr key={`${row.state}-${row.district}-${row.mandal}`} className="hover:bg-slate-50">
                            <td className="p-2.5 font-medium">{row.mandal} <span className="text-slate-500">({row.district})</span></td>
                            <td className="p-2.5 font-mono text-emerald-700 font-bold">{Number(row.confirmed_cases).toLocaleString()}</td>
                            <td className="p-2.5 font-mono text-amber-700">{Number(row.suspected_cases).toLocaleString()}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <h3 className="text-sm font-bold text-slate-900 mb-2">Locality View (Small-Cohort Suppressed)</h3>
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-60">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">Locality / Mandal</th>
                          <th className="p-2.5">Confirmed</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {localityRows.map((row, idx) => (
                          <tr key={idx} className="hover:bg-slate-50">
                            <td className="p-2.5">{row.locality} <span className="text-slate-500">({row.mandal})</span></td>
                            <td className="p-2.5 font-mono font-bold text-slate-800">{formatSuppressed(row.confirmed_cases, row.suppressed)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <h3 className="text-sm font-bold text-slate-900 mb-2">Interstate Healthcare Referral Flows</h3>
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-60">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">Resident State</th>
                          <th className="p-2.5">Treated In</th>
                          <th className="p-2.5">Confirmed</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {referrals.length === 0 ? (
                          <tr><td colSpan="3" className="p-3 text-slate-500">No cross-state referrals in selection.</td></tr>
                        ) : referrals.map((r, idx) => (
                          <tr key={idx} className="hover:bg-slate-50">
                            <td className="p-2.5 font-semibold">{r.resident_state}</td>
                            <td className="p-2.5 font-semibold text-blue-800">{r.treatment_state}</td>
                            <td className="p-2.5 font-mono font-bold">{formatSuppressed(r.confirmed_cases, r.suppressed)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </div>
            </div>

            {/* 2. Temporal Progression, Timeline Playback & Multi-Disease Matrix */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-base font-bold text-slate-900">2. Temporal Disease Progression &amp; Playback</h2>
                    <p className="text-xs text-slate-500">
                      {surveillance?.progression?.interpretation_notice ||
                        "Shows reported facility encounters by time window; does not prove transmission between regions."}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-xs">
                    {["daily", "weekly", "monthly", "yearly"].map((g) => (
                      <button
                        key={g}
                        type="button"
                        onClick={() => {
                          setGranularity(g);
                          fetchSurveillance(dimension, g, scenario, filters);
                        }}
                        className={`px-2.5 py-1 rounded-lg border font-bold capitalize ${
                          granularity === g ? "bg-indigo-700 text-white border-indigo-700" : "bg-slate-50 text-slate-700 border-slate-200"
                        }`}
                      >
                        {g}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Playback Scrubber */}
                {frames.length > 0 && (
                  <div className="p-3 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            if (playbackIdx < 0 || playbackIdx >= frames.length - 1) setPlaybackIdx(0);
                            setIsPlaying((p) => !p);
                          }}
                          className="px-3 py-1 rounded-lg bg-indigo-700 text-white font-bold"
                        >
                          {isPlaying ? "⏸ Pause" : "▶ Play Timeline"}
                        </button>
                        <button
                          type="button"
                          onClick={() => { setIsPlaying(false); setPlaybackIdx(-1); }}
                          className="px-2.5 py-1 rounded-lg border border-slate-300 bg-white font-semibold"
                        >
                          Show All Periods
                        </button>
                      </div>
                      <span className="font-mono font-bold text-indigo-900">
                        {activePlaybackFrame ? `${activePlaybackFrame.period} (${activePlaybackFrame.confirmed_cases} confirmed)` : `Cumulative (${frames.length} periods)`}
                      </span>
                    </div>
                    <input
                      type="range"
                      aria-label="Timeline Playback Slider"
                      min={-1}
                      max={frames.length - 1}
                      value={playbackIdx}
                      onChange={(e) => { setIsPlaying(false); setPlaybackIdx(Number(e.target.value)); }}
                      className="w-full"
                    />
                  </div>
                )}

                <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-60">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                      <tr>
                        <th className="p-2.5">Period ({granularity})</th>
                        <th className="p-2.5">Confirmed</th>
                        <th className="p-2.5">Suspected</th>
                        <th className="p-2.5">Ruled Out</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {progSeries.length === 0 ? (
                        <tr><td colSpan="4" className="p-3 text-slate-500">No dated surveillance trends recorded.</td></tr>
                      ) : progSeries.map((row) => (
                        <tr key={row.period} className={activePlaybackFrame?.period === row.period ? "bg-indigo-50 font-bold" : "hover:bg-slate-50"}>
                          <td className="p-2.5 font-mono">{row.period}</td>
                          <td className="p-2.5 font-mono text-emerald-700 font-bold">{row.confirmed_cases}</td>
                          <td className="p-2.5 font-mono text-amber-700">{row.suspected_cases}</td>
                          <td className="p-2.5 font-mono text-slate-600">{row.ruled_out_cases}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* 3. Multi-Disease Classification & Confirmation Rules */}
              <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
                <div>
                  <h2 className="text-base font-bold text-slate-900">3. Monitored Disease Burden &amp; Threshold Rules</h2>
                  <p className="text-xs text-slate-500">ICD-coded notifiable diseases tracked across clinical descriptions &amp; lab verification rules.</p>
                </div>
                <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-72">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                      <tr>
                        <th className="p-2.5">Disease (ICD Code)</th>
                        <th className="p-2.5">Threshold / Day</th>
                        <th className="p-2.5">Confirmed</th>
                        <th className="p-2.5">Suspected</th>
                        <th className="p-2.5">Ruled Out</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {diseaseBreakdown.length === 0 ? (
                        <tr><td colSpan="5" className="p-3 text-slate-500">No disease episodes in active filter.</td></tr>
                      ) : diseaseBreakdown.map((d) => (
                        <tr key={d.disease_code} className="hover:bg-slate-50">
                          <td className="p-2.5">
                            <span className="font-bold text-slate-900">{d.disease_name}</span>
                            <div className="text-[11px] text-slate-500">{d.disease_code} · {d.category}</div>
                          </td>
                          <td className="p-2.5 font-mono">{d.alert_threshold_daily} ({d.notifiable ? "Notifiable" : "Monitor"})</td>
                          <td className="p-2.5 font-mono text-emerald-700 font-bold">{d.confirmed_cases}</td>
                          <td className="p-2.5 font-mono text-amber-700">{d.suspected_cases}</td>
                          <td className="p-2.5 font-mono text-slate-600">{d.ruled_out_cases}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            {/* 4. Statistical Forecast Module (Strictly Separate From Confirmed Counts) */}
            <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">4. Short-Term Statistical Forecast &amp; Uncertainty Intervals</h2>
                  <p className="text-xs text-slate-500">
                    {forecast.disclaimer || "Statistical projections remain completely separate from confirmed clinical counts."}
                  </p>
                </div>
                <span className="px-3 py-1 rounded-full bg-purple-50 text-purple-900 border border-purple-200 text-xs font-bold">
                  {forecast.status === "available" ? `${forecast.model_name}` : "Insufficient Data Guard Active"}
                </span>
              </div>

              {forecast.status !== "available" ? (
                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 font-medium">
                  <strong>Status: Insufficient Historical Data</strong> —{" "}
                  {!filters.disease
                    ? "Select a specific disease filter above (e.g., Dengue Fever or Nipah Virus Disease) to evaluate statistical projections separately from multi-disease totals."
                    : forecast.reason || "At least 7 active historical reporting periods are needed before generating statistical bounds."}
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="flex flex-wrap gap-3 text-xs">
                    <span className="px-3 py-1.5 rounded-lg bg-purple-50 border border-purple-200 font-bold text-purple-900">
                      History Window: {forecast.history_days_used} days
                    </span>
                    <span className="px-3 py-1.5 rounded-lg bg-slate-50 border border-slate-200 font-mono">
                      Holdout Validation ({forecast.validation?.holdout_days}d): MAE = {forecast.validation?.mae} · RMSE = {forecast.validation?.rmse}
                    </span>
                  </div>
                  <div className="overflow-x-auto border border-purple-200 rounded-xl">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-purple-50 text-purple-950 font-bold uppercase">
                        <tr>
                          <th className="p-2.5">Projected Date</th>
                          <th className="p-2.5">Projected Point Estimate</th>
                          <th className="p-2.5">95% Lower Bound</th>
                          <th className="p-2.5">95% Upper Bound</th>
                          <th className="p-2.5">Classification</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {(forecast.forecast_points || []).map((pt) => (
                          <tr key={pt.date} className="hover:bg-purple-50/40">
                            <td className="p-2.5 font-mono">{pt.date}</td>
                            <td className="p-2.5 font-mono font-bold text-purple-900">{pt.projected_cases}</td>
                            <td className="p-2.5 font-mono">{pt.lower_bound_95}</td>
                            <td className="p-2.5 font-mono">{pt.upper_bound_95}</td>
                            <td className="p-2.5 text-[11px] font-bold text-purple-700">STATISTICAL PROJECTION (NOT CONFIRMED)</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>

            {/* 5. Outbreak Response Management Console */}
            <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">5. Outbreak Response Management &amp; Verification</h2>
                  <p className="text-xs text-slate-500">
                    Acknowledge threshold alerts, assign rapid response teams, log updates, verify clinically &amp; declare outbreaks only after human authorization.
                  </p>
                </div>
              </div>

              {alerts.length === 0 ? (
                <p className="text-xs text-slate-500">No threshold alerts triggered for current dimension &amp; filters.</p>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {alerts.map((al) => (
                    <div
                      key={al.alert_uid}
                      className={`p-4 rounded-xl border text-xs space-y-2 ${
                        al.outbreak_declared
                          ? "bg-rose-100 border-rose-400 text-rose-950"
                          : al.status === "withdrawn_after_correction" || al.status === "closed"
                          ? "bg-slate-50 border-slate-200 text-slate-600"
                          : "bg-amber-50 border-amber-200 text-amber-950"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="font-bold">
                          [{al.severity?.toUpperCase()}] {al.title}
                        </div>
                        <span className="px-2 py-0.5 rounded bg-white border border-slate-300 font-mono text-[11px] uppercase shrink-0">
                          {al.status}
                        </span>
                      </div>
                      <p>{al.summary}</p>
                      <div className="flex flex-wrap gap-2 text-[11px] text-slate-700">
                        {al.assigned_to_name && <span>Assignee: <strong>{al.assigned_to_name}</strong></span>}
                        <span>Human Verified: <strong>{al.human_verified_at ? "Yes" : "Pending"}</strong></span>
                        <span>Outbreak Declared: <strong>{al.outbreak_declared ? "YES" : "No"}</strong></span>
                      </div>
                      {al.withdrawn_reason && <p className="italic text-slate-600">Withdrawn: {al.withdrawn_reason}</p>}
                      <div className="pt-1 flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => handleOpenAlert(al.alert_uid)}
                          className="px-3 py-1 rounded-lg bg-white border border-slate-300 font-bold hover:bg-slate-100"
                        >
                          Manage Investigation &amp; Actions
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {selectedAlert && (
                <div className="p-4 rounded-2xl bg-slate-50 border border-slate-300 space-y-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-bold text-slate-900 text-sm">
                      Investigation Workspace: {selectedAlert.alert_uid} ({selectedAlert.district}, {selectedAlert.state})
                    </h3>
                    <button type="button" onClick={() => setSelectedAlert(null)} className="text-slate-600 font-bold">✕ Close</button>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Assign Government Officer (User ID)</label>
                      <div className="flex gap-2">
                        <input
                          type="number"
                          min="1"
                          value={alertAssigneeId}
                          onChange={(e) => setAlertAssigneeId(e.target.value)}
                          placeholder={selectedAlert.assigned_to_name ? `Current: ${selectedAlert.assigned_to_name}` : "Approved officer user_id"}
                          className="flex-1 border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white"
                        />
                        <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "assign")} className="px-3 py-1.5 rounded-lg bg-blue-700 text-white font-bold">
                          Assign
                        </button>
                      </div>
                    </div>
                    <div>
                      <label className="block font-semibold text-slate-700 mb-1">Investigation / Response Notes</label>
                      <input
                        type="text"
                        value={alertNotes}
                        onChange={(e) => setAlertNotes(e.target.value)}
                        placeholder="Field findings, lab sample verification, containment summary..."
                        className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white"
                      />
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-2 pt-1">
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "acknowledge")} className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 font-bold">Acknowledge</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "start_investigation")} className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 font-bold">Start Investigation</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "investigation_update")} className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 font-bold">Log Update</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "response_action")} className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 font-bold">Response Action</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "resource_request")} className="px-3 py-1.5 rounded-lg bg-white border border-slate-300 font-bold">Resource Request</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "verify_human")} className="px-3 py-1.5 rounded-lg bg-emerald-700 text-white font-bold">Human Verify</button>
                    <button
                      type="button"
                      disabled={alertBusy || !selectedAlert.human_verified_at || selectedAlert.is_synthetic}
                      onClick={() => handleAlertAction(selectedAlert.alert_uid, "declare_outbreak")}
                      className="px-3 py-1.5 rounded-lg bg-rose-700 text-white font-bold disabled:opacity-40"
                      title={selectedAlert.is_synthetic ? "Synthetic scenarios cannot be declared official outbreaks" : selectedAlert.human_verified_at ? "Declare formal outbreak" : "Human verification required first"}
                    >
                      Declare Outbreak
                    </button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "resolve")} className="px-3 py-1.5 rounded-lg bg-slate-600 text-white font-bold">Resolve</button>
                    <button type="button" disabled={alertBusy} onClick={() => handleAlertAction(selectedAlert.alert_uid, "close")} className="px-3 py-1.5 rounded-lg bg-slate-800 text-white font-bold">Close Alert</button>
                  </div>
                  {(selectedAlert.actions || []).length > 0 && (
                    <div className="border-t border-slate-200 pt-2 space-y-1">
                      <p className="font-bold text-slate-700">Audit Action Log:</p>
                      {selectedAlert.actions.map((a) => (
                        <div key={a.id} className="text-[11px] text-slate-600">
                          <span className="font-mono">{a.created_at ? new Date(a.created_at).toLocaleString() : ""}</span> — <strong>{a.action_type}</strong> by {a.actor_name}{a.notes ? `: ${a.notes}` : ""}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* 6. Healthcare Resource & Facility Demand Intelligence */}
            <div className="bg-white p-5 md:p-6 rounded-2xl border border-slate-200 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">6. Regional Healthcare Resource &amp; Demand Intelligence</h2>
                  <p className="text-xs text-slate-500">
                    Derived strictly from verified hospital branches, laboratories, diagnostic orders, and tracked pharmacy batches. Unreported bed capacity is labeled unavailable.
                  </p>
                </div>
                <span className="px-3 py-1 rounded-full bg-slate-100 border border-slate-300 text-[11px] font-bold text-slate-700">
                  Beds / ICU Telemetry: {resSummary.capacity_telemetry_status || "Unavailable — not reported"}
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3 text-xs">
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">Verified Branches</div>
                  <div className="text-xl font-extrabold text-slate-900 mt-1">{Number(resSummary.active_branches || 0)}</div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">Verified Clinicians</div>
                  <div className="text-xl font-extrabold text-slate-900 mt-1">{Number(resSummary.verified_doctors || 0)}</div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">Diagnostic Lab Orders</div>
                  <div className="text-xl font-extrabold text-blue-800 mt-1">
                    {resSummary.lab_orders_demand === null || resSummary.lab_orders_demand === undefined ? "Unavailable (<5)" : Number(resSummary.lab_orders_demand).toLocaleString()}
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">Pharmacy Batches / Units</div>
                  <div className="text-xl font-extrabold text-emerald-800 mt-1">
                    {resSummary.medicine_units_on_hand === null || resSummary.medicine_units_on_hand === undefined
                      ? "Unavailable"
                      : `${Number(resSummary.medicine_batches_in_stock || 0)} / ${Number(resSummary.medicine_units_on_hand).toLocaleString()}`}
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">Hospital Beds</div>
                  <div className="text-sm font-bold text-slate-500 mt-1">Unavailable</div>
                </div>
                <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                  <div className="text-slate-500 font-bold uppercase text-[10px]">ICU / Oxygen Supply</div>
                  <div className="text-sm font-bold text-slate-500 mt-1">Unavailable</div>
                </div>
              </div>

              <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-60">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                    <tr>
                      <th className="p-2.5">District (State)</th>
                      <th className="p-2.5">Hospitals / Branches</th>
                      <th className="p-2.5">Doctors</th>
                      <th className="p-2.5">Labs / Lab Orders</th>
                      <th className="p-2.5">Pharmacies / Units</th>
                      <th className="p-2.5">Beds / ICU</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {resRegions.map((r, i) => (
                      <tr key={i} className="hover:bg-slate-50">
                        <td className="p-2.5 font-bold">{r.district} <span className="text-slate-500">({r.state})</span></td>
                        <td className="p-2.5 font-mono">{r.hospitals} / {r.active_branches}</td>
                        <td className="p-2.5 font-mono">{r.verified_doctors}</td>
                        <td className="p-2.5 font-mono">{r.verified_labs} / {r.lab_orders_demand}</td>
                        <td className="p-2.5 font-mono">{r.verified_pharmacies} / {r.medicine_units_on_hand}</td>
                        <td className="p-2.5 text-slate-500 italic">Unavailable (not reported)</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Reporting Facility Contributions + Existing Network Overview */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-sm space-y-3">
                <h2 className="text-sm font-bold text-slate-900">Reporting Facility Contributions ({dimension})</h2>
                <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-56">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                      <tr>
                        <th className="p-2.5">Facility</th>
                        <th className="p-2.5">Type</th>
                        <th className="p-2.5">Confirmed</th>
                        <th className="p-2.5">Suspected</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200">
                      {facilityRows.map((f, idx) => (
                        <tr key={idx} className="hover:bg-slate-50">
                          <td className="p-2.5 font-semibold">{f.facility_name} <span className="text-slate-500">({f.district})</span></td>
                          <td className="p-2.5">{f.is_independent_clinic ? "Independent Clinic" : "Hospital Branch"}</td>
                          <td className="p-2.5 font-mono text-emerald-700 font-bold">{f.confirmed_cases}</td>
                          <td className="p-2.5 font-mono text-amber-700">{f.suspected_cases}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="bg-white p-5 rounded-2xl border border-slate-200 shadow-sm space-y-3">
                <h2 className="text-sm font-bold text-slate-900">Legacy Regional Network Infrastructure</h2>
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                    <div className="text-slate-500 font-bold">Total Hospitals</div>
                    <div className="text-lg font-extrabold">{Number(overview.hospitals || 0)}</div>
                  </div>
                  <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
                    <div className="text-slate-500 font-bold">Clinical Encounters</div>
                    <div className="text-lg font-extrabold text-blue-800">{Number(overview.appointments || 0)}</div>
                  </div>
                </div>
                {diseaseTrends.length > 0 && (
                  <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-36">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-100 text-slate-700 font-bold uppercase">
                        <tr><th className="p-2">Condition</th><th className="p-2">Cases</th></tr>
                      </thead>
                      <tbody className="divide-y divide-slate-200">
                        {diseaseTrends.map((d, i) => (
                          <tr key={i}><td className="p-2 font-semibold">{d.condition}</td><td className="p-2 font-mono">{d.cases}</td></tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {specializations.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {regions.slice(0, 6).map((r, i) => (
                      <span key={i} className="px-2 py-0.5 bg-slate-50 border border-slate-200 rounded text-[11px]">{r.city}: {r.branches} br</span>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
