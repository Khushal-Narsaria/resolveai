import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { formatDate } from "../api/format";
import { Attachments, Composer, Conversation, Timeline } from "../components/TicketParts";
import { Button, Card, ErrorBox, Input, Loading, PageHeader, StatusBadge, Textarea } from "../components/ui";
import { useTicket, useTicketMutation } from "../hooks/queries";
import type { TicketDetail } from "../types";

function Feedback({ ticket }: { ticket: TicketDetail }) {
  const [rating, setRating] = useState(0);
  const [text, setText] = useState("");
  const submit = useTicketMutation(ticket.id, () => api(`/tickets/${ticket.id}/feedback`, { method: "POST", body: { rating, feedback: text.trim() || undefined } }));

  if (ticket.feedback)
    return (
      <p className="text-sm text-slate-700">
        You rated this ticket <strong>{ticket.feedback.rating} / 5</strong>. Thank you.
      </p>
    );
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        submit.mutate(undefined);
      }}
      className="space-y-2"
    >
      <fieldset>
        <legend className="text-xs font-medium text-slate-700">How satisfied are you with the resolution?</legend>
        <div className="mt-1 flex gap-1">
          {[1, 2, 3, 4, 5].map((n) => (
            <label key={n} className={`cursor-pointer rounded-md border px-3 py-1 text-sm ${rating === n ? "border-brand-700 bg-brand-50 font-semibold" : "border-slate-300"}`}>
              <input type="radio" name="rating" value={n} className="sr-only" checked={rating === n} onChange={() => setRating(n)} />
              {n}
            </label>
          ))}
        </div>
        <p className="mt-1 text-xs text-slate-500">1 = very dissatisfied, 5 = very satisfied</p>
      </fieldset>
      <Textarea label="Comments (optional)" rows={2} value={text} onChange={(e) => setText(e.target.value)} maxLength={2000} />
      {submit.isError && <ErrorBox error={submit.error} />}
      <Button type="submit" disabled={!rating} busy={submit.isPending}>
        Send feedback
      </Button>
    </form>
  );
}

function Reopen({ ticket }: { ticket: TicketDetail }) {
  const [reason, setReason] = useState("");
  const reopen = useTicketMutation(ticket.id, () =>
    api(`/tickets/${ticket.id}/transition`, { method: "POST", body: { to_status: "OPEN", version: ticket.version, reason: reason.trim() } }),
  );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        reopen.mutate(undefined);
      }}
      className="space-y-2"
    >
      <Input label="Not solved? Tell us why and we will reopen it" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
      {reopen.isError && <ErrorBox error={reopen.error} />}
      <Button type="submit" variant="secondary" disabled={reason.trim().length < 5} busy={reopen.isPending}>
        Request reopen
      </Button>
      <p className="text-xs text-slate-500">Tickets can be reopened within 7 days of being resolved.</p>
    </form>
  );
}

export default function CustomerTicketPage() {
  const id = Number(useParams().id);
  const ticket = useTicket(id);

  if (ticket.isLoading) return <Loading />;
  if (ticket.isError) return <ErrorBox error={ticket.error} onRetry={() => ticket.refetch()} />;
  const t = ticket.data!;
  const closed = t.status === "CLOSED";
  const resolved = t.status === "RESOLVED" || closed;

  return (
    <>
      <Link to="/support" className="text-sm text-brand-700 hover:underline">
        ← My tickets
      </Link>
      <PageHeader title={`#${t.id} ${t.subject}`} subtitle={<>Opened {formatDate(t.created_at)}</>} actions={<StatusBadge status={t.status} />} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {t.status === "WAITING_CUSTOMER" && (
            <p role="status" className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900">
              The support team is waiting for your reply.
            </p>
          )}
          {resolved && t.resolution_summary && (
            <Card title="Resolution">
              <p className="whitespace-pre-line text-sm text-slate-800">{t.resolution_summary}</p>
            </Card>
          )}
          <Card title="Conversation">
            <Conversation ticketId={id} staff={false} />
            {!closed && (
              <div className="mt-4 border-t border-slate-100 pt-4">
                <Composer ticketId={id} staff={false} />
              </div>
            )}
          </Card>
        </div>
        <div className="space-y-4">
          <Card title="Status timeline">
            <Timeline ticket={t} />
          </Card>
          <Card title="Attachments">
            <Attachments ticket={t} canUpload={!closed} />
          </Card>
          {resolved && (
            <Card title="Feedback">
              <Feedback ticket={t} />
            </Card>
          )}
          {t.allowed_transitions.includes("OPEN") && (
            <Card title="Reopen">
              <Reopen ticket={t} />
            </Card>
          )}
        </div>
      </div>
    </>
  );
}

