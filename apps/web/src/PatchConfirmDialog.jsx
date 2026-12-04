import React, { useEffect, useId, useRef, useState } from "react";

const DEFAULT_ROLLBACK = "No automatic rollback. A failed install leaves the current package version in place; no automatic reboot is scheduled.";

const VERBS = {
  approve: { title: "Approve", confirm: "Yes, approve", pending: "Approving…", danger: false },
  deploy: { title: "Deploy", confirm: "Yes, deploy now", pending: "Queueing…", danger: true },
  defer: { title: "Defer", confirm: "Yes, defer", pending: "Deferring…", danger: false },
  reject: { title: "Reject", confirm: "Yes, reject", pending: "Rejecting…", danger: true },
};

function versionChange(patch) {
  return `${patch.current_version || "?"} → ${patch.available_version || "latest"}`;
}

function warning(action, single) {
  if (action === "deploy") {
    return single
      ? "Deploying queues an agent run immediately. The patch is only marked installed after the endpoint reports success."
      : "Deploying queues one agent run per endpoint immediately. Patches are only marked installed after each endpoint reports success.";
  }
  if (action === "approve") {
    return "Approval alone does not install anything. The patch waits until you click Deploy now or a maintenance window runs.";
  }
  if (action === "defer") return "Deferring holds these patches out of automatic deployment until they are reviewed again.";
  return "Rejecting blocks deployment until the approval decision is changed.";
}

export default function PatchConfirmDialog({ action = "deploy", patches = [], devices = [], device = null, onConfirm, onClose }) {
  const dialog = useRef(null);
  const cancel = useRef(null);
  const titleId = useId();
  const descriptionId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const verb = VERBS[action] || VERBS.deploy;
  const list = patches;
  const single = list.length === 1 ? list[0] : null;
  const endpointOf = (patch) => (device && device.id === patch.device_id ? device : devices.find((d) => d.id === patch.device_id));
  const endpointLabel = (patch) => {
    const endpoint = endpointOf(patch);
    return `${endpoint?.hostname || `endpoint #${patch.device_id}`} (#${patch.device_id})`;
  };

  useEffect(() => {
    const modal = dialog.current;
    if (typeof modal?.showModal === "function") modal.showModal();
    else modal?.setAttribute("open", "");
    cancel.current?.focus();
    return () => {
      if (typeof modal?.close === "function") modal.close();
      else modal?.removeAttribute("open");
    };
  }, []);

  async function confirm() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError(e.message || "The action could not be completed. Try again.");
      setBusy(false);
    }
  }

  const title = single
    ? `Confirm ${verb.title} Patch #${single.id}`
    : `Confirm ${verb.title} ${list.length} patch${list.length === 1 ? "" : "es"}`;
  const summary = single
    ? action === "deploy"
      ? `This will deploy patch ${single.name} from ${versionChange(single)} on endpoint ${endpointLabel(single)}.`
      : `This will ${action} patch ${single.name} from ${versionChange(single)} on endpoint ${endpointLabel(single)}.`
    : `This will ${action} the ${list.length} selected patch${list.length === 1 ? "" : "es"} listed below.`;

  return (
    <dialog ref={dialog} className="confirm-dialog patch-confirm-dialog" aria-labelledby={titleId} aria-describedby={descriptionId}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <h2 id={titleId} className="ops-section-title">{title}</h2>
      <p id={descriptionId} className="ops-muted">{summary}</p>
      <div className="patch-confirm-scroll">
        <table className="patch-confirm-details">
          <thead>
            <tr><th>Patch</th><th>Package</th><th>Version</th><th>Endpoint</th><th>Rollback behaviour</th></tr>
          </thead>
          <tbody>
            {list.map((patch) => (
              <tr key={patch.id}>
                <td>#{patch.id}</td>
                <td>{patch.name}</td>
                <td>{versionChange(patch)}</td>
                <td>{endpointLabel(patch)}</td>
                <td>{patch.rollback_behavior || DEFAULT_ROLLBACK}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="patch-confirm-warning" role="note">{warning(action, Boolean(single))}</p>
      {error && <p role="alert" className="confirm-error">{error}</p>}
      <div className="ops-head-actions">
        <button type="button" ref={cancel} className="ops-button" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="button" className={`ops-button ${verb.danger ? "danger" : "primary"}`} disabled={busy} onClick={confirm}>
          {busy ? verb.pending : verb.confirm}
        </button>
      </div>
    </dialog>
  );
}
