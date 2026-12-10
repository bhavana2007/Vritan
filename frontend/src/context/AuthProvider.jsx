import { useCallback, useEffect, useMemo, useState } from "react";

import {
  adminAuthService,
  doctorAuthService,
  patientAuthService,
  labAuthService,
  stakeholderGoogleService,
} from "../services/authService";
import { AuthContext } from "./authContext";
import { accountApi } from "../services/accountService";

const STORAGE_TOKEN = "medilocker_token";
const STORAGE_USER = "medilocker_user";

function readStoredSession() {
  try {
    const storedToken = localStorage.getItem(STORAGE_TOKEN);
    const storedUser = localStorage.getItem(STORAGE_USER);
    if (storedToken && storedUser) {
      const parsedUser = JSON.parse(storedUser);
      return {
        token: storedToken,
        user: parsedUser,
      };
    }
  } catch {
    localStorage.removeItem(STORAGE_TOKEN);
    localStorage.removeItem(STORAGE_USER);
  }
  return { token: null, user: null };
}

export function AuthProvider({ children }) {
  const [state, setState] = useState(() => {
    const { token, user } = readStoredSession();
    return {
      bootstrapped: true,
      token,
      user,
      isAuthenticated: Boolean(token && user),
      profiles: user?.profiles || [],
      activeProfileId: localStorage.getItem("vritan_active_profile_id") || (user?.profiles?.[0]?.id || null)
    };
  });

  const logout = useCallback(() => {
    if (localStorage.getItem("vritan_account_token")) {
      void accountApi.post("/logout", {}).catch(() => {});
    }
    if (typeof window !== "undefined" && window.speechSynthesis) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // The browser may have already stopped speech during navigation.
      }
    }
    localStorage.removeItem(STORAGE_TOKEN);
    localStorage.removeItem(STORAGE_USER);
    localStorage.removeItem("vritan_account_token");
    localStorage.removeItem("vritan_active_profile_id");
    setState({ bootstrapped: true, token: null, user: null, isAuthenticated: false, profiles: [], activeProfileId: null });
  }, []);

  useEffect(() => {
    window.addEventListener("vritan:session-expired", logout);
    return () => window.removeEventListener("vritan:session-expired", logout);
  }, [logout]);

  const updateUser = useCallback((expectedToken, changes) => {
    const { token, user } = readStoredSession();
    if (!token || token !== expectedToken) return;
    const nextUser = { ...user, ...changes };
    localStorage.setItem(STORAGE_USER, JSON.stringify(nextUser));
    setState((previous) => previous.token === token ? { ...previous, user: nextUser } : previous);
  }, []);

  const switchProfile = useCallback((profileId) => {
    localStorage.setItem("vritan_active_profile_id", profileId);
    setState((prevState) => ({
      ...prevState,
      activeProfileId: String(profileId)
    }));
  }, []);

  const saveSession = useCallback((data) => {
    if (!data?.access_token || !data?.user) throw new Error("The server did not return a sign-in session.");
    localStorage.setItem(STORAGE_TOKEN, data.access_token);
    localStorage.setItem(STORAGE_USER, JSON.stringify(data.user));
    if (data.account_token) localStorage.setItem("vritan_account_token", data.account_token);
    else localStorage.removeItem("vritan_account_token");
    const defaultProfileId = data.user?.profiles?.[0]?.id || null;
    if (defaultProfileId) {
      localStorage.setItem("vritan_active_profile_id", defaultProfileId);
    } else {
      localStorage.removeItem("vritan_active_profile_id");
    }
    setState((prevState) => ({
      ...prevState,
      token: data.access_token,
      user: data.user,
      profiles: data.user?.profiles || [],
      activeProfileId: defaultProfileId ? String(defaultProfileId) : null,
      isAuthenticated: Boolean(data.access_token && data.user),
    }));
    return data.user;
  }, []);

  const login = useCallback(async (identifier, password) => {
    const data = await doctorAuthService.loginWithPassword(identifier, password);
    return saveSession(data);
  }, [saveSession]);

  const loginPatientWithOtp = useCallback(async (mobile, verificationToken) => {
    const data = await patientAuthService.loginWithOtp(mobile, verificationToken);
    return saveSession(data);
  }, [saveSession]);

  const registerPatient = useCallback(async (payload) => {
    return saveSession(await patientAuthService.register(payload));
  }, [saveSession]);

  const loginLab = useCallback(async (email, password) => {
    const data = await labAuthService.login(email, password);
    return saveSession(data);
  }, [saveSession]);

  const loginAdmin = useCallback(async (email, password) => {
    const data = await adminAuthService.login(email, password);
    return saveSession(data);
  }, [saveSession]);

  const loginWithGoogle = useCallback(async (firebaseIdToken, expectedRole) => {
    const data = await stakeholderGoogleService.login(firebaseIdToken, expectedRole);
    return saveSession(data);
  }, [saveSession]);

  const loginAdminWithGoogle = useCallback(async (firebaseIdToken) => {
    const data = await adminAuthService.loginWithGoogle(firebaseIdToken);
    return saveSession(data);
  }, [saveSession]);

  const activeProfile = useMemo(() => {
    if (!state.user || !state.profiles.length) return null;
    return state.profiles.find((p) => String(p.id) === String(state.activeProfileId)) || state.profiles[0];
  }, [state.user, state.profiles, state.activeProfileId]);

  const value = useMemo(
    () => ({
      ...state,
      activeProfile,
      login,
      loginAdmin,
      loginWithGoogle,
      loginAdminWithGoogle,
      loginPatientWithOtp,
      registerPatient,
      loginLab,
      logout,
      switchProfile,
      updateUser,
      saveSession,
    }),
    [state, activeProfile, login, loginAdmin, loginWithGoogle, loginAdminWithGoogle, loginPatientWithOtp, registerPatient, loginLab, logout, switchProfile, updateUser, saveSession],
  );

  return (
    <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
  );
}
