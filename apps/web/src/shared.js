export const SHELLS = [
  ["", "Default shell"],
  ["powershell", "PowerShell"],
  ["pwsh", "PowerShell 7"],
  ["bash", "bash"],
  ["python", "Python"],
];

export const LIVE_RUN_STATUSES = new Set(["pending", "running", "cancelling"]);

export const DEVICE_TYPES = [
  "workstation",
  "server",
  "access_point",
  "gateway",
  "switch",
  "node",
];

// FastAPI validation errors return `detail` as a list of {msg, loc, ...}
// objects rather than a string; rendering that directly as a React child
// crashes the app, so always reduce it to displayable text first.
export function errorText(detail, fallback = "") {
  if (!detail) return fallback;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return (
      detail
        .map((d) => {
          if (typeof d === "string") return d;
          const loc = Array.isArray(d?.loc) ? d.loc.filter((x) => x !== "body").join(".") : "";
          return d?.msg ? (loc ? `${loc}: ${d.msg}` : d.msg) : JSON.stringify(d);
        })
        .join("; ") || fallback
    );
  }
  return typeof detail === "object" ? detail.msg || JSON.stringify(detail) : String(detail);
}

export function formatApiError(status, path, data) {
  const detail = errorText(data?.detail || data?.error || data?.message);
  if (detail) return `${status}: ${detail}`;
  if (data?.raw) return `${status} ${path}: ${String(data.raw).slice(0, 200)}`;
  return `${status} ${path}`;
}

export function safeJsonParse(value, fallback = []) {
  if (!value) return fallback;
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return fallback;
  }
}

// Dates from the API may lack a timezone suffix (stored as UTC); treat those as UTC.
function toDate(value) {
  if (!value) return null;
  const text = String(value);
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  return Number.isNaN(d.getTime()) ? null : d;
}

/** "Dec 1, 2026, 7:01 PM" in the viewer's locale, or a dash. */
export function when(value, fallback = "—") {
  const d = toDate(value);
  return d ? d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : fallback;
}

/** "in 23 h", "5 min ago", "3 d ago" — for SLAs and last-seen times. */
export function relative(value, fallback = "—") {
  const d = toDate(value);
  if (!d) return fallback;
  const diff = d.getTime() - Date.now();
  const abs = Math.abs(diff);
  const [n, unit] = abs < 60000 ? [Math.round(abs / 1000), "s"] : abs < 3600000 ? [Math.round(abs / 60000), "min"]
    : abs < 86400000 ? [Math.round(abs / 3600000), "h"] : [Math.round(abs / 86400000), "d"];
  return diff >= 0 ? `in ${n} ${unit}` : `${n} ${unit} ago`;
}

/** What to show for a device: nothing it reports can be trusted until its agent has checked in. */
export function deviceStatus(device) {
  return device?.agent_version ? device.status : "awaiting agent";
}
