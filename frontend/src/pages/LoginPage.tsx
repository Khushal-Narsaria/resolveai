import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { ApiError } from "../api/client";
import { Button, ErrorBox, Input, Tabs } from "../components/ui";
import { homeFor, useAuth } from "../hooks/useAuth";

const DEMO = [
  { role: "Customer", email: "customer@resolveai.demo" },
  { role: "Agent (cards queue)", email: "agent.cards1@resolveai.demo" },
  { role: "Administrator", email: "admin@resolveai.demo" },
  { role: "Second administrator (reviews articles)", email: "reviewer@resolveai.demo" },
];

/** Client-side check mirrors the server rule (the server still validates). */
export function passwordProblem(password: string): string | null {
  if (password.length < 10) return "At least 10 characters";
  if (password.toLowerCase() === password || password.toUpperCase() === password || !/\d/.test(password))
    return "Use upper- and lower-case letters and a digit";
  return null;
}

export function LoginPage() {
  const { status, user, login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (status === "signed_in" && user) return <Navigate to={homeFor(user)} replace />;

  const pwError = mode === "register" && password ? passwordProblem(password) : null;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pwError) return;
    setBusy(true);
    setError(null);
    try {
      const me = mode === "login" ? await login(email, password) : await register(email, password, name);
      const from = (location.state as { from?: string } | null)?.from;
      navigate(from && from !== "/login" ? from : homeFor(me), { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const retryAfter = error instanceof ApiError && error.status === 429 ? " Too many attempts; wait a minute and try again." : "";

  return (
    <div className="access-layout"><section className="access-intro"><span>Support desk</span><h2>Follow a request from first message to resolution.</h2><p>Track your tickets, review the team queue and check which articles support each suggested reply.</p></section>
      <div className="w-full max-w-md space-y-4">
        <div className="text-center">
          <img src="/favicon.svg" alt="" className="mx-auto h-10 w-10" />
          <h1 className="mt-2 text-2xl font-semibold">ResolveAI</h1>
          <p className="text-sm text-slate-500">Customer support with semantic knowledge recommendations</p>
        </div>
        <form onSubmit={submit} className="space-y-3 rounded-lg border border-slate-200 bg-white p-5 shadow-sm" noValidate>
          <Tabs
            label="Sign in or register"
            value={mode}
            onChange={(m) => {
              setMode(m);
              setError(null);
            }}
            tabs={[
              { id: "login", label: "Sign in" },
              { id: "register", label: "Create customer account" },
            ]}
          />
          {mode === "register" && <Input label="Your name" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} autoComplete="name" />}
          <Input label="Email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="email" />
          <Input
            label="Password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            error={pwError ?? undefined}
            hint={mode === "register" ? "At least 10 characters, with upper- and lower-case letters and a digit" : undefined}
          />
          {error ? <ErrorBox error={retryAfter ? new Error(`${(error as Error).message}.${retryAfter}`) : error} /> : null}
          <Button type="submit" busy={busy} className="w-full" disabled={!email || !password || (mode === "register" && !name)}>
            {mode === "login" ? "Sign in" : "Create account"}
          </Button>
        </form>
        <div className="rounded-lg border border-slate-200 bg-white p-4 text-sm shadow-sm">
          <p className="font-medium text-slate-800">Demo accounts (synthetic data)</p>
          <p className="mt-0.5 text-xs text-slate-500">Password: the SEED_PASSWORD used when seeding (default in README).</p>
          <ul className="mt-2 space-y-1">
            {DEMO.map((d) => (
              <li key={d.email}>
                <button type="button" className="text-left text-brand-700 underline-offset-2 hover:underline" onClick={() => { setMode("login"); setEmail(d.email); }}>
                  {d.email}
                </button>
                <span className="ml-2 text-xs text-slate-500">{d.role}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}
