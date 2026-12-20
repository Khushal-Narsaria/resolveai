import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { humanize, relative } from "../api/format";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Loading, PageHeader, PriorityBadge, Select, SlaBadge, StatusBadge, errorMessage, td, th } from "../components/ui";
import { keys, useQueues, useTickets, type TicketFilters } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import type { Ticket } from "../types";

const STATUS_GROUPS: Record<string, string[] | undefined> = {
  active: ["OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED"],
  open: ["OPEN"],
  in_progress: ["ASSIGNED", "IN_PROGRESS"],
  waiting: ["WAITING_CUSTOMER"],
  escalated: ["ESCALATED"],
  resolved: ["RESOLVED", "CLOSED"],
  all: undefined,
};

/** Agent queue: search and filter by category (queue), priority and SLA; claim eligible unassigned tickets. */
export default function AgentQueuePage() {
  const { user, has } = useAuth();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [cursors, setCursors] = useState<(string | null)[]>([null]);
  const [claimError, setClaimError] = useState<string | null>(null);
  const [claiming, setClaiming] = useState<number | null>(null);
  const queues = useQueues();

  const group = params.get("status") ?? "active";
  const filters: TicketFilters = {
    status: STATUS_GROUPS[group],
    queue_id: params.get("queue") ? Number(params.get("queue")) : undefined,
    assigned: (params.get("assigned") as "me" | "none" | null) ?? undefined,
    q: params.get("q") ?? undefined,
    sort: (params.get("sort") as "created" | "sla" | null) ?? "sla",
    analysis_status: params.get("triage") ? "NEEDS_TRIAGE" : undefined,
    cursor: cursors[cursors.length - 1],
    limit: 25,
  };
  const priority = params.get("priority") ?? "";
  const sla = params.get("sla") ?? "";
  const tickets = useTickets({ ...filters, priority: priority || undefined, sla: (sla || undefined) as TicketFilters["sla"] });

  function set(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setCursors([null]);
  }

  async function claim(t: Ticket) {
    setClaimError(null);
    setClaiming(t.id);
    try {
      await api(`/tickets/${t.id}/assign`, { method: "POST", body: { version: t.version } });
      await qc.invalidateQueries({ queryKey: keys.tickets });
      navigate(`/tickets/${t.id}`);
    } catch (err) {
      setClaimError(`Ticket #${t.id}: ${errorMessage(err)}`);
      await qc.invalidateQueries({ queryKey: keys.tickets });
    } finally {
      setClaiming(null);
    }
  }

  const canClaim = has("tickets.claim");
  return (
    <>
      <PageHeader
        title="Ticket queue"
        subtitle={user?.queue_code ? `Your queue: ${humanize(user.queue_code)}. Sorted by resolution deadline by default.` : "All queues"}
      />
      <Card>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-7">
          <div className="lg:col-span-2">
            <Input label="Search subject or #id" defaultValue={params.get("q") ?? ""} onKeyDown={(e) => e.key === "Enter" && set("q", (e.target as HTMLInputElement).value.trim())} onBlur={(e) => set("q", e.target.value.trim())} />
          </div>
          <Select label="Status" value={group} onChange={(e) => set("status", e.target.value === "active" ? "" : e.target.value)}>
            <option value="active">Active</option>
            <option value="open">Open</option>
            <option value="in_progress">Assigned / in progress</option>
            <option value="waiting">Waiting on customer</option>
            <option value="escalated">Escalated</option>
            <option value="resolved">Resolved / closed</option>
            <option value="all">All</option>
          </Select>
          <Select label="Category" value={params.get("queue") ?? ""} onChange={(e) => set("queue", e.target.value)}>
            <option value="">All I can see</option>
            {queues.data?.map((q) => (
              <option key={q.id} value={q.id}>
                {q.name}
              </option>
            ))}
          </Select>
          <Select label="Priority" value={priority} onChange={(e) => set("priority", e.target.value)}>
            <option value="">Any</option>
            {["URGENT", "HIGH", "MEDIUM", "LOW"].map((p) => (
              <option key={p} value={p}>
                {humanize(p)}
              </option>
            ))}
          </Select>
          <Select label="SLA" value={sla} onChange={(e) => set("sla", e.target.value)}>
            <option value="">Any</option>
            <option value="at_risk">At risk</option>
            <option value="breached">Breached</option>
          </Select>
          <Select label="Assignment" value={params.get("assigned") ?? ""} onChange={(e) => set("assigned", e.target.value)}>
            <option value="">Anyone</option>
            {canClaim && <option value="me">Assigned to me</option>}
            <option value="none">Unassigned</option>
          </Select>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-4 text-xs text-slate-600">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={!!params.get("triage")} onChange={(e) => set("triage", e.target.checked ? "1" : "")} />
            Needs manual triage only
          </label>
          <label className="flex items-center gap-1.5">
            Sort
            <select className="rounded border border-slate-300 px-1 py-0.5" value={filters.sort} onChange={(e) => set("sort", e.target.value === "sla" ? "" : e.target.value)}>
              <option value="sla">Resolution deadline (soonest first)</option>
              <option value="created">Newest first</option>
            </select>
          </label>
        </div>
      </Card>

      {claimError && (
        <div className="mt-3">
          <ErrorBox error={new Error(claimError)} />
        </div>
      )}

      <Card className="mt-4">
        {tickets.isLoading ? (
          <Loading />
        ) : tickets.isError ? (
          <ErrorBox error={tickets.error} onRetry={() => tickets.refetch()} />
        ) : !tickets.data?.items.length ? (
          <EmptyState title="No tickets match these filters" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <caption className="sr-only">Tickets</caption>
              <thead>
                <tr className="border-b border-slate-200">
                  <th className={th}>#</th>
                  <th className={th}>Subject</th>
                  <th className={th}>Category / intent</th>
                  <th className={th}>Priority</th>
                  <th className={th}>Status</th>
                  <th className={th}>SLA</th>
                  <th className={th}>Assignee</th>
                  <th className={th}>Created</th>
                  <th className={th}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {tickets.data.items.map((t) => (
                  <tr key={t.id} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
                    <td className={td}>{t.id}</td>
                    <td className={td}>
                      <Link to={`/tickets/${t.id}`} className="font-medium text-brand-700 hover:underline">
                        {t.subject}
                      </Link>
                      {t.is_synthetic && <span className="ml-1 text-xs text-slate-400">(synthetic)</span>}
                    </td>
                    <td className={td}>
                      <div className="flex flex-col gap-0.5">
                        <span>{humanize(t.queue_code)}</span>
                        <span className="text-xs text-slate-500">{t.intent ? humanize(t.intent) : "—"}</span>
                        {t.analysis_status === "NEEDS_TRIAGE" && <Badge tone="amber">Needs triage</Badge>}
                      </div>
                    </td>
                    <td className={td}>
                      <PriorityBadge priority={t.priority} />
                    </td>
                    <td className={td}>
                      <StatusBadge status={t.status} />
                    </td>
                    <td className={td}>{t.sla ? <SlaBadge state={t.sla.resolution} /> : "—"}</td>
                    <td className={td}>{t.assignee_name ?? <span className="text-slate-400">Unassigned</span>}</td>
                    <td className={`${td} whitespace-nowrap text-slate-500`}>{relative(t.created_at)}</td>
                    <td className={td}>
                      {canClaim && !t.assignee_agent_id && ["OPEN", "ESCALATED"].includes(t.status) && t.queue_id === user?.queue_id && (
                        <Button variant="secondary" busy={claiming === t.id} onClick={() => claim(t)}>
                          Claim
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="mt-3 flex items-center justify-between text-sm">
          <Button variant="secondary" disabled={cursors.length === 1} onClick={() => setCursors((c) => c.slice(0, -1))}>
            Previous
          </Button>
          <span className="text-xs text-slate-500">Page {cursors.length}</span>
          <Button variant="secondary" disabled={!tickets.data?.next_cursor} onClick={() => setCursors((c) => [...c, tickets.data!.next_cursor!])}>
            Next
          </Button>
        </div>
      </Card>
    </>
  );
}
