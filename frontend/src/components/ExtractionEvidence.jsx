import { useState } from "react";
import { recordsApi } from "../api/records";

const COMPONENTS = {
  image_quality: "Image readability",
  text_quality: "Transcription readability",
  cross_source_agreement: "Agreement between sources",
  field_validation: "Field format checks",
  source_evidence: "Fields linked to source text",
  completeness: "Fields found",
};

const DIMENSION_LABELS = {
  medicine_name: "Medicine name",
  active_ingredient: "Active ingredient",
  strength: "Strength",
  dosage: "Dosage",
  route: "Administration route",
  frequency: "Frequency",
  duration: "Duration",
  formulation: "Formulation / release",
  prescription_date: "Prescription date",
  treatment_relationships: "Treatment relationships (OR / AND)",
};

const EVIDENCE_LEVEL = {
  corroborated: "Found in both transcriptions",
  one_source: "Found in one transcription",
  review: "Needs review against original",
  requires_review: "Needs review against original",
  missing: "Missing / uncertain",
  conflict: "Conflicting values",
  conflicting: "Conflicting values",
  extracted: "Extracted (single source)",
  patient_confirmed: "Confirmed by patient (not doctor-approved)",
  clinician_verified: "Verified by clinician",
};

const PROVIDERS = { native_pdf: "Original PDF text", ocr_space: "OCR.Space", gemini_vision: "Gemini Vision" };
const readable = (key) => PROVIDERS[key] || String(key || "unavailable").toLowerCase().replaceAll("_", " ");
const points = (value) => typeof value === "number" ? `${value.toFixed(1)} / 100` : "Unavailable";

export default function ExtractionEvidence({ recordId, evidence, onRefresh, canReview }) {
  const [edits, setEdits] = useState(null);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState("");
  const fields = evidence?.fields ?? [];
  const dimensions = evidence?.field_dimensions || {};

  async function submit(event) {
    event.preventDefault();
    setSaving(true);
    setFeedback("");
    try {
      await recordsApi.reviewExtraction(recordId, {
        revision: evidence.revision ?? 0,
        fields: fields.map(({ key }) => ({ key, value: edits[key].trim() || null })),
      });
      setEdits(null);
      setFeedback("Your transcription review was saved alongside the original extraction (not doctor-approved).");
      await onRefresh?.();
    } catch (error) {
      setFeedback(error.message || "Could not save your review.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <details className="mt-2 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs text-slate-700">
      <summary className="cursor-pointer font-semibold text-slate-900">How is confidence calculated?</summary>
      {!evidence ? (
        <p className="mt-3">Retry extraction to see how source evidence supports this document’s fields.</p>
      ) : (
        <div className="mt-3 space-y-4">
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-xs text-amber-950">
            {evidence.disclaimer ||
              "Extraction evidence scores reflect source legibility and cross-source alignment only — they are NOT a probability that a prescription is medically correct."}
          </div>

          {evidence.critical_uncertainty && (
            <div className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-xs text-rose-900 font-medium">
              Critical clinical fields (such as strength, route, formulation, prescription date, or OR relationships) are missing, conflicting, or uncertain. Overall score is capped and manual comparison with the original document is required.
            </div>
          )}

          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div><dt>Extraction evidence</dt><dd className="font-semibold">{points(evidence.score)}</dd></div>
            <div><dt>Document classification</dt><dd>{points(evidence.classification_score)}</dd></div>
            <div><dt>Image readability</dt><dd>{points(evidence.readability)}</dd></div>
            <div><dt>Fields found</dt><dd>{points(evidence.completeness)}</dd></div>
          </dl>

          <table className="w-full text-left text-xs">
            <thead>
              <tr className="text-slate-500">
                <th className="py-1">Component</th>
                <th className="py-1">Score</th>
                <th className="py-1">Weight</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(evidence.components || {}).map(([key, component]) => (
                <tr key={key} className="border-t border-slate-100">
                  <th scope="row" className="py-1 font-normal">{COMPONENTS[key] || readable(key)}</th>
                  <td>{points(component.score)}</td>
                  <td>{component.weight}%</td>
                </tr>
              ))}
            </tbody>
          </table>

          {Object.keys(dimensions).length > 0 && (
            <div>
              <p className="font-semibold text-slate-900 text-xs uppercase tracking-wider mb-1.5">
                Field-Level Confidence &amp; Verification State
              </p>
              <table className="w-full text-left text-xs border border-slate-200 rounded-lg overflow-hidden">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th className="px-2.5 py-1.5">Clinical Field</th>
                    <th className="px-2.5 py-1.5">Confidence</th>
                    <th className="px-2.5 py-1.5">Verification State</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(DIMENSION_LABELS).map(([dimKey, label]) => {
                    const dim = dimensions[dimKey] || { confidence: null, status: "missing", requires_review: true };
                    return (
                      <tr key={dimKey} className="border-t border-slate-100">
                        <th scope="row" className="px-2.5 py-1.5 font-medium text-slate-800">{label}</th>
                        <td className="px-2.5 py-1.5">{points(dim.confidence)}</td>
                        <td className="px-2.5 py-1.5">
                          <span className={`px-1.5 py-0.5 rounded text-[11px] font-semibold ${
                            dim.status === "corroborated" || dim.status === "clinician_verified"
                              ? "bg-emerald-50 text-emerald-800"
                              : dim.status === "patient_confirmed"
                              ? "bg-blue-50 text-blue-800"
                              : "bg-amber-50 text-amber-900"
                          }`}>
                            {EVIDENCE_LEVEL[dim.status] || readable(dim.status)}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          <p className="text-xs">Processing status · {readable(evidence.providers?.text)} · AI {readable(evidence.providers?.gemini)}</p>
          <p className="font-semibold text-xs">
            {evidence.review_status === "patient_confirmed"
              ? "Patient-confirmed transcription (not doctor-approved)"
              : "Review status: " + readable(evidence.review_status)}
          </p>

          {evidence.review_reasons?.length > 0 && (
            <ul className="list-disc space-y-1 pl-5 text-xs">
              {evidence.review_reasons.map((reason) => <li key={reason}>{reason}</li>)}
            </ul>
          )}

          {fields.length > 0 && (
            <form onSubmit={submit} className="space-y-3">
              {fields.map((field) => (
                <div key={field.key} className="rounded border border-slate-200 p-2.5">
                  <p className="font-semibold text-slate-900">{field.label}</p>
                  <p className="text-xs">
                    Extracted value · {field.value ?? "Unknown"} · {EVIDENCE_LEVEL[field.evidence_level] || readable(field.validation)}
                  </p>
                  {field.conflicts?.length > 0 && <p className="text-xs text-rose-700 font-medium">Conflicting text · {field.conflicts.join(" / ")}</p>}
                  {field.reviewed && <p className="text-xs text-blue-800">Patient review · {field.reviewed_value ?? "Unknown"}</p>}
                  {field.requires_review && !field.reviewed && <p className="text-xs text-amber-800">Check against the original document.</p>}
                  {field.sources?.map((source, index) => (
                    <p key={`${source.method}-${source.page}-${index}`} className="break-words text-xs text-slate-500">
                      {readable(source.method)}{source.page ? ` · Page ${source.page}` : ""} · “{source.source_text}”
                    </p>
                  ))}
                  {edits && (
                    <label className="mt-2 block text-xs font-semibold">
                      Confirm or correct {field.label}
                      <input
                        value={edits[field.key]}
                        maxLength={500}
                        placeholder="Unknown"
                        disabled={saving}
                        onChange={(event) => setEdits((current) => ({ ...current, [field.key]: event.target.value }))}
                        className="mt-1 block w-full rounded border border-slate-300 p-2 text-sm"
                      />
                    </label>
                  )}
                </div>
              ))}
              {canReview && (edits ? (
                <div className="flex gap-2">
                  <button type="submit" disabled={saving} className="rounded bg-blue-700 px-3 py-2 font-semibold text-white">
                    {saving ? "Saving review…" : "Save patient review"}
                  </button>
                  <button type="button" disabled={saving} onClick={() => setEdits(null)} className="rounded border px-3 py-2">
                    Cancel
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setFeedback("");
                    setEdits(Object.fromEntries(fields.map((field) => [field.key, (field.reviewed ? field.reviewed_value : field.value) ?? ""])));
                  }}
                  className="rounded border border-blue-200 px-3 py-2 font-semibold text-blue-800"
                >
                  Edit and confirm fields
                </button>
              ))}
            </form>
          )}
          {feedback && <p role="status" className="text-xs font-medium text-blue-900">{feedback}</p>}
        </div>
      )}
    </details>
  );
}
