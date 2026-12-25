import UpdateNotice from "./UpdateNotice.jsx";
import React from "react";
import ReactDOM from "react-dom/client";
import { page } from "./loadPage.jsx";
import "./index.css";

// Someone opening a report, a proof link or the client portal downloads only that page, not the whole console.
const only = { background: false };
const App = page(() => import("./App"), "default", only);
const PortalApp = page(() => import("./Assurance"), "PortalApp", only);
const HelpPage = page(() => import("./HelpPage.jsx"), "default", only);
const ReportView = page(() => import("./ReportView"), "default", only);
const VerifyPage = page(() => import("./VerifyPage.jsx"), "default", only);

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
