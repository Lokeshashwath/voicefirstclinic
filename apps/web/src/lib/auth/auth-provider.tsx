"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { api, onSessionChange, readCookie, refreshSession, setSession, unwrap, type Me } from "@/lib/api/client";

type Status = "loading" | "authenticated" | "anonymous";

/** A password sign-in either signs in, or asks for the second factor. */
export type LoginResult = { user: Me } | { challenge: string };

interface AuthContextValue {
  status: Status;
  user: Me | null;
  login: (email: string, password: string) => Promise<LoginResult>;
  completeMfa: (challenge: string, code: string) => Promise<Me>;
  logout: () => Promise<void>;
  can: (permission: string) => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<Me | null>(null);
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const unsubscribe = onSessionChange((session) => {
      if (refreshTimer.current) clearTimeout(refreshTimer.current);
      if (session) {
        setUser(session.user);
        setStatus("authenticated");
        // Refresh a minute before the access token expires.
        const ms = Math.max(30, session.expires_in - 60) * 1000;
        refreshTimer.current = setTimeout(() => void refreshSession(), ms);
      } else {
        setUser(null);
        setStatus("anonymous");
      }
    });
    void refreshSession().then((session) => {
      if (!session) setStatus("anonymous");
    });
    return () => {
      unsubscribe();
      if (refreshTimer.current) clearTimeout(refreshTimer.current);
    };
  }, []);

  const login = useCallback(async (email: string, password: string): Promise<LoginResult> => {
    const result = await unwrap(api.POST("/api/v1/auth/login", { body: { email, password } }));
    if ("mfa_required" in result) return { challenge: result.challenge };
    setSession(result);
    return { user: result.user };
  }, []);

  const completeMfa = useCallback(async (challenge: string, code: string) => {
    const session = await unwrap(api.POST("/api/v1/auth/login/mfa", { body: { challenge, code } }));
    setSession(session);
    return session.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      await fetch("/api/v1/auth/logout", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": readCookie("cc_csrf") ?? "" },
      });
    } finally {
      setSession(null);
    }
  }, []);

  const can = useCallback((permission: string) => !!user?.permissions.includes(permission), [user]);

  const value = useMemo(
    () => ({ status, user, login, completeMfa, logout, can }),
    [status, user, login, completeMfa, logout, can],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
