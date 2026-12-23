import { useCallback, useEffect, useRef, useState } from "react";
import { apiClient } from "../api/client";
import { medicinesApi } from "../api/medicines";

export const PHARMACY_API_BASE = "/api/v1/pharmacy";

export function usePharmacyPortal() {
  const [queue, setQueue] = useState(null);
  const [inventory, setInventory] = useState([]);
  const [altRequests, setAltRequests] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const actionInFlight = useRef(false);

  const refresh = useCallback(async () => {
    const response = await apiClient.get(PHARMACY_API_BASE + "/queue");
    setQueue(response.data);
    if (response.data.fulfillment_enabled) {
      const stock = await apiClient.get(PHARMACY_API_BASE + "/inventory/batches");
      setInventory(stock.data.items || []);
    }
    try {
      const altRes = await medicinesApi.listAlternativeRequests({ status_filter: "PENDING_REVIEW" });
      setAltRequests(altRes?.data?.items || altRes?.items || []);
    } catch {
      // Pharmacy may only review verified orders
    }
  }, []);

  useEffect(() => {
    refresh().catch((err) => setError(err.message));
  }, [refresh]);

  const run = useCallback(async (action) => {
    if (actionInFlight.current) return;
    actionInFlight.current = true;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (err) {
      setError(err.message || "The pharmacy request failed.");
    } finally {
      actionInFlight.current = false;
      setBusy(false);
    }
  }, []);

  return {
    queue,
    inventory,
    altRequests,
    busy,
    error,
    setError,
    message,
    setMessage,
    refresh,
    run,
  };
}
