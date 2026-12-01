import { useEffect, useState } from "react";
import { Database, Lock, RefreshCw, Server } from "lucide-react";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";

export default function App() {
  const [health, setHealth] = useState({ loading: true, data: null, error: null });

  const checkHealth = async () => {
    setHealth({ loading: true, data: null, error: null });
    try {
      const response = await fetch(`${API_BASE_URL}/api/health`);
      const data = await response.json();
      setHealth({ loading: false, data, error: response.ok ? null : data.detail || "Degraded" });
    } catch (err) {
      setHealth({ loading: false, data: null, error: err.message || "Backend unreachable" });
    }
  };

  useEffect(() => {
    checkHealth();
  }, []);

  const isHealthy = health.data?.status === "ok" && health.data?.database === "connected";

  return (
    <main className="min-h-screen flex items-center justify-center p-6">
      <div className="w-full max-w-lg rounded-2xl border border-slate-800 bg-slate-900/80 p-8 shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="rounded-xl bg-indigo-500/20 p-3 text-indigo-400">
            <Lock className="h-6 w-6" />
          </div>
          <div>
            <h1 className="text-xl font-semibold text-white">Air PIN Gesture Lock</h1>
            <p className="text-sm text-slate-400">IoT Web Dashboard &amp; FastAPI Workspace</p>
          </div>
        </div>

        <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 text-slate-300">
              <Server className="h-4 w-4 text-slate-400" />
              Backend API ({API_BASE_URL})
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                health.loading
                  ? "bg-slate-800 text-slate-300"
                  : health.data
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-rose-500/20 text-rose-300"
              }`}
            >
              {health.loading ? "Checking..." : health.data ? "Reachable" : "Offline"}
            </span>
          </div>

          <div className="flex items-center justify-between text-sm">
            <span className="flex items-center gap-2 text-slate-300">
              <Database className="h-4 w-4 text-slate-400" />
              PostgreSQL
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${
                health.loading
                  ? "bg-slate-800 text-slate-300"
                  : isHealthy
                    ? "bg-emerald-500/20 text-emerald-300"
                    : "bg-amber-500/20 text-amber-300"
              }`}
            >
              {health.loading
                ? "Checking..."
                : health.data?.database === "connected"
                  ? "Connected"
                  : "Disconnected"}
            </span>
          </div>

          {health.error && (
            <p className="pt-1 text-xs text-rose-400">
              Error: {health.error}
            </p>
          )}
        </div>

        <button
          type="button"
          onClick={checkHealth}
          disabled={health.loading}
          className="mt-6 flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-indigo-500 disabled:opacity-50 cursor-pointer"
        >
          <RefreshCw className={`h-4 w-4 ${health.loading ? "animate-spin" : ""}`} />
          Recheck Connection
        </button>
      </div>
    </main>
  );
}
