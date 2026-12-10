import AccountPasswordForm from "../components/AccountPasswordForm";
import PasswordInput from "../components/PasswordInput";
import StakeholderGoogleSecurity from "../components/StakeholderGoogleSecurity";
import VerificationEmailCorrection from "../components/VerificationEmailCorrection";
import { useEffect, useId, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { apiClient, formatApiError } from "../api/client";
import { useAuth } from "../hooks/useAuth";
import { homeRouteForRole } from "../homeRoute";
import { accountApi, googleAccountProof, upgradeAccountSession } from "../services/accountService";
import { actionStyle, inputStyle, roleLabels } from "../services/accountRoles";
import { phoneAuthError, requestPatientCode } from "../services/patientPhoneAuth";

export function PhoneProof({ onVerified, initialPhone = "" }) {
  const id = useId();
  const [phone, setPhone] = useState(initialPhone);
  const [otp, setOtp] = useState("");
  const [confirmation, setConfirmation] = useState(null);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [container, setContainer] = useState(null);


  async function verify(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const mobile = String(fields.get("phone") || "").replace(/\D/g, "");
    const code = String(fields.get("otp") || "").trim();
    if (mobile.length < 10) {
      setMessage("Enter a valid mobile number.");
      return;
    }
    setPhone(mobile);
    setBusy(true);
    try {
      if (confirmation) {
        const token = await confirmation.confirm(code);
        await onVerified(mobile, token);
        setMessage("Phone verified.");
        setConfirmation(null);
        setOtp("");
      } else {
        const request = await requestPatientCode(mobile, container);
        setConfirmation(request);
        setMessage(request.notice);
      }
    } catch (error) {
      setMessage(phoneAuthError(error, "Phone verification failed."));
    } finally {
      setBusy(false);
    }
  }

  return <form method="post" onSubmit={verify} className="space-y-3">
    <label className="block text-sm font-medium">Mobile number
      <input id={id + "-phone"} name="phone" required className={inputStyle} type="tel" value={phone} onChange={(event) => {
        setPhone(event.target.value); setConfirmation(null); setOtp("");
      }} autoComplete="tel" />
    </label>
    {confirmation && <label className="block text-sm font-medium">SMS verification code
      <input id={id + "-otp"} name="otp" required pattern="[0-9]{6}" className={inputStyle} value={otp} onChange={(event) => setOtp(event.target.value)} maxLength={6} autoComplete="one-time-code" inputMode="numeric" />
    </label>}
    <div ref={setContainer} />
    <button type="submit" className={actionStyle} disabled={busy}>
      {confirmation ? "Verify phone" : "Send verification code"}
    </button>
    {message && <p className="text-sm" role="status">{message}</p>}
  </form>;
}

function EmailVerification({ role, email, delivery, onVerified, onCorrected }) {
  const id = useId();
  const [sent, setSent] = useState(delivery?.sent === true);
  const [message, setMessage] = useState(delivery?.error || "");
  const [busy, setBusy] = useState(false);
  const [cooldown, setCooldown] = useState(delivery?.sent ? 60 : delivery?.retryAfter || 0);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setTimeout(() => setCooldown((seconds) => seconds - 1), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  async function send(path, payload) {
    setBusy(true);
    setMessage("");
    try {
      const accountToken = localStorage.getItem("vritan_account_token");
      const headers = {
        Authorization: "",
        ...(accountToken ? { "X-Account-Authorization": `Bearer ${accountToken}` } : {}),
      };
      const data = await apiClient.post(path, { ...payload, role }, { headers, redirectOnUnauthorized: false });
      if (path === "/verify-email-otp") onVerified();
      else if (data.email_sent === true) {
        setSent(true);
        setMessage("A new verification code was sent to your email.");
        setCooldown(60);
      } else {
        setSent(false);
        setMessage(data.email_error || "Verification email could not be delivered yet.");
        if (data.retry_after) setCooldown(data.retry_after);
      }
    } catch (error) {
      const formatted = formatApiError(error, "Verification request failed.");
      if (path === "/resend-email-otp" && error.retryAfter) setCooldown(error.retryAfter);
      setMessage(`${formatted.title}: ${formatted.message}`);
    } finally {
      setBusy(false);
    }
  }
  return <div className="space-y-2">
    <p className="text-sm">{sent ? "A code was sent to " : "Verify your application email "} <strong>{email}</strong>.</p>
    <form method="post" className="space-y-2" onSubmit={(event) => {
      event.preventDefault();
      const otp = new FormData(event.currentTarget).get("otp");
      void send("/verify-email-otp", { email, otp });
    }}>
      <label htmlFor={id} className="block text-sm">Verification code</label>
      <input id={id} name="otp" className={inputStyle} maxLength={6} pattern="[0-9]{6}" required autoComplete="one-time-code" inputMode="numeric" />
      <div className="flex flex-wrap gap-2">
        <button type="submit" className={actionStyle} disabled={busy}>Verify email</button>
        <button type="button" className={actionStyle} disabled={busy || cooldown > 0} onClick={() => send("/resend-email-otp", { email })}>
          {cooldown ? "Resend in " + cooldown + "s" : "Resend code"}
        </button>
      </div>
    </form>
    {message && <p className="text-sm" role="status">{message}</p>}
    <VerificationEmailCorrection email={email} role={role} account disabled={busy} onCorrected={onCorrected} />
  </div>;
}

export default function Account({ enrollment = false }) {
  const { user, saveSession, logout } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [delivery, setDelivery] = useState(location.state?.emailDelivery);
  const [account, setAccount] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [choice, setChoice] = useState("");
  const [branchToken, setBranchToken] = useState("");
  const [branchProof, setBranchProof] = useState(null);
  const [invites, setInvites] = useState([]);
  const [notices, setNotices] = useState([]);

  useEffect(() => {
    if (!user || user.role === "admin") return;
    let current = true;
    async function load() {
      try {
        await upgradeAccountSession();
        const data = await accountApi.get("/roles");
        if (!current) return;
        setAccount(data);
        accountApi.get("/notifications")
          .then((result) => { if (current) setNotices(result.notifications || []); })
          .catch(() => { if (current) setNotices([]); });
        if (data.roles.some(({ role, status }) => role === "doctor" && status === "APPROVED")) {
          const result = await accountApi.get("/doctor-invitations");
          if (current) setInvites(result);
        }
      } catch (failure) {
        if (current) setError(failure.message);
      }
    }
    void load();
    return () => { current = false; };
  }, [user, refresh]);

  async function act(operation) {
    setBusy(true); setError("");
    try { await operation(); }
    catch (failure) {
      const formatted = formatApiError(failure, "Action failed.");
      setError(`${formatted.title}: ${formatted.message}`);
    }
    finally { setBusy(false); }
  }

  const reload = () => setRefresh((value) => value + 1);
  const statusText = (status) => ({ APPROVED: "Active", PENDING_EMAIL_VERIFICATION: "Email verification required",
    PENDING_ADMIN_APPROVAL: "Awaiting review", PENDING_ADMIN_VERIFICATION: "Awaiting review",
    RESUBMISSION_REQUIRED: "Corrections requested" }[status] || status.toLowerCase().replaceAll("_", " "));

  if (user?.role === "admin") return <main className="mx-auto max-w-3xl p-8"><Link to={homeRouteForRole("admin")}>Return to administrator workspace</Link></main>;

  return <main className="min-h-screen bg-slate-50 text-slate-900">
    <div className="mx-auto max-w-4xl space-y-6 px-5 py-10">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-slate-200 pb-5">
        <div><Link className="font-semibold text-teal-700" to="/">VRITAN</Link><h1 className="mt-2 text-3xl font-semibold">Your account</h1></div>
        {user && <div className="flex gap-2">
          {user.role !== "account" && <Link className={actionStyle} to={homeRouteForRole(user.role)}>Current workspace</Link>}
          <button className={actionStyle} onClick={() => { logout(); navigate("/login", { replace: true }); }}>Sign out</button>
        </div>}
      </header>
      {error && <p className="rounded-lg bg-red-50 p-3 text-red-800" role="alert">{error}</p>}
      {!user && <section className="max-w-lg space-y-4 rounded-xl border border-slate-200 bg-white p-5">
        <h2 className="text-xl font-semibold">{enrollment ? "Start your registration" : "Sign in to manage your roles"}</h2>
        <button className={actionStyle} disabled={busy} onClick={() => act(async () => {
          const proof = await googleAccountProof();
          saveSession(await apiClient.post("/account/google", { firebase_id_token: proof, enroll: enrollment }));
          if (enrollment) navigate("/account", { replace: true });
        })}>Continue with Google</button>
        {!enrollment && <form method="post" className="space-y-3" onSubmit={(event) => {
          event.preventDefault(); const form = new FormData(event.currentTarget);
          act(async () => saveSession(await apiClient.post("/account/password", Object.fromEntries(form))));
        }}>
          <label className="block text-sm">Email or Vritan ID<input required id="account-identifier" name="identifier" className={inputStyle} autoComplete="username" /></label>
          <div>
            <label className="block text-sm" htmlFor="account-password">Password</label>
            <PasswordInput required id="account-password" name="password" className={inputStyle} autoComplete="current-password" />
          </div>
          <button className={actionStyle} disabled={busy}>Sign in</button>
        </form>}
        <div className="flex flex-wrap gap-4 text-sm text-teal-800 underline">
          <Link to="/login/patient">Sign in by phone</Link>
          {enrollment ? <Link to="/account">I already have an account</Link> : <Link to="/account/join">Register with Google</Link>}
          <Link to="/register">Conventional registration</Link>
        </div>
      </section>}
      {user && !account && !error && <p role="status">Loading account…</p>}
      {account && <>
        {notices.length > 0 && <section className="space-y-3" aria-labelledby="application-notices">
          <h2 id="application-notices" className="text-xl font-semibold">Application notifications</h2>
          <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
            {notices.map((notice) => <li key={notice.id} className="space-y-1.5 p-4 text-sm">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-semibold">{notice.title}</h3>
                <time className="text-xs text-slate-600" dateTime={notice.decision_at}>
                  {new Intl.DateTimeFormat("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" })
                    .format(new Date(notice.decision_at))} IST
                </time>
              </div>
              <p className="text-xs font-semibold text-teal-800">{notice.role_label}{notice.public_id ? ` · ${notice.public_id}` : ""}</p>
              {notice.reason && <p>{notice.reason}</p>}
              <p className="text-slate-600">{notice.next_steps}</p>
            </li>)}
          </ul>
        </section>}
        <section className="space-y-4">
          <h2 className="text-xl font-semibold">Roles and applications</h2>
          {!account.roles.length && <p>Choose a stakeholder role to begin.</p>}
          <div className="grid gap-3 md:grid-cols-2">
            {account.roles.map(({ role, status, email, workspaces }) => <article key={role} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-semibold">{roleLabels[role]}</h3>
                <span className="text-sm capitalize text-slate-600">{statusText(status)}</span>
              </div>
              {status === "APPROVED" && (workspaces.length ? workspaces : [{}]).map((workspace) => (
                <button key={workspace.branch_id ?? workspace.organization_id ?? role} className={actionStyle} disabled={busy}
                  onClick={() => act(async () => {
                    const { organization_id, branch_id } = workspace;
                    const current = saveSession(await accountApi.post("/switch", { role, organization_id, branch_id }));
                    navigate(homeRouteForRole(current.role));
                  })}>
                  {workspace.organization ? `Open Hospital Portal · ${[workspace.organization, workspace.branch].filter(Boolean).join(" · ")}` : "Open workspace"}
                  {user.role === role && (user.organization_id ?? null) === (workspace.organization_id ?? null)
                    && (user.branch_id ?? null) === (workspace.branch_id ?? null) && " (current)"}
                </button>
              ))}
              {status === "PENDING_EMAIL_VERIFICATION" && email && <EmailVerification key={`${role}:${email}`} role={role} email={email} delivery={delivery?.role === role ? delivery : undefined} onVerified={reload}
                onCorrected={(result) => {
                  setDelivery({ role, sent: result.email_sent, error: result.email_error, retryAfter: result.retry_after });
                  setAccount((previous) => ({ ...previous, roles: previous.roles.map((item) => item.role === role ? { ...item, email: result.email } : item) }));
                  reload();
                }} />}
              {status === "RESUBMISSION_REQUIRED" && <form method="post" onSubmit={(event) => {
                event.preventDefault(); const form = new FormData(event.currentTarget);
                act(async () => { await accountApi.post(`/roles/${role}/evidence`, form); reload(); });
              }} className="space-y-2">
                <label className="block text-sm">Corrected supporting document<input className={inputStyle} required type="file" name="document" accept=".pdf,.png,.jpg,.jpeg,.webp" /></label>
                <button className={actionStyle} disabled={busy}>Resubmit evidence</button>
              </form>}
            </article>)}
          </div>
          {account.drafts.map((role) => <Link key={role} className={actionStyle} to={`/account/apply/${role}`}>Resume {roleLabels[role]} application</Link>)}
          <div className="flex max-w-xl items-end gap-2">
            <label className="flex-1 text-sm font-medium">Add a stakeholder role
              <select className={inputStyle} value={choice} onChange={(event) => setChoice(event.target.value)}>
                <option value="">Choose a role</option>
                {Object.entries(roleLabels).filter(([role]) => !account.roles.some((item) => item.role === role)).map(([role, label]) => <option key={role} value={role}>{label}</option>)}
              </select>
            </label>
            <button className={actionStyle} disabled={!choice} onClick={() => {
              if (choice === "branch_admin") document.getElementById("branch-invitation-token")?.focus();
              else navigate(`/account/apply/${choice}`);
            }}>Continue</button>
          </div>
        </section>
        {invites.length > 0 && <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
          <h2 className="text-xl font-semibold">Hospital affiliation invitations</h2>
          {invites.map((invite) => <article className="flex flex-wrap items-center gap-3" key={invite.id}>
            <p className="mr-auto">{invite.organization} · {invite.branch}</p>
            {["accept", "decline"].map((decision) => <button className={`${actionStyle} capitalize`} key={decision} disabled={busy} onClick={() => act(async () => {
              await accountApi.post(`/doctor-invitations/${invite.id}/${decision}`, {}); reload();
            })}>{decision}</button>)}
          </article>)}
        </section>}
        <section className="grid gap-4 md:grid-cols-2">
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-lg font-semibold">Sign-in methods</h2>
            <StakeholderGoogleSecurity account={account} onChanged={reload} />
            {account.phone ? <p className="text-sm">Verified phone · {account.phone}</p> : <PhoneProof onVerified={async (mobile, proof) => {
              await accountApi.post("/link/phone", { mobile, firebase_id_token: proof }); reload();
            }} />}
          </div>
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-lg font-semibold">Account password</h2>
            <AccountPasswordForm />
          </div>
          <div className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
            <h2 className="text-lg font-semibold">Branch administrator invitation</h2>
            <label className="block text-sm">Setup token from the invitation email
              <PasswordInput id="branch-invitation-token" name="invitation_token" autoComplete="off" className={inputStyle} value={branchToken} spellCheck={false} onChange={(event) => setBranchToken(event.target.value)} />
            </label>
            {!account.phone && branchToken && <PhoneProof onVerified={(mobile, proof) => setBranchProof({ mobile, firebase_id_token: proof })} />}
            <button className={actionStyle} disabled={!branchToken || (!account.phone && !branchProof) || busy} onClick={() => act(async () => {
              await accountApi.post("/branch-invitation", { token: branchToken.trim(), ...branchProof });
              setBranchToken(""); setBranchProof(null); reload();
            })}>Claim branch role</button>
          </div>
        </section>
      </>}
    </div>
  </main>;
}
