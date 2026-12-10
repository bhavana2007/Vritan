import { apiClient } from "./client";

export const patientApi = {
  getProfile: () => apiClient.get("/patient/me"),
  updateProfile: (data) => apiClient.put("/profile/patient", data),
  getDashboardSummary: () => apiClient.get("/patient/dashboard-summary"),
  getAccessRequests: (signal) => apiClient.get("/patient/access-requests", { signal, cache: "no-store" }),
  respondAccessRequest: (id, decision) => apiClient.post(`/patient/access-requests/${id}/${decision}`)
};
