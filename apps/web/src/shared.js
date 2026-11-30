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
