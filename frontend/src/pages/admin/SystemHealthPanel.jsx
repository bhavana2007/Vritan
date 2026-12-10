import { useCallback, useEffect, useState } from "react";
import { API_BASE, parseFastApiDetail } from "../../api";

const STATUS_BADGES = {
  available: { label: "Available", cls: "bg-emerald-50 text-emerald-700 border-emerald-200", dot: "bg-emerald-500" },
  configured: { label: "Configured", cls: "bg-blue-50 text-blue-700 border-blue-200", dot: "bg-blue-500" },
  quota_exhausted: { label: "Quota Exhausted", cls: "bg-amber-50 text-amber-800 border-amber-200", dot: "bg-amber-500" },
  unavailable: { label: "Unavailable", cls: "bg-rose-50 text-rose-700 border-rose-200", dot: "bg-rose-500" },
};

const EMAIL_MODES = {
  strict: "Individual allowlist",
  domains: "Allowlist and approved domains",
  pilot: "Time-limited registration pilot",
  production: "Production delivery",
};

async function govFetch(token, path, options = {}) {
  const isFormData = options.body instanceof FormData;
  const response = await fetch(`${API_BASE}/admin/governance${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(!isFormData && options.body ? { "Content-Type": "application/json" } : {}),
      ...(options.headers || {}),
    },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(parseFastApiDetail(body) || "Request failed.");
  }
  return body;
}

export function SystemHealthPanel({ token }) {
  const [snapshot, setSnapshot] = useState(null);
  const [approvedDocs, setApprovedDocs] = useState([]);
  const [recipients, setRecipients] = useState([]);
  const [recipientManagement, setRecipientManagement] = useState(false);
  const [emailPolicy, setEmailPolicy] = useState(null);
  const [emailMode, setEmailMode] = useState("");
  const [emailDailyLimit, setEmailDailyLimit] = useState("");
  const [pilotHours, setPilotHours] = useState("24");
  const [domains, setDomains] = useState([]);
  const [domainStatuses, setDomainStatuses] = useState([]);
  const [emailQuota, setEmailQuota] = useState(null);
  const [domain, setDomain] = useState("");
  const [inactiveDomainWarning, setInactiveDomainWarning] = useState(null);
  const [validationEmail, setValidationEmail] = useState("");
  const [validationResult, setValidationResult] = useState(null);
  const [validatingEmail, setValidatingEmail] = useState(false);
  const [emailBusy, setEmailBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [emailSectionNotice, setEmailSectionNotice] = useState(null);
  const [probingService, setProbingService] = useState("");
  const [newRecipientEmail, setNewRecipientEmail] = useState("");
  const [newRecipientLabel, setNewRecipientLabel] = useState("");
  const [newDocHash, setNewDocHash] = useState("");
  const [newDocLabel, setNewDocLabel] = useState("");
  const [savingPolicy, setSavingPolicy] = useState(false);

  const applyEmailPolicyResponse = (res) => {
    if (!res) return;
    if (res.policy) {
      setEmailPolicy(res.policy);
      setEmailMode(res.policy.mode);
      setEmailDailyLimit(String(res.policy.daily_limit));
      if (res.policy.mode !== "strict") {
        setInactiveDomainWarning(null);
      }
    }
    if (Array.isArray(res.domains)) setDomains(res.domains);
    if (Array.isArray(res.domain_statuses)) setDomainStatuses(res.domain_statuses);
    if (res.quota) setEmailQuota(res.quota);
  };

  const refreshRecipientsAndQuota = async () => {
    try {
      const [recData, emailData] = await Promise.all([
        govFetch(token, "/staging/allowed-recipients"),
        govFetch(token, "/email-policy"),
      ]);
      setRecipients(recData?.recipients || []);
      applyEmailPolicyResponse(emailData);
    } catch {
      // Primary call already reports any active error.
    }
  };

  const loadAll = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError("");
    try {
      const [intData, docsData, recData, emailData] = await Promise.all([
        govFetch(token, "/integrations"),
        govFetch(token, "/staging/approved-documents"),
        govFetch(token, "/staging/allowed-recipients"),
        govFetch(token, "/email-policy"),
      ]);
      setSnapshot(intData);
      setApprovedDocs(docsData?.documents || []);
      setRecipientManagement(recData?.enabled === true);
      setRecipients(recData?.recipients || []);
      applyEmailPolicyResponse(emailData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load integration health.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleProbe = async (service) => {
    setProbingService(service);
    setError("");
    setFeedback("");
    try {
      const res = await govFetch(token, `/integrations/test/${service}`, { method: "POST" });
      if (res?.snapshot) setSnapshot(res.snapshot);
      setFeedback(`${service.toUpperCase()}: ${res?.message || (res?.ok ? "OK" : "Unavailable")}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Live probe failed.");
    } finally {
      setProbingService("");
    }
  };

  const handlePolicyToggle = async (allowAttested, requireHashOnly) => {
    setSavingPolicy(true);
    setError("");
    setFeedback("");
    try {
      const updated = await govFetch(token, "/staging/document-policy", {
        method: "POST",
        body: JSON.stringify({ allow_attested_uploads: allowAttested, require_hash_only: requireHashOnly }),
      });
      setSnapshot((prev) => (prev ? { ...prev, document_policy: updated } : prev));
      setFeedback("Staging document processing policy updated.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update policy.");
    } finally {
      setSavingPolicy(false);
    }
  };

  const handleApproveFileUpload = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setError("");
    setFeedback("");
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await govFetch(
        token,
        `/staging/approved-documents/compute-hash?label=${encodeURIComponent(file.name)}`,
        { method: "POST", body: form }
      );
      setApprovedDocs(res?.documents || []);
      setFeedback(`Approved document digest ${String(res?.sha256 || "").slice(0, 16)}... for ${file.name}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not approve document digest.");
    }
  };

  const handleApproveHashSubmit = async (e) => {
    e.preventDefault();
    if (!newDocHash.trim()) return;
    setError("");
    setFeedback("");
    try {
      const res = await govFetch(token, "/staging/approved-documents", {
        method: "POST",
        body: JSON.stringify({ sha256: newDocHash.trim().toLowerCase(), label: newDocLabel.trim() || "Owner approved test document" }),
      });
      setApprovedDocs(res?.documents || []);
      setNewDocHash("");
      setNewDocLabel("");
      setFeedback("Approved document SHA-256 added.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add hash.");
    }
  };

  const handleRevokeDoc = async (sha256) => {
    setError("");
    try {
      const res = await govFetch(token, `/staging/approved-documents/${sha256}`, { method: "DELETE" });
      setApprovedDocs(res?.documents || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not revoke digest.");
    }
  };

  const handleAddRecipient = async (e) => {
    e.preventDefault();
    if (!newRecipientEmail.trim()) return;
    setError("");
    setFeedback("");
    try {
      const res = await govFetch(token, "/staging/allowed-recipients", {
        method: "POST",
        body: JSON.stringify({ email: newRecipientEmail.trim().toLowerCase(), label: newRecipientLabel.trim() || "Authorized test recipient" }),
      });
      setRecipients(res?.recipients || []);
      setNewRecipientEmail("");
      setNewRecipientLabel("");
      setFeedback("Authorized test recipient added.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add recipient.");
    }
  };

  const handleRemoveRecipient = async (email) => {
    setError("");
    try {
      const res = await govFetch(token, "/staging/allowed-recipients", {
        method: "DELETE",
        body: JSON.stringify({ email }),
      });
      setRecipients(res?.recipients || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove recipient.");
    }
  };

  const changeEmailPolicy = async (path, method, payload, onSuccess) => {
    setEmailBusy(true);
    setError("");
    setFeedback("");
    setEmailSectionNotice(null);
    try {
      onSuccess(await govFetch(token, `/email-policy${path}`, { method, body: JSON.stringify(payload) }));
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Email policy request failed.";
      setError(msg);
      setEmailSectionNotice({ type: "error", message: msg });
    } finally {
      setEmailBusy(false);
    }
  };

  const persistEmailPolicy = (nextMode, nextDailyLimit, nextPilotHours, sourceLabel = "saved") => {
    changeEmailPolicy("", "PUT", {
      mode: nextMode,
      daily_limit: Number(nextDailyLimit),
      pilot_hours: nextMode === "pilot" ? Number(nextPilotHours) : null,
    }, (res) => {
      applyEmailPolicyResponse(res);
      setInactiveDomainWarning(null);
      const modeLabel = EMAIL_MODES[res.policy.mode] || res.policy.mode;
      const msg = sourceLabel === "shortcut"
        ? `Delivery mode updated and saved: ${modeLabel}. Domain-based delivery is now active.`
        : `Email delivery policy saved (${modeLabel}).`;
      setFeedback(msg);
      setEmailSectionNotice({ type: "success", message: msg });
    });
  };

  const saveEmailPolicy = (e) => {
    e.preventDefault();
    persistEmailPolicy(emailMode, emailDailyLimit, pilotHours, "saved");
  };

  const updateDomain = (method, value) => changeEmailPolicy("/domains", method, { domain: value.trim() }, (res) => {
    applyEmailPolicyResponse(res);
    const trimmed = value.trim().toLowerCase();
    if (method === "POST") setDomain("");
    if (method === "POST" && (res.policy?.mode || emailPolicy?.mode) === "strict") {
      const eligibleModes = (res.policy?.allowed_modes || emailPolicy?.allowed_modes || []).filter(
        (m) => m === "domains" || m === "pilot",
      );
      setInactiveDomainWarning({
        domain: trimmed,
        eligibleModes,
        targetMode: eligibleModes[0] || "",
        confirming: false,
      });
      setFeedback("Domain authorized, but domain-based delivery is inactive under strict mode.");
      return;
    }
    const msg = method === "POST" ? "Domain authorized." : "Domain authorization removed.";
    setFeedback(msg);
    setEmailSectionNotice({ type: "success", message: msg });
  });

  const handleValidateEmailPolicy = async (e) => {
    e.preventDefault();
    if (!validationEmail.trim()) return;
    setValidatingEmail(true);
    setError("");
    try {
      const res = await govFetch(token, "/email-policy/validate", {
        method: "POST",
        body: JSON.stringify({ email: validationEmail.trim() }),
      });
      setValidationResult(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not validate email delivery policy.");
    } finally {
      setValidatingEmail(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-extrabold text-slate-900">Integration Health & Staging Controls</h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Live service availability, provider budgets, redacted diagnostics, and owner staging governance. No secrets or passwords are exposed.
          </p>
        </div>
        <button
          type="button"
          onClick={loadAll}
          disabled={loading}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          {loading ? "Checking..." : "Refresh All"}
        </button>
      </div>

      {snapshot?.mode && (
        <div className="flex flex-wrap gap-2 text-xs font-bold">
          <span className="px-2.5 py-1 rounded-full bg-slate-100 text-slate-700">Env: {snapshot.mode.app_environment}</span>
          <span className={`px-2.5 py-1 rounded-full ${snapshot.mode.full_staging_enabled ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>
            {snapshot.mode.full_staging_enabled ? "Full-Featured Staging Active" : "Legacy / Partial Mode"}
          </span>
          <span className="px-2.5 py-1 rounded-full bg-blue-50 text-blue-800">
            DB Isolation: {snapshot.mode.isolated_sqlite ? "Isolated SQLite Staging" : "Standard DB"}
          </span>
        </div>
      )}

      {feedback && (
        <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-semibold text-emerald-900">
          {feedback}
        </div>
      )}
      {error && (
        <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-semibold text-rose-800">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {(snapshot?.services || []).map((svc) => {
          const badge = STATUS_BADGES[svc.status] || STATUS_BADGES.unavailable;
          const budget = svc.budget;
          return (
            <div key={svc.service} className="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-slate-900">{svc.label}</h3>
                  <p className="text-[11px] text-slate-500">
                    Configured: {svc.configured ? "Yes" : "No"}
                    {svc.details?.model ? ` · Model: ${svc.details.model}` : ""}
                    {svc.details?.project_id ? ` · Project: ${svc.details.project_id}` : ""}
                    {svc.details?.dialect ? ` · Dialect: ${svc.details.dialect}` : ""}
                    {svc.details?.transport ? ` · Transport: ${svc.details.transport}` : ""}
                    {svc.details?.mode ? ` · Mode: ${svc.details.mode}` : ""}
                  </p>
                </div>
                <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-[11px] font-bold ${badge.cls}`}>
                  <span className={`w-1.5 h-1.5 rounded-full ${badge.dot}`} />
                  {badge.label}
                </span>
              </div>

              {budget && (
                <div className="bg-slate-50 rounded-xl p-2.5 text-xs space-y-1 border border-slate-100">
                  <div className="flex justify-between font-semibold text-slate-700">
                    <span>Daily Usage</span>
                    <span>{budget.daily_used} / {budget.daily_limit} ({budget.daily_remaining} remaining)</span>
                  </div>
                  {budget.monthly_limit !== null && (
                    <div className="flex justify-between font-semibold text-slate-600">
                      <span>Monthly Usage</span>
                      <span>{budget.monthly_used} / {budget.monthly_limit} ({budget.monthly_remaining} remaining)</span>
                    </div>
                  )}
                </div>
              )}

              <div className="text-[11px] text-slate-500 space-y-0.5">
                {svc.last_success_at && (
                  <p className="text-emerald-700">
                    Last success ({svc.last_operation || "ok"}): {new Date(svc.last_success_at).toLocaleString()}
                  </p>
                )}
                {svc.last_error && (
                  <p className="text-rose-700 font-medium">Diagnostic: {svc.last_error}</p>
                )}
              </div>

              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={() => handleProbe(svc.service)}
                  disabled={probingService === svc.service}
                  className="rounded-lg border border-slate-300 px-3 py-1 text-xs font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {probingService === svc.service ? "Testing..." : "Run Live Probe"}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* Document Approval Policy & Dynamic Test Document Registry */}
      <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-base font-bold text-slate-900">Staging OCR / Gemini Document Approval Controls</h3>
            <p className="text-xs text-slate-500">
              Control whether patient/lab uploads with explicit synthetic or de-identified attestation can run OCR.Space + Gemini directly, or require pre-approved file digests.
            </p>
          </div>
          {snapshot?.document_policy && (
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <label className="flex items-center gap-1.5 font-semibold text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(snapshot.document_policy.allow_attested_uploads)}
                  disabled={savingPolicy}
                  onChange={(e) => handlePolicyToggle(e.target.checked, Boolean(snapshot.document_policy.require_hash_only))}
                />
                Allow Attested Synthetic / De-identified Uploads
              </label>
              <label className="flex items-center gap-1.5 font-semibold text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(snapshot.document_policy.require_hash_only)}
                  disabled={savingPolicy}
                  onChange={(e) => handlePolicyToggle(Boolean(snapshot.document_policy.allow_attested_uploads), e.target.checked)}
                />
                Strict Pre-Approved SHA-256 Only
              </label>
            </div>
          )}
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="space-y-2">
            <label className="block text-xs font-bold text-slate-700">Approve New Test Document Directly (Hash Only, File Not Stored)</label>
            <input
              type="file"
              onChange={handleApproveFileUpload}
              className="block w-full text-xs text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-bold file:bg-blue-50 file:text-blue-700 hover:file:bg-blue-100"
            />
          </div>
          <form onSubmit={handleApproveHashSubmit} className="space-y-2">
            <label className="block text-xs font-bold text-slate-700">Or Add SHA-256 Digest Manually</label>
            <div className="flex gap-2">
              <input
                type="text"
                placeholder="64-char SHA-256 hex"
                value={newDocHash}
                onChange={(e) => setNewDocHash(e.target.value)}
                className="flex-1 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs font-mono"
              />
              <input
                type="text"
                placeholder="Label"
                value={newDocLabel}
                onChange={(e) => setNewDocLabel(e.target.value)}
                className="w-32 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              />
              <button type="submit" className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-bold text-white">
                Add
              </button>
            </div>
          </form>
        </div>

        {approvedDocs.length > 0 && (
          <div className="overflow-x-auto border border-slate-200 rounded-xl max-h-48 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="p-2">SHA-256 Digest</th>
                  <th className="p-2">Label</th>
                  <th className="p-2">Source</th>
                  <th className="p-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {approvedDocs.map((doc) => (
                  <tr key={doc.sha256}>
                    <td className="p-2 font-mono">{doc.sha256.slice(0, 16)}...{doc.sha256.slice(-8)}</td>
                    <td className="p-2">{doc.label}</td>
                    <td className="p-2">{doc.source}</td>
                    <td className="p-2">
                      {doc.source !== "environment" && (
                        <button type="button" onClick={() => handleRevokeDoc(doc.sha256)} className="text-rose-600 font-bold hover:underline">
                          Revoke
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {emailPolicy && (() => {
        const resolvedDomainStatuses = domainStatuses.length === domains.length
          ? domainStatuses
          : domains.map((entry) => ({
              domain: entry,
              active: emailPolicy.mode !== "strict",
              status_reason: emailPolicy.mode === "strict"
                ? "Inactive while Individual allowlist (strict) mode is active."
                : "Active under current delivery mode.",
            }));
        const activeDomains = resolvedDomainStatuses.filter((item) => item.active);
        const inactiveDomains = resolvedDomainStatuses.filter((item) => !item.active);
        const dailyUsed = emailQuota?.daily_used ?? 0;
        const dailyLimit = emailQuota?.daily_limit ?? emailPolicy.daily_limit;
        const dailyRemaining = emailQuota?.daily_remaining ?? Math.max(0, dailyLimit - dailyUsed);

        return (
          <section className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-bold text-slate-900">Email Delivery Policy</h3>
                <p className="text-xs text-slate-500">
                  Effective delivery mode, domain activation status, quota counters, and test-address validation.
                </p>
                {emailPolicy.pilot_until && <p className="text-xs text-amber-700 font-semibold mt-1">
                  Pilot ends on {new Date(emailPolicy.pilot_until).toLocaleString()}. Strict allowlist mode resumes automatically.
                </p>}
              </div>
              <span className={`rounded-full px-3 py-1 text-xs font-bold border ${
                emailPolicy.mode === "strict"
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-emerald-300 bg-emerald-50 text-emerald-900"
              }`}>
                Effective Mode: {EMAIL_MODES[emailPolicy.mode] || emailPolicy.mode}
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Daily Email Quota (UTC)</p>
                <p className="text-sm font-extrabold text-slate-900 mt-0.5">
                  {dailyUsed} / {dailyLimit} used · <span className="text-emerald-700">{dailyRemaining} remaining</span>
                </p>
                {emailQuota?.monthly_limit != null && (
                  <p className="text-[11px] text-slate-500 mt-0.5">
                    Monthly staging budget: {emailQuota.monthly_used} / {emailQuota.monthly_limit} ({emailQuota.monthly_remaining} left)
                  </p>
                )}
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Per-Recipient Limit (UTC)</p>
                <p className="text-sm font-extrabold text-slate-900 mt-0.5">
                  {emailPolicy.recipient_daily_limit} attempts / address / day
                </p>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  {emailPolicy.updated_by ? `Last saved by ${emailPolicy.updated_by}` : "Using default configuration"}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-bold uppercase tracking-wider text-slate-500">Authorized Domains</p>
                <p className="text-sm font-extrabold text-slate-900 mt-0.5">
                  {activeDomains.length} active · <span className={inactiveDomains.length ? "text-amber-700" : "text-slate-600"}>{inactiveDomains.length} inactive</span>
                </p>
                <p className="text-[11px] text-slate-500 mt-0.5">
                  {emailPolicy.mode === "strict"
                    ? "Switch to Approved domains or Pilot mode to activate listed domains."
                    : "Listed exact domains are active for delivery."}
                </p>
              </div>
            </div>

            {inactiveDomainWarning && emailPolicy.mode === "strict" && (
              <div role="alert" className="rounded-xl border-2 border-amber-400 bg-amber-50 p-4 space-y-3">
                <p className="text-xs font-extrabold text-amber-950">
                  Domain authorized successfully, but domain-based delivery is inactive under your current delivery mode.
                </p>
                <p className="text-xs text-amber-900">
                  Authorized domain <strong>{inactiveDomainWarning.domain}</strong> will not permit recipient emails until delivery mode is switched out of {EMAIL_MODES.strict}.
                </p>
                {inactiveDomainWarning.eligibleModes.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <label className="text-xs font-semibold text-amber-950 flex items-center gap-2">
                      Target delivery mode:
                      <select
                        value={inactiveDomainWarning.targetMode}
                        onChange={(e) => setInactiveDomainWarning((prev) => prev ? { ...prev, targetMode: e.target.value, confirming: false } : prev)}
                        className="rounded-lg border border-amber-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-900"
                      >
                        {inactiveDomainWarning.eligibleModes.map((m) => (
                          <option key={m} value={m}>{EMAIL_MODES[m] || m}</option>
                        ))}
                      </select>
                    </label>
                    {!inactiveDomainWarning.confirming ? (
                      <button
                        type="button"
                        disabled={emailBusy || !inactiveDomainWarning.targetMode}
                        onClick={() => setInactiveDomainWarning((prev) => prev ? { ...prev, confirming: true } : prev)}
                        className="rounded-lg bg-amber-700 hover:bg-amber-800 px-3 py-1.5 text-xs font-bold text-white disabled:opacity-50"
                      >
                        Switch delivery mode...
                      </button>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-300 bg-white px-3 py-2">
                        <span className="text-xs font-bold text-slate-900">
                          Confirm saving {EMAIL_MODES[inactiveDomainWarning.targetMode]} as the active delivery mode?
                        </span>
                        <button
                          type="button"
                          disabled={emailBusy}
                          onClick={() => persistEmailPolicy(inactiveDomainWarning.targetMode, emailDailyLimit, pilotHours, "shortcut")}
                          className="rounded-lg bg-emerald-700 hover:bg-emerald-800 px-3 py-1 text-xs font-bold text-white disabled:opacity-50"
                        >
                          Confirm &amp; Save Mode
                        </button>
                        <button
                          type="button"
                          disabled={emailBusy}
                          onClick={() => setInactiveDomainWarning((prev) => prev ? { ...prev, confirming: false } : prev)}
                          className="rounded-lg border border-slate-300 bg-white px-3 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="text-xs font-semibold text-amber-900">
                    EMAIL_POLICY_MODE is locked to strict by environment configuration.
                  </p>
                )}
              </div>
            )}

            {emailSectionNotice && (
              <div
                role={emailSectionNotice.type === "error" ? "alert" : "status"}
                className={`rounded-xl border p-3 text-xs font-semibold ${
                  emailSectionNotice.type === "error"
                    ? "border-rose-200 bg-rose-50 text-rose-800"
                    : "border-emerald-200 bg-emerald-50 text-emerald-900"
                }`}
              >
                {emailSectionNotice.message}
              </div>
            )}

            <form onSubmit={saveEmailPolicy} className="flex flex-wrap items-end gap-3">
              <label className="grid gap-1 text-xs font-semibold">
                Delivery mode
                <select value={emailMode} onChange={(e) => setEmailMode(e.target.value)}
                  className="rounded-lg border border-slate-300 px-3 py-2">
                  {emailPolicy.allowed_modes.map((mode) => <option value={mode} key={mode}>{EMAIL_MODES[mode]}</option>)}
                </select>
              </label>
              <label className="grid gap-1 text-xs font-semibold">
                Daily attempt quota (UTC)
                <input type="number" min="1" max={emailPolicy.max_daily_limit} required
                  value={emailDailyLimit} onChange={(e) => setEmailDailyLimit(e.target.value)}
                  className="w-40 rounded-lg border border-slate-300 px-3 py-2" />
              </label>
              {emailMode === "pilot" && <label className="grid gap-1 text-xs font-semibold">
                Pilot duration (hours)
                <input type="number" min="1" max="168" required value={pilotHours}
                  onChange={(e) => setPilotHours(e.target.value)}
                  className="w-32 rounded-lg border border-slate-300 px-3 py-2" />
              </label>}
              <button type="submit" disabled={emailBusy}
                className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-bold text-white disabled:opacity-50">
                Save policy
              </button>
            </form>
            {emailMode === "pilot" && <p className="text-xs text-slate-600">
              The pilot permits registration codes for real addresses and transactional mail to verified registrants for the selected duration.
            </p>}

            <form onSubmit={(e) => { e.preventDefault(); updateDomain("POST", domain); }}
              className="flex flex-wrap items-end gap-2 border-t border-slate-100 pt-4">
              <label className="grid gap-1 text-xs font-semibold">
                Authorized domain
                <input value={domain} onChange={(e) => setDomain(e.target.value)} required maxLength={253}
                  placeholder="your-organization.org" className="rounded-lg border border-slate-300 px-3 py-2" />
              </label>
              <button type="submit" disabled={emailBusy}
                className="rounded-lg bg-emerald-700 px-4 py-2 text-xs font-bold text-white disabled:opacity-50">
                Authorize domain
              </button>
              <p className="basis-full text-xs text-slate-500">Applies to exact domains in Approved domains and Pilot modes.</p>
            </form>

            {resolvedDomainStatuses.length > 0 && (
              <ul className="flex flex-wrap gap-2">
                {resolvedDomainStatuses.map((entry) => (
                  <li
                    key={entry.domain}
                    title={entry.status_reason}
                    className={`inline-flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs ${
                      entry.active
                        ? "border-emerald-200 bg-emerald-50 text-emerald-950"
                        : "border-amber-300 bg-amber-50 text-amber-950"
                    }`}
                  >
                    <span className="font-semibold">{entry.domain}</span>
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                      entry.active ? "bg-emerald-200/70 text-emerald-900" : "bg-amber-200/80 text-amber-900"
                    }`}>
                      {entry.active ? "Active" : "Inactive in strict mode"}
                    </span>
                    <button type="button" disabled={emailBusy} onClick={() => updateDomain("DELETE", entry.domain)}
                      className="font-bold text-rose-700 hover:underline">Revoke</button>
                  </li>
                ))}
              </ul>
            )}

            <div className="border-t border-slate-100 pt-4 space-y-3">
              <div>
                <h4 className="text-xs font-extrabold uppercase tracking-wider text-slate-700">
                  Validate Test Email Against Effective Policy
                </h4>
                <p className="text-xs text-slate-500">
                  Dry-run authorization, active domain match, SMTP readiness, and quota check without consuming quota or sending mail.
                </p>
              </div>
              <form onSubmit={handleValidateEmailPolicy} className="flex flex-wrap items-center gap-2">
                <label className="sr-only" htmlFor="validate-policy-email">Test email address</label>
                <input
                  id="validate-policy-email"
                  type="email"
                  required
                  value={validationEmail}
                  onChange={(e) => setValidationEmail(e.target.value)}
                  placeholder="applicant@your-organization.org"
                  className="flex-1 min-w-[220px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                />
                <button
                  type="submit"
                  disabled={validatingEmail || emailBusy}
                  className="rounded-lg bg-slate-800 hover:bg-slate-900 px-4 py-1.5 text-xs font-bold text-white disabled:opacity-50"
                >
                  {validatingEmail ? "Validating..." : "Validate Policy"}
                </button>
              </form>
              {validationResult && (
                <div
                  role="status"
                  className={`rounded-xl border p-3 text-xs space-y-1.5 ${
                    validationResult.can_deliver_otp
                      ? "border-emerald-200 bg-emerald-50 text-emerald-950"
                      : "border-amber-200 bg-amber-50 text-amber-950"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold">{validationResult.email}</span>
                    <span className="font-bold">
                      {validationResult.can_deliver_otp ? "Ready for OTP Delivery" : "Blocked / Not Deliverable"}
                    </span>
                  </div>
                  <p>{validationResult.reason}</p>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] font-semibold text-slate-700">
                    <span>Mode: {EMAIL_MODES[validationResult.mode] || validationResult.mode}</span>
                    <span>OTP authorized: {validationResult.authorized_for_otp ? "Yes" : "No"}</span>
                    <span>Transactional: {validationResult.authorized_for_transactional ? "Yes" : "No"}</span>
                    {validationResult.recipient_quota && (
                      <span>
                        Recipient quota: {validationResult.recipient_quota.used} / {validationResult.recipient_quota.limit} ({validationResult.recipient_quota.remaining} left)
                      </span>
                    )}
                    {validationResult.global_quota && (
                      <span>
                        Global daily: {validationResult.global_quota.daily_used} / {validationResult.global_quota.daily_limit} ({validationResult.global_quota.daily_remaining} left)
                      </span>
                    )}
                    {validationResult.smtp && (
                      <span>
                        Transport: {validationResult.smtp.available ? `Ready (${validationResult.smtp.transport})` : `Unavailable (${validationResult.smtp.reason || validationResult.smtp.transport})`}
                      </span>
                    )}
                  </div>
                </div>
              )}
            </div>
          </section>
        );
      })()}

      {recipientManagement && <div className="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4">
        <div>
          <h3 className="text-base font-bold text-slate-900">Authorized Email Addresses</h3>
          <p className="text-xs text-slate-500">
            Authorize individual tester addresses, inspect recipient-specific daily quota usage, and send delivery checks.
          </p>
        </div>

        <form onSubmit={handleAddRecipient} className="flex flex-wrap gap-2">
          <label className="sr-only" htmlFor="authorized-recipient-email">Test recipient email</label>
          <input id="authorized-recipient-email" name="email" autoComplete="email"
            type="email"
            required
            placeholder="tester@gmail.com"
            value={newRecipientEmail}
            onChange={(e) => setNewRecipientEmail(e.target.value)}
            className="flex-1 min-w-[200px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
          />
          <label className="sr-only" htmlFor="authorized-recipient-label">Recipient label</label>
          <input id="authorized-recipient-label" name="label"
            type="text"
            placeholder="Label (e.g. Owner Test Lab)"
            value={newRecipientLabel}
            onChange={(e) => setNewRecipientLabel(e.target.value)}
            className="w-48 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
          />
          <button type="submit" className="rounded-lg bg-emerald-700 px-4 py-1.5 text-xs font-bold text-white hover:bg-emerald-800">
            Authorize Recipient
          </button>
        </form>

        <div className="flex flex-wrap gap-2">
          {recipients.map((rec) => (
            <span key={rec.email} className="inline-flex flex-wrap items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs">
              <strong className="text-slate-800">{rec.email}</strong>
              <span className="text-slate-400">({rec.source})</span>
              {rec.quota && (
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                  rec.quota.remaining > 0 ? "bg-emerald-100 text-emerald-900" : "bg-rose-100 text-rose-800"
                }`}>
                  {rec.quota.used}/{rec.quota.limit} today · {rec.quota.remaining} left
                </span>
              )}
              <button type="button" disabled={emailBusy} className="font-bold text-slate-700 hover:underline"
                onClick={() => changeEmailPolicy("/test-delivery", "POST", { email: rec.email }, (res) => {
                  if (res.quota) setEmailQuota(res.quota);
                  refreshRecipientsAndQuota();
                  const msg = `SMTP accepted the message. Check the recipient inbox for “${res.subject}”.`;
                  setFeedback(msg);
                  setEmailSectionNotice({ type: "success", message: msg });
                })}>Send test email</button>
              {rec.source === "database" && (
                <button type="button" onClick={() => handleRemoveRecipient(rec.email)} className="text-rose-600 font-bold hover:underline">
                  Revoke
                </button>
              )}
            </span>
          ))}
        </div>
      </div>}
    </div>
  );
}
