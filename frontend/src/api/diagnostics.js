import { apiClient } from "./client";

export const diagnosticStatuses = ["Ordered", "Accepted", "Collected", "Processing", "Completed", "Rejected"];

const base = "/api/v1/laboratory";
const appointment = (id) => `${base}/appointments/${encodeURIComponent(id)}`;
const order = (id) => `${base}/orders/${encodeURIComponent(id)}`;

export const diagnosticsApi = {
  appointmentOrders: (id) => apiClient.get(appointment(id) + "/orders", { cache: "no-store" }),
  laboratories: (id) => apiClient.get(appointment(id) + "/laboratories", { cache: "no-store" }),
  create: (request) => apiClient.post(base + "/orders", request),
  patientOrders: () => apiClient.get(base + "/patient/orders", { cache: "no-store" }),
  queue: () => apiClient.get(base + "/queue", { cache: "no-store" }),
  status: (id, request) => apiClient.patch(order(id) + "/status", request),
  upload: (id, form) => apiClient.post(order(id) + "/report", form),
  overview: (id) => apiClient.get(`/api/v1/organizations/${encodeURIComponent(id)}/diagnostic-overview`),
  resultWorkspace: (id) => apiClient.get(order(id) + "/result-workspace", { cache: "no-store" }),
  saveResult: (id, draft) => apiClient.put(order(id) + "/result-draft", draft),
  finalizeResult: (id, version, review) => apiClient.post(`${order(id)}/results/${version}/finalize`, review),
  results: (id) => apiClient.get(order(id) + "/results", { cache: "no-store" }),
  resultHistory: (id) => apiClient.get(appointment(id) + "/result-history", { cache: "no-store" }),
};

const affiliations = base + "/affiliations";
export const affiliationApi = {
  branches: () => apiClient.get(affiliations + "/branches"),
  branch: (id) => apiClient.get(`${affiliations}/branches/${id}`, { cache: "no-store" }),
  manage: (branch, laboratory, action) => apiClient.put(
    `${affiliations}/branches/${branch}/laboratories/${laboratory}`, { action }
  ),
  laboratory: () => apiClient.get(affiliations + "/laboratory", { cache: "no-store" }),
  decide: (id, decision) => apiClient.put(`${affiliations}/laboratory/${id}`, { decision }),
};

export async function downloadDiagnosticReport(fileUrl) {
  const file = await apiClient.downloadFile(fileUrl, { cache: "no-store" });
  const extension = {
    "application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
  }[file.type] || "bin";
  const objectUrl = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = "diagnostic-report." + extension;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}
