import PrescriptionQr from "./PrescriptionQr";
import ExtractionEvidence from "./ExtractionEvidence";
import MedicineAlternativesPanel from "./MedicineAlternativesPanel";
import Modal from "./ui/Modal";
import { useEffect, useState } from "react";
import { prescriptionsApi } from "../api/prescriptions";
import { describeManualReview, recordsApi } from "../api/records";

function formatDateLong(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

// Document type icons and display names from AI pipeline
const DOCUMENT_TYPE_INFO = {
  prescription: { icon: "💊", display: "Prescription", label: "Rx", color: "bg-blue-50 text-blue-700 border-blue-100" },
  blood_report: { icon: "🩸", display: "Blood Report", label: "Report", color: "bg-red-50 text-red-700 border-red-100" },
  lab_report: { icon: "🧪", display: "Lab Report", label: "Report", color: "bg-teal-50 text-teal-700 border-teal-100" },
  xray: { icon: "🩻", display: "X-Ray", label: "Scan", color: "bg-indigo-50 text-indigo-700 border-indigo-100" },
  mri: { icon: "🧠", display: "MRI", label: "Scan", color: "bg-purple-50 text-purple-700 border-purple-100" },
  ct_scan: { icon: "🫀", display: "CT Scan", label: "Scan", color: "bg-fuchsia-50 text-fuchsia-700 border-fuchsia-100" },
  ecg_report: { icon: "❤️", display: "ECG", label: "Report", color: "bg-rose-50 text-rose-700 border-rose-100" },
  ultrasound_report: { icon: "🔍", display: "Ultrasound", label: "Scan", color: "bg-cyan-50 text-cyan-700 border-cyan-100" },
  medical_certificate: { icon: "📄", display: "Certificate", label: "Doc", color: "bg-slate-50 text-slate-700 border-slate-100" },
  hospital_bill: { icon: "🧾", display: "Bill", label: "Bill", color: "bg-amber-50 text-amber-700 border-amber-100" },
  insurance_document: { icon: "🛡", display: "Insurance", label: "Doc", color: "bg-emerald-50 text-emerald-700 border-emerald-100" },
  vaccination_record: { icon: "💉", display: "Vaccination", label: "Record", color: "bg-emerald-50 text-emerald-700 border-emerald-100" },
  discharge_summary: { icon: "🏥", display: "Discharge Summary", label: "Summary", color: "bg-orange-50 text-orange-700 border-orange-100" },
  referral_letter: { icon: "✉️", display: "Referral", label: "Letter", color: "bg-sky-50 text-sky-700 border-sky-100" },
  general_medical_report: { icon: "📋", display: "Medical Report", label: "Report", color: "bg-slate-50 text-slate-700 border-slate-100" },
  other_medical_document: { icon: "📁", display: "Other", label: "Doc", color: "bg-slate-50 text-slate-700 border-slate-100" },
  unknown: { icon: "❓", display: "Unknown", label: "Doc", color: "bg-slate-50 text-slate-700 border-slate-100" },
};

function getDocumentTypeInfo(documentType) {
  if (!documentType) return DOCUMENT_TYPE_INFO.unknown;
  const key = documentType.toLowerCase().replace(/-/g, "_");
  return DOCUMENT_TYPE_INFO[key] || DOCUMENT_TYPE_INFO.unknown;
}

function HighlightText({ text, query }) {
  const value = String(text || "");
  const term = String(query || "").trim();
  if (!term) return value;

  const index = value.toLowerCase().indexOf(term.toLowerCase());
  if (index === -1) return value;

  return (
    <>
      {value.slice(0, index)}
      <mark className="bg-yellow-200 text-yellow-900 px-0.5 rounded">{value.slice(index, index + term.length)}</mark>
      {value.slice(index + term.length)}
    </>
  );
}

const REL_BADGE = {
  required: { label: "Required", cls: "bg-slate-100 text-slate-700 border-slate-200" },
  alternative_option: { label: "OR Option", cls: "bg-indigo-100 text-indigo-800 border-indigo-200" },
  conditional: { label: "Conditional / SOS", cls: "bg-amber-100 text-amber-800 border-amber-200" },
  optional: { label: "Optional", cls: "bg-teal-100 text-teal-800 border-teal-200" },
  uncertain: { label: "Uncertain", cls: "bg-rose-100 text-rose-800 border-rose-200" },
};

// Structured medicine row showing separate clinical fields & uncertainty
function CompactMedicineRow({ medicine, searchQuery = "", detailed = false }) {
  const isUnverified = medicine.requires_manual_review === true || medicine.unverified === true || medicine.validation_reason === "manual_review";
  const name = medicine.name || "Unknown Medicine";
  const rel = REL_BADGE[medicine.relationship_type] || REL_BADGE.required;

  const strengthText = medicine.strength || medicine.dosage || "";
  const routeText = medicine.route || "";
  const freqText = medicine.frequency || "";
  const durText = medicine.duration || "";
  const formText = medicine.formulation || medicine.dosage_form || "";

  return (
    <div className={`flex flex-col py-1.5 ${detailed ? "border-b border-slate-100 last:border-0" : ""}`}>
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span
          className={`shrink-0 w-2 h-2 rounded-full ${isUnverified ? "bg-amber-500" : "bg-emerald-500"}`}
          title={isUnverified ? "Requires review against original" : "Extracted"}
        />
        <span className="font-bold text-slate-900">
          <HighlightText text={name} query={searchQuery} />
        </span>
        {medicine.relationship_type && medicine.relationship_type !== "required" && (
          <span className={`px-1.5 py-0.5 rounded border text-[10px] font-bold ${rel.cls}`}>
            {rel.label}
          </span>
        )}
        {strengthText && (
          <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-700 text-[10px] font-semibold">
            Strength: <HighlightText text={strengthText} query={searchQuery} />
          </span>
        )}
        {formText && (
          <span className="px-1.5 py-0.5 rounded bg-blue-50 border border-blue-100 text-blue-800 text-[10px] font-semibold">
            {formText}
          </span>
        )}
        <span
          className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold ${
            routeText
              ? "bg-white border-slate-200 text-slate-700"
              : "bg-amber-50 border-amber-200 text-amber-800"
          }`}
        >
          Route: {routeText || "Missing (review)"}
        </span>
        {freqText && (
          <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-700 text-[10px] font-semibold">
            Freq: {freqText}
          </span>
        )}
        {durText && (
          <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-slate-700 text-[10px] font-semibold">
            Dur: {durText}
          </span>
        )}
      </div>
      {detailed && medicine.instructions && (
        <div className="ml-4 mt-0.5 text-[10px] sm:text-xs text-slate-500 italic">
          <HighlightText text={medicine.instructions} query={searchQuery} />
        </div>
      )}
    </div>
  );
}

function renderGroupedMedicines(medicineSubset, searchQuery, recordId) {
  const orGroups = new Map();
  const standalone = [];
  medicineSubset.forEach((med, idx) => {
    if (med.relationship_type === "alternative_option") {
      const gid = med.treatment_group_id || "alt-group-1";
      if (!orGroups.has(gid)) orGroups.set(gid, []);
      orGroups.get(gid).push({ med, idx });
    } else {
      standalone.push({ med, idx });
    }
  });

  return (
    <div className="space-y-2">
      {Array.from(orGroups.entries()).map(([gid, entries]) => (
        <div key={`${recordId}-${gid}`} className="rounded-lg border border-indigo-200 bg-indigo-50/50 p-2.5 space-y-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] font-bold text-indigo-900">
            <span>Alternative Treatment Options (OR)</span>
            <span className="text-[10px] font-semibold bg-indigo-100 px-2 py-0.5 rounded">
              Choose ONE with your doctor — do NOT take together
            </span>
          </div>
          {entries.map(({ med, idx }, optIdx) => (
            <div key={`${recordId}-or-${idx}`}>
              {optIdx > 0 && (
                <div className="my-1 flex items-center gap-2">
                  <div className="h-px flex-1 bg-indigo-200" />
                  <span className="text-[10px] font-extrabold uppercase tracking-wider text-indigo-700">OR</span>
                  <div className="h-px flex-1 bg-indigo-200" />
                </div>
              )}
              <CompactMedicineRow medicine={med} searchQuery={searchQuery} />
            </div>
          ))}
        </div>
      ))}

      {standalone.length > 0 && (
        <div className="flex flex-col gap-0.5">
          {standalone.map(({ med, idx }) => (
            <CompactMedicineRow key={`${recordId}-med-${idx}`} medicine={med} searchQuery={searchQuery} />
          ))}
        </div>
      )}
    </div>
  );
}

function MedicalRecordCard(props) {
  return props.record ? <MedicalRecordContent {...props} /> : null;
}

function MedicalRecordContent({
  record,
  searchQuery = "",
  onView,
  onDelete,
  onRetryExtraction,
  onRefresh,
  viewing = false,
  deleting = false,
  retrying = false,
  showDelete = false,
  allowQr = false,
}) {
  const [isGenerating, setIsGenerating] = useState(false);
  const [isRevoking, setIsRevoking] = useState(false);
  const [showQrModal, setShowQrModal] = useState(false);
  const [showReviewModal, setShowReviewModal] = useState(false);
  const [showAlternativesModal, setShowAlternativesModal] = useState(false);
  const [copySuccess, setCopySuccess] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const [showMoreMenu, setShowMoreMenu] = useState(false);
  const [retryAttested, setRetryAttested] = useState(false);
  const needsSyntheticAttestation = String(record?.validation_errors || "").toLowerCase().includes("unapproved_document");

  // Side-by-side review modal state
  const [previewState, setPreviewState] = useState({ loading: false, url: "", mimeType: "", error: "" });
  const [reviewMedicines, setReviewMedicines] = useState([]);
  const [reviewIssueDate, setReviewIssueDate] = useState("");
  const [reviewConsultDate, setReviewConsultDate] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [reviewSaving, setReviewSaving] = useState(false);
  const [reviewError, setReviewError] = useState("");

  const [qrUpdate, setQrUpdate] = useState(null);
  const currentUpdate =
    qrUpdate &&
    qrUpdate.id === record.id &&
    qrUpdate.originalStatus === record.qr_status &&
    qrUpdate.originalToken === record.qr_verification_id
      ? qrUpdate
      : null;
  const localQrStatus = currentUpdate ? currentUpdate.status : record.qr_status;
  const localQrVerificationId = currentUpdate ? currentUpdate.token : record.qr_verification_id;

  function updateQr(status, token) {
    setQrUpdate({ id: record.id, originalStatus: record.qr_status, originalToken: record.qr_verification_id, status, token });
  }

  let structured = {};
  if (record.ai_structured_data) {
    if (typeof record.ai_structured_data === "object") {
      structured = record.ai_structured_data;
    } else if (typeof record.ai_structured_data === "string") {
      try {
        structured = JSON.parse(record.ai_structured_data) || {};
      } catch {
        structured = {};
      }
    }
  }

  let docDisplayName = record?.doctor_name || structured?.doctor_name || "";
  let hospDisplayName = record?.hospital_name || structured?.hospital || "";

  if (structured?.doctor_or_hospital) {
    const parts = structured.doctor_or_hospital.split(" - ");
    if (parts.length > 1) {
      if (!docDisplayName) docDisplayName = parts[0].trim();
      if (!hospDisplayName) hospDisplayName = parts[1].trim();
    } else {
      if (!docDisplayName) docDisplayName = structured.doctor_or_hospital.trim();
    }
  }

  const documentType = record?.document_type || structured?.document_type || "unknown";
  const docTypeInfo = getDocumentTypeInfo(documentType);
  const evidence = structured?.extraction_evidence;

  const medicines = Array.isArray(record?.detected_medicines)
    ? record.detected_medicines
    : typeof record?.detected_medicines === "string"
    ? (() => {
        try {
          const parsed = JSON.parse(record.detected_medicines);
          return Array.isArray(parsed) ? parsed : [];
        } catch {
          return [];
        }
      })()
    : [];

  const conditions = Array.isArray(record?.probable_conditions)
    ? record.probable_conditions
    : typeof record?.probable_conditions === "string"
    ? (() => {
        try {
          const parsed = JSON.parse(record.probable_conditions);
          return Array.isArray(parsed) ? parsed : [];
        } catch {
          return [];
        }
      })()
    : [];

  const isPrescription = documentType.toLowerCase() === "prescription" || record.record_type.toLowerCase() === "prescription";
  const needsManualReview = record.ai_status === "MANUAL_REVIEW_REQUIRED";
  const isDigital = record.file_url?.includes("/prescriptions/");
  const isPatientConfirmed = Boolean(record.patient_confirmed || evidence?.review_status === "patient_confirmed");
  const isDoctorApproved = Boolean(isDigital || record.clinical_verification_status === "doctor_approved" || record.clinical_verification_status === "clinician_verified");
  const isDispensable = Boolean(record.dispensable && isDigital);

  // Separate Dates (NEVER silently use uploaded_at as prescription issue date!)
  const issueDateVal = record.prescription_issue_date || structured?.prescription_issue_date || null;
  const issueDateStatus = record.prescription_date_status || structured?.prescription_date_status || (issueDateVal ? "extracted" : "missing");
  const consultDateVal = record.consultation_date || structured?.consultation_date || null;
  const extractionDateVal = record.extraction_date || structured?.extraction_date || null;
  const lastModifiedVal = record.last_modified_at || null;

  const issueDateLabel = issueDateVal && !["requires_review", "missing"].includes(issueDateStatus)
    ? formatDateLong(issueDateVal)
    : isPrescription
    ? "Prescription date requires review."
    : formatDateLong(record.uploaded_at);

  const unverifiedCount = isPrescription
    ? medicines.filter(
        (m) => m.requires_manual_review === true || m.unverified === true || m.validation_reason === "manual_review"
      ).length
    : 0;
  const verifiedCount = medicines.length - unverifiedCount;

  const qrUrl = new URL("/rx/" + encodeURIComponent(localQrVerificationId), window.location.origin).href;

  // Load original file preview when review modal opens
  useEffect(() => {
    if (!showReviewModal || !record?.file_url || isDigital) return undefined;
    let active = true;
    let createdUrl = "";
    setPreviewState({ loading: true, url: "", mimeType: "", error: "" });
    recordsApi
      .getRecordPreview(record.file_url)
      .then((blob) => {
        if (!active) return;
        createdUrl = window.URL.createObjectURL(blob);
        setPreviewState({ loading: false, url: createdUrl, mimeType: blob.type || "", error: "" });
      })
      .catch((err) => {
        if (!active) return;
        setPreviewState({ loading: false, url: "", mimeType: "", error: err?.message || "Could not load original source file." });
      });
    return () => {
      active = false;
      if (createdUrl) window.URL.revokeObjectURL(createdUrl);
    };
  }, [showReviewModal, record?.file_url, isDigital]);

  const openReviewModal = () => {
    setReviewError("");
    setReviewNote("");
    setReviewIssueDate(issueDateVal ? String(issueDateVal).slice(0, 10) : "");
    setReviewConsultDate(consultDateVal ? String(consultDateVal).slice(0, 10) : "");
    setReviewMedicines(
      medicines.length > 0
        ? medicines.map((m) => ({
            name: m.name || "",
            active_ingredient: m.active_ingredient || "",
            strength: m.strength || m.dosage || "",
            dosage: m.dosage || "",
            route: m.route || "",
            frequency: m.frequency || "",
            duration: m.duration || "",
            dosage_form: m.dosage_form || "",
            formulation: m.formulation || "",
            instructions: m.instructions || "",
            relationship_type: m.relationship_type || "required",
            treatment_group_id: m.treatment_group_id || "",
          }))
        : [
            {
              name: "",
              active_ingredient: "",
              strength: "",
              dosage: "",
              route: "",
              frequency: "",
              duration: "",
              dosage_form: "",
              formulation: "",
              instructions: "",
              relationship_type: "required",
              treatment_group_id: "",
            },
          ]
    );
    setShowReviewModal(true);
  };

  const handleSaveReview = async (e) => {
    e.preventDefault();
    const cleanedMeds = reviewMedicines
      .filter((m) => m.name.trim())
      .map((m) => ({
        name: m.name.trim(),
        active_ingredient: m.active_ingredient.trim() || null,
        strength: m.strength.trim() || null,
        dosage: m.dosage.trim() || null,
        route: m.route.trim() || null,
        frequency: m.frequency.trim() || null,
        duration: m.duration.trim() || null,
        dosage_form: m.dosage_form.trim() || null,
        formulation: m.formulation.trim() || null,
        instructions: m.instructions.trim() || null,
        relationship_type: m.relationship_type || "required",
        treatment_group_id: m.treatment_group_id.trim() || null,
      }));
    if (cleanedMeds.length === 0 && !reviewIssueDate.trim()) {
      setReviewError("Enter at least one medicine or a valid prescription issue date.");
      return;
    }
    setReviewSaving(true);
    setReviewError("");
    try {
      await recordsApi.reviewExtraction(record.id, {
        revision: evidence?.revision ?? 0,
        fields: [],
        medicines: cleanedMeds.length > 0 ? cleanedMeds : undefined,
        prescription_issue_date: reviewIssueDate.trim() || null,
        consultation_date: reviewConsultDate.trim() || null,
        review_note: reviewNote.trim() || undefined,
      });
      setShowReviewModal(false);
      await onRefresh?.();
    } catch (err) {
      setReviewError(err?.message || "Failed to save transcription review.");
    } finally {
      setReviewSaving(false);
    }
  };

  const handleGenerateQR = async (e) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    setIsGenerating(true);
    try {
      const payload = isDigital ? { prescription_id: record.id } : { medical_record_id: record.id };
      const response = await prescriptionsApi.generateQR(payload);
      updateQr(response.status, response.verification_id);
      if (onRefresh) onRefresh();
    } catch (err) {
      const msg = err.response?.data?.detail || err.message || "Unable to generate prescription QR. Please try again.";
      alert(msg);
    } finally {
      setIsGenerating(false);
    }
  };

  const handleRevokeQR = async (e) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (!window.confirm("Are you sure you want to revoke this prescription's verification QR code? This action cannot be undone.")) {
      return;
    }
    setIsRevoking(true);
    try {
      await prescriptionsApi.revokeQR({ verification_id: localQrVerificationId });
      updateQr("revoked", null);
      if (onRefresh) onRefresh();
    } catch (err) {
      alert(err.message || "Failed to revoke QR");
    } finally {
      setIsRevoking(false);
    }
  };

  const handleShare = async (e) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    const shareData = {
      title: "Vritan Prescription Verification",
      text: "Verify this prescription authenticity on Vritan secure audits.",
      url: qrUrl,
    };
    if (navigator.share && navigator.canShare && navigator.canShare(shareData)) {
      try {
        await navigator.share(shareData);
        return;
      } catch {
        // Fallback to clipboard
      }
    }
    navigator.clipboard.writeText(qrUrl);
    setCopySuccess(true);
    setTimeout(() => setCopySuccess(false), 2000);
  };

  const getHeaderTitle = () => {
    let cond = record.condition || structured?.condition || "";
    if (!cond && conditions.length > 0) cond = conditions[0];
    if (!cond && structured?.diagnosis) cond = structured.diagnosis;

    if (cond) {
      const cleanCondition = cond.replace("Possible related condition:", "").replace("Possible condition:", "").trim();
      if (cleanCondition && cleanCondition.toLowerCase() !== "unknown" && cleanCondition.toLowerCase() !== "not detected") {
        return isPrescription ? `Prescription — ${cleanCondition}` : cleanCondition;
      }
    }

    const docName = docDisplayName || structured?.doctor_or_hospital;
    if (docName && docName.toLowerCase() !== "unknown" && docName.toLowerCase() !== "not detected") {
      return isPrescription ? `Prescription — ${docName}` : docName;
    }

    return isPrescription ? "Prescription" : record.display_title || record.original_filename;
  };

  const headerTitle = getHeaderTitle();
  const cleanDocName = docDisplayName || "Unknown Doctor";
  const cleanHospName = hospDisplayName ? ` · ${hospDisplayName}` : "";
  const titleIncludesDoctor = headerTitle.includes(cleanDocName);
  const subtitleDoc = titleIncludesDoctor ? "" : ` · ${cleanDocName}`;
  const headerSubtitle = `${issueDateLabel}${subtitleDoc}${cleanHospName}`;

  const renderPrimaryQRButton = () => {
    if (!isPrescription || !allowQr || needsManualReview) return null;

    if (localQrStatus === "active") {
      return (
        <button
          type="button"
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            setShowQrModal(true);
          }}
          className="inline-flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100 transition-colors min-h-[34px]"
        >
          View QR
        </button>
      );
    }

    if (localQrStatus === "used") {
      return (
        <span className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600">
          Already dispensed
        </span>
      );
    }

    if (["revoked", "expired"].includes(localQrStatus)) {
      return (
        <button
          type="button"
          onClick={handleGenerateQR}
          disabled={isGenerating}
          className="inline-flex items-center gap-1 rounded-lg bg-blue-600 hover:bg-blue-700 px-2.5 py-1.5 text-xs font-semibold text-white transition-colors disabled:opacity-50 min-h-[34px]"
        >
          {isGenerating ? "Generating..." : "Generate New QR"}
        </button>
      );
    }

    if (!isDigital && unverifiedCount > 0) {
      return null;
    }

    return (
      <button
        type="button"
        onClick={handleGenerateQR}
        disabled={isGenerating}
        className="inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-xs font-semibold text-blue-700 hover:bg-blue-100 transition-colors disabled:opacity-50 min-h-[34px]"
      >
        {isGenerating ? "Generating..." : isDispensable ? "Generate Dispensing QR" : "Generate Document-Sharing QR"}
      </button>
    );
  };

  const compactMedicines = medicines.slice(0, 2);
  const hiddenCompactMeds = Math.max(0, medicines.length - compactMedicines.length);
  const qrActive = isPrescription && allowQr && !needsManualReview && localQrStatus === "active";
  const hasMoreActions = Boolean(
    (isPrescription && !isDigital && !record.laboratory_id && onRetryExtraction) ||
    isPrescription ||
    (onRetryExtraction && !isDigital && !record.laboratory_id) ||
    qrActive ||
    showDelete
  );

  return (
    <div className="med-timeline-item">
      <div className="med-timeline-dot" aria-hidden="true" />
      <article
        data-record-reference={record.file_url}
        className="med-card min-w-0 max-w-full transition-all duration-200 hover:shadow-sm bg-white border border-slate-200 rounded-xl p-2.5 sm:p-3.5"
      >
        {/* Compact Header */}
        <div className="min-w-0">
          <h3 className="text-sm sm:text-[15px] font-bold text-slate-900 leading-snug break-words">
            <HighlightText text={headerTitle} query={searchQuery} />
          </h3>
          <p className="text-[11px] sm:text-xs font-medium text-slate-600 mt-0.5 break-words">
            {headerSubtitle}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center gap-1 text-[10px] font-semibold">
            {isDoctorApproved ? (
              <span className="rounded border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-emerald-800">
                Doctor-Approved
              </span>
            ) : isPatientConfirmed ? (
              <span className="rounded border border-blue-200 bg-blue-50 px-1.5 py-0.5 text-blue-800">
                Patient-Confirmed (Not Doctor-Approved)
              </span>
            ) : isPrescription ? (
              <span className="rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-amber-900">
                {needsManualReview ? "Manual Review Required" : "Unverified Extraction"}
              </span>
            ) : null}

            <span className={`px-1.5 py-0.5 rounded border uppercase ${isPrescription ? "bg-blue-50 text-blue-700 border-blue-100" : docTypeInfo.color}`}>
              {isPrescription ? "Rx" : docTypeInfo.label}
            </span>
            {typeof evidence?.score === "number" && (
              <span className="px-1.5 py-0.5 rounded border bg-slate-50 text-slate-700 border-slate-200">
                Evidence {evidence.score.toFixed(1)}/100
              </span>
            )}
            {isPrescription && medicines.length > 0 && (
              <span className="px-1.5 py-0.5 rounded border bg-slate-50 text-slate-700 border-slate-200">
                {medicines.length} {medicines.length === 1 ? "Med" : "Meds"}
              </span>
            )}
            {qrActive && (
              <span className="px-1.5 py-0.5 rounded border border-emerald-200 bg-emerald-50 text-emerald-700">
                {isDispensable ? "QR Active" : "Sharing QR"}
              </span>
            )}
            {isPrescription && allowQr && !needsManualReview && ["revoked", "expired"].includes(localQrStatus) && (
              <span className="px-1.5 py-0.5 rounded border border-red-200 bg-red-50 text-red-700">
                QR Revoked
              </span>
            )}
          </div>
        </div>

        {/* Concise Medicine or Document Summary (Collapsed Default) */}
        {isPrescription && medicines.length > 0 && !showDetails && (
          <div className="mt-2 rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 py-1.5 text-xs text-slate-700 space-y-1">
            {compactMedicines.map((med, idx) => {
              const parts = [med.strength || med.dosage, med.frequency, med.duration].filter(Boolean);
              return (
                <div key={idx} className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 leading-snug">
                  <span className="font-semibold text-slate-900 break-words">{med.name || "Unknown Medicine"}</span>
                  {parts.length > 0 && (
                    <span className="text-[11px] text-slate-600 break-words">{parts.join(" · ")}</span>
                  )}
                </div>
              );
            })}
            {hiddenCompactMeds > 0 && (
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setShowDetails(true);
                }}
                className="text-[11px] font-semibold text-blue-700 hover:underline"
              >
                +{hiddenCompactMeds} more {hiddenCompactMeds === 1 ? "medicine" : "medicines"}
              </button>
            )}
          </div>
        )}

        {!isPrescription && record.ai_summary && !showDetails && (
          <p className="mt-2 text-xs text-slate-600 line-clamp-2 break-words">
            {record.ai_summary}
          </p>
        )}

        {/* Important Warnings & Required Confirmation Controls (Always Visible) */}
        {(needsManualReview || record.ai_status === "AI_PROVIDER_UNAVAILABLE" || record.ai_status === "AI_PARSE_ERROR") && (
          <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50/80 px-2.5 py-1.5 text-[11px] text-amber-900 space-y-1.5">
            <p className="leading-snug">{describeManualReview(record)}</p>
            {needsSyntheticAttestation && onRetryExtraction && !isDigital && !record.laboratory_id && (
              <label className="flex items-start gap-2 rounded border border-emerald-200 bg-emerald-50 px-2 py-1.5 text-[11px] text-emerald-900 cursor-pointer">
                <input
                  type="checkbox"
                  checked={retryAttested}
                  disabled={retrying}
                  onChange={(e) => setRetryAttested(e.target.checked)}
                  className="mt-0.5 shrink-0"
                />
                <span>
                  I confirm this document is synthetic or properly de-identified for OCR.Space + Gemini AI, then use <strong>More Actions → Retry Extraction</strong>.
                </span>
              </label>
            )}
          </div>
        )}

        {isPrescription && allowQr && !needsManualReview && !isDigital && unverifiedCount > 0 && localQrStatus !== "active" && localQrStatus !== "used" && (
          <p className="mt-1.5 text-[11px] font-medium text-amber-800 bg-amber-50 border border-amber-200 px-2 py-1 rounded">
            Unverified extraction — review details before sharing QR (never authorizes dispensing)
          </p>
        )}

        {/* Expandable Details Section (Progressive Disclosure) */}
        {showDetails && (
          <div className="mt-2.5 space-y-2 border-t border-slate-100 pt-2.5">
            {isPrescription && (
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-600 bg-slate-50 border border-slate-100 rounded-lg px-2.5 py-1.5">
                <span>
                  <strong className="text-slate-700">Prescription Date:</strong>{" "}
                  <span className={!issueDateVal || issueDateStatus === "requires_review" ? "text-amber-800 font-semibold" : ""}>
                    {issueDateVal && issueDateStatus !== "requires_review" ? formatDateLong(issueDateVal) : "Prescription date requires review."}
                  </span>
                </span>
                {consultDateVal && (
                  <span>
                    <strong className="text-slate-700">Consultation:</strong> {formatDateLong(consultDateVal)}
                  </span>
                )}
                <span>
                  <strong className="text-slate-700">Uploaded:</strong> {formatDateLong(record.uploaded_at)}
                </span>
                {extractionDateVal && (
                  <span>
                    <strong className="text-slate-700">Extracted:</strong> {formatDateLong(extractionDateVal)}
                  </span>
                )}
                {lastModifiedVal && (
                  <span>
                    <strong className="text-slate-700">Last Modified:</strong> {formatDateLong(lastModifiedVal)}
                  </span>
                )}
              </div>
            )}

            {!isPrescription && (
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-600 bg-slate-50 border border-slate-100 rounded-lg px-2.5 py-1.5">
                <span>
                  <strong className="text-slate-700">Uploaded:</strong> {formatDateLong(record.uploaded_at)}
                </span>
                {extractionDateVal && (
                  <span>
                    <strong className="text-slate-700">Extracted:</strong> {formatDateLong(extractionDateVal)}
                  </span>
                )}
                {record.ai_summary && (
                  <p className="w-full text-slate-700 mt-1">{record.ai_summary}</p>
                )}
              </div>
            )}

            {isPrescription && medicines.length > 0 && (
              <div className="bg-slate-50/60 border border-slate-200 rounded-lg p-2.5">
                <div className="flex items-center justify-between text-[11px] mb-1.5">
                  <span className="font-bold text-slate-600">
                    {medicines.length} medicines ({verifiedCount} extracted, {unverifiedCount} require review)
                  </span>
                </div>
                {renderGroupedMedicines(medicines, searchQuery, record.id)}
              </div>
            )}
          </div>
        )}

        {/* Primary Actions Bar + More Actions Menu */}
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 pt-2 border-t border-slate-100 text-xs">
          <button
            type="button"
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onView(record);
            }}
            disabled={viewing}
            className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50 transition-colors min-h-[34px]"
          >
            {viewing ? "Opening..." : "View Original"}
          </button>

          {renderPrimaryQRButton()}

          <button
            type="button"
            aria-expanded={showDetails}
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              setShowDetails((prev) => !prev);
            }}
            className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 font-semibold text-slate-700 hover:bg-slate-100 transition-colors min-h-[34px]"
          >
            {showDetails ? "Hide Details" : "View Details"}
          </button>

          {hasMoreActions && (
            <div className="relative ml-auto">
              <button
                type="button"
                aria-expanded={showMoreMenu}
                aria-haspopup="menu"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setShowMoreMenu((prev) => !prev);
                }}
                className="inline-flex items-center rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 font-semibold text-slate-700 hover:bg-slate-50 transition-colors min-h-[34px]"
              >
                More Actions ▾
              </button>
              {showMoreMenu && (
                <div
                  role="menu"
                  className="absolute right-0 z-30 mt-1 w-52 rounded-xl border border-slate-200 bg-white py-1 shadow-lg text-xs"
                >
                  {isPrescription && !isDigital && !record.laboratory_id && onRetryExtraction && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setShowMoreMenu(false);
                        openReviewModal();
                      }}
                      className="block w-full px-3 py-2 text-left font-medium text-indigo-800 hover:bg-indigo-50"
                    >
                      Review &amp; Correct
                    </button>
                  )}
                  {isPrescription && (
                    <button
                      type="button"
                      role="menuitem"
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setShowMoreMenu(false);
                        setShowAlternativesModal(true);
                      }}
                      className="block w-full px-3 py-2 text-left font-medium text-emerald-700 hover:bg-emerald-50"
                    >
                      Find Affordable Alternatives
                    </button>
                  )}
                  {onRetryExtraction && !isDigital && !record.laboratory_id && (
                    <button
                      type="button"
                      role="menuitem"
                      disabled={retrying}
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setShowMoreMenu(false);
                        onRetryExtraction(record, retryAttested);
                      }}
                      className="block w-full px-3 py-2 text-left font-medium text-blue-700 hover:bg-blue-50 disabled:opacity-50"
                    >
                      {retrying ? "Retrying..." : "Retry Extraction"}
                    </button>
                  )}
                  {qrActive && (
                    <>
                      <button
                        type="button"
                        role="menuitem"
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setShowMoreMenu(false);
                          handleShare();
                        }}
                        className="block w-full px-3 py-2 text-left font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Share QR
                      </button>
                      <button
                        type="button"
                        role="menuitem"
                        disabled={isRevoking}
                        onClick={(e) => {
                          e.preventDefault();
                          e.stopPropagation();
                          setShowMoreMenu(false);
                          handleRevokeQR();
                        }}
                        className="block w-full px-3 py-2 text-left font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
                      >
                        {isRevoking ? "Revoking..." : "Revoke QR"}
                      </button>
                    </>
                  )}
                  {showDelete && (
                    <button
                      type="button"
                      role="menuitem"
                      disabled={deleting}
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        setShowMoreMenu(false);
                        onDelete(record);
                      }}
                      className="block w-full px-3 py-2 text-left font-medium text-red-600 hover:bg-red-50 disabled:opacity-50 border-t border-slate-100"
                    >
                      {deleting ? "Deleting..." : "Delete"}
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
        </div>

        {!isDigital && !record.laboratory_id && (
          <ExtractionEvidence recordId={record.id} evidence={evidence} onRefresh={onRefresh} canReview={Boolean(onRetryExtraction)} />
        )}
      </article>

      {/* Side-by-Side Medicine & Date Review Modal */}
      <Modal
        isOpen={showReviewModal}
        onClose={() => {
          if (!reviewSaving) setShowReviewModal(false);
        }}
        title="Review & Correct Extracted Prescription"
        subtitle="Compare extracted details against your original prescription. Original document is always preserved."
        size="5xl"
        closeLabel="Close review modal"
      >
        <form onSubmit={handleSaveReview} className="space-y-4">
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
            <strong>Safety Notice:</strong> Saving your review marks this as a{" "}
            <strong>patient-confirmed transcription</strong>. It does <strong>NOT</strong> classify the prescription as doctor-approved and does <strong>NOT</strong> authorize pharmacy dispensing.
          </div>

          {reviewError && (
            <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-medium text-red-800">
              {reviewError}
            </div>
          )}

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Left: Original Source Document */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 flex flex-col">
              <p className="text-xs font-bold uppercase text-slate-600 mb-2">Original Uploaded Prescription</p>
              {previewState.loading ? (
                <div className="py-16 text-center text-xs text-slate-500 animate-pulse">Loading original document...</div>
              ) : previewState.error ? (
                <div className="p-4 text-xs text-red-700 bg-red-50 rounded-lg">{previewState.error}</div>
              ) : previewState.url ? (
                previewState.mimeType === "application/pdf" ? (
                  <iframe title="Original Prescription" src={previewState.url} className="w-full min-h-[420px] rounded-lg border bg-white" />
                ) : (
                  <img src={previewState.url} alt={record.original_filename} className="max-h-[480px] w-full object-contain rounded-lg bg-white border" />
                )
              ) : (
                <div className="py-12 text-center text-xs text-slate-500">Original preview unavailable.</div>
              )}
            </div>

            {/* Right: Editable Fields */}
            <div className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 bg-slate-50 border border-slate-200 rounded-xl p-3">
                <label className="text-xs font-semibold text-slate-700 block">
                  Prescription Issue Date
                  <input
                    type="date"
                    value={reviewIssueDate}
                    onChange={(e) => setReviewIssueDate(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                  />
                </label>
                <label className="text-xs font-semibold text-slate-700 block">
                  Consultation Date (optional)
                  <input
                    type="date"
                    value={reviewConsultDate}
                    onChange={(e) => setReviewConsultDate(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
                  />
                </label>
              </div>

              <div className="space-y-3 max-h-[380px] overflow-y-auto pr-1">
                {reviewMedicines.map((med, idx) => (
                  <div key={`edit-med-${idx}`} className="rounded-xl border border-slate-200 bg-white p-3 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-bold text-slate-700">Medicine #{idx + 1}</span>
                      {reviewMedicines.length > 1 && (
                        <button
                          type="button"
                          onClick={() => setReviewMedicines((prev) => prev.filter((_, i) => i !== idx))}
                          className="text-xs text-red-600 hover:underline font-semibold"
                        >
                          Remove
                        </button>
                      )}
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 text-xs">
                      <label className="font-medium text-slate-700">
                        Medicine Name
                        <input
                          value={med.name}
                          onChange={(e) =>
                            setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, name: e.target.value } : row)))
                          }
                          placeholder="e.g. Liposomal Amphotericin B"
                          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </label>
                      <label className="font-medium text-slate-700">
                        Relationship
                        <select
                          value={med.relationship_type}
                          onChange={(e) =>
                            setReviewMedicines((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, relationship_type: e.target.value } : row))
                            )
                          }
                          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 bg-white"
                        >
                          <option value="required">Required</option>
                          <option value="alternative_option">Alternative Choice (OR)</option>
                          <option value="conditional">Conditional (SOS/PRN)</option>
                          <option value="optional">Optional</option>
                          <option value="uncertain">Uncertain</option>
                        </select>
                      </label>
                      <label className="font-medium text-slate-700">
                        Strength
                        <input
                          value={med.strength}
                          onChange={(e) =>
                            setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, strength: e.target.value } : row)))
                          }
                          placeholder="e.g. 50 mg"
                          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </label>
                      <label className="font-medium text-slate-700">
                        Route
                        <input
                          value={med.route}
                          onChange={(e) =>
                            setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, route: e.target.value } : row)))
                          }
                          placeholder="e.g. IV, Oral"
                          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </label>
                      <label className="font-medium text-slate-700">
                        Formulation
                        <input
                          value={med.formulation}
                          onChange={(e) =>
                            setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, formulation: e.target.value } : row)))
                          }
                          placeholder="e.g. Liposomal, SR, IR"
                          className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </label>
                      <label className="font-medium text-slate-700">
                        Frequency &amp; Duration
                        <div className="mt-0.5 grid grid-cols-2 gap-1.5">
                          <input
                            value={med.frequency}
                            onChange={(e) =>
                              setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, frequency: e.target.value } : row)))
                            }
                            placeholder="Freq (OD/BD)"
                            className="w-full rounded border border-slate-300 px-2 py-1"
                          />
                          <input
                            value={med.duration}
                            onChange={(e) =>
                              setReviewMedicines((prev) => prev.map((row, i) => (i === idx ? { ...row, duration: e.target.value } : row)))
                            }
                            placeholder="Duration"
                            className="w-full rounded border border-slate-300 px-2 py-1"
                          />
                        </div>
                      </label>
                    </div>
                  </div>
                ))}
              </div>

              <button
                type="button"
                onClick={() =>
                  setReviewMedicines((prev) => [
                    ...prev,
                    {
                      name: "",
                      active_ingredient: "",
                      strength: "",
                      dosage: "",
                      route: "",
                      frequency: "",
                      duration: "",
                      dosage_form: "",
                      formulation: "",
                      instructions: "",
                      relationship_type: "required",
                      treatment_group_id: "",
                    },
                  ])
                }
                className="text-xs font-bold text-blue-700 hover:underline"
              >
                + Add another medicine line
              </button>

              <label className="block text-xs font-semibold text-slate-700">
                Correction / Mistake Note (optional)
                <input
                  type="text"
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  placeholder="Describe any OCR mistake corrected from the original"
                  className="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                />
              </label>
            </div>
          </div>

          <div className="flex justify-end gap-3 pt-3 border-t border-slate-200">
            <button
              type="button"
              onClick={() => setShowReviewModal(false)}
              disabled={reviewSaving}
              className="px-4 py-2 bg-slate-100 text-slate-700 rounded-lg text-xs font-bold border border-slate-200 hover:bg-slate-200"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={reviewSaving}
              className="px-4 py-2 bg-blue-600 text-white rounded-lg text-xs font-bold hover:bg-blue-700 disabled:opacity-50"
            >
              {reviewSaving ? "Saving..." : "Save Patient-Confirmed Transcription"}
            </button>
          </div>
        </form>
      </Modal>

      {/* QR Code Presentation Modal (via Portal Modal) */}
      <Modal
        isOpen={showQrModal}
        onClose={() => setShowQrModal(false)}
        title={isDispensable ? "Pharmacy Dispensing Verification" : "Document-Sharing Verification"}
        subtitle={
          isDispensable
            ? "Scan at a verified pharmacy for prescription dispensing."
            : "Document-sharing verification only — does NOT authorize pharmacy dispensing."
        }
        size="sm"
        closeLabel="Close QR modal"
      >
        <div className="text-center select-none">
          <div className="inline-block p-4 border border-slate-200 rounded-xl bg-slate-50/50 mb-4 shadow-inner">
            <PrescriptionQr
              prescriptionId={isDigital ? Number(record.id) : undefined}
              recordId={isDigital ? undefined : Number(record.id)}
              showLink={false}
            />
          </div>
          <div className="bg-slate-50 border border-slate-200 rounded-xl p-3 mb-5 text-center text-xs">
            <span className="font-mono text-slate-700 select-all font-bold">
              QR ID: RX-{localQrVerificationId ? localQrVerificationId.split("-").pop().slice(0, 8).toUpperCase() : ""}
            </span>
          </div>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={handleShare}
              className="flex-1 px-3 py-2.5 bg-blue-600 text-white rounded-xl text-xs font-bold hover:bg-blue-700 transition-colors"
            >
              Share
            </button>
            <button
              type="button"
              onClick={() => setShowQrModal(false)}
              className="flex-1 px-3 py-2.5 bg-slate-100 text-slate-700 rounded-xl text-xs font-bold border border-slate-200 hover:bg-slate-200 transition-colors"
            >
              Close
            </button>
          </div>
        </div>
      </Modal>

      {/* Floating Share Success Toast */}
      {copySuccess && (
        <div className="fixed bottom-4 right-4 bg-emerald-600 text-white px-4 py-2.5 rounded-xl shadow-lg text-xs font-bold animate-fade-in z-[130]">
          Verification link copied.
        </div>
      )}

      {isPrescription && (
        <MedicineAlternativesPanel
          isOpen={showAlternativesModal}
          onClose={() => setShowAlternativesModal(false)}
          prescriptionId={isDigital ? record.id : null}
          medicalRecordId={!isDigital ? record.id : null}
          title={`Affordable Alternatives — ${getHeaderTitle()}`}
        />
      )}
    </div>
  );
}

export default MedicalRecordCard;
