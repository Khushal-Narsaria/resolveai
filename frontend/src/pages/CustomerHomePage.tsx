import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { relative } from "../api/format";
import { ArticleSearch } from "../components/ArticleSearch";
import { Button, Card, EmptyState, ErrorBox, Input, Loading, PageHeader, Select, StatusBadge, Textarea, td, th } from "../components/ui";
import { keys, useQueues, useTickets } from "../hooks/queries";
import type { TicketDetail } from "../types";

function newKey(): string {
  return typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
}

export function NewTicketForm() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const queues = useQueues();
  const [subject, setSubject] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // One idempotency key per form instance: a double click or a retry after a network error cannot create two tickets.
  const [idempotencyKey, setKey] = useState(newKey);

  const errors = {
    subject: subject && subject.trim().length < 3 ? "At least 3 characters" : undefined,
    description: description && description.trim().length < 5 ? "Describe the problem (at least 5 characters)" : undefined,
  };

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const ticket = await api<TicketDetail>("/tickets", {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: { subject: subject.trim(), description: description.trim(), category: category || undefined },
      });
      await qc.invalidateQueries({ queryKey: keys.tickets });
      setKey(newKey());
      navigate(`/support/tickets/${ticket.id}`);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" noValidate>
      <Input label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={200} required error={errors.subject} />
      <Textarea
        label="What happened?"
        rows={5}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        maxLength={10000}
        required
        error={errors.description}
        hint="Please do not include full card numbers or passwords. Sensitive numbers are redacted before analysis."
      />
      <Select label="Category (optional)" value={category} onChange={(e) => setCategory(e.target.value)} hint="Leave empty and we will route it for you.">
        <option value="">Not sure</option>
        {queues.data
          ?.filter((q) => q.customer_selectable)
          .map((q) => (
            <option key={q.id} value={q.code}>
              {q.name}
            </option>
          ))}
      </Select>
      {error ? <ErrorBox error={error} /> : null}
      <Button type="submit" busy={busy} disabled={subject.trim().length < 3 || description.trim().length < 5}>
        Submit ticket
      </Button>
    </form>
  );
}

export default function CustomerHomePage() {
  const [showClosed, setShowClosed] = useState(false);
  const filters = useMemo(
    () => ({ status: showClosed ? undefined : ["OPEN", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "RESOLVED", "ESCALATED"], limit: 50 }),
    [showClosed],
  );
  const tickets = useTickets(filters);

  return (
    <>
      <PageHeader title="Support" subtitle="Open a ticket, follow its progress and search our help articles." />
      <div className="grid gap-4 lg:grid-cols-5">
        <div className="space-y-4 lg:col-span-3">
          <Card
            title="My tickets"
            actions={
              <label className="flex items-center gap-1.5 text-xs text-slate-600">
                <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
                Include closed
              </label>
            }
          >
            {tickets.isLoading ? (
              <Loading />
            ) : tickets.isError ? (
              <ErrorBox error={tickets.error} onRetry={() => tickets.refetch()} />
            ) : !tickets.data?.items.length ? (
              <EmptyState title="No tickets yet">Use the form to tell us what went wrong.</EmptyState>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-slate-200">
                      <th className={th}>#</th>
                      <th className={th}>Subject</th>
                      <th className={th}>Status</th>
                      <th className={th}>Updated</th>
                    </tr>
                  </thead>
                  <tbody>
                    {tickets.data.items.map((t) => (
                      <tr key={t.id} className="border-b border-slate-100 last:border-0">
                        <td className={td}>{t.id}</td>
                        <td className={td}>
                          <Link to={`/support/tickets/${t.id}`} className="font-medium text-brand-700 hover:underline">
                            {t.subject}
                          </Link>
                        </td>
                        <td className={td}>
                          <StatusBadge status={t.status} />
                        </td>
                        <td className={`${td} whitespace-nowrap text-slate-500`}>{relative(t.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card title="Search help articles">
            <ArticleSearch />
          </Card>
        </div>
        <div className="lg:col-span-2">
          <Card title="New ticket">
            <NewTicketForm />
          </Card>
        </div>
      </div>
    </>
  );
}
