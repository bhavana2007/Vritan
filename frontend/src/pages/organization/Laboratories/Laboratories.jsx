import { useEffect, useState } from "react";
import { apiClient } from "../../../api/client";
import { diagnosticStatuses, diagnosticsApi } from "../../../api/diagnostics";
import OrgAdminSidebar from "../../../components/OrgAdminSidebar";
import { BranchAffiliations } from "../../../components/LabAffiliations";
import { useAuth } from "../../../hooks/useAuth";

export default function OrgAdminLaboratories() {
  const { user } = useAuth();
  const organizationId = user?.organization_id;
  const branchWorkspace = user?.role === "branch_admin";
  const [directory, setDirectory] = useState(null);
  const [overview, setOverview] = useState(null);

  useEffect(() => {
    if (!organizationId) return;
    let current = true;
    if (!branchWorkspace) {
      apiClient.get(`/api/v1/organizations/${encodeURIComponent(organizationId)}/laboratories`)
        .then(({ data }) => { if (current) setDirectory({ labs: data.laboratories }); })
        .catch(({ message }) => { if (current) setDirectory({ error: message }); });
    }
    diagnosticsApi.overview(organizationId)
      .then(({ counts }) => { if (current) setOverview({ counts }); })
      .catch(({ message }) => { if (current) setOverview({ error: message }); });
    return () => { current = false; };
  }, [branchWorkspace, organizationId, user?.branch_id]);

  return (
    <div className="min-h-screen bg-slate-50">
      <OrgAdminSidebar currentPage="laboratories" />
      <main className="space-y-6 p-5 md:ml-64 md:p-8">
        <h1 className="text-2xl font-bold text-slate-900">{branchWorkspace ? "Branch laboratories" : "Organization laboratories"}</h1>
        <BranchAffiliations />
        {!organizationId && <p role="alert">No organization is assigned to this account.</p>}
        <section className="space-y-3 rounded-lg border bg-white p-5" aria-label="Diagnostic order totals">
          <h2 className="font-semibold">Diagnostic order totals</h2>
          {organizationId && !overview && <p role="status">Loading order totals…</p>}
          {overview?.error && <p role="alert" className="text-red-800">{overview.error}</p>}
          {overview?.counts && <ul className="flex flex-wrap gap-3">
            {diagnosticStatuses.map((status) => <li key={status} className="rounded bg-slate-100 px-3 py-2 text-sm">{status} {overview.counts[status] || 0}</li>)}
          </ul>}
        </section>
        {!branchWorkspace && <section className="space-y-3 rounded-lg border bg-white p-5" aria-label="Affiliated laboratories">
          <h2 className="font-semibold">Affiliated laboratories</h2>
          {organizationId && !directory && <p role="status">Loading laboratories…</p>}
          {directory?.error && <p role="alert" className="text-red-800">{directory.error}</p>}
          {directory?.labs?.length === 0 && <p>No laboratories are affiliated with this organization.</p>}
          {directory?.labs?.length > 0 && (
            <table className="w-full text-left text-sm">
              <thead><tr className="border-b"><th className="py-2">Laboratory</th><th>License number</th><th>Status</th></tr></thead>
              <tbody>
                {directory.labs.map((lab) => <tr className="border-b" key={lab.id}>
                  <td className="py-2">{lab.name}</td><td>{lab.license_number}</td><td>{lab.status}</td>
                </tr>)}
              </tbody>
            </table>
          )}
        </section>}
      </main>
    </div>
  );
}
