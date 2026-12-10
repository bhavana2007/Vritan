import { useState } from "react";
import { Outlet } from "react-router-dom";
import { IS_STAGING } from "../api";

export default function StagingEnrollment() {
  const [hasCode, setHasCode] = useState(() => IS_STAGING && Boolean(sessionStorage.getItem("vritan_staging_code")));

  function saveCode(event) {
    event.preventDefault();
    const code = new FormData(event.currentTarget).get("code").trim();
    sessionStorage.setItem("vritan_staging_code", code);
    setHasCode(Boolean(code));
    event.currentTarget.reset();
  }

  return (
    <>
      {IS_STAGING && (
        <details className="mx-auto max-w-lg px-4 py-3 text-sm text-slate-800">
          <summary className="cursor-pointer underline">{hasCode ? "Change registration code" : "Enter registration code"}</summary>
          <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={saveCode}>
            <label className="flex flex-col gap-1">
              Tester code
              <input type="password" name="code" minLength={32} maxLength={128} required autoComplete="off"
                className="rounded border border-slate-400 bg-white px-2 py-1" />
            </label>
            <button className="rounded bg-slate-800 px-3 py-1.5 text-white" type="submit">Save</button>
          </form>
        </details>
      )}
      <Outlet />
    </>
  );
}
