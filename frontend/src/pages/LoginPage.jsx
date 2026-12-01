import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";

import AuthShell from "../components/AuthShell";
import GesturePasswordInput from "../components/GesturePasswordInput";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const registeredMessage = location.state?.registeredMessage || "";

  const [username, setUsername] = useState(location.state?.username || "");
  const [gestureSequence, setGestureSequence] = useState([]);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const canSubmit = username.trim().length > 0 && gestureSequence.length >= 1 && !submitting;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setError("");
    setSubmitting(true);
    try {
      await login(username.trim(), gestureSequence);
      navigate("/", { replace: true });
    } catch (err) {
      setError(err.message || "Sign in failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Sign in to AirPIN"
      subtitle="Enter your username and draw your gesture password with the wand."
      footer={
        <>
          Don&apos;t have an account?{" "}
          <Link to="/register" className="font-medium underline" style={{ color: "var(--accent)" }}>
            Create one
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-5">
        {registeredMessage && (
          <div
            className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
            style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
          >
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{registeredMessage}</span>
          </div>
        )}

        {error && (
          <div
            className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
            style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="login-username" className="block text-sm font-medium">
            Username
          </label>
          <input
            id="login-username"
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="Enter your username"
            className="input-field"
            disabled={submitting}
          />
        </div>

        <GesturePasswordInput
          label="Gesture Password"
          helperText="Click Start Gesture Input, perform your gestures on the wand, then click Sign In."
          value={gestureSequence}
          onChange={setGestureSequence}
          disabled={submitting}
        />

        <button
          type="submit"
          disabled={!canSubmit}
          className="btn-primary flex w-full items-center justify-center gap-2 px-4 py-2.5 text-sm cursor-pointer"
        >
          {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
          {submitting ? "Signing in..." : "Sign in"}
        </button>
      </form>
    </AuthShell>
  );
}
