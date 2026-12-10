import { apiClient } from "./client";

function buildQuery(params) {
  const query = new URLSearchParams();
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      query.set(k, String(v));
    }
  });
  const qs = query.toString();
  return qs ? `?${qs}` : "";
}

export const locationsApi = {
  getHospitals: (params) => apiClient.get(`/api/v1/locations/hospitals${buildQuery(params)}`),
  getDoctors: (params) => apiClient.get(`/api/v1/locations/doctors${buildQuery(params)}`),
  getPharmacies: (params) => apiClient.get(`/api/v1/locations/pharmacies${buildQuery(params)}`),
  getLaboratories: (params) => apiClient.get(`/api/v1/locations/laboratories${buildQuery(params)}`),
  buildDirectionsUrl: (payload) => apiClient.post("/api/v1/locations/directions-url", payload),
  getDoctorClinicLocation: () => apiClient.get("/doctor/clinic-location"),
  updateDoctorClinicLocation: (payload) => apiClient.put("/doctor/clinic-location", payload),
};
