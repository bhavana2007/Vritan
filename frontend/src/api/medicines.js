import { apiClient } from "./client";

export const medicinesApi = {
  getSources: () => apiClient.get("/api/v1/medicines/sources"),
  matchMedicine: (params) => {
    const query = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        query.set(k, String(v));
      }
    });
    return apiClient.get(`/api/v1/medicines/match?${query.toString()}`);
  },
  getPrescriptionAlternatives: (prescriptionRef) =>
    apiClient.get(`/api/v1/medicines/prescriptions/${encodeURIComponent(prescriptionRef)}/alternatives`),
  getRecordAlternatives: (recordId, confirmedUncertain = false) =>
    apiClient.get(
      `/api/v1/medicines/records/${encodeURIComponent(recordId)}/alternatives?confirmed_uncertain=${Boolean(confirmedUncertain)}`
    ),
  requestAlternativeReview: (payload) =>
    apiClient.post("/api/v1/medicines/alternatives/requests", payload),
  listAlternativeRequests: (params = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        query.set(k, String(v));
      }
    });
    const qs = query.toString();
    return apiClient.get(`/api/v1/medicines/alternatives/requests${qs ? `?${qs}` : ""}`);
  },
  reviewAlternativeRequest: (requestUid, payload) =>
    apiClient.post(`/api/v1/medicines/alternatives/requests/${encodeURIComponent(requestUid)}/review`, payload),
  getRequestHistory: (requestUid) =>
    apiClient.get(`/api/v1/medicines/alternatives/requests/${encodeURIComponent(requestUid)}/history`),
};
