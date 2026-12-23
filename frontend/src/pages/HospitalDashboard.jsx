import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiClient } from "../api/client";
import { diagnosticStatuses } from "../api/diagnostics";
import { organizationApi } from "../api/organizationApi";
import { BranchAffiliations } from "../components/LabAffiliations";
import OrgAdminSidebar from "../components/OrgAdminSidebar";
import { useAuth } from "../hooks/useAuth";
import { formatIndianDate } from "../utils/dateTime";

export default function HospitalDashboard() {
  const { user } = useAuth();
  const branchWorkspace = user.role === "branch_admin";
  const orgId = user.organization_vritan_id || user.organization_id;
  const [result, setResult] = useState(null);

  useEffect(() => {
    if (!orgId) return;
    let current = true;
    const metrics = branchWorkspace
      ? apiClient.get("/api/v1/organizations/my/branch-operations").then((data) => ({
        summary: {
          today_appointments: data.appointments_today,
          doctors: data.active_doctors,
          active_patients: data.patients,
        },
        diagnosticCounts: data.diagnostic_counts,
      }))
      : organizationApi.getDashboardMetrics(orgId).then(({ data }) => data);
    metrics.then((data) => { if (current) setResult({ data }); })
      .catch((error) => { if (current) setResult({ error: error.message }); });
    return () => { current = false; };
  }, [branchWorkspace, orgId, user.branch_id]);

  const summary = result?.data?.summary;
  const charts = result?.data?.charts;
  const counts = result?.data?.diagnosticCounts;

  return (
    <div className="min-h-screen bg-slate-50">
      <OrgAdminSidebar currentPage="dashboard" />
      <main className="space-y-6 px-4 pt-6 pb-20 sm:px-5 md:ml-64 md:px-8 md:py-8">
        <header>
          <h1 className="text-2xl font-bold text-slate-900">Hospital Portal</h1>
          {orgId && <p className="mt-1 text-sm text-slate-600">{[user.hospital || user.name, user.branch_name].filter(Boolean).join(" · ")}</p>}
        </header>
        {!orgId && <p role="alert">No organization is assigned to this workspace.</p>}
        {orgId && !result && <p role="status">Loading hospital operations…</p>}
        {result?.error && <p role="alert" className="text-red-800">{result.error}</p>}
        {summary && <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {[
            ["Appointments today", summary.today_appointments],
            [branchWorkspace ? "Active affiliated doctors" : "Affiliated doctors", summary.doctors],
            ["Patients with appointments", summary.active_patients],
            ["Clinical departments", summary.departments],
          ].filter(([, value]) => value != null).map(([label, value]) => (
            <section key={label} className="rounded-xl border bg-white p-5">
              <h2 className="text-sm font-semibold text-slate-700">{label}</h2>
              <p className="mt-2 text-3xl font-bold">{value}</p>
            </section>
          ))}
        </div>}
        {branchWorkspace && <>
          <BranchAffiliations />
          {summary && <section className="space-y-3 rounded-xl border bg-white p-5">
            <h2 className="font-semibold">Diagnostic orders</h2>
            {counts ? <ul className="flex flex-wrap gap-3">
              {diagnosticStatuses.map((status) => <li key={status} className="rounded bg-slate-100 px-3 py-2 text-sm">{status} {counts[status] || 0}</li>)}
            </ul> : <p>Diagnostic order totals are unavailable.</p>}
          </section>}
        </>}
        {charts && <section className="space-y-3 rounded-xl border bg-white p-5">
          <h2 className="font-semibold">Appointments over the past seven days</h2>
          <ul className="flex flex-wrap gap-3">
            {charts.appointment_trends.map(({ day, appointments }) => (
              <li className="rounded bg-slate-100 px-3 py-2 text-sm" key={day}>{formatIndianDate(day, day)}: <strong>{appointments}</strong></li>
            ))}
          </ul>
          <Link to="/org-admin/analytics" className="inline-block text-sm font-semibold text-blue-700 underline">View analytics</Link>
        </section>}
      </main>
    </div>
  );
}
