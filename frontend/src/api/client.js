import { API_BASE, parseFastApiDetail, stagingHeaders } from "../api";

export const ERROR_CATEGORY_LABELS = {
  network: "Network Connection Error",
  timeout: "Server Timeout",
  validation: "Validation Error",
  duplicate: "Duplicate Application",
  auth: "Authentication Error",
  smtp: "Email Delivery Error",
  rate_limit: "Rate Limit Exceeded",
  server: "Internal Server Error",
  unknown: "Request Error",
};

export function classifyApiError({ status = null, detail = "", isTimeout = false, isNetwork = false } = {}) {
  const text = String(detail || "").toLowerCase();
  if (isTimeout) return "timeout";
  if (isNetwork || !status) return "network";
  if (status === 409) return "duplicate";
  if ((status === 403 || status === 503) && /email delivery|mail server|mail provider|smtp|verification code|check email limits|check the email policy/.test(text)) return "smtp";
  if (status === 400 || status === 413 || status === 415 || status === 422) return "validation";
  if (status === 401 || status === 403) return "auth";
  if (status === 429) return "rate_limit";
  if (status === 503 && (text.includes("email") || text.includes("smtp") || text.includes("verification code"))) {
    return "smtp";
  }
  if (status >= 500) return "server";
  if (status === 404) return "auth";
  return "unknown";
}

export function formatApiError(err, fallback = "Something went wrong. Please try again.") {
  if (typeof err?.code === "string" && err.code.startsWith("auth/")) {
    const authMessages = {
      "auth/popup-closed-by-user": "Google sign-in popup was closed before completion.",
      "auth/popup-blocked": "Allow pop-ups for this site to continue with Google sign-in.",
      "auth/operation-not-allowed": "Google sign-in provider is not enabled in Firebase Authentication.",
      "auth/network-request-failed": "Firebase authentication could not reach Google servers. Check your network connection.",
    };
    const isNetwork = err.code === "auth/network-request-failed";
    const category = isNetwork ? "network" : "auth";
    return {
      category,
      title: ERROR_CATEGORY_LABELS[category],
      message: authMessages[err.code] || err.message || fallback,
    };
  }
  const message = parseFastApiDetail(err?.data) || err?.message || fallback;
  const category =
    err?.category ||
    classifyApiError({
      status: err?.status ?? null,
      detail: message,
      isTimeout: err?.name === "TimeoutError",
      isNetwork: Boolean(err?.isNetworkError),
    });
  return {
    category,
    title: err?.categoryLabel || ERROR_CATEGORY_LABELS[category] || ERROR_CATEGORY_LABELS.unknown,
    message,
  };
}

/**
 * Base API Client with built-in JWT authentication, error handling, and retry logic.
 */
class ApiClient {
  constructor(baseURL) {
    this.baseURL = baseURL;
  }

  getAuthHeaders() {
    // Phase 0: Use consistent key
    const token = localStorage.getItem("medilocker_token");
    const activeProfileId = localStorage.getItem("vritan_active_profile_id");
    if (!token || token === localStorage.getItem("vritan_account_token")) return {};
    const headers = { Authorization: `Bearer ${token}` };
    if (activeProfileId) {
      headers["X-Patient-Profile-ID"] = activeProfileId;
    }
    return headers;
  }

  getFriendlyErrorMessage(status) {
    switch (status) {
      case 400:
        return "Invalid request. Please review the entered details.";
      case 401:
        return "Invalid session or credentials. Please verify your token/OTP.";
      case 403:
        return "You don't have permission to access this resource.";
      case 404:
        return "The requested account or information could not be found.";
      case 409:
        return "An account or application with these details already exists.";
      case 413:
        return "Uploaded file exceeds the maximum allowed size.";
      case 415:
        return "Unsupported file format. Please upload PDF, PNG, JPG, or WebP.";
      case 422:
        return "Invalid request payload. Please verify your inputs.";
      case 429:
        return "Too many requests. Please wait a moment before trying again.";
      case 503:
        return "A required service is temporarily unavailable. Please try again shortly.";
      case 500:
      case 502:
      case 504:
        return `Internal server error (HTTP ${status}). Please try again or check server logs.`;
      default:
        return status >= 500
          ? `Internal server error (HTTP ${status}). Please try again.`
          : "Something went wrong. Please try again shortly.";
    }
  }

  async request(endpoint, options = {}, retries = 1) {
    options.signal?.throwIfAborted();
    const url = `${this.baseURL}${endpoint}`;
    const sessionToken = localStorage.getItem("medilocker_token");
    
    // Auto-attach JWT if not provided
    const headers = {
      ...this.getAuthHeaders(),
      ...stagingHeaders(endpoint),
      ...options.headers,
    };

    // Auto-set Content-Type for JSON (unless it's FormData)
    if (options.body && !(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
    }

    const config = {
      ...options,
      headers,
      signal: options.signal
        ? AbortSignal.any([options.signal, AbortSignal.timeout(45000)])
        : AbortSignal.timeout(45000),
    };
    const retryable = ["GET", "HEAD"].includes(options.method || "GET");

    try {
      const response = await fetch(url, config);
      
      // Parse JSON safely
      let data = null;
      if (response.status !== 204) {
        if (options.responseType === 'blob') {
          data = await response.blob();
        } else {
          try {
            data = await response.json();
          } catch {
            // Ignore parse errors if response is OK but not JSON
          }
        }
      }

      options.signal?.throwIfAborted();

      if (!response.ok) {
        // Log technical error to console
        console.error(`API request failed (${response.status})`);

        if (response.status === 401 && options.redirectOnUnauthorized !== false &&
            sessionToken && headers.Authorization === `Bearer ${sessionToken}` &&
            sessionToken === localStorage.getItem("medilocker_token")) {
          // Force logout on 401 Unauthorized
          const storedUser = localStorage.getItem("medilocker_user");
          let role = null;
          if (storedUser) {
            try {
              role = JSON.parse(storedUser).role;
            } catch {
              role = null;
            }
          }
          
          localStorage.removeItem("medilocker_token");
          localStorage.removeItem("medilocker_user");
          localStorage.removeItem("vritan_account_token");
          localStorage.removeItem("vritan_active_profile_id");
          window.dispatchEvent(new Event("vritan:session-expired"));

          let redirectPath = "/login";
          if (role === "admin") redirectPath = "/admin/login";
          else if (role === "doctor") redirectPath = "/login/doctor";
          else if (role === "hospital_admin") redirectPath = "/login/hospital";
          else if (role === "branch_admin" || role === "org_admin") redirectPath = "/login/hospital";
          else if (role === "pharmacist") redirectPath = "/login/pharmacy";
          else if (role === "government_authority") redirectPath = "/login/government";
          else if (role === "lab_tech") redirectPath = "/login/lab_tech";

          if (window.location.pathname !== redirectPath && !window.location.pathname.startsWith("/login")) {
            window.location.href = redirectPath;
          }
        }

        const detail = parseFastApiDetail(data);
        const errorMsg = detail || this.getFriendlyErrorMessage(response.status);
        const category = classifyApiError({ status: response.status, detail: errorMsg });
        const error = new Error(errorMsg);
        error.status = response.status;
        error.retryAfter = Number(response.headers.get("Retry-After")) || 0;
        error.data = data;
        error.category = category;
        error.categoryLabel = ERROR_CATEGORY_LABELS[category] || ERROR_CATEGORY_LABELS.unknown;
        error.isFriendly = true;
        throw error;
      }

      return data;
    } catch (error) {
      if (options.signal?.aborted || error.name === "AbortError") throw error;
      // Handle network errors
      if (!error.status) {
        const hasJwt = !!headers["Authorization"];
        const hasProfileId = !!headers["X-Patient-Profile-ID"];
        
        console.error("[PATIENT_AUTH_AUDIT] API Client request encountered a network error / Failed to fetch:", {
          jwt_attached: hasJwt,
          profile_id_attached: hasProfileId,
          timestamp: new Date().toISOString()
        });

        if (retryable && retries > 0 && this.shouldRetry(error)) {
          await new Promise(resolve => setTimeout(resolve, 1000)); // 1s delay before retry
          return this.request(endpoint, options, retries - 1);
        }
        const isTimeout = error.name === "TimeoutError";
        const category = classifyApiError({ isTimeout, isNetwork: !isTimeout });
        const networkError = new Error(isTimeout
          ? "The server took too long to respond. Please verify it is running and try again."
          : "Unable to reach the server (network error or CORS blocked). Please check the connection and try again.");
        networkError.originalMessage = error.message;
        networkError.isNetworkError = true;
        networkError.category = category;
        networkError.categoryLabel = ERROR_CATEGORY_LABELS[category] || ERROR_CATEGORY_LABELS.network;
        networkError.isFriendly = true;
        throw networkError;
      }

      if (retryable && retries > 0 && this.shouldRetry(error)) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        return this.request(endpoint, options, retries - 1);
      }
      throw error;
    }
  }

  shouldRetry(error) {
    // Retry on network errors or 5xx server errors
    if (!error.status) return true; // Network error
    if (error.status >= 500 && error.status < 600) return true;
    return false;
  }

  get(endpoint, options = {}) {
    return this.request(endpoint, { ...options, method: "GET" });
  }

  post(endpoint, body, options = {}) {
    return this.request(endpoint, {
      ...options,
      method: "POST",
      body: body instanceof FormData ? body : JSON.stringify(body)
    });
  }

  put(endpoint, body, options = {}) {
    return this.request(endpoint, {
      ...options,
      method: "PUT",
      body: body instanceof FormData ? body : JSON.stringify(body)
    });
  }

  patch(endpoint, body, options = {}) {
    return this.request(endpoint, {
      ...options,
      method: "PATCH",
      body: body instanceof FormData ? body : JSON.stringify(body)
    });
  }

  delete(endpoint, options = {}) {
    return this.request(endpoint, { ...options, method: "DELETE" });
  }

  downloadFile(endpoint, options = {}) {
    return this.request(endpoint, { ...options, method: "GET", responseType: "blob" });
  }
}

export const apiClient = new ApiClient(API_BASE);
