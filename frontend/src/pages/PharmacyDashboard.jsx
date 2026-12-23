import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  AlertCircle,
  CheckCircle2,
  ClipboardCheck,
  Package,
  Pill,
  QrCode,
  Receipt,
  RefreshCw,
  Search,
  ShieldCheck,
} from "lucide-react";
import PharmacySidebar from "../components/PharmacySidebar";
import { apiClient } from "../api/client";
import { prescriptionsApi } from "../api/prescriptions";
import { PHARMACY_API_BASE, usePharmacyPortal } from "../hooks/usePharmacyPortal";

const inputClass =
  "w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-600/20";
const primaryButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-xl bg-blue-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-800 disabled:cursor-not-allowed disabled:opacity-50";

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

function statusBadgeClass(status) {
  switch (status) {
    case "Verified":
      return "bg-emerald-50 text-emerald-800 border-emerald-200";
    case "Partially Dispensed":
      return "bg-amber-50 text-amber-800 border-amber-200";
    case "Dispensed":
      return "bg-blue-50 text-blue-800 border-blue-200";
    case "Pending":
      return "bg-slate-100 text-slate-700 border-slate-200";
    default:
      return "bg-slate-100 text-slate-700 border-slate-200";
  }
}

export default function PharmacyDashboard() {
  const location = useLocation();
  const {
    queue,
    inventory,
    altRequests,
    busy,
    error,
    setError,
    message,
    setMessage,
    refresh,
    run,
  } = usePharmacyPortal();

  const [input, setInput] = useState(location.state?.verificationToken || "");
  const [verification, setVerification] = useState(null);
  const [selected, setSelected] = useState(null);
  const [receipts, setReceipts] = useState([]);
  const [quantities, setQuantities] = useState({});
  const [substitutions, setSubstitutions] = useState({});
  const [confirmationId, setConfirmationId] = useState(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");

  const order = queue?.items.find((item) => item.order_uid === selected);
  const selectedId = order?.order_uid;
  const canDispense =
    order?.source === "Digital" && ["Verified", "Partially Dispensed"].includes(order.status);

  const refreshReceipts = useCallback(async (uid) => {
    const history = await apiClient.get(
      PHARMACY_API_BASE + "/orders/" + encodeURIComponent(uid) + "/receipts"
    );
    setReceipts(history.data.items || []);
  }, []);

  useEffect(() => {
    if (selectedId && order?.source === "Digital") {
      refreshReceipts(selectedId).catch((err) => setError(err.message));
    }
  }, [selectedId, order?.source, refreshReceipts, setError]);

  const filteredOrders = useMemo(() => {
    const items = queue?.items || [];
    const q = searchQuery.trim().toLowerCase();
    return items.filter((item) => {
      if (statusFilter !== "ALL" && item.status !== statusFilter) return false;
      if (!q) return true;
      return JSON.stringify(item).toLowerCase().includes(q);
    });
  }, [queue?.items, searchQuery, statusFilter]);

  const stats = useMemo(() => {
    const items = queue?.items || [];
    return {
      totalOrders: items.length,
      readyToDispense: items.filter((i) => ["Verified", "Partially Dispensed"].includes(i.status)).length,
      pendingSubstitutions: altRequests.length,
      activeBatches: inventory.length,
    };
  }, [queue?.items, altRequests.length, inventory.length]);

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
      const { data } = await apiClient.post(PHARMACY_API_BASE + "/orders/claim", {
        verification_id: verification.token,
      });
      setSelected(data.order_uid);
      setQuantities({});
      setSubstitutions({});
      setConfirmationId(null);
      setVerification(null);
      setMessage("Prescription added to the active pharmacy queue.");
      await refresh();
    });
  }

  function dispense(event) {
    event.preventDefault();
    const amounts = Object.fromEntries(
      Object.entries(quantities)
        .filter(([, value]) => Number(value) > 0)
        .map(([id, value]) => [id, Number(value)])
    );
    if (!Object.keys(amounts).length) {
      setError("Enter the quantity dispensed for at least one medicine.");
      return;
    }
    const requestId = confirmationId || crypto.randomUUID();
    setConfirmationId(requestId);
    return run(async () => {
      await apiClient.post(
        PHARMACY_API_BASE + "/orders/" + encodeURIComponent(selectedId) + "/dispense",
        {
          request_id: requestId,
          quantities: amounts,
          substitutions,
        }
      );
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
      <main className="p-4 pt-20 sm:p-6 sm:pt-20 lg:ml-64 lg:p-8 lg:pt-8">
        <div className="mx-auto max-w-7xl space-y-6">
          {/* Header */}
          <header className="flex flex-col justify-between gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:flex-row sm:items-center">
            <div>
              <p className="text-xs font-bold uppercase tracking-wider text-blue-700">
                Clinical Dispensary Operations
              </p>
              <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900">
                Pharmacy Queue &amp; Fulfillment
              </h1>
              <p className="mt-1 text-sm text-slate-500">
                Verify patient prescription QR codes, review authorized substitutions, and confirm batch dispensing.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <Link
                to="/pharmacy/inventory"
                className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
              >
                <Package className="h-4 w-4 text-slate-500" />
                Inventory ({stats.activeBatches})
              </Link>
              <Link
                to="/pharmacy/alternatives"
                className="inline-flex items-center gap-2 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
              >
                <RefreshCw className="h-4 w-4 text-slate-500" />
                Substitutions
                {stats.pendingSubstitutions > 0 && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-bold text-amber-800">
                    {stats.pendingSubstitutions}
                  </span>
                )}
              </Link>
            </div>
          </header>

          {/* Summary KPI Strip */}
          <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Active Queue
              </p>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">{stats.totalOrders}</p>
              <p className="mt-1 text-xs text-slate-500">Digital &amp; external orders</p>
            </div>
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-sm">
              <p className="text-xs font-semibold uppercase tracking-wider text-emerald-800">
                Ready to Dispense
              </p>
              <p className="mt-2 text-2xl font-extrabold text-emerald-900">
                {stats.readyToDispense}
              </p>
              <p className="mt-1 text-xs text-emerald-700">Verified or partial orders</p>
            </div>
            <Link
              to="/pharmacy/alternatives"
              className="rounded-2xl border border-amber-200 bg-amber-50/50 p-4 shadow-sm transition hover:border-amber-300"
            >
              <p className="text-xs font-semibold uppercase tracking-wider text-amber-800">
                Pending Substitutions
              </p>
              <p className="mt-2 text-2xl font-extrabold text-amber-900">
                {stats.pendingSubstitutions}
              </p>
              <p className="mt-1 text-xs text-amber-700">Patient consent requests</p>
            </Link>
            <Link
              to="/pharmacy/inventory"
              className="rounded-2xl border border-blue-200 bg-blue-50/40 p-4 shadow-sm transition hover:border-blue-300"
            >
              <p className="text-xs font-semibold uppercase tracking-wider text-blue-800">
                Stock Batches
              </p>
              <p className="mt-2 text-2xl font-extrabold text-blue-900">{stats.activeBatches}</p>
              <p className="mt-1 text-xs text-blue-700">Tracked inventory lots</p>
            </Link>
          </section>

          {/* Status Banners */}
          {error && (
            <div
              role="alert"
              className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
              <span>{error}</span>
            </div>
          )}
          {message && (
            <div
              role="status"
              className="flex items-start gap-3 rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-sm text-emerald-900"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              <span>{message}</span>
            </div>
          )}
          {queue && !queue.fulfillment_enabled && (
            <div
              role="status"
              className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
            >
              Verification is available. Inventory and dispensing are awaiting database setup.
            </div>
          )}

          {/* QR Verification Card */}
          <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-6 shadow-sm">
            <div className="mb-4 flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-50 text-blue-700">
                <QrCode className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-bold text-slate-900">Verify a Prescription</h2>
                <p className="text-xs text-slate-500">
                  Paste a Vritan QR token or verification URL to validate authenticity and claim for dispensing.
                </p>
              </div>
            </div>

            <form onSubmit={verify} className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <label className="flex-1 text-xs font-semibold text-slate-700">
                QR token or verification link
                <input
                  className={`${inputClass} mt-1.5`}
                  value={input}
                  onChange={(event) => {
                    setInput(event.target.value);
                    setVerification(null);
                  }}
                  placeholder="vritan-rx-... or https://.../rx/..."
                  autoComplete="off"
                  required
                />
              </label>
              <button className={primaryButtonClass} disabled={busy}>
                <ShieldCheck className="h-4 w-4" />
                Verify
              </button>
            </form>

            {verification && (
              <div className="mt-4 space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-bold text-slate-900">
                    {verification.valid
                      ? "Prescription verified"
                      : "Verification " + verification.status}
                  </p>
                  {verification.valid && (
                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-800">
                      Authentic Digital Rx
                    </span>
                  )}
                </div>
                {verification.valid && (
                  <>
                    <p className="text-xs font-medium text-slate-600">
                      {verification.prescription_reference} · {verification.issued_by}
                    </p>
                    <ul className="space-y-1.5 rounded-lg border border-slate-200 bg-white p-3 text-sm">
                      {verification.medicines.map((item, index) => (
                        <li key={item.name + index} className="flex items-start gap-2 text-slate-700">
                          <Pill className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" />
                          <span>
                            <strong className="text-slate-900">{item.name}</strong> · {item.dosage} ·{" "}
                            {item.frequency} · {item.duration}
                            {item.quantity != null ? " · Quantity " + item.quantity : ""}
                            {item.instructions ? " · " + item.instructions : ""}
                          </span>
                        </li>
                      ))}
                    </ul>
                    {verification.dispensable ? (
                      <button
                        type="button"
                        className={primaryButtonClass}
                        onClick={claim}
                        disabled={busy || !queue?.fulfillment_enabled}
                      >
                        Add to pharmacy queue
                      </button>
                    ) : (
                      <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs font-medium text-amber-800">
                        Manual review required. This code does not authorize inventory dispensing.
                      </p>
                    )}
                  </>
                )}
              </div>
            )}
          </section>

          {/* Main 2-Column Workspace: Orders List + Selected Order Detail */}
          <div className="grid min-w-0 items-start gap-6 xl:grid-cols-12">
            {/* Orders Queue */}
            <section className="min-w-0 space-y-4 rounded-2xl border border-slate-200 bg-white p-4 sm:p-5 shadow-sm xl:col-span-5">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-base font-bold text-slate-900">Orders Queue</h2>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-700">
                  {filteredOrders.length} shown
                </span>
              </div>

              <div className="space-y-2.5">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search order ID, patient, or medicine..."
                    className="w-full rounded-xl border border-slate-200 bg-slate-50 py-2 pl-9 pr-3 text-xs text-slate-800 placeholder:text-slate-400 focus:border-blue-500 focus:bg-white focus:outline-none"
                  />
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {["ALL", "Verified", "Partially Dispensed", "Pending", "Dispensed"].map((status) => (
                    <button
                      key={status}
                      type="button"
                      onClick={() => setStatusFilter(status)}
                      className={`rounded-lg px-2.5 py-1 text-[11px] font-semibold transition ${
                        statusFilter === status
                          ? "bg-blue-700 text-white"
                          : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                      }`}
                    >
                      {status === "ALL" ? "All" : status}
                    </button>
                  ))}
                </div>
              </div>

              {!queue && <p className="py-6 text-center text-sm text-slate-500">Loading orders…</p>}
              {queue && filteredOrders.length === 0 && (
                <p className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-sm text-slate-500">
                  No matching pharmacy orders.
                </p>
              )}

              <div className="max-h-[540px] space-y-2.5 overflow-y-auto pr-1">
                {filteredOrders.map((item) => {
                  const isSelected = item.order_uid === selected;
                  return (
                    <button
                      type="button"
                      key={item.order_uid}
                      onClick={() => select(item.order_uid)}
                      className={`flex w-full min-w-0 flex-wrap items-center justify-between gap-2.5 sm:flex-nowrap sm:gap-3 rounded-xl border p-3.5 text-left transition ${
                        isSelected
                          ? "border-blue-500 bg-blue-50/70 ring-1 ring-blue-500"
                          : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
                          <span className="break-words text-sm font-semibold text-slate-900">
                            {item.external_patient_name || "Digital prescription"}
                          </span>
                          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-slate-600">
                            {item.source}
                          </span>
                        </div>
                        <p className="mt-1 text-xs text-slate-500">
                          {item.order_uid} · {item.items.length}{" "}
                          {item.items.length === 1 ? "medicine" : "medicines"}
                        </p>
                      </div>
                      <span
                        className={`shrink-0 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${statusBadgeClass(
                          item.status
                        )}`}
                      >
                        {item.status}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>

            {/* Selected Order Fulfillment Panel */}
            <section className="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 sm:p-6 shadow-sm xl:col-span-7">
              {!order ? (
                <div className="flex flex-col items-center justify-center py-16 text-center">
                  <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-slate-100 text-slate-400">
                    <ClipboardCheck className="h-6 w-6" />
                  </div>
                  <h3 className="mt-4 text-sm font-bold text-slate-900">Select an order to dispense</h3>
                  <p className="mt-1 max-w-sm text-xs text-slate-500">
                    Choose a prescription from the queue on the left or verify a new QR code above to begin fulfillment.
                  </p>
                </div>
              ) : (
                <div className="space-y-5">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 pb-4">
                    <div>
                      <div className="flex items-center gap-2">
                        <h2 className="text-lg font-bold text-slate-900">
                          {order.source} Order · {order.order_uid}
                        </h2>
                        <span
                          className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${statusBadgeClass(
                            order.status
                          )}`}
                        >
                          {order.status}
                        </span>
                      </div>
                      {order.source === "External" && (
                        <p className="mt-1 text-xs font-medium text-slate-600">
                          {order.external_patient_name} · Dr. {order.external_doctor_name} ·{" "}
                          {order.external_hospital_name}
                        </p>
                      )}
                    </div>
                  </div>

                  <form onSubmit={dispense} className="space-y-3.5">
                    {order.items.map((item) => {
                      const remaining = item.prescribed - item.dispensed;
                      const pct = item.prescribed
                        ? Math.min(100, Math.round((item.dispensed / item.prescribed) * 100))
                        : 0;
                      const useSub = Boolean(substitutions[item.id]);
                      const maxStock = useSub
                        ? item.approved_substitution_available || 0
                        : item.available || 0;

                      return (
                        <div
                          key={item.id}
                          className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50/50 p-4 text-sm"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <div>
                              <p className="font-bold text-slate-900">
                                {item.name} · {item.dosage}
                              </p>
                              <p className="text-xs text-slate-600">
                                {item.frequency}
                                {item.instructions && " · " + item.instructions}
                              </p>
                            </div>
                            <span className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700">
                              {item.dispensed} / {item.prescribed} dispensed
                            </span>
                          </div>

                          <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                            <div
                              className="h-full rounded-full bg-emerald-600 transition-all"
                              style={{ width: `${pct}%` }}
                            />
                          </div>

                          {item.available != null && (
                            <p className="text-xs font-medium text-slate-600">
                              {item.available} unexpired units available in stock
                            </p>
                          )}

                          {item.approved_substitution && (
                            <div className="space-y-1.5 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                              <p className="font-bold">
                                Approved Substitution: {item.approved_substitution.proposed_product_name}
                                {item.approved_substitution_available != null &&
                                  ` (${item.approved_substitution_available} in stock)`}
                              </p>
                              <p className="text-emerald-700">
                                Authorized by {item.approved_substitution.reviewer_name} (
                                {item.approved_substitution.reviewer_role})
                              </p>
                              {canDispense && remaining > 0 && (
                                <label className="inline-flex cursor-pointer items-center gap-2 pt-1 font-semibold">
                                  <input
                                    type="checkbox"
                                    className="rounded border-emerald-400 text-emerald-700 focus:ring-emerald-600"
                                    checked={
                                      substitutions[item.id] === item.approved_substitution.request_uid
                                    }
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
                              <p className="text-xs font-medium text-amber-700">
                                Unapproved substitutions cannot be dispensed during QR fulfilment.
                              </p>
                            )}

                          {canDispense && remaining > 0 && maxStock > 0 && (
                            <label className="block pt-1 text-xs font-semibold text-slate-700">
                              Quantity to confirm (max {Math.min(remaining, maxStock)})
                              <input
                                className={`${inputClass} mt-1`}
                                type="number"
                                min="0"
                                max={Math.min(remaining, maxStock)}
                                value={quantities[item.id] || ""}
                                onChange={(event) => {
                                  setQuantities({ ...quantities, [item.id]: event.target.value });
                                  setConfirmationId(null);
                                }}
                              />
                            </label>
                          )}
                        </div>
                      );
                    })}

                    {canDispense && (
                      <div className="pt-1">
                        <button className={primaryButtonClass} disabled={busy}>
                          Confirm dispensing
                        </button>
                      </div>
                    )}
                  </form>

                  {order.source === "External" && order.status === "Pending" && (
                    <button
                      type="button"
                      className={primaryButtonClass}
                      disabled={busy}
                      onClick={() =>
                        run(async () => {
                          await apiClient.put(
                            PHARMACY_API_BASE +
                              "/orders/" +
                              encodeURIComponent(order.order_uid) +
                              "/verify"
                          );
                          setMessage("Manual review marked complete.");
                          await refresh();
                        })
                      }
                    >
                      Mark manual review complete
                    </button>
                  )}

                  {receipts.length > 0 && order.source === "Digital" && (
                    <div className="space-y-2.5 border-t border-slate-200 pt-4">
                      <div className="flex items-center gap-2">
                        <Receipt className="h-4 w-4 text-slate-500" />
                        <h3 className="text-sm font-bold text-slate-900">Dispensing History</h3>
                      </div>
                      <div className="space-y-2">
                        {receipts.map((receipt) => (
                          <div
                            key={receipt.id}
                            className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700"
                          >
                            <p className="font-bold text-slate-900">
                              Receipt #{receipt.id} · {receipt.status}
                            </p>
                            {receipt.batches.map((batch, index) => (
                              <p key={batch.batch_id + "-" + index} className="mt-1">
                                {order.items.find((item) => item.id === batch.item_id)?.name ||
                                  "Medicine"}{" "}
                                · {batch.quantity} units · Batch {batch.batch_number} · Expires{" "}
                                {batch.expires_on}
                              </p>
                            ))}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>
          </div>
        </div>
      </main>
    </div>
  );
}
