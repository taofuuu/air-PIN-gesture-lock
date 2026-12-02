import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, CheckCircle2, Info, Loader2, Trash2, Wand2 } from "lucide-react";

import GesturePasswordInput from "../components/GesturePasswordInput";
import PasswordInput from "../components/PasswordInput";
import { useAuth } from "../context/AuthContext";
import { api } from "../lib/api";

const MIN_PASSWORD_LENGTH = 8;

export default function ProfilePage() {
  const { user, setUser, refreshUser, clearSession } = useAuth();
  const navigate = useNavigate();

  // ---- Wand Gesture PIN (stored on server, pending lock sync) state ----
  const [wandSequence, setWandSequence] = useState([]);
  const [wandConfirmPassword, setWandConfirmPassword] = useState("");
  const [savingWand, setSavingWand] = useState(false);
  const [confirmRemoveWand, setConfirmRemoveWand] = useState(false);
  const [removingWand, setRemovingWand] = useState(false);
  const [wandError, setWandError] = useState("");
  const [wandSuccess, setWandSuccess] = useState("");

  // ---- Account Credentials (Web login) state ----
  const [newUsername, setNewUsername] = useState(user?.username || "");
  const [newPassword, setNewPassword] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [savingAccount, setSavingAccount] = useState(false);
  const [accountError, setAccountError] = useState("");
  const [accountSuccess, setAccountSuccess] = useState("");

  // ---- Delete account state ----
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const canSaveWand = wandSequence.length >= 1 && wandConfirmPassword.length > 0 && !savingWand;
  const canConfirmRemoveWand = wandConfirmPassword.length > 0 && !removingWand;

  const usernameChanged = newUsername.trim() !== "" && newUsername.trim() !== user?.username;
  const passwordChanged = newPassword.length > 0;
  const newPasswordValid = !passwordChanged || newPassword.length >= MIN_PASSWORD_LENGTH;
  const canSaveAccount =
    (usernameChanged || passwordChanged) &&
    newPasswordValid &&
    currentPassword.length > 0 &&
    !savingAccount;

  const handleSaveWandPin = async (e) => {
    e.preventDefault();
    if (!canSaveWand) return;
    setWandError("");
    setWandSuccess("");
    setConfirmRemoveWand(false);
    setSavingWand(true);
    try {
      const status = await api.setMyWandPin({
        current_password: wandConfirmPassword,
        gesture_sequence: wandSequence,
      });
      await refreshUser();
      setWandSequence([]);
      setWandConfirmPassword("");
      setWandSuccess(
        `Wand gesture sequence saved (${status.gesture_count} ${
          status.gesture_count === 1 ? "gesture" : "gestures"
        } stored on server — not yet synced to the door lock).`
      );
    } catch (err) {
      setWandError(err.message || "Failed to save wand gesture PIN");
    } finally {
      setSavingWand(false);
    }
  };

  const handleRemoveWandPin = async () => {
    if (!wandConfirmPassword) {
      setWandError("Enter your current account password below before removing your saved Wand PIN.");
      return;
    }
    setWandError("");
    setWandSuccess("");
    setRemovingWand(true);
    try {
      await api.deleteMyWandPin({ current_password: wandConfirmPassword });
      await refreshUser();
      setWandConfirmPassword("");
      setConfirmRemoveWand(false);
      setWandSuccess("Saved wand gesture PIN removed from your account.");
    } catch (err) {
      setWandError(err.message || "Failed to remove wand gesture PIN");
    } finally {
      setRemovingWand(false);
    }
  };

  const handleUpdateAccount = async (e) => {
    e.preventDefault();
    if (!canSaveAccount) return;
    setAccountError("");
    setAccountSuccess("");
    setSavingAccount(true);
    try {
      const payload = { current_password: currentPassword };
      if (usernameChanged) payload.new_username = newUsername.trim();
      if (passwordChanged) payload.new_password = newPassword;

      const updated = await api.updateMyProfile(payload);
      setUser(updated);
      setNewUsername(updated.username);
      setNewPassword("");
      setCurrentPassword("");
      setAccountSuccess(
        passwordChanged
          ? "Account credentials updated. Other active sessions have been signed out."
          : "Account credentials updated successfully."
      );
    } catch (err) {
      setAccountError(err.message || "Failed to update account");
    } finally {
      setSavingAccount(false);
    }
  };

  const handleDeleteAccount = async () => {
    setDeleting(true);
    setAccountError("");
    try {
      await api.deleteMyAccount();
      clearSession();
      navigate("/login", { replace: true });
    } catch (err) {
      setAccountError(err.message || "Failed to delete account");
      setDeleting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Profile &amp; Wand Gesture PIN</h1>
        <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
          Record a personal wand gesture sequence under your account, or manage your web login credentials.
        </p>
      </div>

      {/* Account Overview */}
      <section className="card p-6">
        <h2 className="text-sm font-semibold">Account Details</h2>
        <div className="mt-4 divide-y text-sm" style={{ borderColor: "var(--border)" }}>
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
            <span style={{ color: "var(--text-muted)" }}>Wand Gesture PIN</span>
            <span
              className="rounded-full px-2.5 py-0.5 text-xs font-medium"
              style={{
                backgroundColor: user?.has_wand_pin ? "var(--success-soft)" : "var(--surface-2)",
                color: user?.has_wand_pin ? "var(--success)" : "var(--text-muted)",
              }}
            >
              {user?.has_wand_pin
                ? `Saved (${user.wand_pin_length} ${user.wand_pin_length === 1 ? "gesture" : "gestures"} · not yet synced to lock)`
                : "Not saved"}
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

      {/* Section 1: My Wand Gesture PIN (Saved on Server — Pending Lock Sync) */}
      <section className="card p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <Wand2 className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--accent)" }} />
            <div>
              <h2 className="text-sm font-semibold">My Wand Gesture PIN (Saved — Pending Lock Sync)</h2>
              <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
                Record gestures from the physical wand to save your sequence under this account, separate from
                your web login password.
              </p>
            </div>
          </div>

          {user?.has_wand_pin &&
            (!confirmRemoveWand ? (
              <button
                type="button"
                onClick={() => {
                  setWandError("");
                  setWandSuccess("");
                  setConfirmRemoveWand(true);
                }}
                disabled={removingWand}
                className="btn-outline inline-flex items-center gap-1.5 px-3 py-1.5 text-xs cursor-pointer"
              >
                Remove Wand PIN
              </button>
            ) : (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setConfirmRemoveWand(false)}
                  disabled={removingWand}
                  className="btn-outline px-3 py-1.5 text-xs cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleRemoveWandPin}
                  disabled={!canConfirmRemoveWand}
                  className="inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold text-white cursor-pointer disabled:opacity-50"
                  style={{ backgroundColor: "var(--danger)" }}
                >
                  {removingWand && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  Confirm Remove
                </button>
              </div>
            ))}
        </div>

        <div
          className="mt-4 flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
          style={{
            backgroundColor: "var(--surface-2)",
            border: "1px solid var(--border)",
            color: "var(--text-muted)",
          }}
        >
          <Info className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--accent)" }} />
          <span>
            <strong>Not yet enforced by the lock:</strong> this sequence is saved on the server for future lock
            sync. The STM32 lock currently opens on any confident gesture (<code>UNLOCK_ON_ANY_GESTURE</code>)
            until the link sync protocol is wired.
          </span>
        </div>

        <form onSubmit={handleSaveWandPin} className="mt-5 space-y-5">
          {wandError && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{wandError}</span>
            </div>
          )}

          {wandSuccess && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{wandSuccess}</span>
            </div>
          )}

          <GesturePasswordInput
            label="Record Wand Gesture Sequence"
            helperText="Click Start Gesture Input, perform your gestures with the wand, then save. Stored hashed so nobody can view it."
            value={wandSequence}
            onChange={setWandSequence}
            disabled={savingWand}
          />

          <PasswordInput
            id="wand-confirm-password"
            label="Current Account Password (Required to save or remove)"
            value={wandConfirmPassword}
            onChange={(e) => setWandConfirmPassword(e.target.value)}
            placeholder="Enter your web account password"
            autoComplete="current-password"
            disabled={savingWand || removingWand}
            helperText={
              confirmRemoveWand && !wandConfirmPassword
                ? "Enter your current account password above, then click Confirm Remove."
                : ""
            }
          />

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={!canSaveWand}
              className="btn-primary inline-flex items-center gap-2 px-5 py-2 text-sm cursor-pointer"
            >
              {savingWand && <Loader2 className="h-4 w-4 animate-spin" />}
              {savingWand
                ? "Saving..."
                : user?.has_wand_pin
                  ? "Update Wand PIN"
                  : "Save Wand PIN"}
            </button>
          </div>
        </form>
      </section>

      {/* Section 2: Update Account Credentials (Web Login) */}
      <section className="card p-6">
        <h2 className="text-sm font-semibold">Update Web Account Credentials</h2>
        <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
          Confirm with your current account password before updating your username or login password. Changing
          your password signs out all other active sessions.
        </p>

        <form onSubmit={handleUpdateAccount} className="mt-5 space-y-5">
          {accountError && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{accountError}</span>
            </div>
          )}

          {accountSuccess && (
            <div
              className="flex items-start gap-2 rounded-lg px-3.5 py-2.5 text-xs"
              style={{ backgroundColor: "var(--success-soft)", color: "var(--success)" }}
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{accountSuccess}</span>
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
              disabled={savingAccount}
            />
          </div>

          <PasswordInput
            id="profile-new-password"
            label="New Account Password (Optional)"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            placeholder="Leave blank to keep current password (min. 8 characters)"
            autoComplete="new-password"
            disabled={savingAccount}
            helperText={
              passwordChanged && !newPasswordValid
                ? `Password must be at least ${MIN_PASSWORD_LENGTH} characters (${newPassword.length}/${MIN_PASSWORD_LENGTH}).`
                : ""
            }
          />

          <div className="pt-2" style={{ borderTop: "1px solid var(--border)" }}>
            <PasswordInput
              id="profile-current-password"
              label="Current Account Password (Required to confirm)"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="Enter your current web account password"
              autoComplete="current-password"
              disabled={savingAccount}
            />
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={!canSaveAccount}
              className="btn-primary inline-flex items-center gap-2 px-5 py-2 text-sm cursor-pointer"
            >
              {savingAccount && <Loader2 className="h-4 w-4 animate-spin" />}
              {savingAccount ? "Saving..." : "Save account changes"}
            </button>
          </div>
        </form>
      </section>

      {/* Danger Zone */}
      <section className="card p-6" style={{ borderColor: "rgba(239, 68, 68, 0.35)" }}>
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 className="text-sm font-semibold" style={{ color: "var(--danger)" }}>
              Delete Account
            </h2>
            <p className="mt-1 text-xs" style={{ color: "var(--text-muted)" }}>
              Permanently deletes your account, saved wand gesture PIN, and active sessions.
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
