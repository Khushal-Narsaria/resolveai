import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useNotifications } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import { useLiveUpdates, type LiveState } from "../hooks/useLive";

interface NavItem {
  to: string;
  label: string;
  show: boolean;
}

const liveText: Record<LiveState, string> = {
  connecting: "Connecting",
  open: "Live",
  reconnecting: "Reconnecting",
  offline: "Offline",
  disabled: "Live updates off",
};

/** App shell: left navigation (Dashboard / Tickets / Knowledge / Analytics), top bar with unread badge and session. */
export function Layout() {
  const { user, is, has, logout } = useAuth();
  const navigate = useNavigate();
  const live = useLiveUpdates();
  const unread = useNotifications().data?.unread ?? 0;
  const staff = is("AGENT") || is("ADMIN");

  const nav: NavItem[] = [
    { to: "/support", label: "My tickets", show: is("CUSTOMER") },
    { to: "/admin", label: "Dashboard", show: is("ADMIN") },
    { to: "/agent", label: "Tickets", show: staff },
    { to: "/knowledge", label: "Knowledge", show: staff },
    { to: "/evaluation", label: "Analytics", show: has("models.read") },
    { to: "/notifications", label: "Notifications", show: true },
    { to: "/settings", label: "Settings", show: true },
  ];

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside className="hidden w-56 shrink-0 flex-col border-r border-slate-200 bg-white md:flex">
        <div className="flex items-center gap-2 px-4 py-4">
          <img src="/favicon.svg" alt="" className="h-7 w-7" />
          <span className="text-base font-semibold text-slate-900">ResolveAI</span>
        </div>
        <nav aria-label="Main" className="flex flex-1 flex-col gap-0.5 px-2">
          {nav
            .filter((n) => n.show)
            .map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                className={({ isActive }) =>
                  `flex items-center justify-between rounded-md px-3 py-2 text-sm ${isActive ? "bg-brand-50 font-medium text-brand-800" : "text-slate-700 hover:bg-slate-100"}`
                }
              >
                {n.label}
                {n.to === "/notifications" && unread > 0 && (
                  <span className="rounded-full bg-brand-700 px-1.5 text-xs font-semibold text-white" aria-label={`${unread} unread`}>
                    {unread}
                  </span>
                )}
              </NavLink>
            ))}
        </nav>
        <p className="px-4 py-3 text-xs text-slate-500" aria-live="polite">
          <span aria-hidden className={live === "open" ? "text-emerald-600" : "text-amber-600"}>
            ●
          </span>{" "}
          {liveText[live]}
        </p>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-2">
          <nav aria-label="Main (compact)" className="flex gap-2 overflow-x-auto md:hidden">
            {nav
              .filter((n) => n.show)
              .map((n) => (
                <NavLink key={n.to} to={n.to} className="whitespace-nowrap text-sm text-slate-700">
                  {n.label}
                  {n.to === "/notifications" && unread > 0 ? ` (${unread})` : ""}
                </NavLink>
              ))}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-sm">
            <span className="text-slate-600">
              {user?.display_name}
              <span className="ml-1 text-xs text-slate-400">
                {user?.roles.join(", ").toLowerCase()}
                {user?.queue_code ? ` · ${user.queue_code}` : ""}
              </span>
            </span>
            <button
              type="button"
              className="rounded-md border border-slate-300 px-2.5 py-1 text-sm hover:bg-slate-50"
              onClick={async () => {
                await logout();
                navigate("/login");
              }}
            >
              Sign out
            </button>
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-7xl flex-1 p-4 md:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
