const IST_TIMEZONE = "Asia/Kolkata";
const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

function parseDateValue(value) {
  if (!value) return null;
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : value;
  }
  if (typeof value === "string") {
    const trimmed = value.trim();
    const match = DATE_ONLY_RE.exec(trimmed);
    if (match) {
      // Anchor date-only strings to noon IST so they never shift across dates in any timezone.
      return new Date(`${match[1]}-${match[2]}-${match[3]}T12:00:00+05:30`);
    }
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function formatIndianDate(value, fallback = "N/A") {
  const date = parseDateValue(value);
  if (!date) return fallback;
  return date.toLocaleDateString("en-IN", {
    timeZone: IST_TIMEZONE,
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

export function formatIndianDateTime(value, fallback = "N/A") {
  const date = parseDateValue(value);
  if (!date) return fallback;
  return date.toLocaleString("en-IN", {
    timeZone: IST_TIMEZONE,
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  });
}

export function formatIndianShortDateTime(value, fallback = "Just now") {
  const date = parseDateValue(value);
  if (!date) return fallback;
  return date.toLocaleString("en-IN", {
    timeZone: IST_TIMEZONE,
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: true,
  });
}

export function formatRetryAfterLabel(seconds) {
  const total = Math.max(0, Math.ceil(Number(seconds) || 0));
  if (total <= 90) return `${total}s`;
  const hours = Math.floor(total / 3600);
  const mins = Math.ceil((total % 3600) / 60);
  const dur = hours > 0 ? `${hours}h ${mins}m` : `${mins}m`;
  const nextAt = formatIndianShortDateTime(new Date(Date.now() + total * 1000), "");
  return nextAt ? `${dur} (next available ${nextAt})` : dur;
}
