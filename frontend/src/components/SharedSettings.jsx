import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiClient } from "../api/client";
import AccountPasswordForm from "./AccountPasswordForm";
import StakeholderGoogleSecurity from "./StakeholderGoogleSecurity";

const preferencePath = "/api/v1/notification-preferences";
const profileSettingsPath = "/doctor/profile-settings";
const profileFields = [
  ["consultation_fee", "Consultation Fee (₹)", "0.01"],
  ["buffer_minutes", "Buffer Time Between Slots (Minutes)", "1"],
  ["max_appointments_per_day", "Max Appointments / Day", "1"],
  ["advance_booking_window_days", "Advance Booking Window (Days)", "1"],
  ["cancellation_notice_hours", "Cancellation Notice (Hours)", "1"],
];

function SharedSettings({ userRole }) {
  const [activeTab, setActiveTab] = useState("account");
  const [preferences, setPreferences] = useState(null);
  const [doctorSettings, setDoctorSettings] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const path = activeTab === "notifications" ? preferencePath : activeTab === "schedule" ? profileSettingsPath : null;
    if (!path) return;
    const controller = new AbortController();
    apiClient.get(path, { signal: controller.signal, redirectOnUnauthorized: false }).then(result => {
      if (controller.signal.aborted) return;
      if (activeTab === "notifications") {
        setPreferences({ channel_in_app: result.data.channel_in_app, channel_email: result.data.channel_email });
      } else {
        setDoctorSettings(result);
      }
    }).catch(error => {
      if (!controller.signal.aborted) {
        setFeedback({ error: true, text: error.message || "Could not load settings." });
      }
    });
    return () => controller.abort();
  }, [activeTab]);

  function selectTab(tab) {
    setFeedback(null);
    if (tab === "notifications") setPreferences(null);
    if (tab === "schedule") setDoctorSettings(null);
    setActiveTab(tab);
  }

  async function saveSettings(event) {
    event.preventDefault();
    setFeedback(null);
    setSaving(true);
    try {
      if (activeTab === "notifications") {
        const result = await apiClient.patch(preferencePath, preferences, { redirectOnUnauthorized: false });
        setPreferences({ channel_in_app: result.data.channel_in_app, channel_email: result.data.channel_email });
        setFeedback({ text: "Notification preferences saved." });
      } else {
        const values = Object.fromEntries(profileFields.map(([key]) => [key, Number(doctorSettings[key])]));
        await apiClient.patch(profileSettingsPath, values, { redirectOnUnauthorized: false });
        setFeedback({ text: "Consultation settings saved." });
      }
    } catch (error) {
      setFeedback({ error: true, text: error.message || "Could not save settings." });
    } finally {
      setSaving(false);
    }
  }

  const tabs = [
    ["account", "Account Settings"],
    ["notifications", "Notifications"],
    ["privacy", "Privacy & Security"],
    ...(userRole === "doctor" ? [["schedule", "Availability & Schedule"]] : []),
  ];

  return (
    <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
      <div className="flex flex-wrap border-b border-slate-200" aria-label="Settings sections">
        {tabs.map(([key, label]) => (
          <button key={key} type="button" aria-pressed={activeTab === key} disabled={saving}
            onClick={() => { if (activeTab !== key) selectTab(key); }}
            className={`border-b-2 px-4 py-4 text-sm font-medium sm:px-6 ${activeTab === key
              ? "border-blue-600 text-blue-600" : "border-transparent text-slate-500 hover:bg-slate-50"}`}>
            {label}
          </button>
        ))}
      </div>

      <div className="p-4 sm:p-8">
        {feedback && (
          <p role={feedback.error ? "alert" : "status"}
            className={`mb-6 rounded-xl border p-4 ${feedback.error
              ? "border-red-200 bg-red-50 text-red-700" : "border-green-200 bg-green-50 text-green-700"}`}>
            {feedback.text}
          </p>
        )}

        {activeTab === "account" && (
          <div className="max-w-xl space-y-8">
            <div>
              <h3 className="mb-6 text-lg font-semibold text-slate-900">Change Password</h3>
              <AccountPasswordForm />
            </div>
            <div className="border-t border-slate-200 pt-6">
              <h3 className="mb-2 text-lg font-semibold text-slate-900">Account &amp; Security</h3>
              <StakeholderGoogleSecurity />
            </div>
          </div>
        )}

        {activeTab === "notifications" && (
          <div className="max-w-2xl">
            <h3 className="mb-4 text-lg font-semibold text-slate-900">Notification Preferences</h3>
            <p className="mb-4 text-sm text-slate-600">Save your channel preferences. Delivery rules are managed separately.</p>
            <form onSubmit={saveSettings} className="space-y-4">
              <fieldset disabled={saving || !preferences} className="space-y-4 disabled:opacity-70">
                {[
                  ["channel_in_app", "In-App Notifications"],
                  ["channel_email", "Email Notifications"],
                ].map(([key, label]) => (
                  <label key={key} className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 p-4">
                    {label}
                    <input type="checkbox" checked={preferences?.[key] ?? false}
                      onChange={event => setPreferences({ ...preferences, [key]: event.target.checked })} />
                  </label>
                ))}
                <p className="text-sm text-slate-500">SMS notification preferences are unavailable.</p>
                <button className="rounded-xl bg-blue-600 px-5 py-2 font-medium text-white">Save Preferences</button>
              </fieldset>
            </form>
          </div>
        )}

        {activeTab === "privacy" && (
          <div className="max-w-2xl space-y-4">
            <h3 className="text-lg font-semibold text-slate-900">Privacy &amp; Data Control</h3>
            <p className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700">
              Profile visibility and analytics choices are unavailable.
            </p>
          </div>
        )}

        {activeTab === "schedule" && (
          <div className="max-w-2xl space-y-6">
            <Link to="/doctor/schedule" className="font-semibold text-blue-700 underline">Manage weekly schedules and date overrides</Link>
            <h3 className="text-lg font-semibold text-slate-900">Consultation Settings</h3>
            <form onSubmit={saveSettings}>
              <fieldset disabled={saving || !doctorSettings} className="grid gap-4 sm:grid-cols-2">
                {profileFields.map(([key, label, step]) => (
                  <label key={key} className="grid gap-2 text-sm font-medium text-slate-700">
                    {label}
                    <input type="number" min="0" step={step} required value={doctorSettings?.[key] ?? ""}
                      className="rounded-xl border border-slate-300 px-3 py-2"
                      onChange={event => setDoctorSettings({ ...doctorSettings, [key]: event.target.value })} />
                  </label>
                ))}
                <button className="w-fit rounded-xl bg-blue-600 px-5 py-2 font-medium text-white">Save Consultation Settings</button>
              </fieldset>
            </form>
          </div>
        )}
      </div>
    </div>
  );
}

export default SharedSettings;
