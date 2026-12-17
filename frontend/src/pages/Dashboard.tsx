import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Activity, AlertTriangle, ArrowUpRight, CheckCircle2, ClipboardCheck, FolderKanban, Gavel,
  Plus, RefreshCw, ShieldCheck, Users,
} from "lucide-react";
import {
  getActivity, getAgents, getDashboard, getDecisions, getExecutions, getPortfolioOverview,
  getProjects, getTasks,
} from "../lib/api";
import { useActivityStream, useLive } from "../lib/queries";
import { fmtDuration, fmtTime, statusLabel, timeAgo } from "../lib/utils";
import { verificationPresentation } from "../utils/status.js";
import {
  ActivityTimeline, Badge, Button, Card, CardHeader, EmptyState, ErrorState, LoadingState,
  PageHeader, ProgressBar, StatusBadge,
} from "../components/ui";
import { AlertRow, MetricCard } from "../components/enterprise";
import { DecisionCard, TaskRow } from "../components/cards";

const TERMINAL = ["completed", "failed", "cancelled"];
const ACTIVE_TASK = ["in_progress", "under_review", "testing"];
const PENDING_TASK = ["backlog", "assigned"];

export default function Dashboard() {
  const nav = useNavigate();
  const dash = useLive(["dashboard"], getDashboard, 6000);
  const projects = useLive(["projects"], getProjects, 8000);
  const tasks = useLive(["tasks", "dashboard"], () => getTasks().catch(() => []), 8000);
  const executions = useLive(["executions", "dashboard"], () => getExecutions({ limit: 60 }).catch(() => []), 6000);
  const overview = useLive(["portfolio-overview"], () => getPortfolioOverview().catch(() => null), 15000);
  const agents = useLive(["agents", "dashboard"], () => getAgents().catch(() => []), 12000);
  const decisions = useLive(["decisions", 6], () => getDecisions({ limit: 6 }).catch(() => []), 10000);
  const activity = useLive(["activity", 40], () => getActivity({ limit: 40 }).catch(() => []), 6000);
  const [live, setLive] = useState<any[]>([]);

  useActivityStream((event) => {
    if (!event?.type) return;
    setLive((current) => {
      if (current.some((e) => (e.id && e.id === event.id) || (e.seq && e.seq === event.seq))) return current;
      return [event, ...current].slice(0, 30);
    });
  });

  const d: any = (dash.data && typeof dash.data === "object" && !Array.isArray(dash.data)) ? dash.data : {};
  const pj: any[] = Array.isArray(projects.data) ? projects.data : [];
  const taskRows: any[] = Array.isArray(tasks.data) ? tasks.data : [];
  const execRows: any[] = Array.isArray(executions.data) ? executions.data : [];
  const agentRows: any[] = Array.isArray(agents.data) ? agents.data : [];
  const overviewData: any = (overview.data && typeof overview.data === "object" && !Array.isArray(overview.data)) ? overview.data : {};
  const overviewProjects: Record<string, any> = overviewData.projects || {};

  const activeProjects = pj.filter((p) => !TERMINAL.includes(p.effective_status || p.status) && !p.paused);
  const completedProjects = pj.filter((p) => (p.effective_status || p.status) === "completed");
  const blockedProjects = pj.filter((p) => p.paused || ["paused", "failed"].includes(p.effective_status || p.status));
  const activeTasks = taskRows.filter((t) => ACTIVE_TASK.includes(t.status));
  const pendingTasks = taskRows.filter((t) => PENDING_TASK.includes(t.status));
  const failedTasks = taskRows.filter((t) => ["failed", "cancelled"].includes(t.status));
  const blockedTasks = taskRows.filter((t) => t.status === "blocked");
  const runningExecutions = execRows.filter((row) => ["dispatching", "running", "waiting"].includes(row.state || row.status));
  const recentExecutions = execRows.slice(0, 6);
  const agentsByStatus = d.agents_by_status || {};
  const runningAgents = agentsByStatus.working ?? d.active_agents ?? agentRows.filter((a) => a.status === "working").length;
  const idleAgents = agentsByStatus.idle ?? agentRows.filter((a) => a.status === "idle").length;
  const blockedAgents = d.blocked_agents ?? agentsByStatus.blocked ?? 0;

  const qualityAlerts = Object.entries(overviewProjects)
    .filter(([, value]) => (value.failed_gates || []).length > 0);
  const repoAlerts = Object.entries(overviewProjects)
    .filter(([, value]) => ["failed", "blocked", "stale"].includes(String(value.repository_status)));
  const totalAlerts = qualityAlerts.length + repoAlerts.length;

  const feed = useMemo(() => {
    const merged = [...live, ...(Array.isArray(activity.data) ? activity.data : [])];
    const seen = new Set<string>();
    return merged.filter((event) => {
      const key = String(event.id ?? event.seq ?? `${event.type}-${event.created_at}`);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }).slice(0, 14);
  }, [live, activity.data]);

  const activeAgentsList = useMemo(() => {
    return [...agentRows]
      .sort((a, b) => {
        const workingDiff = Number(b.status === "working") - Number(a.status === "working");
        if (workingDiff) return workingDiff;
        return (b.last_activity_at || 0) - (a.last_activity_at || 0);
      })
      .slice(0, 6);
  }, [agentRows]);

  const health = totalAlerts > 0 || blockedTasks.length > 0 || blockedProjects.length > 0
    ? "Attention needed"
    : runningExecutions.length > 0 ? "Executing" : "Healthy";

  if (dash.isLoading && !dash.data) return <LoadingState rows={10} label="Loading organisation state" />;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Overview / live state"
        title="Operations overview"
        description="Organisation-wide delivery posture from real backend state: projects, tasks, executions, agent activity, decisions, quality gates and repository verification."
        actions={<>
          <Button size="sm" onClick={() => {
            dash.refetch(); projects.refetch(); tasks.refetch(); executions.refetch();
            overview.refetch(); agents.refetch(); activity.refetch(); decisions.refetch();
          }}><RefreshCw size={12} />Refresh</Button>
          <Button size="sm" variant="signal" onClick={() => nav("/new-project")}><Plus size={13} />New project</Button>
        </>} />

      {dash.error ? <ErrorState message={(dash.error as Error).message} onRetry={() => dash.refetch()} /> : null}
      {projects.error && !projects.data ? <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} /> : null}

      {/* 1. Organization overview */}
      <section aria-label="Organization overview" className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-[12px] font-semibold uppercase tracking-[0.08em] text-muted">Organization overview</h2>
          <StatusBadge status={health === "Healthy" ? "healthy" : health === "Attention needed" ? "attention" : "running"} label={health} />
        </div>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-8">
          <MetricCard label="Total projects" value={pj.length} icon={<FolderKanban size={14} />}
            hint={`${activeProjects.length} active`} onClick={() => nav("/projects")} />
          <MetricCard label="Active projects" value={activeProjects.length} icon={<Activity size={14} />}
            hint="not paused or terminal" onClick={() => nav("/projects")} />
          <MetricCard label="Completed projects" value={completedProjects.length} icon={<CheckCircle2 size={14} />}
            tone="ok" hint="delivery records closed" onClick={() => nav("/projects")} />
          <MetricCard label="Blocked projects" value={blockedProjects.length} icon={<AlertTriangle size={14} />}
            tone={blockedProjects.length ? "warn" : undefined} hint="paused or failed" onClick={() => nav("/projects")} />
          <MetricCard label="Active tasks" value={activeTasks.length} icon={<ClipboardCheck size={14} />}
            tone="info" hint="in progress, review or testing" onClick={() => nav("/tasks")} />
          <MetricCard label="Pending tasks" value={pendingTasks.length} icon={<ClipboardCheck size={14} />}
            hint="backlog or ready" onClick={() => nav("/tasks")} />
          <MetricCard label="Failed tasks" value={failedTasks.length} icon={<AlertTriangle size={14} />}
            tone={failedTasks.length ? "danger" : undefined} hint="failed or cancelled" onClick={() => nav("/tasks")} />
          <MetricCard label="Running agents" value={runningAgents} icon={<Users size={14} />}
            hint={`${idleAgents} idle · ${blockedAgents} blocked`} onClick={() => nav("/agents")} />
        </div>
      </section>

      {/* 2. Quality and verification alerts */}
      <Card>
        <CardHeader eyebrow="Alerts" title="Quality and verification alerts"
          subtitle="Repository verification problems and failed mandatory quality gates computed by the backend."
          action={<>
            <Badge tone={repoAlerts.length ? "danger" : "neutral"}>repo problems {overviewData.counts?.repository_problems ?? repoAlerts.length}</Badge>
            <Badge tone={qualityAlerts.length ? "danger" : "neutral"}>gate failures {overviewData.counts?.quality_gate_failures ?? qualityAlerts.length}</Badge>
          </>} />
        {overview.error && !overview.data ? (
          <div className="p-4"><ErrorState message={(overview.error as Error).message} onRetry={() => overview.refetch()} /></div>
        ) : !repoAlerts.length && !qualityAlerts.length ? (
          <EmptyState icon={<ShieldCheck size={15} />} title="No blocking quality or verification alerts"
            hint={projects.data ? "All active projects have passing gates or no active phase." : "Loading portfolio posture…"} />
        ) : (
          <div className="grid gap-0 lg:grid-cols-2 lg:divide-x lg:divide-line">
            <div>
              <div className="flex items-center justify-between border-b border-line px-4 py-2">
                <span className="eyebrow">Repository verification problems</span>
                <Link to="/repository-verification" className="text-[10px] text-sky hover:underline">Open</Link>
              </div>
              {repoAlerts.length ? repoAlerts.map(([projectId, value]) => (
                <AlertRow key={projectId}
                  icon={<AlertTriangle size={13} />}
                  title={pj.find((p) => p.id === projectId)?.name || projectId}
                  detail={`${verificationPresentation(value.repository_status).label}${(value.repository_reasons || []).length ? ` — ${(value.repository_reasons || []).slice(0, 2).join("; ")}` : ""}`}
                  to={`/projects/${projectId}`} />
              )) : <div className="px-4 py-4 text-[11px] text-faint">No repository verification problems reported.</div>}
            </div>
            <div>
              <div className="flex items-center justify-between border-b border-line px-4 py-2">
                <span className="eyebrow">Quality gate failures</span>
                <Link to="/quality" className="text-[10px] text-sky hover:underline">Open</Link>
              </div>
              {qualityAlerts.length ? qualityAlerts.map(([projectId, value]) => (
                <AlertRow key={projectId}
                  icon={<AlertTriangle size={13} />}
                  title={pj.find((p) => p.id === projectId)?.name || projectId}
                  detail={`Phase ${value.phase_number ?? "—"}: ${(value.failed_gates || []).slice(0, 2).map((g: any) => g.key).join(", ")}`}
                  to={`/projects/${projectId}`} />
              )) : <div className="px-4 py-4 text-[11px] text-faint">No quality gate failures reported for active phases.</div>}
            </div>
          </div>
        )}
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1.35fr_1fr]">
        {/* 3. Project activity */}
        <Card>
          <CardHeader eyebrow="Delivery" title="Project activity"
            action={<Link to="/projects" className="inline-flex items-center gap-1 text-[10.5px] text-muted hover:text-ink">All projects <ArrowUpRight size={11} /></Link>} />
          {!pj.length ? (
            <EmptyState icon={<FolderKanban size={15} />} title="No projects yet"
              hint="Create a project from a repository to start delivery."
              action={<Button size="sm" variant="signal" onClick={() => nav("/new-project")}>New project</Button>} />
          ) : (
            <div className="divide-y divide-line">
              {(activeProjects.length ? activeProjects : pj).slice(0, 6).map((p) => (
                <Link key={p.id} to={`/projects/${p.id}`}
                  className="grid grid-cols-[1fr_auto] items-center gap-4 px-4 py-3 hover:bg-inset/60">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <strong className="truncate text-[12.5px] font-semibold">{p.name}</strong>
                      <span className="font-mono text-[10px] text-faint">{p.progress_pct ?? 0}%</span>
                      {p.github_repo_owner && p.github_repo_name ? (
                        <span className="truncate font-mono text-[9.5px] text-faint">{p.github_repo_owner}/{p.github_repo_name}</span>
                      ) : null}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
                      {statusLabel(p.effective_status || p.status)} · {p.tasks_completed || 0}/{p.tasks_total || 0} tasks · {timeAgo(p.updated_at)}
                    </div>
                    <div className="mt-2 max-w-[420px]"><ProgressBar value={p.progress_pct} /></div>
                  </div>
                  <StatusBadge status={p.effective_status || p.status} />
                </Link>
              ))}
            </div>
          )}
        </Card>

        {/* 4. Current execution status */}
        <Card>
          <CardHeader eyebrow={`Executions · ${runningExecutions.length} active`} title="Current execution status"
            action={<Link to="/executions" className="text-[10.5px] text-muted hover:text-ink">All executions</Link>} />
          <div className="p-4">
            {executions.error ? <ErrorState message={(executions.error as Error).message} onRetry={() => executions.refetch()} /> : null}
            {runningExecutions.length ? (
              <div className="mb-3 divide-y divide-line border border-line">
                {runningExecutions.slice(0, 4).map((row) => (
                  <div key={row.id} className="flex flex-wrap items-center gap-2 px-2.5 py-2">
                    <StatusBadge status={row.state || row.status} />
                    <span className="font-mono text-[10px] text-faint">{row.task_key || "—"}</span>
                    <span className="min-w-0 flex-1 truncate text-[11px]">{row.task_title || "—"}</span>
                    <span className="text-[10px] text-muted">{row.agent_name || "—"}</span>
                  </div>
                ))}
              </div>
            ) : null}
            {recentExecutions.length ? (
              <div className="divide-y divide-line border border-line">
                {recentExecutions.map((row) => (
                  <div key={row.id} className="flex flex-wrap items-center gap-2 px-2.5 py-2">
                    <StatusBadge status={row.state || row.status} />
                    <span className="min-w-0 flex-1 truncate text-[11px]">
                      <span className="font-mono text-[9.5px] text-faint">{row.task_key || "—"}</span> {row.task_title || "—"}
                    </span>
                    <span className="text-[10px] text-muted">{row.agent_name || "—"}</span>
                    <span className="font-mono text-[9.5px] text-faint">
                      {row.duration_ms ? fmtDuration(row.duration_ms) : timeAgo(row.created_at)}
                    </span>
                  </div>
                ))}
              </div>
            ) : !executions.isLoading ? (
              <EmptyState icon={<Activity size={15} />} title="No executions recorded"
                hint="Executions appear when agents start work on tasks." />
            ) : <LoadingState rows={3} />}
          </div>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_1fr]">
        {/* 5. Agent activity */}
        <Card>
          <CardHeader eyebrow={`Fleet · ${agentRows.length || d.agents || 0} agents`} title="Agent activity"
            action={<Link to="/agents" className="text-[10.5px] text-muted hover:text-ink">Agents and departments</Link>} />
          <div className="grid grid-cols-4 divide-x divide-line border-b border-line">
            {[
              ["Working", runningAgents, "info"],
              ["Idle", idleAgents, "neutral"],
              ["Blocked", blockedAgents, "warn"],
              ["Error", d.error_agents ?? agentsByStatus.error ?? 0, "danger"],
            ].map(([label, value, tone]) => (
              <div key={String(label)} className="px-3 py-2.5">
                <div className="eyebrow">{label}</div>
                <div className="mt-1 font-mono text-[18px] leading-none">{value as number}</div>
                <div className="mt-1 text-[9.5px] text-faint">{tone as string}</div>
              </div>
            ))}
          </div>
          <div className="divide-y divide-line">
            {activeAgentsList.length ? activeAgentsList.map((agent) => (
              <div key={agent.id} className="flex flex-wrap items-center gap-2 px-4 py-2.5">
                <StatusBadge status={agent.status} />
                <span className="min-w-0 flex-1 truncate text-[11.5px] font-medium">{agent.name}</span>
                <span className="hidden text-[10px] text-muted sm:block">{agent.designation || agent.agent_key}</span>
                <span className="font-mono text-[9.5px] text-faint">{agent.current_task_key || timeAgo(agent.last_activity_at)}</span>
              </div>
            )) : <EmptyState icon={<Users size={15} />} title="No agent activity recorded" />}
          </div>
        </Card>

        {/* 6. Recent decisions */}
        <Card>
          <CardHeader eyebrow="Autonomous governance" title="Recent decisions"
            action={<Link to="/decisions" className="text-[10.5px] text-muted hover:text-ink">Decision history</Link>} />
          <div className="px-4 py-1">
            {(Array.isArray(decisions.data) ? decisions.data : []).slice(0, 5).map((decision: any) => (
              <DecisionCard key={decision.id} decision={decision} />
            ))}
            {!(Array.isArray(decisions.data) ? decisions.data : []).length ? (
              <EmptyState icon={<Gavel size={15} />} title="No decisions published" />
            ) : null}
          </div>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1.35fr_1fr]">
        {/* 7. Recent system events */}
        <Card>
          <CardHeader eyebrow="Telemetry" title="Recent system events"
            subtitle="Server-sent events merged with the persisted activity log."
            action={<Badge tone="ok" dot>streaming</Badge>} />
          <div className="p-4">
            <ActivityTimeline items={feed} />
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow={`Blocked · ${blockedTasks.length}`} title="Blocked tasks"
            action={<Link to="/tasks" className="text-[10.5px] text-muted hover:text-ink">Task Board</Link>} />
          <div className="px-4 py-1">
            {blockedTasks.slice(0, 6).map((task) => (
              <TaskRow key={task.id} task={task} onOpen={() => nav("/tasks")} />
            ))}
            {!blockedTasks.length ? (
              <EmptyState icon={<CheckCircle2 size={15} />} title="Nothing blocked"
                hint="Every queued task has what it needs." />
            ) : null}
          </div>
          <div className="border-t border-line px-4 py-2.5 text-[10.5px] text-faint">
            {fmtTime(Date.now())} · live dashboard state
          </div>
        </Card>
      </div>
    </div>
  );
}
