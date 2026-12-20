import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { formatDate, humanize, relative } from "../api/format";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Loading, PageHeader, Select, Textarea, type Tone, td, th } from "../components/ui";
import { keys, useArticle, useArticles, useIntents, useQueues } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import type { ArticleDetail, ArticleVersion } from "../types";

const statusTone: Record<string, Tone> = { DRAFT: "slate", IN_REVIEW: "amber", PUBLISHED: "green", RETIRED: "slate", SUPERSEDED: "slate", REJECTED: "red" };
const indexTone: Record<string, Tone> = { NOT_INDEXED: "slate", QUEUED: "amber", INDEXING: "amber", INDEXED: "green", FAILED: "red" };
const indexText: Record<string, string> = { NOT_INDEXED: "Not indexed", QUEUED: "Indexing queued", INDEXING: "Indexing…", INDEXED: "Indexed", FAILED: "Indexing failed" };

interface Draft {
  article_key: string;
  title: string;
  body: string;
  visibility: "PUBLIC" | "INTERNAL" | "RESTRICTED";
  restricted_queue: string;
  intent: string;
}

const EMPTY: Draft = { article_key: "", title: "", body: "", visibility: "PUBLIC", restricted_queue: "", intent: "" };

function Editor({ article, onSaved }: { article: ArticleDetail | null; onSaved: (id: number) => void }) {
  const qc = useQueryClient();
  const queues = useQueues();
  const intents = useIntents();
  const [draft, setDraft] = useState<Draft>(() =>
    article
      ? {
          article_key: article.article_key,
          title: article.title,
          body: article.body,
          visibility: article.visibility,
          restricted_queue: queues.data?.find((q) => q.id === article.restricted_queue_id)?.code ?? "",
          intent: article.intent ?? "",
        }
      : EMPTY,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }));

  const problems = {
    key: !article && draft.article_key && !/^KB-[0-9]{3,6}$/.test(draft.article_key) ? "Format KB-123" : undefined,
    title: draft.title && draft.title.trim().length < 5 ? "At least 5 characters" : undefined,
    body: draft.body && draft.body.trim().length < 20 ? "At least 20 characters" : undefined,
    queue: draft.visibility === "RESTRICTED" && !draft.restricted_queue ? "Choose the queue that may read it" : undefined,
  };
  const invalid = Object.values(problems).some(Boolean) || !draft.title.trim() || !draft.body.trim() || (!article && !draft.article_key);

  async function save() {
    setBusy(true);
    setError(null);
    const common = {
      title: draft.title.trim(),
      body: draft.body.trim(),
      visibility: draft.visibility,
      restricted_queue: draft.visibility === "RESTRICTED" ? draft.restricted_queue : undefined,
      intent: draft.intent || undefined,
    };
    try {
      const saved = article
        ? await api<ArticleDetail>(`/knowledge/articles/${article.id}`, { method: "PATCH", body: { latest_version: article.latest_version, ...common } })
        : await api<ArticleDetail>("/knowledge/articles", { method: "POST", body: { article_key: draft.article_key.trim(), ...common } });
      await qc.invalidateQueries({ queryKey: keys.knowledge });
      onSaved(saved.id);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-3">
      {article?.status === "PUBLISHED" && <p className="text-xs text-slate-600">Saving creates a new draft version; the published version stays live until the new one is approved.</p>}
      <div className="grid gap-3 sm:grid-cols-3">
        <Input label="Article ID" value={draft.article_key} onChange={(e) => set("article_key", e.target.value.toUpperCase())} disabled={!!article} placeholder="KB-123" error={problems.key} />
        <div className="sm:col-span-2">
          <Input label="Title" value={draft.title} onChange={(e) => set("title", e.target.value)} maxLength={200} error={problems.title} />
        </div>
      </div>
      <Textarea
        label="Body"
        rows={12}
        value={draft.body}
        onChange={(e) => set("body", e.target.value)}
        maxLength={20000}
        error={problems.body}
        hint="Plain text. Include policy scope, prerequisites and resolution steps. Article text is stored and shown as text, never run as instructions."
      />
      <div className="grid gap-3 sm:grid-cols-3">
        <Select label="Visibility" value={draft.visibility} onChange={(e) => set("visibility", e.target.value as Draft["visibility"])}>
          <option value="PUBLIC">Public (customers and staff)</option>
          <option value="INTERNAL">Internal (all staff)</option>
          <option value="RESTRICTED">Restricted (one queue)</option>
        </Select>
        {draft.visibility === "RESTRICTED" && (
          <Select label="Restricted to queue" value={draft.restricted_queue} onChange={(e) => set("restricted_queue", e.target.value)}>
            <option value="">Choose</option>
            {queues.data?.map((q) => (
              <option key={q.id} value={q.code}>
                {q.name}
              </option>
            ))}
          </Select>
        )}
        <Select label="Intent (optional)" value={draft.intent} onChange={(e) => set("intent", e.target.value)}>
          <option value="">None</option>
          {intents.data?.map((i) => (
            <option key={i.id} value={i.name}>
              {humanize(i.name)}
            </option>
          ))}
        </Select>
      </div>
      {problems.queue && <p className="text-xs text-red-700">{problems.queue}</p>}
      {error ? <ErrorBox error={error} /> : null}
      <Button onClick={save} busy={busy} disabled={invalid}>
        {article ? "Save draft" : "Create draft"}
      </Button>
    </div>
  );
}

function Workflow({ article, versions }: { article: ArticleDetail; versions: ArticleVersion[] }) {
  const qc = useQueryClient();
  const { user, has } = useAuth();
  const [note, setNote] = useState("");
  const [retireReason, setRetireReason] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const latest = versions[0];
  const inReview = versions.find((v) => v.status === "IN_REVIEW");

  async function run(name: string, path: string, body?: unknown) {
    setBusy(name);
    setError(null);
    try {
      await api(`/knowledge/articles/${article.id}/${path}`, { method: "POST", body });
      setNote("");
      setRetireReason("");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
      await qc.invalidateQueries({ queryKey: keys.knowledge });
    }
  }

  const ownChange = inReview && inReview.created_by === user?.id;
  return (
    <div className="space-y-3">
      {latest?.status === "DRAFT" && has("knowledge.draft") && (
        <Button busy={busy === "submit"} onClick={() => run("submit", "submit")}>
          Submit v{latest.version} for review
        </Button>
      )}
      {inReview && has("knowledge.publish") && (
        <div className="space-y-2 rounded-md bg-slate-50 p-3">
          <p className="text-sm">
            Version {inReview.version} is waiting for review.
            {ownChange && <span className="block text-xs text-amber-800">You made this change; another administrator must approve it.</span>}
          </p>
          <Input label="Review note (optional)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} />
          <div className="flex gap-2">
            <Button busy={busy === "approve"} disabled={!!ownChange} onClick={() => run("approve", "publish", { approve: true, note: note.trim() || undefined })}>
              Approve and publish
            </Button>
            <Button variant="secondary" busy={busy === "reject"} disabled={!!ownChange} onClick={() => run("reject", "publish", { approve: false, note: note.trim() || undefined })}>
              Send back
            </Button>
          </div>
        </div>
      )}
      {inReview && !has("knowledge.publish") && <p className="text-sm text-slate-600">Version {inReview.version} is waiting for an administrator to review it.</p>}
      {article.status !== "RETIRED" && has("knowledge.publish") && (
        <details className="rounded-md border border-slate-200 p-3">
          <summary className="cursor-pointer text-sm font-medium">Retire (archive) article</summary>
          <p className="mt-1 text-xs text-slate-600">Retired articles leave search and recommendations immediately. History is kept.</p>
          <div className="mt-2 flex flex-wrap items-end gap-2">
            <div className="flex-1">
              <Input label="Reason" value={retireReason} onChange={(e) => setRetireReason(e.target.value)} maxLength={300} />
            </div>
            <Button variant="danger" disabled={retireReason.trim().length < 5} busy={busy === "retire"} onClick={() => run("retire", "retire", { reason: retireReason.trim() })}>
              Retire
            </Button>
          </div>
        </details>
      )}
      {error ? <ErrorBox error={error} /> : null}
    </div>
  );
}

function ArticlePanel({ id, onCreated }: { id: number | null; onCreated: (id: number) => void }) {
  const article = useArticle(id);
  const versions = useQuery({
    queryKey: [...keys.knowledge, id, "versions"],
    queryFn: () => api<ArticleVersion[]>(`/knowledge/articles/${id}/versions`),
    enabled: id !== null,
    // poll while a published version is being indexed asynchronously
    refetchInterval: (q) => (q.state.data?.some((v) => v.index_status === "QUEUED" || v.index_status === "INDEXING") ? 1500 : false),
  });
  const qc = useQueryClient();
  const indexing = versions.data?.some((v) => v.index_status === "QUEUED" || v.index_status === "INDEXING");

  if (id === null) return <Editor article={null} onSaved={onCreated} />;
  if (article.isLoading || versions.isLoading) return <Loading />;
  if (article.isError) return <ErrorBox error={article.error} />;
  const a = article.data!;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-1.5">
        <Badge tone={statusTone[a.status]}>{humanize(a.status)}</Badge>
        <Badge>{a.visibility.toLowerCase()}</Badge>
        <span className="text-xs text-slate-500">
          live v{a.version || "—"} · latest v{a.latest_version} · indexed v{a.indexed_version ?? "—"}
        </span>
        {indexing && (
          <Badge tone="amber">
            <span role="status">Indexing in background…</span>
          </Badge>
        )}
      </div>
      {a.status !== "RETIRED" && <Editor key={`${a.id}-${a.latest_version}`} article={a} onSaved={() => qc.invalidateQueries({ queryKey: keys.knowledge })} />}
      {a.status === "RETIRED" && <p className="whitespace-pre-line rounded-md bg-slate-50 p-3 text-sm text-slate-700">{a.body}</p>}
      {versions.data && <Workflow article={a} versions={versions.data} />}
      <div>
        <h3 className="mb-1 text-sm font-semibold">Versions</h3>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Version</th>
                <th className={th}>Status</th>
                <th className={th}>Index</th>
                <th className={th}>Submitted</th>
                <th className={th}>Published</th>
              </tr>
            </thead>
            <tbody>
              {versions.data?.map((v) => (
                <tr key={v.version} className="border-b border-slate-100">
                  <td className={td}>
                    v{v.version} <span className="text-xs text-slate-500">{v.title}</span>
                  </td>
                  <td className={td}>
                    <Badge tone={statusTone[v.status] ?? "slate"}>{humanize(v.status)}</Badge>
                  </td>
                  <td className={td}>
                    <Badge tone={indexTone[v.index_status] ?? "slate"}>{indexText[v.index_status] ?? v.index_status}</Badge>
                  </td>
                  <td className={`${td} text-xs`}>{formatDate(v.submitted_at)}</td>
                  <td className={`${td} text-xs`}>{formatDate(v.published_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export default function KnowledgePage() {
  const { has } = useAuth();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [selected, setSelected] = useState<number | null | "new">(null);
  const articles = useArticles({ status: status || undefined, q: q || undefined });

  return (
    <>
      <PageHeader
        title="Knowledge base"
        subtitle="Draft, review, publish, version and retire solution articles. Publishing queues background indexing."
        actions={
          has("knowledge.draft") && (
            <Button onClick={() => setSelected("new")} variant="secondary">
              New article
            </Button>
          )
        }
      />
      <div className="grid gap-4 lg:grid-cols-5">
        <Card className="lg:col-span-2">
          <div className="mb-3 grid grid-cols-2 gap-2">
            <Input label="Filter by title or ID" value={q} onChange={(e) => setQ(e.target.value)} maxLength={100} />
            <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All</option>
              <option value="DRAFT">Draft</option>
              <option value="IN_REVIEW">In review</option>
              <option value="PUBLISHED">Published</option>
              <option value="RETIRED">Retired</option>
            </Select>
          </div>
          {articles.isLoading ? (
            <Loading />
          ) : articles.isError ? (
            <ErrorBox error={articles.error} onRetry={() => articles.refetch()} />
          ) : !articles.data?.items.length ? (
            <EmptyState title="No articles match" />
          ) : (
            <ul className="max-h-[70vh] divide-y divide-slate-100 overflow-y-auto">
              {articles.data.items.map((a) => (
                <li key={a.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(a.id)}
                    aria-current={selected === a.id}
                    className={`w-full px-2 py-2 text-left hover:bg-slate-50 ${selected === a.id ? "bg-brand-50" : ""}`}
                  >
                    <span className="block text-sm font-medium text-slate-900">{a.title}</span>
                    <span className="mt-0.5 flex flex-wrap items-center gap-1 text-xs text-slate-500">
                      {a.article_key}
                      <Badge tone={statusTone[a.status]}>{humanize(a.status)}</Badge>
                      {a.visibility !== "PUBLIC" && <Badge tone="violet">{a.visibility.toLowerCase()}</Badge>}
                      {a.latest_version > a.version && a.version > 0 && <Badge tone="amber">v{a.latest_version} pending</Badge>}
                      <span>updated {relative(a.updated_at)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {articles.data?.total != null && <p className="mt-2 text-xs text-slate-500">{articles.data.total} articles</p>}
        </Card>
        <Card className="lg:col-span-3" title={selected === "new" ? "New article" : selected ? "Article" : undefined}>
          {selected === null ? (
            <EmptyState title="Select an article">or create a new one.</EmptyState>
          ) : (
            <ArticlePanel key={String(selected)} id={selected === "new" ? null : selected} onCreated={(id) => setSelected(id)} />
          )}
        </Card>
      </div>
    </>
  );
}
