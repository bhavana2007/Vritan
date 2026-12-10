import { useEffect, useId, useState } from "react";
import { formatApiError } from "../api/client";
import { accountApi, googleAccountProof, upgradeAccountSession } from "../services/accountService";
import PasswordInput from "./PasswordInput";

export default function StakeholderGoogleSecurity({ account = null, onChanged = null }) {
  const id = useId();
  const [loaded, setLoaded] = useState(account);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState(false);
  const [managingUnlink, setManagingUnlink] = useState(false);
  const [feedback, setFeedback] = useState(null);

  const current = account || loaded;

  useEffect(() => {
    if (account) return undefined;
    let active = true;
    upgradeAccountSession()
      .then(() => accountApi.get("/roles"))
      .then((data) => { if (active) setLoaded(data); })
      .catch((error) => {
        if (active) setLoadError(formatApiError(error, "Could not load Google sign-in status.").message);
      });
    return () => { active = false; };
  }, [account]);

  async function refresh() {
    if (onChanged) {
      await onChanged();
      return;
    }
    const data = await accountApi.get("/roles");
    setLoaded(data);
  }

  async function handleLink() {
    setBusy(true);
    setFeedback(null);
    try {
      const proof = await googleAccountProof();
      await accountApi.post("/link/google", { firebase_id_token: proof });
      setManagingUnlink(false);
      await refresh();
      setFeedback({ type: "success", message: "Google account linked." });
    } catch (error) {
      setFeedback({ type: "error", message: formatApiError(error, "Could not link Google account.").message });
    } finally {
      setBusy(false);
    }
  }

  async function handleUnlinkWithPassword(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const password = String(new FormData(form).get("password") || "");
    setBusy(true);
    setFeedback(null);
    try {
      await accountApi.post("/unlink/google", { password });
      form.reset();
      setManagingUnlink(false);
      await refresh();
      setFeedback({ type: "success", message: "Google sign-in has been unlinked." });
    } catch (error) {
      setFeedback({ type: "error", message: formatApiError(error, "Could not unlink Google account.").message });
    } finally {
      setBusy(false);
    }
  }

  async function handleUnlinkWithGoogle() {
    setBusy(true);
    setFeedback(null);
    try {
      const proof = await googleAccountProof();
      await accountApi.post("/unlink/google", { firebase_id_token: proof });
      setManagingUnlink(false);
      await refresh();
      setFeedback({ type: "success", message: "Google sign-in has been unlinked." });
    } catch (error) {
      setFeedback({ type: "error", message: formatApiError(error, "Could not unlink Google account.").message });
    } finally {
      setBusy(false);
    }
  }

  if (!current && !loadError) {
    return <p role="status" className="text-sm text-slate-600">Loading Google sign-in status…</p>;
  }

  const canUnlink = Boolean(current?.has_password || current?.phone);

  return (
    <div className="space-y-3">
      {loadError && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{loadError}</p>
      )}
      {feedback && (
        <p role={feedback.type === "error" ? "alert" : "status"}
          className={`rounded-lg border p-3 text-sm ${feedback.type === "error" ? "border-red-200 bg-red-50 text-red-800" : "border-emerald-200 bg-emerald-50 text-emerald-900"}`}>
          {feedback.message}
        </p>
      )}
      {current?.email ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3">
            <div>
              <p className="text-sm font-semibold text-emerald-900">Google account linked</p>
              <p className="text-xs text-emerald-800">{current.email}</p>
            </div>
            {canUnlink && !managingUnlink && (
              <button type="button" onClick={() => { setManagingUnlink(true); setFeedback(null); }}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50">
                Unlink Google account
              </button>
            )}
          </div>
          {!canUnlink && (
            <p className="text-xs text-slate-600">
              Add a password or verified phone sign-in method before unlinking Google.
            </p>
          )}
          {managingUnlink && canUnlink && (
            current.has_password ? (
              <form method="post" onSubmit={handleUnlinkWithPassword} className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <label htmlFor={`${id}-unlink-pw`} className="block text-xs font-semibold text-slate-800">
                  Confirm current account password to unlink Google sign-in
                </label>
                <PasswordInput id={`${id}-unlink-pw`} name="password" autoComplete="current-password" required
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm" />
                <div className="flex flex-wrap gap-2">
                  <button type="submit" disabled={busy}
                    className="rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-800 disabled:opacity-50">
                    {busy ? "Unlinking…" : "Confirm unlink"}
                  </button>
                  <button type="button" disabled={busy} onClick={() => setManagingUnlink(false)}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700">
                    Cancel
                  </button>
                </div>
              </form>
            ) : (
              <div className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
                <p className="text-xs font-semibold text-slate-800">
                  Reauthenticate with your linked Google account to confirm unlinking. Verified phone sign-in will remain active.
                </p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" disabled={busy} onClick={handleUnlinkWithGoogle}
                    className="rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-800 disabled:opacity-50">
                    {busy ? "Verifying…" : "Reauthenticate & unlink"}
                  </button>
                  <button type="button" disabled={busy} onClick={() => setManagingUnlink(false)}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700">
                    Cancel
                  </button>
                </div>
              </div>
            )
          )}
        </div>
      ) : current ? (
        <div className="space-y-2">
          <p className="text-sm text-slate-600">Google sign-in is not linked.</p>
          <button type="button" disabled={busy} onClick={handleLink}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold hover:bg-slate-100 disabled:opacity-50">
            {busy ? "Linking…" : "Link Google"}
          </button>
        </div>
      ) : null}
    </div>
  );
}
