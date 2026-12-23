import { createContext, useContext } from "react";

export const GovernmentSurveillanceContext = createContext(null);

export function formatSuppressed(val, suppressed) {
  if (val === null || val === undefined || suppressed) {
    return "Suppressed (< 5)";
  }
  return Number(val).toLocaleString();
}

export function useGovernmentSurveillance() {
  const ctx = useContext(GovernmentSurveillanceContext);
  if (!ctx) {
    throw new Error(
      "useGovernmentSurveillance must be used within a GovernmentSurveillanceProvider"
    );
  }
  return ctx;
}
