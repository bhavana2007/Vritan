import { useId, useState } from "react";
import { apiClient } from "../api/client";
import { submitRole } from "../services/accountService";
import PasswordInput from "./PasswordInput";

export default function VerificationEmailCorrection({ email, role, account = false, onCorrected, disabled }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const payload = {
      email: String(email || "").trim().toLowerCase(),
      new_email: String(fields.get("new_email") || "").trim().toLowerCase(),
      password: fields.get("password") || undefined,
      ...(role ? { role } : {}),
    };
    setBusy(true);
    setError("");
    try {
      const path = "/correct-verification-email";
      const result = await (account ? submitRole(path, payload) : apiClient.post(path, payload));
      form.reset();
      onCorrected(result);
      setOpen(false);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return <button type="button" className="text-xs font-bold text-emerald-800 underline disabled:opacity-50"
      disabled={disabled || !email} onClick={() => setOpen(true)}>Correct email address</button>;
  }

  const fieldStyle = "block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm";
  return (
    <form method="post" onSubmit={submit} className="mt-3 space-y-2 rounded-lg border border-slate-200 p-3 text-left">
      <p className="text-sm">Update the pending application for {email}.</p>
      <label htmlFor={id + "-email"} className="block text-xs font-semibold">Corrected email address</label>
      <input id={id + "-email"} name="new_email" type="email" autoComplete="email" className={fieldStyle} required />
      {!account && <>
        <label className="sr-only" htmlFor={id + "-username"}>Current application email</label>
        <input id={id + "-username"} name="username" autoComplete="username" className="sr-only" tabIndex={-1} value={email} readOnly />
        <label htmlFor={id + "-password"} className="block text-xs font-semibold">Registration password</label>
        <PasswordInput id={id + "-password"} autoComplete="current-password" required className={fieldStyle} />
      </>}
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
      <div className="flex gap-4 text-xs font-bold">
        <button type="submit" disabled={busy || disabled} className="text-emerald-800">Update email and request code</button>
        <button type="button" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>Cancel</button>
      </div>
    </form>
  );
}
