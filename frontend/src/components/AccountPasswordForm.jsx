import { useEffect, useId, useState } from "react";
import { accountApi, upgradeAccountSession } from "../services/accountService";
import PasswordInput from "./PasswordInput";

const inputStyle = "w-full rounded-lg border border-slate-300 px-3 py-2 text-sm";

export default function AccountPasswordForm() {
  const id = useId();
  const [identifier, setIdentifier] = useState(undefined);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    upgradeAccountSession().then(() => accountApi.get("/password-details"))
      .then((data) => { if (active) setIdentifier(data.identifier); })
      .catch((failure) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, []);

  async function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const newPassword = fields.get("new_password");
    if (newPassword !== fields.get("confirm_password")) {
      setError("Passwords do not match.");
      return;
    }
    setError("");
    setBusy(true);
    try {
      await accountApi.post("/change-password", { current_password: fields.get("current_password"), new_password: newPassword });
      setSaved(true);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  if (saved) return <p role="status">Password changed successfully.</p>;
  if (identifier === null) return <p>This account signs in with Google or a verified phone.</p>;
  if (identifier === undefined) return <p role="status">{error || "Loading sign-in details…"}</p>;
  return (
    <form method="post" onSubmit={submit} className="space-y-2">
      <label className="sr-only" htmlFor={id + "-username"}>Account identifier</label>
      <input className="sr-only" tabIndex={-1} id={id + "-username"} name="username" autoComplete="username" value={identifier} readOnly />
      <label className="block text-sm font-medium" htmlFor={id + "-current"}>Current password</label>
      <PasswordInput id={id + "-current"} name="current_password" autoComplete="current-password" required className={inputStyle} />
      <label className="block text-sm font-medium" htmlFor={id + "-new"}>New password</label>
      <PasswordInput id={id + "-new"} name="new_password" autoComplete="new-password" minLength={8} maxLength={128} required className={inputStyle} />
      <label className="block text-sm font-medium" htmlFor={id + "-confirm"}>Confirm new password</label>
      <PasswordInput id={id + "-confirm"} name="confirm_password" autoComplete="new-password" minLength={8} maxLength={128} required className={inputStyle} />
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button type="submit" disabled={busy} className="rounded-lg border border-teal-700 px-3 py-2 text-sm font-semibold text-teal-800 disabled:opacity-50">
        {busy ? "Updating…" : "Update password"}
      </button>
    </form>
  );
}
