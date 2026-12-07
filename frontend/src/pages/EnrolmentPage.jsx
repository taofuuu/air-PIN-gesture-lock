import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  Cpu,
  Info,
  Loader2,
  Lock,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Wand2,
  Wifi,
  WifiOff,
  XCircle,
} from "lucide-react";

import EnrolmentStatusBadge from "../components/EnrolmentStatusBadge";
import { api, getEventsWsUrl, releaseCaptureKeepalive } from "../lib/api";

const CAPTURE_SESSION_KEY = "airpin_active_enrolment_capture";

function formatTimestamp(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

function formatCountdown(ms) {
  if (ms <= 0) return "00:00";
  const totalSec = Math.ceil(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function describeRefusalReason(reason) {
  if (!reason) {
    return "The recording was refused or failed to upload. Hold the wand button firmly and repeat this take.";
  }
  const lower = reason.toLowerCase();
  if (lower.includes("too long")) {
    return "This gesture was too long. Perform a shorter, smooth gesture and repeat this take.";
  }
  if (lower.includes("lead-in") || lower.includes("rows with btn 1")) {
    return "Gesture length was outside the accepted range (too short, too long, or button released mid-gesture). Hold the button steadily through the whole gesture and repeat this take.";
  }
  if (lower.includes("ascii") || lower.includes("seven") || lower.includes("first line")) {
    return "The transfer from the lock was corrupted or malformed. Repeat this take so all five takes are stored cleanly.";
  }
  return `${reason}. Please repeat this take.`;
}

function loadStoredCapture() {
  try {
    const raw = sessionStorage.getItem(CAPTURE_SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.capture_token === "string") {
      return parsed;
    }
  } catch {
    // Ignore storage errors
  }
  return null;
}

function saveStoredCapture(value) {
  try {
    if (value) {
      sessionStorage.setItem(CAPTURE_SESSION_KEY, JSON.stringify(value));
    } else {
      sessionStorage.removeItem(CAPTURE_SESSION_KEY);
    }
  } catch {
    // Ignore storage errors
  }
}

export default function EnrolmentPage() {
  const [details, setDetails] = useState(null);
  const [loading, setLoading] = useState(true);
  const [networkError, setNetworkError] = useState("");
  const [actionError, setActionError] = useState("");
  const [busyNotice, setBusyNotice] = useState("");
  const [starting, setStarting] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);
  const [browserOnline, setBrowserOnline] = useState(
    typeof navigator !== "undefined" ? navigator.onLine : true
  );
  const [captureSession, setCaptureSession] = useState(() => loadStoredCapture());
  const [nowMs, setNowMs] = useState(() => Date.now());

  const captureRef = useRef(captureSession);
  captureRef.current = captureSession;
  const enrollingRef = useRef(false);
  enrollingRef.current = Boolean(details?.enrolling);

  const fetchDetails = useCallback(async ({ silent = false } = {}) => {
    if (!silent) setLoading(true);
    try {
      const data = await api.getEnrolmentDetails();
      setDetails(data);
      setNetworkError("");

      if (!data.enrolling && captureRef.current) {
        saveStoredCapture(null);
        setCaptureSession(null);
      }
      if (!data.wand_busy_by_other) {
        setBusyNotice("");
      }
    } catch (err) {
      if (err?.isNetworkError || err?.status === 0) {
        setNetworkError(err.message || "Cannot reach the backend server.");
      } else {
        setActionError(err.message || "Failed to load enrolment status.");
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchDetails();
  }, [fetchDetails]);

  // Track browser online/offline state
  useEffect(() => {
    const onOnline = () => {
      setBrowserOnline(true);
      fetchDetails({ silent: true });
    };
    const onOffline = () => setBrowserOnline(false);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
    };
  }, [fetchDetails]);

  // Countdown tick while holding the wand
  useEffect(() => {
    if (!details?.enrolling || !details?.expires_at) return undefined;
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [details?.enrolling, details?.expires_at]);

  // Release the wand if the browser tab is closed mid-enrolment
  useEffect(() => {
    const onPageHide = () => {
      if (captureRef.current?.capture_token && enrollingRef.current) {
        releaseCaptureKeepalive(captureRef.current.capture_token);
        saveStoredCapture(null);
      }
    };
    window.addEventListener("pagehide", onPageHide);
    return () => {
      window.removeEventListener("pagehide", onPageHide);
    };
  }, []);

  // Release the wand when navigating away from the Enrolment page mid-enrolment
  useEffect(() => {
    return () => {
      if (captureRef.current?.capture_token && enrollingRef.current) {
        api.stopGestureCapture(captureRef.current.capture_token).catch(() => {});
        saveStoredCapture(null);
      }
    };
  }, []);

  // Live WebSocket subscription for enrolment_take, device_status, and lock_rebuilt events
  useEffect(() => {
    let ws = null;
    let reconnectTimer = null;
    let closedByEffect = false;

    const connect = () => {
      if (closedByEffect) return;
      ws = new WebSocket(getEventsWsUrl());

      ws.onopen = () => {
        setWsConnected(true);
        fetchDetails({ silent: true });
      };

      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "device_status") {
            setDetails((prev) =>
              prev
                ? {
                    ...prev,
                    prerequisites: {
                      ...prev.prerequisites,
                      device_online:
                        typeof msg.device_online === "boolean"
                          ? msg.device_online
                          : prev.prerequisites.device_online,
                    },
                  }
                : prev
            );
          } else if (
            msg.type === "enrolment_take" ||
            msg.type === "enrolment_try" ||
            msg.type === "lock_rebuilt"
          ) {
            fetchDetails({ silent: true });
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
      ws?.close();
    };
  }, [fetchDetails]);

  // Resilient polling fallback while enrolling or waiting for another user to release the wand
  useEffect(() => {
    if (!details?.enrolling && !details?.wand_busy_by_other) return undefined;
    const intervalMs = details?.enrolling ? 3000 : 5000;
    const timer = setInterval(() => {
      fetchDetails({ silent: true });
    }, intervalMs);
    return () => clearInterval(timer);
  }, [details?.enrolling, details?.wand_busy_by_other, fetchDetails]);

  // Detect countdown expiry client-side and refresh backend state
  const remainingMs = useMemo(() => {
    if (!details?.enrolling || !details?.expires_at) return 0;
    return Math.max(0, new Date(details.expires_at).getTime() - nowMs);
  }, [details?.enrolling, details?.expires_at, nowMs]);

  useEffect(() => {
    if (details?.enrolling && details?.expires_at && remainingMs === 0) {
      fetchDetails({ silent: true });
    }
  }, [details?.enrolling, details?.expires_at, remainingMs, fetchDetails]);

  const handleStartEnrolment = async () => {
    setActionError("");
    setBusyNotice("");
    setStarting(true);
    try {
      const res = await api.startEnrolment();
      const stored = {
        capture_token: res.capture_token,
        slot: res.slot,
        expires_at: res.expires_at,
      };
      saveStoredCapture(stored);
      setCaptureSession(stored);
      setNowMs(Date.now());
      await fetchDetails({ silent: true });
    } catch (err) {
      if (err?.status === 409) {
        setBusyNotice(
          "The wand is currently reserved by another enrolment session. Wait for them to finish or for their reservation to expire, then try again."
        );
        fetchDetails({ silent: true });
      } else if (err?.isNetworkError || err?.status === 0) {
        setNetworkError(err.message || "Cannot reach the backend server.");
      } else {
        setActionError(err.message || "Could not reserve the wand for enrolment.");
      }
    } finally {
      setStarting(false);
    }
  };

  const handleCancelEnrolment = async () => {
    setCancelling(true);
    setActionError("");
    try {
      if (
        captureSession?.capture_token &&
        captureSession?.slot === details?.enrolment_slot
      ) {
        await api.stopGestureCapture(captureSession.capture_token);
      } else {
        await api.cancelEnrolment();
      }
      saveStoredCapture(null);
      setCaptureSession(null);
      await fetchDetails({ silent: true });
    } catch (err) {
      setActionError(err.message || "Failed to release the wand reservation.");
    } finally {
      setCancelling(false);
    }
  };

  // ---- Readiness checks: Network, Board, Wand (ADR 0007 / ADR 0009 / #64) ----
  const prereqs = details?.prerequisites;
  const networkMissingReasons = [];
  if (!browserOnline) {
    networkMissingReasons.push("your browser is offline");
  }
  if (networkError) {
    networkMissingReasons.push("the backend API is unreachable");
  }
  if (prereqs && prereqs.mqtt_enabled && !prereqs.mqtt_connected) {
    networkMissingReasons.push("the MQTT broker is disconnected");
  }
  if (prereqs && !prereqs.mqtt_enabled) {
    networkMissingReasons.push("MQTT bridge is disabled on the backend");
  }
  if (prereqs && !prereqs.device_auth_configured) {
    networkMissingReasons.push("the lock HTTPS device token is not configured on the backend");
  }
  const networkReady = browserOnline && !networkError && Boolean(prereqs) && networkMissingReasons.length === 0;

  const boardReady = Boolean(prereqs?.device_online) && !networkError && browserOnline;
  const wandBusyByOther = Boolean(details?.wand_busy_by_other) || Boolean(busyNotice);
  const wandReady = !wandBusyByOther && boardReady && networkReady;

  const missingComponents = [];
  if (!networkReady) {
    missingComponents.push({
      key: "network",
      name: "Network",
      detail:
        networkMissingReasons.length > 0
          ? `Missing network link: ${networkMissingReasons.join("; ")}.`
          : "Checking backend and broker connectivity...",
    });
  }
  if (!boardReady) {
    missingComponents.push({
      key: "board",
      name: "Board (ESP32-S3 & STM32 Lock)",
      detail:
        "The ESP32-S3 bridge is offline (wand/status). Power on the lock board and wait for it to connect to Wi-Fi and MQTT.",
    });
  }
  if (wandBusyByOther) {
    missingComponents.push({
      key: "wand",
      name: "Wand",
      detail:
        "Someone else is currently using the wand for enrolment. Wait until they finish or their reservation expires.",
    });
  } else if (!boardReady) {
    missingComponents.push({
      key: "wand",
      name: "Wand",
      detail:
        "Wand recordings travel through the STM32 and ESP32-S3 board, so the wand cannot upload takes while the board is offline.",
    });
  }

  const isEnrolling = Boolean(details?.enrolling);
  const takes = details?.takes || [];
  const takesRequired = details?.takes_required || 5;
  const recordingsStored = details?.recordings_stored || 0;
  const allTakesStored = isEnrolling && recordingsStored >= takesRequired;

  // The lock reports each hold as it happens (interface 4, TRY lines), before any take is uploaded:
  // "pending" | "recorded" | "again" (no use) | "unlike" (unlike the others). A lock that sends none leaves all pending.
  const tries = details?.tries || [];
  const tryState = (take) => tries[take - 1] || "pending";
  const triesRecorded = Math.max(recordingsStored, tries.filter((s) => s === "recorded").length);
  const progressPct = Math.round((triesRecorded / takesRequired) * 100);

  // Determine the next take to guide the user through (prioritise repeating any refused take)
  const refusedTake = takes.find((t) => t.status === "refused") || null;
  const nextPendingTake =
    takes.find((t) => t.status === "pending" && tryState(t.take) !== "recorded") || null;
  const activeTake = refusedTake || nextPendingTake;
  const activeTryState = activeTake ? tryState(activeTake.take) : "pending";
  const repeatTry = !refusedTake && (activeTryState === "again" || activeTryState === "unlike");
  const needsRepeat = Boolean(refusedTake) || repeatTry;
  const tryResult = details?.try_result || null;

  const canStart =
    !loading &&
    !starting &&
    !isEnrolling &&
    networkReady &&
    boardReady &&
    !wandBusyByOther;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      {/* Page Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Secret Gesture Enrolment</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
            Reserve the wand and perform five consistent takes of your secret gesture so the lock can recognise you.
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
            {wsConnected ? "Live Updates" : "Reconnecting..."}
          </span>

          <button
            type="button"
            onClick={() => fetchDetails()}
            disabled={loading}
            className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* Current Enrolment & Lock Rebuild Status Card */}
      <section className="card p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-sm font-semibold">Your Secret Gesture Status</h2>
              {details ? (
                <EnrolmentStatusBadge
                  enrolled={details.enrolled}
                  lockRebuilt={details.lock_rebuilt}
                />
              ) : (
                <span className="text-xs" style={{ color: "var(--text-subtle)" }}>
                  Loading...
                </span>
              )}
            </div>

            {details?.enrolled ? (
              details.lock_rebuilt ? (
                <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                  Your secret gesture is active and the lock has rebuilt with your recordings
                  {details.lock_rebuilt_at ? ` (${formatTimestamp(details.lock_rebuilt_at)})` : ""}.
                </p>
              ) : (
                <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                  All five takes are saved in the database
                  {details.enrolled_at ? ` (${formatTimestamp(details.enrolled_at)})` : ""}, but the lock has not
                  rebuilt with this gesture yet. It will load your gesture on its next rebuild.
                </p>
              )
            ) : (
              <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                You do not have a secret gesture enrolled yet. Complete five takes below to unlock the door with the wand.
              </p>
            )}
          </div>

          {details?.enrolled && !isEnrolling && (
            <div
              className="rounded-lg px-3 py-2 text-[11px] max-w-xs shrink-0"
              style={{
                backgroundColor: "var(--surface-2)",
                border: "1px solid var(--border)",
                color: "var(--text-muted)",
              }}
            >
              Re-enrolling keeps your current secret gesture working until all five new takes are stored.
            </div>
          )}
        </div>
      </section>

      {/* 3-Part System Readiness (Network, Board, Wand) */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-xs font-semibold uppercase tracking-wider" style={{ color: "var(--text-muted)" }}>
            Enrolment Readiness (Network · Board · Wand)
          </h2>
          <span className="text-[11px]" style={{ color: "var(--text-subtle)" }}>
            All three are required together
          </span>
        </div>

        <div className="grid gap-3 md:grid-cols-3">
          {/* 1. Network */}
          <div className="card p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                1. Network
              </span>
              {networkReady ? (
                <Wifi className="h-4 w-4" style={{ color: "var(--success)" }} />
              ) : (
                <WifiOff className="h-4 w-4" style={{ color: "var(--danger)" }} />
              )}
            </div>
            <p
              className="mt-2 text-sm font-semibold"
              style={{ color: networkReady ? "var(--success)" : "var(--danger)" }}
            >
              {networkReady ? "Connected" : "Missing / Offline"}
            </p>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              {networkReady
                ? wsConnected
                  ? "Backend, MQTT broker, HTTPS upload auth, and live stream ready."
                  : "Backend and MQTT broker ready; live stream reconnecting."
                : networkMissingReasons.length > 0
                  ? `Issue: ${networkMissingReasons.join("; ")}.`
                  : "Checking backend connection..."}
            </p>
          </div>

          {/* 2. Board */}
          <div className="card p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                2. Board (ESP32-S3 & STM32)
              </span>
              <Cpu
                className="h-4 w-4"
                style={{ color: boardReady ? "var(--success)" : "var(--danger)" }}
              />
            </div>
            <p
              className="mt-2 text-sm font-semibold"
              style={{ color: boardReady ? "var(--success)" : "var(--danger)" }}
            >
              {boardReady ? "Online" : "Offline"}
            </p>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              {boardReady
                ? "ESP32-S3 bridge reports online on wand/status."
                : "Board is offline. Power on the lock hardware and wait for Wi-Fi/MQTT."}
            </p>
          </div>

          {/* 3. Wand */}
          <div className="card p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium" style={{ color: "var(--text-muted)" }}>
                3. Wand
              </span>
              <Wand2
                className="h-4 w-4"
                style={{
                  color: isEnrolling
                    ? "var(--accent)"
                    : wandReady
                      ? "var(--success)"
                      : wandBusyByOther
                        ? "var(--warn)"
                        : "var(--danger)",
                }}
              />
            </div>
            <p
              className="mt-2 text-sm font-semibold"
              style={{
                color: isEnrolling
                  ? "var(--accent)"
                  : wandReady
                    ? "var(--success)"
                    : wandBusyByOther
                      ? "var(--warn)"
                      : "var(--danger)",
              }}
            >
              {isEnrolling
                ? "Reserved by you"
                : wandBusyByOther
                  ? "Busy (in use)"
                  : wandReady
                    ? "Available"
                    : "Unavailable"}
            </p>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              {isEnrolling
                ? `Holding the wand for slot #${details.enrolment_slot}.`
                : wandBusyByOther
                  ? "Another user holds the wand right now."
                  : wandReady
                    ? "Wand is free to reserve; ensure the sensor and button are connected to the STM32."
                    : "Needs the board and network online before reserving."}
            </p>
          </div>
        </div>

        {/* Explicit Missing Component Banner */}
        {!loading && missingComponents.length > 0 && !isEnrolling && (
          <div
            className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
            style={{
              backgroundColor: wandBusyByOther && networkReady && boardReady ? "var(--warn-soft)" : "var(--danger-soft)",
              color: wandBusyByOther && networkReady && boardReady ? "var(--warn)" : "var(--danger)",
              border: `1px solid ${
                wandBusyByOther && networkReady && boardReady
                  ? "rgba(245, 158, 11, 0.35)"
                  : "rgba(239, 68, 68, 0.35)"
              }`,
            }}
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="space-y-1">
              <p className="font-semibold">
                Cannot start enrolment — missing{" "}
                {missingComponents.map((item) => item.name).join(", ")}
              </p>
              <ul className="list-disc pl-4 space-y-0.5">
                {missingComponents.map((item) => (
                  <li key={item.key}>
                    <span className="font-medium">{item.name}:</span> {item.detail}
                  </li>
                ))}
              </ul>
              <p className="pt-0.5 opacity-90">
                Unlike dashboard sign-in, enrolment requires the wand, the board, and the network working together.
              </p>
            </div>
          </div>
        )}
      </section>

      {/* General Action / Busy Errors */}
      {actionError && (
        <div
          className="flex items-start gap-2.5 rounded-xl px-4 py-3 text-xs"
          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{actionError}</span>
        </div>
      )}

      {busyNotice && (
        <div
          className="flex items-start justify-between gap-3 rounded-xl px-4 py-3 text-xs"
          style={{
            backgroundColor: "var(--warn-soft)",
            color: "var(--warn)",
            border: "1px solid rgba(245, 158, 11, 0.35)",
          }}
        >
          <div className="flex items-start gap-2.5">
            <Clock className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{busyNotice}</span>
          </div>
          <button
            type="button"
            onClick={() => fetchDetails()}
            className="btn-outline px-2.5 py-1 text-[11px] shrink-0 cursor-pointer"
          >
            Check again
          </button>
        </div>
      )}

      {/* Main Enrolment Workflow Card */}
      <section className="card p-6 space-y-6">
        {!isEnrolling ? (
          /* ---- Idle State: Start Enrolment ---- */
          <div className="flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1.5">
              <h2 className="text-base font-semibold">
                {details?.enrolled ? "Re-enrol Your Secret Gesture" : "Start Secret Gesture Enrolment"}
              </h2>
              <p className="text-xs max-w-xl" style={{ color: "var(--text-muted)" }}>
                Reserving the wand gives you exclusive access for five minutes to record five takes of the same gesture.
                If a take is refused or fails to upload, you will be asked to repeat just that take before moving on.
              </p>
            </div>

            <button
              type="button"
              onClick={handleStartEnrolment}
              disabled={!canStart}
              className="btn-primary inline-flex items-center justify-center gap-2 px-5 py-2.5 text-sm shrink-0 cursor-pointer"
            >
              {starting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Wand2 className="h-4 w-4" />
              )}
              {starting
                ? "Reserving wand..."
                : details?.enrolled
                  ? "Reserve Wand & Re-enrol"
                  : "Reserve Wand & Start"}
            </button>
          </div>
        ) : (
          /* ---- Active Enrolment State: Guided 5 Takes ---- */
          <div className="space-y-6">
            {/* Active Header + Countdown + Cancel */}
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2.5">
                  <span
                    className="inline-flex h-2.5 w-2.5 rounded-full animate-pulse"
                    style={{ backgroundColor: "var(--accent)" }}
                  />
                  <h2 className="text-base font-semibold">
                    Enrolment Active · Slot{" "}
                    <span className="font-mono" style={{ color: "var(--accent)" }}>
                      #{details.enrolment_slot}
                    </span>
                  </h2>
                </div>
                <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                  Progress: <span className="font-semibold">{triesRecorded} of {takesRequired}</span> takes recorded
                </p>
              </div>

              <div className="flex items-center gap-3">
                <span
                  className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-mono text-xs"
                  style={{
                    backgroundColor: "var(--surface-2)",
                    border: "1px solid var(--border)",
                    color: remainingMs < 30000 ? "var(--danger)" : "var(--text)",
                  }}
                >
                  <Clock className="h-3.5 w-3.5" />
                  {formatCountdown(remainingMs)} left
                </span>

                <button
                  type="button"
                  onClick={handleCancelEnrolment}
                  disabled={cancelling}
                  className={`${
                    allTakesStored ? "btn-primary" : "btn-danger"
                  } inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs cursor-pointer`}
                >
                  {cancelling && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {allTakesStored ? "Done, release wand" : "Cancel & Release Wand"}
                </button>
              </div>
            </div>

            {/* Mid-enrolment Board/Network Drop Warning */}
            {(!boardReady || !networkReady) && (
              <div
                className="flex items-start gap-2.5 rounded-xl px-4 py-3 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                  border: "1px solid rgba(239, 68, 68, 0.35)",
                }}
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <div>
                  <p className="font-semibold">
                    Connection lost mid-enrolment ({!networkReady ? "Network" : "Board"} offline)
                  </p>
                  <p className="mt-0.5">
                    Takes performed while disconnected will fail to upload and must be repeated once the{" "}
                    {!networkReady && !boardReady
                      ? "network and board reconnect"
                      : !networkReady
                        ? "network reconnects"
                        : "ESP32-S3 board reconnects"}
                    .
                  </p>
                </div>
              </div>
            )}

            {/* Progress Bar */}
            <div className="space-y-1.5">
              <div
                className="h-2 w-full overflow-hidden rounded-full"
                style={{ backgroundColor: "var(--surface-2)" }}
              >
                <div
                  className="h-full rounded-full transition-all duration-300"
                  style={{
                    width: `${progressPct}%`,
                    backgroundColor: "var(--accent)",
                  }}
                />
              </div>
              <div className="flex justify-between text-[11px]" style={{ color: "var(--text-subtle)" }}>
                <span>{triesRecorded} recorded on the lock</span>
                <span>{recordingsStored} stored</span>
              </div>
            </div>

            {/* Refused Take Alert (High-visibility repeat prompt) */}
            {refusedTake && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                  border: "1px solid rgba(239, 68, 68, 0.4)",
                }}
              >
                <RotateCcw className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="space-y-1">
                  <p className="font-semibold">
                    Take {refusedTake.take} was refused — please repeat Take {refusedTake.take}
                  </p>
                  <p>{describeRefusalReason(refusedTake.reason)}</p>
                </div>
              </div>
            )}

            {/* The lock could not use a hold, or one take is unlike the others (reported before any upload) */}
            {repeatTry && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                  border: "1px solid rgba(239, 68, 68, 0.4)",
                }}
              >
                <RotateCcw className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="space-y-1">
                  <p className="font-semibold">
                    {activeTryState === "unlike"
                      ? `Take ${activeTake.take} was unlike the others — please repeat Take ${activeTake.take}`
                      : `Take ${activeTake.take} could not be used — please repeat Take ${activeTake.take}`}
                  </p>
                  <p>
                    {activeTryState === "unlike"
                      ? "Draw the gesture the same way as your other takes."
                      : "The hold was too short, too long or unreadable. Keep the button down for the whole gesture."}
                  </p>
                </div>
              </div>
            )}

            {/* The gesture is too close to a common shape: start over */}
            {tryResult === "common" && !refusedTake && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                  border: "1px solid rgba(239, 68, 68, 0.4)",
                }}
              >
                <RotateCcw className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="space-y-1">
                  <p className="font-semibold">That gesture is too close to a common shape</p>
                  <p>Start again from Take 1 with a different gesture.</p>
                </div>
              </div>
            )}

            {/* The lock gave up: a take was refused for good, it ran out of time, or flash failed */}
            {tryResult === "failed" && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--danger-soft)",
                  color: "var(--danger)",
                  border: "1px solid rgba(239, 68, 68, 0.4)",
                }}
              >
                <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="space-y-1">
                  <p className="font-semibold">The lock could not finish this enrolment</p>
                  <p>Nothing was stored for it. Cancel, then start a new enrolment.</p>
                </div>
              </div>
            )}

            {/* The five agree on the lock; the takes are now crossing to the database */}
            {tryResult === "agreed" && !allTakesStored && !refusedTake && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--accent-soft)",
                  color: "var(--accent)",
                  border: "1px solid var(--accent)",
                }}
              >
                <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin" />
                <div className="space-y-1">
                  <p className="font-semibold">All {takesRequired} takes agree</p>
                  <p>The lock is sending them to the database now.</p>
                </div>
              </div>
            )}

            {/* All 5 Takes Stored Banner (keeps wand open for any take-5 retry until user clicks Done or TTL expires) */}
            {allTakesStored && !refusedTake && (
              <div
                className="flex items-start gap-3 rounded-xl px-4 py-3.5 text-xs"
                style={{
                  backgroundColor: "var(--success-soft)",
                  color: "var(--success)",
                  border: "1px solid rgba(34, 197, 94, 0.4)",
                }}
              >
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                <div className="space-y-1">
                  <p className="font-semibold">
                    All {takesRequired} takes are stored!
                  </p>
                  <p>
                    Click <span className="font-semibold">Done, release wand</span> above once the lock finishes
                    confirming take {takesRequired} so others can use the wand, or let the reservation timer expire
                    automatically.
                  </p>
                </div>
              </div>
            )}

            {/* Guided Prompt for Current Take */}
            {activeTake && (
              <div
                className="rounded-xl p-4"
                style={{
                  backgroundColor: "var(--surface-2)",
                  border: `1px solid ${needsRepeat ? "rgba(239, 68, 68, 0.35)" : "var(--border-strong)"}`,
                }}
              >
                <div className="flex items-start gap-3">
                  <span
                    className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg font-mono text-sm font-bold"
                    style={{
                      backgroundColor: needsRepeat ? "var(--danger-soft)" : "var(--accent-soft)",
                      color: needsRepeat ? "var(--danger)" : "var(--accent)",
                    }}
                  >
                    {activeTake.take}
                  </span>
                  <div className="space-y-1">
                    <p className="text-sm font-semibold">
                      {needsRepeat
                        ? `Repeat Take ${activeTake.take} of ${takesRequired}`
                        : `Perform Take ${activeTake.take} of ${takesRequired}`}
                    </p>
                    <p className="text-xs" style={{ color: "var(--text-muted)" }}>
                      Hold the wand button down, perform your secret gesture smoothly in the air, then release the
                      button and wait for confirmation below before starting the next take.
                    </p>
                  </div>
                </div>
              </div>
            )}

            {/* 5-Take Stepper Cards */}
            <div className="grid gap-3 sm:grid-cols-5">
              {takes.map((t) => {
                const isAccepted = t.status === "accepted";
                const isRefused = t.status === "refused";
                const tryNow = isAccepted || isRefused ? "pending" : tryState(t.take);
                const isRecorded = tryNow === "recorded"; // on the lock, not yet uploaded
                const isRetry = isRefused || tryNow === "again" || tryNow === "unlike";
                const isNext = activeTake && activeTake.take === t.take && !isAccepted;

                let borderColor = "var(--border)";
                let bgColor = "var(--surface)";
                if (isAccepted) {
                  borderColor = "rgba(34, 197, 94, 0.4)";
                  bgColor = "var(--success-soft)";
                } else if (isRetry) {
                  borderColor = "rgba(239, 68, 68, 0.45)";
                  bgColor = "var(--danger-soft)";
                } else if (isRecorded) {
                  borderColor = "rgba(34, 197, 94, 0.25)";
                } else if (isNext) {
                  borderColor = "var(--accent)";
                  bgColor = "var(--accent-soft)";
                }

                return (
                  <div
                    key={t.take}
                    className="rounded-xl p-3.5 transition-colors"
                    style={{
                      backgroundColor: bgColor,
                      border: `1px solid ${borderColor}`,
                    }}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-xs font-semibold">Take {t.take}</span>
                      {isAccepted ? (
                        <CheckCircle2 className="h-4 w-4" style={{ color: "var(--success)" }} />
                      ) : isRetry ? (
                        <XCircle className="h-4 w-4" style={{ color: "var(--danger)" }} />
                      ) : isRecorded ? (
                        <CheckCircle2 className="h-4 w-4" style={{ color: "var(--success)" }} />
                      ) : isNext ? (
                        <Loader2 className="h-4 w-4 animate-spin" style={{ color: "var(--accent)" }} />
                      ) : (
                        <Lock className="h-3.5 w-3.5" style={{ color: "var(--text-subtle)" }} />
                      )}
                    </div>

                    <div className="mt-2.5 text-xs font-medium">
                      {isAccepted ? (
                        <span style={{ color: "var(--success)" }}>Stored</span>
                      ) : isRetry ? (
                        <span style={{ color: "var(--danger)" }}>
                          {isRefused
                            ? "Refused · Repeat"
                            : tryNow === "unlike"
                              ? "Unlike the others · Repeat"
                              : "Not usable · Repeat"}
                        </span>
                      ) : isRecorded ? (
                        <span style={{ color: "var(--success)" }}>Recorded</span>
                      ) : isNext ? (
                        <span style={{ color: "var(--accent)" }}>Waiting for wand</span>
                      ) : (
                        <span style={{ color: "var(--text-subtle)" }}>Pending</span>
                      )}
                    </div>

                    <div className="mt-1 font-mono text-[11px]" style={{ color: "var(--text-muted)" }}>
                      {isAccepted && t.duration_seconds != null
                        ? `${t.duration_seconds.toFixed(2)} s`
                        : isRetry
                          ? "Needs retry"
                          : isRecorded
                            ? "On the lock"
                            : "—"}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* Privacy & Security Notice (ADR 0009, decision 6) */}
      <div
        className="flex items-start gap-2.5 rounded-xl px-4 py-3 text-xs"
        style={{
          backgroundColor: "var(--surface)",
          border: "1px solid var(--border)",
          color: "var(--text-muted)",
        }}
      >
        <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--accent)" }} />
        <div>
          <span className="font-medium" style={{ color: "var(--text)" }}>
            Recording privacy:
          </span>{" "}
          Your motion recordings are treated as your secret credential. They are uploaded directly from the lock over
          HTTPS for model rebuilds and are never displayed, downloaded, or replayed in the dashboard — not even to you
          or an admin.
        </div>
      </div>

      {/* Helpful tip if lock needs rebuild */}
      {details?.enrolled && !details?.lock_rebuilt && !isEnrolling && (
        <div
          className="flex items-start gap-2.5 rounded-xl px-4 py-3 text-xs"
          style={{
            backgroundColor: "var(--surface)",
            border: "1px solid var(--border)",
            color: "var(--text-muted)",
          }}
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--warn)" }} />
          <div>
            Your recordings are safely stored in the database. Once the lock finishes rebuilding its flash store, the
            status badge above will automatically change to{" "}
            <span className="font-medium" style={{ color: "var(--success)" }}>
              Enrolled · Synced to lock
            </span>
            .
          </div>
        </div>
      )}
    </div>
  );
}
