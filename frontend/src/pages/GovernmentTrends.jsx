import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";

export default function GovernmentTrends() {
  const {
    surveillance,
    dimension,
    granularity,
    setGranularity,
    scenario,
    filters,
    isPlaying,
    setIsPlaying,
    playbackIdx,
    setPlaybackIdx,
    frames,
    activePlaybackFrame,
    fetchSurveillance,
  } = useGovernmentSurveillance();

  const progSeries = surveillance?.progression?.series || [];
  const diseaseBreakdown = surveillance?.disease_breakdown || [];
  const forecast = surveillance?.forecast || {};

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Temporal Disease Progression & Playback */}
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h1 className="text-xl font-bold text-slate-900">
                Temporal Disease Progression &amp; Playback
              </h1>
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
                  className={`rounded-lg border px-2.5 py-1 font-bold capitalize ${
                    granularity === g
                      ? "border-indigo-700 bg-indigo-700 text-white"
                      : "border-slate-200 bg-slate-50 text-slate-700"
                  }`}
                >
                  {g}
                </button>
              ))}
            </div>
          </div>

          {frames.length > 0 && (
            <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      if (playbackIdx < 0 || playbackIdx >= frames.length - 1) setPlaybackIdx(0);
                      setIsPlaying((p) => !p);
                    }}
                    className="rounded-lg bg-indigo-700 px-3 py-1 font-bold text-white"
                  >
                    {isPlaying ? "Pause" : "Play Timeline"}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setIsPlaying(false);
                      setPlaybackIdx(-1);
                    }}
                    className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-semibold"
                  >
                    Show All Periods
                  </button>
                </div>
                <span className="font-mono font-bold text-indigo-900">
                  {activePlaybackFrame
                    ? `${activePlaybackFrame.period} (${activePlaybackFrame.confirmed_cases} confirmed)`
                    : `Cumulative (${frames.length} periods)`}
                </span>
              </div>
              <input
                type="range"
                aria-label="Timeline Playback Slider"
                min={-1}
                max={frames.length - 1}
                value={playbackIdx}
                onChange={(e) => {
                  setIsPlaying(false);
                  setPlaybackIdx(Number(e.target.value));
                }}
                className="w-full"
              />
            </div>
          )}

          <div className="max-h-60 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
                <tr>
                  <th className="p-2.5">Period ({granularity})</th>
                  <th className="p-2.5">Confirmed</th>
                  <th className="p-2.5">Suspected</th>
                  <th className="p-2.5">Ruled Out</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {progSeries.length === 0 ? (
                  <tr>
                    <td colSpan="4" className="p-3 text-slate-500">
                      No dated surveillance trends recorded.
                    </td>
                  </tr>
                ) : (
                  progSeries.map((row) => (
                    <tr
                      key={row.period}
                      className={
                        activePlaybackFrame?.period === row.period
                          ? "bg-indigo-50 font-bold"
                          : "hover:bg-slate-50"
                      }
                    >
                      <td className="p-2.5 font-mono">{row.period}</td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {row.confirmed_cases}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">{row.suspected_cases}</td>
                      <td className="p-2.5 font-mono text-slate-600">{row.ruled_out_cases}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Monitored Disease Burden & Threshold Rules */}
        <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Monitored Disease Burden &amp; Threshold Rules
            </h2>
            <p className="text-xs text-slate-500">
              ICD-coded notifiable diseases tracked across clinical descriptions &amp; lab verification rules.
            </p>
          </div>
          <div className="max-h-72 overflow-x-auto rounded-xl border border-slate-200">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-100 font-bold uppercase text-slate-700">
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
                  <tr>
                    <td colSpan="5" className="p-3 text-slate-500">
                      No disease episodes in active filter.
                    </td>
                  </tr>
                ) : (
                  diseaseBreakdown.map((d) => (
                    <tr key={d.disease_code} className="hover:bg-slate-50">
                      <td className="p-2.5">
                        <span className="font-bold text-slate-900">{d.disease_name}</span>
                        <div className="text-[11px] text-slate-500">
                          {d.disease_code}
                          {d.category ? ` · ${d.category}` : ""}
                        </div>
                      </td>
                      <td className="p-2.5 font-mono">
                        {d.alert_threshold_daily} ({d.notifiable ? "Notifiable" : "Monitor"})
                      </td>
                      <td className="p-2.5 font-mono font-bold text-emerald-700">
                        {d.confirmed_cases}
                      </td>
                      <td className="p-2.5 font-mono text-amber-700">{d.suspected_cases}</td>
                      <td className="p-2.5 font-mono text-slate-600">{d.ruled_out_cases}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      {/* Statistical Forecast Module */}
      <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-bold text-slate-900">
              Short-Term Statistical Forecast &amp; Uncertainty Intervals
            </h2>
            <p className="text-xs text-slate-500">
              {forecast.disclaimer ||
                "Statistical projections remain completely separate from confirmed clinical counts."}
            </p>
          </div>
          <span className="rounded-full border border-purple-200 bg-purple-50 px-3 py-1 text-xs font-bold text-purple-900">
            {forecast.status === "available"
              ? `${forecast.model_name}`
              : "Insufficient Data Guard Active"}
          </span>
        </div>

        {forecast.status !== "available" ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs font-medium text-slate-700">
            <strong>Status: Insufficient Historical Data</strong> —{" "}
            {!filters.disease
              ? "Select a specific disease filter on the Geo Surveillance page (e.g., Dengue Fever or Nipah Virus Disease) to evaluate statistical projections separately from multi-disease totals."
              : forecast.reason ||
                "At least 7 active historical reporting periods are needed before generating statistical bounds."}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-3 text-xs">
              <span className="rounded-lg border border-purple-200 bg-purple-50 px-3 py-1.5 font-bold text-purple-900">
                History Window: {forecast.history_days_used} days
              </span>
              <span className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 font-mono">
                Holdout Validation ({forecast.validation?.holdout_days}d): MAE ={" "}
                {forecast.validation?.mae} · RMSE = {forecast.validation?.rmse}
              </span>
            </div>
            <div className="overflow-x-auto rounded-xl border border-purple-200">
              <table className="w-full text-left text-xs">
                <thead className="bg-purple-50 font-bold uppercase text-purple-950">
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
                      <td className="p-2.5 font-mono font-bold text-purple-900">
                        {pt.projected_cases}
                      </td>
                      <td className="p-2.5 font-mono">{pt.lower_bound_95}</td>
                      <td className="p-2.5 font-mono">{pt.upper_bound_95}</td>
                      <td className="p-2.5 text-[11px] font-bold text-purple-700">
                        STATISTICAL PROJECTION (NOT CONFIRMED)
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
