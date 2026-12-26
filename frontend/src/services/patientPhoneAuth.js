import { RecaptchaVerifier, signInWithPhoneNumber, signOut } from "@firebase/auth";
import { apiClient } from "../api/client";
import { patientFirebaseAuth } from "../firebase";

let registration;

export function rememberPatientRegistration(mobile, token) {
  registration = token ? { mobile, token } : undefined;
}

export function pendingPatientRegistration(mobile) {
  return registration?.mobile === mobile ? registration.token : "";
}

export async function requestPatientCode(mobile, container) {
  const phone = mobile.length === 10 ? `+91${mobile}` : `+${mobile}`;
  const publicRequest = { headers: { Authorization: "" }, redirectOnUnauthorized: false };
  const { mode, project_id: projectId } = await apiClient.post("/auth/patient/availability", { phone }, publicRequest);
  if (mode === "offline") {
    return { notice: "Offline test mode. Enter the configured test code. No SMS was sent.", confirm: async (code) => {
      const { verification_token: token } = await apiClient.post("/auth/patient/offline", { phone, code }, publicRequest);
      return token;
    } };
  }

  const auth = patientFirebaseAuth(projectId);
  const fictional = mode === "firebase-test" && import.meta.env.MODE === "patient-test" && window.location.hostname === "127.0.0.1";
  if (mode === "firebase-test" && !fictional) throw new Error("Open Firebase test sign-in from the isolated loopback launcher.");
  if (fictional) {
    auth.settings.appVerificationDisabledForTesting = true;
  }
  const verifier = new RecaptchaVerifier(auth, container, { size: "invisible" });
  try {
    const confirmation = await signInWithPhoneNumber(auth, phone, verifier);
    const notice = fictional ? "Firebase test mode. Enter the code configured in Firebase. No SMS was sent."
      : "Verification code requested. Check your phone.";
    return { notice, confirm: async (code) => {
      const { user } = await confirmation.confirm(code);
      try {
        return await user.getIdToken();
      } finally {
        await signOut(auth);
      }
    } };
  } finally {
    verifier.clear();
  }
}

export function phoneAuthError(error, fallback) {
  if (typeof error?.data?.detail === "string") return error.data.detail;
  if (error?.code === "auth/operation-not-allowed" && /\bbilling\b/i.test(error.message || "")) {
    return "Firebase blocked phone verification because this project has no billing account.";
  }
  const messages = {
    "auth/invalid-verification-code": "The verification code is incorrect.",
    "auth/code-expired": "The verification code expired. Request a new code.",
    "auth/session-expired": "The phone verification session expired. Request a new code.",
    "auth/too-many-requests": "Too many verification attempts. Wait before trying again.",
    "auth/network-request-failed": "The verification provider could not be reached. Try again.",
    "auth/operation-not-allowed": "Firebase rejected the code request. Check Phone sign-in and the test fixture in the Firebase project.",
    "auth/quota-exceeded": "This Firebase project has reached its phone verification quota.",
    "auth/unauthorized-domain": "This browser hostname is missing from Firebase Authentication's authorized domains.",
    "auth/app-not-authorized": "Firebase rejected this web app. Check its web configuration and API key restrictions.",
    "auth/invalid-app-credential": "Firebase reCAPTCHA/app verification failed. Refresh the page and try again, or check API key and authorized domain settings.",
    "auth/captcha-check-failed": "reCAPTCHA verification failed or expired. Please try again.",
    "auth/missing-app-credential": "reCAPTCHA verification token was missing. Please try again.",
    "auth/invalid-phone-number": "Enter a valid phone number in international format.",
    "auth/internal-error": "Firebase Authentication encountered an internal error. Check Phone sign-in and test number configuration.",
  };
  if (error?.code) {
    if (messages[error.code]) return messages[error.code];
    if (/^auth\/[a-z-]+$/.test(error.code)) {
      return `${fallback} (${error.code})`;
    }
    return fallback;
  }
  return error?.message || fallback;
}
