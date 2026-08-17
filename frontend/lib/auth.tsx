"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { ApiError, auth, clearToken, getToken, setToken, type User } from "./api";

type AuthState = {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<User | null>;
  resetPassword: (newPassword: string) => Promise<User | null>;
  logout: () => void;
  clearSession: () => void;
};

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  const pathname = usePathname();

  const loadUser = useCallback(async () => {
    if (!getToken()) {
      setUser(null);
      setLoading(false);
      return null;
    }
    try {
      const loaded = await auth.me();
      setUser(loaded);
      return loaded;
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) clearToken();
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Session bootstrap on mount: checks the cookie and, if present,
    // verifies it against the backend. The no-token branch inside
    // loadUser sets state synchronously (no session to await), which is
    // correct here, not an accidental cascading render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    loadUser();
  }, [loadUser]);

  useEffect(() => {
    // Centralizes the must_reset_password invariant on the frontend, mirroring
    // the backend's single choke point in get_current_user — a page reload
    // landing mid-flow gets caught here too, not just the login redirect.
    if (user?.must_reset_password && pathname !== "/reset-password") {
      router.replace("/reset-password");
    }
  }, [user, pathname, router]);

  useEffect(() => {
    // Platform admins operate entirely under /admin — /orgs is the tenant
    // app, not theirs, regardless of whether they also happen to hold an org
    // membership. Gated on !must_reset_password so this can't race the reset
    // redirect above and skip it.
    if (user && !user.must_reset_password && user.is_platform_admin && pathname.startsWith("/orgs")) {
      router.replace("/admin/orgs");
    }
  }, [user, pathname, router]);

  useEffect(() => {
    // Mirror image of the guard above: /admin is the operator console, not
    // the tenant app — an authenticated non-platform-admin has no business
    // there even though the cookie-presence-only proxy lets the request
    // through. This is the actual access gate; the proxy only decides
    // logged-in-vs-not.
    if (user && !user.must_reset_password && !user.is_platform_admin && pathname.startsWith("/admin")) {
      router.replace("/orgs");
    }
  }, [user, pathname, router]);

  const login = useCallback(
    async (email: string, password: string) => {
      const { session_token } = await auth.login(email, password);
      setToken(session_token);
      return loadUser();
    },
    [loadUser]
  );

  const resetPassword = useCallback(async (newPassword: string) => {
    const updated = await auth.resetPassword(newPassword);
    setUser(updated);
    return updated;
  }, []);

  const clearSession = useCallback(() => {
    auth.logout().catch(() => {
      // Session may already be gone server-side — clearing local state below
      // is what actually matters for the user.
    });
    clearToken();
    setUser(null);
  }, []);

  const logout = useCallback(() => {
    const wasPlatformAdmin = user?.is_platform_admin ?? false;
    clearSession();
    router.push(wasPlatformAdmin ? "/admin" : "/login");
  }, [clearSession, router, user]);

  return (
    <AuthContext.Provider value={{ user, loading, login, resetPassword, logout, clearSession }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
