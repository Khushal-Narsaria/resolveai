import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { formatDate, humanize } from "../api/format";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Loading, PageHeader, Select, Tabs, td, th } from "../components/ui";
import { keys, usePreferences, useQueues, useUsers } from "../hooks/queries";
import { useAuth } from "../hooks/useAuth";
import type { Preferences } from "../types";

function PreferencesForm() {
  const qc = useQueryClient();
  const prefs = usePreferences();
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const { is } = useAuth();

  async function toggle(key: keyof Preferences, value: boolean) {
    setSaved(false);
    setError(null);
    try {
      await api("/notifications/preferences", { method: "PUT", body: { ...prefs.data, [key]: value } });
      await qc.invalidateQueries({ queryKey: [...keys.notifications, "prefs"] });
      setSaved(true);
    } catch (err) {
      setError(err);
    }
  }

  if (prefs.isLoading) return <Loading />;
  if (prefs.isError) return <ErrorBox error={prefs.error} />;
  const p = prefs.data!;
  const options: { key: keyof Preferences; label: string; show: boolean }[] = [
    { key: "live_updates", label: "Live updates in the browser", show: true },
    { key: "notify_replies", label: "Replies on my tickets", show: true },
    { key: "notify_assignments", label: "Tickets assigned to me", show: !is("CUSTOMER") },
    { key: "notify_escalations", label: "Escalations", show: !is("CUSTOMER") },
  ];
  return (
    <fieldset className="space-y-2">
      <legend className="sr-only">Notification preferences</legend>
      {options
        .filter((o) => o.show)
        .map((o) => (
          <label key={o.key} className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={p[o.key]} onChange={(e) => toggle(o.key, e.target.checked)} />
            {o.label}
          </label>
        ))}
      <p className="text-xs text-slate-500" aria-live="polite">
        {saved ? "Saved." : "Changes save immediately."}
      </p>
      {error ? <ErrorBox error={error} /> : null}
    </fieldset>
  );
}

function Users() {
  const qc = useQueryClient();
  const queues = useQueues();
  const [q, setQ] = useState("");
  const [role, setRole] = useState("");
  const [offset, setOffset] = useState(0);
  const users = useUsers({ q: q || undefined, role: role || undefined, offset });
  const [form, setForm] = useState({ email: "", display_name: "", password: "", role: "AGENT", queue_id: "", capacity: "8" });
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/users", {
        method: "POST",
        body: { ...form, queue_id: form.role === "AGENT" ? Number(form.queue_id) : undefined, capacity: Number(form.capacity) },
      });
      setForm({ email: "", display_name: "", password: "", role: "AGENT", queue_id: "", capacity: "8" });
      await qc.invalidateQueries({ queryKey: keys.admin });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function setActive(id: number, active: boolean) {
    setError(null);
    try {
      await api(`/users/${id}`, { method: "PATCH", body: { active } });
      await qc.invalidateQueries({ queryKey: keys.admin });
    } catch (err) {
      setError(err);
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card title="Users" className="lg:col-span-2">
        <div className="mb-3 grid grid-cols-2 gap-2">
          <Input label="Search email or name" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} maxLength={100} />
          <Select label="Role" value={role} onChange={(e) => { setRole(e.target.value); setOffset(0); }}>
            <option value="">All</option>
            <option value="CUSTOMER">Customers</option>
            <option value="AGENT">Agents</option>
            <option value="ADMIN">Administrators</option>
          </Select>
        </div>
        {users.isLoading ? (
          <Loading />
        ) : users.isError ? (
          <ErrorBox error={users.error} />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-slate-200">
                  <th className={th}>User</th>
                  <th className={th}>Roles</th>
                  <th className={th}>Status</th>
                  <th className={th}>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {users.data?.items.map((u) => (
                  <tr key={u.id} className="border-b border-slate-100">
                    <td className={td}>
                      {u.display_name ?? "—"} <span className="block text-xs text-slate-500">{u.email}</span>
                    </td>
                    <td className={td}>
                      {u.roles.map((r) => humanize(r)).join(", ")}
                      {u.queue_code ? ` · ${u.queue_code}` : ""}
                      {u.is_synthetic && <span className="ml-1 text-xs text-slate-400">(synthetic)</span>}
                    </td>
                    <td className={td}>
                      <Badge tone={u.active ? "green" : "slate"}>{u.active ? "Active" : "Deactivated"}</Badge>
                    </td>
                    <td className={td}>
                      <Button variant="ghost" onClick={() => setActive(u.id, !u.active)}>
                        {u.active ? "Deactivate" : "Reactivate"}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="mt-2 flex items-center justify-between">
          <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - 25))}>
            Previous
          </Button>
          <span className="text-xs text-slate-500">{users.data?.total != null ? `${offset + 1}–${Math.min(offset + 25, users.data.total)} of ${users.data.total}` : ""}</span>
          <Button variant="secondary" disabled={!users.data?.total || offset + 25 >= users.data.total} onClick={() => setOffset((o) => o + 25)}>
            Next
          </Button>
        </div>
      </Card>
      <Card title="Add staff member">
        <form onSubmit={create} className="space-y-2">
          <Input label="Email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
          <Input label="Name" value={form.display_name} onChange={(e) => setForm({ ...form, display_name: e.target.value })} required maxLength={120} />
          <Input
            label="Initial password"
            type="password"
            autoComplete="new-password"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            hint="At least 10 characters, upper- and lower-case and a digit"
          />
          <Select label="Role" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
            <option value="AGENT">Agent</option>
            <option value="ADMIN">Administrator</option>
          </Select>
          {form.role === "AGENT" && (
            <>
              <Select label="Queue" value={form.queue_id} onChange={(e) => setForm({ ...form, queue_id: e.target.value })}>
                <option value="">Choose</option>
                {queues.data?.map((q) => (
                  <option key={q.id} value={q.id}>
                    {q.name}
                  </option>
                ))}
              </Select>
              <Input label="Capacity (open tickets)" type="number" min={1} max={100} value={form.capacity} onChange={(e) => setForm({ ...form, capacity: e.target.value })} />
            </>
          )}
          <Button type="submit" busy={busy} disabled={!form.email || !form.display_name || form.password.length < 10 || (form.role === "AGENT" && !form.queue_id)}>
            Create
          </Button>
        </form>
        {error ? (
          <div className="mt-2">
            <ErrorBox error={error} />
          </div>
        ) : null}
      </Card>
    </div>
  );
}

interface AuditRow {
  id: number;
  actor_id: number | null;
  action: string;
  entity_type: string;
  entity_id: string;
  request_id: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

function Audit() {
  const [entity, setEntity] = useState("");
  const [before, setBefore] = useState<number[]>([]);
  const audit = useQuery({
    queryKey: [...keys.admin, "audit", entity, before],
    queryFn: () =>
      api<{ items: AuditRow[]; next_before_id: number | null }>("/audit-logs", { query: { entity_type: entity || undefined, before_id: before[before.length - 1], limit: 50 } }),
  });
  return (
    <Card title="Audit history (append-only)">
      <div className="mb-3 max-w-xs">
        <Select label="Entity" value={entity} onChange={(e) => { setEntity(e.target.value); setBefore([]); }}>
          <option value="">All</option>
          <option value="ticket">Tickets</option>
          <option value="article">Articles</option>
          <option value="user">Users</option>
          <option value="match">Recommendations</option>
          <option value="report">Reports</option>
        </Select>
      </div>
      {audit.isLoading ? (
        <Loading />
      ) : audit.isError ? (
        <ErrorBox error={audit.error} />
      ) : !audit.data?.items.length ? (
        <EmptyState title="No audit events" />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr className="border-b border-slate-200">
                <th className={th}>When</th>
                <th className={th}>Actor</th>
                <th className={th}>Action</th>
                <th className={th}>Entity</th>
                <th className={th}>Details</th>
                <th className={th}>Request</th>
              </tr>
            </thead>
            <tbody>
              {audit.data.items.map((a) => (
                <tr key={a.id} className="border-b border-slate-100 align-top">
                  <td className={`${td} whitespace-nowrap text-xs`}>{formatDate(a.created_at)}</td>
                  <td className={td}>{a.actor_id ?? "system"}</td>
                  <td className={td}>{a.action}</td>
                  <td className={td}>
                    {a.entity_type} {a.entity_id}
                  </td>
                  <td className={`${td} max-w-xs break-words font-mono text-xs`}>{JSON.stringify(a.metadata)}</td>
                  <td className={`${td} font-mono text-xs`}>{a.request_id?.slice(0, 8) ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-2 flex justify-between">
        <Button variant="secondary" disabled={!before.length} onClick={() => setBefore((b) => b.slice(0, -1))}>
          Newer
        </Button>
        <Button variant="secondary" disabled={!audit.data?.next_before_id} onClick={() => setBefore((b) => [...b, audit.data!.next_before_id!])}>
          Older
        </Button>
      </div>
    </Card>
  );
}

interface FailedJob {
  id: number;
  task_name: string;
  error: string;
  attempts: number;
  created_at: string;
}

function FailedJobs() {
  const qc = useQueryClient();
  const jobs = useQuery({ queryKey: [...keys.admin, "jobs"], queryFn: () => api<FailedJob[]>("/jobs/failed") });
  const [error, setError] = useState<unknown>(null);
  async function replay(id: number) {
    setError(null);
    try {
      await api(`/jobs/failed/${id}/replay`, { method: "POST" });
      await qc.invalidateQueries({ queryKey: [...keys.admin, "jobs"] });
    } catch (err) {
      setError(err);
    }
  }
  return (
    <Card title="Failed background jobs">
      {error ? <ErrorBox error={error} /> : null}
      {jobs.isLoading ? (
        <Loading />
      ) : jobs.isError ? (
        <ErrorBox error={jobs.error} />
      ) : !jobs.data?.length ? (
        <EmptyState title="No failed jobs" />
      ) : (
        <table className="w-full">
          <thead>
            <tr className="border-b border-slate-200">
              <th className={th}>Task</th>
              <th className={th}>Error</th>
              <th className={th}>Attempts</th>
              <th className={th}>When</th>
              <th className={th}>
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {jobs.data.map((j) => (
              <tr key={j.id} className="border-b border-slate-100">
                <td className={td}>{j.task_name}</td>
                <td className={`${td} text-xs`}>{j.error}</td>
                <td className={td}>{j.attempts}</td>
                <td className={`${td} text-xs`}>{formatDate(j.created_at)}</td>
                <td className={td}>
                  <Button variant="secondary" onClick={() => replay(j.id)}>
                    Replay
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Card>
  );
}

export default function SettingsPage() {
  const { user, has } = useAuth();
  const [tab, setTab] = useState<"me" | "users" | "audit" | "jobs">("me");
  const admin = has("users.manage");
  return (
    <>
      <PageHeader title="Settings" />
      {admin && (
        <Tabs
          label="Settings sections"
          value={tab}
          onChange={setTab}
          tabs={[
            { id: "me", label: "My preferences" },
            { id: "users", label: "Users" },
            { id: "audit", label: "Audit history" },
            { id: "jobs", label: "Background jobs" },
          ]}
        />
      )}
      {tab === "me" && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Profile">
            <dl className="space-y-1 text-sm">
              <div>
                <dt className="text-xs text-slate-500">Name</dt>
                <dd>{user?.display_name}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Email</dt>
                <dd>{user?.email}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Role</dt>
                <dd>
                  {user?.roles.map(humanize).join(", ")}
                  {user?.queue_code ? ` · ${humanize(user.queue_code)} queue` : ""}
                </dd>
              </div>
            </dl>
          </Card>
          <Card title="Notifications">
            <PreferencesForm />
          </Card>
        </div>
      )}
      {admin && tab === "users" && <Users />}
      {admin && tab === "audit" && has("audit.read") && <Audit />}
      {admin && tab === "jobs" && has("jobs.manage") && <FailedJobs />}
    </>
  );
}
