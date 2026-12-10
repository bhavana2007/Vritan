import { useState } from "react";
import { useNavigate } from "react-router-dom";
import PharmacySidebar from "../components/PharmacySidebar";
import { apiClient } from "../api/client";

const fields = [
    ["medicine_name", "Medicine"], ["strength", "Strength"], ["dosage", "Dosage"], ["frequency", "Frequency"],
    ["duration_days", "Days"], ["quantity_prescribed", "Quantity"],
];
const contacts = [
    ["external_patient_name", "Patient name"], ["external_doctor_name", "Prescribing doctor"],
    ["external_hospital_name", "Hospital or clinic"],
];
const makeMedicine = () => ({ id: crypto.randomUUID() });
const inputClass = "mt-1 block w-full rounded-md border border-slate-300 px-3 py-2";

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
        data.items = items.map(({ id }) => Object.fromEntries(fields.map(([field]) => {
            const value = form.get(id + "-" + field);
            return [field, field === "duration_days" || field === "quantity_prescribed" ? Number(value) : value];
        })));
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
        <div className="min-h-screen bg-slate-50">
            <PharmacySidebar currentPage="manual" />
            <main className="ml-64 p-6">
                <h1 className="mb-3 text-2xl font-bold">Manual prescription entry</h1>
                <p className="mb-5 text-sm text-slate-600">Record an external prescription for pharmacy review.</p>
                {error && <p role="alert" className="mb-3 text-sm text-red-700">{error}</p>}
                <form onSubmit={save} className="max-w-4xl space-y-6 rounded-xl border border-slate-200 bg-white p-5">
                    <div className="grid gap-3 md:grid-cols-3">
                        {contacts.map(([name, label]) => (
                            <label key={name} className="text-sm font-medium">
                                {label}<input name={name} className={inputClass} required />
                            </label>
                        ))}
                    </div>
                    {items.map(({ id }, index) => (
                        <fieldset key={id} className="rounded-lg border border-slate-200 p-4">
                            <legend className="px-2 text-sm font-semibold">Medicine {index + 1}</legend>
                            <div className="grid gap-3 md:grid-cols-3">
                                {fields.map(([name, label]) => {
                                    const kind = name === "duration_days" || name === "quantity_prescribed" ? "number" : "text";
                                    return <label key={name} className="text-sm font-medium">
                                        {label}<input name={id + "-" + name} type={kind} min={kind === "number" ? 1 : undefined}
                                            className={inputClass} required={name !== "strength"} />
                                    </label>;
                                })}
                            </div>
                            {items.length > 1 && <button type="button" className="mt-3 text-sm text-red-700"
                                onClick={() => setItems((rows) => rows.filter((item) => item.id !== id))}>Remove medicine</button>}
                        </fieldset>
                    ))}
                    <div className="flex gap-3">
                        <button type="button" className="rounded-md border border-slate-300 px-4 py-2 text-sm"
                            onClick={() => setItems((rows) => [...rows, makeMedicine()])}>Add medicine</button>
                        <button disabled={saving} className="rounded-md bg-teal-700 px-4 py-2 text-sm font-semibold text-white">
                            {saving ? "Saving…" : "Record prescription"}
                        </button>
                    </div>
                </form>
            </main>
        </div>
    );
}
