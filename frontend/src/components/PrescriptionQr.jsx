import { useEffect, useState } from "react";
import { prescriptionsApi } from "../api/prescriptions";

const labels = {
  active: "Active verification code",
  expired: "This verification code has expired.",
  revoked: "This verification code has been revoked.",
  used: "This prescription has already been dispensed.",
  not_issued: "A verification code has not been issued.",
};

export default function PrescriptionQr({ prescriptionId, recordId, patientControls = false, showLink = true }) {
  const [verification, setVerification] = useState(null);
  const [image, setImage] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const params = prescriptionId ? { prescription_id: prescriptionId } : { medical_record_id: recordId };
  const query = new URLSearchParams(params).toString();
  const status = verification?.status;
  const token = verification?.verification_id;

  useEffect(() => {
    let current = true;
    async function refresh() {
      try {
        const result = await prescriptionsApi.qrStatus(query);
        if (current) { setVerification(result); setError(""); }
      } catch (err) {
        if (current) { setVerification(null); setError(err.message); }
      }
    }
    refresh();
    const interval = window.setInterval(refresh, 10000);
    return () => { current = false; window.clearInterval(interval); };
  }, [query]);

  useEffect(() => {
    if (status !== "active" || !token) return;
    let current = true;
    let objectUrl;
    prescriptionsApi.qrImage(query).then((blob) => {
      if (!current) return;
      objectUrl = URL.createObjectURL(blob);
      setImage({ token, objectUrl });
    }).catch((err) => { if (current) setError(err.message); });
    return () => { current = false; if (objectUrl) URL.revokeObjectURL(objectUrl); };
  }, [query, status, token]);

  async function changeVerification(revoke) {
    setBusy(true);
    setError("");
    try {
      if (revoke) await prescriptionsApi.revokeQR({ verification_id: token });
      else await prescriptionsApi.generateQR(params);
      setVerification(await prescriptionsApi.qrStatus(query));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-2 rounded-lg border border-slate-200 bg-white p-4" aria-label="Prescription verification QR">
      <p role="status" className="text-sm font-semibold">{labels[status] || (error ? "Verification unavailable" : "Checking verification…")}</p>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {status === "active" && !error && (image?.token === token ? (
        <img src={image.objectUrl} alt="Scannable prescription verification QR code" width={190} height={190} />
      ) : <p className="text-sm text-slate-500">Rendering QR…</p>)}
      {status === "active" && showLink && token && (
        <a href={`/rx/${encodeURIComponent(token)}`} className="block text-sm text-blue-700 underline" rel="noreferrer">Open verification link</a>
      )}
      {status === "active" && verification.expires_at && (
        <p className="text-sm text-slate-500">Expires {new Date(verification.expires_at).toLocaleString()}</p>
      )}
      {patientControls && ["active", "expired", "revoked", "not_issued"].includes(status) && (
        <button type="button" disabled={busy} onClick={() => changeVerification(status === "active")}
          className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-semibold disabled:opacity-50">
          {status === "active" ? "Revoke code" : "Issue verification code"}
        </button>
      )}
    </section>
  );
}
