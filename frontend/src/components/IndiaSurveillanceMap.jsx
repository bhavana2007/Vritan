import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

const DISPLAY = {
  suppressed: ["Privacy suppressed", "#9b79cc", "6 4"],
  unavailable: ["Data unavailable", "#eceff2", "2 4"],
  zero_cases: ["Zero confirmed", "#d9f1ee"],
  low: ["1–9 confirmed", "#f7c777"],
  medium: ["10–49 confirmed", "#e5813a"],
  high: ["50–199 confirmed", "#c23f33"],
  severe: ["200+ confirmed", "#7c182a"],
};
const FILES = { state: "adm1", district: "adm2", mandal: "adm3" };
const FIELDS = { state: ["state"], district: ["state", "district"], mandal: ["state", "district", "mandal"] };
const keyOf = (row, level) => FIELDS[level].map((field) => String(row?.[field] || "").toLowerCase()).join("|");
const countOf = (status, count) => status === "reported" ? Number(count).toLocaleString() + " confirmed" : DISPLAY[status][0];

function colorKey(status, count) {
  if (status !== "reported") return status;
  if (count >= 200) return "severe";
  if (count >= 50) return "high";
  if (count >= 10) return "medium";
  return "low";
}

export default function IndiaSurveillanceMap({ rows, selection, frame, onDrill, loading }) {
  const { state, district, mandal } = selection;
  const level = district ? "mandal" : state ? "district" : "state";
  const container = useRef(null);
  const mapRef = useRef(null);
  const lastView = useRef("");
  const [geometry, setGeometry] = useState({});
  const [errors, setErrors] = useState({});
  const source = geometry[level];
  const boundaryError = errors[level];

  useEffect(() => {
    const map = L.map(container.current, {
      center: [22.5, 80], zoom: 4, minZoom: 2, maxZoom: 12, zoomSnap: 0.25,
      scrollWheelZoom: false, zoomAnimation: false,
    });
    map.attributionControl.setPrefix(false);
    map.attributionControl.addAttribution('<a href="/geo/ATTRIBUTION.md">geoBoundaries · CC BY 2.5 IN / ODbL</a>');
    mapRef.current = map;
    const observer = new ResizeObserver(() => map.invalidateSize({ animate: false }));
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (source || boundaryError) return;
    const controller = new AbortController();
    fetch(import.meta.env.BASE_URL + "geo/india-" + FILES[level] + ".geojson", { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error("Boundary data unavailable");
        return response.json();
      })
      .then((data) => setGeometry((previous) => ({ ...previous, [level]: data })))
      .catch(() => {
        if (!controller.signal.aborted) setErrors((previous) => ({ ...previous, [level]: true }));
      });
    return () => controller.abort();
  }, [level, source, boundaryError]);

  const inScope = (row) => (!state || row.state?.toLowerCase() === state.toLowerCase())
    && (!district || row.district?.toLowerCase() === district.toLowerCase());
  const regions = (rows[level] || []).filter(inScope);
  const shapes = (source?.features || []).filter((item) => inScope(item.properties));
  const counts = frame?.[level + "_counts"];
  const byRegion = new Map(regions.map((row) => [keyOf(row, level), row]));
  const mapped = new Set(shapes.map((shape) => keyOf(shape.properties, level)));
  function metric(region) {
    const row = byRegion.get(keyOf(region, level));
    if (!row || loading) return { status: "unavailable", count: null };
    if (row.suppressed) return { status: "suppressed", count: null };
    const count = frame ? counts?.[keyOf(region, level)] : row.confirmed_cases;
    const status = count === undefined || count === null ? "unavailable" : count === 0 ? "zero_cases" : "reported";
    return { status, count };
  }

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !source) return;
    const layer = L.geoJSON({ type: "FeatureCollection", features: shapes }, {
      style(feature) {
        const { status, count } = metric(feature.properties);
        const [, fillColor, dashArray] = DISPLAY[colorKey(status, count)];
        return {
          fillColor, fillOpacity: 0.86, color: status === "unavailable" ? "#757f8d" : "#38465c",
          dashArray, weight: mandal && feature.properties.mandal === mandal ? 3 : 1,
        };
      },
      onEachFeature(feature, item) {
        const region = feature.properties;
        const name = region[level];
        const { status, count } = metric(region);
        const tooltip = document.createElement("span");
        tooltip.textContent = name + " · " + countOf(status, count);
        item.bindTooltip(tooltip, { sticky: true });
        const drill = () => onDrill({
          state: region.state || "", district: region.district || "", mandal: region.mandal || "",
        });
        item.on("click", drill);
        item.on("add", () => {
          const element = item.getElement();
          if (!element) return;
          element.setAttribute("tabindex", "0");
          element.setAttribute("role", "button");
          element.setAttribute("aria-label", tooltip.textContent);
          element.onkeydown = (event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              drill();
            }
          };
        });
      },
    }).addTo(map);
    const zoomKey = [level, state, district, mandal].join("|");
    if (lastView.current !== zoomKey) {
      const selected = layer.getLayers().find((item) => mandal && item.feature.properties.mandal === mandal);
      const bounds = selected?.getBounds() || layer.getBounds();
      if (bounds.isValid()) map.fitBounds(bounds, { padding: [16, 16], maxZoom: 10, animate: false });
      lastView.current = zoomKey;
    }
    return () => layer.remove();
    // Update the Leaflet layer from the current render without re-fitting on playback.
  });

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 space-y-3" aria-labelledby="surveillance-map-title">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 id="surveillance-map-title" className="text-lg font-bold text-slate-900">India surveillance map</h3>
        <span className="text-sm text-slate-600">{frame?.period || "Selected reporting period"}</span>
      </div>
      <div className="relative isolate">
        <div ref={container} className="h-[340px] rounded-xl bg-slate-100 sm:h-[500px]" aria-label="Interactive India surveillance map" />
        {(!source || !shapes.length) && <p className="absolute z-[500] left-12 right-4 top-3 rounded-lg bg-white p-2 text-sm text-slate-700">
          {!source && !boundaryError ? "Loading boundaries…" : "Matching boundaries are unavailable. Use the regional list below."}
        </p>}
      </div>
      <ul aria-label="Map legend" className="flex flex-wrap gap-x-4 gap-y-2 text-xs text-slate-700">
        {Object.entries(DISPLAY).map(([id, [label, color, dash]]) => <li key={id} className="flex items-center gap-1.5">
          <span aria-hidden="true" className="inline-block h-3 w-5 rounded-sm border border-slate-600"
            style={{ backgroundColor: color, borderStyle: dash ? "dashed" : "solid" }} />
          {label}
        </li>)}
      </ul>
      {regions.length > 0 && <div>
        <h4 className="text-sm font-semibold">Regional list</h4>
        <ul className="mt-2 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {regions.map((region) => {
            const key = keyOf(region, level);
            const { status, count } = metric(region);
            return <li key={key}>
              <button type="button" className="flex w-full items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-left text-sm hover:bg-blue-50"
                onClick={() => onDrill({ state: region.state || "", district: region.district || "", mandal: region.mandal || "" })}>
                <span className="font-medium">{region[level]}{source && !mapped.has(key) && <small className="block font-normal text-slate-500">Listed region only</small>}</span>
                <span className="text-xs text-slate-600">{countOf(status, count)}</span>
              </button>
            </li>;
          })}
        </ul>
      </div>}
    </section>
  );
}
