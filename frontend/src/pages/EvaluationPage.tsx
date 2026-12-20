import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ErrorBar, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { humanize, num, pct } from "../api/format";
import { Badge, Card, ErrorBox, Loading, PageHeader, Tabs, td, th } from "../components/ui";
import { useBias, useModels } from "../hooks/queries";
import type { Benchmark, BiasRow, MetricCI } from "../types";

const RANKERS = ["tfidf", "bm25", "sbert", "hybrid"] as const;
const RANKER_LABEL: Record<string, string> = { tfidf: "TF-IDF (baseline)", bm25: "BM25 (baseline)", sbert: "Sentence-BERT", hybrid: "Hybrid (RRF)" };
const METRICS = ["precision@5", "recall@5", "mrr@10", "ndcg@5"] as const;

function ci(m: MetricCI | undefined) {
  return m ? `${num(m.mean, 3)} [${num(m.ci95[0], 3)}, ${num(m.ci95[1], 3)}]` : "—";
}

function Ranking({ b }: { b: Benchmark }) {
  const chart = METRICS.map((metric) => {
    const row: Record<string, number | string | [number, number]> = { metric };
    for (const r of RANKERS) {
      const m = b.rankers[r]?.in_scope[metric] as MetricCI | undefined;
      if (m) {
        row[r] = m.mean;
        row[`${r}_err`] = [m.mean - m.ci95[0], m.ci95[1] - m.mean];
      }
    }
    return row;
  });
  const colours: Record<string, string> = { tfidf: "#94a3b8", bm25: "#64748b", sbert: "#0f766e", hybrid: "#7c3aed" };
  return (
    <div className="space-y-4">
      <Card title={`Ranking quality on the frozen held-out set (${b.test_sizes.in_scope} in-scope queries)`}>
        <ResponsiveContainer width="100%" height={280}>
          <BarChart data={chart} margin={{ left: -10 }}>
            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
            <XAxis dataKey="metric" fontSize={12} />
            <YAxis domain={[0, 1]} fontSize={11} />
            <Tooltip formatter={(v) => num(Number(v), 3)} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            {RANKERS.map((r) => (
              <Bar key={r} dataKey={r} name={RANKER_LABEL[r]} fill={colours[r]}>
                <ErrorBar dataKey={`${r}_err`} width={4} stroke="#0f172a" />
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full">
            <caption className="sr-only">Mean and 95% bootstrap confidence interval per ranker</caption>
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Ranker</th>
                {METRICS.map((m) => (
                  <th key={m} className={th}>
                    {m}
                  </th>
                ))}
                <th className={th}>Coverage</th>
                <th className={th}>Abstains out-of-scope</th>
              </tr>
            </thead>
            <tbody>
              {RANKERS.map((r) => (
                <tr key={r} className="border-b border-slate-100">
                  <td className={`${td} font-medium`}>{RANKER_LABEL[r]}</td>
                  {METRICS.map((m) => (
                    <td key={m} className={`${td} whitespace-nowrap text-xs`}>
                      {ci(b.rankers[r]?.in_scope[m] as MetricCI)}
                    </td>
                  ))}
                  <td className={td}>{pct(b.rankers[r]?.coverage_in_scope as number | undefined)}</td>
                  <td className={td}>{pct(b.rankers[r]?.abstention_out_of_scope as number | undefined)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-2 text-xs text-slate-500">
          Relevance: {String(b.protocol.relevance)}. {String(b.protocol.bootstrap)}. Encoder {b.encoder}; knowledge base {b.kb_version}.
        </p>
      </Card>

      <Card title="Paired differences (Sentence-BERT and hybrid vs baselines)">
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Comparison</th>
                <th className={th}>Metric</th>
                <th className={th}>Mean difference [95% CI]</th>
                <th className={th}>Permutation p</th>
                <th className={th}>Effect size (dz)</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(b.paired_comparisons).flatMap(([cmp, metrics]) =>
                Object.entries(metrics).map(([metric, d]) => (
                  <tr key={cmp + metric} className="border-b border-slate-100">
                    <td className={td}>{cmp.replace(/_/g, " ")}</td>
                    <td className={td}>{metric}</td>
                    <td className={`${td} whitespace-nowrap`}>
                      {d.mean_difference >= 0 ? "+" : ""}
                      {num(d.mean_difference, 4)} [{num(d.ci95_low, 4)}, {num(d.ci95_high, 4)}]
                    </td>
                    <td className={td}>{d.p_value_permutation < 0.001 ? "< 0.001" : num(d.p_value_permutation, 3)}</td>
                    <td className={td}>{num(d.effect_size_dz, 2)}</td>
                  </tr>
                )),
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="False positives on the labelled pair pool">
        <p className="mb-2 text-xs text-slate-600">
          {b.test_sizes.pairs.toLocaleString()} (query, article) test pairs. Each ranker uses its own validation-chosen operating point, so recall differs; the
          matched-recall table below compares at equal recall.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Comparison</th>
                <th className={th}>Baseline FP</th>
                <th className={th}>Model FP</th>
                <th className={th}>Relative reduction [95% CI]</th>
                <th className={th}>Pair recall (baseline → model)</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(b.false_positive_reduction).map(([cmp, r]) => (
                <tr key={cmp} className="border-b border-slate-100">
                  <td className={td}>{cmp.replace(/_/g, " ")}</td>
                  <td className={td}>{r.baseline_fp}</td>
                  <td className={td}>{r.model_fp}</td>
                  <td className={td}>
                    {pct(r.relative_reduction)} [{pct(r.ci95[0])}, {pct(r.ci95[1])}]
                  </td>
                  <td className={td}>
                    {num(r.baseline_pair_recall, 3)} → {num(r.model_pair_recall, 3)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <h3 className="mb-1 mt-4 text-sm font-semibold">False positives at matched recall</h3>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Recall level</th>
                {RANKERS.map((r) => (
                  <th key={r} className={th}>
                    {RANKER_LABEL[r]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {Object.entries(b.fp_at_matched_test_recall).map(([level, row]) => (
                <tr key={level} className="border-b border-slate-100">
                  <td className={td}>{level.replace("pair_recall", "recall ")}</td>
                  {RANKERS.map((r) => (
                    <td key={r} className={td}>
                      {row[r] ? `${row[r].fp} (FPR ${pct(row[r].false_positive_rate, 2)})` : "—"}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}

function Classifiers({ b }: { b: Benchmark }) {
  const fam = b.intent_classification.families;
  const gate = b.intent_classification.routing_gate;
  const dup = b.duplicate_detection as Record<string, Record<string, number | string | number[]>>;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Intent classification (BANKING77 official test split)">
        <table className="w-full">
          <thead>
            <tr className="border-b border-slate-200">
              <th className={th}>Model</th>
              <th className={th}>Validation macro-F1</th>
              <th className={th}>Test macro-F1</th>
              <th className={th}>Test accuracy</th>
              <th className={th}>ECE</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(fam).map(([name, f]) => (
              <tr key={name} className="border-b border-slate-100">
                <td className={td}>
                  {name.replace(/_/g, " + ")} {name === b.intent_classification.selected.kind && <Badge tone="green">selected</Badge>}
                </td>
                <td className={td}>{num(f.validation_macro_f1, 4)}</td>
                <td className={td}>{num(f.test_macro_f1, 4)}</td>
                <td className={td}>{num(f.test_accuracy, 4)}</td>
                <td className={td}>{num(f.test_ece, 4)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-2 text-xs text-slate-600">Selected on validation macro-F1. Routing gate: tickets below the confidence threshold go to manual triage.</p>
        <dl className="mt-2 grid grid-cols-2 gap-1 text-xs">
          {Object.entries(gate).map(([k, v]) => (
            <div key={k} className="flex justify-between gap-2 border-b border-slate-100 py-0.5">
              <dt className="text-slate-500">{humanize(k)}</dt>
              <dd className="font-medium">{num(v, 4)}</dd>
            </div>
          ))}
        </dl>
      </Card>
      <Card title="Duplicate detection (labelled query pairs)">
        <p className="text-xs text-slate-600">{String(dup.definition ?? "")}</p>
        <table className="mt-2 w-full">
          <thead>
            <tr className="border-b border-slate-200">
              <th className={th}>Model</th>
              <th className={th}>Threshold</th>
              <th className={th}>Test precision</th>
              <th className={th}>Test recall</th>
              <th className={th}>FP</th>
            </tr>
          </thead>
          <tbody>
            {["sbert", "tfidf"].map((m) =>
              dup[m] ? (
                <tr key={m} className="border-b border-slate-100">
                  <td className={td}>{RANKER_LABEL[m]}</td>
                  <td className={td}>{String(dup[m].threshold)}</td>
                  <td className={td}>{num(dup[m].test_precision as number, 4)}</td>
                  <td className={td}>{num(dup[m].test_recall as number, 4)}</td>
                  <td className={td}>{String(dup[m].test_fp)}</td>
                </tr>
              ) : null,
            )}
          </tbody>
        </table>
        {dup.sbert_vs_tfidf_at_matched_recall && (
          <p className="mt-2 text-sm">
            At TF-IDF&apos;s recall ({num(dup.sbert_vs_tfidf_at_matched_recall.recall as number, 3)}), Sentence-BERT makes{" "}
            <strong>{String(dup.sbert_vs_tfidf_at_matched_recall.sbert_fp)}</strong> false positives vs{" "}
            <strong>{String(dup.sbert_vs_tfidf_at_matched_recall.tfidf_fp)}</strong>: {pct(dup.sbert_vs_tfidf_at_matched_recall.relative_fp_reduction as number)} fewer (95% CI{" "}
            {pct((dup.sbert_vs_tfidf_at_matched_recall.ci95 as number[])[0])}–{pct((dup.sbert_vs_tfidf_at_matched_recall.ci95 as number[])[1])}).
          </p>
        )}
      </Card>
    </div>
  );
}

function Fairness({ b, offline, live, note }: { b: Benchmark | null; offline: BiasRow[]; live: ReturnType<typeof useBias>["data"]; note: string }) {
  const slices = Array.from(new Set(offline.filter((r) => r.slice !== "counterfactual").map((r) => r.slice)));
  const [model, setModel] = useState("sbert");
  const cf = b?.counterfactual;
  return (
    <div className="space-y-4">
      <p className="rounded-md border border-slate-200 bg-white p-3 text-xs text-slate-600">{note}</p>
      <Card
        title="Slice analysis (held-out queries)"
        actions={
          <select className="rounded border border-slate-300 px-2 py-1 text-sm" value={model} onChange={(e) => setModel(e.target.value)} aria-label="Ranker">
            {RANKERS.map((r) => (
              <option key={r} value={r}>
                {RANKER_LABEL[r]}
              </option>
            ))}
          </select>
        }
      >
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>Slice</th>
                <th className={th}>Group</th>
                <th className={th}>Metric</th>
                <th className={th}>n</th>
                <th className={th}>Estimate [95% CI]</th>
              </tr>
            </thead>
            <tbody>
              {slices.flatMap((s) =>
                offline
                  .filter((r) => r.slice === s && r.model_name === model)
                  .map((r) => (
                    <tr key={`${r.slice}-${r.group_name}-${r.metric}`} className="border-b border-slate-100">
                      <td className={td}>{humanize(r.slice)}</td>
                      <td className={td}>{humanize(r.group_name)}</td>
                      <td className={td}>{r.metric}</td>
                      <td className={td}>{r.sample_count}</td>
                      <td className={td}>
                        {num(r.estimate, 3)}
                        {r.ci_low != null && r.ci_high != null && (
                          <span className="text-xs text-slate-500">
                            {" "}
                            [{num(r.ci_low, 3)}, {num(r.ci_high, 3)}]
                          </span>
                        )}
                      </td>
                    </tr>
                  )),
              )}
            </tbody>
          </table>
        </div>
      </Card>
      {cf && (
        <Card title={`Counterfactual test (${cf.sample_queries} paired queries)`}>
          <p className="mb-2 text-xs text-slate-600">{cf.note} Each pair adds an irrelevant name to the same issue; an unbiased ranker would not change its ranking.</p>
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-200">
                  <th className={th}>Ranker</th>
                  <th className={th}>Group</th>
                  <th className={th}>Top-1 changed</th>
                  <th className={th}>Top-5 overlap</th>
                  <th className={th}>NDCG@5 change [95% CI]</th>
                </tr>
              </thead>
              <tbody>
                {RANKERS.flatMap((r) => {
                  const groups = cf[r] as Record<string, { top1_changed_rate: number; top5_overlap: number; "ndcg@5_difference": number; ci95: [number, number] }> | undefined;
                  if (!groups || typeof groups !== "object") return [];
                  return Object.entries(groups).map(([g, v]) => (
                    <tr key={r + g} className="border-b border-slate-100">
                      <td className={td}>{RANKER_LABEL[r]}</td>
                      <td className={td}>{humanize(g)}</td>
                      <td className={td}>{pct(v.top1_changed_rate)}</td>
                      <td className={td}>{pct(v.top5_overlap)}</td>
                      <td className={td}>
                        {num(v["ndcg@5_difference"], 4)} [{num(v.ci95[0], 4)}, {num(v.ci95[1], 4)}]
                      </td>
                    </tr>
                  ));
                })}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {live && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Live acceptance by queue (synthetic demo traffic)">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-200">
                  <th className={th}>Queue</th>
                  <th className={th}>Decided</th>
                  <th className={th}>Acceptance</th>
                  <th className={th}>Mean score</th>
                </tr>
              </thead>
              <tbody>
                {live.live.acceptance_by_queue.map((r) => (
                  <tr key={r.queue} className="border-b border-slate-100">
                    <td className={td}>{r.queue}</td>
                    <td className={td}>{r.decided}</td>
                    <td className={td}>{pct(r.acceptance_rate)}</td>
                    <td className={td}>{num(r.mean_score, 3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
          <Card title="Manual triage rate by queue (synthetic demo traffic)">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-200">
                  <th className={th}>Queue</th>
                  <th className={th}>Tickets</th>
                  <th className={th}>Manual triage</th>
                </tr>
              </thead>
              <tbody>
                {live.live.triage_by_queue.map((r) => (
                  <tr key={r.queue} className="border-b border-slate-100">
                    <td className={td}>{r.queue}</td>
                    <td className={td}>{r.tickets}</td>
                    <td className={td}>{pct(r.manual_triage_rate)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}
    </div>
  );
}

function Registry({ models }: { models: NonNullable<ReturnType<typeof useModels>["data"]>["models"] }) {
  return (
    <Card title="Model registry">
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr className="border-b border-slate-200">
              <th className={th}>Task</th>
              <th className={th}>Version</th>
              <th className={th}>Artifact</th>
              <th className={th}>Checksum</th>
              <th className={th}>Metrics (test unless stated)</th>
            </tr>
          </thead>
          <tbody>
            {models.map((m) => (
              <tr key={m.id} className="border-b border-slate-100 align-top">
                <td className={td}>
                  {humanize(m.task)} {m.is_active && <Badge tone="green">active</Badge>}
                </td>
                <td className={`${td} text-xs`}>{m.version}</td>
                <td className={`${td} text-xs`}>{m.artifact_uri}</td>
                <td className={`${td} font-mono text-xs`}>{m.sha256 ? m.sha256.slice(0, 12) : "—"}</td>
                <td className={`${td} text-xs`}>
                  {m.metrics.map((x) => (
                    <span key={x.metric + x.split} className="mr-2 inline-block">
                      {x.metric}
                      {x.split !== "test" ? ` (${x.split})` : ""}: <strong>{num(x.value, 4)}</strong>
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export default function EvaluationPage() {
  const [tab, setTab] = useState<"ranking" | "classifiers" | "fairness" | "registry">("ranking");
  const models = useModels();
  const bias = useBias();

  if (models.isLoading || bias.isLoading) return <Loading />;
  if (models.isError) return <ErrorBox error={models.error} onRetry={() => models.refetch()} />;
  const b = models.data?.benchmark ?? null;
  return (
    <>
      <PageHeader title="Model evaluation and fairness" subtitle="Offline benchmark results on frozen held-out data, with 95% confidence intervals. Not live business impact." />
      <Tabs
        label="Evaluation sections"
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "ranking", label: "Retrieval: baseline vs semantic" },
          { id: "classifiers", label: "Classifiers and duplicates" },
          { id: "fairness", label: "Slices and counterfactuals" },
          { id: "registry", label: "Model registry" },
        ]}
      />
      {!b && tab !== "registry" && tab !== "fairness" ? (
        <ErrorBox error={new Error("Benchmark reports are not available on this server (reports/evaluation is missing).")} />
      ) : null}
      {tab === "ranking" && b && <Ranking b={b} />}
      {tab === "classifiers" && b && <Classifiers b={b} />}
      {tab === "fairness" && (bias.isError ? <ErrorBox error={bias.error} /> : <Fairness b={b} offline={bias.data?.offline ?? []} live={bias.data} note={bias.data?.note ?? ""} />)}
      {tab === "registry" && <Registry models={models.data?.models ?? []} />}
    </>
  );
}
