import { useCallback, useEffect, useState } from "react";
import {
  ShieldCheck,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Sparkles,
  Building2,
  RefreshCw,
  Database,
  ShieldAlert,
} from "lucide-react";
import { medicinesApi } from "../api/medicines";
import Modal from "./ui/Modal";

function formatMoney(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "Price unavailable";
  return `₹${Number(val).toFixed(2)}`;
}

function formatShortDate(val) {
  if (!val) return "Unknown";
  const d = new Date(val);
  if (Number.isNaN(d.getTime())) return val;
  return d.toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" });
}

const RELATIONSHIP_LABELS = {
  required: { label: "Required", cls: "bg-slate-100 text-slate-700 border-slate-200" },
  alternative_option: { label: "OR Alternative Choice", cls: "bg-indigo-50 text-indigo-800 border-indigo-200" },
  conditional: { label: "Conditional / SOS", cls: "bg-amber-50 text-amber-800 border-amber-200" },
  optional: { label: "Optional", cls: "bg-teal-50 text-teal-800 border-teal-200" },
  uncertain: { label: "Uncertain", cls: "bg-rose-50 text-rose-800 border-rose-200" },
};

const STATE_BANNERS = {
  CATALOGUE_UNAVAILABLE: {
    title: "Medicine catalogue unavailable",
    cls: "bg-amber-50 border-amber-300 text-amber-900",
    icon: Database,
  },
  DETAILS_REQUIRE_REVIEW: {
    title: "Medicine details require review",
    cls: "bg-amber-50 border-amber-300 text-amber-900",
    icon: AlertTriangle,
  },
  HIGH_RISK_SPECIALIST_REVIEW_REQUIRED: {
    title: "High-risk medicine requires specialist review",
    cls: "bg-rose-50 border-rose-300 text-rose-900",
    icon: ShieldAlert,
  },
  PRICE_UNAVAILABLE: {
    title: "Verified pricing unavailable",
    cls: "bg-slate-50 border-slate-300 text-slate-800",
    icon: AlertTriangle,
  },
  NO_VERIFIED_ALTERNATIVES_AVAILABLE: {
    title: "No verified alternatives available",
    cls: "bg-slate-50 border-slate-200 text-slate-800",
    icon: AlertTriangle,
  },
};

export default function MedicineAlternativesPanel({
  isOpen,
  onClose,
  prescriptionId = null,
  medicalRecordId = null,
  title = "Affordable Medicine Alternatives",
}) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [errorStatus, setErrorStatus] = useState(null);
  const [confirmedUncertain, setConfirmedUncertain] = useState(false);
  const [consentByKey, setConsentByKey] = useState({});
  const [notesByKey, setNotesByKey] = useState({});
  const [submittingKey, setSubmittingKey] = useState(null);
  const [toast, setToast] = useState("");

  useEffect(() => {
    if (!isOpen) {
      setError("");
      setErrorStatus(null);
      setToast("");
    }
  }, [isOpen]);

  const loadAlternatives = useCallback(
    async (confirmFlag = confirmedUncertain) => {
      if (!isOpen || (!prescriptionId && !medicalRecordId)) return;
      setLoading(true);
      setError("");
      setErrorStatus(null);
      try {
        const res = prescriptionId
          ? await medicinesApi.getPrescriptionAlternatives(prescriptionId)
          : await medicinesApi.getRecordAlternatives(medicalRecordId, confirmFlag);
        setData(res?.data || res);
      } catch (err) {
        setErrorStatus(err?.status || null);
        setError(
          err?.message ||
            "Network or server error while evaluating affordable medicine alternatives. Please retry."
        );
      } finally {
        setLoading(false);
      }
    },
    [isOpen, prescriptionId, medicalRecordId, confirmedUncertain]
  );

  useEffect(() => {
    if (isOpen) {
      loadAlternatives(confirmedUncertain);
    }
  }, [isOpen, confirmedUncertain, loadAlternatives]);

  const handleRequestReview = async (item, alt) => {
    const key = `${item.original_medicine}::${alt.product_id}`;
    if (!consentByKey[key]) {
      setError("Please confirm patient consent before requesting a doctor or pharmacist review.");
      return;
    }
    setSubmittingKey(key);
    setError("");
    setToast("");
    try {
      const numericRxId = prescriptionId ? Number(data?.prescription_id || prescriptionId) : undefined;
      await medicinesApi.requestAlternativeReview({
        prescription_id: numericRxId && !Number.isNaN(numericRxId) ? numericRxId : undefined,
        medical_record_id: medicalRecordId ? Number(medicalRecordId) : undefined,
        original_medicine_name: item.original_medicine,
        requested_product_id: alt.product_id,
        patient_consent_given: true,
        patient_notes: notesByKey[key] || undefined,
        confirmed_uncertain: confirmedUncertain,
      });
      setToast(`Review request submitted for ${alt.product_name}. Original prescription remains unchanged.`);
      await loadAlternatives(confirmedUncertain);
    } catch (err) {
      setError(err?.message || "Could not submit alternative review request.");
    } finally {
      setSubmittingKey(null);
    }
  };

  const summary = data?.summary || {};
  const items = data?.items || [];
  const hasOrGroup = items.some((i) => i.relationship_type === "alternative_option");
  const topBannerCfg = data?.status_state && data.status_state !== "VERIFIED_ALTERNATIVES_AVAILABLE"
    ? STATE_BANNERS[data.status_state]
    : null;

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={title}
      subtitle="Deterministic pharmaceutical equivalence & verified price comparison. Original prescription is always preserved."
      headerIcon={<Sparkles className="w-5 h-5 text-emerald-600 shrink-0" />}
      size="4xl"
      closeLabel="Close alternatives panel"
    >
      <div className="space-y-5">
        {toast && (
          <div role="status" className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-sm font-medium">
            {toast}
          </div>
        )}

        {error && (
          <div role="alert" className="p-4 rounded-xl bg-red-50 border border-red-200 text-red-900 text-sm space-y-2">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="font-bold">
                  {errorStatus >= 500
                    ? "Server error while checking medicine alternatives"
                    : errorStatus === 401 || errorStatus === 403
                    ? "Authorization required"
                    : "Unable to load affordable alternatives"}
                </p>
                <p className="mt-0.5 text-red-800">{error}</p>
              </div>
              <button
                type="button"
                onClick={() => loadAlternatives(confirmedUncertain)}
                disabled={loading}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 text-white text-xs font-bold shrink-0 disabled:opacity-50"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Retry
              </button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="py-12 text-center text-slate-600 space-y-2" aria-live="polite">
            <div className="inline-block w-7 h-7 border-2 border-emerald-600 border-t-transparent rounded-full animate-spin" />
            <p className="font-medium animate-pulse">
              Checking active ingredients, formulation safety, equivalence rules, and verified pricing...
            </p>
          </div>
        ) : data ? (
          <>
            {/* Catalogue or Prescription-wide Status Banner */}
            {!data.catalogue_available && (
              <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 flex items-start gap-3 text-sm text-amber-900">
                <Database className="w-5 h-5 text-amber-700 shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">Medicine catalogue unavailable</p>
                  <p className="text-xs text-amber-800 mt-1">
                    {data.catalogue_message ||
                      "Verified pharmaceutical catalogue data is not currently available in this database. No substitute medicines or prices will be invented."}
                  </p>
                </div>
              </div>
            )}

            {data.catalogue_available && topBannerCfg && items.length > 0 && (
              <div className={`rounded-xl border p-4 flex items-start gap-3 text-sm ${topBannerCfg.cls}`}>
                <topBannerCfg.icon className="w-5 h-5 shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">{topBannerCfg.title}</p>
                  <p className="text-xs mt-0.5 opacity-90">
                    Review each medicine below for clinical safety rules, formulation restrictions, and verification status.
                  </p>
                </div>
              </div>
            )}

            {hasOrGroup && (
              <div className="rounded-xl border border-indigo-200 bg-indigo-50 p-4 text-xs text-indigo-950 flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 text-indigo-700 shrink-0 mt-0.5" />
                <div>
                  <p className="font-bold">Alternative treatment options separated by OR</p>
                  <p className="mt-0.5">
                    This prescription lists mutually exclusive treatment options. Do NOT take these options together, and do NOT select an option without confirming with your prescribing doctor.
                  </p>
                </div>
              </div>
            )}

            {/* Prescription-level Savings Summary */}
            <div className="rounded-2xl border border-emerald-200 bg-gradient-to-r from-emerald-50 to-teal-50 p-5">
              <div className="grid grid-cols-1 sm:grid-cols-4 gap-4">
                <div>
                  <p className="text-[11px] font-bold uppercase text-emerald-800">Medicines Analyzed</p>
                  <p className="text-2xl font-extrabold text-slate-900 mt-1">{summary.total_medicines ?? 0}</p>
                  <p className="text-xs text-slate-600">
                    {summary.medicines_with_verified_alternatives ?? 0} with verified alternatives
                  </p>
                </div>
                <div>
                  <p className="text-[11px] font-bold uppercase text-emerald-800">Est. Original Cost</p>
                  <p className="text-xl font-bold text-slate-900 mt-1">{formatMoney(summary.estimated_original_cost_inr)}</p>
                </div>
                <div>
                  <p className="text-[11px] font-bold uppercase text-emerald-800">Est. Alternative Cost</p>
                  <p className="text-xl font-bold text-emerald-700 mt-1">{formatMoney(summary.estimated_alternative_cost_inr)}</p>
                </div>
                <div>
                  <p className="text-[11px] font-bold uppercase text-emerald-800">Potential Savings</p>
                  <p className="text-2xl font-extrabold text-emerald-700 mt-1">
                    {summary.potential_savings_inr != null
                      ? `${formatMoney(summary.potential_savings_inr)} (${summary.potential_savings_pct ?? 0}%)`
                      : "Unavailable"}
                  </p>
                </div>
              </div>
              <p className="mt-3 text-xs text-emerald-900 flex items-center gap-1.5">
                <ShieldCheck className="w-4 h-4 shrink-0" />
                {summary.note}
              </p>
            </div>

            {/* Uncertain OCR / Manual Review Confirmation Gate */}
            {medicalRecordId && summary.uncertain_items > 0 && !confirmedUncertain && (
              <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-2">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="w-5 h-5 text-amber-700 shrink-0 mt-0.5" />
                  <div>
                    <p className="font-bold text-amber-900 text-sm">
                      Extracted prescription details require review before evaluating alternatives
                    </p>
                    <p className="text-xs text-amber-800 mt-1">
                      VRITAN never generates alternatives from unconfirmed or ambiguous OCR fields. Confirm the medicine name, active ingredient, strength, route, and formulation against your original prescription first. Patient confirmation does not replace doctor/pharmacist approval.
                    </p>
                  </div>
                </div>
                {items.some((i) => i.original_medicine) && (
                  <button
                    type="button"
                    onClick={() => setConfirmedUncertain(true)}
                    className="px-4 py-2 bg-amber-600 hover:bg-amber-700 text-white text-xs font-bold rounded-lg transition-colors"
                  >
                    I have checked these transcription fields against my original document
                  </button>
                )}
              </div>
            )}

            {items.length === 0 ? (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-8 text-center text-slate-600 text-sm space-y-2">
                <p className="font-semibold text-slate-800">Medicine details require review</p>
                <p>
                  No confirmed structured medicines are available on this prescription yet. Review and correct the extracted fields against the original document or retry extraction first.
                </p>
              </div>
            ) : (
              <div className="space-y-4">
                {items.map((item, idx) => {
                  const relMeta = RELATIONSHIP_LABELS[item.relationship_type] || RELATIONSHIP_LABELS.required;
                  const stateInfo = STATE_BANNERS[item.status_state];
                  return (
                    <div
                      key={`${item.original_medicine}-${idx}`}
                      className={`rounded-2xl border p-5 space-y-4 shadow-sm ${
                        item.relationship_type === "alternative_option"
                          ? "border-indigo-200 bg-indigo-50/20"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="text-base font-bold text-slate-900">{item.original_medicine}</h3>
                            <span className={`px-2 py-0.5 rounded border text-[11px] font-bold ${relMeta.cls}`}>
                              {relMeta.label}
                            </span>
                            {item.strength && (
                              <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-xs font-semibold">
                                {item.strength}
                              </span>
                            )}
                            {item.dosage_form && (
                              <span className="px-2 py-0.5 rounded bg-blue-50 text-blue-700 text-xs font-semibold">
                                {item.dosage_form} · {item.route || "Route missing"} · {item.release_mechanism}
                              </span>
                            )}
                          </div>
                          <p className="text-xs text-slate-600 mt-1">
                            <span className="font-semibold">Active Ingredients:</span>{" "}
                            {(item.verified_active_ingredients || [])
                              .map((ing) => `${ing.name}${ing.strength_value ? ` ${ing.strength_value} ${ing.strength_unit || ""}` : ""}`)
                              .join(" + ") || "Unresolved"}
                            {item.prescribed_quantity ? ` · Prescribed Qty: ${item.prescribed_quantity}` : ""}
                          </p>
                        </div>

                        {item.original_price && (
                          <div className="text-right text-xs">
                            <p className="font-bold text-slate-800">
                              Orig. Unit: {formatMoney(item.original_price.unit_price_inr)}
                            </p>
                            <p className="text-slate-500">
                              Pack ({item.original_price.pack_size} {item.original_price.pack_unit}):{" "}
                              {formatMoney(item.original_price.pack_price_inr)}
                            </p>
                          </div>
                        )}
                      </div>

                      {item.status_state === "HIGH_RISK_SPECIALIST_REVIEW_REQUIRED" ? (
                        <div className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 text-xs text-rose-900 flex items-start gap-2">
                          <ShieldAlert className="w-4 h-4 text-rose-700 shrink-0 mt-0.5" />
                          <div>
                            <p className="font-bold">High-risk medicine requires specialist review</p>
                            <p className="mt-0.5">{item.exclusion_reason}</p>
                          </div>
                        </div>
                      ) : item.uncertain_extraction || item.exclusion_reason || item.alternatives.length === 0 ? (
                        <div className={`rounded-xl border p-3.5 text-xs flex items-start gap-2 ${stateInfo?.cls || "border-slate-200 bg-slate-50 text-slate-700"}`}>
                          <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                          <div>
                            <p className="font-bold">{stateInfo?.title || item.message || "No verified alternative available."}</p>
                            {item.exclusion_reason && <p className="mt-0.5 opacity-90">{item.exclusion_reason}</p>}
                            {!item.exclusion_reason && item.message && <p className="mt-0.5 opacity-90">{item.message}</p>}
                          </div>
                        </div>
                      ) : (
                        <div className="space-y-3">
                          {item.alternatives.map((alt) => {
                            const key = `${item.original_medicine}::${alt.product_id}`;
                            const status = alt.confirmation_status || "NOT_REQUESTED";
                            return (
                              <div key={alt.product_id} className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
                                <div className="flex flex-wrap items-start justify-between gap-3">
                                  <div>
                                    <div className="flex flex-wrap items-center gap-2">
                                      <span className="font-bold text-slate-900 text-sm">{alt.product_name}</span>
                                      {alt.is_pmbjp && (
                                        <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[10px] font-bold">
                                          PMBJP Jan Aushadhi
                                        </span>
                                      )}
                                      {alt.is_synthetic_staging && (
                                        <span className="px-2 py-0.5 rounded-full bg-purple-100 text-purple-800 text-[10px] font-bold">
                                          Staging Fixture
                                        </span>
                                      )}
                                    </div>
                                    <p className="text-xs text-slate-600 mt-0.5">
                                      Manufacturer: <span className="font-medium">{alt.manufacturer}</span> · Pack: {alt.pack_size} {alt.pack_unit}
                                    </p>
                                    <p className="text-[11px] text-slate-500 mt-0.5">
                                      Price source: {alt.price_source} · Updated: {formatShortDate(alt.price_last_updated)}
                                    </p>
                                  </div>

                                  <div className="text-right">
                                    <p className="text-sm font-extrabold text-emerald-700">
                                      {alt.unit_price_inr != null
                                        ? `${formatMoney(alt.unit_price_inr)} / unit · Pack ${formatMoney(alt.pack_price_inr)}`
                                        : "Price unavailable"}
                                    </p>
                                    {alt.alternative_estimated_treatment_cost_inr != null && (
                                      <p className="text-xs text-slate-600">
                                        Est. Treatment Cost:{" "}
                                        <span className="font-semibold">{formatMoney(alt.alternative_estimated_treatment_cost_inr)}</span>
                                      </p>
                                    )}
                                    {alt.potential_savings_inr != null && (
                                      <p className="text-xs font-bold text-emerald-700">
                                        Save {formatMoney(alt.potential_savings_inr)} ({alt.potential_savings_pct}%)
                                      </p>
                                    )}
                                  </div>
                                </div>

                                {alt.pharmacy_availability && alt.pharmacy_availability.length > 0 && (
                                  <div className="rounded-lg bg-white border border-emerald-200 px-3 py-2 text-xs text-emerald-900 flex flex-wrap items-center gap-2">
                                    <Building2 className="w-3.5 h-3.5 text-emerald-700 shrink-0" />
                                    <span className="font-semibold">Verified Pharmacy Stock:</span>
                                    {alt.pharmacy_availability.map((ph) => (
                                      <span key={ph.pharmacy_id} className="bg-emerald-50 px-2 py-0.5 rounded border border-emerald-100">
                                        {ph.pharmacy_name} ({ph.city}) — {ph.quantity_on_hand} units
                                      </span>
                                    ))}
                                  </div>
                                )}

                                <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-200/80">
                                  <div className="text-xs">
                                    {status === "APPROVED" ? (
                                      <span className="inline-flex items-center gap-1 font-bold text-emerald-700 bg-emerald-100 px-2.5 py-1 rounded-full">
                                        <CheckCircle2 className="w-3.5 h-3.5" /> Approved by Doctor/Pharmacist
                                      </span>
                                    ) : status === "PENDING_REVIEW" ? (
                                      <span className="inline-flex items-center gap-1 font-bold text-amber-800 bg-amber-100 px-2.5 py-1 rounded-full">
                                        <Clock className="w-3.5 h-3.5" /> Pending Doctor / Pharmacist Confirmation
                                      </span>
                                    ) : status === "REJECTED" ? (
                                      <span className="inline-flex items-center gap-1 font-bold text-red-700 bg-red-100 px-2.5 py-1 rounded-full">
                                        Rejected by Reviewer
                                      </span>
                                    ) : (
                                      <span className="text-slate-500 font-medium">
                                        Requires Doctor or Pharmacist confirmation before dispensing
                                      </span>
                                    )}
                                  </div>

                                  {status === "NOT_REQUESTED" && (
                                    <div className="flex flex-wrap items-center gap-2 ml-auto">
                                      <label className="flex items-center gap-1.5 text-xs text-slate-700 cursor-pointer">
                                        <input
                                          type="checkbox"
                                          checked={Boolean(consentByKey[key])}
                                          onChange={(e) => setConsentByKey((prev) => ({ ...prev, [key]: e.target.checked }))}
                                          className="rounded border-slate-300"
                                        />
                                        Consent to review
                                      </label>
                                      <input
                                        type="text"
                                        placeholder="Optional note"
                                        value={notesByKey[key] || ""}
                                        onChange={(e) => setNotesByKey((prev) => ({ ...prev, [key]: e.target.value }))}
                                        className="px-2.5 py-1 text-xs border border-slate-300 rounded-lg bg-white"
                                      />
                                      <button
                                        type="button"
                                        disabled={submittingKey === key}
                                        onClick={() => handleRequestReview(item, alt)}
                                        className="px-3 py-1.5 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-bold transition-colors disabled:opacity-50"
                                      >
                                        {submittingKey === key ? "Submitting..." : "Request Doctor / Pharmacist Review"}
                                      </button>
                                    </div>
                                  )}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </>
        ) : null}
      </div>
    </Modal>
  );
}
