import { apiClient } from "../api/client";
import { signInStakeholderWithGoogle } from "../firebase";
import { stakeholderGoogleService } from "./authService";

function accountOptions() {
  const token = localStorage.getItem("vritan_account_token");
  return { redirectOnUnauthorized: false, headers: token ? { Authorization: `Bearer ${token}` } : {} };
}

export const accountApi = {
  get: (path) => apiClient.get(`/account${path}`, accountOptions()),
  post: (path, payload) => apiClient.post(`/account${path}`, payload, accountOptions()),
  put: (path, payload) => apiClient.put(`/account${path}`, payload, accountOptions()),
};

export async function upgradeAccountSession() {
  if (localStorage.getItem("vritan_account_token")) return;
  const { account_token: token } = await apiClient.post("/account/session", {}, { redirectOnUnauthorized: false });
  localStorage.setItem("vritan_account_token", token);
}

export function submitRole(path, payload) {
  const token = localStorage.getItem("vritan_account_token");
  if (!token) throw new Error("Sign in to submit your application.");
  const authorization = `Bearer ${token}`;
  return apiClient.post(path, payload, { redirectOnUnauthorized: false,
    headers: { Authorization: authorization, "X-Account-Authorization": authorization } });
}

export async function googleAccountProof() {
  const availability = await stakeholderGoogleService.availability();
  if (!availability?.enabled) throw new Error("Google sign-in is currently unavailable.");
  return signInStakeholderWithGoogle(availability.project_id);
}
