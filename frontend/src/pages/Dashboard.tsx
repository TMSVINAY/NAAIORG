import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Activity, AlertTriangle, ArrowUpRight, CheckCircle2, Clock, Cpu, FolderKanban,
  Gauge, HelpCircle, Plus, RefreshCw, Users, Zap,
} from "lucide-react";
import {
  getActivity, getDashboard, getDecisionCentre, getDecisions,
  getDispatchMetrics, getProjects, getTasks,
} from "../lib/api";
import { useActivityStream, useLive } from "../lib/queries";
import { timeAgo } from "../lib/utils";
import {
  ActivityTimeline, Badge, Button, Card, CardHeader, EmptyState, ErrorState, LoadingState,
  PageHeader, ProgressBar, Stat, StatusBadge,
} from "../components/ui";
import { DecisionCard, QuickAction, TaskRow } from "../components/cards";

function latency(ms?: number | null) {
  if (ms === null || ms === undefined) return "—";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export default function Dashboard() {
  const nav = useNavigate();
  const dash = useLive(["dashboard"], getDashboard, 6000);
  const projects = useLive(["projects"], getProjects, 8000);
  const activity = useLive(["activity", 30], () => getActivity({ limit: 30 }), 6000);
  const blocked = useLive(["tasks", "blocked"], () => getTasks({ status: "blocked" }).catch(() => []), 8000);
  const decisions = useLive(["decisions", 6], () => getDecisions({ limit: 6 }).catch(() => []), 10000);
  const centre = useLive(["decision-centre", {}], () => getDecisionCentre().catch(() => null), 10000);
  const metrics = useLive(["dispatch-metrics", 24], () => getDispatchMetrics(24).catch(() => null), 15000);
  const [live, setLive] = useState<any[]>([]);

  useActivityStream((event) => {
    if (!event?.type) return;
    setLive((current) => {
      if (current.some((e) => (e.id && e.id === event.id) || (e.seq && e.seq === event.seq))) return current;
      return [event, ...current].slice(0, 30);
    });
  });

  const d = dash.data || {};
  const pj: any[] = projects.data || [];
  const active = pj.filter((p) => !["completed", "failed", "cancelled"].includes(p.effective_status || p.status) && !p.paused);
  const completed = pj.filter((p) => (p.effective_status || p.status) === "completed");
  const agents = d.agents_by_status || {};
  const counts = centre.data?.counts || {};
  const m = metrics.data || {};

  const feed = useMemo(() => {
    const merged = [...live, ...(activity.data || [])];
    const seen = new Set<string>();
    return merged.filter((event) => {
      const key = String(event.id ?? event.seq ?? `${event.type}-${event.created_at}`);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).slice(0, 14);
  }, [live, activity.data]);

  if (dash.isLoading && !dash.data) return <LoadingState rows={10} label="Loading organisation state" />;

  const health = (d.blocked_agents ?? 0) > 0 || (blocked.data || []).length > 0
    ? "Attention needed"
    : (counts.escalated || 0) > 0 ? "Awaiting decisions" : "Healthy";
  const healthTone = health === "Healthy" ? "ok" : health === "Attention needed" ? "danger" : "warn";

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace / live state"
        title="Operations overview"
        description="The organisation's current posture — delivery pipeline, agent fleet and the decisions holding it together."
        actions={<>
          <Button size="sm" onClick={() => { dash.refetch(); projects.refetch(); activity.refetch(); metrics.refetch(); }}>
            <RefreshCw size={12} />Refresh
          </Button>
          <Button size="sm" variant="signal" onClick={() => nav("/new-project")}><Plus size={13} />New project</Button>
        </>}
      />

      {dash.error ? <ErrorState message={(dash.error as Error).message} onRetry={() => dash.refetch()} /> : null}

      {/* Primary band */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <Stat label="Projects" value={pj.length} icon={<FolderKanban size={14} />} onClick={() => nav("/projects")} hint={`${active.length} active · ${completed.length} shipped`} />
        <Stat label="Agents" value={d.agents ?? 0} icon={<Users size={14} />} onClick={() => nav("/agents")} hint={`${agents.working ?? d.active_agents ?? 0} working · ${agents.idle ?? 0} idle`} />
        <Stat label="Tasks completed" value={d.tasks_completed ?? 0} icon={<CheckCircle2 size={14} />} tone="ok" onClick={() => nav("/tasks")} hint={`${d.tasks_pending ?? 0} pending`} />
        <Stat label="Open questions" value={d.open_questions ?? counts.pending_questions ?? 0} icon={<HelpCircle size={14} />} tone="warn" onClick={() => nav("/decisions")} hint="auto-resolved by the executive" />
        <Stat label="Blocked agents" value={d.blocked_agents ?? agents.blocked ?? 0} icon={<AlertTriangle size={14} />} tone="danger" onClick={() => nav("/agents")} hint={`${(blocked.data || []).length} blocked tasks`} />
      </div>

      <div className="grid gap-4 xl:grid-cols-[1.45fr_1fr]">
        {/* Live activity */}
        <Card>
          <CardHeader eyebrow="Telemetry" title="Live agent activity"
            subtitle="Server-sent events merged with the persisted activity log."
            action={<Badge tone="ok" dot>streaming</Badge>} />
          <div className="p-4">
            <ActivityTimeline items={feed} />
          </div>
        </Card>

        <div className="grid gap-4">
          <Card>
            <CardHeader eyebrow="Posture" title="Organisation health"
              action={<StatusBadge status={healthTone === "ok" ? "healthy" : healthTone === "danger" ? "attention" : "pending"} label={health} />} />
            <div className="divide-y divide-line">
              {[
                ["Working agents", agents.working ?? d.active_agents ?? 0],
                ["Idle agents", agents.idle ?? 0],
                ["Blocked tasks", (blocked.data || []).length],
                ["Failed tasks", d.tasks_failed ?? 0],
                ["Overall progress", `${d.overall_progress_pct ?? 0}%`],
              ].map(([label, value]) => (
                <div key={String(label)} className="flex items-center justify-between px-4 py-2.5">
                  <span className="text-[11.5px] text-muted">{label}</span>
                  <span className="font-mono text-[12px] tabular-nums">{value}</span>
                </div>
              ))}
            </div>
            <div className="border-t border-line px-4 py-2.5">
              <ProgressBar value={d.overall_progress_pct ?? 0} label="portfolio" />
            </div>
          </Card>

          <Card>
            <CardHeader eyebrow="Executive" title="Recent decisions"
              action={<Link to="/decisions" className="text-[10.5px] text-muted hover:text-ink">View all</Link>} />
            <div className="px-4 py-1">
              {(decisions.data || []).slice(0, 3).map((decision: any) => <DecisionCard key={decision.id} decision={decision} />)}
              {!(decisions.data || []).length ? <EmptyState title="No decisions published" /> : null}
            </div>
          </Card>
        </div>
      </div>

      {/* Dispatcher efficiency */}
      <Card>
        <CardHeader eyebrow="Sprint 1 telemetry" title="Dispatcher performance"
          subtitle="Queue wait, execution latency and token spend recorded per task execution over the last 24 hours."
          action={<Badge tone={m.executions ? "info" : "neutral"}>{m.executions ?? 0} executions</Badge>} />
        <div className="grid grid-cols-2 divide-line border-b border-line md:grid-cols-3 xl:grid-cols-6 xl:divide-x">
          {[
            ["Avg latency", latency(m.avg_latency_ms), <Gauge key="g" size={13} />],
            ["P95 latency", latency(m.p95_latency_ms), <Activity key="a" size={13} />],
            ["Avg queue wait", latency(m.avg_queue_wait_ms), <Clock key="c" size={13} />],
            ["Tokens in / out", `${(m.tokens_in ?? 0).toLocaleString()} / ${(m.tokens_out ?? 0).toLocaleString()}`, <Cpu key="cpu" size={13} />],
            ["Retries", m.retries ?? 0, <RefreshCw key="r" size={13} />],
            ["429 limited", m.rate_limited_executions ?? 0, <Zap key="z" size={13} />],
          ].map(([label, value, icon]) => (
            <div key={String(label)} className="px-4 py-3">
              <div className="flex items-center gap-1.5 text-faint">{icon}<span className="eyebrow">{label}</span></div>
              <div className="mt-1.5 font-mono text-[15px] tabular-nums">{value as any}</div>
            </div>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 text-[11px] text-muted">
          <span>Succeeded <strong className="font-mono text-ink">{m.succeeded ?? 0}</strong></span>
          <span>Failed <strong className="font-mono text-ink">{m.failed ?? 0}</strong></span>
          <span>Running <strong className="font-mono text-ink">{m.running ?? 0}</strong></span>
          <span>Spend <strong className="font-mono text-ink">${(m.cost_usd ?? 0).toFixed(4)}</strong></span>
          <span className="ml-auto text-faint">GET /api/metrics/dispatch</span>
        </div>
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1.45fr_1fr]">
        {/* Active projects */}
        <Card>
          <CardHeader eyebrow="Delivery" title="Active projects"
            action={<Link to="/projects" className="inline-flex items-center gap-1 text-[10.5px] text-muted hover:text-ink">All projects <ArrowUpRight size={11} /></Link>} />
          {!active.length ? (
            <EmptyState icon={<FolderKanban size={15} />} title="No active projects" hint="Submit a requirement to start delivery." />
          ) : (
            <div className="divide-y divide-line">
              {active.slice(0, 6).map((p) => (
                <Link key={p.id} to={`/projects/${p.id}`}
                  className="grid grid-cols-[1fr_auto] items-center gap-4 px-4 py-3 hover:bg-inset/60">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <strong className="truncate text-[12.5px] font-semibold">{p.name}</strong>
                      <span className="font-mono text-[10px] text-faint">{p.progress_pct ?? 0}%</span>
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
                      {p.current_stage || p.status} · {p.tasks_completed || 0}/{p.tasks_total || 0} tasks · {timeAgo(p.updated_at)}
                    </div>
                    <div className="mt-2 max-w-[420px]"><ProgressBar value={p.progress_pct} /></div>
                  </div>
                  <StatusBadge status={p.effective_status || p.status} />
                </Link>
              ))}
            </div>
          )}
        </Card>

        <Card>
          <CardHeader eyebrow="Queue" title="Blocked tasks"
            action={<Link to="/workflow" className="text-[10.5px] text-muted hover:text-ink">Workflow</Link>} />
          <div className="px-4 py-1">
            {(blocked.data || []).slice(0, 6).map((task: any) => <TaskRow key={task.id} task={task} />)}
            {!(blocked.data || []).length ? <EmptyState icon={<CheckCircle2 size={15} />} title="Nothing blocked" hint="Every queued task has what it needs." /> : null}
          </div>
        </Card>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <QuickAction icon={<Plus size={15} />} label="Create project" hint="requirement in, delivery out" onClick={() => nav("/new-project")} />
        <QuickAction icon={<FolderKanban size={15} />} label="Browse projects" hint={`${pj.length} in the portfolio`} onClick={() => nav("/projects")} />
        <QuickAction icon={<Users size={15} />} label="Agent command" hint={`${d.agents ?? 0} registered`} onClick={() => nav("/agents")} />
        <QuickAction icon={<HelpCircle size={15} />} label="Decision centre" hint="autonomous governance" onClick={() => nav("/decisions")} />
      </div>
    </div>
  );
}
