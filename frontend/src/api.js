const origin = import.meta.env.VITE_API_URL || import.meta.env.VITE_API_BASE;
export const API_BASE = (origin || "http://127.0.0.1:8000").replace(/\/$/, "");
export const VOICE_WS_URL = (import.meta.env.VITE_WS_URL || API_BASE.replace(/^http/, "ws")).replace(/\/$/, "") + "/voice/ws";
export const IS_STAGING = import.meta.env.MODE === "staging";

const enrollmentPaths = new Set(["/register", "/register/doctor", "/register-doctor", "/register-hospital",
  "/register-pharmacy", "/register-gov-authority", "/register-lab", "/application-status",
  "/application-status/request-otp", "/account/google", "/account/branch-invitation"]);

export function stagingHeaders(endpoint) {
  if (!IS_STAGING || !enrollmentPaths.has(endpoint.split("?", 1)[0])) return {};
  const code = sessionStorage.getItem("vritan_staging_code");
  return code ? { "X-Staging-Code": code } : {};
}

/** Readable message from FastAPI `HTTPException`, validation errors, or standardized error payloads */
export function parseFastApiDetail(payload) {
  if (!payload || typeof payload !== "object") {
    return "";
  }
  const { detail, message, error } = payload;
  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }
  if (Array.isArray(detail) && detail.length) {
    const msgs = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (!item || typeof item !== "object") return "";
        const msg = typeof item.msg === "string" ? item.msg : "";
        const loc = Array.isArray(item.loc)
          ? item.loc.filter((part) => part !== "body").join(".")
          : "";
        return loc && msg ? `${loc}: ${msg}` : msg;
      })
      .filter(Boolean);
    if (msgs.length) return msgs.join(" • ");
  }
  if (typeof message === "string" && message.trim()) {
    return message.trim();
  }
  if (typeof error?.message === "string" && error.message.trim()) {
    return error.message.trim();
  }
  return "";
}
