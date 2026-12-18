import { apiClient } from "./client";

export const appointmentsApi = {
  getAppointments: () => apiClient.get("/patient/appointments"),
  getOrganizations: () => apiClient.get("/patient/appointments/organizations"),
  getBranches: (orgId) => apiClient.get(`/patient/appointments/organizations/${orgId}/branches`),
  getDepartments: (branchId) => apiClient.get(`/patient/appointments/branches/${branchId}/departments`),
  getDoctors: (deptId) => apiClient.get(`/patient/appointments/departments/${deptId}/doctors`),
  getIndependentDoctors: () => apiClient.get("/patient/appointments/independent-doctors"),
  getTelemedicineDoctors: () => apiClient.get("/patient/appointments/telemedicine-doctors"),
  getDoctorById: (doctorId) => apiClient.get(`/patient/appointments/doctors/by-user/${doctorId}`),
  getAvailableSlots: (doctorId, date, branchId) => apiClient.get(`/api/v1/appointments/slots?doctor_id=${doctorId}&date=${date}${branchId ? `&branch_id=${branchId}` : "&scope=independent"}`),
  lockSlot: (data) => apiClient.post("/api/v1/appointments/slots/lock", data),
  bookAppointment: (data) => apiClient.post("/api/v1/appointments/book", data),
  getBookingStatus: (data) => {
    const params = new URLSearchParams({
      doctor_id: String(data.doctor_id),
      date: data.date,
      time: data.time
    });
    if (data.slot_id !== undefined && data.slot_id !== null) {
      params.set("slot_id", String(data.slot_id));
    }
    return apiClient.get(`/api/v1/appointments/book/status?${params.toString()}`);
  },
  cancelAppointment: (id) => apiClient.post(`/patient/appointments/${id}/cancel`),
  rescheduleAppointment: (id, payload) => apiClient.post(`/patient/appointments/${id}/reschedule`, payload),
  confirmLocationChange: (id, decision) =>
    apiClient.post(`/patient/appointments/${id}/confirm-location-change`, { decision }),
  discoverAppointments: (params) => {
    const query = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") query.set(k, String(v));
    });
    return apiClient.get(`/patient/appointments/discover?${query.toString()}`);
  }
};
