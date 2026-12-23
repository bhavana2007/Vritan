import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";

export default function GovernmentResources() {
  const { analytics, surveillance, resources, dimension } = useGovernmentSurveillance();

  const overview = analytics?.overview || {};
  const regions = analytics?.regional_infrastructure || [];
  const diseaseTrends = analytics?.disease_surveillance || [];
  const specializations = analytics?.specialization_coverage || [];
  const facilityRows = surveillance?.facility_contributions || [];
  const resSummary = resources?.summary || {};
  const resRegions = resources?.regional_resources || [];

  return (
    <div className="space-y-6">
      {/* Regional Healthcare Resource & Demand Intelligence */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Regional Healthcare Resource &amp; Demand Intelligence
            </h2>
            <p className="text-xs text-slate-500">
              Derived strictly from verified hospital branches, laboratories, diagnostic orders, and tracked pharmacy batches. Unreported bed capacity is labeled unavailable.
            </p>
          </div>
          <span className="rounded-full border border-slate-300 bg-slate-100 px-3 py-1 text-[11px] font-bold text-slate-700">
            Beds / ICU Telemetry:{" "}
            {resSummary.capacity_telemetry_status || "Unavailable — not reported"}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-3 lg:grid-cols-6">
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">Verified Branches</div>
            <div className="mt-1 text-xl font-extrabold text-slate-900">
              {Number(resSummary.active_branches || 0)}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">
              Verified Clinicians
            </div>
            <div className="mt-1 text-xl font-extrabold text-slate-900">
              {Number(resSummary.verified_doctors || 0)}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">
              Diagnostic Lab Orders
            </div>
            <div className="mt-1 text-xl font-extrabold text-blue-800">
              {resSummary.lab_orders_demand === null || resSummary.lab_orders_demand === undefined
                ? "Unavailable (<5)"
                : Number(resSummary.lab_orders_demand).toLocaleString()}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">
              Pharmacy Batches / Units
            </div>
            <div className="mt-1 text-xl font-extrabold text-emerald-800">
              {resSummary.medicine_units_on_hand === null ||
              resSummary.medicine_units_on_hand === undefined
                ? "Unavailable"
                : `${Number(resSummary.medicine_batches_in_stock || 0)} / ${Number(
                    resSummary.medicine_units_on_hand
                  ).toLocaleString()}`}
            </div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">Hospital Beds</div>
            <div className="mt-1 text-sm font-bold text-slate-500">Unavailable</div>
          </div>
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="text-[10px] font-bold uppercase text-slate-500">ICU / Oxygen Supply</div>
            <div className="mt-1 text-sm font-bold text-slate-500">Unavailable</div>
          </div>
        </div>

        <div className="max-h-60 overflow-x-auto rounded-xl border border-slate-200">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-100 font-bold uppercase text-slate-700">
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
                  <td className="p-2.5 font-bold">
                    {r.district} <span className="text-slate-500">({r.state})</span>
                  </td>
                  <td className="p-2.5 font-mono">
                    {r.hospitals} / {r.active_branches}
                  </td>
                  <td className="p-2.5 font-mono">{r.verified_doctors}</td>
                  <td className="p-2.5 font-mono">
                    {r.verified_labs} / {r.lab_orders_demand}
                  </td>
                  <td className="p-2.5 font-mono">
                    {r.verified_pharmacies} / {r.medicine_units_on_hand}
                  </td>
                  <td className="p-2.5 italic text-slate-500">Unavailable (not reported)</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Reporting Facility Contributions + Legacy Regional Network */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-bold text-slate-900">
            Reporting Facility Contributions ({dimension})
          </h2>
          <div className="max-h-56 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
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
                    <td className="p-2.5 font-semibold">
                      {f.facility_name} <span className="text-slate-500">({f.district})</span>
                    </td>
                    <td className="p-2.5">
                      {f.is_independent_clinic ? "Independent Clinic" : "Hospital Branch"}
                    </td>
                    <td className="p-2.5 font-mono font-bold text-emerald-700">
                      {f.confirmed_cases}
                    </td>
                    <td className="p-2.5 font-mono text-amber-700">{f.suspected_cases}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="space-y-3 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <h2 className="text-sm font-bold text-slate-900">
            Legacy Regional Network Infrastructure
          </h2>
          <div className="grid grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="font-bold text-slate-500">Total Hospitals</div>
              <div className="text-lg font-extrabold">{Number(overview.hospitals || 0)}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="font-bold text-slate-500">Clinical Encounters</div>
              <div className="text-lg font-extrabold text-blue-800">
                {Number(overview.appointments || 0)}
              </div>
            </div>
          </div>
          {diseaseTrends.length > 0 && (
            <div className="max-h-36 overflow-x-auto rounded-xl border border-slate-200">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                  <tr>
                    <th className="p-2">Condition</th>
                    <th className="p-2">Cases</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {diseaseTrends.map((d, i) => (
                    <tr key={i}>
                      <td className="p-2 font-semibold">{d.condition}</td>
                      <td className="p-2 font-mono">{d.cases}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {specializations.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {regions.slice(0, 6).map((r, i) => (
                <span
                  key={i}
                  className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px]"
                >
                  {r.city}: {r.branches} br
                </span>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
