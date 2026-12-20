import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, download } from "../api/client";
import { formatDate, humanize, num, pct } from "../api/format";
import { Badge, Button, Card, EmptyState, ErrorBox, Loading, PageHeader, Select, Stat, SyntheticNote, td, th } from "../components/ui";
import { keys, useAgentStats, useOverview, useQueues, useReports } from "../hooks/queries";
import type { Report } from "../types";

// Colour-blind-safe series colours; every chart also has axis labels, a legend or a data table.
const C = { primary: "#0f766e", secondary: "#7c3aed", muted: "#94a3b8", warn: "#b45309" };

function isoDay(d: Date) {
  return d.toISOString().slice(0, 10);
}

function Reports({ range, queueId }: { range: { start: string; end: string }; queueId?: number }) {
  const qc = useQueryClient();
  const reports = useReports(true);
  const [type, setType] = useState("tickets");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function request() {
    setBusy(true);
    setError(null);
    try {
      await api("/reports", { method: "POST", body: { report_type: type, start: range.start, end: range.end, queue_id: queueId } });
      await qc.invalidateQueries({ queryKey: keys.reports });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const tone = (r: Report) => (r.status === "DONE" ? "green" : r.status === "FAILED" ? "red" : r.status === "EXPIRED" ? "slate" : "amber");
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Select label="CSV export" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="tickets">Tickets</option>
          <option value="sla">SLA by ticket</option>
          <option value="recommendations">Recommendation decisions</option>
        </Select>
        <Button onClick={request} busy={busy}>
          Generate for {range.start} – {range.end}
        </Button>
      </div>
      <p className="text-xs text-slate-500">Reports are built in the background, honour the selected range and queue, and expire after 24 hours.</p>
      {error ? <ErrorBox error={error} /> : null}
      {reports.data?.length ? (
        <ul className="divide-y divide-slate-100 text-sm">
          {reports.data.slice(0, 8).map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>
                #{r.id} {humanize(r.report_type)} <span className="text-xs text-slate-500">{formatDate(r.created_at)}</span>
              </span>
              <span className="flex items-center gap-2">
                <Badge tone={tone(r)}>{humanize(r.status)}</Badge>
                {r.row_count != null && <span className="text-xs text-slate-500">{r.row_count} rows</span>}
                {r.download_url && (
                  <Button variant="ghost" className="text-brand-700" onClick={() => download(r.download_url!, `resolveai-${r.report_type}-${r.id}.csv`)}>
                    Download
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export default function AdminOverviewPage() {
  const [days, setDays] = useState(30);
  const [queue, setQueue] = useState("");
  const queues = useQueues();
  const range = useMemo(() => {
    const end = new Date();
    const start = new Date(end.getTime() - (days - 1) * 86_400_000);
    return { start: isoDay(start), end: isoDay(end) };
  }, [days]);
  const queueId = queue ? Number(queue) : undefined;
  const overview = useOverview({ ...range, queue_id: queueId });
  const agents = useAgentStats(range);

  const o = overview.data;
  const backlogTotal = o?.backlog.reduce((s, b) => s + b.n, 0) ?? 0;
  const capacity = (agents.data ?? []).filter((a) => a.active).map((a) => ({ name: a.name.split(" ")[0] + ` (${a.queue})`, load: a.active_load, capacity: a.capacity }));

  return (
    <>
      <PageHeader
        title="Support overview"
        subtitle={o ? `${o.period.start.slice(0, 10)} to ${range.end}, ${o.period.timezone}` : undefined}
        actions={
          <>
            <Select label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={60}>Last 60 days</option>
              <option value={90}>Last 90 days</option>
            </Select>
            <Select label="Queue" value={queue} onChange={(e) => setQueue(e.target.value)}>
              <option value="">All queues</option>
              {queues.data?.map((q) => (
                <option key={q.id} value={q.id}>
                  {q.name}
                </option>
              ))}
            </Select>
          </>
        }
      />
      <SyntheticNote />
      {overview.isLoading ? (
        <Loading />
      ) : overview.isError ? (
        <ErrorBox error={overview.error} onRetry={() => overview.refetch()} />
      ) : o ? (
        <div className="mt-4 space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
            <Stat label="Created" value={o.totals.created} hint={`${o.totals.resolved} resolved`} />
            <Stat label="Backlog now" value={backlogTotal} hint="Unresolved tickets" />
            <Stat label="First response SLA" value={pct(o.sla.first_response_attainment)} hint={`${o.sla.fr_met} of ${o.sla.fr_measured} eligible`} />
            <Stat label="Resolution SLA" value={pct(o.sla.resolution_attainment)} hint={`${o.sla.res_met} of ${o.sla.res_measured} eligible`} />
            <Stat label="First response time" value={o.first_response.median_hours != null ? `${num(o.first_response.median_hours, 1)} h` : "—"} hint={`median · p90 ${num(o.first_response.p90_hours, 1)} h`} />
            <Stat label="CSAT" value={o.csat.average != null ? `${num(o.csat.average, 2)} / 5` : "—"} hint={`${o.csat.responses} responses · ${pct(o.csat.response_rate, 0)} response rate`} />
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Ticket volume per day (7-day rolling average)" className="lg:col-span-2">
              <ResponsiveContainer width="100%" height={260}>
                <ComposedChart data={o.daily_volume} margin={{ left: -10, right: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="day" tickFormatter={(d: string) => d.slice(5)} fontSize={11} minTickGap={20} />
                  <YAxis allowDecimals={false} fontSize={11} />
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="created" name="Created" fill={C.muted} />
                  <Line dataKey="rolling_7d" name="7-day average" stroke={C.primary} strokeWidth={2} dot={false} />
                </ComposedChart>
              </ResponsiveContainer>
            </Card>
            <Card title="Backlog by status">
              {o.backlog.length ? (
                <ResponsiveContainer width="100%" height={260}>
                  <BarChart data={o.backlog.map((b) => ({ ...b, status: humanize(b.status) }))} layout="vertical" margin={{ left: 30 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis type="number" allowDecimals={false} fontSize={11} />
                    <YAxis type="category" dataKey="status" fontSize={11} width={110} />
                    <Tooltip />
                    <Bar dataKey="n" name="Tickets" fill={C.secondary} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <EmptyState title="No open tickets" />
              )}
            </Card>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Resolution time by queue (hours)">
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={o.resolution_by_queue} margin={{ left: -10 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="queue" fontSize={11} />
                  <YAxis fontSize={11} />
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="median_hours" name="Median" fill={C.primary} />
                  <Bar dataKey="p90_hours" name="90th percentile" fill={C.muted} />
                </BarChart>
              </ResponsiveContainer>
            </Card>
            <Card title="Agent capacity (open assigned tickets)">
              {capacity.length ? (
                <ResponsiveContainer width="100%" height={240}>
                  <BarChart data={capacity} margin={{ left: -10 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="name" fontSize={10} interval={0} angle={-30} textAnchor="end" height={60} />
                    <YAxis allowDecimals={false} fontSize={11} />
                    <Tooltip />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="load" name="Open assigned" fill={C.warn} />
                    <Bar dataKey="capacity" name="Capacity" fill={C.muted} />
                  </BarChart>
                </ResponsiveContainer>
              ) : (
                <Loading />
              )}
              <p className="mt-1 text-xs text-slate-500">Workload is not a measure of performance.</p>
            </Card>
          </div>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Recommendation acceptance">
              {o.recommendations.length ? (
                <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-slate-200">
                      <th className={th}>Model</th>
                      <th className={th}>Reviewed</th>
                      <th className={th}>Accepted</th>
                    </tr>
                  </thead>
                  <tbody>
                    {o.recommendations.map((r) => (
                      <tr key={r.model} className="border-b border-slate-100">
                        <td className={`${td} break-all text-xs`}>{r.model}</td>
                        <td className={td}>
                          {r.decided} / {r.shown}
                        </td>
                        <td className={td}>{pct(r.acceptance_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                </div>
              ) : (
                <EmptyState title="No recommendations in this period" />
              )}
              <p className="mt-2 text-xs text-slate-500">
                Acceptance is agent feedback, not proof of correctness. Coverage: {pct(o.recommendation_coverage)} of analysed tickets received a recommendation.
              </p>
            </Card>
            <Card title="Why agents rejected suggestions">
              {o.reject_reasons.length ? (
                <ul className="space-y-1 text-sm">
                  {o.reject_reasons.map((r) => (
                    <li key={r.reason} className="flex justify-between">
                      <span>{humanize(r.reason)}</span>
                      <span className="font-medium">{r.n}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <EmptyState title="No rejections" />
              )}
            </Card>
            <Card title="Other indicators">
              <dl className="space-y-1 text-sm">
                <div className="flex justify-between">
                  <dt>Escalated</dt>
                  <dd className="font-medium">{o.totals.escalated}</dd>
                </div>
                <div className="flex justify-between">
                  <dt>Reopened</dt>
                  <dd className="font-medium">{o.totals.reopened}</dd>
                </div>
                <div className="flex justify-between">
                  <dt>Duplicates confirmed / reviewed</dt>
                  <dd className="font-medium">
                    {o.duplicates.confirmed_tickets} / {o.duplicates.reviewed_tickets} ({pct(o.duplicates.rate_of_reviewed)})
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt>Duplicate rate of all tickets</dt>
                  <dd className="font-medium">{pct(o.duplicates.rate_of_all)}</dd>
                </div>
                <div className="flex justify-between">
                  <dt>Satisfied (4–5 stars)</dt>
                  <dd className="font-medium">{pct(o.csat.satisfied_share)}</dd>
                </div>
                {o.analysis.map((a) => (
                  <div key={a.status} className="flex justify-between">
                    <dt>Analysis {humanize(a.status).toLowerCase()}</dt>
                    <dd className="font-medium">{a.n}</dd>
                  </div>
                ))}
                <div className="flex justify-between text-xs text-slate-500">
                  <dt>Synthetic rows in period</dt>
                  <dd>{o.totals.synthetic}</dd>
                </div>
              </dl>
            </Card>
          </div>
          <Card title="Agents">
            {agents.isError ? (
              <ErrorBox error={agents.error} />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-slate-200">
                      <th className={th}>Agent</th>
                      <th className={th}>Queue</th>
                      <th className={th}>Load</th>
                      <th className={th}>Resolved</th>
                      <th className={th}>Median resolution</th>
                      <th className={th}>First response SLA</th>
                      <th className={th}>CSAT</th>
                      <th className={th}>Acceptance</th>
                    </tr>
                  </thead>
                  <tbody>
                    {agents.data?.map((a) => (
                      <tr key={a.agent_id} className="border-b border-slate-100">
                        <td className={td}>
                          {a.name}
                          {!a.active && <span className="ml-1 text-xs text-slate-400">(inactive)</span>}
                        </td>
                        <td className={td}>{a.queue}</td>
                        <td className={td}>
                          {a.active_load} / {a.capacity}
                        </td>
                        <td className={td}>{a.resolved}</td>
                        <td className={td}>{a.median_resolution_hours != null ? `${num(a.median_resolution_hours, 1)} h` : "—"}</td>
                        <td className={td}>{pct(a.first_response_sla)}</td>
                        <td className={td}>{num(a.csat, 2)}</td>
                        <td className={td}>{pct(a.acceptance_rate)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card title="Reports">
            <Reports range={range} queueId={queueId} />
          </Card>
        </div>
      ) : null}
    </>
  );
}
