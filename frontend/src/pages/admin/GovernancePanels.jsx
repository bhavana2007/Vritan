import { useEffect, useState } from "react";
import { API_BASE, parseFastApiDetail } from "../../api";
import { adminAuthService } from "../../services/authService";
import { googleAccountProof } from "../../services/accountService";
import { SystemHealthPanel } from "./SystemHealthPanel";

const kinds = { doctor: "Doctors", hospital: "Hospitals", branch: "Branches", pharmacy: "Pharmacies", lab: "Laboratories", government: "Government" };
const roles = { patient: "Patients", doctor: "Doctors", hospital_admin: "Hospital admins", branch_admin: "Branch admins", pharmacist: "Pharmacists", lab_tech: "Lab technicians", government_authority: "Government users", admin: "Super Admins" };
const states = ["PENDING", "UNDER_REVIEW", "APPROVED", "REJECTED", "RESUBMISSION_REQUIRED", "SUSPENDED", "REVOKED"];
const accountReasons = { SUSPEND: ["policy_violation", "account_security", "credential_expired"], REACTIVATE: ["issue_resolved", "credential_reverified"] };
const metrics = {
  patient_accounts: "Patient accounts", patient_profiles: "Patient profiles", doctors: "Doctors",
  verified_doctors: "Verified doctors", unverified_doctors: "Unverified doctors", hospitals: "Hospitals",
  branches: "Branches", pharmacies: "Pharmacies", laboratories: "Laboratories", pending_verifications: "Pending review",
  verified_stakeholders: "Verified stakeholder records", unverified_stakeholders: "Other stakeholder records",
  accounts_not_suspended: "Accounts without a suspension", suspended_accounts: "Suspended accounts",
  active_administrators: "Active Super Admins", appointments: "Appointments", prescriptions: "Prescriptions",
  dispense_receipts: "Dispensing receipts", diagnostic_orders: "Diagnostic orders", diagnostic_result_versions: "Diagnostic result versions",
  medical_records: "Medical records", audit_events_30_days: "Audit events in 30 days",
};
const fieldClass = "rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800";
const buttonClass = "rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold hover:bg-slate-100 disabled:opacity-50";
const primaryClass = "rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50";

const label = (value) => (value || "").replaceAll("_", " ").toLowerCase().replace(/^./, (first) => first.toUpperCase());
const number = (value) => Number(value).toLocaleString();

async function adminRequest(token, path, options) {
  const response = await fetch(`${API_BASE}/admin${path}`, {
    ...options, headers: { Authorization: `Bearer ${token}`, ...(options?.body && { "Content-Type": "application/json" }) },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(parseFastApiDetail(body) || "The request could not be completed.");
  return body;
}

function useAdminData(token, path, revision) {
  const [result, setResult] = useState({ path: null, data: null, error: "" });
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    adminRequest(token, path, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setResult({ path, revision, data, error: "" }); })
      .catch((error) => { if (!controller.signal.aborted) setResult({ path, revision, data: null, error: error.message }); });
    return () => controller.abort();
  }, [token, path, revision]);
  return result.path === path && result.revision === revision ? result : { data: null, error: "" };
}

function Feedback({ error, retry, loading }) {
  if (error) return <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{error} <button className={buttonClass} onClick={retry}>Retry</button></div>;
  if (loading) return <p role="status" className="p-4 text-slate-600">Loading…</p>;
  return null;
}

function AuditRows({ items }) {
  return <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200 bg-white">
    {items.map((item) => <li className="grid gap-1 p-3 text-sm sm:grid-cols-[1fr_auto]" key={item.id}>
      <div><p className="font-semibold">{label(item.event_type)}</p><p className="text-slate-600">{label(item.category)} · {item.actor_id ? `${label(item.actor_role) || "Account"} #${item.actor_id}` : "Actor unavailable"}{item.entity_id && ` · Record #${item.entity_id}`}</p>
        {item.reason && <p className="text-slate-600">{label(item.reason)}{item.previous && item.current && ` · ${label(item.previous)} → ${label(item.current)}`}</p>}</div>
      <div className="text-slate-600 sm:text-right"><p className="font-semibold">{label(item.status)}</p><time dateTime={item.created_at}>{item.created_at ? new Date(item.created_at.endsWith("Z") || /[+-]\d\d:\d\d$/.test(item.created_at) ? item.created_at : `${item.created_at}Z`).toLocaleString() : "Timestamp unavailable"}</time></div>
    </li>)}
  </ul>;
}

export function GovernanceOverview({ token }) {
  const [revision, setRevision] = useState(0);
  const { data, error } = useAdminData(token, "/governance/dashboard", revision);
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") setRevision((value) => value + 1);
    }, 30_000);
    return () => window.clearInterval(timer);
  }, []);
  return <section className="space-y-6">
    <div className="flex justify-between gap-3"><h1 className="text-2xl font-bold">Governance overview</h1><button className={buttonClass} onClick={() => setRevision((value) => value + 1)}>Refresh</button></div>
    <Feedback error={error} loading={!data} retry={() => setRevision((value) => value + 1)} />
    {data && <><dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {Object.entries(metrics).map(([key, title]) => <div key={key} className="rounded-xl border border-slate-200 bg-white p-4"><dt className="text-sm text-slate-600">{title}</dt><dd className="mt-2 text-2xl font-bold text-slate-900">{number(data.statistics[key])}</dd></div>)}
    </dl>
    <div className="grid gap-4 lg:grid-cols-2">
      {Object.entries(data.workflows || {}).map(([key, counts]) => <div className="rounded-xl border border-slate-200 bg-white p-4" key={key}>
        <h2 className="font-bold">{key === "pharmacy" ? "Prescription fulfillment" : "Diagnostic workflow"}</h2>
        {Object.keys(counts).length ? <dl className="mt-2 space-y-1">{Object.entries(counts).map(([state, count]) =>
          <div className="flex justify-between" key={state}><dt>{label(state)}</dt><dd>{number(count)}</dd></div>)}</dl>
          : <p className="mt-2 text-sm text-slate-600">No workflow records.</p>}
      </div>)}
    </div>
    <h2 className="text-lg font-bold">Recent governance activity</h2>{data.recent.length ? <AuditRows items={data.recent} /> : <p>No audit events recorded.</p>}</>}
  </section>;
}

function SelectFilter({ title, value, onChange, options }) {
  return <label className="grid gap-1 text-sm font-medium">{title}<select aria-label={title} className={fieldClass} value={value} onChange={(event) => onChange(event.target.value)}>
    {Object.entries(options).map(([key, title]) => <option key={key} value={key}>{title}</option>)}
  </select></label>;
}

export function GovernanceRecords({ token, mode, onViewDoc }) {
  const verification = mode !== "accounts" && mode !== "audit";
  const audit = mode === "audit";
  const [kind, setKind] = useState(mode === "organizations" ? "hospital" : "doctor");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState(mode === "verification" ? "PENDING" : "");
  const [verificationFilter, setVerificationFilter] = useState("");
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [organization, setOrganization] = useState("");
  const [branch, setBranch] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [decision, setDecision] = useState(null);
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const params = new URLSearchParams({ page, size: 20 });
  if (verification) { params.set("kind", kind); params.set("state", status || "ALL"); }
  if (!verification && !audit && role) params.set("role", role);
  if (!verification && status) params.set(audit ? "outcome" : "status", status);
  if (!verification && !audit && verificationFilter) params.set("verification", verificationFilter);
  if (audit && verificationFilter) params.set("category", verificationFilter);
  if (audit && start) params.set("start", `${start}T00:00:00Z`);
  if (audit && end) params.set("end", `${end}T23:59:59Z`);
  if ((!verification && !audit || kind === "branch" && verification) && organization && Number(organization) > 0) {
    params.set("organization_id", organization);
  }
  if (!verification && !audit && branch && Number(branch) > 0) params.set("branch_id", branch);
  if (search) params.set(audit ? "entity_id" : "search", search);
  const resource = audit ? "audit" : verification ? "verification" : "accounts";
  const { data, error } = useAdminData(token, `/governance/${resource}?${params}`, revision);
  const update = (setter) => (value) => { setter(value); setPage(1); setDecision(null); };

  async function submitDecision(event) {
    event.preventDefault();
    if (!decision || !reason || saving) return;
    const { row, action } = decision;
    const endpoint = verification ? `/organizations/${row.kind}/${row.id}/action` : `/governance/accounts/${row.role === "admin" ? "admin" : "user"}/${row.id}/status`;
    setSaving(true);
    setFeedback(null);
    try {
      const result = await adminRequest(token, endpoint, { method: "POST", body: JSON.stringify({ action, reason }) });
      setDecision(null);
      setFeedback({ message: result?.email_error ? `Decision recorded. ${result.email_error}` : "Decision recorded." });
      setPage(1);
      setRevision((value) => value + 1);
    } catch (error) { setFeedback({ error: true, message: error.message }); }
    finally { setSaving(false); }
  }

  const title = { accounts: "Stakeholder accounts", audit: "Audit log", verification: "Verification queue", organizations: "Organizations and branches" }[mode];
  const verificationOptions = Object.fromEntries(states.map((state) => [state, label(state)]));
  return <section className="space-y-4">
    <h1 className="text-2xl font-bold">{title}</h1>
    <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4">
      {verification && <SelectFilter title="Type" options={mode === "organizations" ? { hospital: "Hospitals", branch: "Branches", pharmacy: "Pharmacies", lab: "Laboratories" } : kinds} value={kind} onChange={update(setKind)} />}
      {!verification && !audit && <SelectFilter title="Role" options={{ "": "All stakeholder roles", ...roles }} value={role} onChange={update(setRole)} />}
      <SelectFilter title={audit ? "Outcome" : "Status"} options={verification ? { "": "All states", ...verificationOptions } : audit ? { "": "All outcomes", SUCCESS: "Success", FAILED: "Failed", DENIED: "Denied" } : { "": "All accounts", active: "No suspension", suspended: "Suspended" }} value={status} onChange={update(setStatus)} />
      {!verification && <SelectFilter title={audit ? "Category" : "Verification"} options={audit ? { "": "All categories", verification: "Verification", account: "Accounts", consent: "Consent", medical_access: "Medical access", branch_documents: "Branch documents", security: "Security", administration: "Administration" } : { "": "All states", ...verificationOptions }} value={verificationFilter} onChange={update(setVerificationFilter)} />}
      {(!verification && !audit || kind === "branch" && verification) && <label className="grid gap-1 text-sm font-medium">Organization ID<input className={fieldClass} type="number" min="1" value={organization} onChange={(event) => update(setOrganization)(event.target.value)} /></label>}
      {!verification && !audit && <label className="grid gap-1 text-sm font-medium">Branch ID<input className={fieldClass} type="number" min="1" value={branch} onChange={(event) => update(setBranch)(event.target.value)} /></label>}
      {audit && <><label className="grid gap-1 text-sm font-medium">From (UTC)<input className={fieldClass} type="date" value={start} onChange={(event) => update(setStart)(event.target.value)} /></label><label className="grid gap-1 text-sm font-medium">Through (UTC)<input className={fieldClass} type="date" value={end} onChange={(event) => update(setEnd)(event.target.value)} /></label></>}
      <form className="flex items-end gap-2" onSubmit={(event) => { event.preventDefault(); update(setSearch)(draft.trim()); }}>
        <label className="grid gap-1 text-sm font-medium">{audit ? "Record ID" : "Search"}<input className={fieldClass} value={draft} maxLength={100} pattern={audit ? "[0-9]*" : undefined} placeholder={audit ? "Numeric ID" : verification ? "Name or VRITAN ID" : "Account or VRITAN ID"} onChange={(event) => setDraft(event.target.value)} /></label>
        <button className={buttonClass}>Search</button>
      </form>
    </div>
    {feedback && <p role={feedback.error ? "alert" : "status"} className={`rounded-lg p-3 ${feedback.error ? "bg-red-50 text-red-800" : "bg-emerald-50 text-emerald-900"}`}>{feedback.message}</p>}
    {decision && <form onSubmit={submitDecision} className="flex flex-wrap items-end gap-3 rounded-xl border border-blue-200 bg-blue-50 p-4" aria-label="Confirm governance decision">
      <p className="basis-full font-semibold">{label(decision.action)} · {decision.row.name || `Account #${decision.row.id}`}</p>
      <SelectFilter title="Reason" value={reason} onChange={setReason} options={{ "": "Select a reason", ...Object.fromEntries(decision.reasons.map((entry) => [entry, label(entry)])) }} />
      <button disabled={!reason || saving} className={primaryClass}>{saving ? "Saving…" : "Confirm decision"}</button>
      <button type="button" className={buttonClass} disabled={saving} onClick={() => setDecision(null)}>Cancel</button>
    </form>}
    <Feedback error={error} loading={!data} retry={() => setRevision((value) => value + 1)} />
    {data && (data.items.length ? audit ? <AuditRows items={data.items} /> : <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <table className="w-full text-left text-sm"><thead className="bg-slate-100"><tr>{["Record", "Status", "Actions"].map((column) => <th className="p-3" key={column} scope="col">{column}</th>)}</tr></thead>
        <tbody className="divide-y divide-slate-100">{data.items.map((row) => {
          const accountAction = row.governance_suspended ? "REACTIVATE" : "SUSPEND";
          const verificationSuspension = !verification && row.status === "suspended" && !row.governance_suspended;
          const actions = verification ? row.actions : row.current || verificationSuspension ? {} : { [accountAction]: accountReasons[accountAction] };
          return <tr key={`${row.kind || row.role}-${row.id}`}><td className="p-3"><p className="font-semibold">{row.name || `${label(row.role)} #${row.id}`}</p><p className="text-slate-600">{row.public_id || `Record #${row.id}`}</p>
            {row.organization && <p className="text-slate-600">{row.organization.name} · Organization #{row.organization.id}</p>}
            {!!row.affiliations?.length && <ul className="mt-1 text-slate-600">{row.affiliations.map((membership, i) =>
              <li key={`${membership.organization_id}-${membership.branch_id}-${membership.role}-${i}`}>{membership.organization}{membership.branch && ` · ${membership.branch}`} · {label(membership.role)}</li>)}</ul>}</td>
            <td className="p-3"><p>{label(row.status)}</p>{!verification && row.verification && <p className="text-slate-600">Verification: {label(row.verification)}</p>}</td>
            <td className="p-3"><div className="flex flex-wrap gap-2">
              {verification && row.has_verification_document && <button className={buttonClass} onClick={() => onViewDoc(row.kind, row.id)}>Verification document</button>}
              {verification && row.has_application_evidence && <button className={buttonClass} onClick={() => onViewDoc(`account_${row.kind}`, row.id)}>Application evidence</button>}
              {Object.entries(actions).map(([action, reasons]) => <button className={buttonClass} key={action} disabled={saving} onClick={() => { setReason(""); setFeedback(null); setDecision({ row, action, reasons }); }}>{label(action)}</button>)}
            </div></td></tr>;
        })}</tbody></table>
    </div> : <p className="rounded-xl border border-slate-200 bg-white p-5 text-slate-600">No records match these filters.</p>)}
    {data && <div className="flex flex-wrap items-center justify-between gap-3"><p className="text-sm text-slate-600">{number(data.total)} results · Page {data.page}</p><div className="flex gap-2">
      <button className={buttonClass} disabled={page <= 1} onClick={() => { setPage(page - 1); setDecision(null); }}>Previous</button>
      <button className={buttonClass} disabled={page * data.size >= data.total} onClick={() => { setPage(page + 1); setDecision(null); }}>Next</button>
    </div></div>}
  </section>;
}

function AdminAccountSecurity({ user }) {
  const [status, setStatus] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [managingUnlink, setManagingUnlink] = useState(false);
  const [feedback, setFeedback] = useState(null);

  async function refreshStatus() {
    setLoadError("");
    const data = await adminAuthService.googleStatus();
    setStatus(data);
    return data;
  }

  useEffect(() => {
    let active = true;
    adminAuthService.googleStatus()
      .then((data) => { if (active) setStatus(data); })
      .catch((error) => { if (active) setLoadError(error instanceof Error ? error.message : "Could not load account security status."); });
    return () => { active = false; };
  }, []);

  async function handleLink(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const password = String(new FormData(form).get("password") || "");
    setBusy(true);
    setFeedback(null);
    try {
      const proof = await googleAccountProof();
      await adminAuthService.linkGoogle(proof, password);
      form.reset();
      await refreshStatus();
      setManagingUnlink(false);
      setFeedback({ type: "success", message: "Google account linked." });
    } catch (error) {
      setFeedback({ type: "error", message: error instanceof Error ? error.message : "Could not link Google account." });
    } finally {
      setBusy(false);
    }
  }

  async function handleUnlink(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const password = String(new FormData(form).get("password") || "");
    setBusy(true);
    setFeedback(null);
    try {
      await adminAuthService.unlinkGoogle(password);
      form.reset();
      await refreshStatus();
      setManagingUnlink(false);
      setFeedback({ type: "success", message: "Google sign-in has been unlinked. Password sign-in remains active." });
    } catch (error) {
      setFeedback({ type: "error", message: error instanceof Error ? error.message : "Could not unlink Google account." });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <dl className="space-y-2 rounded-xl border border-slate-200 bg-white p-4">
        <dt className="font-bold">Signed-in account</dt>
        <dd>{user?.email}</dd>
        <dt className="font-bold">Role</dt>
        <dd>Super Admin</dd>
      </dl>

      <section aria-labelledby="admin-account-security-heading" className="rounded-xl border border-slate-200 bg-white p-5 space-y-4">
        <div>
          <h2 id="admin-account-security-heading" className="text-lg font-bold text-slate-900">Account &amp; Security</h2>
          <p className="text-sm text-slate-600">Manage administrator sign-in methods and Google account linking.</p>
        </div>

        {loadError && (
          <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {loadError}
          </div>
        )}

        {feedback && (
          <div role={feedback.type === "error" ? "alert" : "status"}
            className={`rounded-lg border p-3 text-sm font-medium ${feedback.type === "error" ? "border-red-200 bg-red-50 text-red-800" : "border-emerald-200 bg-emerald-50 text-emerald-900"}`}>
            {feedback.message}
          </div>
        )}

        {status === null && !loadError && (
          <p role="status" className="text-sm text-slate-600">Loading account security settings…</p>
        )}

        {status?.linked && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-200 bg-emerald-50 p-3">
              <div>
                <p className="text-sm font-semibold text-emerald-900">Google account linked</p>
                {status.email && <p className="text-xs text-emerald-800">{status.email}</p>}
              </div>
              {status.has_password && !managingUnlink && (
                <button type="button" onClick={() => { setManagingUnlink(true); setFeedback(null); }}
                  className={buttonClass}>
                  Unlink Google account
                </button>
              )}
            </div>

            {!status.has_password && (
              <p className="text-xs text-slate-600">
                Set an administrator password before unlinking Google sign-in so you retain a valid sign-in method.
              </p>
            )}

            {managingUnlink && status.has_password && (
              <form method="post" onSubmit={handleUnlink} className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
                <p className="text-sm font-semibold text-slate-800">Confirm administrator password to unlink Google sign-in</p>
                <p className="text-xs text-slate-600">Your email and password sign-in will remain active.</p>
                <div className="flex flex-wrap items-end gap-3">
                  <label className="flex flex-col gap-1 text-sm font-medium">Administrator password
                    <input name="password" type="password" autoComplete="current-password" required className={fieldClass} />
                  </label>
                  <button type="submit" disabled={busy} className="rounded-lg bg-rose-700 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-800 disabled:opacity-50">
                    {busy ? "Unlinking…" : "Confirm unlink"}
                  </button>
                  <button type="button" disabled={busy} onClick={() => setManagingUnlink(false)} className={buttonClass}>
                    Cancel
                  </button>
                </div>
              </form>
            )}
          </div>
        )}

        {status && !status.linked && (
          <form method="post" onSubmit={handleLink} className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
            <div>
              <p className="text-sm font-semibold text-slate-900">Link Google sign-in</p>
              <p className="text-xs text-slate-600">Enter your administrator password and sign in with the Google account matching {user?.email}.</p>
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <label className="flex flex-col gap-1 text-sm font-medium">Administrator password
                <input name="password" type="password" autoComplete="current-password" required className={fieldClass} />
              </label>
              <button type="submit" disabled={busy} className={primaryClass}>
                {busy ? "Linking…" : "Link Google"}
              </button>
            </div>
          </form>
        )}
      </section>
    </div>
  );
}

export function GovernanceStatus({ token, mode, user }) {
  const [revision, setRevision] = useState(0);
  const { data, error } = useAdminData(token, mode === "settings" ? null : `/governance/${mode}`, revision);
  const report = data?.report;
  return <section className="space-y-4">
    <h1 className="text-2xl font-bold">{{ health: "System health", integrity: "Data integrity", settings: "Settings" }[mode]}</h1>
    {mode === "settings" ? <AdminAccountSecurity user={user} /> : <>
      <Feedback error={error} loading={!data} retry={() => setRevision((value) => value + 1)} />
      {mode === "health" && <SystemHealthPanel token={token} />}
      {mode === "integrity" && data && (!report ? <p className="rounded-xl border border-slate-200 bg-white p-4">No verified integrity report is available.</p> : <dl className="space-y-2 rounded-xl border border-slate-200 bg-white p-4">
        <dt className="font-bold">Measured</dt><dd>{new Date(report.measured_at).toLocaleString()}</dd>
        <dt className="font-bold">Orphan references</dt><dd>{report.orphan_references}</dd>
        <dt className="font-bold">Unresolved hospital documents</dt><dd>{report.missing_hospital_documents}</dd>
        <dt className="font-bold">Invalid medical PDF signatures</dt><dd>{report.invalid_medical_pdf_signatures}</dd>
        <dt className="font-bold">Other unresolved medical documents</dt><dd>{report.other_unresolved_medical_documents}</dd>
        <dt className="font-bold">Missing branch administrator role</dt><dd>{report.branch_admin_enum_missing.map(label).join(", ") || "No missing values detected"}</dd>
        <dt className="font-bold">Backup verification</dt><dd>{label(report.backup)}</dd>
        {!!Object.keys(report.migration_footprints || {}).length && <><dt className="font-bold">Migration footprints</dt>
          <dd><ul>{Object.entries(report.migration_footprints).map(([name, state]) => <li key={name}>{name} · {label(state)}</li>)}</ul></dd></>}
        {!!Object.keys(report.unmatched_medical_relationships || {}).length && <><dt className="font-bold">Unmatched medical relationships</dt>
          <dd><ul>{Object.entries(report.unmatched_medical_relationships).map(([name, count]) => <li key={name}>{label(name)} · {number(count)}</li>)}</ul></dd></>}
      </dl>)}
      <button className={buttonClass} onClick={() => setRevision((value) => value + 1)}>Refresh</button>
    </>}
  </section>;
}
