import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Loader2, Trash2 } from "lucide-react";

import GesturePasswordInput from "../components/GesturePasswordInput";
import { useAuth } from "../context/AuthContext";
import { api } from "../lib/api";

export default function ProfilePage() {
  const { user, setUser, clearSession } = useAuth();
  const navigate = useNavigate();

  const [newUsername, setNewUsername] = useState(user?.username || "");
  const [changePassword, setChangePassword] = useState(false);
  const [newGestureSequence, setNewGestureSequence] = useState([]);
  const [currentGestureSequence, setCurrentGestureSequence] = useState([]);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");

  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const usernameChanged = newUsername.trim() !== "" && newUsername.trim() !== user?.username;
  const passwordChanged = changePassword && newGestureSequence.length >= 1;
  const canSave =
    (usernameChanged || passwordChanged) &&
    currentGestureSequence.length >= 1 &&
    (!changePassword || newGestureSequence.length >= 1) &&
    !saving;

  const handleUpdate = async (e) => {
    e.preventDefault();
    if (!canSave) return;
    setError("");
    setSuccess("");
    setSaving(true);
    try {
      const payload = { current_gesture_sequence: currentGestureSequence };
      if (usernameChanged) payload.new_username = newUsername.trim();
      if (passwordChanged) payload.new_gesture_sequence = newGestureSequence;

      const updated = await api.updateMyProfile(payload);
      setUser(updated);
      setNewUsername(updated.username);
      setCurrentGestureSequence([]);
      setNewGestureSequence([]);
      setChangePassword(false);
      setSuccess("Profile updated successfully.");
    } catch (err) {
      setError(err.message || "Failed to update profile");
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteAccount = async () => {
    setDeleting(true);
    setError("");
    try {
      await api.deleteMyAccount();
      clearSession();
      navigate("/login", { replace: true });
    } catch (err) {
      setError(err.message || "Failed to delete account");
      setDeleting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Profile Settings</h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
          Manage your username, gesture password, and account lifecycle.
        </p>
      </div>

      {/* Account Overview */}
      <section className="card p-6">
        <h2 className="text-sm font-semibold">Account Details</h2>
        <div
          className="mt-4 divide-y text-sm"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center justify-between py-3">
            <span style={{ color: "var(--text-muted)" }}>Username</span>
            <span className="font-medium">{user?.username}</span>
          </div>
          <div
            className="flex items-center justify-between py-3"
            style={{ borderColor: "var(--border)" }}
          >
            <span style={{ color: "var(--text-muted)" }}>Role</span>
            <span
              className="rounded px-2 py-0.5 font-mono text-xs uppercase"
              style={{ backgroundColor: "var(--surface-2)", color: "var(--accent)" }}
            >
              {user?.role}
            </span>
          </div>
          <div
            className="flex items-center justify-between py-3"
            style={{ borderColor: "var(--border)" }}
          >
            <span style={{ color: "var(--text-muted)" }}>Account ID</span>
            <span className="font-mono text-xs" style={{ color: "var(--text-subtle)" }}>
              {user?.id}
            </span>
          </div>
        </div>
      </section>

      {/* Update Form */}
      <section className="card p-6">
        <h2 className="text-sm font-semibold">Update Credentials</h2>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
          Identity confirmation with your current wand gesture password is required before saving.
        </p>

        <form onSubmit={handleUpdate} className="mt-5 space-y-5">
          {error && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {success && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{success}</span>
            </div>
          )}

          <div className="space-y-1.5">
            <label htmlFor="profile-username" className="block text-sm font-medium">
              Username
            </label>
            <input
              id="profile-username"
              type="text"
              value={newUsername}
              onChange={(e) => setNewUsername(e.target.value)}
              className="input-field"
              disabled={saving}
            />
          </div>

          <div className="space-y-3">
            <label className="inline-flex items-center gap-2 text-sm cursor-pointer">
              <input
                type="checkbox"
                checked={changePassword}
                onChange={(e) => {
                  setChangePassword(e.target.checked);
                  if (!e.target.checked) setNewGestureSequence([]);
                }}
                className="h-4 w-4 accent-[var(--accent)]"
              />
              <span>Change gesture password</span>
            </label>

            {changePassword && (
              <GesturePasswordInput
                label="New Gesture Password"
                helperText="Record your new gesture sequence via the IoT wand."
                value={newGestureSequence}
                onChange={setNewGestureSequence}
                disabled={saving}
              />
            )}
          </div>

          <div className="pt-2" style={{ borderTop: "1px solid var(--border)" }}>
            <GesturePasswordInput
              label="Current Gesture Password (Required to confirm)"
              helperText="Draw your existing gesture password on the wand to authorize these changes."
              value={currentGestureSequence}
              onChange={setCurrentGestureSequence}
              disabled={saving}
            />
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={!canSave}
              className="btn-primary inline-flex items-center gap-2 px-5 py-2 text-sm cursor-pointer"
            >
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              {saving ? "Saving..." : "Save changes"}
            </button>
          </div>
        </form>
      </section>

      {/* Danger Zone */}
      <section
        className="card p-6"
        style={{ borderColor: "rgba(239, 68, 68, 0.35)" }}
      >
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold" style={{ color: "var(--danger)" }}>
              Delete Account
            </h2>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              Permanently removes your account and immediately revokes all active sessions.
            </p>
          </div>

          {!confirmDelete ? (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              className="btn-danger inline-flex items-center gap-1.5 px-4 py-2 text-xs shrink-0 cursor-pointer"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Delete My Account
            </button>
          ) : (
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setConfirmDelete(false)}
                disabled={deleting}
                className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleDeleteAccount}
                disabled={deleting}
                className="inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold text-white cursor-pointer"
                style={{ backgroundColor: "var(--danger)" }}
              >
                {deleting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Confirm Delete
              </button>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
