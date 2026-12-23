import { useCallback, useEffect, useState } from "react";
import { apiClient } from "../api/client";
import { GovernmentSurveillanceContext } from "../hooks/useGovernmentSurveillance";

export function GovernmentSurveillanceProvider({ children }) {
  const [analytics, setAnalytics] = useState(null);
  const [surveillance, setSurveillance] = useState(null);
  const [resources, setResources] = useState(null);
  const [loading, setLoading] = useState(true);
  const [survLoading, setSurvLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState("");
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [actionMsg, setActionMsg] = useState("");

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

  const [isPlaying, setIsPlaying] = useState(false);
  const [playbackIdx, setPlaybackIdx] = useState(-1);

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

  const fetchSurveillance = useCallback(
    async (dim, gran, scen, activeFilters) => {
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
        setError(
          err instanceof Error ? err.message : "Could not load clinical surveillance overview."
        );
      } finally {
        setSurvLoading(false);
      }
    },
    [buildQueryParams]
  );

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.allSettled([
      apiClient.get("/api/v1/government/analytics"),
      apiClient.get(
        "/api/v1/government/surveillance/overview?dimension=residential&granularity=daily&scenario=nipah_449&include_synthetic=true"
      ),
      apiClient.get("/api/v1/government/surveillance/resources"),
    ])
      .then(([analyticsRes, survRes, resRes]) => {
        if (!active) return;
        if (analyticsRes.status === "fulfilled") setAnalytics(analyticsRes.value);
        if (survRes.status === "fulfilled") setSurveillance(survRes.value);
        else
          setError(
            survRes.reason instanceof Error
              ? survRes.reason.message
              : "Could not load clinical surveillance analytics."
          );
        if (resRes.status === "fulfilled") setResources(resRes.value);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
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

  const activePlaybackFrame =
    playbackIdx >= 0 && playbackIdx < frames.length ? frames[playbackIdx] : null;

  const handleLoadScenario = useCallback(
    async (scenarioKey) => {
      setDemoLoading(scenarioKey);
      setActionMsg("");
      setError("");
      try {
        const res = await apiClient.post("/api/v1/government/surveillance/demo/load", {
          scenario_key: scenarioKey,
        });
        setScenario(scenarioKey);
        setActionMsg(
          `Synthetic scenario "${scenarioKey}" processed cleanly: ${
            res?.total_confirmed ?? res?.confirmed ?? 0
          } confirmed cases (${res?.notice || "NOT A REAL OUTBREAK"}).`
        );
        await fetchSurveillance(dimension, granularity, scenarioKey, filters);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to load synthetic scenario.");
      } finally {
        setDemoLoading("");
      }
    },
    [dimension, granularity, filters, fetchSurveillance]
  );

  const handleMapDrillDown = useCallback(
    ({ state, district, mandal }) => {
      const nextFilters = {
        ...filters,
        state: state || "",
        district: district || "",
        mandal: mandal || "",
      };
      setFilters(nextFilters);
      fetchSurveillance(dimension, granularity, scenario, nextFilters);
    },
    [filters, dimension, granularity, scenario, fetchSurveillance]
  );

  const handleExportReport = useCallback(
    async (format) => {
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
        link.download =
          format === "json"
            ? "vritan_surveillance_report.json"
            : "vritan_surveillance_report.csv";
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(url);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to export surveillance report.");
      } finally {
        setExporting(false);
      }
    },
    [buildQueryParams, dimension, granularity, scenario, filters]
  );

  const value = {
    analytics,
    surveillance,
    resources,
    loading,
    survLoading,
    demoLoading,
    exporting,
    error,
    setError,
    actionMsg,
    setActionMsg,
    dimension,
    setDimension,
    granularity,
    setGranularity,
    scenario,
    setScenario,
    filters,
    setFilters,
    isPlaying,
    setIsPlaying,
    playbackIdx,
    setPlaybackIdx,
    frames,
    activePlaybackFrame,
    fetchSurveillance,
    handleLoadScenario,
    handleMapDrillDown,
    handleExportReport,
  };

  return (
    <GovernmentSurveillanceContext.Provider value={value}>
      {children}
    </GovernmentSurveillanceContext.Provider>
  );
}
