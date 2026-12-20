import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, api } from "../api/client";
import { formatDate, humanize, pct, relative } from "../api/format";
import { ArticleSearch } from "../components/ArticleSearch";
import { Duplicates, Recommendations } from "../components/Recommendations";
import { Attachments, Composer, Conversation, Timeline } from "../components/TicketParts";
import { Badge, Button, Card, ErrorBox, Input, Loading, PageHeader, PriorityBadge, Select, SlaBadge, StatusBadge, Tabs, Textarea, errorMessage } from "../components/ui";
import { keys, useAgents, useIntents, useQueues, useTicket } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import type { Priority, TicketDetail, TicketStatus } from "../types";

const ACTION_LABEL: Partial<Record<TicketStatus, string>> = {
  IN_PROGRESS: "Start work",
  WAITING_CUSTOMER: "Wait for customer",
  RESOLVED: "Resolve",
  CLOSED: "Close",
  ESCALATED: "Escalate",
  OPEN: "Reopen",
};

function StatusControls({ ticket, resolutionArticle, clearArticle }: { ticket: TicketDetail; resolutionArticle: { id: number; title: string } | null; clearArticle: () => void }) {
  const qc = useQueryClient();
  const [target, setTarget] = useState<TicketStatus | null>(null);
  const [reason, setReason] = useState("");
  const [summary, setSummary] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit() {
    if (!target) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/tickets/${ticket.id}/transition`, {
        method: "POST",
        body: {
          to_status: target,
          version: ticket.version,
          reason: reason.trim() || undefined,
          resolution_summary: target === "RESOLVED" ? summary.trim() : undefined,
          resolution_article_id: target === "RESOLVED" ? resolutionArticle?.id : undefined,
        },
      });
      setTarget(null);
      setReason("");
      setSummary("");
      clearArticle();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
      await qc.invalidateQueries({ queryKey: keys.ticket(ticket.id) });
      await qc.invalidateQueries({ queryKey: keys.tickets });
    }
  }

  if (!ticket.allowed_transitions.length) return <p className="text-sm text-slate-500">No status changes are available to you for this ticket.</p>;
  const needsReason = target === "ESCALATED";
  const invalid = (needsReason && reason.trim().length < 5) || (target === "RESOLVED" && summary.trim().length < 10);
  const conflict = error instanceof ApiError && error.code === "VERSION_CONFLICT";
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {ticket.allowed_transitions.map((s) => (
          <Button key={s} variant={target === s ? "primary" : "secondary"} onClick={() => setTarget(target === s ? null : s)} aria-pressed={target === s}>
            {ACTION_LABEL[s] ?? humanize(s)}
          </Button>
        ))}
      </div>
      {target && (
        <div className="space-y-2 rounded-md bg-slate-50 p-3">
          {target === "RESOLVED" && (
            <>
              <Textarea label="Resolution summary (visible to the customer)" rows={3} value={summary} onChange={(e) => setSummary(e.target.value)} maxLength={4000} hint="At least 10 characters" />
              <p className="text-xs text-slate-600">
                Resolution article:{" "}
                {resolutionArticle ? (
                  <>
                    <strong>{resolutionArticle.title}</strong>{" "}
                    <button type="button" className="text-brand-700 underline" onClick={clearArticle}>
                      remove
                    </button>
                  </>
                ) : (
                  "none (optional; pick one from the recommendations or search)"
                )}
              </p>
            </>
          )}
          {target !== "RESOLVED" && (
            <Input label={needsReason ? "Reason (required)" : "Reason (optional)"} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
          )}
          {target === "ESCALATED" && <p className="text-xs text-slate-600">Escalation moves the ticket to the escalations queue and ends the current assignment.</p>}
          <Button onClick={submit} busy={busy} disabled={invalid}>
            Confirm: {ACTION_LABEL[target] ?? humanize(target)}
          </Button>
        </div>
      )}
      {error ? <ErrorBox error={conflict ? new Error("Someone else changed this ticket. It has been reloaded; check the latest state and try again.") : error} /> : null}
    </div>
  );
}

function Assignment({ ticket }: { ticket: TicketDetail }) {
  const qc = useQueryClient();
  const { has } = useAuth();
  const agents = useAgents(has("tickets.assign"));
  const [agentId, setAgentId] = useState("");
  const [override, setOverride] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function assign(body: Record<string, unknown>) {
    setBusy(true);
    setError(null);
    try {
      await api(`/tickets/${ticket.id}/assign`, { method: "POST", body: { version: ticket.version, ...body } });
      setAgentId("");
      setOverride("");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
      await qc.invalidateQueries({ queryKey: keys.ticket(ticket.id) });
      await qc.invalidateQueries({ queryKey: keys.tickets });
    }
  }

  const atCapacity = error instanceof ApiError && error.code === "AGENT_AT_CAPACITY";
  const eligible = agents.data?.filter((a) => a.active && (a.queue_id === ticket.queue_id || ticket.queue_code === "ESCALATIONS" || ticket.queue_code === "TRIAGE")) ?? [];
  const others = agents.data?.filter((a) => a.active && !eligible.includes(a)) ?? [];
  return (
    <div className="space-y-2 text-sm">
      <p>
        Assignee: <strong>{ticket.assignee_name ?? "Unassigned"}</strong>
      </p>
      {has("tickets.claim") && !ticket.assignee_agent_id && ["OPEN", "ESCALATED"].includes(ticket.status) && (
        <Button variant="secondary" busy={busy} onClick={() => assign({})}>
          Claim ticket
        </Button>
      )}
      {has("tickets.assign") && !["RESOLVED", "CLOSED"].includes(ticket.status) && (
        <div className="space-y-2">
          <Select label={ticket.assignee_agent_id ? "Reassign to" : "Assign to"} value={agentId} onChange={(e) => setAgentId(e.target.value)}>
            <option value="">Choose an agent</option>
            <optgroup label="Same queue">
              {eligible.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} · {a.load}/{a.capacity} open
                </option>
              ))}
            </optgroup>
            <optgroup label="Other queues">
              {others.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name} ({a.queue}) · {a.load}/{a.capacity}
                </option>
              ))}
            </optgroup>
          </Select>
          {atCapacity && <Input label="Override reason (agent is at capacity)" value={override} onChange={(e) => setOverride(e.target.value)} maxLength={300} />}
          <Button busy={busy} disabled={!agentId || (atCapacity && override.trim().length < 3)} onClick={() => assign({ agent_id: Number(agentId), override_reason: override.trim() || undefined })}>
            {ticket.assignee_agent_id ? "Reassign" : "Assign"}
          </Button>
        </div>
      )}
      {error && !atCapacity ? <ErrorBox error={error} /> : null}
      {atCapacity && <p className="text-xs text-amber-800">{errorMessage(error)}. Give a reason to assign anyway.</p>}
    </div>
  );
}

function Triage({ ticket }: { ticket: TicketDetail }) {
  const qc = useQueryClient();
  const queues = useQueues();
  const intents = useIntents();
  const [queueId, setQueueId] = useState(String(ticket.queue_id));
  const [intentId, setIntentId] = useState("");
  const [priority, setPriority] = useState<Priority>(ticket.priority);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await api(`/tickets/${ticket.id}`, {
        method: "PATCH",
        body: { version: ticket.version, queue_id: Number(queueId), priority, intent_id: intentId ? Number(intentId) : undefined },
      });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
      await qc.invalidateQueries({ queryKey: keys.ticket(ticket.id) });
      await qc.invalidateQueries({ queryKey: keys.tickets });
    }
  }

  const visibleIntents = intents.data?.filter((i) => String(i.queue_id) === queueId) ?? [];
  return (
    <div className="space-y-2">
      {ticket.analysis_status === "NEEDS_TRIAGE" && (
        <p className="text-xs text-amber-800">{ticket.triage_reason ?? "The classifier was not confident enough to route this ticket."} Please set the category.</p>
      )}
      <Select label="Queue" value={queueId} onChange={(e) => { setQueueId(e.target.value); setIntentId(""); }}>
        {queues.data?.map((q) => (
          <option key={q.id} value={q.id}>
            {q.name}
          </option>
        ))}
      </Select>
      <Select label="Intent" value={intentId} onChange={(e) => setIntentId(e.target.value)}>
        <option value="">{ticket.intent ? `Keep: ${humanize(ticket.intent)}` : "Not set"}</option>
        {visibleIntents.map((i) => (
          <option key={i.id} value={i.id}>
            {humanize(i.name)}
          </option>
        ))}
      </Select>
      <Select label="Priority" value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
        {(["LOW", "MEDIUM", "HIGH", "URGENT"] as Priority[]).map((p) => (
          <option key={p} value={p}>
            {humanize(p)}
          </option>
        ))}
      </Select>
      <Button variant="secondary" busy={busy} onClick={save}>
        Save triage
      </Button>
      {error ? <ErrorBox error={error} /> : null}
    </div>
  );
}

function Insights({ ticket }: { ticket: TicketDetail }) {
  const p = ticket.prediction;
  if (!p) return <p className="text-sm text-slate-500">No prediction for this ticket{ticket.analysis_status === "PENDING" ? " yet" : ""}.</p>;
  return (
    <div className="space-y-2 text-sm">
      <p>
        Predicted intent: <strong>{humanize(p.intent)}</strong> <span className="text-slate-500">({pct(p.confidence, 0)} confidence)</span>
      </p>
      <p className="text-xs text-slate-600">{p.routed ? "Confident enough to route automatically." : "Below the routing threshold: sent for manual triage."}</p>
      <details className="text-xs">
        <summary className="cursor-pointer text-slate-600">Other likely intents</summary>
        <ul className="mt-1 space-y-0.5">
          {p.top_k.map((k) => (
            <li key={k.intent}>
              {humanize(k.intent)}: {pct(k.probability, 1)}
            </li>
          ))}
        </ul>
      </details>
      {p.sentiment === "negative" && (
        <p>
          <Badge tone="amber">Negative tone flagged for review</Badge>
          <span className="ml-1 text-xs text-slate-500">Heuristic; never used to set priority.</span>
        </p>
      )}
    </div>
  );
}

export default function TicketWorkspacePage() {
  const id = Number(useParams().id);
  const ticket = useTicket(id);
  const { has } = useAuth();
  const [panel, setPanel] = useState<"matches" | "search" | "duplicates">("matches");
  const [article, setArticle] = useState<{ id: number; title: string } | null>(null);

  if (ticket.isLoading) return <Loading />;
  if (ticket.isError) return <ErrorBox error={ticket.error} onRetry={() => ticket.refetch()} />;
  const t = ticket.data!;
  const pick = (articleId: number, title: string) => setArticle({ id: articleId, title });

  return (
    <>
      <Link to="/agent" className="text-sm text-brand-700 hover:underline">
        ← Queue
      </Link>
      <PageHeader
        title={`#${t.id} ${t.subject}`}
        subtitle={
          <>
            {t.customer_name} · opened {relative(t.created_at)} · {humanize(t.queue_code)}
            {t.is_synthetic ? " · synthetic record" : ""}
          </>
        }
        actions={
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge status={t.status} />
            <PriorityBadge priority={t.priority} />
            {t.sla && <SlaBadge state={t.sla.first_response} label="First response" />}
            {t.sla && <SlaBadge state={t.sla.resolution} label="Resolution" />}
          </div>
        }
      />
      <div className="grid gap-4 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-7">
          <Card title="Status">
            <StatusControls ticket={t} resolutionArticle={article} clearArticle={() => setArticle(null)} />
            {t.sla && (
              <p className="mt-3 text-xs text-slate-500">
                First response due {formatDate(t.sla.first_response_due_at)} · resolution due {formatDate(t.sla.resolution_due_at)}
              </p>
            )}
          </Card>
          <Card title="Conversation">
            <Conversation ticketId={id} staff />
            {t.status !== "CLOSED" && (
              <div className="mt-4 border-t border-slate-100 pt-4">
                <Composer ticketId={id} staff />
              </div>
            )}
          </Card>
          {t.resolution_summary && (
            <Card title="Resolution">
              <p className="whitespace-pre-line text-sm">{t.resolution_summary}</p>
            </Card>
          )}
        </div>
        <aside className="space-y-4 lg:col-span-5" aria-label="Ticket context">
          <Card>
            <Tabs
              label="Assistance"
              value={panel}
              onChange={setPanel}
              tabs={[
                { id: "matches", label: "Recommended articles" },
                { id: "search", label: "Search" },
                { id: "duplicates", label: "Related tickets" },
              ]}
            />
            {panel === "matches" && <Recommendations ticket={t} canDecide={has("matches.decide")} onUse={pick} />}
            {panel === "search" && <ArticleSearch allowKeyword onPick={pick} />}
            {panel === "duplicates" && <Duplicates ticket={t} />}
          </Card>
          <Card title="Intent and routing">
            <Insights ticket={t} />
          </Card>
          <Card title="Assignment">
            <Assignment ticket={t} />
          </Card>
          {!["RESOLVED", "CLOSED"].includes(t.status) && (
            <Card title="Triage">
              <Triage key={t.version} ticket={t} />
            </Card>
          )}
          <Card title="Attachments">
            <Attachments ticket={t} canUpload={t.status !== "CLOSED"} />
          </Card>
          <Card title="History">
            <Timeline ticket={t} />
          </Card>
        </aside>
      </div>
    </>
  );
}
