import { Outlet } from "react-router-dom";
import GovernmentSidebar from "./GovernmentSidebar";
import { GovernmentSurveillanceProvider } from "../context/GovernmentSurveillanceContext";
import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";

function GovernmentShell() {
  const { loading, error, actionMsg } = useGovernmentSurveillance();

  return (
    <div className="min-h-screen bg-slate-50 font-sans text-slate-800">
      <GovernmentSidebar />
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-7xl space-y-5">
          {actionMsg && (
            <p className="rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 text-sm font-semibold text-emerald-900">
              {actionMsg}
            </p>
          )}

          {error && (
            <p
              role="alert"
              className="rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-sm font-semibold text-amber-900"
            >
              {error}
            </p>
          )}

          {loading ? (
            <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-600 shadow-sm">
              Loading live anonymized surveillance analytics...
            </div>
          ) : (
            <Outlet />
          )}
        </div>
      </main>
    </div>
  );
}

export default function GovernmentLayout() {
  return (
    <GovernmentSurveillanceProvider>
      <GovernmentShell />
    </GovernmentSurveillanceProvider>
  );
}
