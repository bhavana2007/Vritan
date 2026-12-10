import { useState } from "react";

export default function PasswordInput({ autoComplete, name = "password", id, ...props }) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="flex items-stretch gap-2">
      <input {...props} id={id} name={name} type={visible ? "text" : "password"} autoComplete={autoComplete} />
      <button
        type="button"
        aria-controls={id}
        onClick={() => setVisible((value) => !value)}
        className="rounded-lg px-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
      >
        {visible ? "Hide" : "Show"}
      </button>
    </div>
  );
}
