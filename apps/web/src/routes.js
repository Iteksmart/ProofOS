// Each console section has its own address, so refresh, Back and shared links land where expected.
const VIEWS = new Set(("access accessmap admin agents ai alerts analytics audit autofix automations backups billing changes cmdb consulting continuum customers dash dashboards defence "
  + "devices dispatch enclaves integrations inventory itechsmart knowledge malerts mapprovals migrate monitor network onboarding patches playbooks posture power proof reports sales scripts "
  + "software storage telemetry tickets time topology vault vms vulnerabilities vybe").split(" "));

export function viewFromPath(path) {
  const clean = path.replace(/\/+$/, "");
  if (clean === "" || clean === "/app" || clean === "/index.html") return "dash";
  const view = clean.startsWith("/app/") ? clean.slice(5) : "";
  return VIEWS.has(view) ? view : "notfound";
}

export function pathForView(view, current) {
  if (view === "dash") return current === "/" ? "/" : "/app";
  return `/app/${view}`;
}
