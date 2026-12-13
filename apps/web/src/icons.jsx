import React from "react";

/* One line-icon set for the whole console (24px grid, stroked). */
export const ICONS = {
  playbooks: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z M9 9h6 M9 13h6",
  migrate: "M12 3v12 M7 10l5 5 5-5 M5 19h14",
  defence: "M12 3l8 3v5c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6z M12 8v5 M12 16h.01",
  power: "M12 3v9 M6.3 6.3a8 8 0 1 0 11.4 0",
  continuum: "M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z M8.5 12.5l2.5 2.5 4.5-5",
  network: "M9 3h6v5H9z M12 8v4 M5 12h14 M5 12v4 M12 12v4 M19 12v4 M3 16h4v5H3z M10 16h4v5h-4z M17 16h4v5h-4z",
  storage: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6 M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  backups: "M3 12a9 9 0 1 0 3-6.7L3 8 M3 3v5h5 M12 7v5l3 2",
  autofix: "M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.4-.6-.6-2.4z M19 2v3 M17.5 3.5h3",
  vybe: "M12 3l1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8z M19 14l.9 2.1L22 17l-2.1.9L19 20l-.9-2.1L16 17l2.1-.9z M5 15l.6 1.4L7 17l-1.4.6L5 19l-.6-1.4L3 17l1.4-.6z",
  sales: "M3 17l6-6 4 4 8-8 M15 7h6v6",
  accessmap: "M6 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M18 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M18 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M8.7 7l6.6-1.5 M8.4 8.2l7.4 8",
  dash: "M4 4h7v7H4z M13 4h7v4h-7z M13 11h7v9h-7z M4 14h7v6H4z",
  analytics: "M3 20h18 M7 20v-9 M12 20V5 M17 20v-6",
  devices: "M3 5h18v11H3z M8 20h8 M12 16v4",
  inventory: "M4 7l8-4 8 4v10l-8 4-8-4z M4 7l8 4 8-4 M12 11v10",
  integrations: "M8 3v5 M16 3v5 M6 8h12v3a6 6 0 0 1-12 0z M12 17v4",
  reports: "M5 3h10l4 4v14H5z M14 3v5h5 M9 17v-3 M12 17v-6 M15 17v-4",
  monitor: "M3 12h4l3-8 4 16 3-8h4",
  alerts: "M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9 M13.73 21a2 2 0 0 1-3.46 0",
  topology: "M9 4h6v5H9z M3 15h6v5H3z M15 15h6v5h-6z M12 9v3 M6 15v-3h12v3",
  software: "M4 7l8-4 8 4v10l-8 4-8-4z M4 7l8 4 8-4 M12 11v10",
  dashboards: "M4 4h7v7H4z M13 4h7v4h-7z M13 10h7v10h-7z M4 13h7v7H4z",
  telemetry: "M4 6h16 M4 12h11 M4 18h7 M17 15l4 3-4 3",
  access: "M8 15a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M12 11h9 M17 11v3 M20 11v2",
  tickets: "M4 7h16v3a2 2 0 0 0 0 4v3H4v-3a2 2 0 0 0 0-4z M14 7v10",
  scripts: "M4 5h16v14H4z M8 10l3 2-3 2 M13 14h3",
  automations: "M13 3 5 14h6l-1 7 8-11h-6z",
  vms: "M12 3 3 8l9 5 9-5z M3 12l9 5 9-5 M3 16l9 5 9-5",
  patches: "M12 3v12 M7 10l5 5 5-5 M4 20h16",
  posture: "M12 3 4 6v6c0 4.4 3.4 7.6 8 9 4.6-1.4 8-4.6 8-9V6z M9 12l2 2 4-4",
  agents: "M7 7h10v10H7z M10 3v4 M14 3v4 M10 17v4 M14 17v4 M3 10h4 M3 14h4 M17 10h4 M17 14h4",
  vulnerabilities: "M12 3 4 6v6c0 4.4 3.4 7.6 8 9 4.6-1.4 8-4.6 8-9V6z M12 8v5 M12 16h.01",
  proof: "M12 3 5 6v6c0 4.4 3 7.6 7 9 4-1.4 7-4.6 7-9V6z M9 12l2 2 4-4",
  audit: "M9 4h6v3H9z M7 5H5v16h14V5h-2 M9 14l2 2 4-4",
  changes: "M4 8h13 M14 5l3 3-3 3 M20 16H7 M10 13l-3 3 3 3",
  vault: "M6 11h12v9H6z M9 11V8a3 3 0 0 1 6 0v3",
  enclaves: "M3 5h18v14H3z M3 9h18 M9 14h6",
  knowledge: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z M5 17a3 3 0 0 1 3-3h11",
  cmdb: "M5 6c0-1.7 3.1-3 7-3s7 1.3 7 3-3.1 3-7 3-7-1.3-7-3z M5 6v12c0 1.7 3.1 3 7 3s7-1.3 7-3V6 M5 12c0 1.7 3.1 3 7 3s7-1.3 7-3",
  time: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z M12 7v5l3 2",
  onboarding: "M5 21V4 M5 4h12l-2 4 2 4H5",
  consulting: "M3 8h18v12H3z M9 8V5h6v3 M3 13h18",
  customers: "M4 21V7l8-4 8 4v14 M9 21v-5h6v5 M8 10h2 M14 10h2 M8 13h2 M14 13h2",
  billing: "M5 3h14v18l-3-2-2 2-2-2-2 2-2-2-3 2z M9 8h6 M9 12h6 M9 16h3",
  ai: "M11 3l1.9 5.1L18 10l-5.1 1.9L11 17l-1.9-5.1L4 10l5.1-1.9z M18 15v5 M15.5 17.5h5",
  admin: "M4 7h10 M18 7h2 M14 5v4 M4 17h4 M12 17h8 M8 15v4",
  itechsmart: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1 M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  sun: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M12 2v2 M12 20v2 M2 12h2 M20 12h2 M4.9 4.9l1.4 1.4 M17.7 17.7l1.4 1.4 M4.9 19.1l1.4-1.4 M17.7 6.3l1.4-1.4",
  moon: "M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z",
  refresh: "M20 11a8 8 0 0 0-14.3-4.3L4 9 M4 4v5h5 M4 13a8 8 0 0 0 14.3 4.3L20 15 M20 20v-5h-5",
  search: "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14z M15 15l6 6",
  logout: "M9 4H5v16h4 M16 8l4 4-4 4 M20 12H10",
};

export function Icon({ name, size = 16 }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={ICONS[name]} />
    </svg>
  );
}
