import VerificationEmailCorrection from "../components/VerificationEmailCorrection";
import PasswordInput from "../components/PasswordInput";
import { Link, Navigate, useLocation, useParams, useSearchParams, useNavigate } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { phoneAuthError, rememberPatientRegistration, requestPatientCode } from "../services/patientPhoneAuth";

import { homeRouteForRole } from "../homeRoute";
import { apiClient, formatApiError } from "../api/client";
import { signInStakeholderWithGoogle } from "../firebase";
import { useAuth } from "../hooks/useAuth";
import { doctorAuthService, stakeholderGoogleService } from "../services/authService";

function normalizeRoleMode(raw) {
  const value = String(raw || "").trim().toLowerCase();
  if (value === "branch-admin") return "branch_admin";
  if (value === "lab") return "lab_tech";
  return value || "patient";
}

function normalizeMobileDigits(value) {
  return String(value || "").replace(/\D/g, "");
}

function BrandHeader() {
  return (
    <div className="mb-4 text-center animate-fade-in">
      <div className="flex flex-col items-center justify-center">
        <img
          src="/image(236).png"
          alt="Vritan Ecosystem"
          className="w-full max-w-[280px] sm:max-w-[320px] h-auto object-contain"
        />
        <p className="text-xs font-semibold text-slate-500 mt-1">Enterprise Healthcare Platform</p>
      </div>
    </div>
  );
}

function ForgotPasswordPanel({ initialEmail = "", mode = "doctor" }) {
  const [step, setStep] = useState("email");
  const [resetEmail, setResetEmail] = useState(initialEmail);
  const [resetOtp, setResetOtp] = useState("");
  const [message, setMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [loading, setLoading] = useState(false);

  const isDoctor = mode === "doctor";

  const handleSendResetOtp = async (e) => {
    e.preventDefault();
    const email = String(new FormData(e.currentTarget).get("email") || "").trim().toLowerCase();
    if (!email) {
      setErrorMessage("Enter your registered official email.");
      return;
    }

    setLoading(true);
    setMessage("");
    setErrorMessage("");

    try {
      if (isDoctor) {
        await doctorAuthService.sendResetOtp(email);
      } else {
        await apiClient.post("/auth/password-reset/send-otp", { email });
      }
      setResetEmail(email);
      setResetOtp("");
      setStep("otp");
      setMessage("Reset OTP sent to your registered email.");
    } catch (err) {
      setErrorMessage(err?.data?.detail || err?.message || "Could not send OTP.");
    } finally {
      setLoading(false);
    }
  };

  const handleVerifyResetOtp = async (e) => {
    e.preventDefault();
    const otpDigits = normalizeMobileDigits(new FormData(e.currentTarget).get("otp"));
    if (otpDigits.length !== 6) {
      setErrorMessage("Enter the 6-digit OTP.");
      return;
    }

    setLoading(true);
    setErrorMessage("");

    try {
      if (isDoctor) {
        await doctorAuthService.verifyResetOtp(resetEmail, otpDigits);
      } else {
        await apiClient.post("/auth/password-reset/verify-otp", { email: resetEmail, otp: otpDigits });
      }
      setResetOtp(otpDigits);
      setStep("password");
      setMessage("OTP verified. Enter your new password.");
    } catch (err) {
      setErrorMessage(err?.data?.detail || err?.message || "Invalid OTP.");
    } finally {
      setLoading(false);
    }
  };

  const handleResetPassword = async (e) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    const newPassword = fields.get("newPassword");
    const confirmPassword = fields.get("confirmPassword");
    if (newPassword !== confirmPassword) {
      setErrorMessage("Passwords do not match.");
      return;
    }

    setLoading(true);
    setErrorMessage("");

    try {
      if (isDoctor) {
        await doctorAuthService.resetPassword(resetEmail, resetOtp, newPassword);
      } else {
        await apiClient.post("/auth/password-reset/confirm", {
          email: resetEmail,
          otp: resetOtp,
          new_password: newPassword,
        });
      }
      setMessage("");
      setStep("success");
    } catch (err) {
      setErrorMessage(err?.data?.detail || err?.message || "Could not reset password.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="mt-5 med-card-compact p-4 bg-slate-50 border border-slate-200 rounded-xl">
      <h2 className="text-center text-sm font-bold text-slate-800">
        Reset Account Password
      </h2>

      {step === "email" && (
        <form method="post" className="mt-4 space-y-3" onSubmit={handleSendResetOtp}>
          <label className="sr-only" htmlFor="reset-email">Registered official email</label>
          <input id="reset-email" name="email" autoComplete="email" required
            type="email"
            placeholder="Registered official email"
            value={resetEmail}
            onChange={(e) => setResetEmail(e.target.value)}
            disabled={loading}
            className="med-input w-full text-xs"
          />
          <button type="submit" disabled={loading} className="med-button w-full text-xs">
            {loading ? "Sending..." : "Send Reset OTP"}
          </button>
        </form>
      )}

      {step === "otp" && (
        <form method="post" className="mt-4 space-y-3" onSubmit={handleVerifyResetOtp}>
          <label className="sr-only" htmlFor="reset-code">6-digit verification code</label>
          <input id="reset-code" name="otp" autoComplete="one-time-code" required pattern="[0-9]{6}"
            type="text"
            inputMode="numeric"
            maxLength={6}
            placeholder="Enter 6-digit OTP"
            value={resetOtp}
            onChange={(e) => setResetOtp(normalizeMobileDigits(e.target.value))}
            disabled={loading}
            className="med-input w-full text-xs"
          />
          <button type="submit" disabled={loading} className="med-button w-full text-xs">
            {loading ? "Verifying..." : "Verify OTP"}
          </button>
        </form>
      )}

      {step === "password" && (
        <form method="post" className="mt-4 space-y-3" onSubmit={handleResetPassword}>
          <label className="sr-only" htmlFor="reset-username">Account email</label>
          <input id="reset-username" className="sr-only" tabIndex={-1} name="username" autoComplete="username" value={resetEmail} readOnly />
          <label htmlFor="reset-password" className="block text-xs font-bold">New password</label>
          <PasswordInput id="reset-password" name="newPassword" autoComplete="new-password" required minLength={8} maxLength={128}
            placeholder="New password"
            disabled={loading}
            className="med-input w-full text-xs"
          />
          <label htmlFor="reset-confirm-password" className="block text-xs font-bold">Confirm new password</label>
          <PasswordInput id="reset-confirm-password" name="confirmPassword" autoComplete="new-password" required minLength={8} maxLength={128}
            placeholder="Confirm new password"
            disabled={loading}
            className="med-input w-full text-xs"
          />
          <button type="submit" disabled={loading} className="med-button w-full text-xs">
            {loading ? "Updating..." : "Reset Password"}
          </button>
        </form>
      )}

      {step === "success" && (
        <div className="mt-4 med-alert med-alert-success text-center text-xs">
          Password updated successfully. You can sign in now.
        </div>
      )}

      {message && <p className="mt-3 text-xs text-emerald-700 text-center font-medium">{message}</p>}
      {errorMessage && <p className="mt-3 text-xs text-red-600 text-center font-medium">{errorMessage}</p>}
    </div>
  );
}


function mapPortalRoleToApiRole(mode) {
  return ({
    doctor: "doctor",
    hospital: "hospital_admin",
    hospital_admin: "hospital_admin",
    branch_admin: "branch_admin",
    pharmacy: "pharmacist",
    pharmacist: "pharmacist",
    lab_tech: "lab_tech",
    government: "government_authority",
    government_authority: "government_authority",
  })[mode] || "";
}

function PendingEmailOtpPanel({ initialEmail = "", initialRole = "", onVerified, onEmailCorrected }) {
  const [email, setEmail] = useState(initialEmail);
  const [selectedRole, setSelectedRole] = useState(() => mapPortalRoleToApiRole(initialRole));
  const [otp, setOtp] = useState("");
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [cooldown, setCooldown] = useState(0);
  const [info, setInfo] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (initialEmail && initialEmail.includes("@")) {
      setEmail(initialEmail.trim().toLowerCase());
    }
  }, [initialEmail]);

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const handleVerify = async (e) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    const cleanEmail = String(fields.get("email") || "").trim().toLowerCase();
    const code = String(fields.get("otp") || "").trim();
    if (!cleanEmail || code.length !== 6) {
      setError("Enter your registered email and 6-digit OTP.");
      return;
    }
    setLoading(true);
    setError("");
    setInfo("");
    try {
      const res = await apiClient.post("/verify-email-otp", {
        email: cleanEmail,
        otp: code,
        ...(selectedRole ? { role: selectedRole } : {}),
      });
      setInfo(res?.message || "Email verified! Your registration has moved to administrator review.");
      onVerified?.();
    } catch (err) {
      setError(err?.data?.detail || err?.message || "Invalid or expired OTP.");
    } finally {
      setLoading(false);
    }
  };

  const handleResend = async (event) => {
    const cleanEmail = String(new FormData(event.currentTarget.form).get("email") || "").trim().toLowerCase();
    if (!cleanEmail || cooldown > 0) {
      if (!cleanEmail) setError("Enter your registered email to resend OTP.");
      return;
    }
    setResending(true);
    setError("");
    setInfo("");
    try {
      const res = await apiClient.post("/resend-email-otp", {
        email: cleanEmail,
        ...(selectedRole ? { role: selectedRole } : {}),
      });
      if (res?.email_sent !== true) {
        if (res?.retry_after) setCooldown(res.retry_after);
        setError(res?.email_error || res?.message || "Verification email could not be delivered.");
        return;
      }
      setInfo(res?.message || "A new verification code was sent to your email.");
      setCooldown(60);
    } catch (err) {
      if (err.retryAfter) setCooldown(err.retryAfter);
      setError(err?.data?.detail || err?.message || "Failed to resend verification email.");
    } finally {
      setResending(false);
    }
  };

  return (
    <div className="p-4 bg-amber-50 border border-amber-200 rounded-xl space-y-3 text-left">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-xs font-extrabold text-amber-900 uppercase tracking-wider">
          Resume Pending Email Verification
        </h3>
        <Link to="/account" className="text-[11px] font-bold text-emerald-800 underline">
          Account &amp; Multi-Role
        </Link>
      </div>
      <p className="text-xs text-amber-800 leading-relaxed">
        Complete your email verification using the 6-digit OTP or request a fresh code without re-registering.
      </p>
      <form method="post" id="pending-email-form" onSubmit={handleVerify} className="space-y-2.5">
        <label className="sr-only" htmlFor="pending-email">Registered official email</label>
        <input id="pending-email" name="email" autoComplete="email" required
          type="email"
          placeholder="Registered official email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="w-full px-3 py-2 rounded-lg border border-amber-300 bg-white text-xs font-semibold"
        />
        <label className="sr-only" htmlFor="pending-email-role">Application role</label>
        <select id="pending-email-role" name="role" value={selectedRole} onChange={(e) => setSelectedRole(e.target.value)}
          className="w-full px-3 py-2 rounded-lg border border-amber-300 bg-white text-xs font-semibold">
          <option value="">Application role (auto-detect if single)</option>
          <option value="doctor">Doctor</option>
          <option value="government_authority">Government Authority</option>
          <option value="hospital_admin">Hospital Admin</option>
          <option value="pharmacist">Pharmacy</option>
          <option value="lab_tech">Laboratory Technician</option>
        </select>
        <div className="flex gap-2">
          <label className="sr-only" htmlFor="pending-email-code">6-digit verification code</label>
          <input id="pending-email-code" name="otp" autoComplete="one-time-code" required pattern="[0-9]{6}"
            type="text"
            inputMode="numeric"
            maxLength={6}
            placeholder="6-digit OTP"
            value={otp}
            onChange={(e) => setOtp(normalizeMobileDigits(e.target.value))}
            className="flex-1 px-3 py-2 rounded-lg border border-amber-300 bg-white text-xs font-bold tracking-widest text-center"
          />
          <button
            type="submit"
            disabled={loading}
            className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold disabled:opacity-50"
          >
            {loading ? "Verifying..." : "Verify OTP"}
          </button>
        </div>
      </form>
      <div className="flex items-center justify-between text-xs">
        <button
          type="button"
          onClick={handleResend}
          form="pending-email-form"
          disabled={resending || cooldown > 0}
          className="font-bold text-amber-900 hover:underline disabled:opacity-50"
        >
          {cooldown > 0 ? `Resend OTP in ${cooldown}s` : resending ? "Sending..." : "Resend Verification OTP"}
        </button>
      </div>
      <VerificationEmailCorrection email={email} role={selectedRole || undefined} disabled={loading || resending} onCorrected={(result) => {
        const accepted = result.email_sent === true;
        setEmail(result.email);
        setOtp("");
        setCooldown(accepted ? 60 : result.retry_after || 0);
        setInfo(accepted ? "A verification code was sent to the corrected address." : "");
        setError(accepted ? "" : (result.email_error || "Email updated, but the verification code could not be delivered."));
        onEmailCorrected?.(result);
      }} />
      {info && <p className="text-xs font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 rounded-lg p-2">{info}</p>}
      {error && <p className="text-xs font-semibold text-red-700 bg-red-50 border border-red-200 rounded-lg p-2">{error}</p>}
    </div>
  );
}

function Login() {
  const params = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const location = useLocation();

  const {
    login,
    loginWithGoogle,
    loginPatientWithOtp,
    loginLab,
    isAuthenticated,
    user,
    bootstrapped,
  } = useAuth();

  const initialMode = normalizeRoleMode(params.role || searchParams.get("role") || "patient");
  
  const [mode, setMode] = useState(initialMode);
  
  const [mobile, setMobile] = useState("");
  const [otp, setOtp] = useState("");
  const [otpSent, setOtpSent] = useState(false);
  const [identifier, setIdentifier] = useState(""); 
  const [message, setMessage] = useState("");
  const [errorMessage, setErrorMessage] = useState("");
  const [errorTitle, setErrorTitle] = useState("Authentication Error");
  const [loading, setLoading] = useState(false);
  const [sendingOtp, setSendingOtp] = useState(false);
  const [postLoginTarget, setPostLoginTarget] = useState(null);
  const [showForgotPassword, setShowForgotPassword] = useState(false);
  const [showPendingEmailOtp, setShowPendingEmailOtp] = useState(false);
  const [confirmationResult, setConfirmationResult] = useState(null);
  const [countdown, setCountdown] = useState(0);

  // Account-not-found: only set when backend returns 404 (no account exists)
  const [accountNonExistent, setAccountNonExistent] = useState(false);

  // Pending approval: set when backend returns 403 or ProtectedRoute redirects here
  const [pendingApproval, setPendingApproval] = useState(
    () => Boolean(location.state?.pendingApproval)
  );

  const otpInputRef = useRef(null);
  const captchaRef = useRef(null);
  const verifiedToken = useRef(null);

  useEffect(() => {
    const routeRole = params.role || searchParams.get("role");
    if (routeRole) {
      setMode(normalizeRoleMode(routeRole));
      setAccountNonExistent(false);
      setPendingApproval(false);
    }
  }, [params.role, searchParams]);

  useEffect(() => {
    let timer;
    if (countdown > 0) {
      timer = setTimeout(() => setCountdown(countdown - 1), 1000);
    }
    return () => clearTimeout(timer);
  }, [countdown]);

  if (initialMode === "admin") {
    return <Navigate to="/admin/login" replace state={location.state} />;
  }

  if (!bootstrapped) {
    return (
      <div className="min-h-screen bg-slate-100 flex items-center justify-center p-6 font-sans">
        <p className="text-slate-500 font-bold">Initializing Vritan Portal...</p>
      </div>
    );
  }

  if (postLoginTarget) {
    return <Navigate to={postLoginTarget} replace />;
  }

  if (isAuthenticated && user) {
    const home = homeRouteForRole(user.role);
    return <Navigate to={home} replace />;
  }

  const finishLogin = (loggedInUser) => {
    const from = location.state?.from;
    const home = homeRouteForRole(loggedInUser.role);
    const target = loggedInUser.role === "account" ? home : from && from !== "/" ? from : home;
    setPostLoginTarget(target);
  };

  const validateMobile = (number) => {
    const digits = normalizeMobileDigits(number);
    if (digits.length < 10 || digits.length > 15) {
      setErrorMessage("Please enter a valid mobile number with 10 to 15 digits.");
      return "";
    }
    return digits;
  };

  const handleSendOtp = async (form) => {
    const digits = validateMobile(new FormData(form).get("mobile"));
    if (!digits) return;

    setMobile(digits);
    setMessage("");
    setErrorMessage("");
    setSendingOtp(true);
    setAccountNonExistent(false);
    setConfirmationResult(null);
    setOtpSent(false);
    verifiedToken.current = null;
    rememberPatientRegistration();

    try {
      const confirmation = await requestPatientCode(digits, captchaRef.current);
      setConfirmationResult(confirmation);
      setOtp("");
      setOtpSent(true);
      setCountdown(60);
      setMessage(confirmation.notice);
      setTimeout(() => otpInputRef.current?.focus(), 100);
    } catch (err) {
      setErrorMessage(phoneAuthError(err, "Could not request a verification code."));
    } finally {
      setSendingOtp(false);
    }
  };

  const handlePatientLogin = async (e) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    if (!otpSent) return handleSendOtp(e.currentTarget);
    const digits = validateMobile(fields.get("mobile"));
    if (!digits || !confirmationResult || loading) return;
    const otpDigits = normalizeMobileDigits(fields.get("otp"));
    if (!verifiedToken.current && otpDigits.length !== 6) {
      setErrorMessage("Please enter the 6-digit verification code.");
      return;
    }

    setErrorMessage("");
    setMessage("");
    setLoading(true);

    try {
      verifiedToken.current ??= await confirmationResult.confirm(otpDigits);
      try {
        const loggedInUser = await loginPatientWithOtp(digits, verifiedToken.current);
        verifiedToken.current = null;
        finishLogin(loggedInUser);
      } catch (authErr) {
        if (authErr.needsRegistration) {
          rememberPatientRegistration(digits, verifiedToken.current);
          verifiedToken.current = null;
          navigate("/register/patient", { state: { mobile: digits } });
        } else {
          if (authErr.status === 401 || authErr.status === 409) {
            verifiedToken.current = null;
            setConfirmationResult(null);
            setOtpSent(false);
          }
          throw authErr;
        }
      }
    } catch (err) {
      setErrorMessage(phoneAuthError(err, "Phone verification could not be completed."));
    } finally {
      setLoading(false);
    }
  };

  const handleStakeholderLogin = async (e) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    const identifier = String(fields.get("identifier") || "").trim();
    const password = String(fields.get("password") || "");
    if (!identifier || !password) {
      setErrorMessage("Please enter your email or Vritan ID and password.");
      return;
    }

    setErrorMessage("");
    setErrorTitle("Authentication Error");
    setPendingApproval(false);
    setIdentifier(identifier);
    setShowPendingEmailOtp(false);
    setAccountNonExistent(false);
    setLoading(true);

    try {
      const trimmedIdentifier = identifier.trim();
      const loggedInUser = mode === "lab_tech" && trimmedIdentifier.includes("@")
        ? await loginLab(trimmedIdentifier.toLowerCase(), password)
        : await login(trimmedIdentifier, password);
      
      finishLogin(loggedInUser);
    } catch (err) {
      const formatted = formatApiError(err, "Login authentication failed.");
      setErrorTitle(formatted.title);

      if (err.status === 403) {
        const detail = formatted.message;
        if (detail.toLowerCase().includes("complete email verification")) {
          setShowPendingEmailOtp(true);
          setErrorMessage(detail);
        } else if (detail.toLowerCase().includes("under review") || detail.toLowerCase().includes("awaiting super admin")) {
          setPendingApproval(true);
        } else {
          setErrorMessage(detail || "Access to this workspace is currently restricted.");
        }
      } else if (err.status === 404) {
        // Account truly doesn't exist — offer registration link.
        setAccountNonExistent(true);
        setErrorMessage(`No account found. Click below to register as a new ${mode.charAt(0).toUpperCase() + mode.slice(1)}.`);
      } else {
        setErrorMessage(formatted.message);
      }
    } finally {
      setLoading(false);
    }
  };

  const handleGoogleSignIn = async () => {
    setErrorMessage("");
    setErrorTitle("Authentication Error");
    setMessage("");
    setPendingApproval(false);
    setAccountNonExistent(false);
    setLoading(true);
    try {
      const availability = await stakeholderGoogleService.availability();
      if (!availability?.enabled) {
        throw new Error("Google sign-in is unavailable in this authentication mode. Use Email / Vritan ID and Password.");
      }
      const idToken = await signInStakeholderWithGoogle(availability.project_id);
      const loggedInUser = await loginWithGoogle(idToken, mode);
      finishLogin(loggedInUser);
    } catch (err) {
      if (err?.code === "auth/popup-closed-by-user") {
        setErrorMessage("Google sign-in popup was closed before completion.");
      } else if (err?.code === "auth/popup-blocked") {
        setErrorMessage("Allow pop-ups for this site to continue with Google sign-in.");
      } else if (err?.code === "auth/operation-not-allowed") {
        setErrorMessage("Google sign-in provider is not enabled in Firebase Authentication.");
      } else if (err?.status === 403) {
        const detail = err?.data?.detail || err?.message || "";
        if (detail.toLowerCase().includes("under review") || detail.toLowerCase().includes("awaiting super admin")) {
          setPendingApproval(true);
        } else {
          setErrorMessage(detail || "Access to this account is currently restricted.");
        }
      } else if (err?.status === 404) {
        if (!["branch_admin"].includes(mode)) {
          setAccountNonExistent(true);
        }
        setErrorMessage(err?.data?.detail || err?.message || "No approved VRITAN account matches this Google email.");
      } else {
        setErrorMessage(err?.data?.detail || err?.message || "Google sign-in failed.");
      }
    } finally {
      setLoading(false);
    }
  };

  const patientIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z"></path></svg>;
  const doctorIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 002-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10"></path></svg>;
  const hospitalIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4"></path></svg>;
  const pharmacyIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19.428 15.428a2 2 0 00-1.022-.547l-2.387-.477a6 6 0 00-3.86.517l-.318.158a6 6 0 01-3.86.517L6.05 15.21a2 2 0 00-1.806.547M8 4h8l-1 1v5.172a2 2 0 00.586 1.414l5 5c1.26 1.26.367 3.414-1.415 3.414H4.828c-1.782 0-2.674-2.154-1.414-3.414l5-5A2 2 0 009 10.172V5L8 4z"></path></svg>;
  const govIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M8 14v3m4-3v3m4-3v3M3 21h18M3 10h18M3 7l9-4 9 4M4 10h16v11H4V10z"></path></svg>;
  const labIcon = <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" d="M19.428 15.428a2 2 0 00-1.022-.547l-2.387-.477a6 6 0 00-3.86.517l-.318.158a6 6 0 01-3.86.517L6.05 15.21a2 2 0 00-1.806.547M8 4h8l-1 1v5.172a2 2 0 00.586 1.414l5 5c1.26 1.26.367 3.414-1.415 3.414H4.828c-1.782 0-2.674-2.154-1.414-3.414l5-5A2 2 0 009 10.172V5L8 4z"></path></svg>;

  const hospitalLogin = mode === "hospital" || mode === "branch_admin";
  const stakeholderTabs = [
    { id: "patient", label: "Patient (OTP)", icon: patientIcon },
    { id: "doctor", label: "Doctor", icon: doctorIcon },
    { id: "hospital", label: "Hospital", icon: hospitalIcon },
    { id: "pharmacy", label: "Pharmacy", icon: pharmacyIcon },
    { id: "government", label: "Government", icon: govIcon },
    { id: "lab_tech", label: "Laboratory", icon: labIcon },
  ];

  const getIdentifierPlaceholder = () => {
    switch (mode) {
      case "doctor":
        return "Official Email OR Doctor Vritan ID (e.g. VR-DOC-XXXXXX)";
      case "hospital":
        return "Official Email OR Hospital Vritan ID (e.g. VR-HOSP-XXXXXX)";
      case "branch_admin":
        return "Branch Admin Email OR Vritan ID";
      case "pharmacy":
        return "Official Email OR Pharmacy Vritan ID (e.g. VR-PHAR-XXXXXX)";
      case "government":
        return "Official Email OR Government Vritan ID (e.g. VR-GOV-XXXXXX)";
      case "lab_tech":
        return "Official Email OR Tech Employee / Vritan ID";
      default:
        return "Official Email or Vritan ID";
    }
  };

  return (
    <div className="min-h-screen bg-slate-100 font-sans text-slate-800 flex flex-col justify-center items-center p-4 sm:p-6">
      <div className="w-full max-w-lg bg-white rounded-2xl shadow-md border border-slate-200 p-6 sm:p-8 space-y-6">
        <BrandHeader />

        {/* Stakeholder Selector Tabs */}
        <div>
          <label className="block text-xs font-bold text-slate-500 uppercase tracking-wider mb-2 text-left">
            Select Stakeholder Sign In Mode
          </label>
          <div className="grid grid-cols-3 sm:grid-cols-4 gap-1.5 p-1 bg-slate-100 rounded-xl border border-slate-200">
            {stakeholderTabs.map((tab) => {
              const selected = mode === tab.id || (hospitalLogin && tab.id === "hospital");
              return (
              <button
                key={tab.id}
                type="button"
                onClick={() => {
                  setMode(tab.id);
                  navigate(`/login/${tab.id}`);
                  setShowForgotPassword(false);
                  setErrorMessage("");
                  setMessage("");
                  setAccountNonExistent(false);
                  setPendingApproval(false);
                }}
                className={`group py-2 px-1 rounded-lg text-xs font-bold transition-all flex flex-col items-center gap-1.5 ${
                  selected
                    ? "bg-emerald-50 text-emerald-700 shadow-sm border border-emerald-200 font-extrabold"
                    : "text-slate-500 hover:text-slate-900 border border-transparent"
                }`}
              >
                <div className={selected ? "text-emerald-600" : "text-slate-400 group-hover:text-slate-600"}>{tab.icon}</div>
                <span className="truncate max-w-[70px] text-[10px] sm:text-[11px]">{tab.label}</span>
              </button>
              );
            })}
          </div>
        </div>

        {/* Form Container */}
        {mode === "patient" ? (
          /* Patient OTP Form */
          <form method="post" className="space-y-4 text-left" onSubmit={handlePatientLogin}>
            <div>
              <label htmlFor="login-mobile" className="block text-xs font-bold text-slate-700 mb-1">Mobile Number</label>
              <input
                id="login-mobile" name="mobile" autoComplete="tel" required
                type="tel"
                inputMode="numeric"
                placeholder="Mobile number"
                value={mobile}
                onChange={(e) => {
                  setMobile(e.target.value);
                  setOtpSent(false);
                  setConfirmationResult(null);
                  verifiedToken.current = null;
                  setOtp("");
                  setMessage("");
                  setErrorMessage("");
                }}
                disabled={loading || sendingOtp}
                className="w-full px-4 py-3 rounded-xl border border-slate-200 text-sm font-semibold focus:outline-none focus:border-emerald-500"
              />
            </div>

            <button
              type="button"
              disabled={loading || sendingOtp || (otpSent && countdown > 0)}
              onClick={(event) => handleSendOtp(event.currentTarget.form)}
              className="w-full py-3 bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs rounded-xl transition-colors shadow-sm disabled:opacity-50"
            >
              {sendingOtp ? "Requesting code..." : "Request verification code"}
            </button>

            {otpSent && (
              <div className="space-y-3 pt-2">
                <div>
                  <label htmlFor="login-sms-code" className="block text-xs font-bold text-slate-700 mb-1">6-Digit Verification Code</label>
                  <input
                    id="login-sms-code" name="otp" autoComplete="one-time-code" pattern="[0-9]{6}"
                    ref={otpInputRef}
                    type="text"
                    inputMode="numeric"
                    maxLength={6}
                    placeholder="Enter 6-digit OTP"
                    value={otp}
                    onChange={(e) => setOtp(normalizeMobileDigits(e.target.value))}
                    disabled={loading}
                    className="w-full px-4 py-3 rounded-xl border border-slate-200 text-sm font-semibold tracking-widest text-center focus:outline-none focus:border-emerald-500"
                  />
                </div>

                <div className="flex justify-between items-center text-xs">
                  {countdown > 0 ? (
                    <span className="text-slate-500">Resend OTP in {countdown}s</span>
                  ) : (
                    <button
                      type="button"
                      onClick={(event) => handleSendOtp(event.currentTarget.form)}
                      disabled={loading || sendingOtp}
                      className="text-emerald-700 font-bold hover:underline"
                    >
                      Resend OTP
                    </button>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={loading}
                  className="w-full py-3 bg-slate-900 hover:bg-slate-800 text-white font-bold text-xs rounded-xl transition-colors shadow-sm"
                >
                  {loading ? "Verifying..." : "Verify OTP & Sign In"}
                </button>
              </div>
            )}
            <div ref={captchaRef} />
          </form>
        ) : (
          /* Password + Google Sign-In Form for Doctor, Hospital, Branch Admin, Pharmacy, Government, Laboratory */
          <form method="post" className="space-y-4 text-left" onSubmit={handleStakeholderLogin}>
            <div>
              <label htmlFor="login-identifier" className="block text-xs font-bold text-slate-700 mb-1">
                {mode === "doctor" ? "Doctor Official Email or Vritan ID" :
                 mode === "hospital" ? "Hospital representative or branch administrator email or Vritan ID" :
                 mode === "branch_admin" ? "Branch Admin Email or Vritan ID" :
                 mode === "pharmacy" ? "Pharmacy Official Email or Vritan ID" :
                 mode === "government" ? "Government Official Email or Vritan ID" :
                 mode === "lab_tech" ? "Laboratory Email or Vritan ID" :
                 "Official Identifier"}
              </label>
              <input
                id="login-identifier" name="identifier" required autoComplete="username"
                type="text"
                placeholder={getIdentifierPlaceholder()}
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                disabled={loading}
                className="w-full px-4 py-3 rounded-xl border border-slate-200 text-sm font-semibold focus:outline-none focus:border-emerald-500"
              />
            </div>

            <div>
              <label htmlFor="login-password" className="block text-xs font-bold text-slate-700 mb-1">Password</label>
              <PasswordInput id="login-password" required autoComplete="current-password"
                placeholder="Account Password"
                disabled={loading}
                className="w-full px-4 py-3 rounded-xl border border-slate-200 text-sm font-semibold focus:outline-none focus:border-emerald-500"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-3 bg-slate-900 hover:bg-slate-800 text-white font-bold text-xs rounded-xl transition-colors shadow-sm"
            >
              {loading ? "Authenticating..." : hospitalLogin ? "Sign In to Hospital Portal" : `Sign In to ${mode.replace("_", " ").toUpperCase()} Workspace`}
            </button>

            <div className="relative flex py-1 items-center">
              <div className="flex-grow border-t border-slate-200" />
              <span className="flex-shrink mx-3 text-[11px] font-bold uppercase tracking-wider text-slate-400">or</span>
              <div className="flex-grow border-t border-slate-200" />
            </div>

            <button
              type="button"
              onClick={handleGoogleSignIn}
              disabled={loading}
              className="w-full py-2.5 px-4 border border-slate-300 bg-white hover:bg-slate-50 text-slate-800 font-bold text-xs rounded-xl transition-colors shadow-sm flex items-center justify-center gap-2 disabled:opacity-50"
            >
              <svg className="w-4 h-4" viewBox="0 0 24 24" aria-hidden="true">
                <path fill="#4285F4" d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17Z" />
                <path fill="#34A853" d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24Z" />
                <path fill="#FBBC05" d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14Z" />
                <path fill="#EA4335" d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96Z" />
              </svg>
              Continue with Google
            </button>

            <div className="flex items-center justify-between pt-1">
              <button
                type="button"
                onClick={(event) => {
                  setIdentifier(event.currentTarget.form.elements.namedItem("identifier").value);
                  setShowForgotPassword((current) => !current);
                }}
                className="text-xs font-bold text-emerald-700 hover:underline"
              >
                Forgot Password?
              </button>
              <button
                type="button"
                onClick={(event) => {
                  setIdentifier(event.currentTarget.form.elements.namedItem("identifier").value);
                  setShowPendingEmailOtp((current) => !current);
                }}
                className="text-xs font-bold text-amber-700 hover:underline"
              >
                Verify Pending Email OTP
              </button>
            </div>
          </form>
        )}

        {mode !== "patient" && showForgotPassword && (
          <ForgotPasswordPanel initialEmail={identifier.includes("@") ? identifier : ""} mode={mode} />
        )}

        {mode !== "patient" && showPendingEmailOtp && (
          <PendingEmailOtpPanel
            initialEmail={identifier.includes("@") ? identifier : ""}
            initialRole={mode}
            onEmailCorrected={(result) => {
              if (result?.email) setIdentifier(result.email);
              setErrorMessage("");
              setMessage("");
            }}
            onVerified={() => {
              setErrorMessage("");
              setPendingApproval(true);
              setShowPendingEmailOtp(false);
            }}
          />
        )}

        {message && (
          <div className="p-3 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-semibold rounded-xl text-center">
            {message}
          </div>
        )}

        {errorMessage && (
          <div className="p-4 bg-red-50 border border-red-200 text-red-700 text-xs font-bold rounded-xl text-left space-y-1">
            <div className="flex items-center gap-1.5 text-red-800 font-extrabold uppercase text-[10px] tracking-wider">
              <span>⚠️</span> {errorTitle}
            </div>
            <p className="leading-relaxed">{errorMessage}</p>
          </div>
        )}

        {/* Pending Admin Approval — shown on 403 from login, or when ProtectedRoute redirects here */}
        {pendingApproval && (
          <div className="p-4 bg-amber-50 border border-amber-200 rounded-xl space-y-2">
            <div className="flex items-center gap-2">
              <span className="text-amber-500 text-lg">⏳</span>
              <p className="text-xs font-extrabold text-amber-900 uppercase tracking-wide">
                Application Under Review
              </p>
            </div>
            <p className="text-xs text-amber-800 leading-relaxed">
              Your registration is currently under review by the Vritan administrative team.
              Login is not permitted until your application is approved.
              Once approved, you will receive an email with your Vritan ID and a link to set your password.
            </p>
            <div className="flex flex-col gap-1.5 pt-1">
              <Link
                to="/application-status"
                className="inline-flex items-center gap-1.5 text-xs font-bold text-amber-700 hover:text-amber-900 hover:underline"
              >
                📊 Check Application Status →
              </Link>
              <Link
                to="/"
                className="inline-block text-xs font-bold text-amber-600 hover:underline"
              >
                ← Return to Home
              </Link>
            </div>
          </div>
        )}


        {accountNonExistent && (
          <div className="p-3 bg-blue-50 border border-blue-200 rounded-xl">
            <Link
              to={`/register/${mode}`}
              className="w-full text-center block text-xs font-bold text-emerald-700 hover:underline"
            >
              Register as a new {mode.charAt(0).toUpperCase() + mode.slice(1)} &rarr;
            </Link>
          </div>
        )}

        <div className="flex flex-wrap gap-4 text-xs font-semibold text-teal-700">
          <Link to="/account" className="hover:underline">Manage your Vritan account</Link>
          <Link to="/account/join" className="hover:underline">Register with Google</Link>
        </div>
        <div className="pt-4 border-t border-slate-200 flex justify-between text-xs text-slate-500">
          <Link to="/" className="text-slate-600 font-bold hover:text-emerald-700 hover:underline">
            ← Back to Home
          </Link>
          <span>
            New to Vritan?{" "}
            <Link to="/join" className="text-emerald-700 font-bold hover:underline">
              Join Vritan
            </Link>
          </span>
        </div>
      </div>
    </div>
  );
}

export default Login;
