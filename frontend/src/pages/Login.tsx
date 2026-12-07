import { useState } from "react";
import { ArrowRight, LockKeyhole } from "lucide-react";
import { Button, Field, Input } from "../components/ui";
import { login } from "../lib/api";

export default function Login({ onLogin }: { onLogin: (data: any) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      onLogin(await login(email.trim(), password));
    } catch (err: any) {
      setError(err?.status === 401 ? "Invalid email or password." : err?.message || "Sign-in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen bg-paper lg:grid-cols-[1.05fr_1fr]">
      {/* Editorial panel */}
      <aside className="canvas-grid relative hidden flex-col justify-between border-r border-line bg-surface p-10 lg:flex xl:p-14">
        <div className="flex items-center gap-3">
          <span className="grid h-8 w-8 place-items-center border border-ink">
            <span className="h-3.5 w-3.5 border-l-2 border-t-2 border-signal" style={{ transform: "rotate(45deg)" }} />
          </span>
          <span className="font-mono text-[10px] uppercase tracking-[0.22em] text-muted">AI Organisation</span>
        </div>

        <div className="max-w-[520px]">
          <div className="eyebrow">Operations studio / v2</div>
          <h1 className="serif mt-4 text-[64px] leading-[0.95] xl:text-[76px]">
            An engineering<br />organisation that<br /><em className="text-signal">runs itself.</em>
          </h1>
          <p className="mt-6 max-w-[420px] text-[12.5px] leading-relaxed text-muted">
            Requirements in, working software out. The AI executive team plans, builds, tests, reviews and
            deploys — with every decision recorded and every delivery auditable.
          </p>
        </div>

        <div className="grid max-w-[460px] grid-cols-3 gap-6 border-t border-line pt-6">
          {[
            ["CTO", "Highest decision authority"],
            ["Deputy CTO", "Autonomous governance"],
            ["Orchestrator", "Dependency-aware dispatch"],
          ].map(([title, sub]) => (
            <div key={title}>
              <div className="text-[11px] font-semibold">{title}</div>
              <div className="mt-1 text-[10px] leading-relaxed text-faint">{sub}</div>
            </div>
          ))}
        </div>
      </aside>

      {/* Form */}
      <main className="flex items-center justify-center px-5 py-12 sm:px-10">
        <div className="w-full max-w-[360px]">
          <div className="mb-10 flex items-center gap-3 lg:hidden">
            <span className="grid h-8 w-8 place-items-center border border-ink">
              <span className="h-3.5 w-3.5 border-l-2 border-t-2 border-signal" style={{ transform: "rotate(45deg)" }} />
            </span>
            <span className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted">AI Organisation</span>
          </div>

          <div className="eyebrow">Secure sign-in</div>
          <h2 className="serif mt-2 text-[34px] leading-none">Welcome back</h2>
          <p className="mt-3 text-[12px] leading-relaxed text-muted">
            Product Owner and auditor accounts only. Sessions are HTTP-only and expire automatically.
          </p>

          <form onSubmit={submit} noValidate className="mt-8 space-y-4">
            <Field label="Email">
              <Input id="email" type="email" autoComplete="username" value={email} required autoFocus
                onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" />
            </Field>
            <Field label="Password">
              <Input id="password" type="password" autoComplete="current-password" value={password} required minLength={8}
                onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" />
            </Field>

            {error ? (
              <div role="alert" className="border border-rose/40 bg-rose-soft px-3 py-2 text-[11.5px] text-ink">{error}</div>
            ) : null}

            <Button type="submit" variant="signal" size="lg" className="w-full"
              disabled={!email || !password} loading={busy}>
              {busy ? "Signing in" : "Enter workspace"} <ArrowRight size={14} />
            </Button>
          </form>

          <div className="mt-8 flex items-start gap-2 border-t border-line pt-5 text-[10.5px] leading-relaxed text-faint">
            <LockKeyhole size={12} className="mt-0.5 shrink-0" />
            <p className="m-0">
              The AI executive team makes all routine decisions autonomously. Every sign-in and state change is audited.
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}
