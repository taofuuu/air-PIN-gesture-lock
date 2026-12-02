import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle, Loader2, Shield, User } from "lucide-react";

import AuthShell from "../components/AuthShell";
import PasswordInput from "../components/PasswordInput";
import { useAuth } from "../context/AuthContext";

const MIN_PASSWORD_LENGTH = 8;

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();

  const [username, setUsername] = useState("");
  const [role, setRole] = useState("user");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const passwordTooShort = password.length > 0 && password.length < MIN_PASSWORD_LENGTH;
  const passwordsMismatch = confirmPassword.length > 0 && password !== confirmPassword;

  const canSubmit =
    username.trim().length > 0 &&
    password.length >= MIN_PASSWORD_LENGTH &&
    password === confirmPassword &&
    !submitting;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!canSubmit) return;
    setError("");
    setSubmitting(true);
    try {
      await register(username.trim(), password, role);
      navigate("/login", {
        replace: true,
        state: {
          username: username.trim(),
          registeredMessage:
            "Account created. Sign in and record your wand gesture PIN under Profile.",
        },
      });
    } catch (err) {
      setError(err.message || "Registration failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Create an account"
      subtitle="Register with a unique username and account password (min. 8 characters). You can record your wand gesture PIN after signing in."
      footer={
        <>
          Already registered?{" "}
          <Link to="/login" className="font-medium underline" style={{ color: "var(--accent)" }}>
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="space-y-5">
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
          <label htmlFor="reg-username" className="block text-sm font-medium">
            Username
          </label>
          <input
            id="reg-username"
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            placeholder="Must be unique (e.g. suwira)"
            className="input-field"
            disabled={submitting}
          />
        </div>

        <div className="space-y-1.5">
          <span className="block text-sm font-medium">Account Role</span>
          <div className="grid grid-cols-2 gap-2">
            {[
              { id: "user", label: "User", desc: "Wand PIN, unlock & own logs", icon: User },
              { id: "admin", label: "Admin", desc: "Manage users & all logs", icon: Shield },
            ].map(({ id, label, desc, icon: Icon }) => {
              const selected = role === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setRole(id)}
                  disabled={submitting}
                  className="flex items-start gap-2.5 rounded-lg p-3 text-left transition cursor-pointer"
                  style={{
                    backgroundColor: selected ? "var(--accent-soft)" : "var(--surface-2)",
                    border: selected ? "1px solid var(--accent)" : "1px solid var(--border)",
                  }}
                >
                  <Icon
                    className="mt-0.5 h-4 w-4 shrink-0"
                    style={{ color: selected ? "var(--accent)" : "var(--text-muted)" }}
                  />
                  <div>
                    <div className="text-xs font-semibold" style={{ color: "var(--text)" }}>
                      {label}
                    </div>
                    <div className="text-[11px]" style={{ color: "var(--text-muted)" }}>
                      {desc}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <PasswordInput
          id="reg-password"
          label="Account Password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="At least 8 characters"
          autoComplete="new-password"
          disabled={submitting}
          helperText={
            passwordTooShort
              ? `Must be at least ${MIN_PASSWORD_LENGTH} characters (${password.length}/${MIN_PASSWORD_LENGTH}).`
              : "Stored as a salted bcrypt hash — never visible to admins."
          }
        />

        <PasswordInput
          id="reg-confirm-password"
          label="Confirm Account Password"
          value={confirmPassword}
          onChange={(e) => setConfirmPassword(e.target.value)}
          placeholder="Re-enter your account password"
          autoComplete="new-password"
          disabled={submitting}
          helperText={passwordsMismatch ? "Passwords do not match." : ""}
        />

        <button
          type="submit"
          disabled={!canSubmit}
          className="btn-primary flex w-full items-center justify-center gap-2 px-4 py-2.5 text-sm cursor-pointer"
        >
          {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
          {submitting ? "Creating account..." : "Create account"}
        </button>
      </form>
    </AuthShell>
  );
}
