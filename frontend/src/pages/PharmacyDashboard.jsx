import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import PharmacySidebar from "../components/PharmacySidebar";
import { apiClient } from "../api/client";
import { prescriptionsApi } from "../api/prescriptions";
import { medicinesApi } from "../api/medicines";

const base = "/api/v1/pharmacy";
const inputClass = "w-full rounded-md border border-slate-300 px-3 py-2 text-sm";
const actionClass = "rounded-md bg-teal-700 px-4 py-2 text-sm font-semibold text-white disabled:opacity-50";
const stockFields = [
    ["medicine_name", "Medicine name", "text"], ["strength", "Product strength", "text"],
    ["batch_number", "Batch number", "text"], ["expires_on", "Expiry date", "date"], ["quantity", "Units received", "number"],
];

function tokenFromInput(value) {
    const clean = value.trim();
    if (/^vritan-rx-[A-Za-z0-9_-]{32}$/.test(clean)) return clean;
    try {
        const match = /^\/rx\/(vritan-rx-[A-Za-z0-9_-]{32})$/.exec(new URL(clean).pathname);
        return match?.[1] || "";
    } catch {
        return "";
    }
}

export default function PharmacyDashboard() {
    const location = useLocation();
    const [input, setInput] = useState(location.state?.verificationToken || "");
    const [verification, setVerification] = useState(null);
    const [queue, setQueue] = useState(null);
    const [selected, setSelected] = useState(null);
    const [inventory, setInventory] = useState([]);
    const [receipts, setReceipts] = useState([]);
    const [quantities, setQuantities] = useState({});
    const [substitutions, setSubstitutions] = useState({});
    const [altRequests, setAltRequests] = useState([]);
    const [reviewReasons, setReviewReasons] = useState({});
    const [confirmationId, setConfirmationId] = useState(null);
    const [busy, setBusy] = useState(false);
    const actionInFlight = useRef(false);
    const [error, setError] = useState("");
    const [message, setMessage] = useState("");

    const refresh = useCallback(async () => {
        const response = await apiClient.get(base + "/queue");
        setQueue(response.data);
        if (response.data.fulfillment_enabled) {
            const stock = await apiClient.get(base + "/inventory/batches");
            setInventory(stock.data.items);
        }
        try {
            const altRes = await medicinesApi.listAlternativeRequests({ status_filter: "PENDING_REVIEW" });
            setAltRequests(altRes?.data?.items || altRes?.items || []);
        } catch {
            // Pharmacy may only review verified orders
        }
    }, []);

    useEffect(() => {
        refresh().catch((err) => setError(err.message));
    }, [refresh]);

    const order = queue?.items.find((item) => item.order_uid === selected);
    const selectedId = order?.order_uid;
    const canDispense = order?.source === "Digital" && ["Verified", "Partially Dispensed"].includes(order.status);

    const refreshReceipts = useCallback(async (uid) => {
        const history = await apiClient.get(base + "/orders/" + encodeURIComponent(uid) + "/receipts");
        setReceipts(history.data.items);
    }, []);

    useEffect(() => {
        if (selectedId && order?.source === "Digital") refreshReceipts(selectedId).catch((err) => setError(err.message));
    }, [selectedId, order?.source, refreshReceipts]);

    async function run(action) {
        if (actionInFlight.current) return;
        actionInFlight.current = true;
        setBusy(true);
        setError("");
        setMessage("");
        try {
            await action();
        } catch (err) {
            setError(err.message || "The pharmacy request failed.");
        } finally {
            actionInFlight.current = false;
            setBusy(false);
        }
    }

    async function verify(event) {
        event.preventDefault();
        setVerification(null);
        await run(async () => {
            const token = tokenFromInput(input);
            if (!token) throw new Error("Enter a Vritan QR token or verification link.");
            const result = await prescriptionsApi.verifyQR(token);
            setVerification({ ...result, token });
        });
    }

    function claim() {
        return run(async () => {
            const { data } = await apiClient.post(base + "/orders/claim", { verification_id: verification.token });
            setSelected(data.order_uid);
            setQuantities({});
            setSubstitutions({});
            setConfirmationId(null);
            setVerification(null);
            await refresh();
        });
    }

    function receive(event) {
        event.preventDefault();
        const form = event.currentTarget;
        const fields = Object.fromEntries(new FormData(form));
        return run(async () => {
            await apiClient.post(base + "/inventory/batches", { ...fields, quantity: Number(fields.quantity) });
            form.reset();
            setMessage("Inventory batch recorded.");
            await refresh();
        });
    }

    function dispense(event) {
        event.preventDefault();
        const amounts = Object.fromEntries(Object.entries(quantities).filter(([, value]) => Number(value) > 0)
            .map(([id, value]) => [id, Number(value)]));
        if (!Object.keys(amounts).length) {
            setError("Enter the quantity dispensed for at least one medicine.");
            return;
        }
        const requestId = confirmationId || crypto.randomUUID();
        setConfirmationId(requestId);
        return run(async () => {
            await apiClient.post(base + "/orders/" + encodeURIComponent(selectedId) + "/dispense", {
                request_id: requestId, quantities: amounts, substitutions,
            });
            setConfirmationId(null);
            setQuantities({});
            setSubstitutions({});
            setMessage("Dispensing confirmed.");
            await Promise.all([refresh(), refreshReceipts(selectedId)]);
        });
    }

    function select(uid) {
        setSelected(uid);
        setQuantities({});
        setSubstitutions({});
        setConfirmationId(null);
        setReceipts([]);
    }

    return (
        <div className="min-h-screen bg-slate-50 text-slate-900">
            <PharmacySidebar currentPage="dashboard" />
            <main className="ml-64 space-y-6 p-6">
                <h1 className="text-2xl font-bold">Pharmacy queue</h1>
                {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}</p>}
                {message && <p role="status" className="rounded-lg bg-teal-50 p-3 text-sm text-teal-900">{message}</p>}
                {queue && !queue.fulfillment_enabled && (
                    <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
                        Verification is available. Inventory and dispensing are awaiting database setup.
                    </p>
                )}

                <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5">
                    <h2 className="font-semibold">Verify a prescription</h2>
                    <form onSubmit={verify} className="flex items-end gap-3">
                        <label className="flex-1 text-sm font-medium">
                            QR token or verification link
                            <input className={inputClass} value={input} onChange={(event) => {
                                setInput(event.target.value); setVerification(null);
                            }} autoComplete="off" required />
                        </label>
                        <button className={actionClass} disabled={busy}>Verify</button>
                    </form>
                    {verification && (
                        <div className="space-y-2 rounded-md bg-slate-50 p-4">
                            <p className="font-semibold">
                                {verification.valid ? "Prescription verified" : "Verification " + verification.status}
                            </p>
                            {verification.valid && (
                                <>
                                    <p className="text-sm">{verification.prescription_reference} · {verification.issued_by}</p>
                                    <ul className="list-disc pl-5 text-sm">
                                        {verification.medicines.map((item, index) => (
                                            <li key={item.name + index}>
                                                {item.name} · {item.dosage} · {item.frequency} · {item.duration}
                                                {item.quantity != null ? " · Quantity " + item.quantity : ""}
                                                {item.instructions ? " · " + item.instructions : ""}
                                            </li>
                                        ))}
                                    </ul>
                                    {verification.dispensable ? (
                                        <button type="button" className={actionClass} onClick={claim}
                                            disabled={busy || !queue?.fulfillment_enabled}>Add to pharmacy queue</button>
                                    ) : <p className="text-sm text-amber-800">Manual review required. This code does not authorize inventory dispensing.</p>}
                                </>
                            )}
                        </div>
                    )}
                </section>

                <div className="grid items-start gap-5 xl:grid-cols-2">
                    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5">
                        <h2 className="font-semibold">Orders</h2>
                        {!queue && <p className="text-sm text-slate-600">Loading orders…</p>}
                        {queue?.items.length === 0 && <p className="text-sm text-slate-600">No pharmacy orders yet.</p>}
                        {queue?.items.map((item) => (
                            <button type="button" key={item.order_uid} onClick={() => select(item.order_uid)}
                                className="flex w-full items-center justify-between gap-3 rounded-md border border-slate-200 p-3 text-left text-sm hover:bg-slate-50">
                                <span>{item.external_patient_name || "Digital prescription"} · {item.items.length} items</span>
                                <span className="font-semibold">{item.status}</span>
                            </button>
                        ))}
                    </section>

                    {order && (
                        <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5">
                            <h2 className="font-semibold">{order.source} order · {order.status}</h2>
                            {order.source === "External" && (
                                <p className="text-sm text-slate-700">{order.external_patient_name} · {order.external_doctor_name} · {order.external_hospital_name}</p>
                            )}
                            <form onSubmit={dispense} className="space-y-3">
                                {order.items.map((item) => {
                                    const remaining = item.prescribed - item.dispensed;
                                    return (
                                        <div key={item.id} className="rounded-md border border-slate-200 p-3 text-sm">
                                            <p className="font-semibold">{item.name} · {item.dosage}</p>
                                            <p>{item.frequency}{item.instructions && " · " + item.instructions}</p>
                                            <p className="text-slate-600">
                                                {item.dispensed} of {item.prescribed} dispensed
                                                {item.available != null && " · " + item.available + " unexpired units available"}
                                            </p>
                                            {item.approved_substitution && (
                                                <div className="mt-2 rounded bg-emerald-50 border border-emerald-200 p-2 text-xs text-emerald-900 space-y-1">
                                                    <p className="font-semibold">
                                                        Approved Substitution: {item.approved_substitution.proposed_product_name}
                                                        {item.approved_substitution_available != null && ` (${item.approved_substitution_available} in stock)`}
                                                    </p>
                                                    <p className="text-emerald-700">
                                                        Authorized by {item.approved_substitution.reviewer_name} ({item.approved_substitution.reviewer_role})
                                                    </p>
                                                    {canDispense && remaining > 0 && (
                                                        <label className="inline-flex items-center gap-2 font-medium">
                                                            <input
                                                                type="checkbox"
                                                                checked={substitutions[item.id] === item.approved_substitution.request_uid}
                                                                onChange={(e) => {
                                                                    const next = { ...substitutions };
                                                                    if (e.target.checked) {
                                                                        next[item.id] = item.approved_substitution.request_uid;
                                                                    } else {
                                                                        delete next[item.id];
                                                                    }
                                                                    setSubstitutions(next);
                                                                }}
                                                            />
                                                            Dispense approved alternative instead of original brand
                                                        </label>
                                                    )}
                                                </div>
                                            )}
                                            {Array.isArray(item.substitution_requests) &&
                                                item.substitution_requests.some((s) => s.status !== "APPROVED") && (
                                                    <p className="mt-1 text-xs text-amber-700">
                                                        Unapproved substitutions cannot be dispensed during QR fulfilment.
                                                    </p>
                                                )}
                                            {canDispense && remaining > 0 && (item.available > 0 || (substitutions[item.id] && (item.approved_substitution_available || 0) > 0)) && (
                                                <label className="mt-2 block">Quantity to confirm
                                                    <input className={inputClass} type="number" min="0"
                                                        max={Math.min(
                                                            remaining,
                                                            substitutions[item.id] ? (item.approved_substitution_available || 0) : (item.available || 0)
                                                        )}
                                                        value={quantities[item.id] || ""} onChange={(event) => {
                                                            setQuantities({ ...quantities, [item.id]: event.target.value });
                                                            setConfirmationId(null);
                                                        }} />
                                                </label>
                                            )}
                                        </div>
                                    );
                                })}
                                {canDispense && <button className={actionClass} disabled={busy}>Confirm dispensing</button>}
                            </form>
                            {order.source === "External" && order.status === "Pending" && (
                                <button type="button" className={actionClass} disabled={busy} onClick={() => run(async () => {
                                    await apiClient.put(base + "/orders/" + encodeURIComponent(order.order_uid) + "/verify");
                                    await refresh();
                                })}>Mark manual review complete</button>
                            )}
                            {receipts.length > 0 && order.source === "Digital" && (
                                <div className="space-y-2">
                                    <h3 className="font-semibold">Dispensing history</h3>
                                    {receipts.map((receipt) => (
                                        <div key={receipt.id} className="rounded-md bg-slate-50 p-3 text-sm">
                                            <p>Receipt {receipt.id} · {receipt.status}</p>
                                            {receipt.batches.map((batch, index) => (
                                                <p key={batch.batch_id + "-" + index}>
                                                    {order.items.find((item) => item.id === batch.item_id)?.name || "Medicine"} ·
                                                    {" "}{batch.quantity} units · Batch {batch.batch_number} · Expires {batch.expires_on}
                                                </p>
                                            ))}
                                        </div>
                                    ))}
                                </div>
                            )}
                        </section>
                    )}
                </div>

                {altRequests.length > 0 && (
                    <section className="space-y-4 rounded-xl border border-amber-200 bg-white p-5">
                        <div>
                            <h2 className="font-semibold">Patient Alternative Review Requests ({altRequests.length})</h2>
                            <p className="text-xs text-slate-600 mt-1">
                                Review equivalent brand substitution requests submitted with patient consent.
                            </p>
                        </div>
                        <div className="space-y-3">
                            {altRequests.map((req) => (
                                <div key={req.request_uid} className="rounded-lg border border-slate-200 p-3 text-sm space-y-2">
                                    <div className="flex flex-wrap justify-between gap-2">
                                        <p className="font-semibold">
                                            {req.original_medicine_name} &rarr; {req.proposed_product_name}
                                            {req.proposed_manufacturer ? ` (${req.proposed_manufacturer})` : ""}
                                        </p>
                                        <span className="text-xs px-2 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold">{req.status}</span>
                                    </div>
                                    <div className="flex flex-wrap gap-2 items-center">
                                        <input
                                            type="text"
                                            value={reviewReasons[req.request_uid] || ""}
                                            onChange={(e) => setReviewReasons({ ...reviewReasons, [req.request_uid]: e.target.value })}
                                            placeholder="Pharmacist verification note..."
                                            className="flex-1 min-w-[200px] rounded-md border border-slate-300 px-3 py-1.5 text-xs"
                                        />
                                        <button
                                            type="button"
                                            disabled={busy}
                                            onClick={() => run(async () => {
                                                await medicinesApi.reviewAlternativeRequest(req.request_uid, {
                                                    decision: "APPROVED",
                                                    reason: reviewReasons[req.request_uid] || "Verified therapeutically equivalent by pharmacist",
                                                });
                                                setMessage("Substitution request approved.");
                                                await refresh();
                                            })}
                                            className="rounded-md bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white"
                                        >
                                            Approve
                                        </button>
                                        <button
                                            type="button"
                                            disabled={busy}
                                            onClick={() => run(async () => {
                                                await medicinesApi.reviewAlternativeRequest(req.request_uid, {
                                                    decision: "REJECTED",
                                                    reason: reviewReasons[req.request_uid] || "Rejected during pharmacist verification",
                                                });
                                                setMessage("Substitution request rejected.");
                                                await refresh();
                                            })}
                                            className="rounded-md bg-red-600 px-3 py-1.5 text-xs font-semibold text-white"
                                        >
                                            Reject
                                        </button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </section>
                )}

                {queue?.fulfillment_enabled && (
                    <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5">
                        <h2 className="font-semibold">Inventory batches</h2>
                        <form onSubmit={receive} className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
                            {stockFields.map(([name, label, type]) => (
                                <label key={name} className="text-sm font-medium">
                                    {label}<input name={name} type={type} min={type === "number" ? 1 : undefined} className={inputClass} required />
                                </label>
                            ))}
                            <button className={actionClass} disabled={busy}>Receive batch</button>
                        </form>
                        {inventory.length === 0 && <p className="text-sm text-slate-600">No batches recorded.</p>}
                        <ul className="divide-y divide-slate-100 text-sm">
                            {inventory.map((batch) => (
                                <li key={batch.id} className="py-2">
                                    {batch.medicine_name} · {batch.strength} · Batch {batch.batch_number} · {batch.quantity} units · Expires {batch.expires_on}
                                </li>
                            ))}
                        </ul>
                    </section>
                )}
            </main>
        </div>
    );
}
