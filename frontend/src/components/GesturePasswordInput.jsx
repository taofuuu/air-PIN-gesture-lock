import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Radio, RotateCcw, Square } from "lucide-react";

import { api, getGesturesWsUrl } from "../lib/api";

/**
 * Reusable real-time IoT Gesture Password input widget.
 * Uses exclusive capture sessions (Issue #33):
 * - Calls POST /api/gesture-capture to acquire a short-lived capture token (~60s).
 * - Connects to WS /ws/gestures?capture=<token> so only this widget receives wand gestures.
 * - Shows "wand busy" if another page already holds the live capture (HTTP 409).
 * - Ends capture automatically on Stop, form submit (disabled), or unmount.
 */
export default function GesturePasswordInput({
  label = "Gesture Password (IoT Wand)",
  helperText = "Press Start, then perform one or more gestures with the wand.",
  value = [],
  onChange,
  disabled = false,
}) {
  const [listening, setListening] = useState(false);
  const [wsState, setWsState] = useState("idle"); // idle | connecting | open | error
  const [warning, setWarning] = useState("");
  const wsRef = useRef(null);
  const captureTokenRef = useRef(null);
  const stoppingRef = useRef(false);
  const latestValueRef = useRef(value);
  const latestOnChangeRef = useRef(onChange);

  useEffect(() => {
    latestValueRef.current = value;
  }, [value]);

  useEffect(() => {
    latestOnChangeRef.current = onChange;
  }, [onChange]);

  const releaseCapture = useCallback(() => {
    stoppingRef.current = true;
    const activeToken = captureTokenRef.current;
    captureTokenRef.current = null;

    if (wsRef.current) {
      wsRef.current.close();
      wsRef.current = null;
    }

    if (activeToken) {
      api.stopGestureCapture(activeToken).catch(() => {
        // Ignore network/already-expired cleanup errors
      });
    }

    setListening(false);
    setWsState("idle");
  }, []);

  // Stop capture when parent form starts submitting or component unmounts
  useEffect(() => {
    if (disabled && (listening || captureTokenRef.current)) {
      releaseCapture();
    }
  }, [disabled, listening, releaseCapture]);

  useEffect(() => {
    return () => {
      releaseCapture();
    };
  }, [releaseCapture]);

  const startCapture = async () => {
    if (disabled || listening) return;
    setWarning("");
    setWsState("connecting");
    setListening(true);
    stoppingRef.current = false;

    let token = null;
    try {
      const res = await api.startGestureCapture();
      token = res.capture_token;
      captureTokenRef.current = token;
    } catch (err) {
      setListening(false);
      setWsState("error");
      if (err.status === 409) {
        setWarning("Wand busy — another page is currently capturing a gesture password.");
      } else {
        setWarning(err.message || "Could not start gesture capture.");
      }
      return;
    }

    // If user clicked Stop or unmounted while POST was in flight, release immediately
    if (stoppingRef.current || captureTokenRef.current !== token) {
      api.stopGestureCapture(token).catch(() => {});
      return;
    }

    const ws = new WebSocket(getGesturesWsUrl(token));
    wsRef.current = ws;

    ws.onopen = () => {
      setWsState("open");
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type !== "gesture") return;

        const gestureId = Number(msg.gesture_id);
        if (Number.isNaN(gestureId)) return;

        if (gestureId === -1 || msg.unsure === true) {
          setWarning("Gesture unclear (-1) — please perform that stroke again.");
          return;
        }

        if (gestureId >= 0) {
          setWarning("");
          const next = [...latestValueRef.current, gestureId];
          latestOnChangeRef.current(next);
        }
      } catch {
        // Ignore non-JSON frames
      }
    };

    ws.onerror = () => {
      setWsState("error");
      setWarning("Cannot connect to gesture stream. Check that the FastAPI backend is running.");
    };

    ws.onclose = (event) => {
      wsRef.current = null;
      captureTokenRef.current = null;
      setListening(false);
      if (!stoppingRef.current && event.code === 1008) {
        setWsState("idle");
        setWarning("Gesture capture expired — click Start Gesture Input to continue.");
      } else {
        setWsState((prev) => (prev === "error" ? "error" : "idle"));
      }
    };
  };

  const handleToggle = () => {
    if (listening) {
      releaseCapture();
    } else {
      startCapture();
    }
  };

  const handleClear = () => {
    setWarning("");
    onChange([]);
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <label className="text-sm font-medium" style={{ color: "var(--text)" }}>
          {label}
        </label>
        <span className="font-mono text-xs" style={{ color: "var(--text-subtle)" }}>
          {value.length} {value.length === 1 ? "gesture" : "gestures"}
        </span>
      </div>

      <div
        className="rounded-lg p-3.5 transition-colors"
        style={{
          backgroundColor: "var(--surface-2)",
          border: listening ? "1px solid var(--accent)" : "1px solid var(--border)",
        }}
      >
        {/* Masked dots display */}
        <div
          className="flex min-h-[44px] flex-wrap items-center gap-2.5 rounded-md px-3 py-2"
          style={{ backgroundColor: "var(--surface)", border: "1px solid var(--border)" }}
        >
          {value.length === 0 ? (
            <span className="text-xs" style={{ color: "var(--text-subtle)" }}>
              {listening
                ? "Waiting for wand gesture..."
                : "No gestures recorded yet (minimum 1 gesture required)"}
            </span>
          ) : (
            value.map((_, idx) => (
              <span
                key={idx}
                className="inline-block h-3 w-3 rounded-full"
                style={{ backgroundColor: "var(--accent)" }}
                aria-label={`Recorded gesture ${idx + 1}`}
              />
            ))
          )}
        </div>

        {/* Controls */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleToggle}
              disabled={disabled}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer ${
                listening ? "btn-outline" : "btn-primary"
              }`}
            >
              {listening ? (
                <>
                  <Square className="h-3.5 w-3.5" />
                  Stop Input
                </>
              ) : (
                <>
                  <Radio className="h-3.5 w-3.5" />
                  Start Gesture Input
                </>
              )}
            </button>

            <button
              type="button"
              onClick={handleClear}
              disabled={disabled || value.length === 0}
              className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-40 cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Clear
            </button>
          </div>

          {listening && (
            <span
              className="inline-flex items-center gap-1.5 text-xs font-medium"
              style={{ color: wsState === "open" ? "var(--success)" : "var(--text-muted)" }}
            >
              <span
                className="h-2 w-2 rounded-full animate-pulse"
                style={{
                  backgroundColor: wsState === "open" ? "var(--success)" : "var(--warn)",
                }}
              />
              {wsState === "open" ? "Listening to wand" : "Connecting..."}
            </span>
          )}
        </div>

        {warning && (
          <div
            className="mt-3 flex items-start gap-2 rounded-md px-3 py-2 text-xs"
            style={{ backgroundColor: "var(--warn-soft)", color: "var(--warn)" }}
          >
            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <span>{warning}</span>
          </div>
        )}
      </div>

      {helperText && (
        <p className="text-xs" style={{ color: "var(--text-subtle)" }}>
          {helperText}
        </p>
      )}
    </div>
  );
}
