import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, ClipboardList, FileText, Search } from "lucide-react";
import { API_BASE, parseFastApiDetail } from "../../api";
import Modal from "../../components/ui/Modal";

const roles = {
  patient: "Patient", doctor: "Doctor", hospital_admin: "Hospital representative",
  branch_admin: "Branch administrator", pharmacist: "Pharmacist",
  lab_tech: "Laboratory representative", government_authority: "Government authority",
};
const labels = {
  RESUBMISSION_REQUIRED: "Resubmission requested", NOT_REQUIRED: "Not required",
  NOT_SUBMITTED: "Not submitted", AWAITING_VERIFICATION: "Awaiting verification",
  reported_accepted: "Accepted (historical)",
};
const stages = ["DRAFT", "SUBMITTED", "PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION",
  "PENDING_ADMIN_APPROVAL", "UNDER_REVIEW", "RESUBMISSION_REQUIRED", "APPROVED", "REJECTED", "SUSPENDED", "REVOKED"];
const approvals = ["NOT_REQUIRED", "NOT_SUBMITTED", "AWAITING_VERIFICATION", ...stages.slice(4)];
const initialFilters = { search: "", role: "", email_status: "", approval: "", state: "", start: "", end: "", order: "newest" };
const dateFormat = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata", day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit",
});
const inputStyle = "h-10 w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900";
const buttonStyle = "inline-flex min-h-10 items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40";
const primaryStyle = "inline-flex min-h-10 items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50";
const notRecorded = "Not recorded";

function label(value) {
  if (!value) return notRecorded;
  return labels[value] || value.replace(/([a-z])([A-Z])/g, "$1 $2").replaceAll("_", " ").toLowerCase().replace(/^./, (first) => first.toUpperCase());
}

function formatDate(value) {
  if (!value) return notRecorded;
  const date = new Date(/(Z|[+-]\d{2}:\d{2})$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? notRecorded : `${dateFormat.format(date)} IST`;
}

async function request(token, path, options = {}) {
  const response = await fetch(`${API_BASE}/admin${path}`, {
    ...options,
    headers: { Authorization: `Bearer ${token}`, ...(options.body && { "Content-Type": "application/json" }) },
    cache: "no-store",
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(parseFastApiDetail(body) || "The request could not be completed.");
  return body;
}

function useResult(token, path, revision) {
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    request(token, path, { signal: controller.signal })
      .then((data) => { if (!controller.signal.aborted) setResult({ path, revision, data }); })
      .catch((error) => { if (!controller.signal.aborted) setResult({ path, revision, error: error.message }); });
    return () => controller.abort();
  }, [token, path, revision]);
  return result?.path === path && result?.revision === revision ? result : {};
}

function SelectFilter({ title, value, choices, onChange }) {
  return <label className="grid min-w-0 gap-1.5 text-xs font-semibold text-slate-700">
    {title}
    <select className={inputStyle} value={value} onChange={(event) => onChange(event.target.value)}>
      {choices.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
    </select>
  </label>;
}

function Status({ value }) {
  const tone = ["APPROVED", "verified", "accepted", "reported_accepted", "authorized", "SUCCESS"].includes(value)
    ? "bg-emerald-50 text-emerald-800 ring-emerald-200"
    : ["REJECTED", "SUSPENDED", "blocked", "not_accepted", "FAILED"].includes(value)
      ? "bg-rose-50 text-rose-800 ring-rose-200"
      : ["PENDING_EMAIL_VERIFICATION", "PENDING_PHONE_VERIFICATION", "PENDING_ADMIN_APPROVAL", "pending", "RESUBMISSION_REQUIRED"].includes(value)
        ? "bg-amber-50 text-amber-900 ring-amber-200"
        : "bg-slate-100 text-slate-700 ring-slate-200";
  return <span className={`inline-flex max-w-full rounded-md px-2 py-1 text-xs font-semibold ring-1 ring-inset ${tone}`}>{label(value)}</span>;
}

function Summary({ row }) {
  return <dl className="grid gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm sm:grid-cols-2">
    {[
      ["Applicant", row.applicant], ["Organization", row.organization], ["Stakeholder role", roles[row.role]],
      ["VRITAN ID", row.public_id], ["Registered email", row.email], ["Registered phone", row.masked_phone],
      ["Original registration", formatDate(row.registered_at)], ["Latest submission", formatDate(row.submitted_at)],
      ["Last updated", formatDate(row.updated_at)], ["Registration method", label(row.method)],
      ["Email verification", <Status value={row.email_status} />], ["Phone verification", <Status value={row.phone_status} />],
      ["Approval", <Status value={row.approval} />], ["Reviewer", row.reviewer],
    ].map(([title, value]) => <div key={title} className="min-w-0">
      <dt className="text-xs font-medium text-slate-500">{title}</dt>
      <dd className="mt-1 break-words font-medium text-slate-900">{value || notRecorded}</dd>
    </div>)}
  </dl>;
}

function Timeline({ items }) {
  return items.length ? <ol className="divide-y divide-slate-200 rounded-xl border border-slate-200">
    {items.map((event) => <li key={event.id} className="grid gap-2 p-3 text-sm sm:grid-cols-[1fr_auto]">
      <div><p className="font-semibold text-slate-800">{label(event.event_type)}</p>
        {event.previous && event.current && <p className="text-xs text-slate-600">{label(event.previous)} → {label(event.current)}</p>}
        {event.reason && <p className="text-xs text-slate-600">{label(event.reason)}</p>}
        {event.actor_id && <p className="text-xs text-slate-600">{label(event.actor_role || "account")} #{event.actor_id}</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2 sm:justify-end">
        <time className="text-xs text-slate-600">{formatDate(event.created_at)}</time><Status value={event.status} />
      </div>
    </li>)}
  </ol> : <p className="text-sm text-slate-600">No application events recorded.</p>;
}

function EmailHistory({ items }) {
  return items.length ? <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200">
    {items.map((item, index) => <li key={`${item.attempted_at}-${index}`} className="space-y-2 p-4 text-sm">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-semibold">{label(item.purpose)}</p>
        <time className="text-xs text-slate-600">{formatDate(item.attempted_at)}</time>
      </div>
      <p className="break-all text-slate-600">{item.recipient}</p>
      <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4">
        <div><dt className="text-slate-500">Recipient policy</dt><dd><Status value={item.authorization} /></dd></div>
        <div><dt className="text-slate-500">SMTP</dt><dd><Status value={item.smtp} /></dd></div>
        <div><dt className="text-slate-500">Inbox receipt</dt><dd><Status value={item.inbox_receipt} /></dd></div>
        <div><dt className="text-slate-500">Failure reason</dt><dd className="mt-1">{item.failure_reason ? label(item.failure_reason) : "—"}</dd></div>
      </dl>
    </li>)}
  </ul> : <p className="text-sm text-slate-600">No email delivery attempts recorded for this application.</p>;
}

function DecisionNotices({ token, path, revision, refresh }) {
  const [preview, setPreview] = useState(null);
  const [format, setFormat] = useState("html");
  const [confirm, setConfirm] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const refreshTimers = useRef([]);
  const { data, error } = useResult(token, `${path}/notices`, revision);

  useEffect(() => () => {
    refreshTimers.current.forEach((timerId) => clearTimeout(timerId));
    refreshTimers.current = [];
  }, []);

  async function act(notice, resend) {
    setBusy(true);
    setMessage(null);
    try {
      const target = `${path}/notices/${notice.id}`;
      if (resend) {
        await request(token, `${target}/resend-notice`, { method: "POST" });
        setConfirm(null);
        setMessage({ text: "Resend queued for worker delivery. History will refresh automatically to show the SMTP result." });
        refresh();
        refreshTimers.current.forEach((timerId) => clearTimeout(timerId));
        refreshTimers.current = [
          setTimeout(() => refresh(), 2500),
          setTimeout(() => refresh(), 5500),
        ];
      } else {
        setPreview(await request(token, `${target}/preview`));
        setFormat("html");
      }
    } catch (error) {
      setMessage({ error: true, text: error.message });
    } finally {
      setBusy(false);
    }
  }
  return <section className="space-y-3">
    <div className="flex justify-end">
      <button type="button" className={buttonStyle} onClick={refresh}>Refresh notification history</button>
    </div>
    {message && <p role={message.error ? "alert" : "status"}
      className={message.error ? "rounded-lg bg-rose-50 p-3 text-sm text-rose-800" : "rounded-lg bg-emerald-50 p-3 text-sm text-emerald-800"}>{message.text}</p>}
    {error ? <p role="alert" className="text-sm text-rose-800">{error}</p> : !data ? <p role="status">Loading notifications…</p>
      : !data.notices.length ? <p className="text-sm text-slate-600">No decision notifications are recorded for this application.</p>
        : <ul className="space-y-3">
          {data.notices.map((notice) => <li key={notice.id} className="space-y-3 rounded-xl border border-slate-200 p-4 text-sm">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-semibold">{notice.title}</h3>
                  <span className="text-xs text-slate-500">({label(notice.event)})</span>
                </div>
                <p className="break-all text-slate-600">{notice.recipient || "No recorded recipient"}</p>
              </div>
              <Status value={notice.email_status} />
            </div>
            <p className="text-xs text-slate-600">
              Decision {formatDate(notice.decision_at)} · {notice.retry_count} {notice.retry_count === 1 ? "retry" : "retries"}
              {notice.email_status === "queued" && notice.next_attempt_at ? ` · Next scheduled attempt ${formatDate(notice.next_attempt_at)}` : ""}
            </p>
            {notice.reason && <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700"><span className="font-semibold">Applicant-facing reason:</span> {notice.reason}</p>}
            {notice.attempts.length ? <ol className="divide-y divide-slate-200 rounded-lg bg-slate-50">
              {notice.attempts.map((attempt) => <li key={attempt.number} className="space-y-2 p-3 text-xs">
                <time className="font-semibold">{formatDate(attempt.attempted_at)}</time>
                <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <div><dt className="text-slate-500">Recipient policy</dt><dd><Status value={attempt.recipient_policy} /></dd></div>
                  <div><dt className="text-slate-500">SMTP</dt><dd><Status value={attempt.smtp_status} /></dd></div>
                  <div><dt className="text-slate-500">Inbox receipt</dt><dd>{attempt.inbox_confirmed_at ? formatDate(attempt.inbox_confirmed_at) : "Not independently confirmed"}</dd></div>
                  <div><dt className="text-slate-500">Failure reason</dt><dd>{attempt.failure_reason ? label(attempt.failure_reason) : "—"}</dd></div>
                </dl>
              </li>)}
            </ol> : <p className="text-xs text-slate-600">No delivery attempt is recorded.</p>}
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={busy} className={buttonStyle} onClick={() => act(notice, false)}>Preview email</button>
              {notice.can_resend && confirm !== notice.id && <button type="button" disabled={busy} className={buttonStyle}
                onClick={() => setConfirm(notice.id)}>Resend decision email</button>}
            </div>
            {confirm === notice.id && <div className="flex flex-wrap items-center gap-2 rounded-lg bg-amber-50 p-3">
              <span className="break-all">Send this notification again to {notice.recipient}?</span>
              <button type="button" disabled={busy} className={primaryStyle} onClick={() => act(notice, true)}>Queue resend</button>
              <button type="button" disabled={busy} className={buttonStyle} onClick={() => setConfirm(null)}>Cancel</button>
            </div>}
          </li>)}
        </ul>}
    {preview && <Modal isOpen onClose={() => setPreview(null)} title="Notification preview" subtitle={preview.subject}>
      <div className="space-y-3">
        <div className="flex gap-2">
          <button type="button" className={buttonStyle} aria-pressed={format === "html"} onClick={() => setFormat("html")}>HTML</button>
          <button type="button" className={buttonStyle} aria-pressed={format === "plain"} onClick={() => setFormat("plain")}>Plain text</button>
        </div>
        {format === "html"
          ? <iframe title="HTML email preview" sandbox="" referrerPolicy="no-referrer" srcDoc={preview.html} className="h-[33rem] w-full rounded-lg border border-slate-200" />
          : <pre className="whitespace-pre-wrap break-words rounded-lg border border-slate-200 bg-slate-50 p-4 text-sm">{preview.plain_text}</pre>}
      </div>
    </Modal>}
  </section>;
}

function ApplicationDetails({ token, selected, onClose, onViewDoc, refreshQueue }) {
  const [tab, setTab] = useState("details");
  const [revision, setRevision] = useState(0);
  const [action, setAction] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState(null);
  const path = `/governance/registrations/${selected.kind}/${selected.id}`;
  const { data, error } = useResult(token, `${path}?role=${selected.role}`, revision);
  const row = data?.application || selected;
  const update = async (route, payload) => {
    setNotice(null);
    setBusy(true);
    try {
      const result = await request(token, route, { method: "POST", ...(payload && { body: JSON.stringify(payload) }) });
      setNotice({ message: payload
        ? (result.email_error ? `Decision saved. ${result.email_error}` : "Decision saved.")
        : "SMTP accepted the verification email." });
      setAction("");
      setReason("");
    } catch (error) {
      setNotice({ error: true, message: error.message });
    } finally {
      setRevision((value) => value + 1);
      refreshQueue();
      setBusy(false);
    }
  };

  return <Modal isOpen onClose={onClose} title={row.applicant || row.organization || "Application details"}
    subtitle={[roles[row.role], row.public_id].filter(Boolean).join(" · ")} size="4xl">
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Status value={row.state} />
        {data && row.can_resend && <button type="button" disabled={busy} className={buttonStyle}
          onClick={() => { setTab("email"); update(`${path}/resend`); }}>Resend verification email</button>}
      </div>
      {notice && <p role={notice.error ? "alert" : "status"} className={notice.error
        ? "rounded-lg bg-rose-50 p-3 text-sm text-rose-800" : "rounded-lg bg-emerald-50 p-3 text-sm text-emerald-800"}>{notice.message}</p>}
      {error ? <p role="alert" className="text-sm text-rose-800">{error}</p> : !data ? <p role="status">Loading application…</p> : <>
        <nav aria-label="Application details sections" className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
          {[["details", "Registration details"], ["timeline", "Timeline"], ["email", "Email delivery"], ["notices", "Decision notifications"]].map(([id, title]) =>
            <button key={id} type="button" aria-pressed={tab === id} onClick={() => setTab(id)}
              className={`rounded-md px-3 py-2 text-sm font-medium ${tab === id ? "bg-blue-100 text-blue-900" : "text-slate-600 hover:bg-slate-100"}`}>{title}</button>)}
        </nav>
        {tab === "details" && <>
          <Summary row={row} />
          {!!Object.keys(data.details).length && <section>
            <h3 className="mb-3 text-sm font-bold text-slate-900">Submitted information</h3>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              {Object.entries(data.details).map(([key, value]) => <div key={key} className="min-w-0 border-b border-slate-100 pb-2">
                <dt className="text-xs text-slate-500">{label(key)}</dt>
                <dd className="break-words">{typeof value === "boolean" ? (value ? "Yes" : "No") : value ?? notRecorded}</dd>
              </div>)}
            </dl>
          </section>}
          <section>
            <h3 className="mb-3 text-sm font-bold text-slate-900">Supporting evidence</h3>
            {data.documents.length ? <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200">
              {data.documents.map((doc, index) => <li key={`${doc.name}-${index}`} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
                <span className="inline-flex items-center gap-2"><FileText size={16} aria-hidden="true" />{label(doc.name)}</span>
                {doc.status && <Status value={doc.status} />}
                {doc.preview && <button type="button" className={buttonStyle} onClick={() => onViewDoc(doc.preview.type, doc.preview.id)}>View document</button>}
              </li>)}
            </ul> : <p className="text-sm text-slate-600">No supporting documents recorded.</p>}
          </section>
        </>}
        {tab === "timeline" && <Timeline items={data.timeline} />}
        {tab === "email" && <EmailHistory items={data.email_delivery} />}
        {tab === "notices" && <DecisionNotices token={token} path={path} revision={revision}
          refresh={() => setRevision((value) => value + 1)} />}
        {!!Object.keys(row.actions).length && <form className="grid gap-3 border-t border-slate-200 pt-4 sm:grid-cols-[1fr_1fr_auto] sm:items-end"
          onSubmit={(event) => { event.preventDefault(); update(`/organizations/${row.kind}/${row.id}/action`, { action, reason }); }}>
          <SelectFilter title="Review decision" value={action} choices={[["", "Choose an action"],
            ...Object.keys(row.actions).map((item) => [item, label(item)])]}
            onChange={(value) => { setAction(value); setReason(""); }} />
          <SelectFilter title="Reason" value={reason} choices={[["", "Choose a reason"],
            ...(row.actions[action] || []).map((item) => [item, label(item)])]} onChange={setReason} />
          <button type="submit" className={primaryStyle} disabled={!action || !reason || busy}>Record decision</button>
        </form>}
      </>}
    </div>
  </Modal>;
}

function ApplicationRow({ row, onOpen }) {
  return <li className="grid grid-cols-2 gap-x-4 gap-y-3 px-4 py-4 text-sm md:grid-cols-[minmax(0,1.45fr)_minmax(0,1.1fr)_minmax(0,1.1fr)_minmax(0,0.95fr)_8rem] md:items-start">
    <div className="min-w-0">
      <p className="break-words font-semibold text-slate-900">{row.applicant || notRecorded}</p>
      {row.organization && <p className="break-words text-xs text-slate-600">{row.organization}</p>}
      <p className="mt-1 break-all text-xs text-slate-700">{row.email || notRecorded}</p>
      <p className="mt-1 text-xs text-slate-500">{row.masked_phone || notRecorded}</p>
    </div>
    <div className="min-w-0">
      <p className="font-medium text-slate-800">{roles[row.role] || label(row.role)}</p>
      <p className="mt-1 break-all text-xs text-slate-600">{row.public_id || notRecorded}</p>
      <p className="mt-1 text-xs text-slate-500">{label(row.method)}</p>
    </div>
    <dl className="grid gap-1 text-xs text-slate-700">
      {[[ "Registered", row.registered_at ], [ "Submitted", row.submitted_at ], [ "Updated", row.updated_at ]].map(([title, timestamp]) =>
        <div key={title}><dt className="text-slate-500">{title}</dt><dd>{formatDate(timestamp)}</dd></div>)}
    </dl>
    <div className="grid gap-2 text-xs text-slate-600">
      <div><Status value={row.state} /></div>
      <div>Email · {label(row.email_status)}</div><div>Phone · {label(row.phone_status)}</div>
      <div>Approval · {label(row.approval)}</div>
      <div>{row.has_documents ? "Documents available" : "No documents recorded"}</div>
      {row.reviewer && <div className="break-all">Reviewer · {row.reviewer}</div>}
    </div>
    <button type="button" className={`${buttonStyle} col-span-2 md:col-span-1`} onClick={() => onOpen(row)}>View application</button>
  </li>;
}

export default function RegistrationQueue({ token, onViewDoc }) {
  const [filters, setFilters] = useState(initialFilters);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(null);
  const params = new URLSearchParams({ page, size: 20 });
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  const { data, error } = useResult(token, `/governance/registrations?${params}`, revision);
  const change = (key, value) => { setFilters((prev) => ({ ...prev, [key]: value })); setPage(1); };
  const clear = () => { setFilters(initialFilters); setSearch(""); setPage(1); };

  return <section className="space-y-5">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-3">
        <span className="rounded-xl bg-blue-100 p-2.5 text-blue-800"><ClipboardList size={22} aria-hidden="true" /></span>
        <div><h1 className="text-2xl font-bold tracking-tight text-slate-900">Registration &amp; verification</h1>
          {data && <p className="text-sm text-slate-600">{data.total.toLocaleString("en-IN")} matching {data.total === 1 ? "application" : "applications"}</p>}</div>
      </div>
    </header>
    <form className="space-y-4 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
      onSubmit={(event) => { event.preventDefault(); change("search", search.trim()); }}>
      <div className="grid grid-cols-[auto_minmax(0,1fr)] items-end gap-3 sm:grid-cols-[minmax(0,1fr)_auto_minmax(12rem,auto)]">
        <label className="col-span-2 grid gap-1.5 text-xs font-semibold text-slate-700 sm:col-span-1">Search registrations
          <span className="relative"><Search size={16} aria-hidden="true" className="pointer-events-none absolute left-3 top-3 text-slate-500" />
            <input className={`${inputStyle} pl-9`} value={search} onChange={(event) => setSearch(event.target.value)}
              maxLength={255} placeholder="Email, name, organization or VRITAN ID" /></span>
        </label>
        <button type="submit" className={primaryStyle}>Search</button>
        <SelectFilter title="Sort by" value={filters.order} choices={[["newest", "Newest submissions first"], ["oldest", "Oldest submissions first"]]}
          onChange={(value) => change("order", value)} />
      </div>
      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        <SelectFilter title="Stakeholder role" value={filters.role} choices={[["", "All stakeholders"], ...Object.entries(roles)]} onChange={(value) => change("role", value)} />
        <SelectFilter title="Email verification" value={filters.email_status} choices={[["", "Any email status"],
          ...["verified", "pending", "not_recorded", "not_required"].map((value) => [value, label(value)])]} onChange={(value) => change("email_status", value)} />
        <SelectFilter title="Approval status" value={filters.approval} choices={[["", "Any approval status"],
          ...approvals.map((value) => [value, label(value)])]} onChange={(value) => change("approval", value)} />
        <SelectFilter title="Application stage" value={filters.state} choices={[["", "Any stage"],
          ...stages.map((value) => [value, label(value)])]} onChange={(value) => change("state", value)} />
      </div>
      <details open={filters.start || filters.end ? true : undefined} className="text-sm text-slate-700">
        <summary className="cursor-pointer font-medium">Registration date range (IST)</summary>
        <div className="mt-2 grid max-w-md gap-3 sm:grid-cols-2">
          {[["start", "From"], ["end", "Through"]].map(([key, title]) => <label key={key} className="grid min-w-0 gap-1 text-xs font-semibold">{title}
            <input type="date" className={inputStyle} value={filters[key]} onChange={(event) => change(key, event.target.value)} />
          </label>)}
        </div>
      </details>
      <button type="button" onClick={clear} className="text-sm font-semibold text-blue-800 underline underline-offset-2">Clear filters</button>
    </form>
    {error ? <p role="alert" className="rounded-xl bg-rose-50 p-4 text-sm text-rose-800">{error}</p>
      : !data ? <p role="status" className="p-4 text-sm text-slate-600">Loading registrations…</p>
        : data.items.length ? <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div aria-hidden="true" className="hidden grid-cols-[minmax(0,1.45fr)_minmax(0,1.1fr)_minmax(0,1.1fr)_minmax(0,0.95fr)_8rem] gap-x-4 border-b border-slate-200 bg-slate-50 px-4 py-3 text-xs font-semibold text-slate-600 md:grid">
            <span>Applicant &amp; contact</span><span>Role &amp; registration</span><span>Dates (IST)</span><span>Verification &amp; approval</span><span>Application</span>
          </div>
          <ul className="divide-y divide-slate-200">{data.items.map((row) =>
            <ApplicationRow key={`${row.kind}-${row.id}-${row.role}`} row={row} onOpen={setSelected} />)}</ul>
          <nav aria-label="Registration pages" className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 px-4 py-3">
            <p className="text-sm text-slate-600">Page {data.page} of {Math.max(1, Math.ceil(data.total / data.size))}</p>
            <div className="flex gap-2">
              <button type="button" className={buttonStyle} disabled={data.page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft size={16} aria-hidden="true" />Previous</button>
              <button type="button" className={buttonStyle} disabled={data.page * data.size >= data.total} onClick={() => setPage(page + 1)}>Next<ChevronRight size={16} aria-hidden="true" /></button>
            </div>
          </nav>
        </div> : <p className="rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-600">No applications match these filters.</p>}
    {selected && <ApplicationDetails token={token} selected={selected} onClose={() => setSelected(null)}
      onViewDoc={onViewDoc} refreshQueue={() => setRevision((value) => value + 1)} />}
  </section>;
}
