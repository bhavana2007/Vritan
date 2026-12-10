import { useCallback, useEffect, useState } from "react";
import { Building2, Stethoscope, Pill, FlaskConical, Search, MapPin } from "lucide-react";
import { locationsApi } from "../api/locations";
import LocationActions from "../components/LocationActions";

const TABS = [
  { id: "hospitals", label: "Hospitals & Branches", icon: Building2 },
  { id: "doctors", label: "Doctors & Clinics", icon: Stethoscope },
  { id: "pharmacies", label: "Pharmacies", icon: Pill },
  { id: "laboratories", label: "Laboratories", icon: FlaskConical },
];

export default function PatientLocationsDirectory() {
  const [activeTab, setActiveTab] = useState("hospitals");
  const [query, setQuery] = useState("");
  const [city, setCity] = useState("");
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const loadDirectory = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = { q: query, city };
      let res;
      if (activeTab === "hospitals") {
        res = await locationsApi.getHospitals(params);
      } else if (activeTab === "doctors") {
        res = await locationsApi.getDoctors(params);
      } else if (activeTab === "pharmacies") {
        res = await locationsApi.getPharmacies(params);
      } else {
        res = await locationsApi.getLaboratories(params);
      }
      const list = res?.data?.items || res?.items || [];
      setItems(Array.isArray(list) ? list : []);
    } catch (err) {
      setError(err?.message || "Failed to load healthcare location directory.");
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [activeTab, query, city]);

  useEffect(() => {
    loadDirectory();
  }, [loadDirectory]);

  return (
    <div className="max-w-6xl mx-auto pb-12 space-y-6 animate-fade-in">
      <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
              <MapPin className="w-6 h-6 text-blue-600" />
              Care Locations &amp; Directions
            </h1>
            <p className="text-sm text-slate-500 mt-1">
              Verified consultation locations for hospitals, doctors, pharmacies, and diagnostic laboratories. External navigation opens Google Maps without sharing patient health details.
            </p>
          </div>
        </div>

        <div className="mt-5 flex flex-wrap gap-2 border-b border-slate-200 pb-4">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-colors ${
                  active
                    ? "bg-blue-600 text-white shadow-sm"
                    : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                }`}
              >
                <Icon className="w-4 h-4" />
                {tab.label}
              </button>
            );
          })}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            loadDirectory();
          }}
          className="mt-4 grid grid-cols-1 md:grid-cols-3 gap-3"
        >
          <div className="relative md:col-span-2">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by hospital, doctor, specialty, clinic, pharmacy, or lab..."
              className="w-full pl-9 pr-4 py-2.5 border border-slate-300 rounded-xl text-sm focus:ring-2 focus:ring-blue-500 outline-none"
            />
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={city}
              onChange={(e) => setCity(e.target.value)}
              placeholder="Filter city (e.g. Hyderabad)"
              className="flex-1 px-3 py-2.5 border border-slate-300 rounded-xl text-sm focus:ring-2 focus:ring-blue-500 outline-none"
            />
            <button
              type="submit"
              className="px-4 py-2.5 bg-slate-900 text-white rounded-xl text-sm font-semibold hover:bg-slate-800"
            >
              Search
            </button>
          </div>
        </form>
      </div>

      {error && (
        <div className="p-4 rounded-xl border border-red-200 bg-red-50 text-red-700 text-sm">
          {error}
        </div>
      )}

      {loading ? (
        <div className="bg-white border border-slate-200 rounded-2xl p-10 text-center text-slate-500 text-sm">
          Loading verified healthcare locations...
        </div>
      ) : items.length === 0 ? (
        <div className="bg-white border border-slate-200 rounded-2xl p-10 text-center text-slate-500 text-sm">
          No matching locations found. Try clearing your city filter or search term.
        </div>
      ) : (
        <div className="space-y-4">
          {activeTab === "hospitals" &&
            items.map((org) => (
              <div key={org.id} className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-bold text-slate-900">{org.name}</h2>
                    <p className="text-xs text-slate-500">
                      {org.organization_type} · {org.city}, {org.state} · VRITAN ID: {org.vritan_id}
                    </p>
                  </div>
                  <span className="px-2.5 py-1 rounded-full bg-blue-50 text-blue-700 text-xs font-semibold">
                    {(org.branches || []).length} {(org.branches || []).length === 1 ? "Branch" : "Branches"}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {(org.branches || []).map((branch) => (
                    <div key={branch.id} className="space-y-2">
                      {Array.isArray(branch.departments) && branch.departments.length > 0 && (
                        <p className="text-xs text-slate-500">
                          Departments: <span className="font-medium text-slate-700">{branch.departments.join(", ")}</span>
                        </p>
                      )}
                      <LocationActions
                        location={branch.location}
                        title={`${org.name} — ${branch.name}`}
                        showOriginControls
                      />
                    </div>
                  ))}
                </div>
              </div>
            ))}

          {activeTab === "doctors" &&
            items.map((doc) => (
              <div key={doc.user_id} className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-bold text-slate-900">{doc.full_name}</h2>
                    <p className="text-sm text-slate-600">
                      {doc.specialization} · {doc.qualification} · {doc.practice_type || "Specialist"}
                    </p>
                  </div>
                  <span className="px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold border border-emerald-200">
                    Consultation Fee: ₹{doc.consultation_fee || 500}
                  </span>
                </div>
                {(doc.practice_locations || []).length === 0 ? (
                  <p className="text-xs text-slate-500 italic">No verified consultation location registered yet.</p>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                    {(doc.practice_locations || []).map((pl, idx) => (
                      <div key={`${doc.user_id}-loc-${idx}`} className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold text-slate-700">
                            {pl.type === "Independent Clinic" ? "Independent Clinic" : `${pl.organization_name}`}
                          </span>
                          {pl.department_name && (
                            <span className="text-slate-500">{pl.department_name}</span>
                          )}
                        </div>
                        <LocationActions
                          location={pl.location}
                          title={pl.branch_name || pl.organization_name}
                          showOriginControls
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}

          {(activeTab === "pharmacies" || activeTab === "laboratories") && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {items.map((item) => (
                <div key={item.id} className="bg-white border border-slate-200 rounded-2xl p-5 shadow-sm space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="text-base font-bold text-slate-900">{item.name}</h2>
                      <p className="text-xs text-slate-500 mt-0.5">
                        {item.store_type || item.lab_type || item.accreditation || "Healthcare Facility"}
                        {item.operating_hours ? ` · Hours: ${item.operating_hours}` : ""}
                      </p>
                    </div>
                    {item.is_24x7 && (
                      <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[11px] font-bold">
                        24x7
                      </span>
                    )}
                  </div>
                  <LocationActions
                    location={item.location}
                    title={item.name}
                    showOriginControls
                  />
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
