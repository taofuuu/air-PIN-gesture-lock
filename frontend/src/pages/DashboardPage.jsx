import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Cpu,
  Globe,
  Loader2,
  Lock,
  LockOpen,
  RefreshCw,
  Wand2,
  Wifi,
  WifiOff,
} from "lucide-react";

import { useAuth } from "../context/AuthContext";
import { api, getEventsWsUrl } from "../lib/api";

function formatTimestamp(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function eventLabel(eventType) {
  switch (eventType) {
    case "REMOTE_OPEN":
      return "Remote Unlock";
    case "UNLOCK_OK":
      return "Wand Unlock OK";
    case "UNLOCK_FAIL":
      return "Wand Unlock Failed";
    default:
      return eventType;
  }
}

export default function DashboardPage() {
  const { user } = useAuth();

  const [lockStatus, setLockStatus] = useState({
    device_online: false,
    door_state: "locked",
    last_updated: null,
  });
  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [unlocking, setUnlocking] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [toast, setToast] = useState(null); // { type: 'success' | 'warn' | 'error', text }
  const toastTimerRef = useRef(null);

  const showToast = useCallback((type, text) => {
    setToast({ type, text });
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
    toastTimerRef.current = setTimeout(() => setToast(null), 4500);
  }, []);

  const fetchDashboardData = useCallback(async () => {
    setLoading(true);
    try {
      const [statusData, logsData] = await Promise.all([
        api.getLockStatus(),
        api.getLockLogs(50),
      ]);
      setLockStatus(statusData);
      setLogs(logsData);
    } catch (err) {
      showToast("error", err.message || "Failed to load dashboard data");
    } finally {
      setLoading(false);
    }
  }, [showToast]);

  useEffect(() => {
    fetchDashboardData();
  }, [fetchDashboardData]);

  // Live WebSocket subscription with auto-reconnect
  useEffect(() => {
    let ws = null;
    let reconnectTimer = null;
    let closedByEffect = false;

    const connect = () => {
      if (closedByEffect) return;
      ws = new WebSocket(getEventsWsUrl());

      ws.onopen = () => setWsConnected(true);

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "device_status") {
            setLockStatus((prev) => ({
              device_online:
                typeof msg.device_online === "boolean" ? msg.device_online : prev.device_online,
              door_state: msg.door_state || prev.door_state,
              last_updated: msg.last_updated || msg.timestamp || new Date().toISOString(),
            }));
          } else if (msg.type === "unlock_event" && msg.id != null) {
            const visibleToUser = user?.role === "admin" || msg.user_id === user?.id;
            if (!visibleToUser) return;
            setLogs((prev) => {
              if (prev.some((row) => row.id === msg.id)) return prev;
              return [
                {
                  id: msg.id,
                  user_id: msg.user_id ?? null,
                  username: msg.username ?? null,
                  event_type: msg.event_type,
                  source: msg.source,
                  success: Boolean(msg.success),
                  created_at: msg.created_at || msg.timestamp || new Date().toISOString(),
                },
                ...prev,
              ].slice(0, 50);
            });
          }
        } catch {
          // Ignore malformed frames
        }
      };

      ws.onclose = (event) => {
        setWsConnected(false);
        if (!closedByEffect && event.code !== 1008) {
          reconnectTimer = setTimeout(connect, 3000);
        }
      };

      ws.onerror = () => {
        ws?.close();
      };
    };

    connect();

    return () => {
      closedByEffect = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
      ws?.close();
    };
  }, [user?.id, user?.role]);

  const handleRemoteUnlock = async () => {
    setUnlocking(true);
    try {
      const res = await api.remoteUnlock();
      setLockStatus({
        device_online: res.device_online,
        door_state: res.door_state,
        last_updated: res.log?.created_at || new Date().toISOString(),
      });
      if (res.log) {
        setLogs((prev) => {
          if (prev.some((row) => row.id === res.log.id)) return prev;
          return [res.log, ...prev].slice(0, 50);
        });
      }
      if (!res.device_online) {
        showToast("warn", "OPEN command sent, but ESP32-S3 is currently Offline.");
      } else {
        showToast("success", "Unlock command (OPEN) sent to the door lock.");
      }
    } catch (err) {
      showToast("error", err.message || "Remote unlock failed");
    } finally {
      setUnlocking(false);
    }
  };

  const isUnlocked = lockStatus.door_state === "unlocked";

  return (
    <div className="space-y-6">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Lock Dashboard</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
            Live ESP32-S3 telemetry, remote solenoid control, and access audit log.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <span
            className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium"
            style={{
              backgroundColor: "var(--surface)",
              border: "1px solid var(--border)",
              color: wsConnected ? "var(--success)" : "var(--text-subtle)",
            }}
          >
            <Activity className="h-3.5 w-3.5" />
            {wsConnected ? "Live Stream" : "Reconnecting..."}
          </span>

          <button
            type="button"
            onClick={fetchDashboardData}
            disabled={loading}
            className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Toast Feedback */}
      {toast && (
        <div
          className="flex items-center gap-2.5 rounded-lg px-4 py-3 text-xs font-medium"
          style={{
            backgroundColor:
              toast.type === "success"
                ? "var(--success-soft)"
                : toast.type === "warn"
                  ? "var(--warn-soft)"
                  : "var(--danger-soft)",
            color:
              toast.type === "success"
                ? "var(--success)"
                : toast.type === "warn"
                  ? "var(--warn)"
                  : "var(--danger)",
          }}
        >
          {toast.type === "success" ? (
            <CheckCircle2 className="h-4 w-4 shrink-0" />
          ) : (
            <AlertCircle className="h-4 w-4 shrink-0" />
          )}
          <span>{toast.text}</span>
        </div>
      )}

      {/* Status + Control Grid */}
      <div className="grid gap-4 md:grid-cols-3">
        {/* ESP32 Status */}
        <div className="card p-5 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              ESP32-S3 Bridge
            </span>
            {lockStatus.device_online ? (
              <Wifi className="h-4 w-4" style={{ color: "var(--success)" }} />
            ) : (
              <WifiOff className="h-4 w-4" style={{ color: "var(--danger)" }} />
            )}
          </div>

          <div className="mt-4 flex items-center gap-2.5">
            <span
              className="h-2.5 w-2.5 rounded-full"
              style={{
                backgroundColor: lockStatus.device_online ? "var(--success)" : "var(--danger)",
              }}
            />
            <span className="text-2xl font-semibold tracking-tight">
              {lockStatus.device_online ? "Online" : "Offline"}
            </span>
          </div>

          <p className="mt-3 text-xs" style={{ color: "var(--text-subtle)" }}>
            MQTT heartbeat via <span className="font-mono">wand/status</span>
          </p>
        </div>

        {/* Door Lock State */}
        <div className="card p-5 flex flex-col justify-between">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              Door Solenoid
            </span>
            {isUnlocked ? (
              <LockOpen className="h-4 w-4" style={{ color: "var(--accent)" }} />
            ) : (
              <Lock className="h-4 w-4" style={{ color: "var(--text-muted)" }} />
            )}
          </div>

          <div className="mt-4 flex items-center gap-2.5">
            <span
              className="rounded-md px-2.5 py-1 text-lg font-semibold tracking-tight"
              style={{
                backgroundColor: isUnlocked ? "var(--accent-soft)" : "var(--surface-2)",
                color: isUnlocked ? "var(--accent)" : "var(--text)",
              }}
            >
              {isUnlocked ? "Unlocked" : "Locked"}
            </span>
          </div>

          <p className="mt-3 font-mono text-xs" style={{ color: "var(--text-subtle)" }}>
            Updated: {formatTimestamp(lockStatus.last_updated)}
          </p>
        </div>

        {/* Remote Unlock Action */}
        <div className="card p-5 flex flex-col justify-between">
          <div>
            <span className="text-xs font-medium uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
              Remote Control
            </span>
            <p className="mt-2 text-xs" style={{ color: "var(--text-muted)" }}>
              Publishes <span className="font-mono">OPEN</span> to ESP32-S3 over MQTT to energize the relay.
            </p>
          </div>

          <div className="mt-4 space-y-2">
            <button
              type="button"
              onClick={handleRemoteUnlock}
              disabled={unlocking}
              className="btn-primary flex w-full items-center justify-center gap-2 px-4 py-2.5 text-sm cursor-pointer"
            >
              {unlocking ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <LockOpen className="h-4 w-4" />
              )}
              {unlocking ? "Sending OPEN..." : "Remote Unlock"}
            </button>

            {!lockStatus.device_online && (
              <p className="text-[11px]" style={{ color: "var(--warn)" }}>
                ESP32 appears offline — command will still be logged and published.
              </p>
            )}
          </div>
        </div>
      </div>

      {/* Wand Gesture PIN status bar */}
      <div className="card flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
        <div className="flex items-center gap-2.5 text-sm">
          <Wand2 className="h-4 w-4 shrink-0" style={{ color: "var(--accent)" }} />
          <span className="font-medium">My Wand Gesture PIN:</span>
          <span
            className="rounded-full px-2.5 py-0.5 text-xs font-medium"
            style={{
              backgroundColor: user?.has_wand_pin ? "var(--success-soft)" : "var(--surface-2)",
              color: user?.has_wand_pin ? "var(--success)" : "var(--text-muted)",
            }}
          >
            {user?.has_wand_pin
              ? `Saved (${user.wand_pin_length} ${user.wand_pin_length === 1 ? "gesture" : "gestures"} · not yet synced to lock)`
              : "Not saved yet"}
          </span>
        </div>
        <Link to="/profile" className="btn-outline px-3 py-1.5 text-xs">
          {user?.has_wand_pin ? "Update Wand PIN" : "Record Wand PIN"}
        </Link>
      </div>

      {/* Unlock History Logs Table */}
      <section className="card overflow-hidden">
        <div
          className="flex flex-wrap items-center justify-between gap-2 px-5 py-4"
          style={{ borderBottom: "1px solid var(--border)" }}
        >
          <div>
            <h2 className="text-sm font-semibold">Unlock History Logs</h2>
            <p className="text-xs" style={{ color: "var(--text-muted)" }}>
              {user?.role === "admin"
                ? "Showing all web and hardware lock events across the system (Admin view)."
                : "Showing your personal unlock history."}
            </p>
          </div>
          <span className="font-mono text-xs" style={{ color: "var(--text-subtle)" }}>
            {logs.length} records
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr
                className="text-xs uppercase tracking-wider"
                style={{
                  backgroundColor: "var(--surface-2)",
                  color: "var(--text-muted)",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                <th className="px-5 py-3 font-medium">Timestamp</th>
                <th className="px-5 py-3 font-medium">Event</th>
                <th className="px-5 py-3 font-medium">Source</th>
                <th className="px-5 py-3 font-medium">User</th>
                <th className="px-5 py-3 text-right font-medium">Result</th>
              </tr>
            </thead>
            <tbody className="divide-y" style={{ borderColor: "var(--border)" }}>
              {loading ? (
                <tr>
                  <td colSpan={5} className="px-5 py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                    Loading unlock logs...
                  </td>
                </tr>
              ) : logs.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-5 py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                    No unlock events recorded yet.
                  </td>
                </tr>
              ) : (
                logs.map((row) => (
                  <tr key={row.id} style={{ borderColor: "var(--border)" }}>
                    <td className="px-5 py-3 font-mono text-xs whitespace-nowrap" style={{ color: "var(--text-muted)" }}>
                      {formatTimestamp(row.created_at)}
                    </td>
                    <td className="px-5 py-3 font-medium">{eventLabel(row.event_type)}</td>
                    <td className="px-5 py-3">
                      <span
                        className="inline-flex items-center gap-1 rounded px-2 py-0.5 font-mono text-xs"
                        style={{ backgroundColor: "var(--surface-2)", color: "var(--text-muted)" }}
                      >
                        {row.source === "WEB" ? (
                          <Globe className="h-3 w-3" />
                        ) : (
                          <Cpu className="h-3 w-3" />
                        )}
                        {row.source}
                      </span>
                    </td>
                    <td className="px-5 py-3 text-xs" style={{ color: "var(--text-muted)" }}>
                      {row.username || (row.source === "HARDWARE" ? "Wand / STM32" : "Deleted user")}
                    </td>
                    <td className="px-5 py-3 text-right">
                      <span
                        className="inline-block rounded-full px-2.5 py-0.5 text-xs font-medium"
                        style={{
                          backgroundColor: row.success ? "var(--success-soft)" : "var(--danger-soft)",
                          color: row.success ? "var(--success)" : "var(--danger)",
                        }}
                      >
                        {row.success ? "Success" : "Failed"}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
