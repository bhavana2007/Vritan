import { useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { apiClient } from "../api/client";
import { recordsApi } from "../api/records";
import PrescriptionQr from "../components/PrescriptionQr";

const blankMedicine = { name: "", dosage: "", frequency: "", duration: "", quantity: "", route: "", instructions: "" };
const medicineFields = [
    ["name", "Medicine name"], ["dosage", "Product strength"], ["frequency", "Frequency"],
    ["duration", "Duration"], ["quantity", "Quantity to dispense"], ["route", "Route"], ["instructions", "Instructions"],
];

export default function DoctorPrescriptionBuilder() {
    const { appointmentId } = useParams();
    const navigate = useNavigate();
    const draftKey = "consultation_" + appointmentId;
    const consultation = useMemo(() => {
        try { return JSON.parse(localStorage.getItem(draftKey)) || {}; }
        catch { return {}; }
    }, [draftKey]);

    const [diagnosis, setDiagnosis] = useState(consultation.diagnosis || "");
    const [medicines, setMedicines] = useState([]);
    const [medicine, setMedicine] = useState(blankMedicine);
    const [followUp, setFollowUp] = useState("");
    const [saving, setSaving] = useState(false);
    const [result, setResult] = useState(null);
    const [error, setError] = useState("");

    function addMedicine(event) {
        event.preventDefault();
        const quantity = Number(medicine.quantity);
        if (!medicine.name.trim() || !medicine.dosage.trim() || !medicine.frequency.trim()
            || !medicine.duration.trim() || !Number.isInteger(quantity) || quantity < 1) return;
        setMedicines((items) => [...items, { ...medicine, quantity, key: crypto.randomUUID() }]);
        setMedicine(blankMedicine);
    }

    async function finalize() {
        if (saving || result || !diagnosis.trim() || medicines.length === 0) return;
        setSaving(true);
        setError("");
        try {
            const key = "prescription_finalize_" + appointmentId;
            const requestId = sessionStorage.getItem(key) || crypto.randomUUID();
            sessionStorage.setItem(key, requestId);
            const response = await apiClient.post("/prescriptions/finalize", {
                appointment_id: appointmentId,
                diagnosis: diagnosis.trim(),
                chief_complaint: consultation.chief_complaint,
                clinical_notes: consultation.clinical_notes,
                medicines,
                follow_up_notes: followUp.trim(),
                request_id: requestId,
            });
            setResult(response);
            localStorage.removeItem(draftKey);
        } catch (err) {
            setError(err.message || "The prescription could not be finalized.");
        } finally {
            setSaving(false);
        }
    }

    return (
        <main className="min-h-screen bg-slate-50 px-5 py-8 text-slate-900">
            <div className="mx-auto max-w-5xl space-y-6">
                <button type="button" onClick={() => navigate("/doctor/consultation/" + appointmentId)}
                    className="text-sm font-semibold text-blue-700">Back to consultation</button>
                <header>
                    <h1 className="text-2xl font-bold">Prescription builder</h1>
                    <p className="mt-1 text-sm text-slate-600">Appointment {appointmentId}</p>
                </header>

                {error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}

                {result ? (
                    <section className="max-w-lg space-y-4 rounded-xl border border-emerald-200 bg-white p-5">
                        <h2 className="text-lg font-semibold">Prescription finalized</h2>
                        <p className="text-sm">Reference {result.prescription_id}</p>
                        <PrescriptionQr prescriptionId={result.id} />
                        <button type="button" onClick={() => recordsApi.openRecordPreview(result.pdf_url).catch((err) => setError(err.message))}
                            className="rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold">
                            Open printable prescription
                        </button>
                    </section>
                ) : (
                    <>
                        <label className="block rounded-xl border border-slate-200 bg-white p-5 text-sm font-semibold">
                            Diagnosis
                            <input value={diagnosis} onChange={(event) => setDiagnosis(event.target.value)}
                                className="mt-2 block w-full rounded-md border border-slate-300 px-3 py-2 font-normal" />
                        </label>
                        <form onSubmit={addMedicine} className="rounded-xl border border-slate-200 bg-white p-5">
                            <h2 className="mb-4 font-semibold">Add medication</h2>
                            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                                {medicineFields.map(([name, label]) => (
                                    <label key={name} className="text-sm font-semibold">
                                        {label}
                                        <input type={name === "quantity" ? "number" : "text"} min={name === "quantity" ? 1 : undefined}
                                            required={name !== "instructions" && name !== "route"} value={medicine[name]}
                                            maxLength={name === "dosage" ? 50 : undefined}
                                            onChange={(event) => setMedicine({ ...medicine, [name]: event.target.value })}
                                            className="mt-1 block w-full rounded-md border border-slate-300 px-3 py-2 font-normal" />
                                    </label>
                                ))}
                            </div>
                            <button className="mt-4 rounded-lg border border-slate-300 px-4 py-2 text-sm font-semibold">Add medication</button>
                        </form>

                        {medicines.length > 0 && (
                            <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
                                {medicines.map((item) => (
                                    <li key={item.key} className="flex items-start justify-between gap-4 p-4 text-sm">
                                        <div>
                                            <p className="font-semibold">{item.name} · {item.dosage}</p>
                                            <p className="mt-1 text-slate-600">{item.frequency} · {item.duration} · Quantity {item.quantity}</p>
                                            {item.instructions && <p className="text-slate-600">{item.instructions}</p>}
                                        </div>
                                        <button type="button" onClick={() => setMedicines((items) => items.filter((med) => med.key !== item.key))}
                                            className="font-semibold text-red-700">Remove</button>
                                    </li>
                                ))}
                            </ul>
                        )}

                        <label className="block rounded-xl border border-slate-200 bg-white p-5 text-sm font-semibold">
                            Follow-up notes
                            <textarea value={followUp} onChange={(event) => setFollowUp(event.target.value)}
                                className="mt-2 block w-full rounded-md border border-slate-300 px-3 py-2 font-normal" />
                        </label>
                        <button type="button" onClick={finalize} disabled={saving || !diagnosis.trim() || !medicines.length}
                            className="rounded-lg bg-emerald-700 px-5 py-2.5 text-sm font-semibold text-white disabled:opacity-50">
                            {saving ? "Finalizing…" : "Finalize prescription"}
                        </button>
                    </>
                )}
            </div>
        </main>
    );
}
