import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AlertCircle, Loader2, Shield, User } from "lucide-react";

import AuthShell from "../components/AuthShell";
import GesturePasswordInput from "../components/GesturePasswordInput";
import { useAuth } from "../context/AuthContext";

export default function RegisterPage() {
  const { register } = useAuth();
  const navigate = useNavigate();

  const [username, setUsername] = useState("");
  const [role, setRole] = useState("user");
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
      await register(username.trim(), gestureSequence, role);
      navigate("/login", {
        replace: true,
        state: {
          username: username.trim(),
          registeredMessage: "Account created. Sign in using your username and gesture password.",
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
      subtitle="Register a unique username and record your secret gesture password via IoT wand."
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
              { id: "user", label: "User", desc: "Unlock & own logs", icon: User },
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

        <GesturePasswordInput
          label="Gesture Password"
          helperText="Any length (1+ gestures). Stored securely as a salted bcrypt hash — never visible to admins."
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
          {submitting ? "Creating account..." : "Create account"}
        </button>
      </form>
    </AuthShell>
  );
}
