import { apiClient } from "./client";

export const prescriptionsApi = {
  getPrescriptions: () => apiClient.get("/patient/prescriptions"),
  generateQR: (payload) => apiClient.post("/prescriptions/verify/generate", payload),
  revokeQR: (payload) => apiClient.post("/prescriptions/verify/revoke", payload),
  qrStatus: (query) => apiClient.get(`/prescriptions/verify/status?${query}`, { cache: "no-store" }),
  qrImage: (query) => apiClient.downloadFile(`/prescriptions/verify/image?${query}`, { cache: "no-store" }),
  verifyQR: (verificationId) => apiClient.get(`/prescriptions/verify/${encodeURIComponent(verificationId)}`, { cache: "no-store", redirectOnUnauthorized: false }),
};
