import IndiaSurveillanceMap from "../components/IndiaSurveillanceMap";
import {
  formatSuppressed,
  useGovernmentSurveillance,
} from "../hooks/useGovernmentSurveillance";

export default function GovernmentSurveillance() {
  const {
    surveillance,
    survLoading,
    dimension,
    setDimension,
    granularity,
    scenario,
    filters,
    setFilters,
    activePlaybackFrame,
    fetchSurveillance,
    handleMapDrillDown,
  } = useGovernmentSurveillance();

  const stateRows = surveillance?.state_breakdown || [];
  const districtRows = surveillance?.district_breakdown || [];
  const mandalRows = surveillance?.mandal_breakdown || [];
  const localityRows = surveillance?.locality_breakdown || [];
  const referrals = surveillance?.cross_jurisdiction_referrals || [];
  const diseases = surveillance?.diseases || [];

  return (
    <div className="space-y-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
      <div className="flex flex-col justify-between gap-4 border-b border-slate-200 pb-4 md:flex-row md:items-center">
        <div>
          <h1 className="text-xl font-bold text-slate-900">
            Interactive Geographical Surveillance &amp; Dimensions
          </h1>
          <p className="text-xs text-slate-500">
            Click states or districts on the choropleth to drill down. Switch independently between Residence, Treatment &amp; Exposure.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {[
            { id: "residential", label: "Patient Residence" },
            { id: "treatment", label: "Treatment Facility" },
            { id: "exposure", label: "Verified Exposure Clusters" },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => {
                setDimension(tab.id);
                fetchSurveillance(tab.id, granularity, scenario, filters);
              }}
              className={`rounded-xl border px-3.5 py-2 text-xs font-bold transition ${
                dimension === tab.id
                  ? "border-blue-700 bg-blue-700 text-white shadow-sm"
                  : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Filters Toolbar */}
      <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-6">
        <select
          aria-label="Filter Disease"
          value={filters.disease}
          onChange={(e) => setFilters({ ...filters, disease: e.target.value })}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-2"
        >
          <option value="">All Monitored Diseases</option>
          {diseases.map((d) => (
            <option key={d.code} value={d.name}>
              {d.name}
            </option>
          ))}
        </select>
        <input
          type="text"
          aria-label="Filter State"
          value={filters.state}
          onChange={(e) => setFilters({ ...filters, state: e.target.value })}
          placeholder="State / UT"
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <input
          type="text"
          aria-label="Filter District"
          value={filters.district}
          onChange={(e) => setFilters({ ...filters, district: e.target.value })}
          placeholder="District"
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <input
          type="text"
          aria-label="Filter Mandal"
          value={filters.mandal}
          onChange={(e) => setFilters({ ...filters, mandal: e.target.value })}
          placeholder="Mandal / Subdistrict"
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <select
          aria-label="Filter Classification"
          value={filters.classification}
          onChange={(e) => setFilters({ ...filters, classification: e.target.value })}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-2"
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
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-2"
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
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-2"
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
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <input
          type="date"
          aria-label="Date To"
          value={filters.date_to}
          onChange={(e) => setFilters({ ...filters, date_to: e.target.value })}
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <input
          type="text"
          aria-label="Filter Facility"
          value={filters.facility_name}
          onChange={(e) => setFilters({ ...filters, facility_name: e.target.value })}
          placeholder="Reporting Facility"
          className="rounded-lg border border-slate-300 px-2.5 py-2"
        />
        <label className="flex items-center gap-2 px-2 font-semibold text-slate-700">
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
          className="rounded-lg bg-blue-700 px-3 py-2 font-bold text-white transition hover:bg-blue-800 disabled:opacity-60"
        >
          {survLoading ? "Applying..." : "Apply Filters"}
        </button>
      </div>

      {/* Drill-Down Breadcrumbs + Map */}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="font-bold text-slate-700">Drill-Down Scope:</span>
          <button
            type="button"
            onClick={() => handleMapDrillDown({ state: "", district: "", mandal: "" })}
            className={`rounded-lg border px-2.5 py-1 font-bold ${
              !filters.state
                ? "border-blue-700 bg-blue-700 text-white"
                : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
            }`}
          >
            All India
          </button>
          {filters.state && (
            <>
              <span className="text-slate-400">&rsaquo;</span>
              <button
                type="button"
                onClick={() =>
                  handleMapDrillDown({ state: filters.state, district: "", mandal: "" })
                }
                className={`rounded-lg border px-2.5 py-1 font-bold ${
                  filters.state && !filters.district
                    ? "border-blue-700 bg-blue-700 text-white"
                    : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {filters.state}
              </button>
            </>
          )}
          {filters.district && (
            <>
              <span className="text-slate-400">&rsaquo;</span>
              <button
                type="button"
                onClick={() =>
                  handleMapDrillDown({
                    state: filters.state,
                    district: filters.district,
                    mandal: "",
                  })
                }
                className={`rounded-lg border px-2.5 py-1 font-bold ${
                  filters.district && !filters.mandal
                    ? "border-blue-700 bg-blue-700 text-white"
                    : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                }`}
              >
                {filters.district}
              </button>
            </>
          )}
          {filters.mandal && (
            <>
              <span className="text-slate-400">&rsaquo;</span>
              <span className="rounded-lg border border-indigo-300 bg-indigo-50 px-2.5 py-1 font-bold text-indigo-900">
                {filters.mandal}
              </span>
            </>
          )}
        </div>
        <IndiaSurveillanceMap
          rows={{ state: stateRows, district: districtRows, mandal: mandalRows }}
          selection={{ state: filters.state, district: filters.district, mandal: filters.mandal }}
          frame={activePlaybackFrame}
          onDrill={handleMapDrillDown}
          loading={survLoading}
        />
      </div>

      {/* State & District Breakdown Tables */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm font-bold text-slate-900">
            State / UT Distribution ({dimension})
          </h3>
          <div className="max-h-64 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">State</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                  <th className="p-2.5">Ruled Out</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {stateRows.length === 0 ? (
                  <tr>
                    <td colSpan="4" className="p-3 text-slate-500">
                      No state aggregates yet.
                    </td>
                  </tr>
                ) : (
                  stateRows.map((row) => (
                    <tr
                      key={row.state}
                      className="cursor-pointer hover:bg-slate-50"
                      onClick={() =>
                        handleMapDrillDown({ state: row.state, district: "", mandal: "" })
                      }
                    >
                      <td className="p-2.5 font-bold text-blue-900 underline-offset-2 hover:underline">
                        {row.state}
                      </td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {Number(row.confirmed_cases).toLocaleString()}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">
                        {Number(row.suspected_cases).toLocaleString()}
                      </td>
                      <td className="p-2.5 font-mono text-slate-600">
                        {Number(row.ruled_out_cases).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-bold text-slate-900">
            District Breakdown ({dimension})
          </h3>
          <div className="max-h-64 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">District (State)</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                  <th className="p-2.5">Unknown Geo</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {districtRows.length === 0 ? (
                  <tr>
                    <td colSpan="4" className="p-3 text-slate-500">
                      No district aggregates yet.
                    </td>
                  </tr>
                ) : (
                  districtRows.map((row) => (
                    <tr
                      key={`${row.state}-${row.district}`}
                      className="cursor-pointer hover:bg-slate-50"
                      onClick={() =>
                        handleMapDrillDown({
                          state: row.state,
                          district: row.district,
                          mandal: "",
                        })
                      }
                    >
                      <td className="p-2.5 font-semibold text-blue-900">
                        {row.district} <span className="text-slate-500">({row.state})</span>
                      </td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {Number(row.confirmed_cases).toLocaleString()}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">
                        {Number(row.suspected_cases).toLocaleString()}
                      </td>
                      <td className="p-2.5 font-mono text-rose-700">
                        {Number(row.unknown_geo_cases).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {/* Mandal, Locality, and Referral Tables */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div>
          <h3 className="mb-2 text-sm font-bold text-slate-900">Mandal / Subdistrict Drilldown</h3>
          <div className="max-h-60 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">Mandal (District)</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {mandalRows.map((row) => (
                  <tr
                    key={`${row.state}-${row.district}-${row.mandal}`}
                    className="hover:bg-slate-50"
                  >
                    <td className="p-2.5 font-medium">
                      {row.mandal} <span className="text-slate-500">({row.district})</span>
                    </td>
                    <td className="p-2.5 font-mono font-bold text-emerald-700">
                      {Number(row.confirmed_cases).toLocaleString()}
                    </td>
                    <td className="p-2.5 font-mono text-amber-700">
                      {Number(row.suspected_cases).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-bold text-slate-900">
            Locality View (Small-Cohort Suppressed)
          </h3>
          <div className="max-h-60 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">Locality / Mandal</th>
                  <th className="p-2.5">Confirmed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {localityRows.map((row, idx) => (
                  <tr key={idx} className="hover:bg-slate-50">
                    <td className="p-2.5">
                      {row.locality} <span className="text-slate-500">({row.mandal})</span>
                    </td>
                    <td className="p-2.5 font-mono font-bold text-slate-800">
                      {formatSuppressed(row.confirmed_cases, row.suppressed)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-bold text-slate-900">
            Interstate Healthcare Referral Flows
          </h3>
          <div className="max-h-60 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">Resident State</th>
                  <th className="p-2.5">Treated In</th>
                  <th className="p-2.5">Confirmed</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {referrals.length === 0 ? (
                  <tr>
                    <td colSpan="3" className="p-3 text-slate-500">
                      No cross-state referrals in selection.
                    </td>
                  </tr>
                ) : (
                  referrals.map((r, idx) => (
                    <tr key={idx} className="hover:bg-slate-50">
                      <td className="p-2.5 font-semibold">{r.resident_state}</td>
                      <td className="p-2.5 font-semibold text-blue-800">{r.treatment_state}</td>
                      <td className="p-2.5 font-mono font-bold">
                        {formatSuppressed(r.confirmed_cases, r.suppressed)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
