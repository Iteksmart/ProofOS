import React, { useEffect, useId, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

export function askConfirm(description, { title = "Please confirm", confirmLabel = "Confirm", danger = false } = {}) {
  return new Promise((resolve) => {
    const host = document.body.appendChild(document.createElement("div"));
    const root = createRoot(host);
    let answer = false;
    const close = () => { setTimeout(() => { root.unmount(); host.remove(); }, 0); resolve(answer); };
    root.render(<ConfirmDialog title={title} description={description} confirmLabel={confirmLabel} pendingLabel="Working…"
      danger={danger} onConfirm={() => { answer = true; }} onClose={close} />);
  });
}

export default function ConfirmDialog({ title, description, confirmLabel, pendingLabel, danger, onConfirm, onClose }) {
  const dialog = useRef(null);
  const cancel = useRef(null);
  const titleId = useId();
  const descriptionId = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const modal = dialog.current;
    modal.showModal();
    cancel.current.focus();
    return () => modal.close();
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

  return (
    <dialog ref={dialog} className="confirm-dialog" aria-labelledby={titleId} aria-describedby={descriptionId}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <h2 id={titleId} className="ops-section-title">{title}</h2>
      <p id={descriptionId} className="ops-muted">{description}</p>
      {error && <p role="alert" className="confirm-error">{error}</p>}
      <div className="ops-head-actions">
        <button type="button" ref={cancel} className="ops-button" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="button" className={`ops-button ${danger ? "danger" : "primary"}`} disabled={busy} onClick={confirm}>
          {busy ? pendingLabel : confirmLabel}
        </button>
      </div>
    </dialog>
  );
}
