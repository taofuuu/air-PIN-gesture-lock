import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { AlertCircle, Loader2, RefreshCw, Shield, Trash2, User } from "lucide-react";

import { useAuth } from "../context/AuthContext";
import { api } from "../lib/api";

function formatDateTime(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString();
}

export default function AdminUsersPage() {
  const { user: currentUser, clearSession } = useAuth();
  const navigate = useNavigate();

  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [confirmId, setConfirmId] = useState(null);
  const [deletingId, setDeletingId] = useState(null);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.listAdminUsers();
      setUsers(data);
    } catch (err) {
      setError(err.message || "Failed to load users");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  const handleDelete = async (targetUser) => {
    setDeletingId(targetUser.id);
    setError("");
    try {
      await api.deleteAdminUser(targetUser.id);
      if (targetUser.id === currentUser?.id) {
        clearSession();
        navigate("/login", { replace: true });
        return;
      }
      setUsers((prev) => prev.filter((u) => u.id !== targetUser.id));
      setConfirmId(null);
    } catch (err) {
      setError(err.message || "Failed to delete user");
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">User Management</h1>
          <p className="mt-1 text-sm" style={{ color: "var(--text-muted)" }}>
            Admin view of registered accounts. Account passwords and wand gesture PINs are hashed and never visible.
          </p>
        </div>

        <button
          type="button"
          onClick={loadUsers}
          disabled={loading}
          className="btn-outline inline-flex items-center gap-1.5 px-3.5 py-2 text-xs cursor-pointer"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div
          className="flex items-start gap-2 rounded-lg px-4 py-3 text-xs"
          style={{ backgroundColor: "var(--danger-soft)", color: "var(--danger)" }}
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div className="card overflow-hidden">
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
                <th className="px-5 py-3 font-medium">Username</th>
                <th className="px-5 py-3 font-medium">Role</th>
                <th className="px-5 py-3 font-medium">Wand PIN</th>
                <th className="px-5 py-3 font-medium">Created</th>
                <th className="px-5 py-3 text-right font-medium">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y" style={{ borderColor: "var(--border)" }}>
              {loading ? (
                <tr>
                  <td colSpan={5} className="px-5 py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                    Loading users...
                  </td>
                </tr>
              ) : users.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-5 py-10 text-center text-sm" style={{ color: "var(--text-muted)" }}>
                    No users found.
                  </td>
                </tr>
              ) : (
                users.map((item) => {
                  const isSelf = item.id === currentUser?.id;
                  const isConfirming = confirmId === item.id;
                  const isDeleting = deletingId === item.id;
                  return (
                    <tr key={item.id} style={{ borderColor: "var(--border)" }}>
                      <td className="px-5 py-3.5 font-medium">
                        <div className="flex items-center gap-2">
                          <span>{item.username}</span>
                          {isSelf && (
                            <span
                              className="rounded px-1.5 py-0.5 text-[10px] font-mono uppercase"
                              style={{ backgroundColor: "var(--surface-2)", color: "var(--text-muted)" }}
                            >
                              you
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-5 py-3.5">
                        <span
                          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-medium"
                          style={{
                            backgroundColor:
                              item.role === "admin" ? "var(--accent-soft)" : "var(--surface-2)",
                            color: item.role === "admin" ? "var(--accent)" : "var(--text-muted)",
                          }}
                        >
                          {item.role === "admin" ? (
                            <Shield className="h-3 w-3" />
                          ) : (
                            <User className="h-3 w-3" />
                          )}
                          {item.role}
                        </span>
                      </td>
                      <td className="px-5 py-3.5">
                        <span
                          className="rounded-full px-2 py-0.5 text-xs font-medium"
                          style={{
                            backgroundColor: item.has_wand_pin ? "var(--success-soft)" : "var(--surface-2)",
                            color: item.has_wand_pin ? "var(--success)" : "var(--text-subtle)",
                          }}
                        >
                          {item.has_wand_pin ? "Saved (not synced)" : "Not saved"}
                        </span>
                      </td>
                      <td className="px-5 py-3.5 font-mono text-xs" style={{ color: "var(--text-muted)" }}>
                        {formatDateTime(item.created_at)}
                      </td>
                      <td className="px-5 py-3.5 text-right">
                        {!isConfirming ? (
                          <button
                            type="button"
                            onClick={() => setConfirmId(item.id)}
                            className="btn-danger inline-flex items-center gap-1 px-2.5 py-1 text-xs cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Delete
                          </button>
                        ) : (
                          <div className="inline-flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => setConfirmId(null)}
                              disabled={isDeleting}
                              className="btn-outline px-2.5 py-1 text-xs cursor-pointer"
                            >
                              Cancel
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDelete(item)}
                              disabled={isDeleting}
                              className="inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-semibold text-white cursor-pointer"
                              style={{ backgroundColor: "var(--danger)" }}
                            >
                              {isDeleting && <Loader2 className="h-3 w-3 animate-spin" />}
                              Confirm
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
