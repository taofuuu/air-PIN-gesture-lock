import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";

import AuthShell from "../components/AuthShell";
import PasswordInput from "../components/PasswordInput";
import { useAuth } from "../context/AuthContext";

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const registeredMessage = location.state?.registeredMessage || "";

  const [username, setUsername] = useState(location.state?.username || "");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const canSubmit = username.trim().length > 0 && password.length > 0 && !submitting;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setError("");
    setSubmitting(true);
    try {
      await login(username.trim(), password);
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
      subtitle="Sign in with your account credentials to manage your wand gesture PIN and control the lock."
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

        <PasswordInput
          id="login-password"
          label="Account Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="Enter your account password"
          autoComplete="current-password"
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
