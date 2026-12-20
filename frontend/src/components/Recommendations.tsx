import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { humanize, num } from "../api/format";
import { keys, useDuplicates, useMatches } from "../hooks/queries";
import type { Explanation, Match, TicketDetail } from "../types";
import { Badge, Button, EmptyState, ErrorBox, Loading, Modal, Select, Textarea, errorMessage } from "./ui";

export const REJECT_REASONS = ["IRRELEVANT", "OUTDATED", "PARTIALLY_RELEVANT", "WRONG_POLICY", "ALREADY_TRIED", "OTHER"] as const;

function ExplainModal({ match, onClose }: { match: Match | null; onClose: () => void }) {
  const explain = useQuery({
    queryKey: ["explain", match?.id],
    queryFn: () => api<Explanation>(`/matches/${match!.id}/explain`),
    enabled: !!match,
  });
  const e = explain.data;
  return (
    <Modal open={!!match} title="Why this article was recommended" onClose={onClose}>
      {explain.isLoading ? (
        <Loading />
      ) : explain.isError ? (
        <ErrorBox error={explain.error} />
      ) : e ? (
        <div className="space-y-3 text-sm">
          <p className="font-medium">
            {e.article.key} v{e.article.version}: {e.article.title}
          </p>
          {e.article.version !== e.article.current_version && (
            <p className="text-xs text-amber-800">This recommendation was made for version {e.article.version}; the published version is now {e.article.current_version}.</p>
          )}
          <dl className="grid grid-cols-2 gap-2 text-xs">
            <div>
              <dt className="text-slate-500">Cosine similarity</dt>
              <dd className="font-medium">{num(e.score, 3)}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Confidence threshold (validation)</dt>
              <dd className="font-medium">{num(e.threshold, 3)}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Margin above threshold</dt>
              <dd className="font-medium">{num(e.margin, 3)}</dd>
            </div>
            <div>
              <dt className="text-slate-500">Rank · model</dt>
              <dd className="font-medium">
                #{e.rank} · {e.model_version ?? "—"}
              </dd>
            </div>
          </dl>
          <div>
            <p className="text-xs font-medium text-slate-500">Supporting passage</p>
            <blockquote className="mt-1 whitespace-pre-line border-l-2 border-brand-600 pl-3 text-slate-700">{e.passage}</blockquote>
          </div>
          <div>
            <p className="text-xs font-medium text-slate-500">Shared issue concepts</p>
            <div className="mt-1 flex flex-wrap gap-1">
              {e.shared_concepts.length ? e.shared_concepts.map((c) => <Badge key={c}>{c}</Badge>) : <span className="text-xs text-slate-500">None in common; the match is semantic only.</span>}
            </div>
            <p className="mt-1 text-xs text-slate-500">BM25 score of the passage for this ticket: {num(e.bm25_passage_score, 2)}</p>
          </div>
          <p className="rounded bg-slate-50 p-2 text-xs text-slate-600">{e.note}</p>
        </div>
      ) : null}
    </Modal>
  );
}

function MatchItem({ match, canDecide, onExplain, onUse }: { match: Match; canDecide: boolean; onExplain: () => void; onUse?: () => void }) {
  const qc = useQueryClient();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState<string>("IRRELEVANT");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: "accepted" | "rejected") {
    setBusy(true);
    setError(null);
    try {
      await api(`/matches/${match.id}/decision`, { method: "POST", body: decision === "accepted" ? { decision } : { decision, reason, note: note.trim() || undefined } });
      setRejecting(false);
      await qc.invalidateQueries({ queryKey: keys.tickets, exact: false });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="rounded-md border border-slate-200 p-3">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-medium text-slate-900">
          {match.rank}. {match.title}
        </p>
        <Badge tone="blue" title="Cosine similarity, not a probability">
          {num(match.score, 3)}
        </Badge>
      </div>
      <div className="mt-1 flex flex-wrap gap-1">
        <Badge>
          {match.article_key} v{match.article_version}
        </Badge>
        {match.visibility !== "PUBLIC" && <Badge tone="violet">{match.visibility.toLowerCase()}</Badge>}
        {match.stale && <Badge tone="amber">Newer version v{match.current_version} published</Badge>}
        {match.decision !== "pending" && (
          <Badge tone={match.decision === "accepted" ? "green" : "red"}>
            {match.decision === "accepted" ? "✓ Accepted" : `✕ Rejected${match.decision_reason ? `: ${humanize(match.decision_reason)}` : ""}`}
          </Badge>
        )}
      </div>
      <p className="mt-2 line-clamp-4 whitespace-pre-line text-sm text-slate-600">{match.passage}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button variant="ghost" className="px-1 text-brand-700" onClick={onExplain}>
          Why?
        </Button>
        {canDecide && match.decision === "pending" && (
          <>
            <Button variant="secondary" busy={busy && !rejecting} onClick={() => decide("accepted")}>
              Accept
            </Button>
            <Button variant="secondary" onClick={() => setRejecting((v) => !v)} aria-expanded={rejecting}>
              Reject…
            </Button>
          </>
        )}
        {onUse && match.decision !== "rejected" && (
          <Button variant="ghost" className="px-1 text-brand-700" onClick={onUse}>
            Use in resolution
          </Button>
        )}
      </div>
      {rejecting && (
        <div className="mt-2 space-y-2 rounded-md bg-slate-50 p-2">
          <Select label="Reason" value={reason} onChange={(e) => setReason(e.target.value)}>
            {REJECT_REASONS.map((r) => (
              <option key={r} value={r}>
                {humanize(r)}
              </option>
            ))}
          </Select>
          <Textarea label="Note (optional)" rows={2} value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
          <Button variant="danger" busy={busy} onClick={() => decide("rejected")}>
            Reject recommendation
          </Button>
        </div>
      )}
      {error && <p className="mt-1 text-xs text-red-700" role="alert">{error}</p>}
    </li>
  );
}

/** Ranked knowledge recommendations for a ticket, with evidence and human accept / reject. */
export function Recommendations({ ticket, canDecide, onUse }: { ticket: TicketDetail; canDecide: boolean; onUse: (articleId: number, title: string) => void }) {
  const matches = useMatches(ticket.id);
  const [explaining, setExplaining] = useState<Match | null>(null);

  if (ticket.analysis_status === "PENDING") return <p className="text-sm text-slate-500" role="status">Analysing the ticket… recommendations appear here when ready.</p>;
  if (ticket.analysis_status === "SKIPPED" || ticket.analysis_status === "FAILED")
    return <p className="text-sm text-slate-500">Recommendations are unavailable for this ticket (analysis {ticket.analysis_status.toLowerCase()}). Use knowledge search instead.</p>;
  if (matches.isLoading) return <Loading />;
  if (matches.isError) return <ErrorBox error={matches.error} onRetry={() => matches.refetch()} />;
  const data = matches.data!;
  return (
    <div className="space-y-2">
      {data.revision !== null && data.revision !== data.current_revision && (
        <p className="text-xs text-amber-800">The ticket changed since these were computed; refreshed recommendations are on the way.</p>
      )}
      {data.abstained || data.matches.length === 0 ? (
        <EmptyState title="No confident recommendation">No article scored above the validation-calibrated threshold.</EmptyState>
      ) : (
        <ol className="space-y-2">
          {data.matches.map((m) => (
            <MatchItem key={m.id} match={m} canDecide={canDecide} onExplain={() => setExplaining(m)} onUse={() => onUse(m.article_id, m.title)} />
          ))}
        </ol>
      )}
      <p className="text-xs text-slate-500">Suggestions only: an agent decides. Scores are cosine similarities, not probabilities.</p>
      <ExplainModal match={explaining} onClose={() => setExplaining(null)} />
    </div>
  );
}

export function Duplicates({ ticket }: { ticket: TicketDetail }) {
  const qc = useQueryClient();
  const dups = useDuplicates(ticket.id);
  const [error, setError] = useState<string | null>(null);

  async function decide(id: number, decision: "confirmed" | "rejected") {
    setError(null);
    try {
      await api(`/duplicates/${id}/decision`, { method: "POST", body: { decision } });
      await qc.invalidateQueries({ queryKey: keys.ticket(ticket.id) });
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  if (dups.isLoading) return <Loading />;
  if (dups.isError) return <ErrorBox error={dups.error} />;
  if (!dups.data?.length) return <p className="text-sm text-slate-500">No similar open tickets from this customer.</p>;
  return (
    <ul className="space-y-2">
      {dups.data.map((d) => (
        <li key={d.id} className="rounded-md border border-slate-200 p-2 text-sm">
          <div className="flex items-center justify-between gap-2">
            <Link to={`/tickets/${d.candidate_id}`} className="font-medium text-brand-700 hover:underline">
              #{d.candidate_id} {d.candidate_subject}
            </Link>
            <Badge tone="blue" title="Cosine similarity">similarity {num(d.score, 2)}</Badge>
          </div>
          {d.decision === "pending" ? (
            <div className="mt-1 flex gap-2">
              <Button variant="secondary" onClick={() => decide(d.id, "confirmed")}>
                Link as duplicate
              </Button>
              <Button variant="ghost" onClick={() => decide(d.id, "rejected")}>
                Not a duplicate
              </Button>
            </div>
          ) : (
            <Badge tone={d.decision === "confirmed" ? "green" : "slate"}>{humanize(d.decision)}</Badge>
          )}
        </li>
      ))}
      {error && <p className="text-xs text-red-700" role="alert">{error}</p>}
      <p className="text-xs text-slate-500">Duplicates are linked, never merged automatically.</p>
    </ul>
  );
}
