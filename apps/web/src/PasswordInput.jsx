import React, { useState } from "react";

// A password box with an eye to check what was typed. It only ever shows what is in the box:
// stored secrets are never sent back to the browser.
export default function PasswordInput({ type = "password", ...props }) {
  const [shown, setShown] = useState(false);
  if (type !== "password") return <input type={type} {...props} />;
  return (
    <span className="password-box">
      <input {...props} type={shown ? "text" : "password"} />
      <button type="button" className="password-eye" aria-label={shown ? "Hide typed characters" : "Show typed characters"} aria-pressed={shown}
        title={shown ? "Hide" : "Show"} onClick={() => setShown(!shown)}>
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" />{shown && <path d="M4 20 20 4" />}
        </svg>
      </button>
    </span>
  );
}
