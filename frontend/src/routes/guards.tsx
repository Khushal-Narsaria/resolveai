import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { Loading } from "../components/ui";
import { homeFor, useAuth } from "../hooks/useAuth";
import type { Role } from "../types";

/** Route guards are for UX only: every request is authorised again on the server. */
export function RequireAuth({ children, roles }: { children: ReactNode; roles?: Role[] }) {
  const { status, user } = useAuth();
  const location = useLocation();
  if (status === "loading") return <Loading label="Restoring session" />;
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (roles && !roles.some((r) => user.roles.includes(r))) return <Navigate to={homeFor(user)} replace />;
  return <>{children}</>;
}

export function HomeRedirect() {
  const { status, user } = useAuth();
  if (status === "loading") return <Loading label="Restoring session" />;
  return <Navigate to={homeFor(user)} replace />;
}
