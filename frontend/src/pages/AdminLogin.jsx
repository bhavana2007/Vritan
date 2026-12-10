import PasswordInput from "../components/PasswordInput";
import { Navigate, useLocation } from "react-router-dom";
import { useState } from "react";

import { homeRouteForRole } from "../homeRoute";
import { signInStakeholderWithGoogle } from "../firebase";
import { useAuth } from "../hooks/useAuth";
import { stakeholderGoogleService } from "../services/authService";

function isValidEmail(value) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
}

function AdminLogin() {
  const { bootstrapped, isAuthenticated, loginAdmin, loginAdminWithGoogle, user } = useAuth();
  const location = useLocation();
  const [errorMessage, setErrorMessage] = useState("");
  const [loading, setLoading] = useState(false);
  const [postLoginTarget, setPostLoginTarget] = useState(null);

  if (!bootstrapped) {
    return (
      <div className="med-auth-page">
        <p className="med-muted">Loading...</p>
      </div>
    );
  }

  if (postLoginTarget) {
    return <Navigate to={postLoginTarget} replace />;
  }

  if (isAuthenticated && user) {
    return <Navigate to={homeRouteForRole(user.role)} replace />;
  }

  async function handleSubmit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const password = String(fields.get("password") || "");
    let cleanIdentifier = String(fields.get("identifier") || "").trim().toLowerCase();
    
    // Strip markdown if accidentally pasted (e.g., [email](mailto:email))
    const mdMatch = cleanIdentifier.match(/\[(.*?)\]\(.*?\)/);
    if (mdMatch) {
      cleanIdentifier = mdMatch[1];
    }
    const normalizedIdentifier = cleanIdentifier.replace("mailto:", "");

    if (!normalizedIdentifier || !isValidEmail(normalizedIdentifier)) {
      setErrorMessage("Enter a valid admin email.");
      return;
    }
    if (!password) {
      setErrorMessage("Enter your admin password.");
      return;
    }

    setErrorMessage("");
    setLoading(true);

    try {
      const loggedInUser = await loginAdmin(normalizedIdentifier, password);
      if (!loggedInUser || loggedInUser.role !== "admin") {
        throw new Error("Admin access required.");
      }
      const from = location.state?.from;
      const target = from && from.startsWith("/admin") ? from : "/admin";
      setPostLoginTarget(target);
    } catch (error) {
      setErrorMessage(
        error instanceof Error
          ? error.message
          : "Invalid admin credentials.",
      );
    } finally {
      setLoading(false);
    }
  }

  async function handleGoogleAdminLogin() {
    setErrorMessage("");
    setLoading(true);
    try {
      const availability = await stakeholderGoogleService.availability();
      if (!availability?.enabled) {
        throw new Error("Google sign-in is unavailable in this mode. Sign in with your Admin email and password.");
      }
      const idToken = await signInStakeholderWithGoogle(availability.project_id);
      const loggedInUser = await loginAdminWithGoogle(idToken);
      if (!loggedInUser || loggedInUser.role !== "admin") {
        throw new Error("Admin access required.");
      }
      const from = location.state?.from;
      const target = from && from.startsWith("/admin") ? from : "/admin";
      setPostLoginTarget(target);
    } catch (error) {
      if (error?.code === "auth/popup-closed-by-user") {
        setErrorMessage("Google sign-in popup was closed before completion.");
      } else {
        setErrorMessage(
          error instanceof Error ? error.message : "Google administrator sign-in failed.",
        );
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="med-auth-page">
      <div className="w-full max-w-md med-card p-5 sm:p-8">
        <div className="mb-6 text-center">
          <div className="flex flex-col items-center justify-center">
            <img
              src="/image(236).png"
              alt="Vritan"
              className="w-full max-w-[280px] sm:max-w-[350px] h-auto object-contain"
            />
          </div>
          <h1 className="mt-4 med-title text-xl font-semibold">Admin Control Center</h1>
          <p className="mt-2 text-sm med-muted">
            Secure administrator access for doctor verification and platform oversight.
          </p>
        </div>

        <form method="post" className="space-y-4" onSubmit={handleSubmit}>
          <label className="sr-only" htmlFor="admin-identifier">Admin email</label>
          <input id="admin-identifier" name="identifier" required
            type="email"
            autoComplete="username"
            placeholder="Admin email"
            disabled={loading}
            className="med-input"
          />

          <label className="sr-only" htmlFor="admin-password">Password</label>
          <PasswordInput id="admin-password" required
            autoComplete="current-password"
            placeholder="Password"
            disabled={loading}
            className="med-input"
          />

          <button type="submit" disabled={loading} className="med-button w-full">
            {loading ? "Signing in..." : "Login"}
          </button>
        </form>

        <div className="my-4 relative flex items-center">
          <div className="flex-grow border-t border-slate-200" />
          <span className="flex-shrink mx-3 text-xs font-semibold uppercase text-slate-400">or</span>
          <div className="flex-grow border-t border-slate-200" />
        </div>

        <button
          type="button"
          onClick={handleGoogleAdminLogin}
          disabled={loading}
          className="w-full py-2.5 px-4 border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 font-semibold text-sm rounded-xl transition-colors flex items-center justify-center gap-2 disabled:opacity-50"
        >
          <svg className="w-4 h-4" viewBox="0 0 24 24" aria-hidden="true">
            <path fill="#4285F4" d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z" />
            <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z" />
            <path fill="#FBBC05" d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z" />
            <path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z" />
          </svg>
          Sign in with Google
        </button>

        {errorMessage ? (
          <p className="mt-4 med-alert med-alert-danger text-center">
            {errorMessage}
          </p>
        ) : null}
      </div>
    </div>
  );
}

export default AdminLogin;
