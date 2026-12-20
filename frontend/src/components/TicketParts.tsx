import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { api, API_URL, upload } from "../api/client";
import { bytes, formatDate, humanize, relative } from "../api/format";
import { keys, useMessages } from "../hooks/queries";
import type { Attachment, Message, TicketDetail } from "../types";
import { Badge, Button, EmptyState, ErrorBox, Loading, Textarea } from "./ui";

/** Conversation thread. Customers only ever receive PUBLIC messages from the server; internal notes are marked. */
export function Conversation({ ticketId, staff }: { ticketId: number; staff: boolean }) {
  const messages = useMessages(ticketId);
  if (messages.isLoading) return <Loading label="Loading conversation" />;
  if (messages.isError) return <ErrorBox error={messages.error} onRetry={() => messages.refetch()} />;
  if (!messages.data?.length) return <EmptyState title="No messages yet" />;
  return (
    <ol className="space-y-3" aria-label="Conversation">
      {messages.data.map((m: Message) => {
        const internal = m.visibility === "INTERNAL";
        const fromCustomer = m.sender_role === "CUSTOMER";
        return (
          <li
            key={m.id}
            className={`rounded-lg border p-3 ${internal ? "border-amber-200 bg-amber-50" : fromCustomer ? "border-slate-200 bg-white" : "border-brand-100 bg-brand-50"}`}
          >
            <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span className="font-medium text-slate-800">{m.sender_name ?? "Unknown"}</span>
              <span>{m.sender_role ? humanize(m.sender_role) : ""}</span>
              {internal && staff && <Badge tone="amber">Internal note · not visible to customer</Badge>}
              <time dateTime={m.created_at} title={formatDate(m.created_at)} className="ml-auto">
                {relative(m.created_at)}
              </time>
            </div>
            <p className="whitespace-pre-line break-words text-sm text-slate-800">{m.body}</p>
          </li>
        );
      })}
    </ol>
  );
}

export function Composer({ ticketId, staff, disabled }: { ticketId: number; staff: boolean; disabled?: boolean }) {
  const qc = useQueryClient();
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function send(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api(`/tickets/${ticketId}/messages`, { method: "POST", body: { body: body.trim(), visibility: internal ? "INTERNAL" : "PUBLIC" } });
      setBody("");
      await Promise.all([
        qc.invalidateQueries({ queryKey: keys.messages(ticketId) }),
        qc.invalidateQueries({ queryKey: keys.ticket(ticketId) }),
        qc.invalidateQueries({ queryKey: keys.tickets }),
      ]);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={send} className="space-y-2">
      <Textarea
        label={internal ? "Internal note (agents only)" : "Reply"}
        rows={4}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        maxLength={10000}
        disabled={disabled}
      />
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" busy={busy} disabled={disabled || !body.trim()}>
          {internal ? "Add internal note" : "Send reply"}
        </Button>
        {staff && (
          <label className="flex items-center gap-1.5 text-xs text-slate-600">
            <input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} />
            Internal note
          </label>
        )}
      </div>
      {error ? <ErrorBox error={error} /> : null}
    </form>
  );
}

const scanTone = { PENDING: "amber", CLEAN: "green", INFECTED: "red", FAILED: "red" } as const;

export function Attachments({ ticket, canUpload }: { ticket: TicketDetail; canUpload: boolean }) {
  const qc = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function onFile(file: File | undefined) {
    if (!file) return;
    setError(null);
    if (file.size > 5 * 1024 * 1024) {
      setError(new Error("Files can be at most 5 MB"));
      return;
    }
    setBusy(true);
    try {
      await upload(`/tickets/${ticket.id}/attachments`, file);
      await qc.invalidateQueries({ queryKey: keys.ticket(ticket.id) });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  async function open(a: Attachment) {
    setError(null);
    try {
      // short-lived signed URL, issued only to users who can see the ticket
      const { url } = await api<{ url: string }>(`/attachments/${a.id}/url`);
      window.open(`${API_URL}${url}`, "_blank", "noopener");
    } catch (err) {
      setError(err);
    }
  }

  return (
    <div className="space-y-2">
      {ticket.attachments.length === 0 ? (
        <p className="text-sm text-slate-500">No attachments.</p>
      ) : (
        <ul className="space-y-1">
          {ticket.attachments.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center gap-2 text-sm">
              <button type="button" disabled={a.scan_status !== "CLEAN"} onClick={() => open(a)} className="text-brand-700 underline-offset-2 hover:underline disabled:text-slate-500 disabled:no-underline">
                {a.filename}
              </button>
              <span className="text-xs text-slate-500">{bytes(a.size)}</span>
              <Badge tone={scanTone[a.scan_status]}>{a.scan_status === "PENDING" ? "Scanning" : humanize(a.scan_status)}</Badge>
            </li>
          ))}
        </ul>
      )}
      {canUpload && (
        <div>
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm hover:bg-slate-50">
            {busy ? "Uploading…" : "Attach a file"}
            <input ref={input} type="file" className="sr-only" accept="image/png,image/jpeg,application/pdf,text/plain" onChange={(e) => onFile(e.target.files?.[0])} disabled={busy} />
          </label>
          <p className="mt-1 text-xs text-slate-500">PNG, JPEG, PDF or text, up to 5 MB. Files are scanned before they can be opened.</p>
        </div>
      )}
      {error ? <ErrorBox error={error} /> : null}
    </div>
  );
}

export function Timeline({ ticket }: { ticket: TicketDetail }) {
  return (
    <ol className="relative space-y-3 border-l border-slate-200 pl-4" aria-label="Status history">
      {ticket.history.map((h, i) => (
        <li key={i} className="text-sm">
          <span aria-hidden className="absolute -left-1.5 mt-1 h-3 w-3 rounded-full border-2 border-white bg-brand-600" />
          <p className="font-medium text-slate-800">
            {h.from_status ? `${humanize(h.from_status)} → ` : ""}
            {humanize(h.to_status)}
          </p>
          <p className="text-xs text-slate-500">{formatDate(h.created_at)}</p>
          {h.reason && <p className="text-xs text-slate-600">{h.reason}</p>}
        </li>
      ))}
    </ol>
  );
}
