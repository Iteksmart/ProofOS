import { patchOutcome } from "./patchStatus";
import usePaging from "./usePaging.jsx";
import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { deviceStatus, relative, toDate, when as fmtWhen } from "./shared";
import { HealthPill } from "@proofos/ui";
import CommandMenu from "./CommandMenu";
import ConfirmDialog from "./ConfirmDialog";
import PatchConfirmDialog from "./PatchConfirmDialog";
import { pathForView, viewFromPath } from "./routes";
import { MobileAlerts, MobileApprovals, MobileBar } from "./Mobile";
import { AlertEvidence } from "./AiControls";
import Passkeys, { answerWithPasskey, passkeyProblem, passkeysSupported } from "./Passkeys.jsx";
import { Icon } from "./icons";
import { DEVICE_TYPES, errorText, formatApiError, safeJsonParse } from "./shared";
import { page, part, preloadPages } from "./loadPage.jsx";
import { SetupGuide } from "./SetupGuide.jsx";
import { UpgradeDialog, UsageBanner } from "./Plans.jsx";
import { VybeDock } from "./VybeDock.jsx";

// Each screen is its own download, fetched when it is first opened (or in the background once the first screen is up).
const EscalationPanel = part(() => import("./Escalation.jsx"), "default");
const HomeDashboard = page(() => import("./HomeDashboard.jsx"), "default");
const HomeExtras = part(() => import("./HomeExtras.jsx"), "default");
const HomeSafety = part(() => import("./HomeSafety.jsx"), "default");
const OnCallPanel = part(() => import("./OnCall.jsx"), "default");
const IncidentsPanel = part(() => import("./Incidents.jsx"), "default");
const DeviceImpact = part(() => import("./DeviceImpact.jsx"), "default");
const LinkedDocs = part(() => import("./ClientDocs.jsx"), "LinkedDocs");
const DispatchPage = page(() => import("./ServiceDesk.jsx"), "DispatchPage");
const DeviceActivity = page(() => import("./Operations"), "DeviceActivity");
const InventoryDetail = part(() => import("./Operations"), "InventoryDetail");
const InventoryPage = page(() => import("./Operations"), "InventoryPage");
const IntegrationsPage = page(() => import("./Operations"), "IntegrationsPage");
const ReportsPage = page(() => import("./Operations"), "ReportsPage");
const ScriptHistory = part(() => import("./Operations"), "ScriptHistory");
const TelemetryChart = part(() => import("./Operations"), "TelemetryChart");
const InvestigationPanel = page(() => import("./InvestigationPanel"), "default");
const AccessPage = page(() => import("./Evidence"), "AccessPage");
const RecoveryPanel = part(() => import("./Evidence"), "RecoveryPanel");
const TelemetryPage = page(() => import("./Evidence"), "TelemetryPage");
const TopologyPage = page(() => import("./Evidence"), "TopologyPage");
const AgentInstall = part(() => import("./Rmm"), "AgentInstall");
const CommandConsole = part(() => import("./Rmm"), "CommandConsole");
const NetworkDiscovery = part(() => import("./Rmm"), "NetworkDiscovery");
const PatchCenter = page(() => import("./Rmm"), "PatchCenter");
const ThresholdsPanel = part(() => import("./Rmm"), "ThresholdsPanel");
const BillingPage = page(() => import("./Psa"), "BillingPage");
const CustomersPage = page(() => import("./Psa"), "CustomersPage");
const SloPanel = part(() => import("./Assurance"), "SloPanel");
const VulnerabilitiesPage = page(() => import("./Assurance"), "VulnerabilitiesPage");
const AgentsPage = page(() => import("./Agents"), "AgentsPage");
const ChangesPage = page(() => import("./Controls"), "ChangesPage");
const DashboardsPage = page(() => import("./Controls"), "DashboardsPage");
const Diagnostics = part(() => import("./Controls"), "Diagnostics");
const RemoteDesktop = part(() => import("./Controls"), "RemoteDesktop");
const MonitorsPanel = page(() => import("./Controls"), "MonitorsPanel");
const PosturePage = page(() => import("./Controls"), "PosturePage");
const RemoteTerminal = part(() => import("./Controls"), "RemoteTerminal");
const ProofPage = page(() => import("./ProofPage"), "ProofPage");
const AdminPage = page(() => import("./Service"), "AdminPage");
const TicketsPage = page(() => import("./Service"), "TicketsPage");
const SoftwarePage = page(() => import("./Software"), "SoftwarePage");
const ConnectorsPanel = part(() => import("./Connectors"), "ConnectorsPanel");
const SalesPage = page(() => import("./Sales"), "SalesPage");
const AccessMapPage = page(() => import("./AccessMap"), "AccessMapPage");
const NetworkDevicesPage = page(() => import("./NetworkDevices"), "NetworkDevicesPage");
const BackupsPage = page(() => import("./StorageBackups"), "BackupsPage");
const StoragePage = page(() => import("./StorageBackups"), "StoragePage");
const AutoFixPage = page(() => import("./AutoFix"), "AutoFixPage");
const VybePage = page(() => import("./Vybe"), "VybePage");
const ContinuumPage = page(() => import("./Continuum"), "ContinuumPage");
const PowerPage = page(() => import("./Power"), "PowerPage");
const DefencePage = page(() => import("./Defence"), "DefencePage");
const MigratePage = page(() => import("./Migrate"), "MigratePage");
const PlaybooksPage = page(() => import("./Playbooks"), "PlaybooksPage");
const Provisioning = part(() => import("./Provisioning.jsx"), "default");
const SingleSignOn = part(() => import("./SingleSignOn.jsx"), "default");
const MfaCard = part(() => import("./Mfa"), "MfaCard");
const MfaGate = page(() => import("./Mfa"), "MfaGate");
const RecordingRetention = part(() => import("./Mfa"), "RecordingRetention");

// Production nginx proxies /v1 to the API, so an empty build value keeps all
// browser traffic on the current origin. Local Vite dev keeps localhost:8000.
const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const DEVICE_ACTIONS = {
  install: { title: "Generate install command", pending: "Generating command…" },
  rotate: { title: "Rotate agent secret", pending: "Rotating secret…" },
  delete: { title: "Delete device", pending: "Deleting device…" },
};
const VIEW_FEATURES = { customers: "psa", billing: "psa", changes: "psa", time: "psa", consulting: "psa", access: "security", posture: "security", enclaves: "security", telemetry: "telemetry", dashboards: "telemetry", reports: "compliance", audit: "compliance" };

function PatchCount({ summary, unavailable }) {
  if (!summary) return <span className="text-slate-500">{unavailable ? "Unavailable" : "Checking…"}</span>;
  if (summary.pending === 0 && summary.deploying === 0 && summary.scan_state !== "assessed") {
    const label = { queued: "Scan queued", running: "Scanning", partial: "Partial scan" }[summary.scan_state];
    return <span className="text-slate-500">{label || "Not assessed"}</span>;
  }
  return <span className="alert-counts">
    <span className={summary.pending ? "warning" : undefined}>{summary.pending}</span>
    {summary.critical > 0 && <span className="critical">{summary.critical} critical</span>}
    {summary.deploying > 0 && <span>{summary.deploying} deploying</span>}
  </span>;
}

function token() {
  return localStorage.getItem("proofos_token") || "";
}

function tokenClaims(value) {
  try {
    const encoded = value.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = encoded + "=".repeat((4 - (encoded.length % 4)) % 4);
    return JSON.parse(atob(padded));
  } catch {
    return {};
  }
}

async function api(path, opts = {}) {
  const r = await fetch(API + path, {
    ...opts,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}`, ...(opts.headers || {}) },
  });
  const text = await r.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { raw: text };
  }
  if (r.status === 401) {
    localStorage.removeItem("proofos_token");
    localStorage.removeItem("proofos_org");
    localStorage.removeItem("proofos_orgname");
    if (!window.__proofos_unauthorized) {
      window.__proofos_unauthorized = true;
      window.location.reload();
    }
  }
  // Only something the user did (not a background load of a paid-only page) opens the upgrade window.
  if (r.status === 402 && (opts.method || "GET").toUpperCase() !== "GET") window.dispatchEvent(new CustomEvent("proofos:upgrade", { detail: { reason: typeof data.detail === "string" ? data.detail : "" } }));
  if (!r.ok) throw Object.assign(new Error(formatApiError(r.status, path, data)), { status: r.status });
  return data;
}

// Streamed answers: newline-delimited JSON events. `onStop` receives a function that aborts the request.
api.stream = async function stream(path, body, onEvent, onStop) {
  const ctrl = new AbortController();
  if (onStop) onStop(() => ctrl.abort());
  const r = await fetch(API + path, { method: "POST", body: JSON.stringify(body), signal: ctrl.signal,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token()}` } });
  if (!r.ok || !r.body) {
    let data = {}; try { data = await r.json(); } catch { /* not JSON */ }
    throw new Error(formatApiError(r.status, path, data));
  }
  const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (line) { try { onEvent(JSON.parse(line)); } catch { /* partial or bad line */ } }
    }
  }
  if (buf.trim()) { try { onEvent(JSON.parse(buf)); } catch { /* ignore */ } }
};

function Stat({ label, value, sub }) {
  return (
    <div className="card ops-metric">
      <p className="stat-label">{label}</p>
      <strong className="tabular-nums">{value}</strong>
      {sub && <span>{sub}</span>}
    </div>
  );
}

function LastSeen({ value, compact = false }) {
  const date = toDate(value);
  if (!date) return <span className="ops-muted">Never seen</span>;
  const absolute = fmtWhen(value);
  const age = relative(value);
  return <time dateTime={date.toISOString()} title={absolute}>{compact ? age : `${absolute} (${age})`}</time>;
}

function Table({ head, children, empty = "Nothing here yet. Add the first one above." }) {
  const [rows, pager] = usePaging(children);
  return (
    <div className="card overflow-x-auto">
      <table className="ops-table">
        <thead><tr>{head.map((h, i) => <th key={i}>{h}</th>)}</tr></thead>
        <tbody>{rows.length ? rows : <tr><td colSpan={head.length} className="table-empty">{empty}</td></tr>}</tbody>
      </table>
      {pager}
    </div>
  );
}

function Panel({ title, onClose, children }) {
  return (
    <section className="card ops-section legacy-panel" aria-label={typeof title === "string" ? title : undefined}>
      <div className="ops-toolbar">
        <h2 className="ops-section-title">{title}</h2>
        {onClose && <button onClick={onClose} className="ops-button">Close</button>}
      </div>
      {children}
    </section>
  );
}

function Field({ label, children }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}

const inputCls = "field-input";
const TRIGGER_LABELS = { "ticket.opened": "A ticket is opened", "ticket.closed": "A ticket is closed", "device.offline": "An endpoint goes offline" };
const CONDITION_HINTS = { "device.offline": '{"field":"device_type","op":"eq","value":"server"}' };
const actionsFor = (trigger) => Object.entries(ACTION_LABELS).filter(([v]) => v !== "raise_ticket_priority" || trigger === "ticket.opened");
const actionAfter = (trigger, action) => (actionsFor(trigger).some(([v]) => v === action) ? action : "notify");
const ACTION_LABELS = { notify: "Notify the team", alert: "Raise an alert", raise_ticket_priority: "Raise new ticket priority to High", remediate: "Run a fix (script)" };
const STARTER_SCRIPTS = [
  { name: "Linux disk usage", version: "1.0.0", body: "df -hP" },
  { name: "Linux memory usage", version: "1.0.0", body: "free -m" },
  { name: "Linux uptime and load", version: "1.0.0", body: "uptime" },
  { name: "Windows network configuration", version: "1.0.0", body: "ipconfig /all" },
  { name: "Windows disk capacity", version: "1.0.0", body: 'powershell.exe -NoProfile -Command "Get-PSDrive -PSProvider FileSystem | Select-Object Name, Used, Free"' },
];




function BrandMark({ size = 32 }) {
  return (
    <div className="brand-mark shrink-0" style={{ width: size, height: size }}>
      <svg aria-hidden="true" width={size * 0.56} height={size * 0.56} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12 3 5 6v6c0 4.4 3 7.6 7 9 4-1.4 7-4.6 7-9V6z M9 12l2 2 4-4" />
      </svg>
    </div>
  );
}

function Bars({ data, color = "bg-violet-500" }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <div className="space-y-2">
      {data.map((d) => (
        <div key={d.label} className="flex items-center gap-2 text-xs">
          <span className="w-24 text-slate-400 truncate">{d.label}</span>
          <div className="flex-1 bar-track">
            <div className={`bar-fill ${d.color || color}`} style={{ width: `${Math.round((d.value / max) * 100)}%` }} />
          </div>
          <span className="w-8 text-right text-slate-300 tabular-nums">{d.value}</span>
        </div>
      ))}
    </div>
  );
}

export default function App() {
  const [commandOpen, setCommandOpen] = useState(false);
  const [navCollapsed, setNavCollapsed] = useState(() => { try { return localStorage.getItem("proofos_nav_collapsed") === "1"; } catch { return false; } });
  const toggleNav = () => { const next = !navCollapsed; setNavCollapsed(next); try { localStorage.setItem("proofos_nav_collapsed", next ? "1" : "0"); } catch { /* private mode */ } };
  useEffect(() => {
    const shortcut = (event) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") { event.preventDefault(); setCommandOpen((open) => !open); } };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);
  const [homeVersion, setHomeVersion] = useState(0);
  // "?kind=home" preselects Home. It is remembered for this tab, because signing up with Google leaves the page and comes back.
  const [signupKind, setSignupKind] = useState(() => {
    const asked = new URLSearchParams(window.location.search).get("kind");
    if (asked === "home" || asked === "business") sessionStorage.setItem("proofos_signup_kind", asked);
    return sessionStorage.getItem("proofos_signup_kind") === "home" ? "home" : "business";
  });
  const [view, setView] = useState(() => {
    try { const m = new URLSearchParams(window.location.search).get("m"); return { alerts: "malerts", approvals: "mapprovals", vybe: "vybe" }[m] || viewFromPath(window.location.pathname); } catch { return "dash"; }
  });
  useEffect(() => {
    if (view === "notfound") return;
    const path = pathForView(view, window.location.pathname);
    if (path !== window.location.pathname) window.history.pushState(null, "", path + window.location.hash);
  }, [view]);
  useEffect(() => {
    const back = () => setView(viewFromPath(window.location.pathname));
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, []);
  const [authToken, setAuthToken] = useState(token());
  const [orgId, setOrgId] = useState(Number(localStorage.getItem("proofos_org") || 1));
  const [orgName, setOrgName] = useState(localStorage.getItem("proofos_orgname") || "ProofOS Demo");
  const [devices, setDevices] = useState([]);
  const [tickets, setTickets] = useState([]);
  const [proofs, setProofs] = useState([]);
  const [proofTotal, setProofTotal] = useState(null);
  const [ackingAlerts, setAckingAlerts] = useState(() => new Set());
  const [devicePatchAction, setDevicePatchAction] = useState(null);
  const [linkedTicketDraft, setLinkedTicketDraft] = useState(null);
  useEffect(() => { if (view !== "tickets") setLinkedTicketDraft(null); }, [view]);
  const [automations, setAutomations] = useState([]);
  const [monitor, setMonitor] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [scripts, setScripts] = useState([]);
  const [runs, setRuns] = useState([]);
  const [err, setErr] = useState("");
  const [notice, setNotice] = useState("");
  const [ssoResult, setSsoResult] = useState(null); // the outcome of an administrator's test sign-in
  const [unavailableWorkspaceData, setUnavailableWorkspaceData] = useState([]);
  const workspaceLoad = useRef({ sequence: 0, key: null, promise: null });
  const workspaceKey = `${orgId}/${authToken}`;
  const [workspaceReadyKey, setWorkspaceReadyKey] = useState(null);
  const [deviceLoad, setDeviceLoad] = useState(null);
  const [plan, setPlan] = useState(null);
  const [planError, setPlanError] = useState("");
  const [planAttempt, setPlanAttempt] = useState(0);
  useEffect(() => { setErr(""); setNotice(""); }, [view]);
  useEffect(() => {
    if (!authToken) return;
    let active = true;
    setPlan(null); setPlanError("");
    const refresh = () => api("/v1/plans/current", { signal: AbortSignal.timeout(12000) }).then((p) => { if (active) { setPlan(p); setPlanError(""); } }).catch((e) => { if (active) setPlanError(e.message); });
    refresh();
    const timer = setInterval(refresh, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [authToken, orgId, planAttempt]);
  const [loading, setLoading] = useState(false);
  const [authBusy, setAuthBusy] = useState(false);
  const [googleSignup, setGoogleSignup] = useState(null); // { token, email, name } after a new person signs in with Google
  const [setupCredentials, setSetupCredentials] = useState(null);
  const [search, setSearch] = useState("");
  const [fleetText, setFleetText] = useState("");
  const [fleetQuery, setFleetQuery] = useState(null);
  const [fleetBusy, setFleetBusy] = useState(false);
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [bulk, setBulk] = useState({ script_id: "", title: "", priority: "normal", package: "" });
  const [bulkResult, setBulkResult] = useState(null);
  const [verifyResult, setVerifyResult] = useState("");
  const [aiQuery, setAiQuery] = useState("Summarise offline devices");
  const [aiResult, setAiResult] = useState("");
  const [newScript, setNewScript] = useState({ name: "", body: "", version: "1.0.0" });
  const [newDevice, setNewDevice] = useState({ hostname: "", os: "", ip: "", device_type: "workstation", customer_id: "" });
  const [enrolled, setEnrolled] = useState(null);
  const [deviceAction, setDeviceAction] = useState(null);
  const installPanel = useRef(null);
  const [newAutomation, setNewAutomation] = useState({ name: "", trigger: "ticket.opened", action: "notify", condition: "", autonomy: "semi", remediation_script_id: "" });
  const [newCheck, setNewCheck] = useState({ device_id: "", kind: "port", target: "", threshold_ms: "" });
  const [login, setLogin] = useState({ email: "", password: "" });
  const [needCode, setNeedCode] = useState(false);
  const [mustEnrol, setMustEnrol] = useState(false);

  const [selDevice, setSelDevice] = useState(null);
  const [deviceMetrics, setDeviceMetrics] = useState([]);
  const [deviceInventory, setDeviceInventory] = useState(null);
  const [devicePatches, setDevicePatches] = useState([]);
  const [devicePanelTab, setDevicePanelTab] = useState("overview");
  useEffect(() => {
    if (view !== "devices" || !enrolled) return;
    const frame = requestAnimationFrame(() => installPanel.current?.scrollIntoView({ block: "center" }));
    return () => cancelAnimationFrame(frame);
  }, [view, enrolled]);
  useEffect(() => {
    setEnrolled(null);
    setDeviceAction(null);
  }, [authToken, orgId]);
  const [selTicket, setSelTicket] = useState(null);
  const [comments, setComments] = useState([]);
  const [commentText, setCommentText] = useState("");
  const [commentPublic, setCommentPublic] = useState(false);
  const [selScript, setSelScript] = useState(null);
  const [runOutput, setRunOutput] = useState("");
  const [editAuto, setEditAuto] = useState(null);
  const [approvals, setApprovals] = useState([]);
  const [users, setUsers] = useState([]);
  const [deviceTypeFilter, setDeviceTypeFilter] = useState("");
  const [deviceStatusFilter, setDeviceStatusFilter] = useState("all");
  const [cmdBody, setCmdBody] = useState("");
  const [newUser, setNewUser] = useState({ email: "", password: "", role: "engineer" });
  const [passwordForm, setPasswordForm] = useState({ current_password: "", new_password: "", confirm_password: "" });
  const [passwordNotice, setPasswordNotice] = useState("");
  const [forgotOpen, setForgotOpen] = useState(false);
  const [resetEmail, setResetEmail] = useState("");
  const [resetBusy, setResetBusy] = useState(false);
  const [resetNotice, setResetNotice] = useState("");
  const [resetError, setResetError] = useState("");
  const [resetToken, setResetToken] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("password_reset") || "");
  // The ProofOS operator (PROOFOS_PLATFORM_ADMINS) also sees Sales; the server decides, the menu follows.
  const [isOperator, setIsOperator] = useState(false);
  useEffect(() => { if (authToken) api("/v1/sales/access").then((r) => setIsOperator(!!r.operator)).catch(() => setIsOperator(false)); }, [authToken]);
  const [resetPassword, setResetPassword] = useState("");
  const [resetPasswordConfirm, setResetPasswordConfirm] = useState("");
  const [workspaceAdmin, setWorkspaceAdmin] = useState({ email: "", password: "" });
  const [proposeQuery, setProposeQuery] = useState("disk cleanup");
  const [audits, setAudits] = useState([]);
  const [auditKind, setAuditKind] = useState("full");
  const [auditResult, setAuditResult] = useState(null);
  const [steps, setSteps] = useState([]);
  const [clientProfile, setClientProfile] = useState(null);
  const [profileForm, setProfileForm] = useState({ contact_name: "", contact_email: "", phone: "", industry: "", status: "active", notes: "" });
  const [projects, setProjects] = useState([]);
  const [newProject, setNewProject] = useState({ name: "", description: "", status: "planning" });
  const [theme, setTheme] = useState(localStorage.getItem("proofos_theme") || (window.matchMedia?.("(prefers-color-scheme: light)").matches ? "light" : "dark"));
  const [cis, setCis] = useState([]);
  const [newCi, setNewCi] = useState({ name: "", ci_type: "server", status: "operational", description: "", attributes: "{}" });
  const [articles, setArticles] = useState([]);
  const [newArticle, setNewArticle] = useState({ title: "", body: "", category: "general", tags: "" });
  const [kbSearch, setKbSearch] = useState("");
  const [secrets, setSecrets] = useState([]);
  const [newSecret, setNewSecret] = useState({ name: "", value: "", category: "general", notes: "" });
  const [revealed, setRevealed] = useState(null);
  const [entries, setEntries] = useState([]);
  const [timeSummary, setTimeSummary] = useState(null);
  const [newEntry, setNewEntry] = useState({ minutes: "", notes: "", billable: true, ticket_id: "" });
  const [anomalies, setAnomalies] = useState([]);
  const [dashMode, setDashMode] = useState("operations");
  const [itsPanels, setItsPanels] = useState({});
  const [itsRefresh, setItsRefresh] = useState(0);
  const [vms, setVms] = useState([]);
  const [newVm, setNewVm] = useState({ name: "", host_id: "", hypervisor: "hyper-v", vcpu: "", memory_mb: "" });
  const [remoteSession, setRemoteSession] = useState(null);
  const [showAllNav, setShowAllNav] = useState(() => { try { return localStorage.getItem("proofos_nav_all") === "1"; } catch { return false; } });
  const [patches, setPatches] = useState([]);
  const [devicePatchReport, setDevicePatchReport] = useState(null);
  const devicePatchRequest = useRef(0);
  const [customers, setCustomers] = useState([]);
  const [customerLoad, setCustomerLoad] = useState(null);
  const customerRequest = useRef(0);
  const [newPatch, setNewPatch] = useState({ name: "", device_id: "", category: "security", severity: "moderate", available_version: "" });
  const [apmSummary, setApmSummary] = useState(null);
  const [pushTokens, setPushTokens] = useState([]);
  const [pushToken, setPushToken] = useState("");
  const [pushResult, setPushResult] = useState(null);
  const [enclaves, setEnclaves] = useState([]);
  const [enclavePolicies, setEnclavePolicies] = useState([]);
  const [newEnclave, setNewEnclave] = useState({ name: "Secure Workspace", device_id: "", policy_id: "" });
  const [enclaveKey, setEnclaveKey] = useState(null);
  const [dlpScan, setDlpScan] = useState({ text: "", result: null });
  const [newPolicy, setNewPolicy] = useState({ name: "", blocked_apps: "", network_allowlist: "" });
  const [killSwitch, setKillSwitch] = useState(null);
  const [waitingPatches, setWaitingPatches] = useState([]);

  const load = useCallback(({ background = false } = {}) => {
    if (!authToken) return;
    const active = workspaceLoad.current;
    if (background && active.promise && active.key === workspaceKey) return active.promise;
    const request = ++active.sequence;
    active.key = workspaceKey;
    setLoading(true);
    setDeviceLoad((current) => current?.key === workspaceKey && current.phase === "ready" ? current : { key: workspaceKey, phase: "loading" });
    const lists = [
      ["devices", "Devices", `/v1/devices?org_id=${orgId}`, setDevices],
      ["tickets", "Tickets", `/v1/tickets?org_id=${orgId}`, setTickets],
      ["proof", "Proof records", "/v1/proof", setProofs],
      ["automations", "Automations", `/v1/automations?org_id=${orgId}`, setAutomations],
      ["monitor", "Monitors", `/v1/monitor?org_id=${orgId}`, setMonitor],
      ["monitor", "Alerts", `/v1/monitor/alerts?org_id=${orgId}`, setAlerts],
      [null, "", `/v1/scripts?org_id=${orgId}`, setScripts],
      ["approvals", "Action approvals", `/v1/approvals?org_id=${orgId}`, setApprovals],
      [null, "", `/v1/auth/users?org_id=${orgId}`, setUsers],
      [null, "", `/v1/patches?org_id=${orgId}&status=pending`, setWaitingPatches],
      [null, "", `/v1/analytics/anomalies?org_id=${orgId}`, setAnomalies],
    ];
    // One quiet retry: a single dropped request should not put a warning on the page.
    const once = (path) => api(path, { signal: AbortSignal.timeout(15000) });
    const read = (path) => once(path).catch((e) => (e.status ? Promise.reject(e) : once(path)));
    const tasks = lists.map(async ([view, label, path, setList]) => {
      try {
        const rows = await read(path);
        if (!Array.isArray(rows)) throw new Error(`${label || "Workspace list"} response is invalid.`);
        if (request === active.sequence) {
          setList(rows);
          if (view === "devices") setDeviceLoad({ key: workspaceKey, phase: "ready" });
        }
        return null;
      } catch {
        if (request === active.sequence && view === "devices") setDeviceLoad({ key: workspaceKey, phase: "error" });
        return view ? { view, label } : null;
      }
    });
    active.promise = Promise.all([Promise.all(tasks), read("/v1/ops/kill-switch").catch(() => null), read("/v1/proof/count").catch(() => null)])
      .then(([issues, killSwitchResult, proofCountResult]) => {
        if (request !== active.sequence) return;
        if (killSwitchResult) setKillSwitch(killSwitchResult);
        setProofTotal(typeof proofCountResult?.total_records === "number" ? proofCountResult.total_records : null);
        setUnavailableWorkspaceData(issues.filter(Boolean));
        setWorkspaceReadyKey(workspaceKey);
        setLoading(false);
        active.promise = null;
      });
    return active.promise;
  }, [authToken, orgId, workspaceKey]);

  useEffect(() => {
    load();
    return () => { workspaceLoad.current.sequence += 1; workspaceLoad.current.promise = null; };
  }, [load]);

  // Audits are part of the compliance feature: ask only on plans that include it, and again after each load.
  const hasAudits = Boolean(plan?.features.compliance);
  useEffect(() => {
    if (!authToken || !hasAudits) { setAudits([]); return; }
    if (!loading) loadAudits();
  }, [authToken, orgId, hasAudits, loading]);
  useEffect(() => {
    if (!authToken) return;
    const timer = setInterval(() => load({ background: true }), 30000);
    return () => clearInterval(timer);
  }, [authToken, load]);

  const loadDevicePatchReport = useCallback(async () => {
    if (!authToken) return;
    const request = ++devicePatchRequest.current;
    try {
      const report = await api("/v1/patching/compliance");
      if (!Array.isArray(report.devices)) throw new Error("Patch report unavailable");
      if (request === devicePatchRequest.current) {
        const byDevice = new Map(report.devices.map((row) => [row.device_id, row]));
        setDevicePatchReport({ orgId, byDevice, unavailable: false });
      }
    } catch {
      if (request === devicePatchRequest.current) {
        setDevicePatchReport((current) => ({
          orgId, byDevice: current?.orgId === orgId ? current.byDevice : null, unavailable: true,
        }));
      }
    }
  }, [authToken, orgId]);

  useEffect(() => {
    if (!authToken || view !== "devices") return;
    loadDevicePatchReport();
    const timer = setInterval(loadDevicePatchReport, 15000);
    return () => {
      clearInterval(timer);
      devicePatchRequest.current += 1;
    };
  }, [authToken, view, loadDevicePatchReport]);

  useEffect(() => {
    if (!authToken || view !== "devices" || !selDevice?.id) return;
    let active = true;
    const id = selDevice.id;
    async function refresh() {
      try {
        const [dev, metrics, patches, inventory] = await Promise.all([
          api(`/v1/devices/${id}`), api(`/v1/devices/${id}/metrics`),
          api(`/v1/patches?org_id=${orgId}&device_id=${id}`), api(`/v1/devices/${id}/inventory`),
        ]);
        if (active) { setSelDevice(dev); setDeviceMetrics(metrics); setDevicePatches(patches); setDeviceInventory(inventory); }
      } catch (e) { if (active) setErr(e.message); }
    }
    const timer = setInterval(refresh, 15000);
    return () => { active = false; clearInterval(timer); };
  }, [authToken, orgId, view, selDevice?.id]);

  useEffect(() => {
    document.documentElement.classList.toggle("light", theme === "light");
    localStorage.setItem("proofos_theme", theme);
  }, [theme]);

  // Google SSO returns the token in the URL fragment so it is not sent in HTTP requests.
  useEffect(() => {
    const params = new URLSearchParams(window.location.hash.slice(1));
    const ssoToken = params.get("sso_token");
    const signup = params.get("google_signup");
    const ssoError = params.get("sso_error");
    const ssoTest = params.get("sso_test");
    if (ssoToken || signup || ssoError || ssoTest) window.history.replaceState({}, document.title, window.location.pathname + window.location.search);
    if (ssoToken) activateSession(ssoToken);
    if (signup) setGoogleSignup({ token: signup, email: params.get("email") || "", name: "" });
    if (ssoTest || (ssoError && authToken)) {
      setSsoResult(ssoTest ? { text: `The test worked. Your provider signed you in as ${ssoTest}. You can turn single sign-on on now.` } : { error: true, text: ssoError });
      setView("admin");
    } else if (ssoError) setErr(ssoError);
  }, []);

  // Live sync via WebSocket events.
  useEffect(() => {
    if (!authToken) return;
    let ws;
    let timer;
    try {
      const wsUrl = new URL("/v1/ws/events", API || window.location.origin);
      wsUrl.protocol = wsUrl.protocol === "https:" ? "wss:" : "ws:";
      wsUrl.searchParams.set("token", authToken);
      ws = new WebSocket(wsUrl);
      ws.onmessage = () => {
        clearTimeout(timer);
        timer = setTimeout(() => load({ background: true }), 300);
      };
    } catch {
      /* WS unavailable — polling still works via Refresh */
    }
    return () => {
      clearTimeout(timer);
      if (ws) ws.close();
    };
  }, [authToken, orgId, load]);

  async function activateSession(accessToken) {
    window.__proofos_unauthorized = false;
    setErr("");
    setNotice("");
    const claims = tokenClaims(accessToken);
    const sessionOrgId = Number(claims.org_id);
    localStorage.setItem("proofos_token", accessToken);
    if (Number.isInteger(sessionOrgId) && sessionOrgId > 0) {
      localStorage.setItem("proofos_org", String(sessionOrgId));
      setOrgId(sessionOrgId);
      try {
        const response = await fetch(`${API}/v1/auth/orgs/${sessionOrgId}`, {
          headers: { Authorization: `Bearer ${accessToken}` },
        });
        if (response.ok) {
          const org = await response.json();
          localStorage.setItem("proofos_orgname", org.name);
          setOrgName(org.name);
        }
      } catch {
        // Session remains usable when the optional org-name lookup is unavailable.
      }
    }
    setAuthToken(accessToken);
  }

  async function signInWithPasskey() {
    setErr("");
    setAuthBusy(true);
    const post = (path, body) => fetch(`${API}/v1/auth/passkeys/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    try {
      const options = await post("sign-in/start", {});
      const response = options.ok ? await post("sign-in", await answerWithPasskey(await options.json())) : options;
      const result = await response.json().catch(() => ({}));
      if (response.ok) await activateSession(result.access_token);
      else setErr(errorText(result.detail, "Sign-in failed. Please try again."));
    } catch (error) {
      setErr(error instanceof TypeError ? "Could not reach the ProofOS server. Check your connection, then try again." : passkeyProblem(error));
    } finally {
      setAuthBusy(false);
    }
  }

  async function startSso() {
    setErr("");
    if (!login.email.trim()) { setErr("Enter your work email first, then choose Continue with single sign-on."); return; }
    setAuthBusy(true);
    try {
      const response = await fetch(`${API}/v1/sso/saml/find`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: login.email }) });
      const result = await response.json().catch(() => ({}));
      if (response.ok && result.url) { window.location.assign(`${API}${result.url}`); return; }
      setErr(errorText(result.detail, "Single sign-on could not start. Please try again."));
    } catch {
      setErr("Could not reach the ProofOS server. Check your connection, then try again.");
    }
    setAuthBusy(false);
  }

  async function doLogin(event) {
    event?.preventDefault();
    setErr("");
    setAuthBusy(true);
    try {
      const response = await fetch(`${API}/v1/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(login),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.access_token) {
        if (result.detail === "mfa_required") { setNeedCode(true); return; }
        setErr(result.detail === "mfa_invalid" ? "That code is not right." : response.status === 401 ? "Email or password is incorrect." : errorText(result.detail, "Sign-in failed. Please try again."));
        return;
      }
      setNeedCode(false);
      setLogin((current) => ({ ...current, password: "", code: "" })); // or it would still be filled in after signing out
      await activateSession(result.access_token);
    } catch {
      setErr("Could not reach the ProofOS server. Check that the API is running, then try again.");
    } finally {
      setAuthBusy(false);
    }
  }

  async function requestPasswordReset(event) {
    event?.preventDefault();
    setResetError("");
    setResetNotice("");
    setResetBusy(true);
    try {
      const response = await fetch(`${API}/v1/auth/password/reset-request`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: resetEmail.trim() }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(errorText(result.detail, "Could not request a password reset."));
      setResetNotice(errorText(result.detail, "If an account matches that email, a password reset link will be sent."));
    } catch (e) {
      setResetError(e.message || "Could not reach the ProofOS server. Try again later.");
    } finally {
      setResetBusy(false);
    }
  }

  async function completePasswordReset(event) {
    event?.preventDefault();
    setResetError("");
    setResetNotice("");
    if (resetPassword.length < 12) {
      setResetError("Choose a new password with at least 12 characters.");
      return;
    }
    if (resetPassword !== resetPasswordConfirm) {
      setResetError("The passwords do not match.");
      return;
    }
    setResetBusy(true);
    try {
      const response = await fetch(`${API}/v1/auth/password/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: resetToken, new_password: resetPassword }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(errorText(result.detail, "This reset link is invalid or expired."));
      setResetNotice(errorText(result.detail, "Password updated. You can now sign in."));
      setLogin((current) => ({ ...current, password: "" }));
      setResetPassword("");
      setResetPasswordConfirm("");
      setResetToken("");
      window.history.replaceState({}, document.title, window.location.pathname + window.location.search);
    } catch (e) {
      setResetError(e.message || "Could not reset the password. Request a new link and try again.");
    } finally {
      setResetBusy(false);
    }
  }

  async function doBootstrap() {
    const workspaceName = orgName.trim();
    if (workspaceName.length < 2) {
      setErr("Enter a workspace name with at least 2 characters.");
      return;
    }
    if (!workspaceAdmin.email.trim() || workspaceAdmin.password.length < 12) {
      setErr("Enter an administrator email and a password with at least 12 characters.");
      return;
    }
    setErr("");
    setAuthBusy(true);
    try {
      const response = await fetch(`${API}/v1/auth/bootstrap`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: workspaceName, kind: signupKind, email: workspaceAdmin.email.trim(), password: workspaceAdmin.password }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.access_token) {
        setErr(errorText(result.detail, "Workspace setup failed. Please try another name or sign in."));
        return;
      }
      setOrgName(result.org.name);
      setLogin({ email: result.user.email, password: result.initial_password || "" });
      setSetupCredentials(result.initial_password ? { email: result.user.email, password: result.initial_password } : null);
      await activateSession(result.access_token);
    } catch {
      setErr("Could not reach the ProofOS server. Check that the API is running, then try again.");
    } finally {
      setAuthBusy(false);
      setWorkspaceAdmin((current) => ({ ...current, password: "" }));
    }
  }

  async function finishGoogleSignup(e) {
    e.preventDefault();
    if (!googleSignup || googleSignup.name.trim().length < 2) { setErr("Enter a workspace name (your company or team)."); return; }
    setErr(""); setAuthBusy(true);
    try {
      const response = await fetch(`${API}/v1/sso/google/signup`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ signup_token: googleSignup.token, workspace_name: googleSignup.name.trim(), kind: signupKind }) });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || !result.access_token) { setErr(errorText(result.detail, "Could not create the workspace. Try Continue with Google again.")); return; }
      setGoogleSignup(null);
      setOrgName(result.org.name);
      await activateSession(result.access_token);
    } catch {
      setErr("Could not reach the ProofOS server. Try again in a moment.");
    } finally { setAuthBusy(false); }
  }

  async function changePassword() {
    setErr("");
    setPasswordNotice("");
    if (passwordForm.new_password.length < 12) {
      setErr("Choose a new password with at least 12 characters.");
      return;
    }
    if (passwordForm.new_password !== passwordForm.confirm_password) {
      setErr("The new passwords do not match.");
      return;
    }
    try {
      const changed = await api("/v1/auth/password", {
        method: "POST",
        body: JSON.stringify({ current_password: passwordForm.current_password || null, new_password: passwordForm.new_password }),
      });
      localStorage.setItem("proofos_token", changed.access_token); // the old one stopped working everywhere
      setPasswordForm({ current_password: "", new_password: "", confirm_password: "" });
      setPasswordNotice("Password updated. Your other devices were signed out.");
    } catch (error) {
      setErr(error.message);
    }
  }

  async function verify(id) {
    setVerifyResult("");
    try {
      const j = await api(`/v1/proof/verify/${id}`);
      setVerifyResult(`${id}: verified=${j.verified} checks=${JSON.stringify(j.checks)}`);
    } catch (e) {
      setVerifyResult(e.message);
    }
  }

  async function downloadAudit(id, file = "report.pdf") {
    try {
      const r = await fetch(`${API}/v1/audits/${id}/${file}`, { headers: { Authorization: `Bearer ${token()}` } });
      if (!r.ok) throw new Error(String(r.status));
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `proofos-audit-${id}.${file.split(".").pop()}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setErr(e.message);
    }
  }

  async function askAi() {
    setAiResult({ thinking: true });
    try {
      const j = await api(`/v1/ai/ask`, { method: "POST", body: JSON.stringify({ org_id: orgId, query: aiQuery }) });
      setAiResult(j);
    } catch (e) {
      setAiResult({ error: e.message });
    }
  }

  async function openDevice(id) {
    setErr("");
    // Reopening the device already shown must not discard the tab the user picked meanwhile.
    const sameDevice = selDevice?.id === id;
    try {
      const [dev, m, p, inventory] = await Promise.all([
        api(`/v1/devices/${id}`),
        api(`/v1/devices/${id}/metrics`).catch(() => []),
        api(`/v1/patches?org_id=${orgId}&device_id=${id}`).catch(() => []),
        api(`/v1/devices/${id}/inventory`),
      ]);
      setSelDevice(dev);
      setDeviceMetrics(Array.isArray(m) ? m : []);
      setDeviceInventory(inventory);
      setDevicePatches(Array.isArray(p) ? p : []);
      if (!sameDevice) {
        setDevicePanelTab("overview");
        setRemoteSession(null);
      }
    } catch (e) {
      setErr(e.message);
    }
  }

  async function openTicket(id) {
    setErr("");
    try {
      const [t, c] = await Promise.all([
        api(`/v1/tickets/${id}`),
        api(`/v1/tickets/${id}/comments`),
      ]);
      setSelTicket(t);
      setComments(Array.isArray(c) ? c : []);
      setCommentText("");
    } catch (e) {
      setErr(e.message);
    }
  }

  async function addComment() {
    if (!selTicket || !commentText.trim()) return;
    try {
      await api(`/v1/tickets/${selTicket.id}/comments`, { method: "POST", body: JSON.stringify({ body: commentText, public: commentPublic }) });
      setCommentText("");
      setCommentPublic(false);
      openTicket(selTicket.id);
    } catch (e) {
      setErr(e.message);
    }
  }

  async function updateTicket(patch) {
    if (!selTicket) return;
    try {
      await api(`/v1/tickets/${selTicket.id}`, { method: "PATCH", body: JSON.stringify(patch) });
      openTicket(selTicket.id);
      load();
    } catch (e) {
      setErr(e.message);
    }
  }

  async function openScript(id) {
    setErr("");
    setRunOutput("");
    try {
      const [s, rs] = await Promise.all([
        api(`/v1/scripts/${id}`),
        api(`/v1/scripts/runs?org_id=${orgId}`).catch(() => []),
      ]);
      setSelScript(s);
      setRuns((Array.isArray(rs) ? rs : []).filter((r) => r.script_id === id));
    } catch (e) {
      setErr(e.message);
    }
  }

  async function viewRun(id) {
    try {
      const r = await api(`/v1/scripts/runs/${id}`);
      setRunOutput(r.output || "(no output)");
    } catch (e) {
      setErr(e.message);
    }
  }

  async function runAction(fn, message) {
    setErr("");
    setNotice("");
    try {
      const result = await fn();
      if (message) setNotice(typeof message === "function" ? message(result) : message);
      return result;
    } catch (e) {
      setErr(e.message);
      return null;
    }
  }

  async function acknowledgeAlert(id) {
    setAckingAlerts((current) => new Set(current).add(id));
    try {
      await runAction(async () => {
        const confirmed = await api(`/v1/monitor/alerts/${id}/ack`, { method: "POST", body: "{}" });
        setAlerts((current) => current.map((a) => a.id === id ? { ...a, ...confirmed } : a));
        load();
      }, `Alert #${id} acknowledged.`);
    } finally {
      setAckingAlerts((current) => {
        const next = new Set(current);
        next.delete(id);
        return next;
      });
    }
  }

  async function confirmDeviceAction() {
    const { kind, device } = deviceAction;
    if (kind === "delete") {
      await api(`/v1/devices/${device.id}`, { method: "DELETE" });
      setSelDevice(null);
      setEnrolled((current) => current?.id === device.id ? null : current);
      setSelectedIds((current) => new Set([...current].filter((id) => id !== device.id)));
      setDevices((current) => current.filter((row) => row.id !== device.id));
      await load();
      setNotice(`Deleted ${device.hostname}.`);
      return;
    }

    const result = await api(`/v1/devices/${device.id}/rotate-secret`, { method: "POST", body: "{}" });
    setView("devices");
    setEnrolled({ id: device.id, hostname: device.hostname, os: device.os, device_secret: result.device_secret });
  }

  async function queueRun(scriptId, deviceId) {
    await runAction(async () => {
      const j = await api(`/v1/scripts/${scriptId}/runs?device_id=${deviceId}`, { method: "POST", body: "{}" });
      openScript(scriptId);
      return j;
    }, (j) => `Queued script run #${j.id}.`);
  }

  async function runChecks() {
    await runAction(async () => {
      const j = await api(`/v1/monitor/run?org_id=${orgId}`, { method: "POST", body: "{}" });
      load();
      return j;
    }, (j) => `Ran checks: ${j.checked} device(s). See Monitor list.`);
  }

  async function loadAudits() {
    try { setAudits(await api(`/v1/audits?org_id=${orgId}`)); } catch { setAudits([]); }
  }
  async function loadOnboarding() {
    try { setSteps(await api(`/v1/onboarding?org_id=${orgId}`)); } catch { setSteps([]); }
  }
  async function loadConsulting() {
    try {
      const [p, pr] = await Promise.all([
        api(`/v1/consulting/profile?org_id=${orgId}`),
        api(`/v1/consulting/projects?org_id=${orgId}`),
      ]);
      setClientProfile(p);
      setProfileForm({ contact_name: p.contact_name || "", contact_email: p.contact_email || "", phone: p.phone || "", industry: p.industry || "", status: p.status || "active", notes: p.notes || "" });
      setProjects(Array.isArray(pr) ? pr : []);
    } catch { setClientProfile(null); setProjects([]); }
  }

  async function loadCmdb() { try { if (canWrite) await api("/v1/cmdb/sync", { method: "POST" }); setCis(await api(`/v1/cmdb?org_id=${orgId}`)); } catch (e) { setErr(e.message); } }
  async function loadKb() { try { setArticles(await api(`/v1/knowledge?org_id=${orgId}${kbSearch ? `&q=${encodeURIComponent(kbSearch)}` : ""}`)); } catch { setArticles([]); } }
  async function loadVault() { try { setSecrets(await api(`/v1/secrets?org_id=${orgId}`)); } catch { setSecrets([]); } }
  async function loadTime() {
    try {
      const [e, s] = await Promise.all([api(`/v1/time?org_id=${orgId}`), api(`/v1/time/summary?org_id=${orgId}`)]);
      setEntries(Array.isArray(e) ? e : []);
      setTimeSummary(s);
    } catch { setEntries([]); setTimeSummary(null); }
  }
  async function loadAnomalies() {
    try {
      const [a, apm] = await Promise.all([
        api(`/v1/analytics/anomalies?org_id=${orgId}`),
        api(`/v1/analytics/apm?org_id=${orgId}`),
      ]);
      setAnomalies(a);
      setApmSummary(apm);
    } catch { setAnomalies([]); setApmSummary(null); }
  }
  async function loadCustomers() {
    const request = ++customerRequest.current;
    setCustomerLoad({ key: workspaceKey, phase: "loading" });
    try {
      const rows = await api("/v1/customers", { signal: AbortSignal.timeout(12000) });
      if (!Array.isArray(rows)) throw new Error("Customer list is unavailable.");
      if (request === customerRequest.current) {
        setCustomers(rows);
        setCustomerLoad({ key: workspaceKey, phase: "ready" });
      }
    } catch {
      if (request === customerRequest.current) setCustomerLoad({ key: workspaceKey, phase: "error" });
    }
  }
  async function loadPatches() { try { setPatches(await api(`/v1/patches?org_id=${orgId}`)); } catch { setPatches([]); } }
  useEffect(() => {
    if (!authToken) { setMustEnrol(false); return; }
    api("/v1/auth/mfa").then((r) => setMustEnrol(Boolean(r.must_enrol))).catch(() => {});
  }, [authToken]);

  useEffect(() => {
    if (!authToken || view !== "patches") return;
    let active = true;
    const timer = setInterval(async () => {
      try {
        const current = await api(`/v1/patches?org_id=${orgId}`);
        if (active) setPatches(current);
      } catch { /* Keep the last inventory visible during a transient outage. */ }
    }, 15000);
    return () => { active = false; clearInterval(timer); };
  }, [authToken, orgId, view]);
  async function loadPush() { try { setPushTokens(await api(`/v1/push?org_id=${orgId}`)); } catch { setPushTokens([]); } }
  async function loadEnclaves() {
    try {
      const [e, p] = await Promise.all([api(`/v1/enclaves?org_id=${orgId}`), api(`/v1/enclaves/policies?org_id=${orgId}`)]);
      setEnclaves(e); setEnclavePolicies(p);
    } catch { setEnclaves([]); setEnclavePolicies([]); }
  }
  useEffect(() => {
    if (!authToken || view !== "itechsmart") return;
    let active = true;
    setItsPanels({});
    for (const panel of ["status", "tools", "chain"]) {
      api(`/v1/itechsmart/${panel}`)
        .then((data) => { if (active) setItsPanels((current) => ({ ...current, [panel]: data })); })
        .catch(() => { if (active) setItsPanels((current) => ({ ...current, [panel]: null })); });
    }
    return () => { active = false; };
  }, [authToken, orgId, view, itsRefresh]);
  async function loadVms() { try { setVms(await api(`/v1/vms?org_id=${orgId}`)); } catch { setVms([]); } }

  useEffect(() => {
    if (VIEW_FEATURES[view] && (!plan || !plan.features[VIEW_FEATURES[view]])) return;
    if (view === "audit") loadAudits();
    if (view === "onboarding" && plan?.features.psa) loadOnboarding();
    if (view === "consulting") loadConsulting();
    if (view === "cmdb") loadCmdb();
    if (view === "knowledge") loadKb();
    if (view === "vault") loadVault();
    if (view === "time") loadTime();
    if (view === "analytics") loadAnomalies();
    if (view === "vms") loadVms();
    if (view === "patches") loadPatches();
    if (plan?.features.psa && ["dash", "onboarding", "devices", "tickets", "patches", "customers"].includes(view)) loadCustomers();
    if (view === "admin") loadPush();
    if (view === "enclaves") loadEnclaves();
  }, [view, plan?.plan, orgId]);

  const firstScreenUp = Boolean(authToken) && deviceLoad?.phase === "ready";
  useEffect(() => { if (firstScreenUp) preloadPages(); }, [firstScreenUp]);

  if (!authToken && resetToken) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-6">
        <section className="bg-slate-900 border border-slate-800 p-7 rounded-2xl w-full max-w-md shadow-2xl shadow-black/30" aria-labelledby="reset-title">
          <div className="flex items-center gap-3 mb-6">
            <div className="w-10 h-10 rounded-xl gradient-bar flex items-center justify-center text-white font-black">P</div>
            <div><h1 id="reset-title" className="text-2xl font-bold">Choose a new password</h1><p className="text-xs text-slate-400 mt-1">Your reset link expires after 20 minutes.</p></div>
          </div>
          <form onSubmit={completePasswordReset} className="space-y-4">
            <Field label="New password"><PasswordInput type="password" autoComplete="new-password" minLength={12} className={inputCls} value={resetPassword} onChange={(e) => setResetPassword(e.target.value)} required /></Field>
            <Field label="Confirm new password"><PasswordInput type="password" autoComplete="new-password" minLength={12} className={inputCls} value={resetPasswordConfirm} onChange={(e) => setResetPasswordConfirm(e.target.value)} required /></Field>
            {resetError && <p role="alert" className="text-sm text-red-300 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">{resetError}</p>}
            <button type="submit" disabled={resetBusy} className="w-full bg-violet-600 hover:bg-violet-500 disabled:opacity-60 py-2.5 rounded-lg font-semibold">{resetBusy ? "Updating password…" : "Update password"}</button>
          </form>
          {resetNotice && <p role="status" className="text-sm text-emerald-300 mt-4">{resetNotice} <button type="button" className="underline underline-offset-4" onClick={() => { setResetNotice(""); window.history.replaceState({}, document.title, window.location.pathname + window.location.search); }}>Return to sign in</button></p>}
        </section>
      </div>
    );
  }

  if (authToken && mustEnrol) {
    return <MfaGate api={api} onDone={() => window.location.reload()} onLogout={() => { ["proofos_token", "proofos_org", "proofos_orgname"].forEach((key) => localStorage.removeItem(key)); window.location.reload(); }} />;
  }

  if (!authToken) {
    return (
      <div className="auth-shell min-h-screen text-slate-100 flex flex-col items-center justify-center p-6 pt-20">
      {googleSignup && <div className="signup-overlay" role="dialog" aria-modal="true" aria-labelledby="gs-title">
        <form className="signup-card" onSubmit={finishGoogleSignup}>
          <p className="ops-eyebrow">Welcome to ProofOS</p>
          <h2 id="gs-title">Create your workspace</h2>
          <p className="ops-muted">You signed in with Google as <strong>{googleSignup.email}</strong>. {signupKind === "home" ? "Name your household and you are in." : "Name your workspace (usually your company or team) and you are in. You can invite your team afterwards."}</p>
          <fieldset className="kind-choice"><legend>Who is it for?</legend>{[["business", "Business", "An IT company or internal IT team"], ["home", "Home", "Your household and family devices"]].map(([value, title, hint]) => <label key={value} className={signupKind === value ? "on" : ""}><input type="radio" name="workspace-kind" value={value} checked={signupKind === value} onChange={() => setSignupKind(value)} /><span><strong>{title}</strong><small>{hint}</small></span></label>)}</fieldset>
          <label className="field"><span>{signupKind === "home" ? "Household name" : "Workspace name"}</span><input className="field-input" autoFocus required minLength={2} maxLength={120} value={googleSignup.name} placeholder={signupKind === "home" ? "The Smith family" : "Acme IT"}
            onChange={(e) => setGoogleSignup({ ...googleSignup, name: e.target.value })} /></label>
          {err && <p role="alert" className="text-rose-300 text-sm">{err}</p>}
          <button className="ops-button primary" disabled={authBusy}>{authBusy ? "Creating workspace…" : "Create workspace"}</button>
          <button type="button" className="ops-link" onClick={() => { setGoogleSignup(null); setErr(""); }}>Cancel</button>
          <p className="ops-muted text-xs">By creating a workspace you agree to the <a href="/terms">Terms</a> and <a href="/privacy">Privacy policy</a>.</p>
        </form>
      </div>}
        <nav className="auth-sitenav" aria-label="Main">
          <a className="auth-sitenav-brand" href="/">ProofOS</a>
          <span className="auth-sitenav-links"><a href="/">Home</a><a href="/#features">Features</a><a href="/#pricing">Pricing</a><a href="/value.html">Value calculator</a></span>
        </nav>
        <div className="auth-card animate-fade-up p-7 sm:p-8 w-full max-w-md">
          <div className="flex items-center gap-3 mb-7">
            <BrandMark size={42} />
            <div><h1 className="text-2xl font-semibold tracking-tight">Proof<span className="gradient-text">OS</span></h1><p className="text-xs text-slate-500 mt-0.5">Operations with an audit trail</p></div>
          </div>
          <form onSubmit={doLogin}>
            <div className="space-y-3">
              <Field label="Email"><input type="email" autoComplete="username" className={inputCls} value={login.email} onChange={(e) => setLogin({ ...login, email: e.target.value })} required /></Field>
              <div>
                <div className="flex items-center justify-between mb-1"><label htmlFor="login-password" className="text-xs text-slate-400">Password</label><button type="button" onClick={() => { setResetEmail(login.email); setResetError(""); setResetNotice(""); setForgotOpen(true); }} className="text-xs text-violet-300 hover:text-violet-200 underline underline-offset-4">Forgot password?</button></div>
                <PasswordInput id="login-password" type="password" autoComplete="current-password" className={inputCls} value={login.password} onChange={(e) => setLogin({ ...login, password: e.target.value })} required />
              </div>
              {needCode && <Field label="Code from your authenticator app (or a recovery code)"><input autoFocus inputMode="text" autoComplete="one-time-code" className={inputCls} value={login.code || ""} onChange={(e) => setLogin({ ...login, code: e.target.value })} required /></Field>}
            </div>
            {err && <p role="alert" className="text-sm text-red-300 mt-4 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">{err}</p>}
            <button type="submit" disabled={authBusy} className="w-full mt-5 bg-violet-600 hover:bg-violet-500 disabled:opacity-60 py-2.5 rounded-lg font-semibold">{authBusy ? "Signing in…" : "Sign in"}</button>
          </form>
          {resetNotice && !forgotOpen && <p role="status" className="text-sm text-emerald-300 mt-4">{resetNotice}</p>}
          <div className="relative my-4 text-center"><span className="bg-slate-900 px-2 text-xs text-slate-500">or continue with</span><div className="absolute inset-x-0 top-1/2 -z-0 border-t border-slate-800" /></div>
          <a href={`${API}/v1/sso/google/login`} className="flex items-center justify-center gap-2.5 w-full py-2.5 rounded-lg font-semibold bg-slate-800 hover:bg-slate-700 text-sm border border-slate-700/70" aria-label="Continue with Google">
            <svg aria-hidden="true" viewBox="0 0 48 48" className="w-5 h-5"><path fill="#4285F4" d="M43.6 24.5c0-1.4-.1-2.8-.4-4.1H24v7.8h11a9.4 9.4 0 0 1-4.1 6.2v5.1h6.6c3.9-3.6 6.1-8.8 6.1-15Z"/><path fill="#34A853" d="M24 44c5.5 0 10.1-1.8 13.5-4.9l-6.6-5.1c-1.8 1.2-4 2-6.9 2-5.3 0-9.8-3.6-11.4-8.4H5.8v5.3A20 20 0 0 0 24 44Z"/><path fill="#FBBC05" d="M12.6 27.6a12 12 0 0 1 0-7.2v-5.3H5.8a20 20 0 0 0 0 17.8l6.8-5.3Z"/><path fill="#EA4335" d="M24 12c3 0 5.7 1 7.8 3.1l5.8-5.8C34.1 6 29.5 4 24 4A20 20 0 0 0 5.8 15.1l6.8 5.3C14.2 15.6 18.7 12 24 12Z"/></svg>
            Continue with Google
          </a>
          {passkeysSupported() && <button type="button" onClick={signInWithPasskey} disabled={authBusy} className="mt-2 flex items-center justify-center w-full py-2.5 rounded-lg font-semibold bg-slate-800 hover:bg-slate-700 disabled:opacity-60 text-sm border border-slate-700/70">Continue with a passkey</button>}
          <button type="button" onClick={startSso} disabled={authBusy} className="mt-2 flex items-center justify-center w-full py-2.5 rounded-lg font-semibold bg-slate-800 hover:bg-slate-700 disabled:opacity-60 text-sm border border-slate-700/70">Continue with single sign-on</button>
          <details className="mt-5 border-t border-slate-800 pt-4">
            <summary className="list-none cursor-pointer rounded-xl border border-slate-700 bg-slate-800/70 hover:bg-slate-800 px-4 py-3.5 flex items-center justify-between gap-3 transition-colors">
              <span><span className="block text-sm font-semibold text-slate-100">New to ProofOS?</span><span className="block text-xs text-slate-400 mt-1">{signupKind === "home" ? "Set up your household and your sign-in" : "Create a company workspace and administrator account"}</span></span>
              <span className="shrink-0 rounded-lg bg-violet-600 hover:bg-violet-500 px-3 py-2 text-xs font-semibold text-white">Create workspace</span>
            </summary>
            <div className="mt-3">
              <fieldset className="kind-choice"><legend>Who is it for?</legend>{[["business", "Business", "An IT company or internal IT team"], ["home", "Home", "Your household and family devices"]].map(([value, title, hint]) => <label key={value} className={signupKind === value ? "on" : ""}><input type="radio" name="workspace-kind" value={value} checked={signupKind === value} onChange={() => setSignupKind(value)} /><span><strong>{title}</strong><small>{hint}</small></span></label>)}</fieldset>
              <Field label={signupKind === "home" ? "Household name" : "Workspace name"}><input className={inputCls} value={orgName} onChange={(e) => setOrgName(e.target.value)} placeholder={signupKind === "home" ? "The Smith family" : "Your company name"} minLength={2} maxLength={255} /></Field>
              <Field label={signupKind === "home" ? "Your email" : "Administrator email"}><input type="email" autoComplete="email" className={inputCls} value={workspaceAdmin.email} onChange={(e) => setWorkspaceAdmin({ ...workspaceAdmin, email: e.target.value })} placeholder={signupKind === "home" ? "you@example.com" : "you@company.com"} required /></Field>
              <Field label={signupKind === "home" ? "Choose a password" : "Administrator password"}><PasswordInput type="password" autoComplete="new-password" minLength={12} className={inputCls} value={workspaceAdmin.password} onChange={(e) => setWorkspaceAdmin({ ...workspaceAdmin, password: e.target.value })} placeholder="At least 12 characters" required /></Field>
              <p className="text-xs text-slate-400 mt-2">{signupKind === "home" ? "Creates a private household space that only you can sign in to." : "Creates an isolated workspace with the administrator login you choose. Existing workspaces cannot be claimed through setup."}</p>
              <p className="text-xs text-slate-400 mt-2">By creating a workspace you agree to the <a className="underline underline-offset-4 text-violet-300" href="/terms.html" target="_blank" rel="noopener">Terms of service</a> and <a className="underline underline-offset-4 text-violet-300" href="/privacy.html" target="_blank" rel="noopener">Privacy policy</a>.</p>
              <button type="button" onClick={doBootstrap} disabled={authBusy} className="w-full mt-3 bg-violet-600 hover:bg-violet-500 disabled:opacity-60 py-2.5 rounded-lg font-semibold">{authBusy ? "Creating workspace…" : "Create workspace and sign in"}</button>
            </div>
          </details>
          {forgotOpen && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setForgotOpen(false); }}>
            <section role="dialog" aria-modal="true" aria-labelledby="forgot-title" className="w-full max-w-md rounded-2xl border border-slate-700 bg-slate-900 p-6 shadow-2xl">
              <div className="flex items-start justify-between gap-4"><div><h2 id="forgot-title" className="text-lg font-semibold text-slate-100">Reset your password</h2><p className="text-sm text-slate-400 mt-1">We’ll email a secure, short-lived reset link if the account exists.</p></div><button type="button" aria-label="Close" onClick={() => setForgotOpen(false)} className="text-slate-400 hover:text-white">✕</button></div>
              <form onSubmit={requestPasswordReset} className="mt-5">
                <Field label="Account email"><input type="email" autoComplete="email" className={inputCls} value={resetEmail} onChange={(e) => setResetEmail(e.target.value)} required /></Field>
                {resetError && <p role="alert" className="text-sm text-red-300 mt-3 bg-red-500/10 border border-red-500/20 rounded-lg px-3 py-2">{resetError}</p>}
                {resetNotice && <p role="status" className="text-sm text-emerald-300 mt-3">{resetNotice}</p>}
                <div className="flex gap-3 mt-5"><button type="button" onClick={() => setForgotOpen(false)} className="flex-1 btn-ghost rounded-lg py-2.5 font-medium">Back to sign in</button><button type="submit" disabled={resetBusy} className="flex-1 bg-violet-600 hover:bg-violet-500 disabled:opacity-60 rounded-lg py-2.5 font-semibold">{resetBusy ? "Sending…" : "Send reset link"}</button></div>
              </form>
            </section>
          </div>}
          {signupKind === "home"
            ? <p className="auth-value-link">ProofOS Home is free for up to 25 devices</p>
            : <p className="auth-value-link"><a href="/value.html">See what ProofOS is worth to your business →</a> · Free for up to 25 endpoints</p>}
        </div>
        <p className="auth-legal-links"><a href="/terms.html">Terms</a><a href="/privacy.html">Privacy</a><a href="/refunds.html">Refunds</a><a href="/dpa.html">DPA</a></p>
      </div>
    );
  }

  const offline = devices.filter((d) => ["offline", "stale"].includes(deviceStatus(d)));
  const openTickets = tickets.filter((t) => t.status === "open");
  const openAlertCount = alerts.filter((a) => !a.acked).length;
  const pendingApprovalCount = approvals.filter((a) => a.status === "pending").length;
  const alertsByDevice = {};
  alerts.filter((a) => !a.acked && a.device_id).forEach((a) => {
    const bucket = (alertsByDevice[a.device_id] ||= { critical: 0, warning: 0 });
    bucket[a.severity === "critical" ? "critical" : "warning"] += 1;
  });
  const patchReport = devicePatchReport?.orgId === orgId ? devicePatchReport : null;
  const workspaceReady = workspaceReadyKey === workspaceKey;
  const devicePhase = deviceLoad?.key === workspaceKey ? deviceLoad.phase : "loading";
  const failedLists = new Set(unavailableWorkspaceData.map((entry) => entry.label));
  const overviewCount = (value, ...sources) => !workspaceReady ? "…" : sources.some((source) => failedLists.has(source)) ? "—" : value;
  const customerPhase = customerLoad?.key === workspaceKey ? customerLoad.phase : "loading";
  const setupPhase = (workspaceReady && (failedLists.has("Devices") || failedLists.has("Tickets"))) || planError
    || (plan?.features.psa && customerPhase === "error") ? "error"
    : workspaceReady && plan && (!plan.features.psa || customerPhase === "ready") ? "ready" : "loading";
  const retrySetup = () => { load(); if (planError) setPlanAttempt((n) => n + 1); if (plan?.features.psa) loadCustomers(); };
  const staleWorkspaceLabels = unavailableWorkspaceData
    .filter((entry) => view === "dash" || entry.view === view).map((entry) => entry.label);
  const patchesByDevice = patchReport?.byDevice;
  const selectedPatchSummary = patchesByDevice?.get(selDevice?.id);
  const latestScanClear = selectedPatchSummary?.scan_state === "assessed"
    && selectedPatchSummary.pending === 0 && selectedPatchSummary.deploying === 0;
  const matchesStatus = (d) => deviceStatusFilter === "all" || (deviceStatusFilter === "online" ? deviceStatus(d) === "online" : deviceStatusFilter === "attention" ? deviceStatus(d) !== "online" : deviceStatusFilter === "patches" ? patchesByDevice?.get(d.id)?.pending > 0 : Boolean(alertsByDevice[d.id]));
  const filteredDevices = devices.filter((d) => (!fleetQuery || fleetQuery.ids.has(d.id)) && d.hostname.toLowerCase().includes(search.toLowerCase()) && (!deviceTypeFilter || d.device_type === deviceTypeFilter) && matchesStatus(d));

  const deviceHealth = [
    { label: "Online", value: devices.filter((d) => deviceStatus(d) === "online").length, color: "bg-emerald-500" },
    { label: "Offline", value: devices.filter((d) => deviceStatus(d) === "offline").length, color: "bg-red-500" },
    { label: "Stale", value: devices.filter((d) => deviceStatus(d) === "stale").length, color: "bg-amber-500" },
    { label: "Awaiting / other", value: devices.filter((d) => !["online", "offline", "stale"].includes(deviceStatus(d))).length, color: "bg-slate-500" },
  ];
  const ticketStatus = ["open", "in_progress", "pending", "resolved", "closed", "cancelled"].map((s) => ({ label: s.replace("_", " "), value: tickets.filter((t) => t.status === s).length }));
  const alertSev = [
    { label: "Critical", value: alerts.filter((a) => a.severity === "critical" && !a.acked).length, color: "bg-red-500" },
    { label: "Warning", value: alerts.filter((a) => a.severity === "warning" && !a.acked).length, color: "bg-amber-500" },
  ];
  const deviceTypes = ["workstation", "server", "access_point", "gateway", "switch", "node"].map((t) => ({ label: t.replace("_", " "), value: devices.filter((d) => d.device_type === t).length }));
  const auditScores = audits.slice(0, 8).reverse().map((a) => ({ label: `#${a.id} ${a.kind}`, value: Math.round(a.score) }));
  const recentActivity = proofs.slice(0, 8);

  const nav = [
    ["dash", "Overview"], ["analytics", "Analytics"], ["devices", "Devices"], ["agents", "Agents"], ["tickets", "Tickets"], ["dispatch", "Dispatch"],
    ["monitor", "Monitor"], ["alerts", "Alerts"], ["scripts", "Scripts"], ["automations", "Automations"],
    ["proof", "Proof"], ["ai", "AI Copilot"], ["admin", "Admin"],
    ["cmdb", "CMDB"], ["customers", "Customers"], ["billing", "Billing"], ["knowledge", "Knowledge"], ["vault", "Vault"], ["changes", "Changes"], ["time", "Time"],
    ["vms", "VMs"], ["patches", "Patches"], ["vulnerabilities", "Vulnerabilities"], ["posture", "Posture"], ["enclaves", "Workspaces"], ["itechsmart", "iTechSmart"],
    ["audit", "Audit"], ["onboarding", "Onboarding"], ["consulting", "Consulting"],
    ["inventory", "Inventory"], ["integrations", "Integrations"], ["reports", "Reports"],
    ["topology", "Topology"], ["telemetry", "Telemetry"], ["dashboards", "Dashboards"], ["software", "Apps"], ["access", "Access"],
    ["network", "Network devices"], ["storage", "Storage"], ["backups", "Backups"], ["autofix", "Nemotron auto-fix"], ["vybe", "Vybe assistant"], ["continuum", "Continuum"], ["power", "Power"], ["defence", "Threat defence"], ["migrate", "Import & M365 backup"], ["playbooks", "Playbooks"],
    ...(isOperator ? [["sales", "Sales"]] : []),
    ...(["admin", "manager", "auditor"].includes(tokenClaims(authToken).role) ? [["accessmap", "Access map"]] : []),
  ];
  const isHome = plan?.kind === "home";
  // A household sees a short, plain menu; the business tools are not offered to it.
  const HOME_NAV = { dash: "Home", devices: "Devices", alerts: "Alerts", patches: "Updates", backups: "Backups", defence: "Protection", vybe: "Ask for help", proof: "What happened", admin: "Settings" };
  if (isHome) for (let i = nav.length - 1; i >= 0; i--) { if (HOME_NAV[nav[i][0]]) nav[i] = [nav[i][0], HOME_NAV[nav[i][0]]]; else nav.splice(i, 1); }
  const navGroups = [
    { label: "Workspace", ids: ["dash", "vybe", "reports", "analytics"] },
    { label: "Operations", ids: ["devices", "agents", "network", "storage", "backups", "migrate", "continuum", "power", "inventory", "monitor", "alerts", "topology", "telemetry", "dashboards", "tickets", "dispatch", "playbooks", "scripts", "automations", "autofix", "vms", "patches", "software", "vulnerabilities"] },
    { label: "Governance", ids: ["proof", "posture", "defence", "audit", "access", "accessmap", "changes", "vault", "enclaves"] },
    { label: "Service delivery", ids: ["customers", "billing", "knowledge", "cmdb", "time", "onboarding", "consulting"] },
    { label: "Platform", ids: ["ai", "integrations", "admin", "itechsmart", "sales"] },
  ].map((group) => ({ ...group, items: group.ids.map((id) => nav.find(([key]) => key === id)).filter(Boolean) }));
  // The everyday tools; everything else is one click away under "All tools" (and always in search, Ctrl+K).
  const CORE_NAV = new Set(["dash", "devices", "agents", "monitor", "alerts", "tickets", "dispatch", "patches", "software", "scripts", "dashboards", "telemetry",
    "customers", "billing", "changes", "knowledge", "proof", "posture", "access", "integrations", "admin", "sales", "accessmap", "network", "storage", "backups", "autofix", "vybe", "continuum", "power", "defence", "migrate", "playbooks"]);
  const hiddenCount = nav.filter(([id]) => !CORE_NAV.has(id)).length;
  const sidebarGroups = navGroups.map((g) => ({ ...g, items: g.items.filter(([id]) => showAllNav || CORE_NAV.has(id) || id === view) }))
    .filter((g) => g.items.length);
  const emptyWorkspace = workspaceReady && !failedLists.has("Devices") && !failedLists.has("Tickets") && devices.length === 0 && tickets.length === 0;
  const claims = tokenClaims(authToken);
  const canWrite = ["admin", "manager"].includes(claims.role);
  const activeLabel = nav.find(([id]) => id === view)?.[1] || "Workspace";
  const activeGroup = navGroups.find((g) => g.ids.includes(view))?.label || "Workspace";
  const pageDescriptions = {
    devices: "A single place to inspect health, understand an endpoint, and act with confidence.",
    tickets: "Keep service work moving with ownership, endpoint context, and visible response targets.",
    dispatch: "Who is working on what, what nobody has picked up, and what is past due.",
    monitor: "Investigate availability and acknowledge the signals that need your attention.",
    alerts: "Acknowledge active alerts from monitors, thresholds, and offline endpoints.",
    scripts: "Build repeatable operations. Inspect execution results before you call the work complete.",
    automations: "Connect detection to action with clear controls over autonomy and approval.",
    proof: "Inspect the signed evidence behind your operations and verify the chain.",
    knowledge: "Keep the answers your team needs close to the work.",
    patches: "Understand the update backlog and follow each deployment through to its result.",
    ai: "Explore your workspace and propose the next action with operational context.",
    admin: "Manage access, review approvals, and control your workspace.",
    vault: "Store credentials once. Every reveal is recorded, and engineers need an approved request first.",
    time: "Log time against work; billable time flows into monthly invoices.",
    cmdb: "Record the systems and services you run, and how they relate.",
    vms: "Track virtual machines and the hosts they run on.",
    onboarding: "A repeatable checklist for bringing a new client on board.",
    consulting: "Client profiles and consulting projects in one place.",
    itechsmart: "Status of the connected iTechSmart services.",
    audit: "Check your workspace against built-in security, compliance and governance controls.",
    enclaves: "Isolated workspaces on endpoints, suspended automatically when an endpoint fails posture.",
    analytics: "Explore health patterns, activity, and emerging issues across your environment.",
  };

  return (
    <div className="min-h-screen app-bg text-slate-100">
      <a className="skip-link" href="#workspace-main">Skip to content</a>
      <MobileBar view={view} setView={setView} counts={{ alerts: alerts.filter((a) => !a.acked && a.severity === "critical").length, approvals: approvals.filter((a) => a.status === "pending").length }} />
      {view !== "vybe" && <VybeDock api={api} devices={devices} canWrite={canWrite} orgId={orgId} onOpenTicket={(id) => { setView("tickets"); openTicket(id); }}
        pageLabel={view === "devices" && selDevice ? selDevice.hostname : view === "tickets" && selTicket ? `ticket #${selTicket.id}` : activeLabel}
        context={{ page: view, device_id: view === "devices" && selDevice ? selDevice.id : null, ticket_id: view === "tickets" && selTicket ? selTicket.id : null }} />}
      {commandOpen && <CommandMenu pages={nav} api={api} onClose={() => setCommandOpen(false)} onSelect={(result) => { setCommandOpen(false); if (result.kind === "page") setView(result.id); else if (result.kind === "device") { setView("devices"); openDevice(result.id); } else if (result.kind === "customer") setView("customers"); else if (result.kind === "playbook") setView("playbooks"); else if (result.kind === "ticket") { setView("tickets"); openTicket(result.id); } else { setView("knowledge"); } }} />}
      {deviceAction && <ConfirmDialog
        title={DEVICE_ACTIONS[deviceAction.kind].title}
        description={deviceAction.kind === "delete"
          ? `Delete ${deviceAction.device.hostname} from this workspace? Its historical proof receipts will remain in the ledger.`
          : `Create a new enrollment secret for ${deviceAction.device.hostname}. Any agent using the old secret will stop connecting until you run the new install command.`}
        confirmLabel={DEVICE_ACTIONS[deviceAction.kind].title}
        pendingLabel={DEVICE_ACTIONS[deviceAction.kind].pending}
        danger={deviceAction.kind === "delete"}
        onConfirm={confirmDeviceAction}
        onClose={() => setDeviceAction(null)}
      />}
      {devicePatchAction && <PatchConfirmDialog
        action={devicePatchAction.kind}
        patches={[devicePatchAction.patch]}
        device={devicePatchAction.device}
        devices={devices}
        onConfirm={async () => {
          const { kind, patch: p, device } = devicePatchAction;
          if (kind === "approve") {
            await runAction(async () => {
              await api("/v1/patching/approvals", { method: "POST", body: JSON.stringify({ patch_ids: [p.id], decision: "approve" }) });
              await loadDevicePatchReport();
              const refreshed = await api(`/v1/patches?org_id=${orgId}&device_id=${device.id}`);
              setDevicePatches(Array.isArray(refreshed) ? refreshed : []);
            }, `Patch #${p.id} (${p.name}) approved.`);
          } else {
            await runAction(async () => {
              const deployment = await api(`/v1/patches/${p.id}/deploy`, { method: "POST", body: "{}" });
              await loadDevicePatchReport();
              const refreshed = await api(`/v1/patches?org_id=${orgId}&device_id=${device.id}`);
              setDevicePatches(Array.isArray(refreshed) ? refreshed : []);
              return deployment;
            }, (d) => `Patch deployment queued as run #${d.run_id}; it will be marked installed only after the agent reports success.`);
          }
        }}
        onClose={() => setDevicePatchAction(null)}
      />}
      <header className="workspace-header glass sticky top-0 z-20 h-[65px] px-4 md:px-6 flex items-center gap-4">
        <div className="workspace-brand flex items-center gap-2.5 lg:w-[216px] shrink-0">
          <BrandMark />
          <h1 className="text-[17px] font-semibold tracking-tight text-slate-100">Proof<span className="gradient-text">OS</span></h1>
        </div>
        <div className="workspace-context min-w-0 flex-1 flex items-center gap-3">
          <div className="min-w-0">
            <p className="text-sm font-semibold truncate text-slate-100">{orgName}</p>
            <p className="text-[11px] text-slate-500 truncate">{activeGroup} <span className="px-1">/</span> {activeLabel}</p>
          </div>
        </div>
        <button className="workspace-search" onClick={() => setCommandOpen(true)} aria-label="Search workspace"><Icon name="search" /><span>Search your workspace</span><kbd>Ctrl K</kbd></button>
        <div className="ml-auto flex items-center gap-1">
          <button onClick={() => setTheme(theme === "dark" ? "light" : "dark")} className="icon-btn" title="Toggle theme" aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}><Icon name={theme === "dark" ? "sun" : "moon"} /></button>
          <button onClick={() => { load(); if (view === "devices") loadDevicePatchReport(); }} className="icon-btn" title="Reload workspace data" aria-label="Refresh"><Icon name="refresh" /><span className="hidden md:inline">Refresh</span></button>
          <button onClick={() => { localStorage.removeItem("proofos_token"); localStorage.removeItem("proofos_org"); localStorage.removeItem("proofos_orgname"); setAuthToken(""); setSetupCredentials(null); setSelDevice(null); setSelTicket(null); setSelScript(null); setErr(""); setNotice(""); }} className="icon-btn danger" aria-label="Logout"><Icon name="logout" /><span className="hidden sm:inline">Logout</span></button>
        </div>
      </header>

      {setupCredentials && <section role="status" className="mx-4 md:mx-6 mt-4 rounded-xl border border-amber-400/30 bg-amber-400/10 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><h2 className="text-sm font-semibold text-amber-200">Save your one-time administrator login</h2><p className="text-xs text-slate-300 mt-1">This generated password is shown only now. Store it in your password manager.</p></div>
          <button onClick={() => setSetupCredentials(null)} className="text-xs text-slate-400 hover:text-white">Dismiss</button>
        </div>
        <div className="mt-3 grid gap-2 sm:grid-cols-2 text-sm">
          <div><span className="text-xs text-slate-500 block">Email</span><code>{setupCredentials.email}</code></div>
          <div><span className="text-xs text-slate-500 block">One-time password</span><code className="select-all break-all">{setupCredentials.password}</code></div>
        </div>
        <button onClick={() => navigator.clipboard?.writeText(`${setupCredentials.email}\n${setupCredentials.password}`)} className="mt-3 btn-ghost rounded-lg px-3 py-1.5 text-xs">Copy login details</button>
      </section>}
      {err && <div role="alert" className="mx-4 md:mx-6 mt-3 flex items-center justify-between gap-3 text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2"><span>{err}</span><button type="button" aria-label="Dismiss error" onClick={() => setErr("")} className="text-xs text-red-200 hover:text-white shrink-0">✕</button></div>}
      {notice && <div role="status" className="mx-4 md:mx-6 mt-3 flex items-center justify-between gap-3 text-sm text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-3 py-2"><span>{notice}</span><button type="button" aria-label="Dismiss notice" onClick={() => setNotice("")} className="text-xs text-emerald-200 hover:text-white shrink-0">✕</button></div>}
      {loading && !workspaceReady && <div role="status" className="load-bar"><span className="sr-only">Loading workspace…</span></div>}

      <div className="lg:flex lg:items-start">
        <aside aria-label="Main navigation" className={`sidebar${navCollapsed ? " collapsed" : ""} hidden lg:flex lg:sticky lg:top-[65px] lg:h-[calc(100vh-65px)] ${navCollapsed ? "lg:w-16" : "lg:w-60"} lg:shrink-0 lg:flex-col lg:overflow-y-auto px-3 py-5`}>
          <button type="button" className="nav-collapse" aria-expanded={!navCollapsed} aria-label={navCollapsed ? "Expand navigation" : "Collapse navigation"} title={navCollapsed ? "Expand navigation" : "Collapse navigation"} onClick={toggleNav}>{navCollapsed ? "»" : "« Collapse"}</button>
          <div className="sidebar-workspace"><span>{orgName.slice(0, 1).toUpperCase()}</span><div><strong>{orgName}</strong><small>{isHome ? "Household" : "Operations workspace"}</small></div></div>
          {sidebarGroups.map((group) => <section key={group.label} className="mb-5">
            <h2 className="nav-label px-3">{group.label}</h2>
            <div className="grid gap-0.5">{group.items.map(([id, label]) => <button key={id} aria-current={view === id ? "page" : undefined} onClick={() => setView(id)} title={navCollapsed ? label : undefined} aria-label={navCollapsed ? label : undefined} className={`nav-pill w-full px-3 py-2 text-left text-[13.5px] ${view === id ? "active" : ""}`}><Icon name={id} /><span className="nav-text">{label}</span></button>)}</div>
          </section>)}
          <button hidden={isHome} className="nav-more" aria-expanded={showAllNav} onClick={() => { const next = !showAllNav; setShowAllNav(next); try { localStorage.setItem("proofos_nav_all", next ? "1" : "0"); } catch { /* private mode */ } }}>
            {showAllNav ? "Show fewer tools" : `All tools (${hiddenCount} more)`}</button>
          <div className="sidebar-footer"><Icon name="proof" /><span>Accountable by design<small>ProofOS · Detect. Act. Prove.</small></span></div>
        </aside>
        <div className="min-w-0 flex-1">
          <nav aria-label="Mobile navigation" className="glass lg:hidden sticky top-[65px] z-10 px-4 py-2 mobile-page-nav">
            <select aria-label="Navigate workspace" value={view} onChange={(e) => setView(e.target.value)}>{navGroups.map((g) => <optgroup key={g.label} label={g.label}>{g.items.map(([id, label]) => <option key={id} value={id}>{label}</option>)}</optgroup>)}</select>
          </nav>
          <main id="workspace-main" className={`workspace-main p-4 md:p-6 grid gap-6 view-${view}`}>
        <UpgradeDialog api={api} canWrite={canWrite} />
        {staleWorkspaceLabels.length > 0 && <p role="status" className="ops-note">Could not refresh {staleWorkspaceLabels.join(", ")}. This view may show earlier data.</p>}
        {VIEW_FEATURES[view] && !plan ? <p role="status">{planError || "Checking workspace plan…"}</p> : VIEW_FEATURES[view] && !plan.features[VIEW_FEATURES[view]] ? <section className="card ops-section" aria-label="Plan required"><h1>{activeLabel}</h1><p className="ops-muted">{activeLabel} requires the {["telemetry"].includes(VIEW_FEATURES[view]) ? "Assured" : "Professional"} plan. This workspace is on {plan.name}.</p><button className="ops-button primary" onClick={() => setView("admin")}>Review plans in Admin</button>{plan.trial?.available && !["telemetry"].includes(VIEW_FEATURES[view]) && <button className="ops-button" onClick={async () => { if (!await askConfirm(`Start the free ${plan.trial.days}-day Professional trial? It can be used once, needs no card and ends by itself.`)) return; try { setPlan(await api("/v1/plans/trial", { method: "POST" })); } catch (e) { setErr(e.message); } }}>Try Professional free for {plan.trial.days} days</button>}{plan.trial?.available && <p className="ops-muted">After the trial your plan goes back to {plan.name}.</p>}</section> : <>
        {!["dash", "inventory", "integrations", "reports", "topology", "telemetry", "access", "customers", "billing", "vulnerabilities", "agents", "proof", "posture", "changes", "dashboards", "tickets", "admin", "software", "sales", "accessmap", "network", "storage", "backups", "autofix", "vybe", "malerts", "mapprovals", "continuum", "power", "defence", "migrate", "playbooks"].includes(view) && <div className="workspace-page-title"><div><p className="ops-eyebrow">{activeGroup}</p><h1>{activeLabel === "Devices" ? "Your endpoint workspace" : activeLabel}</h1><p>{pageDescriptions[view] || `Manage ${activeLabel.toLowerCase()} across your operations workspace.`}</p></div>{view === "devices" && <button className="ops-button" onClick={() => setView("inventory")}>Explore inventory <span aria-hidden="true">↗</span></button>}</div>}
        {view === "inventory" && <InventoryPage api={api} orgId={orgId} onOpenDevice={(id) => { setView("devices"); openDevice(id); }} />}
        {view === "sales" && isOperator && <SalesPage api={api} />}
        {view === "accessmap" && <AccessMapPage api={api} />}
        {view === "network" && <NetworkDevicesPage api={api} canWrite={canWrite} />}
        {view === "storage" && <StoragePage api={api} canWrite={canWrite} />}
        {view === "backups" && <BackupsPage api={api} canWrite={canWrite} devices={devices} />}
        {view === "playbooks" && <PlaybooksPage api={api} canWrite={canWrite || claims.role === "engineer"} canApprove={canWrite} />}
        {view === "migrate" && <MigratePage api={api} canWrite={canWrite} devices={devices} />}
        {view === "defence" && <DefencePage api={api} canWrite={canWrite} isAdmin={claims.role === "admin"} />}
        {view === "power" && <PowerPage api={api} canWrite={canWrite} devices={devices} />}
        {view === "continuum" && <ContinuumPage api={api} canWrite={canWrite} devices={devices} />}
        {view === "malerts" && <><IncidentsPanel api={api} canWork={canWrite} onChanged={load} /><MobileAlerts api={api} alerts={alerts} devices={devices} ackingAlerts={ackingAlerts} onAcknowledge={acknowledgeAlert} /></>}
        {view === "mapprovals" && <MobileApprovals api={api} approvals={approvals} canApprove={["admin", "manager"].includes(claims.role)} reload={load} />}
        {view === "vybe" && <VybePage api={api} orgId={orgId} devices={devices} canWrite={canWrite} onOpenTicket={(id) => { setView("tickets"); openTicket(id); }} />}
        {view === "autofix" && <AutoFixPage api={api} isAdmin={claims.role === "admin"} go={(v, id) => { setView(v); if (v === "tickets" && id) openTicket(id); }} />}
        {view === "integrations" && <><IntegrationsPage api={api} orgId={orgId} apiBase={API} />{plan?.features.integrations ? <ConnectorsPanel api={api} apiBase={API} canWrite={canWrite} /> : <p className="ops-note">Named service connectors require Professional. Inbound email, metrics, Grafana, Prometheus and OpenTelemetry connections above are included.</p>}</>}
        {view === "reports" && <ReportsPage api={api} orgId={orgId} apiBase={API} onNavigate={setView} />}
        {view === "topology" && <TopologyPage api={api} devices={devices} canWrite={canWrite} onOpenDevice={(id) => { setView("devices"); openDevice(id); }} />}
        {view === "dashboards" && <DashboardsPage api={api} canWrite={canWrite} />}
        {view === "software" && <SoftwarePage api={api} devices={devices} canWrite={canWrite} />}
        {view === "telemetry" && <><TelemetryPage api={api} onNavigate={setView} /><SloPanel api={api} canWrite={canWrite} /></>}
        {view === "agents" && <AgentsPage api={api} canWrite={canWrite} onOpenDevice={(id) => { setView("devices"); openDevice(id).then(() => setDevicePanelTab("operations")); }} onInstall={(device) => setDeviceAction({ kind: "install", device })} />}
        {view === "posture" && <PosturePage api={api} canWrite={canWrite} onOpenDevice={(id) => { setView("devices"); openDevice(id); }} />}
        {view === "vulnerabilities" && <VulnerabilitiesPage api={api} canWrite={canWrite} onOpenDevice={(id) => { setView("devices"); openDevice(id); }} />}
        {view === "customers" && <CustomersPage api={api} devices={devices} canWrite={canWrite} onOpenDevice={(id) => { setView("devices"); openDevice(id); }} onChanged={() => { load(); loadCustomers(); }} />}
        {view === "billing" && <BillingPage api={api} apiBase={API} canWrite={canWrite} />}
        {view === "access" && <AccessPage api={api} orgId={orgId} devices={devices} users={users} claims={claims} />}
        {(view === "dash" || view === "devices") && devicePhase === "ready" && <UsageBanner api={api} devices={devices} />}
        {view === "dash" && !isHome && canWrite && <SetupGuide key={orgId} api={api} orgId={orgId} features={plan?.features} devices={devices} customers={customers} tickets={tickets} users={users} onNavigate={setView} dataPhase={setupPhase} onRetry={retrySetup} />}
        {view === "dash" && isHome && <HomeDashboard api={api} canWrite={canWrite} apiBase={API} onChanged={() => setHomeVersion((n) => n + 1)} />}
        {view === "dash" && isHome && <HomeSafety key={`safety-${homeVersion}`} api={api} />}
        {view === "dash" && isHome && <HomeExtras key={homeVersion} api={api} apiBase={API} canWrite={canWrite} />}
        {view === "dash" && !isHome && (
          <>
            <section className="dashboard-intro"><div><p className="ops-eyebrow">Your operations, connected</p><h1>Clarity. Control.<br /><span>Proof of every action.</span></h1><p>A focused view of your environment and the work that moves it forward.</p><div className="dashboard-intro-actions"><button className="ops-button primary" onClick={() => setView("devices")}><Icon name="devices" />Manage endpoints</button><button className="ops-button" onClick={() => setView("reports")}>Explore reports <span aria-hidden="true">↗</span></button></div></div><div className="dashboard-focus" aria-busy={!workspaceReady}><div className="dashboard-focus-label"><span className="live-dot" />Workspace pulse<Icon name="monitor" /></div><div><strong>{overviewCount(openAlertCount + pendingApprovalCount + waitingPatches.length, "Alerts")}</strong><span>{workspaceReady ? `${openAlertCount} alert${openAlertCount === 1 ? "" : "s"}, ${pendingApprovalCount} approval${pendingApprovalCount === 1 ? "" : "s"} and ${waitingPatches.length} patch${waitingPatches.length === 1 ? "" : "es"} need your attention` : "items need your attention"}</span></div><div className="dashboard-focus-stats"><button onClick={() => setView("patches")}><span>{waitingPatches.length} patch{waitingPatches.length === 1 ? "" : "es"} waiting</span></button><button onClick={() => setView("alerts")}><span>Open alerts</span><strong>{overviewCount(openAlertCount, "Alerts")} <small>↗</small></strong></button><button onClick={() => setView("admin")}><span>Action approvals</span><strong>{overviewCount(pendingApprovalCount)} <small>↗</small></strong></button></div></div></section>
            <section className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4" aria-label="Workspace metrics" aria-busy={!workspaceReady}>
              <Stat label="Devices" value={overviewCount(devices.length, "Devices")} sub={workspaceReady && !failedLists.has("Devices") ? `${offline.length} offline` : undefined} />
              <Stat label="Open tickets" value={overviewCount(openTickets.length, "Tickets")} sub={workspaceReady && !failedLists.has("Tickets") ? `${tickets.length} total` : undefined} />
              <Stat label="Proof records" value={overviewCount(proofTotal ?? proofs.length, ...(proofTotal == null ? ["Proof records"] : []))} sub="hash-chained" />
              <Stat label="Alerts" value={overviewCount(openAlertCount, "Alerts")} sub="unacked" />
              <Stat label="Action approvals" value={overviewCount(pendingApprovalCount)} sub="human-gated" />
              <Stat label="Audit score" value={overviewCount(audits[0]?.score ?? "—")} sub={workspaceReady ? (audits[0] ? `#${audits[0].id} ${audits[0].kind}` : "run an audit") : undefined} />
            </section>

            <div><div className="segmented" role="group" aria-label="Dashboard view">
              <button onClick={() => setDashMode("operations")} aria-pressed={dashMode === "operations"}>Operations view</button>
              <button onClick={() => setDashMode("executive")} aria-pressed={dashMode === "executive"}>Executive view</button>
            </div></div>
            {emptyWorkspace && <section className="card p-5 md:p-6 flex flex-wrap items-center justify-between gap-5 border-violet-500/20">
              <div className="max-w-2xl">
                <p className="text-[10px] uppercase tracking-[0.16em] font-bold text-violet-300">Your workspace is ready</p>
                <p className="mt-2 text-lg font-semibold text-slate-100">Start with the work you need to manage</p>
                <p className="mt-2 text-sm text-slate-400">Register a device to begin monitoring, create a ticket for a service request, or run an audit to see the current governance baseline.</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button onClick={() => setView("devices")} className="ops-button primary">Add first device</button>
                <button onClick={() => setView("tickets")} className="btn-ghost px-4 py-2 rounded-lg text-sm">Create ticket</button>
                <button onClick={() => setView("audit")} className="btn-ghost px-4 py-2 rounded-lg text-sm">Run audit</button>
              </div>
            </section>}
            {dashMode === "executive" && workspaceReady && (
              <div className="card p-4">
                <h2 className="font-semibold mb-2">Executive summary</h2>
                <p className="text-sm text-slate-300">
                  {devices.length} managed devices · {tickets.length} tickets · {proofTotal ?? proofs.length} proof records · {users.length} users.
                  Latest audit: {audits[0] ? `${audits[0].kind} score ${audits[0].score}/100` : "not run yet"}.
                  {alerts.filter((a) => !a.acked).length} open alerts · {approvals.filter((a) => a.status === "pending").length} pending approvals.
                </p>
                <p className="text-xs text-slate-500 mt-1">Proof-verified activity: every action above is hash-chained and exportable for compliance.</p>
              </div>
            )}

            <section className="grid md:grid-cols-2 xl:grid-cols-4 gap-4">
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Device health</h2>
                {workspaceReady && !failedLists.has("Devices") ? <Bars data={deviceHealth} /> : <p className="ops-muted">{workspaceReady ? "Unavailable" : "Loading…"}</p>}
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Tickets by status</h2>
                {workspaceReady && !failedLists.has("Tickets") ? <Bars data={ticketStatus} /> : <p className="ops-muted">{workspaceReady ? "Ticket counts unavailable" : "Loading tickets…"}</p>}
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Open alerts</h2>
                {workspaceReady && !failedLists.has("Alerts") ? <Bars data={alertSev} /> : <p className="ops-muted">{workspaceReady ? "Alert counts unavailable" : "Loading alerts…"}</p>}
                <button className="text-xs text-sky-400 hover:underline mt-2" onClick={() => setView("monitor")}>View monitor →</button>
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Devices by type</h2>
                {workspaceReady && !failedLists.has("Devices") ? <Bars data={deviceTypes} /> : <p className="ops-muted">{workspaceReady ? "Device types unavailable" : "Loading device types…"}</p>}
              </div>
            </section>

            <section className="grid md:grid-cols-2 gap-4">
              <div className="card p-4">
                <h2 className="font-semibold mb-2">Live activity</h2>
                {recentActivity.length === 0 ? <p className="text-sm text-slate-500">No activity yet.</p> : (
                  <ul className="text-xs divide-y divide-slate-800">
                    {recentActivity.map((p) => (
                      <li key={p.id} className="py-1 flex justify-between gap-2">
                        <span className="truncate">{({ "device.inventory.updated": "Endpoint inventory collected", "device.created": "Endpoint registered", "ticket.created": "Service ticket opened", "user.created": "Team member added", "org.created": "Workspace created", "command.queued": "Remote command queued", "script.completed": "Execution result received", "integration.webhook.received": "Integration delivery accepted" })[p.what] || p.what.replaceAll(".", " ").replace(/^./, (c) => c.toUpperCase())}</span>
                        <button onClick={() => verify(p.id)} className="text-violet-400 hover:underline whitespace-nowrap">verify</button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Quick actions</h2>
                <div className="grid grid-cols-2 gap-2">
                  <button className="bg-slate-800 border border-slate-700 rounded-lg py-2 text-sm hover:bg-slate-700" onClick={() => setView("audit")}>Run audit</button>
                  <button className="bg-slate-800 border border-slate-700 rounded-lg py-2 text-sm hover:bg-slate-700" onClick={() => setView("ai")}>AI copilot</button>
                  <button className="bg-slate-800 border border-slate-700 rounded-lg py-2 text-sm hover:bg-slate-700" onClick={() => setView("devices")}>Add device</button>
                  <button className="bg-slate-800 border border-slate-700 rounded-lg py-2 text-sm hover:bg-slate-700" onClick={() => setView("admin")}>Approvals</button>
                </div>
                {offline.length > 0 && (
                  <div className="mt-3">
                    <h3 className="text-xs text-slate-400 mb-1">Offline devices</h3>
                    <ul className="text-sm">{offline.map((d) => <li key={d.id} className="py-1 flex items-center gap-2"><span aria-hidden="true" className="w-1.5 h-1.5 rounded-full bg-red-500" />{d.hostname} · {d.status}</li>)}</ul>
                  </div>
                )}
                {verifyResult && <p className="text-xs text-violet-300 mt-2 break-all">{verifyResult}</p>}
              </div>
            </section>
          </>
        )}

        {view === "analytics" && (
          <section className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Device health</h2>
              <Bars data={deviceHealth} />
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Tickets by status</h2>
              <Bars data={ticketStatus} />
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Devices by type</h2>
              <Bars data={deviceTypes} />
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Audit scores (recent)</h2>
              {auditScores.length === 0 ? <p className="text-sm text-slate-500">No audits yet — run one in Audit.</p> : <Bars data={auditScores} />}
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Open alerts</h2>
              <Bars data={alertSev} />
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Inventory totals</h2>
              <div className="grid grid-cols-2 gap-3 text-center">
                <div className="bg-slate-950 border border-slate-800 rounded-lg p-3"><div className="text-2xl font-bold">{devices.length}</div><div className="text-xs text-slate-500">devices</div></div>
                <div className="bg-slate-950 border border-slate-800 rounded-lg p-3"><div className="text-2xl font-bold">{tickets.length}</div><div className="text-xs text-slate-500">tickets</div></div>
                <div className="bg-slate-950 border border-slate-800 rounded-lg p-3"><div className="text-2xl font-bold">{scripts.length}</div><div className="text-xs text-slate-500">scripts</div></div>
                <div className="bg-slate-950 border border-slate-800 rounded-lg p-3"><div className="text-2xl font-bold">{automations.length}</div><div className="text-xs text-slate-500">automations</div></div>
              </div>
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">Metric anomalies (AIOps)</h2>
              {anomalies.length === 0 ? <p className="text-sm text-slate-500">No anomalies detected in recent telemetry.</p> : (
                <ul className="text-xs divide-y divide-slate-800">
                  {anomalies.map((a, i) => (
                    <li key={i} className="py-1 flex justify-between gap-2">
                      <span>{a.hostname} · {a.metric} = {a.value} (z {a.robust_z})</span>
                      <HealthPill status={a.severity} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">APM (request tracing)</h2>
              {apmSummary?.spans > 0 ? (
                <div className="text-xs text-slate-300 space-y-1">
                  <div>{apmSummary.spans} spans · avg {apmSummary.avg_ms}ms · p95 {apmSummary.p95_ms}ms · max {apmSummary.max_ms}ms</div>
                  {apmSummary.slowest_paths?.slice(0, 5).map((p) => <div key={p.path} className="text-slate-500">{p.path} · {p.avg_ms}ms · ×{p.count}</div>)}
                </div>
              ) : <p className="text-sm text-slate-500">{apmSummary?.enabled_note || "No spans."}</p>}
            </div>
          </section>
        )}

        {view === "devices" && (
          <>
            <form className="fleet-query" onSubmit={async (e) => {
              e.preventDefault();
              if (fleetText.trim().length < 2) { setFleetQuery(null); return; }
              setFleetBusy(true);
              try {
                const r = await api(`/v1/fleet/query?q=${encodeURIComponent(fleetText.trim())}`);
                setFleetQuery({ ids: new Set(r.device_ids), understood: r.understood, ignored: r.ignored, count: r.device_ids.length });
                setSelectedIds(new Set());
              } catch (e) { setErr(e.message); } finally { setFleetBusy(false); }
            }}>
              <span className="fleet-query-icon" aria-hidden="true"><Icon name="ai" /></span>
              <input aria-label="Describe the endpoints you want" value={fleetText} onChange={(e) => setFleetText(e.target.value)} placeholder="Describe the endpoints you want — e.g. offline Windows servers with critical alerts" />
              <button className="ops-button primary" type="submit" disabled={fleetBusy}>{fleetBusy ? "Finding…" : "Find"}</button>
              {fleetQuery && <button className="ops-button" type="button" onClick={() => { setFleetQuery(null); setFleetText(""); }}>Clear</button>}
            </form>
            {fleetQuery && <div className="fleet-understood" role="status">
              {fleetQuery.understood.length ? <><span>Showing {fleetQuery.count} endpoint{fleetQuery.count === 1 ? "" : "s"} where</span>{fleetQuery.understood.map((u) => <span key={u} className="fleet-chip">{u}</span>)}</> : <span>Nothing in that description could be turned into a filter, so no endpoints are shown.</span>}
              {fleetQuery.ignored.length > 0 && <span className="fleet-ignored">Not understood: {fleetQuery.ignored.join(", ")}</span>}
            </div>}
            <div className="device-toolbar flex flex-wrap gap-2">
              <input className={inputCls} placeholder="Search hostname…" value={search} onChange={(e) => setSearch(e.target.value)} />
              <select className={inputCls} value={deviceTypeFilter} onChange={(e) => setDeviceTypeFilter(e.target.value)}>
                <option value="">all types</option>
                {DEVICE_TYPES.map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}
              </select>
              <button className="ops-button" onClick={() => runAction(async () => { const j = await api(`/v1/devices/refresh-status?org_id=${orgId}`, { method: "POST", body: "{}" }); load(); return j; }, (j) => `Status sync: ${j.changed} changed, ${j.alerts} alert(s).`)}>Sync statuses</button>
              <div className="segmented" role="group" aria-label="Endpoint status filter">{[["all", "All"], ["online", "Online"], ["attention", "Offline or stale"], ["alerts", "With open alerts"], ["patches", "Patches pending"]].map(([key, label]) => <button key={key} aria-pressed={deviceStatusFilter === key} onClick={() => setDeviceStatusFilter(key)}>{label}</button>)}</div>
              {devicePhase === "ready" && <span className="device-result-count">{filteredDevices.length} of {devices.length} endpoints</span>}
            </div>
            <details className="card device-enrollment"><summary><span className="device-enrollment-icon">+</span><span>Register an endpoint<small>Create a device identity and retrieve its agent enrollment secret.</small></span><span className="device-enrollment-arrow">↗</span></summary><div className="device-enrollment-fields">
              <input className={inputCls} placeholder="hostname" value={newDevice.hostname} onChange={(e) => setNewDevice({ ...newDevice, hostname: e.target.value })} />
              <input className={inputCls} placeholder="os" value={newDevice.os} onChange={(e) => setNewDevice({ ...newDevice, os: e.target.value })} />
              <input className={inputCls} placeholder="ip" value={newDevice.ip} onChange={(e) => setNewDevice({ ...newDevice, ip: e.target.value })} />
              <select className={inputCls} value={newDevice.device_type} onChange={(e) => setNewDevice({ ...newDevice, device_type: e.target.value })}>
                {DEVICE_TYPES.map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}
              </select>
              {customers.length > 0 && <select className={inputCls} aria-label="Customer" value={newDevice.customer_id} onChange={(e) => setNewDevice({ ...newDevice, customer_id: e.target.value })}><option value="">No customer</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>}
              <button className="ops-button primary" onClick={() => runAction(async () => {
                const j = await api(`/v1/devices`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newDevice, customer_id: newDevice.customer_id ? Number(newDevice.customer_id) : null }) });
                setNewDevice({ hostname: "", os: "", ip: "", device_type: "workstation", customer_id: "" });
                setEnrolled(j);
                load();
                return j;
              }, (j) => `Registered ${j.hostname}.`)}>Register</button>
            </div></details>
            {enrolled && (
              <div ref={installPanel}>
                <Panel title={`Install command · ${enrolled.hostname}`} onClose={() => setEnrolled(null)}>
                  <p className="text-sm text-slate-300 mb-2">Run this on the endpoint to install the agent. It contains a one-time secret, so copy it now.</p>
                  <AgentInstall key={enrolled.device_secret} apiBase={API} device={enrolled} />
                </Panel>
              </div>
            )}
            {selDevice && (
              <Panel title={`Device · ${selDevice.hostname}`} onClose={() => setSelDevice(null)}>
                <div className="device-hero">
                  <div>
                    <strong>{selDevice.hostname}</strong>
                    <span>{[selDevice.os, selDevice.ip, selDevice.device_type].filter(Boolean).join(" · ")}</span>
                  </div>
                  <HealthPill status={deviceStatus(selDevice)} />
                </div>
                {<div className="setup-callout" role="status">
                  <div><strong>{selDevice.agent_version ? "Reinstall or reconnect this endpoint." : "Install the agent to bring this endpoint to life."}</strong>
                    <span>{selDevice.agent_version ? "A new install command replaces the current enrollment secret. Run it on the endpoint to reconnect the service." : "Commands you queue now run when the agent connects. Install it to start collecting health and inventory."}</span></div>
                  {canWrite && <button className="ops-button primary" onClick={() => setDeviceAction({ kind: "install", device: selDevice })}>Get install command</button>}
                </div>}
                <div className="device-status-strip">
                  <div><span>Open alerts</span><strong>{alertsByDevice[selDevice.id] ? <span className="alert-counts"><span className="critical">{alertsByDevice[selDevice.id].critical} critical</span><span className="warning">{alertsByDevice[selDevice.id].warning} warning</span></span> : "None"}</strong></div>
                  <div><span>Last seen</span><strong><LastSeen value={selDevice.last_seen} compact /></strong></div>
                  <div><span>Pending patches</span><strong><PatchCount summary={selectedPatchSummary} unavailable={patchReport?.unavailable} /></strong></div>
                  <div><span>Agent</span><strong>{selDevice.agent_version || "Not installed"}</strong></div>
                  <div><span>Reboot</span><strong className={selDevice.reboot_required ? "text-warn" : ""}>{selDevice.reboot_required ? "Required" : "Not required"}</strong></div>
                  <div><span>Customer</span><strong>{customers.find((c) => c.id === selDevice.customer_id)?.name || "Unassigned"}</strong></div>
                  {alertsByDevice[selDevice.id] && <button className="ops-button" onClick={() => setView("monitor")}>Review alerts</button>}
                </div>
                <div className="flex flex-wrap gap-1 border-b border-slate-800 mb-3" role="tablist" aria-label="Device sections">
                  {[
                    ["overview", "Overview", "dash"],
                    ["monitoring", "Monitoring", "monitor"],
                    ["inventory", "Inventory", "inventory"],
                    ["patches", selectedPatchSummary && (selectedPatchSummary.pending > 0 || selectedPatchSummary.scan_state === "assessed") ? `Patches (${selectedPatchSummary.pending})` : "Patches", "patches"],
                    ["operations", "Operations", "scripts"],
                    ["activity", "Activity", "audit"],
                  ].map(([id, label, icon]) => <button key={id} role="tab" aria-selected={devicePanelTab === id} className={`px-3 py-2 text-xs border-b-2 ${devicePanelTab === id ? "border-violet-400 text-violet-200" : "border-transparent text-slate-500 hover:text-slate-300"}`} onClick={() => setDevicePanelTab(id)}><span className="tab-ico"><Icon name={icon} size={14} />{label}</span></button>)}
                </div>
                <div className="grid grid-cols-2 md:grid-cols-5 gap-2 text-sm mb-3">
                  <div><span className="text-slate-500">Type</span><div>{selDevice.device_type || "—"}</div></div>
                  <div><span className="text-slate-500">OS</span><div>{selDevice.os || "—"}</div></div>
                  <div><span className="text-slate-500">IP</span><div>{selDevice.ip || "—"}</div></div>
                  <div><span className="text-slate-500">Status</span><div><HealthPill status={deviceStatus(selDevice)} /></div></div>
                  <div><span className="text-slate-500">Last seen</span><div className="text-xs"><LastSeen value={selDevice.last_seen} /></div></div>
                </div>
                {(devicePanelTab === "overview" || devicePanelTab === "operations") && <DeviceImpact api={api} deviceIds={[selDevice.id]} title={devicePanelTab === "operations" ? "Before you restart or change this computer" : "If this computer goes down"} />}
                {(devicePanelTab === "overview" || devicePanelTab === "operations") && ["admin", "manager", "engineer", "auditor"].includes(claims.role) && <LinkedDocs api={api} path={`/v1/client-docs/computers/${selDevice.id}`} title="Written down for this computer" />}
                {(devicePanelTab === "overview" || devicePanelTab === "monitoring") && <TelemetryChart metrics={deviceMetrics} />}
                {devicePanelTab === "monitoring" && <div className="mb-3">
                  <h3 className="text-xs text-slate-400 mb-1">Telemetry history (CPU/Disk/Mem %)</h3>
                  {deviceMetrics.length === 0 ? <p className="text-sm text-slate-500">No heartbeats yet.</p> : (
                    <ul className="text-xs divide-y divide-slate-800 max-h-48 overflow-auto">
                      {deviceMetrics.slice(0, 20).map((m) => <li key={m.id} className="py-1 flex justify-between"><span>{fmtWhen(m.created_at)}</span><span>CPU {Number(m.cpu).toFixed(0)} · Disk {Number(m.disk).toFixed(0)} · Mem {Number(m.mem).toFixed(0)}</span></li>)}
                    </ul>
                  )}
                </div>}
                {devicePanelTab === "inventory" && <InventoryDetail snapshot={deviceInventory} />}
                {devicePanelTab === "activity" && <DeviceActivity api={api} deviceId={selDevice.id} renderRecovery={(runId) => <RecoveryPanel api={api} runId={runId} canWrite={canWrite} />} />}
                {devicePanelTab === "overview" && <div className="grid grid-cols-3 gap-2 mb-3 text-xs">
                  {[['CPU', selDevice.cpu], ['Disk', selDevice.disk], ['Memory', selDevice.mem]].map(([label, value]) => <div key={label} className="rounded border border-slate-800 bg-slate-950 p-2"><div className="text-slate-500">{label}</div><div className={Number(value || 0) >= 90 ? "text-red-300 font-semibold" : "font-semibold"}>{deviceMetrics.length ? `${Number(value || 0).toFixed(0)}%` : "Not reported"}</div></div>)}
                </div>}
                {devicePanelTab === "overview" && <button className="mb-3 text-xs text-violet-300 hover:underline" onClick={() => { setLinkedTicketDraft({ title: `${selDevice.hostname}: `, device_id: String(selDevice.id) }); setSelDevice(null); setView("tickets"); }}>Create linked incident ticket</button>}
                {devicePanelTab === "patches" && <div className="mb-3">
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <h3 className="text-xs text-slate-400">Patch posture</h3>
                    <button className="ops-link" onClick={() => runAction(async () => {
                      const scan = await api(`/v1/patches/scan?org_id=${orgId}&device_id=${selDevice.id}`, { method: "POST", body: "{}" });
                      await loadDevicePatchReport();
                      return scan;
                    }, (j) => `Patch scan queued as run #${j.run_id}. Results appear in Scripts → run history.`)}>Scan for patches</button>
                  </div>
                  {selectedPatchSummary?.scan_reason === "previous_endpoint_state" && <p className="ops-note">The last patch scan ran before this boot or enrollment. Run a fresh scan to confirm which updates are needed. Previous findings and installation records are shown for reference.</p>}
                  {devicePatches.length === 0 ? <p className="text-sm text-slate-500">{latestScanClear
                    ? "The latest scan reported no pending patches."
                    : selectedPatchSummary?.pending > 0 || selectedPatchSummary?.deploying > 0
                      ? "Waiting for the patch details to refresh."
                      : "Patch details will appear after a scan reports candidates."}</p>
                    : <div className="divide-y divide-slate-800 rounded border border-slate-800 overflow-hidden">
                      {devicePatches.map((p) => <div key={p.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs bg-slate-950">
                        <div>
                          <div className="font-medium">#{p.id} · {p.name}</div>
                          <div className="text-slate-500">{p.category} · {p.current_version || "unknown"} → {p.available_version || "latest"}</div>
                        </div>
                        <div className="flex items-center gap-2">
                          <HealthPill status={p.severity} />
                          <span className="text-slate-400">{p.approval || "unreviewed"} · {patchOutcome(p).label}</span>
                          {canWrite && ["pending", "failed"].includes(p.status) && p.approval !== "rejected" && (
                            p.approval === "approved"
                              ? <button className="ops-link" onClick={() => setDevicePatchAction({ kind: "deploy", patch: p, device: selDevice })}>Deploy</button>
                              : <button className="ops-link" onClick={() => setDevicePatchAction({ kind: "approve", patch: p, device: selDevice })}>Approve</button>
                          )}
                          {p.status === "deploying" && <span className="text-amber-300">Awaiting agent</span>}
                        </div>
                      </div>)}
                    </div>}
                </div>}
                {devicePanelTab === "operations" && <><div className="mb-3">
                  <h3 className="text-xs text-slate-400 mb-1">Command console</h3>
                  <CommandConsole api={api} device={selDevice} canWrite={canWrite} />
                  <DeviceActivity api={api} deviceId={selDevice.id} />
                  {selDevice.agent_version && plan?.features.remote && <RemoteTerminal api={api} apiBase={API} authToken={authToken} device={selDevice} canWrite={canWrite} />}
                  <Diagnostics api={api} device={selDevice} canWrite={canWrite} />
                  {selDevice.agent_version && plan?.features.remote && <RemoteDesktop api={api} device={selDevice} canWrite={canWrite} isAdmin={["admin", "manager"].includes(claims?.role)} />}
                  {plan && !plan.features.remote && <p className="ops-note">Interactive terminal, remote desktop, console sessions and KVM require Professional. One-shot commands are included in your plan.</p>}
                </div>
                <div className="flex gap-4 mb-2 flex-wrap">
                  {plan?.features.remote && <><button className="ops-link" onClick={() => runAction(async () => { const j = await api(`/v1/remote/devices/${selDevice.id}/remote-session`, { method: "POST", body: JSON.stringify({ kind: "console" }) }); setRemoteSession(j); })}>Open console session</button>
                  <button className="ops-link" onClick={() => runAction(async () => { const j = await api(`/v1/remote/devices/${selDevice.id}/remote-session`, { method: "POST", body: JSON.stringify({ kind: "kvm", provider: "vnc" }) }); setRemoteSession(j); })}>Open KVM (VNC)</button></>}
                  {canWrite && <>
                    <button className="ops-link" onClick={() => setDeviceAction({ kind: "rotate", device: selDevice })}>Rotate agent secret</button>
                    <button className="ops-link danger" onClick={() => setDeviceAction({ kind: "delete", device: selDevice })}>Delete device</button>
                  </>}
                </div>
                {remoteSession && (
                  <div className="code-block mb-2 break-all">
                    Session #{remoteSession.session_id} ({remoteSession.kind}/{remoteSession.provider}) · token <code>{remoteSession.token}</code>
                    {remoteSession.ws_url && <div>WS: <code>{remoteSession.ws_url}</code></div>}
                    {remoteSession.connect_url && <div>Connect: <a className="text-sky-400 underline" href={remoteSession.connect_url} target="_blank" rel="noreferrer">{remoteSession.connect_url}</a></div>}
                    {remoteSession.note && <div className="text-slate-500 mt-1">{remoteSession.note}</div>}
                  </div>
                )}
                </>}
              </Panel>
            )}
            {selectedIds.size > 0 && <div className="bulk-bar" role="region" aria-label="Bulk actions">
              <strong>{selectedIds.size} selected</strong>
              {canWrite && <span className="bulk-group">
                <select aria-label="Script to run" value={bulk.script_id} onChange={(e) => setBulk({ ...bulk, script_id: e.target.value })}><option value="">Choose a script…</option>{scripts.map((sc) => <option key={sc.id} value={sc.id}>{sc.name}</option>)}</select>
                <button className="ops-button primary" disabled={!bulk.script_id} onClick={async () => {
                  if (!await askConfirm(`Queue this script on ${selectedIds.size} endpoint${selectedIds.size === 1 ? "" : "s"}?`)) return;
                  try { setBulkResult(await api("/v1/fleet/bulk", { method: "POST", body: JSON.stringify({ device_ids: [...selectedIds], action: "run_script", script_id: Number(bulk.script_id) }) })); } catch (e) { setErr(e.message); }
                }}>Run script</button>
              </span>}
              <span className="bulk-group">
                <input aria-label="Ticket title for selected endpoints" placeholder="Ticket title" value={bulk.title} onChange={(e) => setBulk({ ...bulk, title: e.target.value })} />
                <select aria-label="Ticket priority" value={bulk.priority} onChange={(e) => setBulk({ ...bulk, priority: e.target.value })}>{["low", "normal", "high", "urgent"].map((pr) => <option key={pr} value={pr}>{pr}</option>)}</select>
                <button className="ops-button" disabled={bulk.title.trim().length < 3} onClick={async () => {
                  try { setBulkResult(await api("/v1/fleet/bulk", { method: "POST", body: JSON.stringify({ device_ids: [...selectedIds], action: "create_ticket", title: bulk.title.trim(), priority: bulk.priority }) })); setBulk({ ...bulk, title: "" }); load(); } catch (e) { setErr(e.message); }
                }}>Create tickets</button>
              </span>
              {canWrite && <span className="bulk-group">
                <input aria-label="Software package id" placeholder="Package id, e.g. Mozilla.Firefox" value={bulk.package} onChange={(e) => setBulk({ ...bulk, package: e.target.value.trim() })} />
                {[["install_software", "Install"], ["uninstall_software", "Uninstall"]].map(([action, label]) => <button key={action} className="ops-button" disabled={!/^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$/.test(bulk.package)} onClick={async () => {
                  if (!await askConfirm(`${label} ${bulk.package} on ${selectedIds.size} endpoint${selectedIds.size === 1 ? "" : "s"}?`)) return;
                  try { setBulkResult(await api("/v1/fleet/bulk", { method: "POST", body: JSON.stringify({ device_ids: [...selectedIds], action, package: bulk.package }) })); } catch (e) { setErr(e.message); }
                }}>{label}</button>)}
              </span>}
              <button className="ops-link" onClick={() => setSelectedIds(new Set())}>Clear selection</button>
            </div>}
            {bulkResult && <div className="ops-note" role="status"><strong>{bulkResult.action === "run_script" ? "Script queued" : bulkResult.action === "create_ticket" ? "Tickets created" : bulkResult.action === "install_software" ? "Install queued" : "Uninstall queued"}: {bulkResult.succeeded} of {bulkResult.requested} endpoints.</strong>{bulkResult.failed > 0 && ` ${bulkResult.failed} failed: ${bulkResult.results.filter((r) => !r.ok).map((r) => `#${r.device_id} ${r.error}`).join("; ")}.`} Recorded as signed proof {bulkResult.proof_id.slice(0, 10)}…. <button className="ops-link" onClick={() => setBulkResult(null)}>Dismiss</button></div>}
            {devicePhase === "loading" && <div className="card ops-note" role="status">Loading devices…</div>}
            {devicePhase === "error" && <div className="card ops-note" role="alert">Could not load devices. <button className="ops-button" onClick={() => load()}>Retry devices</button></div>}
            {devicePhase === "ready" && filteredDevices.length > 0 && <Table head={[<input key="all" type="checkbox" aria-label="Select all shown endpoints" checked={filteredDevices.every((d) => selectedIds.has(d.id))} onChange={(e) => setSelectedIds(e.target.checked ? new Set(filteredDevices.map((d) => d.id)) : new Set())} />, "Hostname", "Type", "OS / IP", "Status", "Last seen", "Open alerts", "Pending patches", "CPU", "Disk", "Mem"]}>
              {filteredDevices.map((d) => (
                <tr key={d.id} className={`cursor-pointer hover:bg-slate-800/50 ${selectedIds.has(d.id) ? "row-selected" : ""}`} onClick={() => openDevice(d.id)}>
                  <td className="pl-4 py-3 w-8" onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${d.hostname}`} checked={selectedIds.has(d.id)} onChange={(e) => { const next = new Set(selectedIds); if (e.target.checked) next.add(d.id); else next.delete(d.id); setSelectedIds(next); }} /></td>
                  <td className="px-4 py-3"><button className="device-hostname" onClick={(e) => { e.stopPropagation(); openDevice(d.id); }}><span className="device-avatar"><Icon name="devices" /></span><span>{d.hostname}<small>{customers.find((c) => c.id === d.customer_id)?.name || `Endpoint #${d.id}`}{d.reboot_required ? " · reboot required" : ""}</small></span></button></td>
                  <td className="px-4 py-3 text-xs text-slate-400">{(d.device_type || "workstation").replace("_", " ")}</td>
                  <td className="px-4 py-3 text-slate-400">{[d.os, d.ip].filter(Boolean).join(" · ") || "—"}</td>
                  <td className="px-4 py-3"><HealthPill status={deviceStatus(d)} /></td>
                  <td className="px-4 py-3 whitespace-nowrap"><LastSeen value={d.last_seen} /></td>
                  <td className="px-4 py-3">{alertsByDevice[d.id] ? <span className="alert-counts">{alertsByDevice[d.id].critical > 0 && <span className="critical" title="Unacknowledged critical alerts">{alertsByDevice[d.id].critical}</span>}{alertsByDevice[d.id].warning > 0 && <span className="warning" title="Unacknowledged warnings">{alertsByDevice[d.id].warning}</span>}</span> : <span className="text-slate-600">—</span>}</td>
                  <td className="px-4 py-3"><PatchCount summary={patchesByDevice?.get(d.id)} unavailable={patchReport?.unavailable} /></td>
                  <td className="px-4 py-3">{Number(d.cpu || 0).toFixed(0)}%</td>
                  <td className="px-4 py-3">{Number(d.disk || 0).toFixed(0)}%</td>
                  <td className="px-4 py-3">{Number(d.mem || 0).toFixed(0)}%</td>
                </tr>
              ))}
            </Table>}
            {devicePhase === "ready" && filteredDevices.length === 0 && <div className="ops-empty"><span className="ops-empty-symbol" aria-hidden="true">▣</span><h3>{devices.length ? "No endpoints match your filters" : "Bring your first endpoint into focus"}</h3><p>{devices.length ? "Try another hostname, device type, or status filter." : "Register an endpoint above, then run the agent to see live health, installed software, and operational history."}</p></div>}
            <NetworkDiscovery api={api} devices={devices} canWrite={canWrite} onRegister={(r) => { setNewDevice({ ...newDevice, hostname: `device-${r.ip.replaceAll(".", "-")}`, ip: r.ip }); document.querySelector(".device-enrollment")?.setAttribute("open", ""); window.scrollTo({ top: 0, behavior: "smooth" }); }} />
          </>
        )}

        {view === "tickets" && <TicketsPage key={orgId} api={api} orgId={orgId} tickets={tickets} devices={devices} customers={customers} claims={claims}
          runAction={runAction} load={load} initialDraft={linkedTicketDraft} selTicket={selTicket} setSelTicket={setSelTicket}
          openTicket={openTicket} updateTicket={updateTicket} comments={comments} commentText={commentText} setCommentText={setCommentText}
          commentPublic={commentPublic} setCommentPublic={setCommentPublic} addComment={addComment} />}

        {view === "dispatch" && <DispatchPage key={orgId} api={api} onOpenTicket={(id) => { setView("tickets"); openTicket(id); }} />}

        {view === "monitor" && <MonitorsPanel api={api} devices={devices} canWrite={canWrite} />}
        {(view === "monitor" || view === "alerts") && (
          <>
            <IncidentsPanel api={api} canWork={canWrite} onChanged={load} />
            <section className="card ops-section" aria-label="Open alerts">
              <div className="ops-toolbar"><h2 className="ops-section-title">Open alerts</h2>
                <small className="ops-muted">{workspaceReady ? `${alerts.filter((a) => !a.acked).length} need attention` : "Loading…"}</small></div>
              {!workspaceReady ? <p role="status" className="ops-muted">Loading alerts…</p> : alerts.filter((a) => !a.acked).length === 0 ? <p className="ops-muted">Nothing needs attention. Alerts from monitors, thresholds and offline endpoints appear here.</p>
                : <Table head={["Severity", "What", "Endpoint", "Seen", ""]}>
                  {alerts.filter((a) => !a.acked).slice(0, 50).map((a) => (
                    <tr key={a.id}>
                      <td><HealthPill status={a.severity} /></td>
                      <td>{a.message}<small>{a.kind}{a.occurrences > 1 ? ` · ${a.occurrences} times` : ""}{a.escalated_at ? " · escalated" : ""} · first seen {fmtWhen(a.created_at)}</small>{a.affects && <strong className="alert-affects" style={{ display: "block", fontSize: 13 }}>{a.affects.text}</strong>}<AlertEvidence api={api} id={a.id} /></td>
                      <td>{devices.find((d) => d.id === a.device_id)?.hostname || "—"}</td>
                      <td><small title={fmtWhen(a.last_seen_at || a.created_at)}>{relative(a.last_seen_at || a.created_at)}</small></td>
                      <td><button className="ops-link" disabled={ackingAlerts.has(a.id)} onClick={() => acknowledgeAlert(a.id)}>{ackingAlerts.has(a.id) ? "Acknowledging…" : "Acknowledge"}</button></td>
                    </tr>
                  ))}
                </Table>}
              {alerts.some((a) => a.acked) && <details><summary className="ops-muted">Recently acknowledged or recovered ({alerts.filter((a) => a.acked).length})</summary>
                <ul className="contact-list">{alerts.filter((a) => a.acked).slice(0, 20).map((a) => <li key={a.id}><strong>{a.message}</strong><small>{[a.severity, a.kind, devices.find((d) => d.id === a.device_id)?.hostname, `raised ${fmtWhen(a.created_at)}`].filter(Boolean).join(" · ")}</small>
                  {canWrite && <button className="ops-link" onClick={() => runAction(async () => { await api(`/v1/monitor/alerts/${a.id}/unack`, { method: "POST", body: "{}" }); load(); }, "Alert reopened.")}>Reopen</button>}</li>)}</ul></details>}
            </section>
          </>
        )}
        {view === "monitor" && (
          <>
            <EscalationPanel api={api} canWrite={canWrite} />
            <OnCallPanel api={api} canWrite={canWrite} />
            <ThresholdsPanel api={api} canWrite={canWrite} />
            {anomalies.length > 0 && <section className="card ops-section" aria-label="Anomalies">
              <h2 className="ops-section-title">Unusual behaviour</h2>
              <Table head={["Severity", "Signal", "Where", "Score"]}>
                {anomalies.map((a) => <tr key={a.id}><td><HealthPill status={a.severity || "elevated"} /></td><td>{a.kind || "anomaly"}</td>
                  <td>{devices.find((d) => d.id === a.device_id)?.hostname || a.target || "system"}</td><td>{a.score || 0}/100</td></tr>)}
              </Table>
            </section>}
            <details className="card ops-section" open>
              <summary className="ops-section-title">Recorded checks (manual and agent-reported)</summary>
              <p className="ops-muted">Most checks belong in <strong>Monitors</strong> above. Use this to record a one-off check result for an endpoint.</p>
              <div className="form-row flex flex-wrap gap-2 items-end">
                <Field label="Device">
                  <select className={inputCls} value={newCheck.device_id} onChange={(e) => setNewCheck({ ...newCheck, device_id: e.target.value })}>
                    <option value="">Choose endpoint…</option>
                    {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
                  </select>
                </Field>
                <Field label="Kind">
                  <select className={inputCls} value={newCheck.kind} onChange={(e) => setNewCheck({ ...newCheck, kind: e.target.value })}>
                    <option value="port">TCP port</option><option value="http">HTTP</option><option value="ping">Ping</option><option value="snmp">SNMP</option>
                  </select>
                </Field>
                <Field label="Target (host:port or URL)">
                  <input className={inputCls} placeholder="10.0.0.1:443" value={newCheck.target} onChange={(e) => setNewCheck({ ...newCheck, target: e.target.value })} />
                </Field>
                <Field label="Threshold (ms)">
                  <input className={inputCls} placeholder="2000" value={newCheck.threshold_ms} onChange={(e) => setNewCheck({ ...newCheck, threshold_ms: e.target.value })} />
                </Field>
                <button className="ops-button primary" onClick={() => runAction(async () => {
                  await api(`/v1/monitor`, { method: "POST", body: JSON.stringify({ org_id: orgId, device_id: Number(newCheck.device_id), kind: newCheck.kind, target: newCheck.target, status: "ok", latency_ms: 0, threshold_ms: Number(newCheck.threshold_ms || 0) }) });
                  load();
                }, "Monitor check added.")}>Add check</button>
                <button className="ops-button" onClick={runChecks}>Run checks for all devices</button>
              </div>
              {monitor.length > 0 && <Table head={["Check", "Endpoint", "Status", "Latency"]}>
                {monitor.slice(0, 30).map((m) => <tr key={m.id}><td>{m.kind}<small>{m.target || "—"}</small></td>
                  <td>{devices.find((d) => d.id === m.device_id)?.hostname || `#${m.device_id}`}</td><td><HealthPill status={m.status} /></td>
                  <td>{Number(m.latency_ms).toFixed(1)} ms{Number(m.threshold_ms) > 0 ? <small>limit {Number(m.threshold_ms)} ms</small> : null}</td></tr>)}
              </Table>}
            </details>
          </>
        )}

        {view === "scripts" && (
          <>
            <ScriptHistory api={api} orgId={orgId} devices={devices} scripts={scripts} />
            <form className="card form-row script-form" aria-label="New script" onSubmit={(e) => { e.preventDefault(); runAction(async () => { await api(`/v1/scripts`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newScript }) }); setNewScript({ name: "", body: "echo ok", version: "1.0.0" }); load(); }, "Script created."); }}>
              <h2 className="ops-section-title">New script</h2>
              <Field label="Starter library">
                <select className={inputCls} value="" onChange={(e) => {
                  const starter = STARTER_SCRIPTS.find((script) => script.name === e.target.value);
                  if (starter) setNewScript({ ...starter });
                }}>
                  <option value="">Load a diagnostic into the editor…</option>
                  {STARTER_SCRIPTS.map((script) => <option key={script.name} value={script.name}>{script.name}</option>)}
                </select>
              </Field>
              <Field label="Name"><input className={inputCls} required placeholder="name e.g. disk-check" value={newScript.name} onChange={(e) => setNewScript({ ...newScript, name: e.target.value })} /></Field>
              <Field label="Script"><textarea className={`${inputCls} mono`} rows={3} required placeholder="body e.g. echo ok" value={newScript.body} onChange={(e) => setNewScript({ ...newScript, body: e.target.value })} /></Field>
              <button className="ops-button primary" type="submit">Create script</button>
              <small className="ops-muted script-hint">Tip: a first line of <code>#proofos:shell=powershell</code> (or bash, python) picks the shell.</small>
            </form>
            {selScript && (
              <Panel title={`${selScript.name} · v${selScript.version}`} onClose={() => setSelScript(null)}>
                <pre className="code-block">{selScript.body}</pre>
                <form key={selScript.id} className="ops-toolbar" onSubmit={(e) => {
                  e.preventDefault();
                  const form = e.currentTarget;
                  const deviceId = Number(new FormData(form).get("endpoint"));
                  if (deviceId) queueRun(selScript.id, deviceId);
                  form.reset();
                }}>
                  <Field label="Run on an endpoint">
                    <select className={inputCls} name="endpoint" required defaultValue="">
                      <option value="">Choose endpoint…</option>
                      {devices.map((d) => <option key={d.id} value={d.id} disabled={!d.agent_version}>{d.hostname}{d.agent_version ? "" : " (no agent yet)"}</option>)}
                    </select>
                  </Field>
                  <button className="ops-button primary" type="submit">Queue script</button>
                </form>
                <h3 className="ops-section-title">Run history</h3>
                {runs.length === 0 ? <p className="ops-muted">Not run yet.</p> : (
                  <Table head={["Run", "Endpoint", "Result", "Finished", ""]}>
                    {runs.slice(0, 20).map((r) => (
                      <tr key={r.id}>
                        <td>#{r.id}</td>
                        <td>{devices.find((d) => d.id === r.device_id)?.hostname || `#${r.device_id}`}</td>
                        <td><HealthPill status={r.status === "completed" ? (r.exit_code === 0 ? "ok" : "failed") : r.status} />{r.exit_code != null && <small> exit {r.exit_code}</small>}</td>
                        <td><small>{fmtWhen(r.completed_at)}</small></td>
                        <td><button className="ops-link" onClick={() => viewRun(r.id)}>View output</button></td>
                      </tr>
                    ))}
                  </Table>
                )}
                {runOutput && <pre className="code-block">{runOutput}</pre>}
              </Panel>
            )}
            {scripts.length ? <Table head={["Script", "Version", ""]}>
              {scripts.map((s) => (
                <tr key={s.id}>
                  <td><button type="button" className="ticket-title" onClick={() => openScript(s.id)}>{s.name}</button><small>#{s.id} · {(s.body || "").split("\n")[0].slice(0, 70)}</small></td>
                  <td>{s.version}</td>
                  <td><button className="ops-link" onClick={() => openScript(s.id)}>Choose endpoint</button></td>
                </tr>
              ))}
            </Table> : !workspaceReady ? <p role="status" className="ops-muted">Loading scripts…</p> : <div className="card ops-empty"><h3>No scripts yet</h3><p>Save commands you run often, then run them on any endpoint. Every run is signed and recorded.</p></div>}
          </>
        )}

        {view === "automations" && (
          <>
            <form className="card form-row automation-form" aria-label="New automation rule" onSubmit={(e) => { e.preventDefault(); runAction(async () => {
                await api(`/v1/automations`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newAutomation, remediation_script_id: newAutomation.remediation_script_id ? Number(newAutomation.remediation_script_id) : null }) });
                setNewAutomation({ name: "", trigger: "ticket.opened", action: "notify", condition: "", autonomy: "semi", remediation_script_id: "" });
                load();
              }, "Automation rule created."); }}>
              <h2 className="ops-section-title">New rule: when something happens, do something</h2>
              <Field label="Name"><input className={inputCls} required placeholder="name" value={newAutomation.name} onChange={(e) => setNewAutomation({ ...newAutomation, name: e.target.value })} /></Field>
              <Field label="When">
                <select className={inputCls} value={newAutomation.trigger} onChange={(e) => setNewAutomation({ ...newAutomation, trigger: e.target.value, action: actionAfter(e.target.value, newAutomation.action) })}>
                  {Object.entries(TRIGGER_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </Field>
              <Field label="Do">
                <select className={inputCls} value={newAutomation.action} onChange={(e) => setNewAutomation({ ...newAutomation, action: e.target.value })}>
                  {actionsFor(newAutomation.trigger).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
              </Field>
              {newAutomation.action === "remediate" && (
                <>
                  <Field label="Script to run">
                    <select className={inputCls} value={newAutomation.remediation_script_id} onChange={(e) => setNewAutomation({ ...newAutomation, remediation_script_id: e.target.value })}>
                      <option value="">Choose a script…</option>
                      {scripts.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                    </select>
                  </Field>
                  <Field label="How much autonomy">
                    <select className={inputCls} value={newAutomation.autonomy} onChange={(e) => setNewAutomation({ ...newAutomation, autonomy: e.target.value })}>
                      <option value="manual">Suggest only (a person runs it)</option><option value="semi">Ask for approval first</option><option value="auto">Run automatically</option>
                    </select>
                  </Field>
                </>
              )}
              <Field label="Only if (optional)"><input className={inputCls} placeholder={`condition JSON ${CONDITION_HINTS[newAutomation.trigger] || '{"field":"priority","op":"eq","value":"urgent"}'}`} value={newAutomation.condition} onChange={(e) => setNewAutomation({ ...newAutomation, condition: e.target.value })} /></Field>
              <span className="ops-head-actions">
                <button className="ops-button primary" type="submit">Create rule</button>
                <button className="ops-button" type="button" title={newAutomation.trigger === "device.offline" ? "Shows what your rules would do if your first endpoint went offline, without doing it" : "Shows what your rules would do for an urgent ticket, without doing it"} onClick={() => runAction(async () => {
                  const d = newAutomation.trigger === "device.offline" ? devices[0] : null;
                  const context = d ? { device_id: d.id, hostname: d.hostname, device_type: d.device_type || "workstation", os: d.os || "", status: "offline" } : { priority: "urgent" };
                  const j = await api(`/v1/automations/simulate`, { method: "POST", body: JSON.stringify({ org_id: orgId, trigger: newAutomation.trigger || "ticket.opened", context }) });
                  return j;
                }, (j) => "Simulation: " + (j.length ? j.map((p) => `${p.name} → ${p.would_fire ? `${p.planned} (blast ${p.blast_radius}, safe path: ${p.safe_path})` : "not fired"}`).join(" | ") : "no matching rules."))}>Simulate</button>
              </span>
              {newAutomation.trigger === "device.offline" && <p className="ops-muted">Fires once when an agent has been silent for 10 minutes, or a network device stops answering. A maintenance window holds it back until the window ends. A script you choose to run automatically is queued, and runs if the endpoint reconnects within 24 hours. Network devices have no agent, so scripts do not run on them.</p>}
            </form>
            {automations.length ? <Table head={["Rule", "When", "Do", "Only if", "Status", ""]}>
              {automations.map((a) => (
                <tr key={a.id} className={editAuto?.id === a.id ? "selected" : ""}>
                  <td><button type="button" className="ticket-title" onClick={() => setEditAuto(editAuto?.id === a.id ? null : a)}>{a.name}</button><small>#{a.id}</small></td>
                  <td>{TRIGGER_LABELS[a.trigger] || a.trigger}</td>
                  <td>{ACTION_LABELS[a.action] || a.action}{a.action === "remediate" && a.autonomy ? <small>{{ manual: "suggest only", semi: "needs approval", auto: "automatic" }[a.autonomy]}</small> : null}</td>
                  <td><small>{a.condition || "Always"}</small></td>
                  <td><HealthPill status={a.enabled ? "online" : "offline"} /></td>
                  <td><button className="ops-link" onClick={() => runAction(async () => { await api(`/v1/automations/${a.id}/toggle`, { method: "PATCH", body: "{}" }); load(); })}>{a.enabled ? "Turn off" : "Turn on"}</button></td>
                </tr>
              ))}
            </Table> : <div className="card ops-empty"><h3>No rules yet</h3><p>Rules react to events: notify someone when an urgent ticket opens, or run a fix when an endpoint goes offline. Remediation can require approval.</p></div>}
            {editAuto && (
              <Panel title={`Edit rule · ${editAuto.name}`} onClose={() => setEditAuto(null)}>
                <div className="form-row grid md:grid-cols-4 gap-2">
                  <Field label="Name"><input className={inputCls} value={editAuto.name} onChange={(e) => setEditAuto({ ...editAuto, name: e.target.value })} /></Field>
                  <Field label="When"><select className={inputCls} value={editAuto.trigger} onChange={(e) => setEditAuto({ ...editAuto, trigger: e.target.value, action: actionAfter(e.target.value, editAuto.action) })}>{Object.entries(TRIGGER_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
                  <Field label="Do"><select className={inputCls} value={editAuto.action} onChange={(e) => setEditAuto({ ...editAuto, action: e.target.value })}>{actionsFor(editAuto.trigger).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>
                  <Field label="Only if"><input className={inputCls} value={editAuto.condition || ""} onChange={(e) => setEditAuto({ ...editAuto, condition: e.target.value })} /></Field>
                </div>
                <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/automations/${editAuto.id}`, { method: "PATCH", body: JSON.stringify(editAuto) }); setEditAuto(null); load(); }, "Automation rule updated.")}>Save</button>
              </Panel>
            )}
          </>
        )}

        {view === "notfound" && <div className="card ops-empty"><h3>Page not found</h3><p>There is nothing at this address.</p><button className="ops-button primary" onClick={() => setView("dash")}>Go to Overview</button></div>}
        {view === "proof" && <ProofPage api={api} apiBase={API} authToken={authToken} canWrite={canWrite} proofs={proofs} />}

        {view === "ai" && (
          <><InvestigationPanel devices={devices} api={api} onApprovals={() => setView("admin")} /><div className="card p-4">
            <h2 className="ops-section-title">Ask about your workspace</h2><p className="ops-muted">Ask in plain English, for example "which endpoints are offline?" or "what is urgent today?". Answers use your live data; every question is recorded.</p>
            <div className="flex gap-2 mt-3">
              <input aria-label="Question" className={`${inputCls} flex-1`} value={aiQuery} onChange={(e) => setAiQuery(e.target.value)} placeholder="e.g. offline devices" />
              <button onClick={askAi} className="ops-button primary">Ask</button>
            </div>
            {aiResult?.thinking && <p className="mt-3 text-sm text-slate-500">thinking…</p>}
            {aiResult?.error && <p className="mt-3 text-sm text-red-400">{aiResult.error}</p>}
            {aiResult && !aiResult.thinking && !aiResult.error && (
              <div className="mt-3 space-y-3">
                <div className="code-block ai-answer">{aiResult.answer || aiResult.summary || JSON.stringify(aiResult)}</div>
                <div className="text-xs text-slate-500">engine: {aiResult.engine || "?"} · model: {aiResult.model || "—"}</div>
                <details className="text-xs text-slate-500">
                  <summary className="cursor-pointer">View raw response</summary>
                  <pre className="mt-2 overflow-auto max-h-64 bg-slate-950 rounded p-3">{JSON.stringify(aiResult, null, 2)}</pre>
                </details>
              </div>
            )}
            <div className="border-t border-slate-800 mt-4 pt-4">
              <p className="text-sm text-slate-400">AI remediation — proposes an action; a human approves it in <button className="text-sky-400 underline" onClick={() => setView("admin")}>Admin → Approvals</button>.</p>
              <div className="flex gap-2 mt-2">
                <input className="flex-1 bg-slate-800 border border-slate-700 rounded px-3 py-2 text-sm" value={proposeQuery} onChange={(e) => setProposeQuery(e.target.value)} placeholder="e.g. disk cleanup / offline devices / apply updates" />
                <button className="ops-button" onClick={() => runAction(async () => {
                  const j = await api(`/v1/ai/propose`, { method: "POST", body: JSON.stringify({ org_id: orgId, query: proposeQuery }) });
                  return j;
                }, (j) => j.requires_approval ? `AI proposed: ${j.proposed?.reason} — approval #${j.approval_id} awaiting human approval.` : (j.reason || "No action proposed."))}>Propose</button>
              </div>
            </div>
          </div></>
        )}

        {view === "admin" && <AdminPage api={api} orgId={orgId} claims={claims} devices={devices} tickets={tickets} users={users} approvals={approvals}
          killSwitch={killSwitch} setKillSwitch={setKillSwitch} runAction={runAction} load={load} newUser={newUser} setNewUser={setNewUser}
          passwordForm={passwordForm} setPasswordForm={setPasswordForm} changePassword={changePassword} passwordNotice={passwordNotice}
          pushToken={pushToken} setPushToken={setPushToken} pushTokens={pushTokens} pushResult={pushResult} setPushResult={setPushResult} loadPush={loadPush} />}
        {view === "admin" && <MfaCard api={api} isAdmin={claims.role === "admin"} roster={["admin", "manager"].includes(claims.role)} />}
        {view === "admin" && <Passkeys api={api} />}
        {view === "admin" && !isHome && claims.role === "admin" && <SingleSignOn api={api} result={ssoResult} />}
        {view === "admin" && !isHome && claims.role === "admin" && <Provisioning api={api} reload={load} />}
        {view === "admin" && !isHome && claims.role === "admin" && <RecordingRetention api={api} />}
        {view === "audit" && (
          <>
            <div className="card form-row flex flex-wrap gap-2 items-end">
              <Field label="What to audit">
                <select className={inputCls} value={auditKind} onChange={(e) => setAuditKind(e.target.value)}>
                  {[["security", "Security"], ["compliance", "Compliance"], ["governance", "Governance"], ["full", "Everything"]].map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </Field>
              <button className="ops-button primary" onClick={async () => {
                try {
                  const j = await api(`/v1/audits/run?org_id=${orgId}&kind=${auditKind}`, { method: "POST", body: "{}" });
                  setAuditResult(j);
                  loadAudits();
                } catch (e) { setErr(e.message); }
              }}>Run audit</button>
              <small className="ops-muted">Checks your workspace against built-in controls and rates the result out of 100.</small>
            </div>
            {auditResult && (
              <Panel title={`Audit #${auditResult.audit.id} · score ${auditResult.score}/100`} onClose={() => setAuditResult(null)}>
                <p className="ops-muted">{auditResult.audit.summary}</p>
                <span><button className="ops-button" onClick={() => downloadAudit(auditResult.audit.id)}>Download PDF report</button>{" "}
                  <button className="ops-button" onClick={() => downloadAudit(auditResult.audit.id, "evidence.json")}>Download evidence JSON</button></span>
                <Table head={["Severity", "Finding", "Area", "Detail"]}>
                  {auditResult.findings.map((f) => (
                    <tr key={f.id}>
                      <td><HealthPill status={f.severity} /></td>
                      <td><strong>{f.title}</strong></td>
                      <td>{f.category}</td>
                      <td><small>{f.detail}</small></td>
                    </tr>
                  ))}
                </Table>
              </Panel>
            )}
            {audits.length ? <Table head={["Audit", "Score", "When", ""]}>
              {audits.map((a) => (
                <tr key={a.id}>
                  <td>{a.kind[0].toUpperCase() + a.kind.slice(1)}<small>#{a.id}</small></td>
                  <td><HealthPill status={a.score >= 80 ? "ok" : a.score >= 60 ? "warning" : "critical"} /> {Math.round(a.score)}/100</td>
                  <td><small>{fmtWhen(a.created_at)}</small></td>
                  <td><button className="ops-link" onClick={() => downloadPdf(a.id)}>PDF report</button></td>
                </tr>
              ))}
            </Table> : <div className="card ops-empty"><h3>No audits yet</h3><p>Run one above to get a scored report you can share.</p></div>}
          </>
        )}

        {view === "onboarding" && (
          <>
            <SetupGuide key={orgId} api={api} orgId={orgId} features={plan?.features} devices={devices} customers={customers} tickets={tickets} users={users} onNavigate={setView} dataPhase={setupPhase} onRetry={retrySetup} standalone />
            {plan && !plan.features.psa && <p className="ops-note">The client onboarding checklist is available on Professional. You can complete the workspace setup above on {plan.name}.</p>}
            {plan?.features.psa && <>
            <div className="card form-row ops-toolbar">
              <div><h2 className="ops-section-title">Client onboarding</h2><p className="ops-muted">A standard checklist for bringing a new client on board. Tick steps as you go.</p></div>
              <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/onboarding/init?org_id=${orgId}`, { method: "POST", body: "{}" }); loadOnboarding(); }, "Onboarding checklist initialized.")}>Init checklist</button>
            </div>
            <div className="card checklist">
              {steps.map((s, i) => (
                <div key={s.id} className="px-4 py-3 flex items-start gap-3">
                  <button className={`mt-0.5 w-5 h-5 rounded border ${s.done ? "bg-violet-600 border-violet-500" : "border-slate-600"}`} onClick={() => runAction(async () => { await api(`/v1/onboarding/${s.id}/toggle`, { method: "POST", body: "{}" }); loadOnboarding(); })}>{s.done ? "✓" : ""}</button>
                  <div className="flex-1">
                    <div className={`text-sm font-medium ${s.done ? "line-through text-slate-500" : ""}`}>{i + 1}. {s.title}</div>
                    <div className="text-xs text-slate-500">{s.detail}</div>
                  </div>
                </div>
              ))}
              {steps.length === 0 && <p className="px-4 py-3 text-sm text-slate-500">No checklist yet — click "Init checklist".</p>}
            </div>
            </>}
          </>
        )}

        {view === "consulting" && (
          <>
            <div className="grid md:grid-cols-2 gap-4">
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Client profile</h2>
                <div className="grid grid-cols-2 gap-2">
                  <Field label="Contact name"><input className={inputCls} value={profileForm.contact_name} onChange={(e) => setProfileForm({ ...profileForm, contact_name: e.target.value })} /></Field>
                  <Field label="Email"><input className={inputCls} value={profileForm.contact_email} onChange={(e) => setProfileForm({ ...profileForm, contact_email: e.target.value })} /></Field>
                  <Field label="Phone"><input className={inputCls} value={profileForm.phone} onChange={(e) => setProfileForm({ ...profileForm, phone: e.target.value })} /></Field>
                  <Field label="Industry"><input className={inputCls} value={profileForm.industry} onChange={(e) => setProfileForm({ ...profileForm, industry: e.target.value })} /></Field>
                  <Field label="Status">
                    <select className={inputCls} value={profileForm.status} onChange={(e) => setProfileForm({ ...profileForm, status: e.target.value })}>
                      {["prospect", "active", "onboarded", "churned"].map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </Field>
                  <Field label="Notes"><input className={inputCls} value={profileForm.notes} onChange={(e) => setProfileForm({ ...profileForm, notes: e.target.value })} /></Field>
                </div>
                <button className="mt-2 ops-button primary" onClick={() => runAction(() => api(`/v1/consulting/profile?org_id=${orgId}`, { method: "POST", body: JSON.stringify(profileForm) }), "Profile saved.")}>Save profile</button>
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">New project</h2>
                <Field label="Name"><input className={inputCls} value={newProject.name} onChange={(e) => setNewProject({ ...newProject, name: e.target.value })} /></Field>
                <Field label="Description"><input className={inputCls} value={newProject.description} onChange={(e) => setNewProject({ ...newProject, description: e.target.value })} /></Field>
                <Field label="Status">
                  <select className={inputCls} value={newProject.status} onChange={(e) => setNewProject({ ...newProject, status: e.target.value })}>
                    {["planning", "active", "on_hold", "done"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
                  </select>
                </Field>
                <button className="mt-2 ops-button primary" onClick={() => runAction(async () => { await api(`/v1/consulting/projects`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newProject }) }); setNewProject({ name: "", description: "", status: "planning" }); loadConsulting(); }, "Project created.")}>Create project</button>
              </div>
            </div>
            <Table head={["ID", "Project", "Status", "Description"]}>
              {projects.map((p) => (
                <tr key={p.id}>
                  <td className="px-4 py-3 text-slate-500">#{p.id}</td>
                  <td className="px-4 py-3">{p.name}</td>
                  <td className="px-4 py-3"><HealthPill status={p.status} /></td>
                  <td className="px-4 py-3 text-xs text-slate-400">{p.description}</td>
                </tr>
              ))}
            </Table>
          </>
        )}
        {view === "cmdb" && (
          <>
            <div className="card form-row grid md:grid-cols-4 gap-2">
              <Field label="Name"><input className={inputCls} placeholder="name" value={newCi.name} onChange={(e) => setNewCi({ ...newCi, name: e.target.value })} /></Field>
              <select className={inputCls} value={newCi.ci_type} onChange={(e) => setNewCi({ ...newCi, ci_type: e.target.value })}>
                {["server", "switch", "application", "service", "database", "network", "other"].map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
              <input className={inputCls} placeholder='attributes JSON e.g. {"location":"DC1"}' value={newCi.attributes} onChange={(e) => setNewCi({ ...newCi, attributes: e.target.value })} />
              <Field label="Status"><select className={inputCls} value={newCi.status} onChange={(e) => setNewCi({ ...newCi, status: e.target.value })}>{["operational", "degraded", "offline", "retired", "unknown"].map((s) => <option key={s}>{s}</option>)}</select></Field>
              <Field label="Description"><input className={inputCls} value={newCi.description} onChange={(e) => setNewCi({ ...newCi, description: e.target.value })} /></Field>
              <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/cmdb`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newCi }) }); setNewCi({ name: "", ci_type: "server", status: "operational", description: "", attributes: "{}" }); loadCmdb(); }, "Configuration item added.")}>Add CI</button>
            </div>
            <Table head={["ID", "Name", "Type", "Status", "Description"]}>
              {cis.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-3 text-slate-500">#{c.id}</td>
                  <td className="px-4 py-3">{c.name}</td>
                  <td className="px-4 py-3">{c.ci_type}</td>
                  <td className="px-4 py-3"><HealthPill status={c.status} /></td>
                  <td className="px-4 py-3 text-xs text-slate-400">{c.description}</td>
                </tr>
              ))}
            </Table>
          </>
        )}

        {view === "knowledge" && (
          <>
            <div className="card form-row grid md:grid-cols-4 gap-2">
              <Field label="Search articles"><input className={inputCls} placeholder="Search title/body/tags" value={kbSearch} onChange={(e) => setKbSearch(e.target.value)} onKeyDown={(e) => e.key === "Enter" && loadKb()} /></Field>
              <Field label="Article title"><input className={inputCls} placeholder="title" value={newArticle.title} onChange={(e) => setNewArticle({ ...newArticle, title: e.target.value })} /></Field>
              <Field label="Category"><input className={inputCls} placeholder="category" value={newArticle.category} onChange={(e) => setNewArticle({ ...newArticle, category: e.target.value })} /></Field>
              <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/knowledge`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newArticle }) }); setNewArticle({ title: "", body: "", category: "general", tags: "" }); loadKb(); }, "Article published.")}>Add article</button>
            </div>
            {!articles.length && <div className="card ops-empty"><h3>{kbSearch ? "No matching articles" : "No articles yet"}</h3><p>{kbSearch ? "Try a different search." : "Add one above, or create one from a resolved ticket."}</p></div>}
            {articles.map((a) => (
              <details key={a.id} className="card p-4">
                <summary className="cursor-pointer font-medium">{a.title} <span className="text-xs text-slate-500">· {a.category}</span></summary>
                <p className="text-sm text-slate-300 mt-2 whitespace-pre-wrap">{a.body}</p>
                {a.tags && <p className="text-xs text-slate-500 mt-1">{a.tags}</p>}
              </details>
            ))}
          </>
        )}

        {view === "vault" && (
          <>
            <div className="card form-row grid md:grid-cols-4 gap-2">
              <Field label="Name"><input className={inputCls} name="vault-item" autoComplete="off" placeholder="name" value={newSecret.name} onChange={(e) => setNewSecret({ ...newSecret, name: e.target.value })} /></Field>
              <Field label="Secret value"><PasswordInput type="password" autoComplete="new-password" className={inputCls} placeholder="value" value={newSecret.value} onChange={(e) => setNewSecret({ ...newSecret, value: e.target.value })} /></Field>
              <Field label="Category"><input className={inputCls} placeholder="category" value={newSecret.category} onChange={(e) => setNewSecret({ ...newSecret, category: e.target.value })} /></Field>
              <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/secrets`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newSecret }) }); setNewSecret({ name: "", value: "", category: "general", notes: "" }); loadVault(); }, "Secret stored in vault.")}>Store secret</button>
            </div>
            {revealed && (
              <Panel title={`Revealed · ${revealed.name}`} onClose={() => setRevealed(null)}>
                <pre className="code-block overflow-auto">{revealed.value}</pre>
                <p className="text-xs text-slate-500 mt-1">Reveal is audited (proof-logged).</p>
              </Panel>
            )}
            <Table head={["ID", "Name", "Category", "Notes", "Action"]}>
              {secrets.map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-3 text-slate-500">#{s.id}</td>
                  <td className="px-4 py-3">{s.name}</td>
                  <td className="px-4 py-3">{s.category}</td>
                  <td className="px-4 py-3 text-xs text-slate-400">{s.notes}</td>
                  <td className="px-4 py-3"><button className="ops-link" onClick={() => runAction(async () => { const j = await api(`/v1/secrets/${s.id}/reveal`, { method: "POST", body: "{}" }); setRevealed(j); })}>Reveal</button>
                    {canWrite && <> · <button className="ops-link" onClick={() => { const value = window.prompt(`New value for "${s.name}". The old value is replaced and not kept.`); if (value) runAction(async () => { await api(`/v1/secrets/${s.id}`, { method: "PUT", body: JSON.stringify({ value }) }); loadVault(); }, "Secret rotated."); }}>Rotate</button>
                    {" · "}<button className="ops-link danger" onClick={async () => { if (await askConfirm(`Delete "${s.name}" from the vault? This cannot be undone.`)) runAction(async () => { await api(`/v1/secrets/${s.id}`, { method: "DELETE" }); loadVault(); }, "Secret deleted."); }}>Delete</button></>}</td>
                </tr>
              ))}
            </Table>
          </>
        )}

        {view === "changes" && <ChangesPage api={api} orgId={orgId} devices={devices} tickets={tickets} claims={claims} />}

        {view === "time" && (
          <>
            <div className="card form-row flex flex-wrap gap-2 items-end">
              <Field label="Minutes"><input className={inputCls} type="number" min="1" value={newEntry.minutes} onChange={(e) => setNewEntry({ ...newEntry, minutes: e.target.value })} /></Field>
              <Field label="Notes"><input className={inputCls} value={newEntry.notes} onChange={(e) => setNewEntry({ ...newEntry, notes: e.target.value })} /></Field>
              <Field label="Ticket"><select className={inputCls} value={newEntry.ticket_id} onChange={(e) => setNewEntry({ ...newEntry, ticket_id: e.target.value })}><option value="">No ticket</option>{tickets.map((t) => <option key={t.id} value={t.id}>#{t.id} {t.title}</option>)}</select></Field>
              <label className="check-inline"><input type="checkbox" checked={newEntry.billable} onChange={(e) => setNewEntry({ ...newEntry, billable: e.target.checked })} /> Billable</label>
              <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/time`, { method: "POST", body: JSON.stringify({ org_id: orgId, minutes: Number(newEntry.minutes), notes: newEntry.notes, billable: newEntry.billable, ticket_id: newEntry.ticket_id ? Number(newEntry.ticket_id) : null }) }); setNewEntry({ minutes: "", notes: "", billable: true, ticket_id: "" }); loadTime(); }, "Time entry logged.")}>Log time</button>
            </div>
            {timeSummary && <div className="ops-metrics">{[["Total", `${timeSummary.total_hours} h`, "All logged time"], ["Billable", `${timeSummary.billable_hours} h`, "Goes on invoices"], ["Entries", timeSummary.entries, "Time records"]].map(([l, v, d]) => <div key={l} className="card ops-metric"><p className="stat-label">{l}</p><strong>{v}</strong><span>{d}</span></div>)}</div>}
            <Table head={["ID", "Minutes", "Ticket", "Notes", "Billable", "Date"]}>
              {entries.map((e) => (
                <tr key={e.id}>
                  <td className="px-4 py-3 text-slate-500">#{e.id}</td>
                  <td className="px-4 py-3">{e.minutes}</td>
                  <td className="px-4 py-3">{e.ticket_id ? `#${e.ticket_id} ${tickets.find((t) => t.id === e.ticket_id)?.title || ""}` : "—"}</td>
                  <td className="px-4 py-3">{e.notes}</td>
                  <td className="px-4 py-3">{e.billable ? "yes" : "no"}</td>
                  <td className="px-4 py-3 text-xs text-slate-500">{fmtWhen(e.created_at)}</td>
                </tr>
              ))}
            </Table>
          </>
        )}
        {view === "itechsmart" && (
          <>
            <div className="ops-toolbar"><h2 className="ops-section-title">Service health</h2><button className="ops-button" onClick={() => setItsRefresh((n) => n + 1)}>Refresh services</button></div>
            <section className="grid grid-cols-2 md:grid-cols-4 gap-4">
              {itsPanels.status && Object.entries(itsPanels.status).map(([k, v]) => (
                <div key={k} className="card p-4">
                  <p className="text-xs uppercase tracking-wide text-slate-400">{k.replace("_", " ")}</p>
                  <div className="mt-1"><HealthPill status={v.ok ? "online" : "offline"} /></div>
                  {v.body && v.body.service && <p className="text-xs text-slate-500 mt-1">{v.body.service}</p>}
                </div>
              ))}
            </section>
            {!itsPanels.status && <p role="status" className="ops-muted">{itsPanels.status === null ? "Service health is unavailable." : "Checking service health…"}</p>}

            <div className="grid md:grid-cols-2 gap-4">
              <div className="card p-4">
                <h2 className="font-semibold mb-2">MCP tools{itsPanels.tools ? ` (${itsPanels.tools.count})` : ""}</h2>
                {itsPanels.tools?.tools?.slice(0, 12).map((t) => <div key={t} className="text-xs py-0.5 font-mono">{t}</div>)}
                {!itsPanels.tools?.tools?.length && <p role="status" className="ops-muted">{itsPanels.tools === null ? "The MCP tool catalogue is unavailable." : itsPanels.tools ? "No tools are listed." : "Loading the MCP tool catalogue…"}</p>}
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-2">ProofLink Plus receipt chain</h2>
                {itsPanels.chain?.receipts?.map((r) => (
                  <div key={r.id} className="text-xs py-1 border-b border-slate-800">
                    <span className="font-mono">{r.id?.slice(0, 12)}…</span> · {r.category} · {r.action} → {r.outcome}
                  </div>
                ))}
                {!itsPanels.chain?.receipts?.length && <p role="status" className="ops-muted">{itsPanels.chain === null ? "The ProofLink Plus receipt chain is unavailable." : itsPanels.chain ? "No receipts are available." : "Loading receipts…"}</p>}
              </div>
            </div>

            <div className="card p-4">
              <h2 className="font-semibold mb-2">Seal a ProofOS receipt on ProofLink Plus</h2>
              <p className="text-xs text-slate-500 mb-2">Sealing requires a configured ProofLink Plus writer token.</p>
              <button className="ops-button primary" onClick={() => {
                if (!proofs[0]) { setErr("No ProofOS receipts yet."); return; }
                runAction(() => api(`/v1/itechsmart/seal`, { method: "POST", body: JSON.stringify({ proof_id: proofs[0].id }) }), (j) => "Seal result: " + JSON.stringify(j.result || j));
              }}>Seal latest proof</button>
            </div>
          </>
        )}
        {view === "vms" && (
          <>
            <div className="card form-row grid md:grid-cols-6 gap-2">
              <Field label="VM name"><input className={inputCls} placeholder="VM name" value={newVm.name} onChange={(e) => setNewVm({ ...newVm, name: e.target.value })} /></Field>
              <select className={inputCls} value={newVm.host_id} onChange={(e) => setNewVm({ ...newVm, host_id: e.target.value })}>
                <option value="">— host —</option>
                {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
              </select>
              <select className={inputCls} value={newVm.hypervisor} onChange={(e) => setNewVm({ ...newVm, hypervisor: e.target.value })}>
                {["hyper-v", "libvirt", "vmware", "qemu", "other"].map((h) => <option key={h} value={h}>{h}</option>)}
              </select>
              <Field label="vCPU"><input className={inputCls} type="number" min="1" placeholder="vCPU" value={newVm.vcpu} onChange={(e) => setNewVm({ ...newVm, vcpu: e.target.value })} /></Field>
              <Field label="Memory (MB)"><input className={inputCls} type="number" min="128" placeholder="memory MB" value={newVm.memory_mb} onChange={(e) => setNewVm({ ...newVm, memory_mb: e.target.value })} /></Field>
              <button className="ops-button primary" onClick={() => runAction(async () => {
                await api(`/v1/vms`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newVm, host_id: Number(newVm.host_id), vcpu: Number(newVm.vcpu || 0), memory_mb: Number(newVm.memory_mb || 0) }) });
                setNewVm({ name: "", host_id: "", hypervisor: "hyper-v", vcpu: "", memory_mb: "" });
                loadVms();
              }, "VM registered.")}>Register VM</button>
            </div>
            <Table head={["ID", "Name", "Hypervisor", "State", "vCPU", "Mem", "Actions"]}>
              {vms.map((v) => (
                <tr key={v.id}>
                  <td className="px-4 py-3 text-slate-500">#{v.id}</td>
                  <td className="px-4 py-3">{v.name}</td>
                  <td className="px-4 py-3">{v.hypervisor}</td>
                  <td className="px-4 py-3"><HealthPill status={v.state} /></td>
                  <td className="px-4 py-3">{v.vcpu}</td>
                  <td className="px-4 py-3">{v.memory_mb}</td>
                  <td className="px-4 py-3 flex gap-2 text-xs">
                    <button className="ops-link" onClick={() => runAction(async () => { await api(`/v1/vms/${v.id}/start`, { method: "POST", body: "{}" }); loadVms(); }, `Started ${v.name}.`)}>Start</button>
                    <button className="text-amber-400 hover:underline" onClick={() => runAction(async () => { await api(`/v1/vms/${v.id}/stop`, { method: "POST", body: "{}" }); loadVms(); }, `Stopped ${v.name}.`)}>Stop</button>
                    <button className="ops-link" onClick={() => runAction(async () => { await api(`/v1/vms/${v.id}/restart`, { method: "POST", body: "{}" }); loadVms(); }, `Restarted ${v.name}.`)}>Restart</button>
                  </td>
                </tr>
              ))}
            </Table>
          </>
        )}
        {view === "patches" && (
          <>
            <PatchCenter api={api} devices={devices} customers={customers} canWrite={canWrite} patches={patches} onChanged={loadPatches} />
            <h3 className="ops-section-title">Register a patch manually</h3>
            <div className="grid md:grid-cols-5 gap-2">
              <input className={inputCls} placeholder="name e.g. openssl" value={newPatch.name} onChange={(e) => setNewPatch({ ...newPatch, name: e.target.value })} />
              <select className={inputCls} value={newPatch.device_id} onChange={(e) => setNewPatch({ ...newPatch, device_id: e.target.value })}>
                <option value="">— device —</option>
                {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
              </select>
              <select className={inputCls} value={newPatch.category} onChange={(e) => setNewPatch({ ...newPatch, category: e.target.value })}>
                {["os", "third_party", "security", "other"].map((c) => <option key={c} value={c}>{c.replace("_", " ")}</option>)}
              </select>
              <select className={inputCls} value={newPatch.severity} onChange={(e) => setNewPatch({ ...newPatch, severity: e.target.value })}>
                {["critical", "important", "moderate", "low"].map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
              <button className="ops-button primary" onClick={() => runAction(async () => {
                await api(`/v1/patches`, { method: "POST", body: JSON.stringify({ org_id: orgId, ...newPatch, device_id: Number(newPatch.device_id) }) });
                setNewPatch({ name: "", device_id: "", category: "security", severity: "moderate", available_version: "" });
                loadPatches();
              }, "Patch registered.")}>Register patch</button>
            </div>
          </>
        )}
            {view === "enclaves" && (
          <>
            <div className="grid md:grid-cols-2 gap-4">
              <div className="card p-4">
                <h2 className="font-semibold mb-3">Provision secure workspace</h2>
                <p className="text-xs text-slate-500 mb-3">Company-controlled encrypted enclave on any Mac/PC. Work data runs under IT policy + DLP; personal apps stay private (BYOD, no VDI).</p>
                <div className="grid gap-2">
                  <input className={inputCls} placeholder="Workspace name" value={newEnclave.name} onChange={(e) => setNewEnclave({ ...newEnclave, name: e.target.value })} />
                  <select className={inputCls} value={newEnclave.device_id} onChange={(e) => setNewEnclave({ ...newEnclave, device_id: e.target.value })}>
                    <option value="">— device —</option>
                    {devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}
                  </select>
                  <select className={inputCls} value={newEnclave.policy_id} onChange={(e) => setNewEnclave({ ...newEnclave, policy_id: e.target.value })}>
                    <option value="">— policy (optional) —</option>
                    {enclavePolicies.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                  <button className="btn-primary px-3 py-2 rounded text-sm font-semibold" onClick={() => runAction(async () => {
                    const j = await api(`/v1/enclaves`, { method: "POST", body: JSON.stringify({ org_id: orgId, name: newEnclave.name, device_id: Number(newEnclave.device_id), policy_id: Number(newEnclave.policy_id) || null }) });
                    setEnclaveKey(j.enclave_key);
                    loadEnclaves();
                  }, "Secure workspace provisioned.")}>Provision workspace</button>
                  {enclaveKey && <div className="code-block break-all">Enclave key (shown once — store it with the agent): <code>{enclaveKey}</code></div>}
                </div>
              </div>
              <div className="card p-4">
                <h2 className="font-semibold mb-3">DLP scan</h2>
                <p className="text-xs text-slate-500 mb-3">Paste content to detect sensitive data (SSN, cards, API keys) before it leaves the enclave.</p>
                <input className={inputCls} placeholder="Paste content to scan…" value={dlpScan.text} onChange={(e) => setDlpScan({ ...dlpScan, text: e.target.value })} />
                <button className="btn-ghost px-3 py-2 rounded text-sm mt-2" onClick={() => runAction(async () => { setDlpScan({ ...dlpScan, result: await api(`/v1/enclaves/scan`, { method: "POST", body: JSON.stringify({ text: dlpScan.text }) }) }); })}>Scan</button>
                {dlpScan.result && <pre className="text-xs text-slate-400 mt-2 bg-slate-950 rounded p-2 break-all">{JSON.stringify(dlpScan.result, null, 2)}</pre>}
              </div>
            </div>
            <div className="card p-4">
              <h2 className="font-semibold mb-3">IT policies (DLP)</h2>
              <div className="grid md:grid-cols-4 gap-2">
                <input className={inputCls} placeholder="Policy name" value={newPolicy.name} onChange={(e) => setNewPolicy({ ...newPolicy, name: e.target.value })} />
                <input className={inputCls} placeholder='blocked apps JSON ["dropbox"]' value={newPolicy.blocked_apps} onChange={(e) => setNewPolicy({ ...newPolicy, blocked_apps: e.target.value })} />
                <input className={inputCls} placeholder='network allowlist JSON ["acme.com"]' value={newPolicy.network_allowlist} onChange={(e) => setNewPolicy({ ...newPolicy, network_allowlist: e.target.value })} />
                <button className="btn-primary px-3 py-2 rounded text-sm" onClick={() => runAction(async () => {
                  await api(`/v1/enclaves/policies?org_id=${orgId}`, { method: "POST", body: JSON.stringify({ ...newPolicy, allowed_apps: "[]", blocked_apps: newPolicy.blocked_apps || "[]", network_allowlist: newPolicy.network_allowlist || "[]", dlp_rules: "{}", clipboard_enabled: false, watermark_enabled: true, ai_governed: true }) });
                  setNewPolicy({ name: "", blocked_apps: "", network_allowlist: "" });
                  loadEnclaves();
                }, "IT policy created.")}>Create policy</button>
              </div>
              <div className="mt-3 text-xs text-slate-400">
                {enclavePolicies.map((p) => <div key={p.id} className="py-1 flex justify-between"><span>{p.name}</span><span className="text-slate-500">apps {safeJsonParse(p.blocked_apps, []).length} blocked · network {safeJsonParse(p.network_allowlist, []).length} allow · AI {p.ai_governed ? "governed" : "open"}</span></div>)}
                {enclavePolicies.length === 0 && <p className="text-slate-500">No policies yet.</p>}
              </div>
            </div>
            <Table head={["ID", "Workspace", "Device", "Policy", "Status", "Actions"]}>
              {enclaves.map((e) => (
                <tr key={e.id}>
                  <td className="px-4 py-3 text-slate-500">#{e.id}</td>
                  <td className="px-4 py-3">{e.name}</td>
                  <td className="px-4 py-3">{e.device_id}</td>
                  <td className="px-4 py-3">{e.policy_id || "—"}</td>
                  <td className="px-4 py-3"><HealthPill status={e.status} /></td>
                  <td className="px-4 py-3 flex gap-2 text-xs">
                    {e.status !== "suspended" && <button className="text-amber-400 hover:underline" onClick={() => runAction(async () => { await api(`/v1/enclaves/${e.id}`, { method: "PATCH", body: JSON.stringify({ status: "suspended" }) }); loadEnclaves(); })}>Suspend</button>}
                    {e.status === "suspended" && <button className="ops-link" onClick={() => runAction(async () => { await api(`/v1/enclaves/${e.id}`, { method: "PATCH", body: JSON.stringify({ status: "active" }) }); loadEnclaves(); })}>Resume</button>}
                  </td>
                </tr>
              ))}
            </Table>
          </>
        )}
        </>}
      </main>
        </div>
      </div>
    </div>
  );
}
