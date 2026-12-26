import { useEffect, useRef, useState } from "react";
import MedicalRecordCard from "../components/MedicalRecordCard";
import SecureFileViewer from "../components/SecureFileViewer";
import LoadingSkeleton from "../components/LoadingSkeleton";
import Modal from "../components/ui/Modal";
import { useMedicalRecords } from "../context/medicalRecords";
import { describeManualReview, recordsApi } from "../api/records";

const uploadTypes = { PRESCRIPTIONS: "prescription", SCANS: "scan", REPORTS: "report" };

function classifyUploadError(error) {
  const status = error?.status;
  const raw = error instanceof Error && error.message ? error.message : "";
  const lower = raw.toLowerCase();

  if (status === 401 || status === 403) {
    return "Authentication or permission failure: your session may have expired or you lack access. Please sign in again.";
  }
  if (status === 413 || lower.includes("exceed") || lower.includes("10mb") || lower.includes("10 mb") || lower.includes("megapixels")) {
    return raw || "File size exceeded: upload a JPG, PNG, WebP, or PDF smaller than 10 MB.";
  }
  if (status === 415) {
    return raw || "Unsupported file format or file extension mismatch. Upload a valid JPG, PNG, WebP, or PDF.";
  }
  if (status === 422) {
    return raw || "Corrupted or unreadable file. Export the file again and retry.";
  }
  return raw || "Unable to process this file right now. You can retry or enable 'Save original without extracting medical information'.";
}

function PatientMedicalRecords() {
  const { records, loading: recordsLoading, error: contextError, fetchRecords, addRecord, removeRecord } = useMedicalRecords();
  const [uploading, setUploading] = useState(false);
  const [recordsError, setRecordsError] = useState("");
  const [uploadMessage, setUploadMessage] = useState("");
  const [recordFile, setRecordFile] = useState(null);
  const [saveWithoutExtraction, setSaveWithoutExtraction] = useState(false);
  const [deidentifiedAttestation, setDeidentifiedAttestation] = useState(false);
  const uploadAttempt = useRef({ key: null, pending: false });
  const [activeTab, setActiveTab] = useState("PRESCRIPTIONS");
  const [notes, setNotes] = useState("");
  const [recordSearch, setRecordSearch] = useState("");
  const [viewingRecordId, setViewingRecordId] = useState(null);
  const [viewerFile, setViewerFile] = useState(null);
  const [deleteCandidate, setDeleteCandidate] = useState(null);
  const [deletingRecordId, setDeletingRecordId] = useState(null);
  const [retryingRecordId, setRetryingRecordId] = useState(null);
  const [toast, setToast] = useState(null);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => () => {
    if (viewerFile?.url) window.URL.revokeObjectURL(viewerFile.url);
  }, [viewerFile]);

  function handleFileSelection(file) {
    uploadAttempt.current.key = file ? window.crypto.randomUUID() : null;
    setUploadMessage("");
    setRecordsError("");
    if (!file) {
      setRecordFile(null);
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setRecordsError("File size should be less than 10MB.");
      setToast({ type: "danger", message: "File size should be less than 10MB." });
      setRecordFile(null);
      return;
    }
    setRecordFile(file);
  }

  async function handleRecordUpload(e) {
    e.preventDefault();
    if (uploadAttempt.current.pending) return;
    if (!recordFile) {
      setRecordsError("Choose an image or PDF before uploading.");
      return;
    }
    const formData = new FormData();
    formData.append("record_type", uploadTypes[activeTab]);
    formData.append("notes", notes);
    formData.append("save_without_extraction", String(saveWithoutExtraction));
    formData.append("deidentified_attestation", String(deidentifiedAttestation));
    formData.append("file", recordFile);
    uploadAttempt.current.pending = true;
    setUploading(true);
    setRecordsError("");
    setUploadMessage("");
    try {
      const data = await recordsApi.uploadRecord(formData, uploadAttempt.current.key);
      addRecord(data);
      setRecordFile(null);
      setSaveWithoutExtraction(false);
      setNotes("");
      setUploadMessage(describeManualReview(data));
    } catch (error) {
      const message = classifyUploadError(error);
      setRecordsError(message);
      setToast({ type: "danger", message });
    } finally {
      uploadAttempt.current.pending = false;
      setUploading(false);
    }
  }

  async function handleViewRecord(record) {
    setViewingRecordId(record.id);
    setRecordsError("");
    try {
      // recordsApi.getRecordPreview calls apiClient.downloadFile and returns a Blob
      const data = await recordsApi.getRecordPreview(record.file_url);

      const objectUrl = window.URL.createObjectURL(data);
      setViewerFile({ url: objectUrl, filename: record.original_filename, mimeType: data.type || "" });
    } catch (error) {
      setRecordsError(error instanceof Error ? error.message : "Could not open this file.");
    } finally {
      setViewingRecordId(null);
    }
  }

  function closeViewer() {
    setViewerFile(null);
  }

  async function confirmDeleteRecord() {
    if (!deleteCandidate) return;
    setDeletingRecordId(deleteCandidate.id);
    setRecordsError("");
    try {
      await recordsApi.deleteRecord(deleteCandidate.id);
      removeRecord(deleteCandidate.id);
      setDeleteCandidate(null);
      setToast({ type: "success", message: "Medical record deleted permanently." });
    } catch (error) {
      const message = error instanceof Error ? error.message : "Could not delete this medical record.";
      setRecordsError(message);
      setToast({ type: "danger", message });
    } finally {
      setDeletingRecordId(null);
    }
  }

  async function handleRetryExtraction(record, inlineAttested = false) {
    if (!record?.id || retryingRecordId) return;
    let attested = Boolean(inlineAttested || deidentifiedAttestation);
    const reason = String(record?.validation_errors || "").toLowerCase();
    if (!attested && reason.includes("unapproved_document")) {
      const confirmed = window.confirm(
        "This record was saved without external OCR/AI because it needs privacy/synthetic confirmation. Confirm that this document is synthetic or de-identified to run OCR.Space + Gemini extraction?"
      );
      if (!confirmed) return;
      attested = true;
    }
    setRetryingRecordId(record.id);
    setRecordsError("");
    setUploadMessage("");
    try {
      const updated = await recordsApi.retryExtraction(record.id, attested);
      await fetchRecords(true);
      const summaryMessage = describeManualReview(updated);
      setUploadMessage(summaryMessage);
      setToast({
        type: updated?.ai_status === "MANUAL_REVIEW_REQUIRED" ? "danger" : "success",
        message: summaryMessage,
      });
    } catch (error) {
      const message = classifyUploadError(error);
      setRecordsError(message);
      setToast({ type: "danger", message });
    } finally {
      setRetryingRecordId(null);
    }
  }

  const recordsList = Array.isArray(records) ? records : [];

  const categorizeRecord = (record) => {
    let type = record?.document_type || "other";
    if (record?.ai_structured_data) {
      if (typeof record.ai_structured_data === "object") {
        type = record.ai_structured_data.document_type || type;
      } else if (typeof record.ai_structured_data === "string") {
        try {
          const parsed = JSON.parse(record.ai_structured_data);
          type = parsed.document_type || type;
        } catch { /* Older records can contain incomplete AI metadata. */ }
      }
    }
    type = type.toLowerCase();
    if (["other", "unknown"].includes(type)) {
      if (record?.record_type === "prescription") return "PRESCRIPTIONS";
      if (record?.record_type === "scan") return "SCANS";
    }
    
    if (["prescription", "eye_prescription"].includes(type)) return "PRESCRIPTIONS";
    if (["radiology_report", "mri", "ct_scan", "xray", "ultrasound_report", "ecg_report"].includes(type)) return "SCANS";
    return "REPORTS";
  };
  
  const filteredRecordsList = recordsList.filter(r => categorizeRecord(r) === activeTab);

  const groupedRecords = filteredRecordsList.reduce((groups, record) => {
    if (!record) return groups;
    const date = new Date(record.uploaded_at);
    const label = Number.isNaN(date.getTime())
      ? "Undated"
      : date.toLocaleDateString(undefined, { month: "long", year: "numeric" });
    if (!groups[label]) groups[label] = [];
    groups[label].push(record);
    return groups;
  }, {});

  // Debounced search logic to trigger server-side search
  useEffect(() => {
    const delayDebounceFn = setTimeout(() => {
      fetchRecords(true, recordSearch);
    }, recordSearch ? 450 : 0);

    return () => clearTimeout(delayDebounceFn);
  }, [recordSearch, fetchRecords]);

  return (
    <div className="max-w-6xl mx-auto animate-fade-in pb-12">
      <div className="mb-8">
        <h1 className="text-3xl font-extrabold tracking-tight text-slate-900 mb-2">Medical Records</h1>
        <p className="text-slate-500">Upload prescriptions, reports, scans, and other documents.</p>
      </div>

      {toast && (
        <div className={`mb-6 p-4 rounded-xl font-medium ${toast.type === "success" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700"}`}>
          {toast.message}
        </div>
      )}

      <Modal
        isOpen={Boolean(deleteCandidate)}
        onClose={() => {
          if (deletingRecordId !== deleteCandidate?.id) setDeleteCandidate(null);
        }}
        title="Delete Record"
        size="md"
        closeLabel="Cancel delete"
        footer={
          <div className="flex justify-end gap-3">
            <button
              type="button"
              onClick={() => setDeleteCandidate(null)}
              disabled={deletingRecordId === deleteCandidate?.id}
              className="px-4 py-2 text-slate-600 bg-slate-100 hover:bg-slate-200 rounded-xl font-medium transition-colors"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={confirmDeleteRecord}
              disabled={deletingRecordId === deleteCandidate?.id}
              className="px-4 py-2 bg-red-600 text-white hover:bg-red-700 rounded-xl font-medium transition-colors"
            >
              {deletingRecordId === deleteCandidate?.id ? "Deleting..." : "Delete"}
            </button>
          </div>
        }
      >
        <p className="text-slate-600 text-sm">
          Are you sure you want to permanently delete this medical record? The file, OCR text, and AI metadata will be removed.
        </p>
      </Modal>

      <SecureFileViewer file={viewerFile} onClose={closeViewer} />

      <section className="bg-white border border-slate-200 rounded-2xl p-5 sm:p-6 shadow-sm">
        {/* Redesigned Search UI */}
        <div className="mb-6 relative flex items-center">
          <span className="absolute left-4 text-slate-400">
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
          </span>
          <input
            type="text"
            placeholder="Search records, doctors, hospitals, medicines..."
            value={recordSearch}
            onChange={(e) => setRecordSearch(e.target.value)}
            className="w-full pl-12 pr-12 py-3 border border-slate-200 bg-white rounded-xl outline-none focus:border-blue-500 transition-colors text-sm font-semibold shadow-inner"
          />
          {recordSearch && (
            <button
              type="button"
              onClick={() => setRecordSearch("")}
              className="absolute right-4 text-slate-400 hover:text-slate-600 focus:outline-none"
            >
              <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          )}
        </div>
        <div className="mb-6 flex flex-wrap gap-2">
          {["prescription", "blood report", "fever"].map((chip) => (
            <button key={chip} type="button" onClick={() => setRecordSearch(chip)} className="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-600 text-sm rounded-full transition-colors">
              {chip}
            </button>
          ))}
        </div>

        <form id="medical-upload" onSubmit={handleRecordUpload} className="mb-8 space-y-4">
          <div className="grid grid-cols-1 items-end gap-4 sm:grid-cols-2">
            <label className="flex flex-col gap-1 text-sm font-medium text-slate-700">
              Document category
              <select value={activeTab} onChange={(event) => setActiveTab(event.target.value)} disabled={uploading}
                className="rounded-xl border border-slate-300 bg-white px-4 py-3">
                <option value="PRESCRIPTIONS">Prescription</option>
                <option value="SCANS">Scan</option>
                <option value="REPORTS">Report</option>
              </select>
            </label>
            <input type="text" placeholder="Notes (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} disabled={uploading} className="px-4 py-3 border border-slate-300 rounded-xl focus:ring-2 focus:ring-blue-500 outline-none" />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="flex items-center justify-center px-4 py-3 border-2 border-dashed border-blue-300 bg-blue-50 text-blue-700 hover:bg-blue-100 hover:border-blue-400 rounded-xl cursor-pointer font-medium transition-colors">
              Upload Image/PDF
              <input type="file" accept=".jpg,.jpeg,.png,.webp,.pdf" onChange={(e) => { handleFileSelection(e.target.files?.[0]); e.target.value = ""; }} disabled={uploading} className="sr-only" />
            </label>
            <label className="flex items-center justify-center px-4 py-3 border border-slate-300 bg-white text-slate-700 hover:bg-slate-50 rounded-xl cursor-pointer font-medium transition-colors">
              Camera Capture
              <input type="file" accept="image/*" capture="environment" onChange={(e) => { handleFileSelection(e.target.files?.[0]); e.target.value = ""; }} disabled={uploading} className="sr-only" />
            </label>
          </div>
          {recordFile && <p className="p-3 bg-blue-50 text-blue-700 rounded-xl text-sm font-medium">Selected file: {recordFile.name}</p>}
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <input type="checkbox" checked={saveWithoutExtraction} disabled={uploading}
              onChange={(event) => setSaveWithoutExtraction(event.target.checked)} />
            Save original without extracting medical information
          </label>
          {!saveWithoutExtraction && (
            <label className="flex items-start gap-2 text-xs text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-xl p-3 cursor-pointer">
              <input
                type="checkbox"
                checked={deidentifiedAttestation}
                disabled={uploading}
                onChange={(event) => setDeidentifiedAttestation(event.target.checked)}
                className="mt-0.5"
              />
              <span>
                I confirm this document is synthetic or properly de-identified for external OCR.Space and Gemini AI extraction.
              </span>
            </label>
          )}
          <button type="submit" disabled={uploading} className="w-full px-4 py-3 bg-blue-600 text-white rounded-xl hover:bg-blue-700 disabled:opacity-50 font-medium transition-colors">
            {uploading ? (saveWithoutExtraction ? "Saving..." : "Uploading & Analyzing...") : "Save Medical Record"}
          </button>
        </form>

        {uploadMessage && <p role="status" className="mb-4 p-4 bg-emerald-50 text-emerald-700 rounded-xl">{uploadMessage}</p>}
        {(recordsError || contextError) && (
          <div className="mb-4 p-4 bg-red-50 text-red-700 rounded-xl">
            <p>{recordsError || contextError}</p>
            {recordFile && recordsError ? (
              <button type="submit" form="medical-upload" disabled={uploading} className="mt-3 rounded-lg bg-red-100 px-4 py-2 text-sm font-medium">Retry upload</button>
            ) : contextError && (
              <button type="button" onClick={() => { setRecordsError(""); fetchRecords(true, recordSearch); }} className="mt-3 rounded-lg bg-red-100 px-4 py-2 text-sm font-medium">Retry loading records</button>
            )}
          </div>
        )}

        {recordsLoading && <div className="mt-4"><LoadingSkeleton type="card" count={3} /></div>}

        {!recordsLoading && filteredRecordsList.length === 0 && !(recordsError || contextError) && (
          <div className="p-12 text-center bg-slate-50 border border-slate-200 rounded-2xl mt-6">
            <span className="text-5xl mb-4 block">🛡️</span>
            <h3 className="text-xl font-bold text-slate-800 mb-2">No medical records found in this category.</h3>
            <p className="text-slate-500 text-sm max-w-sm mx-auto">Upload your prescription, laboratory report, or diagnostic report.</p>
          </div>
        )}

        <div className="flex border-b border-slate-200 mb-6 gap-6">
          {["PRESCRIPTIONS", "SCANS", "REPORTS"].map((tab) => (
            <button
              key={tab}
              onClick={() => setActiveTab(tab)}
              className={`py-3 text-sm font-bold border-b-2 transition-colors ${
                activeTab === tab
                  ? "border-blue-600 text-blue-700"
                  : "border-transparent text-slate-500 hover:text-slate-700 hover:border-slate-300"
              }`}
            >
              {tab}
            </button>
          ))}
        </div>

        {!recordsLoading && filteredRecordsList.length > 0 && (
          <div className="space-y-8 mt-2">
            {Object.entries(groupedRecords).map(([monthLabel, monthRecords]) => (
              <div key={monthLabel}>
                <div className="mb-4 flex items-center justify-between">
                  <h3 className="text-lg font-bold text-slate-800">{monthLabel}</h3>
                  <span className="px-2.5 py-1 bg-slate-100 text-slate-600 text-xs font-semibold rounded-full">{(Array.isArray(monthRecords) ? monthRecords.length : 0)} records</span>
                </div>
                <div className="space-y-4">
                  {Array.isArray(monthRecords) && monthRecords.map((record) => (
                    <MedicalRecordCard
                      key={record?.id || Math.random()}
                      record={record}
                      searchQuery={recordSearch}
                      onView={handleViewRecord}
                      onDelete={setDeleteCandidate}
                      onRetryExtraction={handleRetryExtraction}
                      viewing={viewingRecordId === record?.id}
                      deleting={deletingRecordId === record?.id}
                      retrying={retryingRecordId === record?.id}
                      onRefresh={() => fetchRecords(true)}
                      showDelete
                      allowQr={true}
                    />
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export default PatientMedicalRecords;
