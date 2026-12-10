import { apiClient } from "./client";

const MANUAL_REVIEW_MESSAGES = {
  manual_save: "Original saved for manual review without automated OCR or AI extraction.",
  providers_disabled: "Original saved for manual review — external OCR/AI providers are disabled or not configured in this environment.",
  unapproved_document: "Original saved for manual review — external OCR/AI requires confirming this document is synthetic or de-identified (or admin approval). Check the confirmation option and click Retry Extraction.",
  quota_exceeded: "Original saved for manual review — the OCR provider daily quota or rate limit was reached.",
  ai_quota_exceeded: "Original saved for manual review — the AI provider quota or rate limit was reached.",
  timeout: "Original saved for manual review — the OCR provider timed out while reading this file.",
  ai_timeout: "Original saved for manual review — the AI extraction request timed out.",
  network: "Original saved for manual review — a network error prevented reaching the OCR provider.",
  ai_network_error: "Original saved for manual review — a network error occurred while contacting the AI provider.",
  payload_too_large: "Original saved for manual review — the processed image exceeds the OCR provider size limit.",
  processing_error: "Original saved for manual review — OCR could not read text from this image or handwriting.",
  ocr_unreadable: "Original saved for manual review — neither OCR nor vision extraction could reliably read handwriting in this file.",
  low_extraction_confidence: "Original saved for manual review — extracted medical details had low confidence and were withheld to avoid errors.",
  insufficient_extraction_confidence: "Original saved for manual review — too few clear clinical details could be extracted.",
  classification_unavailable: "Original saved for manual review — AI medical classification is currently unavailable.",
  ai_provider_unavailable: "Original saved for manual review — the AI provider is temporarily unavailable.",
  ai_model_unavailable: "Original saved for manual review — the configured AI model is currently unavailable.",
  ai_parse_error: "Original saved for manual review — the AI response could not be parsed cleanly.",
  api_error: "Original saved for manual review — the OCR provider returned an error or is temporarily unavailable.",
};

export function parseValidationReason(data) {
  let reason = "";
  if (typeof data?.validation_errors === "string") {
    try {
      reason = String(JSON.parse(data.validation_errors) || "").trim().toLowerCase();
    } catch {
      reason = data.validation_errors.trim().toLowerCase();
    }
  }
  return reason;
}

export function describeManualReview(data) {
  const reason = parseValidationReason(data);
  if (reason && MANUAL_REVIEW_MESSAGES[reason]) {
    return MANUAL_REVIEW_MESSAGES[reason];
  }
  if (data?.ai_status === "AI_PROVIDER_UNAVAILABLE") {
    return "Medical record saved with OCR text (AI classification is currently unavailable, so local extraction was used).";
  }
  if (data?.ai_status === "MANUAL_REVIEW_REQUIRED") {
    return "Original saved. No extracted medical information was saved. Manual review required.";
  }
  return "Medical record saved.";
}

export const recordsApi = {
  getRecords: (search, signal, profileId) => apiClient.get(search ? `/patient/records?search=${encodeURIComponent(search)}` : "/patient/records", {
    signal,
    headers: profileId ? { "X-Patient-Profile-ID": String(profileId) } : undefined,
  }),
  uploadRecord: (formData, idempotencyKey) => apiClient.post("/records/upload", formData,
    idempotencyKey ? { headers: { "Idempotency-Key": idempotencyKey } } : {}),
  retryExtraction: (id, deidentifiedAttestation = false) =>
    apiClient.post(`/records/${id}/retry-extraction?deidentified_attestation=${Boolean(deidentifiedAttestation)}`, {}),
  reviewExtraction: (id, review) => apiClient.put(`/records/${id}/extraction-review`, review),
  deleteRecord: (id) => apiClient.delete(`/records/${id}`),
  getRecordPreview: (fileUrl) => apiClient.downloadFile(fileUrl),
  async openRecordPreview(fileUrl) {
    const preview = window.open("about:blank", "_blank");
    if (!preview) throw new Error("Allow pop-ups to open the document preview.");
    preview.opener = null;
    try {
      const blob = await apiClient.downloadFile(fileUrl);
      const objectUrl = URL.createObjectURL(blob);
      preview.location.replace(objectUrl);
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
    } catch (error) {
      preview.close();
      throw error;
    }
  },
};
