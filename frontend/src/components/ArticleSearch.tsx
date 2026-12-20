import { useState, type FormEvent } from "react";
import { num } from "../api/format";
import { useSearch } from "../hooks/queries";
import { Badge, Button, EmptyState, ErrorBox, Input } from "./ui";

/**
 * Knowledge search. The server decides which articles the caller may see (customers: public only; agents: also
 * internal and their queue's restricted articles). Article text is rendered as text, never as HTML.
 */
export function ArticleSearch({ allowKeyword = false, onPick }: { allowKeyword?: boolean; onPick?: (articleId: number, title: string) => void }) {
  const [query, setQuery] = useState("");
  const [keyword, setKeyword] = useState(false);
  const search = useSearch();

  function submit(e: FormEvent) {
    e.preventDefault();
    if (query.trim().length >= 2) search.mutate({ query: query.trim(), keyword });
  }

  const data = search.data;
  return (
    <div className="space-y-3">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2" role="search">
        <div className="min-w-48 flex-1">
          <Input label="Search help articles" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. I was charged twice" maxLength={500} />
        </div>
        {allowKeyword && (
          <label className="flex items-center gap-1.5 pb-2 text-xs text-slate-600">
            <input type="checkbox" checked={keyword} onChange={(e) => setKeyword(e.target.checked)} />
            Keyword (BM25) baseline
          </label>
        )}
        <Button type="submit" busy={search.isPending} disabled={query.trim().length < 2}>
          Search
        </Button>
      </form>
      {search.isError && <ErrorBox error={search.error} />}
      {data && (
        <div aria-live="polite">
          {data.abstained || data.results.length === 0 ? (
            <EmptyState title="No confident match">
              Nothing scored above the confidence threshold ({num(data.threshold, 3)}). Try describing the problem differently, or open a ticket.
            </EmptyState>
          ) : (
            <ol className="space-y-2">
              {data.results.map((r) => (
                <li key={r.chunk_id} className="rounded-md border border-slate-200 p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-medium text-slate-900">
                      {r.rank}. {r.title}
                    </p>
                    <div className="flex items-center gap-1.5">
                      {r.visibility !== "PUBLIC" && <Badge tone="violet">{r.visibility.toLowerCase()}</Badge>}
                      <Badge>
                        {r.article_key} v{r.article_version}
                      </Badge>
                      <Badge tone="blue" title="Cosine similarity, not a probability">
                        score {num(r.score, 3)}
                      </Badge>
                    </div>
                  </div>
                  <p className="mt-1 whitespace-pre-line text-sm text-slate-600">{r.passage}</p>
                  {onPick && (
                    <Button variant="ghost" className="mt-1 px-0 text-brand-700" onClick={() => onPick(r.article_id, r.title)}>
                      Use as resolution article
                    </Button>
                  )}
                </li>
              ))}
            </ol>
          )}
          <p className="mt-2 text-xs text-slate-500">
            Ranker: {data.ranker} · model {data.model}
          </p>
        </div>
      )}
    </div>
  );
}
