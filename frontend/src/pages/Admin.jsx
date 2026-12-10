import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../hooks/useAuth";
import { API_BASE, parseFastApiDetail } from "../api";

import { Sidebar } from "./admin/components/Sidebar";
import { GovernanceOverview, GovernanceRecords, GovernanceStatus } from "./admin/GovernancePanels";
import RegistrationQueue from "./admin/RegistrationQueue";

// Reusable Verification Document View Modal
function VerificationDocModal({ token, docType, entityId, onClose }) {
  const [file, setFile] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!entityId) return;
    const controller = new AbortController();
    let documentUrl;
    setLoading(true);
    setError("");
    setFile(null);

    fetch(`${API_BASE}/admin/verification-document/${docType}/${entityId}`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then(async (res) => {
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          throw new Error(parseFastApiDetail(data) || "File not found");
        }
        const blob = await res.blob();
        if (controller.signal.aborted) return;
        documentUrl = URL.createObjectURL(blob);
        setFile({ url: documentUrl, type: blob.type });
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err.message || "Could not load document");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => {
      controller.abort();
      if (documentUrl) URL.revokeObjectURL(documentUrl);
    };
  }, [entityId, docType, token]);
  const extensions = { "application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp" };

  return (
    <div
      className="fixed inset-0 z-[130] flex items-center justify-center bg-black/60 p-4"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="verification-document-title"
        className="relative w-full max-w-3xl bg-white rounded-2xl shadow-2xl overflow-hidden flex flex-col border border-slate-200"
        style={{ maxHeight: "90vh" }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-200">
          <h2 id="verification-document-title" className="text-lg font-semibold text-slate-900">Verification Document</h2>
          <div className="flex gap-2 items-center">
            {file && (
              <a
                href={file.url}
                download={`verification_document.${extensions[file.type] || "file"}`}
                className="px-3 py-1.5 border border-blue-200 text-xs font-bold rounded-xl text-blue-700 hover:bg-blue-50"
              >
                Download
              </a>
            )}
            <button
              type="button"
              aria-label="Close verification document"
              onClick={onClose}
              className="text-slate-400 hover:text-slate-900 text-2xl leading-none"
            >
              &times;
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-auto p-4 bg-slate-50">
          {loading && (
            <div className="flex items-center justify-center h-48 text-slate-500">
              Loading document...
            </div>
          )}
          {error && (
            <div className="p-4 bg-red-50 border border-red-200 text-red-700 text-xs font-bold rounded-xl">{error}</div>
          )}
          {file && !loading && (
            file.type.startsWith("image/") ? (
              <img
                src={file.url}
                alt="Verification Document"
                className="max-w-full mx-auto rounded-xl border border-slate-200 shadow"
              />
            ) : <p className="py-4 text-slate-700">Download the document to review it.</p>
          )}
        </div>
      </div>
    </div>
  );
}

function Admin() {
  const { token, user, logout } = useAuth();
  const navigate = useNavigate();
  const [activeTab, setActiveTab] = useState("dashboard");
  const [document, setDocument] = useState(null);

  function handleLogout() {
    logout();
    navigate("/", { replace: true });
  }

  const viewDocument = (docType, entityId) => setDocument({ docType, entityId });
  let panel;
  if (activeTab === "dashboard") {
    panel = <GovernanceOverview token={token} />;
  } else if (activeTab === "verification") {
    panel = <RegistrationQueue token={token} onViewDoc={viewDocument} />;
  } else if (["accounts", "organizations", "audit"].includes(activeTab)) {
    panel = <GovernanceRecords key={activeTab} mode={activeTab} token={token} onViewDoc={viewDocument} />;
  } else {
    panel = <GovernanceStatus key={activeTab} token={token} mode={activeTab} user={user} />;
  }

  return (
    <div className="flex min-h-screen flex-col bg-[#F8FAFC] font-sans text-slate-900 lg:h-screen lg:flex-row lg:overflow-hidden">
      <Sidebar activeTab={activeTab} setActiveTab={setActiveTab} user={user} onLogout={handleLogout} />
      <main className="min-w-0 flex-1 overflow-auto p-4 md:p-8">
        <div className="mx-auto max-w-7xl">{panel}</div>
      </main>
      {document && <VerificationDocModal {...document} token={token} onClose={() => setDocument(null)} />}
    </div>
  );
}

export default Admin;
