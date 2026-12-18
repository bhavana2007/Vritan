import { initializeApp } from "@firebase/app";
import {
  browserPopupRedirectResolver,
  GoogleAuthProvider,
  inMemoryPersistence,
  initializeAuth,
  signInWithPopup,
  signOut,
} from "@firebase/auth";

const config = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
  appId: import.meta.env.VITE_FIREBASE_APP_ID,
};

let auth;
let stakeholderAuth;

export function patientFirebaseAuth(projectId) {
  if (!Object.values(config).every(Boolean) || config.projectId !== projectId) {
    throw new Error("Phone sign-in is unavailable because the web and server Firebase projects do not match.");
  }
  auth ??= initializeAuth(initializeApp(config, "vritan-patient"), { persistence: inMemoryPersistence });
  return auth;
}

export async function signInStakeholderWithGoogle(projectId) {
  if (!Object.values(config).every(Boolean) || (projectId && config.projectId !== projectId)) {
    throw new Error("Google sign-in is unavailable because Firebase web and server configuration do not match.");
  }
  stakeholderAuth ??= initializeAuth(initializeApp(config, "vritan-stakeholder"), {
    persistence: inMemoryPersistence,
    popupRedirectResolver: browserPopupRedirectResolver,
  });
  const provider = new GoogleAuthProvider();
  provider.addScope("email");
  provider.addScope("profile");
  provider.setCustomParameters({ prompt: "select_account" });

  const credential = await signInWithPopup(stakeholderAuth, provider, browserPopupRedirectResolver);
  const idToken = await credential.user.getIdToken();
  try {
    await signOut(stakeholderAuth);
  } catch {
    // Non-fatal: in-memory persistence leaves no browser storage token.
  }
  return idToken;
}
