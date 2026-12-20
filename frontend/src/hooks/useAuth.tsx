import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import * as client from "../api/client";
import type { Me, Role, Session } from "../types";

type Status = "loading" | "signed_in" | "signed_out";

interface AuthState {
  status: Status;
  user: Me | null;
  login: (email: string, password: string) => Promise<Me>;
  register: (email: string, password: string, name: string) => Promise<Me>;
  logout: () => Promise<void>;
  has: (permission: string) => boolean;
  is: (role: Role) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

/** Session state lives in React context (no global store needed). The access token stays in memory; a reload
 * restores the session through the HttpOnly refresh cookie. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<Me | null>(null);

  useEffect(() => {
    client.setSessionListener((session: Session | null) => {
      setUser(session?.user ?? null);
      setStatus(session ? "signed_in" : "signed_out");
    });
    void client.refreshSession().then((s) => {
      if (!s) setStatus("signed_out");
    });
  }, []);

  const login = useCallback(async (email: string, password: string) => (await client.login(email, password)).user, []);
  const register = useCallback(async (email: string, password: string, name: string) => (await client.register(email, password, name)).user, []);
  const logout = useCallback(() => client.logout(), []);
  const value = useMemo<AuthState>(
    () => ({
      status,
      user,
      login,
      register,
      logout,
      has: (p) => !!user?.permissions.includes(p),
      is: (r) => !!user?.roles.includes(r),
    }),
    [status, user, login, register, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}

/** Where each role lands after signing in. */
export function homeFor(user: Me | null): string {
  if (!user) return "/login";
  if (user.roles.includes("ADMIN")) return "/admin";
  if (user.roles.includes("AGENT")) return "/agent";
  return "/support";
}
