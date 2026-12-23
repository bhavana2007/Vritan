import { useEffect, useState } from "react";

const ROLE_LABELS = {
  patient: "Patient",
  doctor: "Doctor",
  hospital_admin: "Hospital Admin",
  lab_tech: "Laboratory",
  pharmacist: "Pharmacist",
  government_authority: "Government Authority",
  admin: "Admin Reviewer",
};

const HINTS = [
  // Patient
  { roles: ["patient"], match: /medical records|records/i, title: "Medical Records", use: "View, upload, and search prescriptions, lab reports, and scans.", role: "Patient — Central personal health vault shared with doctors only on consent." },
  { roles: ["patient"], match: /prescriptions/i, title: "Prescriptions & QR", use: "Inspect digital prescriptions, view QR codes, and check medicine alternatives.", role: "Patient — Generates tamper-evident QR tokens for pharmacy dispensing." },
  { roles: ["patient"], match: /appointments|book appointment/i, title: "Appointments", use: "Discover doctors, lock slots, book visits, or reschedule/cancel.", role: "Patient — Feeds directly into the doctor's consultation queue." },
  { roles: ["patient"], match: /care locations|locations/i, title: "Care Locations", use: "Browse verified hospitals, clinics, laboratories, and pharmacies.", role: "Patient — Helps locate verified network facilities." },
  { roles: ["patient"], match: /diagnostic tests|diagnostics/i, title: "Diagnostic Tests", use: "Track ordered lab tests and view finalized diagnostic reports.", role: "Patient — Reflects real-time status updates from the Laboratory portal." },
  { roles: ["patient"], match: /voice assistant|voice/i, title: "Voice Assistant", use: "Ask naturally to find doctors, check appointments, or book slots.", role: "Patient — Hands-free scheduling assistant connected to live slot availability." },
  { roles: ["patient"], match: /cheaper|alternative|savings/i, title: "Medicine Alternatives", use: "Compare exact-match generic/brand formulations and request a swap.", role: "Patient -> Pharmacist — Submits a consented substitution request for pharmacist review." },

  // Doctor
  { roles: ["doctor"], match: /my schedule|schedule/i, title: "Clinician Schedule", use: "Configure weekly availability, branch slots, and leave exceptions.", role: "Doctor — Controls which slots patients and the voice assistant can book." },
  { roles: ["doctor"], match: /appointments/i, title: "Doctor Appointments", use: "Manage upcoming consultations, start visits, and complete encounters.", role: "Doctor — Bridges patient bookings with clinical notes and prescriptions." },
  { roles: ["doctor"], match: /patients|patient summary/i, title: "Patient Records & Consent", use: "Search patients, request chart access, and review shared records.", role: "Doctor — Enforces patient-approved consent before displaying medical history." },
  { roles: ["doctor"], match: /review medicines/i, title: "Medicine Name Review", use: "Verify low-confidence OCR medicine extractions against the original scan.", role: "Doctor — Clinician-only verification step that unlocks confirmed chart summaries." },
  { roles: ["doctor"], match: /prescriptions/i, title: "Digital Prescriptions", use: "Create and finalize structured prescriptions with dosage and duration.", role: "Doctor -> Patient & Pharmacy — Issues QR-verifiable prescriptions." },
  { roles: ["doctor"], match: /analytics/i, title: "Clinical Analytics", use: "Review patient volume trends, common diagnoses, and follow-up rates.", role: "Doctor — Summarizes practice activity from completed encounters." },

  // Hospital Admin
  { roles: ["hospital_admin"], match: /branches/i, title: "Hospital Branches", use: "Manage organization locations and branch status.", role: "Hospital Admin — Defines where departments, doctors, and labs operate." },
  { roles: ["hospital_admin"], match: /departments/i, title: "Departments", use: "Create clinical departments and assign doctors to specialties.", role: "Hospital Admin — Organizes doctor discovery and appointment routing." },
  { roles: ["hospital_admin"], match: /doctors|staff/i, title: "Doctors & Staff", use: "View affiliated clinicians, department assignments, and staff roster.", role: "Hospital Admin — Maintains verified clinical staffing across branches." },
  { roles: ["hospital_admin"], match: /monitoring/i, title: "Monitoring Hub", use: "Track live appointment, laboratory, and pharmacy operational counts.", role: "Hospital Admin — Cross-department operational visibility." },
  { roles: ["hospital_admin"], match: /laboratories/i, title: "Affiliated Laboratories", use: "Inspect connected diagnostic labs and order volumes.", role: "Hospital Admin — Links hospital branches with diagnostic fulfillment." },
  { roles: ["hospital_admin"], match: /pharmacy/i, title: "Affiliated Pharmacies", use: "Review connected dispensaries and fulfillment metrics.", role: "Hospital Admin — Tracks prescription fulfillment across the organization." },

  // Laboratory
  { roles: ["lab_tech"], match: /laboratory analytics|dashboard/i, title: "Laboratory Analytics", use: "Monitor total report uploads, success rates, and recent activity.", role: "Laboratory — Tracks diagnostic throughput across affiliated branches." },
  { roles: ["lab_tech"], match: /diagnostic order queue|lab queue/i, title: "Diagnostic Order Queue", use: "Accept ordered tests, update sample status, and upload final reports.", role: "Laboratory -> Patient & Doctor — Delivers verified test results back to the chart." },
  { roles: ["lab_tech"], match: /legacy report upload|upload report/i, title: "Report Upload", use: "Upload diagnostic PDFs/images and extract structured summaries.", role: "Laboratory — Publishes finalized reports directly to the patient's records." },
  { roles: ["lab_tech"], match: /completed reports|history/i, title: "Completed Reports", use: "Audit previously uploaded and finalized laboratory reports.", role: "Laboratory — Provides a traceable record of released diagnostics." },

  // Pharmacist
  { roles: ["pharmacist"], match: /queue & dispensing|orders queue/i, title: "Queue & Dispensing", use: "View claimed digital orders and external prescriptions ready to dispense.", role: "Pharmacist — Core fulfillment workspace tracking prescribed vs. dispensed units." },
  { roles: ["pharmacist"], match: /verify a prescription|qr token/i, title: "QR Prescription Verification", use: "Validate a patient's Vritan QR token or link and claim it into the queue.", role: "Pharmacist — Prevents tampering, expired codes, or duplicate dispensing." },
  { roles: ["pharmacist"], match: /substitution requests|substitutions/i, title: "Substitution Requests", use: "Approve or reject patient-consented equivalent brand swap requests.", role: "Pharmacist — Authorizes safe generic/brand substitutions before dispensing." },
  { roles: ["pharmacist"], match: /inventory batches|inventory/i, title: "Inventory Batches", use: "Record incoming medicine lots with batch numbers and expiry dates.", role: "Pharmacist — Tracks unexpired stock available for order fulfillment." },
  { roles: ["pharmacist"], match: /manual prescription|manual rx/i, title: "Manual Prescription Entry", use: "Log external paper or clinic prescriptions for pharmacist review.", role: "Pharmacist — Brings non-digital prescriptions into the tracked queue." },

  // Government Authority
  { roles: ["government_authority"], match: /^overview$|public health overview/i, title: "Public Health Overview", use: "View executive KPIs, switch datasets, and export CSV/JSON reports.", role: "Government Authority — High-level anonymized surveillance command center." },
  { roles: ["government_authority"], match: /geo surveillance|geographical surveillance/i, title: "Geographical Surveillance", use: "Explore the India choropleth map and drill down from State to Locality.", role: "Government Authority — Separates Residence, Treatment, and Exposure clusters with k >= 5 privacy." },
  { roles: ["government_authority"], match: /trends & forecasts|temporal disease/i, title: "Trends & Forecasts", use: "Play back temporal progression, check disease thresholds, and view forecasts.", role: "Government Authority — Separates confirmed counts from statistical projections." },
  { roles: ["government_authority"], match: /outbreak response/i, title: "Outbreak Response", use: "Investigate threshold alerts, assign officers, and record human verification.", role: "Government Authority — Enforces human verification before any outbreak declaration." },
  { roles: ["government_authority"], match: /resources & facilities/i, title: "Resources & Facilities", use: "Monitor verified branches, clinicians, lab demand, and pharmacy stock.", role: "Government Authority — Assesses regional healthcare capacity and reporting facilities." },
  { roles: ["government_authority"], match: /export csv|json/i, title: "Surveillance Report Export", use: "Download anonymized aggregate surveillance data in CSV or JSON format.", role: "Government Authority — Supports offline public health reporting." },

  // Admin
  { roles: ["admin"], match: /registration|verification|governance|accounts|audit|integrity/i, title: "Governance & Verification", use: "Review stakeholder applications, verify credentials, and audit system logs.", role: "Platform Admin — Gates verified access before doctors, labs, pharmacies, or officials go live." },
];

function extractLabel(el) {
  const heading = el.matches("h1,h2,h3,button,a,select,input")
    ? null
    : el.querySelector("h1,h2,h3,legend");
  const raw =
    el.getAttribute("aria-label") ||
    heading?.textContent ||
    el.getAttribute("placeholder") ||
    el.textContent ||
    "";
  return raw.replace(/\s+/g, " ").trim().slice(0, 90);
}

function describeElement(el, roleId) {
  const label = extractLabel(el);
  if (!label) return null;

  const matched = HINTS.find(
    (h) => h.roles.includes(roleId) && h.match.test(label)
  );
  if (matched) return matched;

  const roleName = ROLE_LABELS[roleId] || "Stakeholder";
  if (el.closest("aside, nav")) {
    return {
      title: label,
      use: `Navigate to the ${label} section.`,
      role: `${roleName} — Switches workspace view within this portal.`,
    };
  }
  if (el.matches("button")) {
    return {
      title: label,
      use: `Trigger the "${label}" action in this workspace.`,
      role: `${roleName} — Updates fictional demo state in browser memory.`,
    };
  }
  if (el.matches("select, input")) {
    return {
      title: label,
      use: `Filter or enter "${label}" data.`,
      role: `${roleName} — Controls the current view or form submission.`,
    };
  }
  return {
    title: label,
    use: `Displays ${label} information and controls.`,
    role: `${roleName} — Part of the ${roleName.toLowerCase()} operational workflow.`,
  };
}

export default function DemoHoverGuide({ roleId, enabled }) {
  const [tip, setTip] = useState(null);

  useEffect(() => {
    if (!enabled) {
      return undefined;
    }

    const portal = document.querySelector(".portal");
    if (!portal) return undefined;

    let raf = 0;

    const updateFromTarget = (target) => {
      if (!(target instanceof Element)) {
        setTip(null);
        return;
      }
      const candidate = target.closest(
        "main button, main a, main select, main input, main section, main header, main form, main table"
      );
      if (!candidate || !portal.contains(candidate) || candidate.closest("aside")) {
        setTip(null);
        return;
      }
      const info = describeElement(candidate, roleId);
      if (!info) {
        setTip(null);
        return;
      }
      const rect = candidate.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;
      const width = Math.min(320, vw - 24);
      const left = Math.max(12, Math.min(rect.left, vw - width - 12));
      const showBelow = rect.bottom + 120 < vh;
      const top = showBelow
        ? Math.min(rect.bottom + 8, vh - 120)
        : Math.max(56, rect.top - 108);

      setTip({ ...info, left, top, width, roleLabel: ROLE_LABELS[roleId] || roleId });
    };

    const onOver = (e) => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => updateFromTarget(e.target));
    };
    const onLeave = () => {
      cancelAnimationFrame(raf);
      setTip(null);
    };

    portal.addEventListener("mouseover", onOver);
    portal.addEventListener("focusin", onOver);
    portal.addEventListener("mouseleave", onLeave);

    return () => {
      cancelAnimationFrame(raf);
      portal.removeEventListener("mouseover", onOver);
      portal.removeEventListener("focusin", onOver);
      portal.removeEventListener("mouseleave", onLeave);
    };
  }, [roleId, enabled]);

  if (!enabled || !tip) return null;

  return (
    <div
      role="tooltip"
      className="demo-hover-tip"
      style={{ left: `${tip.left}px`, top: `${tip.top}px`, width: `${tip.width}px` }}
    >
      <div className="demo-hover-tip-head">
        <span className="demo-hover-tip-badge">{tip.roleLabel}</span>
        <strong>{tip.title}</strong>
      </div>
      <p>
        <b>Use:</b> {tip.use}
      </p>
      <p>
        <b>Role:</b> {tip.role}
      </p>
    </div>
  );
}
