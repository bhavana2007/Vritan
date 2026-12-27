import VerificationEmailCorrection from "../components/VerificationEmailCorrection";
import PasswordInput from "../components/PasswordInput";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useState, useEffect } from "react";
import { formatRetryAfterLabel } from "../utils/dateTime";
import { apiClient, formatApiError } from "../api/client";

const normalizeError = (err, fallback) => formatApiError(err, fallback).message;

/**
 * Register.jsx — Enterprise Registration for Doctor, Hospital, Pharmacy, Government.
 *
 * Patient registration has been moved to PatientRegister.jsx (multi-step wizard).
 * Each registration page belongs to exactly one stakeholder.
 * There is NO role selector — the stakeholder is determined by the URL route parameter.
 */
const StepIndicator = ({ currentStep }) => {
  const steps = [
    { id: "form", label: "Registration Details" },
    { id: "otp", label: "Email Verification" },
    { id: "approval", label: "Admin Approval" }
  ];

  return (
    <div className="flex items-center justify-between max-w-md mx-auto mb-8 font-sans">
      {steps.map((s, idx) => {
        const isCompleted =
          (currentStep === "otp" && idx === 0) ||
          (currentStep === "approval" && (idx === 0 || idx === 1));
        const isActive = currentStep === s.id;

        return (
          <div key={s.id} className="flex-1 flex items-center">
            <div className="flex flex-col items-center flex-1 relative">
              <div className={`w-8 h-8 rounded-full flex items-center justify-center text-xs font-bold transition-all border-2 ${
                isCompleted ? "bg-emerald-600 border-emerald-600 text-white" :
                isActive ? "bg-emerald-50 border-emerald-600 text-emerald-700 shadow-sm" :
                "bg-slate-100 border-slate-200 text-slate-400"
              }`}>
                {isCompleted ? "✓" : idx + 1}
              </div>
              <span className={`text-[10px] font-bold mt-2 truncate max-w-[90px] ${isActive ? "text-emerald-800" : "text-slate-400"}`}>
                {s.label}
              </span>
            </div>
            {idx < steps.length - 1 && (
              <div className={`h-0.5 flex-1 -mt-5 transition-all ${
                isCompleted ? "bg-emerald-600" : "bg-slate-200"
              }`} />
            )}
          </div>
        );
      })}
    </div>
  );
};

function Register() {
  const params = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const role = params.role || searchParams.get("role") || "doctor";

  const inviteToken = searchParams.get("invite");

  // Shared
  const name = "";
  const [email, setEmail] = useState("");
  const phone = "";
  const [errorMessage, setErrorMessage] = useState("");
  const [errorTitle, setErrorTitle] = useState("Registration Error");
  const [vritanIdGenerated, setVritanIdGenerated] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // Validate Invitation Token on Mount and redirect to the correct role onboarding
  useEffect(() => {
    let active = true;
    const validateAndRoute = async () => {
      if (!inviteToken) {
        // Standard redirect if no invite token
        if (role === "patient") {
          navigate("/register/patient", { replace: true });
        } else if (role === "doctor") {
          navigate("/register/doctor", { replace: true });
        }
        return;
      }

      try {
        const res = await apiClient.post("/organizations/invitations/validate", { token: inviteToken });
        if (active && res.valid) {
          const targetRole = res.role || "doctor";
          if (["doctor", "patient", "hospital"].includes(targetRole)) {
            navigate(`/register/${targetRole}?invite=${inviteToken}`, { replace: true });
          } else if (role !== targetRole) {
            // Other roles can register on the generic Stakeholder register page
            navigate(`/register/${targetRole}?invite=${inviteToken}`, { replace: true });
          } else {
            // Already at the correct route, pre-fill and freeze email
            setEmail(res.email || "");
          }
        }
      } catch (err) {
        if (active) setErrorMessage(normalizeError(err, "Invalid or expired invitation link."));
      }
    };

    validateAndRoute();
    return () => { active = false; };
  }, [inviteToken, role, navigate]);

  // OTP Wizard Steps
  const [step, setStep] = useState("form"); // "form", "otp", "approval"
  const [registeredEmail, setRegisteredEmail] = useState("");
  const [otpCode, setOtpCode] = useState("");
  const [emailSent, setEmailSent] = useState(false);
  const [otpVerifying, setOtpVerifying] = useState(false);
  const [resendingOtp, setResendingOtp] = useState(false);
  const [otpError, setOtpError] = useState("");
  const [otpInfo, setOtpInfo] = useState("");
  const [otpSuccess, setOtpSuccess] = useState("");
  const [resendCountdown, setResendCountdown] = useState(0);

  // Doctor Scenarios
  const doctorScenario = "registered";
  const hospitalVritanId = "";
  const unregisteredHospitalName = "";
  const clinicName = "";
  const medicalLicenseNumber = "";
  const specialization = "";
  const yearsOfExperience = "";

  // Pharmacy Fields
  const [pharmacyName, setPharmacyName] = useState("");
  const [pharmacyLicense, setPharmacyLicense] = useState("");
  const [pharmacyAddress, setPharmacyAddress] = useState("");

  // Government Authority Fields
  const [agencyName, setAgencyName] = useState("");
  const [jurisdictionLevel, setJurisdictionLevel] = useState("National");
  const [jurisdictionRegion, setJurisdictionRegion] = useState("India");
  const [govState, setGovState] = useState("");
  const [govDistrict, setGovDistrict] = useState("");
  const [officerName, setOfficerName] = useState("");
  const [designation, setDesignation] = useState("");
  const [govEmployeeId, setGovEmployeeId] = useState("");
  const [govIdFile, setGovIdFile] = useState(null);
  const [govAuthFile, setGovAuthFile] = useState(null);

  // Laboratory Fields
  const [labName, setLabName] = useState("");
  const [labLicense, setLabLicense] = useState("");
  const [labAddress, setLabAddress] = useState("");
  const [techName, setTechName] = useState("");
  const [techEmployeeId, setTechEmployeeId] = useState("");
  const [labFile, setLabFile] = useState(null);

  const TITLES = {
    doctor: "Doctor Registration",
    hospital: "Hospital Organization Registration",
    pharmacy: "Pharmacy Registration",
    government: "Government Health Authority Registration",
    laboratory: "Laboratory Registration",
    lab: "Laboratory Registration",
  };

  const SUBTITLES = {
    doctor: "Register as a licensed clinician on the Vritan EHR platform",
    hospital: "Onboard your hospital network to the Vritan healthcare ecosystem",
    pharmacy: "Connect your pharmacy to the Vritan prescription network",
    government: "Establish government health authority access for population analytics",
    laboratory: "Connect your laboratory to the Vritan diagnostic network",
    lab: "Connect your laboratory to the Vritan diagnostic network",
  };

  useEffect(() => {
    let timer;
    if (resendCountdown > 0) {
      timer = setTimeout(() => setResendCountdown(resendCountdown - 1), 1000);
    }
    return () => clearTimeout(timer);
  }, [resendCountdown]);

  const apiRole = role === "laboratory" || role === "lab"
    ? "lab_tech"
    : role === "government"
    ? "government_authority"
    : role === "pharmacy"
    ? "pharmacist"
    : role;

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    const otpCode = String(new FormData(e.currentTarget).get("otp") || "");
    if (otpCode.length !== 6) {
      setOtpError("Please enter the 6-digit OTP code.");
      return;
    }
    setOtpVerifying(true);
    setOtpError("");
    setOtpInfo("");
    setOtpSuccess("");
    try {
      await apiClient.post("/verify-email-otp", {
        email: registeredEmail.trim().toLowerCase(),
        otp: otpCode.trim(),
        role: apiRole,
      });
      setStep("approval");
    } catch (err) {
      const formatted = formatApiError(err, "Invalid or expired OTP code.");
      setOtpError(`${formatted.title}: ${formatted.message}`);
    } finally {
      setOtpVerifying(false);
    }
  };

  const handleResendOtp = async () => {
    if (resendCountdown > 0 || resendingOtp) return;
    setResendingOtp(true);
    setOtpError("");
    setOtpInfo("");
    setOtpSuccess("");
    try {
      const res = await apiClient.post("/resend-email-otp", {
        email: registeredEmail.trim().toLowerCase(),
        role: apiRole,
      });
      if (res?.email_sent !== true) {
        setEmailSent(false);
        if (res?.retry_after) setResendCountdown(res.retry_after);
        setOtpError(res?.email_error || res?.message || "Verification email could not be delivered.");
        return;
      }
      setEmailSent(true);
      setOtpSuccess(res?.message || "A new verification code was sent to your email.");
      setResendCountdown(60);
    } catch (err) {
      const formatted = formatApiError(err, "Failed to resend OTP.");
      if (err.retryAfter) setResendCountdown(err.retryAfter);
      setEmailSent(false);
      setOtpError(`${formatted.title}: ${formatted.message}`);
    } finally {
      setResendingOtp(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    const fields = new FormData(e.currentTarget);
    const regEmail = String(fields.get("email") || email).trim().toLowerCase();
    const password = String(fields.get("password") || "");
    setSubmitting(true);
    setErrorMessage("");
    setErrorTitle("Registration Error");
    setVritanIdGenerated("");

    try {
      let res;

      if (role === "pharmacy") {
        res = await apiClient.post("/register-pharmacy", {
          pharmacy_name: pharmacyName,
          license_number: pharmacyLicense,
          address: pharmacyAddress,
          email: regEmail,
          phone,
          password,
        });
        setVritanIdGenerated(res?.vritan_id || "");
      } else if (role === "government") {
        res = await apiClient.post("/register-gov-authority", {
          agency_name: agencyName,
          jurisdiction_level: jurisdictionLevel,
          jurisdiction_region: jurisdictionRegion || govState || "India",
          state: jurisdictionLevel !== "National" ? govState : undefined,
          district: jurisdictionLevel === "District" ? govDistrict : undefined,
          official_email: regEmail,
          official_phone: phone,
          authorized_officer_name: officerName,
          designation,
          gov_employee_id: govEmployeeId,
          password,
        });
        const newVritanId = res?.vritan_id || "";
        if (newVritanId && govIdFile && govAuthFile) {
          const evForm = new FormData();
          evForm.append("evidence_upload_token", res.evidence_upload_token);
          evForm.append("gov_id_card", govIdFile);
          evForm.append("authorization_letter", govAuthFile);
          await apiClient.post("/register-gov-authority/evidence", evForm);
        }
        setVritanIdGenerated(newVritanId);
      } else if (role === "laboratory" || role === "lab") {
        const formData = new FormData();
        formData.append("lab_name", labName);
        formData.append("lab_license_number", labLicense);
        formData.append("lab_address", labAddress);
        formData.append("tech_name", techName);
        formData.append("tech_employee_id", techEmployeeId);
        formData.append("tech_email", regEmail);
        formData.append("tech_phone", phone);
        formData.append("password", password);
        if (labFile) {
          formData.append("file", labFile);
        }
        res = await apiClient.post("/register-lab", formData);
      } else if (role === "doctor") {
        res = await apiClient.post("/register/doctor", {
          role: "doctor",
          name,
          email: regEmail,
          phone,
          medical_license_number: medicalLicenseNumber,
          years_of_experience: parseInt(yearsOfExperience) || 0,
          hospital:
            doctorScenario === "registered"
              ? hospitalVritanId
              : doctorScenario === "unregistered"
              ? unregisteredHospitalName
              : clinicName || "Independent Practice",
          specialization,
          password,
        });
        setVritanIdGenerated(res?.vritan_id || "");
      }

      setRegisteredEmail(regEmail);
      setOtpCode("");
      setOtpInfo("");
      setOtpError("");
      setOtpSuccess("");
      setEmailSent(res?.email_sent === true);
      setResendCountdown(res?.email_sent ? 60 : res?.retry_after || 0);
      if (res?.email_sent === true) {
        setOtpSuccess(res?.message || "A verification code was sent to your email.");
      } else {
        setOtpError(res?.email_error || "Registration saved, but OTP email delivery was blocked. Resume verification below when available.");
      }
      setStep("otp");
    } catch (err) {
      const formatted = formatApiError(err, "Registration failed. Please check inputs.");
      if (err?.status === 409 && formatted.message.toLowerCase().includes("pending email verification")) {
        setRegisteredEmail(regEmail);
        setOtpCode("");
        setEmailSent(false);
        setOtpError("");
        setOtpSuccess("");
        setOtpInfo("An existing pending application was found for this email. Resume verification by entering your 6-digit OTP or clicking Resend Verification Email OTP below.");
        setStep("otp");
        return;
      }
      setErrorTitle(formatted.title);
      setErrorMessage(formatted.message);
    } finally {
      setSubmitting(false);
    }
  };



  // Don't render anything for patient — they get redirected
  if (role === "patient") return null;

  const inputCls =
    "w-full px-4 py-3 rounded-xl border border-slate-200 text-sm font-semibold focus:outline-none focus:border-emerald-500 bg-white transition-colors";
  const labelCls = "block text-xs font-bold text-slate-700 mb-1";

  return (
    <div className="min-h-screen bg-slate-100 flex items-center justify-center p-4 sm:p-6 font-sans text-slate-800">
      <div className="bg-white max-w-2xl w-full rounded-2xl shadow-md border border-slate-200 p-6 sm:p-8 space-y-6">
        {/* Brand Header */}
        <div className="text-center">
          <img
            src="/image(236).png"
            alt="Vritan Ecosystem"
            className="mx-auto w-full max-w-[280px] h-auto object-contain"
          />
          <p className="text-xs font-semibold text-slate-500 mt-1">Enterprise Healthcare Platform</p>
        </div>

        {/* Step Indicator */}
        <StepIndicator currentStep={step} />

        {/* ─── STEP 1: Registration Form ─── */}
        {step === "form" && (
          <div className="space-y-6">
            <div className="text-center">
              <h1 className="text-xl font-extrabold text-slate-900 tracking-tight">
                {TITLES[role] || "Registration"}
              </h1>
              <p className="text-xs text-slate-500 mt-1">{SUBTITLES[role] || ""}</p>
            </div>

            {errorMessage && (
              <div className="p-4 bg-red-50 border border-red-200 text-red-700 text-xs font-bold rounded-xl space-y-2">
                <div className="flex items-center gap-1.5 text-red-800 font-extrabold uppercase text-[10px] tracking-wider">
                  <span>⚠️</span> {errorTitle}
                </div>
                <p className="leading-relaxed">{errorMessage}</p>
                {errorMessage.toLowerCase().includes("account") && (
                  <div className="flex flex-wrap gap-3 text-emerald-800 underline">
                    <Link to="/account">Sign in to your Vritan account to add this role</Link>
                    <Link to="/login">Sign in / Recover pending verification</Link>
                  </div>
                )}
              </div>
            )}

            <form method="post" onSubmit={handleSubmit} className="space-y-4">
              {/* Pharmacy */}
              {role === "pharmacy" && (
                <div className="space-y-3 p-4 bg-slate-50 rounded-xl border border-slate-200">
                  <h3 className="text-sm font-bold text-slate-900">Pharmacy Details</h3>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-pharmacyName">Pharmacy Name <span className="text-red-500">*</span></label>
                    <input id="stakeholder-pharmacyName" name="pharmacyName" autoComplete="organization" type="text" required value={pharmacyName} onChange={(e) => setPharmacyName(e.target.value)} className={inputCls} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-pharmacyLicense">Drug License Number <span className="text-red-500">*</span></label>
                    <input id="stakeholder-pharmacyLicense" name="pharmacyLicense" type="text" required value={pharmacyLicense} onChange={(e) => setPharmacyLicense(e.target.value)} className={inputCls} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-pharmacyAddress">Address</label>
                    <input id="stakeholder-pharmacyAddress" name="pharmacyAddress" autoComplete="street-address" type="text" value={pharmacyAddress} onChange={(e) => setPharmacyAddress(e.target.value)} className={inputCls} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-email">Email Address <span className="text-red-500">*</span></label>
                    <input id="stakeholder-email" name="email" autoComplete="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={inputCls} readOnly={!!inviteToken} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-password">Account Password <span className="text-red-500">*</span></label>
                    <PasswordInput id="stakeholder-password" name="password" autoComplete="new-password" minLength={8} maxLength={128} required className={inputCls} />
                  </div>
                </div>
              )}

              {/* Government */}
              {role === "government" && (
                <div className="space-y-3 p-4 bg-slate-50 rounded-xl border border-slate-200">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-sm font-bold text-slate-900">Government Authority Onboarding</h3>
                    <span className="text-[11px] font-semibold text-amber-800 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded">
                      Super Admin approval required after email check
                    </span>
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-agencyName">Agency Name <span className="text-red-500">*</span></label>
                    <input id="stakeholder-agencyName" name="agencyName" autoComplete="organization" type="text" required value={agencyName} onChange={(e) => setAgencyName(e.target.value)} className={inputCls} />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-jurisdictionLevel">Jurisdiction Level <span className="text-red-500">*</span></label>
                      <select id="stakeholder-jurisdictionLevel" name="jurisdictionLevel" value={jurisdictionLevel} onChange={(e) => setJurisdictionLevel(e.target.value)} className={inputCls}>
                        <option value="National">National Level</option>
                        <option value="State">State Level</option>
                        <option value="District">District Health Office</option>
                      </select>
                    </div>
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-jurisdictionRegion">Jurisdiction Region <span className="text-red-500">*</span></label>
                      <input id="stakeholder-jurisdictionRegion" name="jurisdictionRegion" type="text" required placeholder="e.g. Telangana / India" value={jurisdictionRegion} onChange={(e) => setJurisdictionRegion(e.target.value)} className={inputCls} />
                    </div>
                  </div>
                  {jurisdictionLevel !== "National" && (
                    <div className="grid grid-cols-2 gap-3">
                      <div>
                        <label className={labelCls} htmlFor="stakeholder-govState">Assigned State <span className="text-red-500">*</span></label>
                        <input id="stakeholder-govState" name="govState" type="text" required value={govState} onChange={(e) => setGovState(e.target.value)} placeholder="e.g. Telangana" className={inputCls} />
                      </div>
                      {jurisdictionLevel === "District" && (
                        <div>
                          <label className={labelCls} htmlFor="stakeholder-govDistrict">Assigned District <span className="text-red-500">*</span></label>
                          <input id="stakeholder-govDistrict" name="govDistrict" type="text" required value={govDistrict} onChange={(e) => setGovDistrict(e.target.value)} placeholder="e.g. Hyderabad" className={inputCls} />
                        </div>
                      )}
                    </div>
                  )}
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-officerName">Authorized Officer <span className="text-red-500">*</span></label>
                      <input id="stakeholder-officerName" name="officerName" autoComplete="name" type="text" required value={officerName} onChange={(e) => setOfficerName(e.target.value)} className={inputCls} />
                    </div>
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-designation">Designation <span className="text-red-500">*</span></label>
                      <input id="stakeholder-designation" name="designation" autoComplete="organization-title" type="text" required value={designation} onChange={(e) => setDesignation(e.target.value)} className={inputCls} />
                    </div>
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-govEmployeeId">Official Service ID <span className="text-red-500">*</span></label>
                      <input id="stakeholder-govEmployeeId" name="govEmployeeId" type="text" required placeholder="e.g. IAS/IDSP-401" value={govEmployeeId} onChange={(e) => setGovEmployeeId(e.target.value)} className={inputCls} />
                    </div>
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className={labelCls}>Official ID Card (PDF / Image) <span className="text-red-500">*</span></label>
                      <input type="file" required onChange={(e) => setGovIdFile(e.target.files?.[0] || null)} className="w-full text-xs font-semibold text-slate-600 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-blue-50 file:text-blue-700" />
                    </div>
                    <div>
                      <label className={labelCls}>Authorization Letter (PDF / Image) <span className="text-red-500">*</span></label>
                      <input type="file" required onChange={(e) => setGovAuthFile(e.target.files?.[0] || null)} className="w-full text-xs font-semibold text-slate-600 file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-blue-50 file:text-blue-700" />
                    </div>
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-email">Official Email <span className="text-red-500">*</span></label>
                    <input id="stakeholder-email" name="email" autoComplete="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={inputCls} readOnly={!!inviteToken} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-password">Account Password <span className="text-red-500">*</span></label>
                    <PasswordInput id="stakeholder-password" name="password" autoComplete="new-password" minLength={8} maxLength={128} required className={inputCls} />
                  </div>
                </div>
              )}

              {/* Laboratory / Lab */}
              {(role === "laboratory" || role === "lab") && (
                <div className="space-y-3 p-4 bg-slate-50 rounded-xl border border-slate-200">
                  <h3 className="text-sm font-bold text-slate-900">Laboratory Details</h3>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-labName">Laboratory Name <span className="text-red-500">*</span></label>
                    <input id="stakeholder-labName" name="labName" autoComplete="organization" type="text" required value={labName} onChange={(e) => setLabName(e.target.value)} className={inputCls} />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-labLicense">License Number <span className="text-red-500">*</span></label>
                      <input id="stakeholder-labLicense" name="labLicense" type="text" required value={labLicense} onChange={(e) => setLabLicense(e.target.value)} className={inputCls} />
                    </div>
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-labAddress">Laboratory Address</label>
                      <input id="stakeholder-labAddress" name="labAddress" autoComplete="street-address" type="text" value={labAddress} onChange={(e) => setLabAddress(e.target.value)} className={inputCls} />
                    </div>
                  </div>

                  <h3 className="text-sm font-bold text-slate-900 pt-2">Primary Technician Details</h3>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-techName">Technician Name <span className="text-red-500">*</span></label>
                      <input id="stakeholder-techName" name="techName" autoComplete="name" type="text" required value={techName} onChange={(e) => setTechName(e.target.value)} className={inputCls} />
                    </div>
                    <div>
                      <label className={labelCls} htmlFor="stakeholder-techEmployeeId">Employee ID <span className="text-red-500">*</span></label>
                      <input id="stakeholder-techEmployeeId" name="techEmployeeId" type="text" required value={techEmployeeId} onChange={(e) => setTechEmployeeId(e.target.value)} className={inputCls} />
                    </div>
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-email">Official Email <span className="text-red-500">*</span></label>
                    <input id="stakeholder-email" name="email" autoComplete="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} className={inputCls} readOnly={!!inviteToken} />
                  </div>
                  <div>
                    <label className={labelCls} htmlFor="stakeholder-password">Account Password <span className="text-red-500">*</span></label>
                    <PasswordInput id="stakeholder-password" name="password" autoComplete="new-password" minLength={8} maxLength={128} required className={inputCls} />
                  </div>
                  <div>
                    <label className={labelCls}>Verification Document (License PDF / Image) <span className="text-red-500">*</span></label>
                    <input type="file" required onChange={(e) => setLabFile(e.target.files[0])} className="w-full text-xs font-semibold text-slate-600 file:mr-4 file:py-2.5 file:px-4 file:rounded-xl file:border-0 file:text-xs file:font-bold file:bg-emerald-50 file:text-emerald-700 hover:file:bg-emerald-100" />
                  </div>
                </div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="w-full py-3.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl shadow-sm text-sm transition-colors disabled:opacity-50"
              >
                {submitting
                  ? "Registering..."
                  : `Complete ${(role === "lab_tech" ? "Laboratory" : role || "").charAt(0).toUpperCase() + (role === "lab_tech" ? "laboratory" : role || "").slice(1)} Registration`}
              </button>
            </form>
          </div>
        )}

        {/* ─── STEP 2: Email Verification (OTP) ─── */}
        {step === "otp" && (
          <div className="space-y-6">
            <div className="text-center">
              <h2 className="text-xl font-extrabold text-slate-900 tracking-tight">Verify Your Email Address</h2>
              <p className="text-xs text-slate-500 mt-2 leading-relaxed">
                {emailSent ? "A verification code was sent to " : "Verify the email address for your saved application: "} <span className="font-bold text-slate-800">{registeredEmail}</span>.
                Please check your inbox (and spam folder) and enter it below.
              </p>
            </div>

            {otpInfo && (
              <div role="status" className="p-4 bg-sky-50 border border-sky-200 text-sky-900 text-xs font-semibold rounded-xl">
                {otpInfo}
              </div>
            )}

            {otpError && (
              <div role="alert" className="p-4 bg-red-50 border border-red-200 text-red-700 text-xs font-bold rounded-xl">
                {otpError}
              </div>
            )}

            {otpSuccess && (
              <div role="status" className="p-4 bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs font-bold rounded-xl">
                {otpSuccess}
              </div>
            )}

            <form method="post" onSubmit={handleVerifyOtp} className="space-y-4">
              <div>
                <label className={labelCls} htmlFor="stakeholder-verification-code">6-Digit OTP Code</label>
                <input id="stakeholder-verification-code" name="otp" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}"
                  type="text"
                  maxLength={6}
                  required
                  placeholder="Enter OTP"
                  value={otpCode}
                  onChange={(e) => setOtpCode(e.target.value.replace(/\D/g, ""))}
                  className="w-full px-4 py-3 rounded-xl border border-slate-200 text-center tracking-widest text-lg font-extrabold focus:outline-none focus:border-emerald-500 bg-white"
                />
              </div>

              <button
                type="submit"
                disabled={otpVerifying}
                className="w-full py-3.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl shadow-sm text-sm transition-colors disabled:opacity-50"
              >
                {otpVerifying ? "Verifying..." : "Verify Code"}
              </button>
            </form>
                <VerificationEmailCorrection email={registeredEmail} role={apiRole} onCorrected={(result) => {
                  setEmail(result.email);
                  setRegisteredEmail(result.email);
                  setOtpCode("");
                  setOtpInfo("");
                  const accepted = result.email_sent === true;
                  setEmailSent(accepted);
                  if (accepted) {
                    setOtpError("");
                    setOtpSuccess("A verification code was sent to your updated email.");
                  } else {
                    setOtpSuccess("");
                    setOtpError(result.email_error || "Email updated, but the verification code could not be delivered.");
                  }
                  setResendCountdown(accepted ? 60 : result.retry_after || 0);
                }} />

            <div className="text-center text-xs">
              {resendCountdown > 0 ? (
                <span className="text-slate-500">Resend available in {formatRetryAfterLabel(resendCountdown)}</span>
              ) : (
                <button
                  type="button"
                  onClick={handleResendOtp}
                  disabled={resendingOtp}
                  className="text-emerald-700 font-bold hover:underline disabled:opacity-50"
                >
                  {resendingOtp ? "Sending verification code..." : "Resend Verification Email OTP"}
                </button>
              )}
            </div>
          </div>
        )}

        {/* ─── STEP 3: Approval Pending ─── */}
        {step === "approval" && (
          <div className="p-6 text-center space-y-6 bg-slate-50 rounded-2xl border border-slate-200">
            <div className="w-16 h-16 bg-emerald-100 text-emerald-700 rounded-full flex items-center justify-center text-3xl mx-auto shadow-inner animate-bounce">
              ⏳
            </div>
            <div className="space-y-2">
              <h2 className="text-xl font-extrabold text-slate-900 tracking-tight">Registration Under Review</h2>
              <p className="text-xs text-slate-500 leading-relaxed max-w-md mx-auto">
                Thank you! Your official email <span className="font-bold text-slate-800">{registeredEmail}</span> has been verified.
              </p>
              <p className="text-xs text-slate-600 leading-relaxed max-w-md mx-auto pt-2">
                Your application has been successfully submitted and is awaiting approval by the Super Admin. You will receive an email confirmation once approved.
              </p>
            </div>

            {vritanIdGenerated && (
              <div className="p-4 bg-white border border-slate-200 rounded-xl inline-block shadow-sm">
                <span className="text-[10px] font-bold text-slate-400 block uppercase tracking-wider">
                  Assigned Vritan ID
                </span>
                <span className="text-lg font-mono font-extrabold text-slate-800">
                  {vritanIdGenerated}
                </span>
              </div>
            )}

            <div className="pt-2">
              <Link
                to="/sign-in"
                className="inline-block px-6 py-3 bg-slate-900 hover:bg-slate-800 text-white font-bold rounded-xl text-xs shadow-sm transition-colors"
              >
                Proceed to Sign In &rarr;
              </Link>
            </div>
          </div>
        )}

        {/* Footer Navigation — ONLY Back to Join Vritan and Sign In */}
        <div className="pt-4 border-t border-slate-200 flex flex-col sm:flex-row items-center justify-between gap-2 text-xs text-slate-500">
          <Link to="/join" className="text-slate-600 font-bold hover:text-emerald-700 hover:underline">
            ← Back to Join Vritan
          </Link>
          <span>
            Already onboarded?{" "}
            <Link to="/sign-in" className="text-emerald-700 font-bold hover:underline">
              Sign In
            </Link>
          </span>
        </div>
      </div>
    </div>
  );
}

export default Register;
