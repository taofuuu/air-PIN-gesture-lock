const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");
const WS_BASE_URL = (import.meta.env.VITE_WS_BASE_URL || "ws://localhost:8000").replace(/\/$/, "");

export const TOKEN_STORAGE_KEY = "airpin_token_id";

export function getStoredToken() {
  return localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(tokenId) {
  if (tokenId) {
    localStorage.setItem(TOKEN_STORAGE_KEY, tokenId);
  } else {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function getEventsWsUrl(token = getStoredToken()) {
  const base = `${WS_BASE_URL}/ws/events`;
  if (!token) return base;
  return `${base}?token=${encodeURIComponent(token)}`;
}

export class ApiError extends Error {
  constructor(message, status, data = null, { isNetworkError = false } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
    this.isNetworkError = isNetworkError;
  }
}

let unauthorizedHandler = null;

export function setUnauthorizedHandler(fn) {
  unauthorizedHandler = fn;
}

export async function apiRequest(path, { method = "GET", body, auth = true } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (auth) {
    const token = getStoredToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
  }

  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Cannot reach the backend server. Check your network connection.", 0, null, {
      isNetworkError: true,
    });
  }

  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }

  if (!response.ok) {
    if (response.status === 401 && auth && unauthorizedHandler) {
      unauthorizedHandler();
    }
    const detail =
      typeof data?.detail === "string"
        ? data.detail
        : Array.isArray(data?.detail)
          ? data.detail.map((d) => d.msg || JSON.stringify(d)).join(", ")
          : `Request failed (${response.status})`;
    throw new ApiError(detail, response.status, data);
  }

  return data;
}

export function releaseCaptureKeepalive(captureToken) {
  if (!captureToken) return;
  const token = getStoredToken();
  const headers = { Accept: "application/json" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  try {
    fetch(`${API_BASE_URL}/api/gesture-capture/${encodeURIComponent(captureToken)}`, {
      method: "DELETE",
      headers,
      keepalive: true,
    }).catch(() => {});
  } catch {
    // Best-effort cleanup on page unload
  }
}

export const api = {
  health: () => apiRequest("/api/health", { auth: false }),
  register: (payload) => apiRequest("/api/auth/register", { method: "POST", body: payload, auth: false }),
  login: (payload) => apiRequest("/api/auth/login", { method: "POST", body: payload, auth: false }),
  logout: () => apiRequest("/api/auth/logout", { method: "POST", auth: true }),
  getSession: () => apiRequest("/api/auth/session", { auth: true }),

  getEnrolmentStatus: () => apiRequest("/api/enrolment", { auth: true }),
  getEnrolmentDetails: () => apiRequest("/api/enrolment/details", { auth: true }),
  startEnrolment: () => apiRequest("/api/enrolment", { method: "POST", auth: true }),
  cancelEnrolment: () => apiRequest("/api/enrolment", { method: "DELETE", auth: true }),

  stopGestureCapture: (captureToken) =>
    apiRequest(`/api/gesture-capture/${encodeURIComponent(captureToken)}`, {
      method: "DELETE",
      auth: true,
    }),

  getMyProfile: () => apiRequest("/api/users/me", { auth: true }),
  updateMyProfile: (payload) => apiRequest("/api/users/me", { method: "PATCH", body: payload, auth: true }),
  deleteMyAccount: () => apiRequest("/api/users/me", { method: "DELETE", auth: true }),

  listAdminUsers: () => apiRequest("/api/admin/users", { auth: true }),
  deleteAdminUser: (userId) => apiRequest(`/api/admin/users/${userId}`, { method: "DELETE", auth: true }),

  getLockStatus: () => apiRequest("/api/lock/status", { auth: true }),
  remoteUnlock: () => apiRequest("/api/lock/unlock", { method: "POST", auth: true }),
  getLockLogs: (limit = 50) => apiRequest(`/api/lock/logs?limit=${limit}`, { auth: true }),
};
