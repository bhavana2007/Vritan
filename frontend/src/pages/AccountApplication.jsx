import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router-dom";
import { formatApiError } from "../api/client";
import { useAuth } from "../hooks/useAuth";
import { accountApi, submitRole, upgradeAccountSession } from "../services/accountService";
import { actionStyle, inputStyle, roleLabels } from "../services/accountRoles";
import { PhoneProof } from "./Account";

const fieldsByRole = {
  patient: [["fullName", "Full name"], ["dob", "Date of birth", "date"], ["gender", "Gender", ["Female", "Male", "Other", "Prefer not to say"]],
    ["bloodGroup", "Blood group", ["A+", "A-", "B+", "B-", "O+", "O-", "AB+", "AB-"], false], ["pinCode", "PIN code"],
    ["locState", "State"], ["district", "District"], ["city", "City or village"],
    ["consentTerms", "I accept the terms of service", "checkbox"], ["consentPrivacy", "I accept the privacy policy", "checkbox"],
    ["consentStorage", "I consent to medical record storage", "checkbox"], ["consentAnalytics", "I consent to anonymized analytics", "checkbox", false]],
  doctor: [["fullName", "Full name"], ["email", "Professional email", "email"], ["licenseNumber", "Medical licence number"],
    ["registrationCouncil", "Registration council"], ["qualification", "Qualification"], ["specialization", "Specialization"],
    ["yearsOfExperience", "Years of experience", "number"], ["languagesSpoken", "Languages spoken"],
    ["consultationModes", "Consultation modes", ["Both", "In-person", "Online"]], ["file", "Medical licence", "file"],
    ["identity_proof", "Identity proof", "file"]],
  hospital_admin: [["adminName", "Representative name"], ["adminEmail", "Professional email", "email"], ["adminDesignation", "Representative designation"],
    ["name", "Hospital name"], ["legalName", "Legal name"], ["regNumber", "Registration number"], ["country", "Country"], ["state", "State"],
    ["district", "District"], ["city", "City"], ["address", "Street address"], ["pincode", "Postal code"],
    ["reg_cert", "Registration certificate", "file"], ["hospital_license", "Hospital licence", "file"],
    ["acceptDeclaration", "I am authorized to represent this hospital", "checkbox"]],
  pharmacist: [["fullName", "Representative name"], ["email", "Professional email", "email"], ["pharmacyName", "Pharmacy name"],
    ["pharmacyLicense", "Drug licence number"], ["pharmacyAddress", "Pharmacy address"], ["document", "Drug licence", "file"]],
  lab_tech: [["techName", "Representative name"], ["email", "Professional email", "email"], ["labName", "Laboratory name"],
    ["labLicense", "Laboratory licence number"], ["labAddress", "Laboratory address"], ["techEmployeeId", "Employee ID"], ["file", "Laboratory licence", "file"]],
  government_authority: [["officerName", "Authorized officer name"], ["email", "Official email", "email"], ["agencyName", "Agency name"],
    ["designation", "Designation"], ["governmentEmployeeId", "Government employee ID"],
    ["jurisdictionLevel", "Jurisdiction level", ["National", "State", "District"]],
    ["assignedState", "Assigned state"], ["assignedDistrict", "Assigned district"],
    ["gov_id_card", "Official ID card", "file"], ["authorization_letter", "Agency authorization", "file"]],
};

function multipart(fields, files) {
  const form = new FormData();
  for (const [key, value] of Object.entries({ ...fields, ...files })) form.append(key, value);
  return form;
}

export default function AccountApplication() {
  const { role } = useParams();
  const { user, saveSession } = useAuth();
  const navigate = useNavigate();
  const [profile, setProfile] = useState(null);
  const [fields, setFields] = useState({});
  const [files, setFiles] = useState({});
  const [phoneProof, setPhoneProof] = useState(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    if (!user || !fieldsByRole[role] || user.role === "admin") return;
    let current = true;
    async function load() {
      try {
        await upgradeAccountSession();
        const [details, draft] = await Promise.all([accountApi.get("/roles"), accountApi.get(`/drafts/${role}`)]);
        if (!current) return;
        setProfile(details);
        const seeded = {};
        for (const [key, , type] of fieldsByRole[role]) {
          if (["fullName", "techName", "officerName", "adminName"].includes(key)) seeded[key] = details.name || "";
          if (type === "email") seeded[key] = details.email || details.primary_email || "";
          if (Array.isArray(type) && key !== "gender" && key !== "bloodGroup") seeded[key] = type[0];
        }
        if (role === "hospital_admin") seeded.country = "India";
        setFields({ ...seeded, ...draft.fields });
      } catch (failure) {
        if (current) setError(failure.message);
      }
    }
    void load();
    return () => { current = false; };
  }, [role, user]);

  if (!user || user.role === "admin") return <Navigate to="/account" replace />;
  if (!fieldsByRole[role] || profile?.roles.some((item) => item.role === role)) return <Navigate to="/account" replace />;
  const patient = role === "patient";

  async function act(operation) {
    setError(""); setMessage(""); setBusy(true);
    try { await operation(); }
    catch (failure) {
      const formatted = formatApiError(failure, "Application submission failed.");
      setError(`${formatted.title}: ${formatted.message}`);
    }
    finally { setBusy(false); }
  }

  async function submit() {
    const phone = profile.phone || (profile.has_password ? String(fields.phone || "").trim() : "");
    if (patient) {
      if (!phoneProof) throw new Error("Verify your mobile number to continue.");
      const response = await submitRole("/register", { role, name: fields.fullName, ...phoneProof,
        date_of_birth: fields.dob, gender: fields.gender, blood_group: fields.bloodGroup || undefined,
        pin_code: fields.pinCode, state: fields.locState, district: fields.district, city: fields.city,
        consent_terms: fields.consentTerms, consent_privacy: fields.consentPrivacy,
        consent_medical_storage: fields.consentStorage, consent_analytics: Boolean(fields.consentAnalytics) });
      saveSession(response);
    } else {
      let response;
      if (!phone) throw new Error(profile.has_password ? "Enter your mobile number to continue." : "Verify your mobile number to continue.");
      const enrollmentEvidence = files.document || files.authorization_letter;
      if (enrollmentEvidence) {
        try { await accountApi.post(`/roles/${role}/evidence`, multipart({}, { document: enrollmentEvidence })); }
        catch (failure) { if (failure.status !== 409) throw failure; }
      }
      if (role === "doctor") response = await submitRole("/register-doctor", multipart({ name: fields.fullName, email: fields.email, phone,
        medical_license_number: fields.licenseNumber, registration_council: fields.registrationCouncil,
        qualification: fields.qualification, specialization: fields.specialization, years_of_experience: fields.yearsOfExperience,
        languages_spoken: fields.languagesSpoken, consultation_modes: fields.consultationModes, practice_type: "Independent" }, files));
      if (role === "hospital_admin") response = await submitRole("/register-hospital", multipart({ payload: JSON.stringify({ name: fields.name,
        legal_name: fields.legalName, registration_number: fields.regNumber, country: fields.country, state: fields.state,
        district: fields.district, city: fields.city, address: fields.address, pincode: fields.pincode, admin_name: fields.adminName,
        admin_designation: fields.adminDesignation, admin_email: fields.adminEmail, admin_phone: phone,
        accept_declaration: fields.acceptDeclaration }) }, files));
      if (role === "pharmacist") response = await submitRole("/register-pharmacy", { representative_name: fields.fullName,
        email: fields.email, phone, pharmacy_name: fields.pharmacyName, license_number: fields.pharmacyLicense, address: fields.pharmacyAddress });
      if (role === "lab_tech") response = await submitRole("/register-lab", multipart({ lab_name: fields.labName,
        lab_license_number: fields.labLicense, lab_address: fields.labAddress, tech_name: fields.techName, tech_employee_id: fields.techEmployeeId,
        tech_email: fields.email, tech_phone: phone }, files));
      if (role === "government_authority") {
        response = await submitRole("/register-gov-authority", {
          agency_name: fields.agencyName, jurisdiction_level: fields.jurisdictionLevel,
          jurisdiction_region: fields.assignedDistrict || fields.assignedState || "India",
          state: fields.assignedState, district: fields.assignedDistrict, authorized_officer_name: fields.officerName,
          designation: fields.designation, gov_employee_id: fields.governmentEmployeeId,
          official_email: fields.email, official_phone: phone,
        });
        await submitRole("/register-gov-authority/evidence", multipart({
          evidence_upload_token: response.evidence_upload_token,
        }, { gov_id_card: files.gov_id_card, authorization_letter: files.authorization_letter }));
      }
      navigate("/account", { replace: true, state: { emailDelivery: {
        role, sent: response?.email_sent === true, error: response?.email_error, retryAfter: response?.retry_after,
      } } });
      return;
    }
    navigate("/account", { replace: true });
  }

  return <main className="min-h-screen bg-slate-50 px-5 py-10 text-slate-900">
    <div className="mx-auto max-w-3xl space-y-5">
      <Link className="text-teal-800 underline" to="/account">Back to your account</Link>
      <h1 className="text-3xl font-semibold">{roleLabels[role]} application</h1>
      {error && <p className="rounded-lg bg-red-50 p-3 text-red-800" role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
      {profile && <>
        <section className="rounded-xl border border-slate-200 bg-white p-4 space-y-3">
          {profile.phone && !patient ? <p>Verified phone · {profile.phone}</p> : !patient && profile.has_password ? (
            <div className="space-y-3">
              <label className="block text-sm font-medium" htmlFor={role + "-phone"}>Mobile number
                <input id={role + "-phone"} name="phone" type="tel" autoComplete="tel" required className={inputStyle}
                  placeholder="Enter 10-digit or +91 mobile number" value={fields.phone ?? ""}
                  onChange={(event) => setFields((previous) => ({ ...previous, phone: event.target.value }))} />
              </label>
            </div>
          ) : <PhoneProof initialPhone={profile.phone || ""} onVerified={async (mobile, proof) => {
            if (patient) setPhoneProof({ mobile, firebase_id_token: proof });
            else {
              await accountApi.post("/link/phone", { mobile, firebase_id_token: proof });
              setProfile((previous) => ({ ...previous, phone: mobile }));
            }
          }} />}
        </section>
        <form method="post" className="space-y-5 rounded-xl border border-slate-200 bg-white p-5" onSubmit={(event) => { event.preventDefault(); act(submit); }}>
          <div className="grid gap-4 sm:grid-cols-2">
            {fieldsByRole[role].filter(([name]) =>
              (name !== "assignedState" || fields.jurisdictionLevel !== "National")
              && (name !== "assignedDistrict" || fields.jurisdictionLevel === "District")
            ).map(([name, label, type = "text", required = true]) => (
              <div className={`block text-sm font-medium ${type === "checkbox" ? "sm:col-span-2" : ""}`} key={name}>
                {type !== "checkbox" && <label className="block" htmlFor={role + "-" + name}>{label}</label>}
                {Array.isArray(type) ? <select id={role + "-" + name} name={name} required={required} value={fields[name] ?? ""} className={inputStyle}
                  onChange={(event) => setFields((previous) => ({ ...previous, [name]: event.target.value }))}>
                  <option value="">Select</option>{type.map((option) => <option key={option}>{option}</option>)}
                </select> : type === "file" ? <input type="file" id={role + "-" + name} name={name} className={inputStyle} required={required} accept=".pdf,.png,.jpg,.jpeg,.webp"
                  onChange={(event) => { const file = event.target.files[0]; setFiles((previous) => ({ ...previous, [name]: file })); }} />
                  : <input id={role + "-" + name} name={name} type={type}
                    autoComplete={type === "email" ? "email" : ({ fullName: "name", adminName: "name", techName: "name",
                      officerName: "name", dob: "bday", country: "country-name", city: "address-level2",
                      state: "address-level1", locState: "address-level1", address: "street-address",
                      pinCode: "postal-code", pincode: "postal-code", adminDesignation: "organization-title" })[name]} className={type === "checkbox" ? "mr-2" : inputStyle} required={required} value={type === "checkbox" ? undefined : fields[name] ?? ""}
                    checked={type === "checkbox" ? Boolean(fields[name]) : undefined} min={type === "number" ? 0 : undefined}
                    maxLength={type === "text" ? 255 : undefined} onChange={(event) => {
                      const value = type === "checkbox" ? event.target.checked : event.target.value;
                      setFields((previous) => ({ ...previous, [name]: value }));
                    }} />}
                {type === "checkbox" && <label htmlFor={role + "-" + name}>{label}</label>}
              </div>
            ))}
          </div>
          <div className="flex flex-wrap gap-3">
            <button className={actionStyle} disabled={busy}>Submit application</button>
            <button className={actionStyle} type="button" disabled={busy} onClick={() => act(async () => {
              await accountApi.put(`/drafts/${role}`, { fields });
              setMessage("Details saved. Attach supporting documents when you resume.");
            })}>Save draft</button>
          </div>
        </form>
      </>}
    </div>
  </main>;
}
