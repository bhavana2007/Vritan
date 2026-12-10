import { apiClient } from "../api/client";

async function postJson(path, body) {
  return apiClient.post(path, body);
}

export const doctorAuthService = {
  loginWithPassword(identifier, password) {
    return postJson("/login", {
      identifier: identifier.trim(),
      password,
    });
  },
  sendResetOtp(email) {
    return postJson("/doctor/send-reset-otp", { email });
  },
  verifyResetOtp(email, otp) {
    return postJson("/doctor/verify-reset-otp", { email, otp });
  },
  resetPassword(email, otp, newPassword) {
    return postJson("/doctor/reset-password", {
      email,
      otp,
      new_password: newPassword,
    });
  },
};

export const patientAuthService = {
  register(payload) {
    return postJson("/register", payload);
  },
  async loginWithOtp(mobile, firebase_id_token) {
    try {
      return await postJson("/login/patient-firebase", { mobile, firebase_id_token });
    } catch (err) {
      if (err.status === 404 && err.data?.detail === "NO_ACCOUNT") {
        err.needsRegistration = true;
      }
      throw err;
    }
  },
};

export const adminAuthService = {
  login(identifier, password) {
    return postJson("/admin/login", {
      identifier: identifier.trim().toLowerCase(),
      password,
    });
  },
  loginWithGoogle(firebase_id_token) {
    return postJson("/admin/login/google", { firebase_id_token });
  },
  googleStatus() {
    return apiClient.get("/admin/google/status", { redirectOnUnauthorized: false });
  },
  linkGoogle(firebase_id_token, password) {
    return apiClient.post("/admin/google/link", { firebase_id_token, password }, { redirectOnUnauthorized: false });
  },
  unlinkGoogle(password) {
    return apiClient.post("/admin/google/unlink", { password }, { redirectOnUnauthorized: false });
  },
};

export const stakeholderGoogleService = {
  availability() {
    return apiClient.get("/auth/google/availability");
  },
  login(firebase_id_token, expected_role) {
    return postJson("/login/google", { firebase_id_token, expected_role });
  },
};

export const labAuthService = {
  login(email, password) {
    return postJson("/lab/login", {
      email: email.trim().toLowerCase(),
      password,
    });
  },
};
