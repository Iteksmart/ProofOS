// What a patch row says about its install, in words a technician can act on.
export function patchOutcome(p) {
  if (p.status === "failed") return p.verification === "still_offered"
    ? { label: "Failed: still needed after install", tone: "bad" }
    : { label: "Install failed", tone: "bad" };
  if (p.status === "installed") {
    if (p.verification === "confirmed") return { label: "Installed, confirmed by rescan", tone: "good" };
    if (p.verification === "reboot_pending") return { label: "Restart needed to finish", tone: "warn" };
    if (p.verification === "awaiting_rescan") return { label: "Installed, waiting for rescan", tone: "warn" };
    return { label: "Installed", tone: "good" };
  }
  if (p.status === "deploying") return { label: "Installing", tone: "warn" };
  if (p.status === "pending") return { label: "Not installed", tone: "neutral" };
  return { label: p.status, tone: "neutral" };
}

export const needsFollowUp = (p) => p.status === "installed" && ["awaiting_rescan", "reboot_pending"].includes(p.verification);
