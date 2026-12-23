import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, FilePlus2, Plus, Trash2 } from "lucide-react";
import PharmacySidebar from "../components/PharmacySidebar";
import { apiClient } from "../api/client";

const fields = [
  ["medicine_name", "Medicine"],
  ["strength", "Strength"],
  ["dosage", "Dosage"],
  ["frequency", "Frequency"],
  ["duration_days", "Days"],
  ["quantity_prescribed", "Quantity"],
];
const contacts = [
  ["external_patient_name", "Patient name"],
  ["external_doctor_name", "Prescribing doctor"],
  ["external_hospital_name", "Hospital or clinic"],
];
const makeMedicine = () => ({ id: crypto.randomUUID() });
const inputClass =
  "mt-1.5 block w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20";

export default function ManualPrescriptionEntry() {
  const navigate = useNavigate();
  const [items, setItems] = useState(() => [makeMedicine()]);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  async function save(event) {
    event.preventDefault();
    setError("");
    setSaving(true);
    const form = new FormData(event.currentTarget);
    const data = Object.fromEntries(contacts.map(([name]) => [name, form.get(name)]));
    data.items = items.map(({ id }) =>
      Object.fromEntries(
        fields.map(([field]) => {
          const value = form.get(id + "-" + field);
          return [
            field,
            field === "duration_days" || field === "quantity_prescribed" ? Number(value) : value,
          ];
        })
      )
    );
    try {
      await apiClient.post("/api/v1/pharmacy/orders/manual", data);
      navigate("/pharmacy/dashboard");
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <PharmacySidebar currentPage="manual" />
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-4xl space-y-6">
          <header className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-50 text-blue-700">
                <FilePlus2 className="h-5 w-5" />
              </div>
              <div>
                <h1 className="text-2xl font-bold tracking-tight text-slate-900">
                  Manual Prescription Entry
                </h1>
                <p className="mt-0.5 text-sm text-slate-500">
                  Record an external paper or clinic prescription for pharmacist review and fulfillment.
                </p>
              </div>
            </div>
          </header>

          {error && (
            <div
              role="alert"
              className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
              <span>{error}</span>
            </div>
          )}

          <form
            onSubmit={save}
            className="space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
          >
            <div>
              <h2 className="mb-3 text-sm font-bold uppercase tracking-wider text-slate-500">
                Patient &amp; Prescriber Details
              </h2>
              <div className="grid gap-4 md:grid-cols-3">
                {contacts.map(([name, label]) => (
                  <label key={name} className="text-xs font-semibold text-slate-700">
                    {label}
                    <input name={name} className={inputClass} required />
                  </label>
                ))}
              </div>
            </div>

            <div className="space-y-4">
              <h2 className="text-sm font-bold uppercase tracking-wider text-slate-500">
                Prescribed Medicines
              </h2>
              {items.map(({ id }, index) => (
                <fieldset
                  key={id}
                  className="rounded-xl border border-slate-200 bg-slate-50/50 p-4"
                >
                  <div className="mb-3 flex items-center justify-between">
                    <legend className="text-sm font-bold text-slate-900">
                      Medicine {index + 1}
                    </legend>
                    {items.length > 1 && (
                      <button
                        type="button"
                        className="inline-flex items-center gap-1 text-xs font-semibold text-red-600 hover:text-red-700"
                        onClick={() => setItems((rows) => rows.filter((item) => item.id !== id))}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Remove medicine
                      </button>
                    )}
                  </div>
                  <div className="grid gap-3 md:grid-cols-3">
                    {fields.map(([name, label]) => {
                      const kind =
                        name === "duration_days" || name === "quantity_prescribed"
                          ? "number"
                          : "text";
                      return (
                        <label key={name} className="text-xs font-semibold text-slate-700">
                          {label}
                          <input
                            name={id + "-" + name}
                            type={kind}
                            min={kind === "number" ? 1 : undefined}
                            className={inputClass}
                            required={name !== "strength"}
                          />
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              ))}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              <button
                type="button"
                className="inline-flex items-center gap-2 rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
                onClick={() => setItems((rows) => [...rows, makeMedicine()])}
              >
                <Plus className="h-4 w-4" />
                Add medicine
              </button>
              <button
                disabled={saving}
                className="inline-flex items-center gap-2 rounded-xl bg-blue-700 px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-800 disabled:opacity-50"
              >
                {saving ? "Saving…" : "Record prescription"}
              </button>
            </div>
          </form>
        </div>
      </main>
    </div>
  );
}
