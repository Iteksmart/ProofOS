import ReportView from "./ReportView";
import UpdateNotice from "./UpdateNotice.jsx";
import VerifyPage from "./VerifyPage.jsx";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { PortalApp } from "./Assurance";
import HelpPage from "./HelpPage.jsx";
import "./index.css";

class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div className="min-h-screen bg-slate-950 text-slate-100 flex items-center justify-center p-6">
          <div className="bg-slate-900 border border-slate-800 p-6 rounded-2xl max-w-md">
            <h1 className="text-xl font-bold text-red-400">Something went wrong</h1>
            <p className="text-sm text-slate-400 mt-2 break-all">{String(this.state.error)}</p>
            <button
              className="mt-4 bg-emerald-600 hover:bg-emerald-500 px-3 py-2 rounded text-sm font-semibold"
              onClick={() => window.location.reload()}
            >
              Reload
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <ErrorBoundary>
      {window.location.pathname.startsWith("/verify/") ? <VerifyPage apiBase={import.meta.env.VITE_API_URL ?? "http://localhost:8000"} id={window.location.pathname.slice(8)} /> : window.location.pathname === "/help" ? <HelpPage apiBase={import.meta.env.VITE_API_URL ?? "http://localhost:8000"} /> : window.location.pathname === "/report" ? <ReportView apiBase={import.meta.env.VITE_API_URL ?? "http://localhost:8000"} /> : window.location.pathname === "/portal" ? <PortalApp apiBase={import.meta.env.VITE_API_URL ?? "http://localhost:8000"} /> : <App />}
      <UpdateNotice />
    </ErrorBoundary>
  </React.StrictMode>
);

// Phone app: notifications and an offline notice (no data is cached).
if ("serviceWorker" in navigator && window.location.protocol === "https:") {
  window.addEventListener("load", () => { navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {}); });
}
