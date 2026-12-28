"use client";

import { API_BASE } from "./api-base";
import { createContext, useContext, useEffect, useState, useCallback } from "react";
import { getCsrfToken } from "./csrf";
import { clearSessionLocalState } from "./auth-storage";

const API_URL = API_BASE;

interface User {
  id: string;
  first_name: string;
  last_name: string;
  email: string;
  email_verified: boolean;
  onboarded: boolean;
  /** Effective profile picture; null when the user has none. */
  avatar_url?: string | null;
  theme?: string;
  language?: string;
  /** ISO 3166-1 alpha-2 account country, used as a regional default. */
  country?: string | null;
}

interface AuthContextType {
  user: User | null;
  loading: boolean;
  signup: (data: SignupData) => Promise<void>;
  login: (data: LoginData) => Promise<User>;
  googleLogin: (idToken: string) => Promise<User>;
  facebookLogin: (accessToken: string) => Promise<User>;
  logout: (allDevices?: boolean, next?: string) => Promise<void>;
  forgotPassword: (email: string) => Promise<void>;
  resetPassword: (token: string, password: string) => Promise<void>;
  verifyEmail: (token: string) => Promise<void>;
  verifyOtp: (email: string, code: string) => Promise<void>;
  resendOtp: (email: string) => Promise<void>;
  refreshAuth: () => Promise<void>;
}

interface SignupData {
  first_name: string;
  last_name: string;
  email: string;
  password: string;
  business_type?: string;
  referral?: string;
  newsletter?: boolean;
  language?: string;
}

interface LoginData {
  email: string;
  password: string;
}

/**
 * Extract a human-readable message from an API error body.
 *
 * FastAPI sends `detail` as a string for HTTPException responses, but as an
 * array of `{loc, msg, type}` objects for 422 validation errors (for example
 * an email that fails EmailStr). Passing that array straight to `new Error()`
 * renders "[object Object]" in the UI, so handle every shape explicitly.
 */
export function apiErrorDetail(err: unknown, fallback: string): string {
  if (!err || typeof err !== "object") return fallback;
  const raw = (err as { detail?: unknown }).detail;
  if (typeof raw === "string" && raw.trim()) return raw;
  if (Array.isArray(raw)) {
    const messages = raw
      .map((item) => {
        if (typeof item === "string") return item;
        if (!item || typeof item !== "object") return "";
        const msg = (item as { msg?: unknown }).msg;
        return typeof msg === "string" ? msg : "";
      })
      .map((message) => message.trim())
      .filter(Boolean);
    if (messages.length > 0) return messages.join("; ");
  } else if (raw && typeof raw === "object") {
    const detail = raw as { message?: unknown; msg?: unknown };
    if (typeof detail.message === "string" && detail.message.trim()) {
      return detail.message;
    }
    if (typeof detail.msg === "string" && detail.msg.trim()) return detail.msg;
  }
  const message = (err as { message?: unknown }).message;
  if (typeof message === "string" && message.trim()) return message;
  return fallback;
}

const AuthContext = createContext<AuthContextType | null>(null);

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

function buildHeaders(isForm = false): Record<string, string> {
  const headers: Record<string, string> = {};
  if (!isForm) headers["Content-Type"] = "application/json";
  const csrf = getCsrfToken();
  if (csrf) headers["X-CSRF-Token"] = csrf;
  return headers;
  // Access token travels as httpOnly cookie — never exposed to JS,
  // never sent as an Authorization header. The browser attaches it
  // automatically via credentials: "include".
}

async function apiFetch(path: string, options: RequestInit = {}): Promise<Response> {
  const isForm = options.body instanceof FormData;
  const method = options.method || "GET";
  const headers = {
    ...buildHeaders(isForm),
    ...(options.headers as Record<string, string>),
  };

  const response = await fetch(`${API_URL}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });

  if (response.status === 401 && path !== "/api/v1/auth/refresh") {
    const refreshed = await refreshSession();
    if (refreshed) {
      return fetch(`${API_URL}${path}`, { ...options, headers: buildHeaders(isForm), credentials: "include" });
    }
    // Public pages must not bounce: auth pages would reload-loop, and /invite
    // visitors are anonymous by definition (they have no session yet).
    // Named `pathname`, NOT `path` — shadowing the `path` parameter here put
    // the whole 401 block in the temporal dead zone: the retry `fetch` above
    // evaluated `path` before this `const` initialized and threw
    // "Cannot access 'path' before initialization", so every successful
    // token refresh still ended in a bounce to /login.
    const pathname = typeof window !== "undefined" ? window.location.pathname : "";
    const publicPath =
      pathname.startsWith("/login") ||
      pathname.startsWith("/signup") ||
      pathname.startsWith("/forgot-password") ||
      pathname.startsWith("/reset-password") ||
      pathname.startsWith("/verify-email") ||
      pathname.startsWith("/verify-otp") ||
      pathname.startsWith("/invite") ||
      // Public catalog links and hosted review pages are opened by customers
      // with no session at all; the token in the URL is the credential.
      // Without this the provider's own anonymous /auth/me probe would bounce
      // every visitor to /login.
      pathname.startsWith("/catalog") ||
      pathname.startsWith("/review/") ||
      // OAuth consent: the page itself redirects to /login?next=<consent URL>
      // so returning from sign-in preserves the authorization request.
      pathname.startsWith("/mcp/authorize");
    if (typeof window !== "undefined" && !publicPath) {
      window.location.href = "/login";
    }
  }

  return response;
}

// Refresh tokens rotate and are single-use — a second use of an already
// rotated token is treated as theft and revokes EVERY session for the user.
// Concurrent 401s (sidebar + page + polling) must therefore share one refresh
// round-trip instead of racing each other with the same cookie.
let _refreshPromise: Promise<boolean> | null = null;

export function refreshSession(): Promise<boolean> {
  if (!_refreshPromise) {
    _refreshPromise = tryRefresh().finally(() => {
      _refreshPromise = null;
    });
  }
  return _refreshPromise;
}

async function tryRefresh(): Promise<boolean> {
  try {
    const res = await fetch(`${API_URL}/api/v1/auth/refresh`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
    });
    if (res.ok) {
      await res.json();
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

  const checkAuth = useCallback(async () => {
    try {
      const res = await apiFetch("/api/v1/auth/me");
      if (res.ok) {
        const data = await res.json();
        setUser(data);
      } else {
        setUser(null);
      }
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Defer the probe so the effect does not synchronously set state during
    // mount; checkAuth itself resolves over the network.
    const id = window.setTimeout(() => void checkAuth(), 0);
    return () => window.clearTimeout(id);
  }, [checkAuth]);

  const signup = async (data: SignupData) => {
    const res = await apiFetch("/api/v1/auth/signup", {
      method: "POST",
      body: JSON.stringify(data),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Signup failed"));
    }

    // No session is issued here: verify-otp establishes it after the code
    // check. Keeping signup session-free also keeps the response identical
    // for new and existing emails.
  };

  const login = async (data: LoginData) => {
    const res = await apiFetch("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify(data),
    });

    if (!res.ok) {
      const err = await res.json();
      const detail = (err as any).detail;
      // Backend returns {code: "email_not_verified"} as 403 for gated accounts.
      const error = new Error(typeof detail === "string" ? detail : detail?.message || "Login failed") as Error & { code?: string };
      if (typeof detail === "object" && detail?.code) error.code = detail.code;
      else if (res.status === 403) error.code = "email_not_verified";
      throw error;
    }

    const result = await res.json();
    setUser(result.user);
    return result.user as User;
  };

  const googleLogin = async (idToken: string): Promise<User> => {
    const res = await apiFetch("/api/v1/auth/google/verify", {
      method: "POST",
      body: JSON.stringify({ id_token: idToken }),
    });

    if (!res.ok) {
      const err = await res.json();
      const detail = (err as any).detail;
      throw new Error(typeof detail === "string" ? detail : "Google sign-in failed");
    }

    const result = await res.json();
    setUser(result.user);
    return result.user as User;
  };

  const facebookLogin = async (accessToken: string): Promise<User> => {
    const res = await apiFetch("/api/v1/auth/facebook/verify", {
      method: "POST",
      body: JSON.stringify({ access_token: accessToken }),
    });

    if (!res.ok) {
      const err = await res.json();
      const detail = (err as any).detail;
      throw new Error(typeof detail === "string" ? detail : "Facebook sign-in failed");
    }

    const result = await res.json();
    setUser(result.user);
    return result.user as User;
  };

  const logout = async (allDevices = false, next?: string) => {
    await apiFetch("/api/v1/auth/logout", {
      method: "POST",
      body: JSON.stringify({ all_devices: allDevices }),
    });
    clearSessionLocalState();
    setUser(null);
    // Invite acceptance passes its own path so sign-in returns there.
    window.location.href = next ? `/login?next=${encodeURIComponent(next)}` : "/login";
  };

  const forgotPassword = async (email: string) => {
    const res = await apiFetch("/api/v1/auth/forgot-password", {
      method: "POST",
      body: JSON.stringify({ email }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Request failed"));
    }
  };

  const resetPassword = async (token: string, password: string) => {
    const res = await apiFetch("/api/v1/auth/reset-password", {
      method: "POST",
      body: JSON.stringify({ token, password }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Reset failed"));
    }
  };

  const verifyEmail = async (token: string) => {
    const res = await apiFetch("/api/v1/auth/verify-email", {
      method: "POST",
      body: JSON.stringify({ token }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Verification failed"));
    }

    await checkAuth();
  };

  const verifyOtp = async (email: string, code: string) => {
    const res = await apiFetch("/api/v1/auth/verify-otp", {
      method: "POST",
      body: JSON.stringify({ email, code }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Verification failed"));
    }

    const result = await res.json();
    if (result.user) setUser(result.user);
  };

  const resendOtp = async (email: string) => {
    const res = await apiFetch("/api/v1/email/otp/request", {
      method: "POST",
      body: JSON.stringify({ email, purpose: "verification" }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => null);
      throw new Error(apiErrorDetail(err, "Could not resend code"));
    }
  };

  const refreshAuth = async () => {
    await checkAuth();
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        signup,
        login,
        googleLogin,
        facebookLogin,
        logout,
        forgotPassword,
        resetPassword,
        verifyEmail,
        verifyOtp,
        resendOtp,
        refreshAuth,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}
