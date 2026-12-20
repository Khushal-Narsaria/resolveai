import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { formatDate, relative } from "../api/format";
import { Button, Card, EmptyState, ErrorBox, Loading, PageHeader } from "../components/ui";
import { keys, useNotifications } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import type { Notification } from "../types";

export default function NotificationsPage() {
  const qc = useQueryClient();
  const { is } = useAuth();
  const [unreadOnly, setUnreadOnly] = useState(false);
  const list = useNotifications(unreadOnly);
  const [error, setError] = useState<unknown>(null);

  async function act(path: string) {
    setError(null);
    try {
      await api(path, { method: "POST" });
      await qc.invalidateQueries({ queryKey: keys.notifications });
    } catch (err) {
      setError(err);
    }
  }

  const link = (n: Notification) => {
    if (n.entity_type === "ticket") return is("CUSTOMER") ? `/support/tickets/${n.entity_id}` : `/tickets/${n.entity_id}`;
    if (n.entity_type === "article") return "/knowledge";
    if (n.entity_type === "report") return "/admin";
    return null;
  };

  return (
    <>
      <PageHeader
        title="Notifications"
        subtitle={list.data ? `${list.data.unread} unread` : undefined}
        actions={
          <>
            <label className="flex items-center gap-1.5 text-sm text-slate-600">
              <input type="checkbox" checked={unreadOnly} onChange={(e) => setUnreadOnly(e.target.checked)} />
              Unread only
            </label>
            <Button variant="secondary" disabled={!list.data?.unread} onClick={() => act("/notifications/read-all")}>
              Mark all read
            </Button>
          </>
        }
      />
      {error ? <ErrorBox error={error} /> : null}
      <Card>
        {list.isLoading ? (
          <Loading />
        ) : list.isError ? (
          <ErrorBox error={list.error} onRetry={() => list.refetch()} />
        ) : !list.data?.items.length ? (
          <EmptyState title={unreadOnly ? "No unread notifications" : "No notifications yet"} />
        ) : (
          <ul className="divide-y divide-slate-100">
            {list.data.items.map((n) => {
              const to = link(n);
              return (
                <li key={n.id} className={`flex flex-wrap items-start justify-between gap-3 py-3 ${n.read_at ? "" : "font-medium"}`}>
                  <div>
                    <p className="text-sm text-slate-900">
                      {!n.read_at && <span className="sr-only">Unread: </span>}
                      {!n.read_at && <span aria-hidden className="mr-1.5 inline-block h-2 w-2 rounded-full bg-brand-600" />}
                      {to ? (
                        <Link to={to} className="hover:underline" onClick={() => !n.read_at && act(`/notifications/${n.id}/read`)}>
                          {n.title}
                        </Link>
                      ) : (
                        n.title
                      )}
                    </p>
                    <p className="text-sm font-normal text-slate-600">{n.body}</p>
                    <time className="text-xs font-normal text-slate-500" dateTime={n.created_at} title={formatDate(n.created_at)}>
                      {relative(n.created_at)}
                    </time>
                  </div>
                  {!n.read_at && (
                    <Button variant="ghost" onClick={() => act(`/notifications/${n.id}/read`)}>
                      Mark read
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </>
  );
}
