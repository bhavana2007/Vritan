import OrgAdminSidebar from "../../../components/OrgAdminSidebar";

export default function OrgAdminMedicalRecords() {
  return (
    <div className="min-h-screen bg-slate-50">
      <OrgAdminSidebar currentPage="medical-records" />
      <main className="space-y-4 p-5 md:ml-64 md:p-8">
        <h1 className="text-2xl font-bold text-slate-900">Medical records</h1>
        <p className="max-w-xl rounded-lg border bg-white p-5 text-slate-700">
          Patients share medical records with their treating doctor. Clinicians can open shared records from their Doctor workspace while the patient's consent is active.
        </p>
      </main>
    </div>
  );
}
