import { useState } from "react";
import { MapPin, Navigation, ExternalLink, AlertTriangle, CheckCircle2, Compass } from "lucide-react";

function appendOriginToGoogleMapsUrl(baseUrl, manualOrigin, geoOrigin) {
  if (!baseUrl) return null;
  try {
    const url = new URL(baseUrl);
    if (geoOrigin && typeof geoOrigin.lat === "number" && typeof geoOrigin.lng === "number") {
      url.searchParams.set("origin", `${geoOrigin.lat.toFixed(6)},${geoOrigin.lng.toFixed(6)}`);
    } else if (manualOrigin && manualOrigin.trim()) {
      url.searchParams.set("origin", manualOrigin.trim());
    }
    return url.toString();
  } catch {
    return baseUrl;
  }
}

export default function LocationActions({
  location,
  title,
  compact = false,
  disabledNavigation = false,
  disabledReason = "",
  showOriginControls = false,
}) {
  const [manualOrigin, setManualOrigin] = useState("");
  const [geoOrigin, setGeoOrigin] = useState(null);
  const [geoStatus, setGeoStatus] = useState("");
  const [showOriginBox, setShowOriginBox] = useState(false);

  if (!location) return null;

  const isTelemedicine = location.location_verification_status === "TELEMEDICINE";
  const displayName = title || location.location_name || "Consultation Location";
  const branchLabel =
    location.branch_name && location.branch_name !== displayName ? location.branch_name : null;
  const fullAddress = location.full_address || location.address || "Address not provided";
  const viewUrl = location.view_url;
  const baseDirectionsUrl = location.directions_url || location.navigate_url;
  const finalDirectionsUrl = appendOriginToGoogleMapsUrl(baseDirectionsUrl, manualOrigin, geoOrigin);

  const handleRequestCurrentLocation = () => {
    if (typeof navigator === "undefined" || !navigator.geolocation) {
      setGeoStatus("Browser location is unavailable. You can enter a starting city or landmark manually.");
      return;
    }
    setGeoStatus("Requesting permission for one-time starting location...");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGeoOrigin({ lat: pos.coords.latitude, lng: pos.coords.longitude });
        setManualOrigin("");
        setGeoStatus("Starting coordinates attached for this map link only (not stored on server).");
      },
      (err) => {
        if (err.code === err.PERMISSION_DENIED) {
          setGeoStatus("Location permission denied. Enter a manual starting area below or open Google Maps directly.");
        } else {
          setGeoStatus("Unable to detect current location. Enter a starting area manually.");
        }
      },
      { enableHighAccuracy: false, timeout: 8000, maximumAge: 60000 }
    );
  };

  return (
    <div className={`rounded-xl border border-slate-200 bg-slate-50/80 ${compact ? "p-3" : "p-4"} space-y-2.5`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <MapPin className="w-4 h-4 text-blue-600 shrink-0" />
            <span className="font-bold text-slate-900 text-sm">{displayName}</span>
            {branchLabel && (
              <span className="text-xs font-semibold text-slate-600 bg-white px-2 py-0.5 rounded border border-slate-200">
                {branchLabel}
              </span>
            )}
            {location.department_name && (
              <span className="text-xs font-semibold text-indigo-700 bg-indigo-50 px-2 py-0.5 rounded border border-indigo-100">
                {location.department_name}
              </span>
            )}
          </div>
          <p className="text-xs text-slate-600 mt-1 leading-relaxed">{fullAddress}</p>
          {location.landmark && (
            <p className="text-xs text-slate-500 mt-0.5">
              <span className="font-semibold">Landmark:</span> {location.landmark}
            </p>
          )}
        </div>

        <div className="shrink-0">
          {isTelemedicine ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-bold bg-indigo-50 text-indigo-700 border border-indigo-200">
              Online Consultation
            </span>
          ) : location.location_verified ? (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
              <CheckCircle2 className="w-3 h-3" /> Verified Location
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-50 text-amber-800 border border-amber-200">
              <AlertTriangle className="w-3 h-3" /> Unverified Location
            </span>
          )}
        </div>
      </div>

      {!isTelemedicine && location.coordinate_warning && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
          <span>{location.coordinate_warning}</span>
        </div>
      )}

      {disabledNavigation && disabledReason && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] font-medium text-red-800">
          {disabledReason}
        </div>
      )}

      {!isTelemedicine && (viewUrl || finalDirectionsUrl) && (
        <div className="space-y-2 pt-1">
          <div className="flex flex-wrap items-center gap-2">
            {viewUrl && (
              <a
                href={viewUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-white border border-slate-300 text-slate-700 hover:bg-slate-100 transition-colors"
              >
                <ExternalLink className="w-3.5 h-3.5" /> View Location
              </a>
            )}
            {finalDirectionsUrl && !disabledNavigation && (
              <>
                <a
                  href={finalDirectionsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-blue-50 border border-blue-200 text-blue-700 hover:bg-blue-100 transition-colors"
                >
                  <Compass className="w-3.5 h-3.5" /> Get Directions
                </a>
                <a
                  href={finalDirectionsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-blue-600 text-white hover:bg-blue-700 transition-colors"
                >
                  <Navigation className="w-3.5 h-3.5" /> Navigate to Hospital
                </a>
              </>
            )}
            {showOriginControls && !disabledNavigation && (
              <button
                type="button"
                onClick={() => setShowOriginBox((prev) => !prev)}
                className="text-xs font-semibold text-slate-600 hover:text-slate-900 underline ml-auto"
              >
                {showOriginBox ? "Hide starting point" : "Set starting point"}
              </button>
            )}
          </div>

          {showOriginBox && !disabledNavigation && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <p className="text-[11px] text-slate-500">
                Optional starting point (used only in your Google Maps link; never stored or shared with medical records).
              </p>
              <div className="flex flex-wrap gap-2">
                <input
                  type="text"
                  value={manualOrigin}
                  onChange={(e) => {
                    setManualOrigin(e.target.value);
                    setGeoOrigin(null);
                  }}
                  placeholder="Enter starting city, landmark, or pincode"
                  className="flex-1 min-w-[180px] px-2.5 py-1.5 text-xs border border-slate-300 rounded-lg focus:outline-none focus:border-blue-500"
                />
                <button
                  type="button"
                  onClick={handleRequestCurrentLocation}
                  className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-100 hover:bg-slate-200 text-slate-700"
                >
                  Use My Location Once
                </button>
              </div>
              {geoStatus && <p className="text-[11px] text-slate-600">{geoStatus}</p>}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
