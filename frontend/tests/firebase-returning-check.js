import { API_BASE } from "../src/api";
import { requestPatientCode } from "../src/services/patientPhoneAuth";

const requestForm = document.querySelector("#request-fixture");
const verifyForm = document.querySelector("#verify-fixture");
const phoneInput = document.querySelector("#phone");
const codeInput = document.querySelector("#code");
const result = document.querySelector("#result");
const invalidCheck = document.querySelector("#invalid-check");
let pending;

function post(path, body) {
  return fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
}

requestForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  const api = new URL(API_BASE);
  if (import.meta.env.MODE !== "patient-test" || location.hostname !== "127.0.0.1"
      || api.hostname !== "127.0.0.1" || api.protocol !== "http:" || api.username || api.password
      || import.meta.env.VITE_FIREBASE_PROJECT_ID !== "vritan-staging") {
    result.textContent = "Open this check using the isolated Firebase launcher.";
    return;
  }
  const phone = phoneInput.value.replace(/\D/g, "");
  if (!/^120255501\d{2}$/.test(phone)) {
    result.textContent = "Enter a reserved fictional E.164 phone number.";
    return;
  }
  const button = requestForm.querySelector("button");
  button.disabled = true;
  result.textContent = "Checking the saved fixture with Firebase…";
  try {
    const response = await post("/auth/patient/availability", { phone: `+${phone}` });
    const availability = await response.json();
    if (!response.ok || availability.mode !== "firebase-test" || availability.project_id !== "vritan-staging") {
      result.textContent = "The isolated backend did not confirm this Firebase fixture.";
      return;
    }
    pending = { phone, challenge: await requestPatientCode(phone, document.querySelector("#recaptcha")) };
    phoneInput.disabled = true;
    verifyForm.hidden = false;
    codeInput.focus();
    result.textContent = "Firebase accepted the fictional challenge. No SMS was sent.";
  } catch {
    result.textContent = "The fictional challenge could not be requested.";
  } finally {
    button.disabled = Boolean(pending);
  }
});

verifyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = verifyForm.querySelector("button");
  if (!pending || button.disabled) return;
  button.disabled = true;
  const code = codeInput.value;
  codeInput.value = "";
  try {
    const proof = await pending.challenge.confirm(code);
    const body = { mobile: pending.phone, firebase_id_token: proof };
    const login = await post("/login/patient-firebase", body);
    if (!login.ok) {
      result.textContent = `Returning-patient exchange did not succeed (HTTP ${login.status}).`;
      return;
    }
    const session = await login.json();
    const replay = await post("/login/patient-firebase", body);
    const rejection = await replay.json();
    const passed = Boolean(session.access_token) && session.user?.role === "patient"
      && replay.status === 409 && !rejection.access_token;
    result.textContent = passed
      ? "Genuine Firebase returning-patient login passed. The same proof was rejected on replay."
      : `The Firebase session or replay check failed (replay HTTP ${replay.status}).`;
    verifyForm.hidden = true;
    pending = null;
  } catch (error) {
    if (error?.code === "auth/invalid-verification-code") {
      invalidCheck.textContent = "Firebase rejected the incorrect verification code.";
    } else {
      result.textContent = "Verification could not be completed. Reload to request another challenge.";
    }
  } finally {
    button.disabled = false;
  }
});
