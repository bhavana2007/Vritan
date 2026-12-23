import { useState } from "react";
import { apiClient } from "../api/client";
import { useGovernmentSurveillance } from "../hooks/useGovernmentSurveillance";

export default function GovernmentOutbreaks() {
  const {
    surveillance,
    dimension,
    granularity,
    scenario,
    filters,
    setError,
    fetchSurveillance,
  } = useGovernmentSurveillance();

  const [selectedAlert, setSelectedAlert] = useState(null);
  const [alertNotes, setAlertNotes] = useState("");
  const [alertAssigneeId, setAlertAssigneeId] = useState("");
  const [alertBusy, setAlertBusy] = useState(false);

  const alerts = surveillance?.alerts || [];

  const handleOpenAlert = async (alertUid) => {
    setError("");
    try {
      const detail = await apiClient.get(
        `/api/v1/government/surveillance/alerts/${encodeURIComponent(alertUid)}`
      );
      setSelectedAlert(detail);
      setAlertAssigneeId("");
      setAlertNotes("");
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to load alert investigation history."
      );
    }
  };

  const handleAlertAction = async (alertUid, action) => {
    setAlertBusy(true);
    setError("");
    try {
      const defaultNotes = {
        start_investigation: "Epidemiological investigation initiated by public health desk.",
        investigation_update: "Field team case validation in progress.",
        response_action: "Containment and facility advisory action dispatched.",
        resource_request: "Requested diagnostic kits and isolation supply allocation.",
        verify_human: "Aggregate surveillance cluster reviewed and verified by authorized officer.",
        declare_outbreak:
          "Formal public health outbreak declaration issued after human verification.",
        resolve: "Cluster response objectives met; situation stabilized.",
        close: "Investigation closed and archived.",
      };
      const payload = {
        action,
        notes: alertNotes.trim() || defaultNotes[action] || undefined,
      };
      if (action === "assign") {
        const uidNum = parseInt(alertAssigneeId, 10);
        if (!uidNum || uidNum <= 0) {
          throw new Error("Enter a valid numeric Officer User ID to assign this alert.");
        }
        payload.assigned_to_user_id = uidNum;
      }
      await apiClient.post(
        `/api/v1/government/surveillance/alerts/${encodeURIComponent(alertUid)}/manage`,
        payload
      );
      await handleOpenAlert(alertUid);
      await fetchSurveillance(dimension, granularity, scenario, filters);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Alert workflow action failed.");
    } finally {
      setAlertBusy(false);
    }
  };

  return (
    <div className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm md:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-bold text-slate-900">
            Outbreak Response Management &amp; Verification
          </h2>
          <p className="text-xs text-slate-500">
            Acknowledge threshold alerts, assign rapid response teams, log updates, verify clinically &amp; declare outbreaks only after human authorization.
          </p>
        </div>
      </div>

      {alerts.length === 0 ? (
        <p className="rounded-xl border border-dashed border-slate-200 py-10 text-center text-xs text-slate-500">
          No threshold alerts triggered for current dimension &amp; filters.
        </p>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {alerts.map((al) => (
            <div
              key={al.alert_uid}
              className={`space-y-2 rounded-xl border p-4 text-xs ${
                al.outbreak_declared
                  ? "border-rose-400 bg-rose-100 text-rose-950"
                  : al.status === "withdrawn_after_correction" || al.status === "closed"
                  ? "border-slate-200 bg-slate-50 text-slate-600"
                  : "border-amber-200 bg-amber-50 text-amber-950"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="font-bold">
                  [{al.severity?.toUpperCase()}] {al.title}
                </div>
                <span className="shrink-0 rounded border border-slate-300 bg-white px-2 py-0.5 font-mono text-[11px] uppercase">
                  {al.status}
                </span>
              </div>
              <p>{al.summary}</p>
              <div className="flex flex-wrap gap-2 text-[11px] text-slate-700">
                {al.assigned_to_name && (
                  <span>
                    Assignee: <strong>{al.assigned_to_name}</strong>
                  </span>
                )}
                <span>
                  Human Verified: <strong>{al.human_verified_at ? "Yes" : "Pending"}</strong>
                </span>
                <span>
                  Outbreak Declared: <strong>{al.outbreak_declared ? "YES" : "No"}</strong>
                </span>
              </div>
              {al.withdrawn_reason && (
                <p className="italic text-slate-600">Withdrawn: {al.withdrawn_reason}</p>
              )}
              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  onClick={() => handleOpenAlert(al.alert_uid)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1 font-bold hover:bg-slate-100"
                >
                  Manage Investigation &amp; Actions
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      {selectedAlert && (
        <div className="space-y-3 rounded-2xl border border-slate-300 bg-slate-50 p-4 text-xs">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-slate-900">
              Investigation Workspace: {selectedAlert.alert_uid} ({selectedAlert.district},{" "}
              {selectedAlert.state})
            </h3>
            <button
              type="button"
              onClick={() => setSelectedAlert(null)}
              className="font-bold text-slate-600 hover:text-slate-900"
            >
              Close
            </button>
          </div>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1 block font-semibold text-slate-700">
                Assign Government Officer (User ID)
              </label>
              <div className="flex gap-2">
                <input
                  type="number"
                  min="1"
                  value={alertAssigneeId}
                  onChange={(e) => setAlertAssigneeId(e.target.value)}
                  placeholder={
                    selectedAlert.assigned_to_name
                      ? `Current: ${selectedAlert.assigned_to_name}`
                      : "Approved officer user_id"
                  }
                  className="flex-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5"
                />
                <button
                  type="button"
                  disabled={alertBusy}
                  onClick={() => handleAlertAction(selectedAlert.alert_uid, "assign")}
                  className="rounded-lg bg-blue-700 px-3 py-1.5 font-bold text-white"
                >
                  Assign
                </button>
              </div>
            </div>
            <div>
              <label className="mb-1 block font-semibold text-slate-700">
                Investigation / Response Notes
              </label>
              <input
                type="text"
                value={alertNotes}
                onChange={(e) => setAlertNotes(e.target.value)}
                placeholder="Field findings, lab sample verification, containment summary..."
                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5"
              />
            </div>
          </div>
          <div className="flex flex-wrap gap-2 pt-1">
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "acknowledge")}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-bold"
            >
              Acknowledge
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "start_investigation")}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-bold"
            >
              Start Investigation
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "investigation_update")}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-bold"
            >
              Log Update
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "response_action")}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-bold"
            >
              Response Action
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "resource_request")}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-bold"
            >
              Resource Request
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "verify_human")}
              className="rounded-lg bg-emerald-700 px-3 py-1.5 font-bold text-white"
            >
              Human Verify
            </button>
            <button
              type="button"
              disabled={
                alertBusy || !selectedAlert.human_verified_at || selectedAlert.is_synthetic
              }
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "declare_outbreak")}
              className="rounded-lg bg-rose-700 px-3 py-1.5 font-bold text-white disabled:opacity-40"
              title={
                selectedAlert.is_synthetic
                  ? "Synthetic scenarios cannot be declared official outbreaks"
                  : selectedAlert.human_verified_at
                  ? "Declare formal outbreak"
                  : "Human verification required first"
              }
            >
              Declare Outbreak
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "resolve")}
              className="rounded-lg bg-slate-600 px-3 py-1.5 font-bold text-white"
            >
              Resolve
            </button>
            <button
              type="button"
              disabled={alertBusy}
              onClick={() => handleAlertAction(selectedAlert.alert_uid, "close")}
              className="rounded-lg bg-slate-800 px-3 py-1.5 font-bold text-white"
            >
              Close Alert
            </button>
          </div>
          {(selectedAlert.actions || []).length > 0 && (
            <div className="space-y-1 border-t border-slate-200 pt-2">
              <p className="font-bold text-slate-700">Audit Action Log:</p>
              {selectedAlert.actions.map((a) => (
                <div key={a.id} className="text-[11px] text-slate-600">
                  <span className="font-mono">
                    {a.created_at ? new Date(a.created_at).toLocaleString() : ""}
                  </span>{" "}
                  — <strong>{a.action_type}</strong> by {a.actor_name}
                  {a.notes ? `: ${a.notes}` : ""}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
