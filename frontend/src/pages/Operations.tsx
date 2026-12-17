import { Link } from "react-router-dom";
import {
  Activity, AlertTriangle, CheckCircle2, Clock, Cpu, Database, Gauge, HardDrive,
  RefreshCw, Server, ShieldAlert, Wrench, Zap,
} from "lucide-react";
import {
  getActivity, getDashboard, getDispatchMetrics, getExecutions, getGovernanceBudgets,
  getGovernanceState, getHealthDetails,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime, statusLabel } from "../lib/utils";
import {
  ActivityTimeline, Badge, Button, Card, CardHeader, EmptyState, ErrorState, KV, LoadingState,
  PageHeader, Stat, StatusBadge,
} from "../components/ui";

function latency(ms?: number | null) {
  if (ms === null || ms === undefined) return "—";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function forbidden(error: unknown) {
  return (error as any)?.status === 403;
}

export default function Operations() {
  const health = useLive(["health-details"], getHealthDetails, 10000);
  const metrics = useLive(["dispatch-metrics", 24], () => getDispatchMetrics(24).catch(() => null), 15000);
  const governance = useLive(["governance-state"], getGovernanceState, 15000, { retry: false });
  const budgets = useLive(["governance-budgets"], getGovernanceBudgets, 30000, { retry: false });
  const executions = useLive(["executions", "active"], () => getExecutions({ limit: 100 }).catch(() => []), 6000);
  const activity = useLive(["activity", 20], () => getActivity({ limit: 20 }).catch(() => []), 8000);
  const dashboard = useLive(["dashboard"], () => getDashboard().catch(() => null), 10000);

  if (health.isLoading && !health.data) return <LoadingState rows={8} />;

  const h: any = health.data || {};
  const m: any = metrics.data || {};
  const d: any = dashboard.data || {};
  const execList: any[] = executions.data || [];
  const activeExecutions = execList.filter((row) =>
    ["dispatching", "running", "waiting"].includes(row.state || row.status));
  const govForbidden = forbidden(governance.error) || forbidden(budgets.error);
  const emergencyRaw = governance.data?.emergency_stop;
  const emergencyActive = Boolean(
    emergencyRaw?.active ?? emergencyRaw?.value?.active ?? emergencyRaw?.emergency_stop?.active ?? false,
  );
  const emergencyReason = emergencyRaw?.reason ?? emergencyRaw?.value?.reason ?? "";
  const healthRows: [string, string, string][] = [
    ["database", "Database", h.database?.status],
    ["workspace", "Workspace", h.workspace?.status],
    ["opencode", "OpenCode service", h.opencode?.status],
    ["github", "GitHub integration", h.github?.status],
    ["scheduler", "Scheduler lease", h.scheduler?.status],
    ["executions", "Active executions", h.executions?.active ? "active" : "idle"],
  ];

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Operations / monitoring"
        title="Operations and Monitoring"
        description="System health, dispatcher performance, governance posture and active execution state from real backend indicators."
        actions={<Button size="sm" onClick={() => {
          health.refetch(); metrics.refetch(); governance.refetch(); budgets.refetch();
          executions.refetch(); activity.refetch();
        }}><RefreshCw size={12} />Refresh</Button>} />

      {health.error ? <ErrorState message={(health.error as Error).message} onRetry={() => health.refetch()} /> : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Running agents" value={d.agents_by_status?.working ?? d.active_agents ?? 0}
          icon={<Cpu size={14} />} tone="info" hint={`${d.idle_agents ?? 0} idle · ${d.blocked_agents ?? 0} blocked`} />
        <Stat label="Active executions" value={activeExecutions.length} icon={<Activity size={14} />}
          tone={activeExecutions.length ? "info" : undefined} hint={`${execList.length} recent records`} />
        <Stat label="Failed executions" value={m.failed ?? 0} icon={<AlertTriangle size={14} />}
          tone={(m.failed ?? 0) > 0 ? "danger" : undefined} hint="last 24 hours" />
        <Stat label="Emergency stop" value={govForbidden ? "restricted" : emergencyActive ? "active" : "clear"}
          icon={<ShieldAlert size={14} />} tone={emergencyActive ? "danger" : govForbidden ? "neutral" : "ok"}
          hint="governance state" />
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader eyebrow="System health" title="Live health indicators"
            subtitle="Facts backed by stored data and local integration checks." />
          <div className="p-4">
            {health.data ? (
              <div className="space-y-4">
                <div className="grid gap-px bg-line sm:grid-cols-2">
                  {healthRows.map(([key, label, value]) => (
                    <div key={key} className="flex items-center justify-between gap-2 bg-surface px-3 py-2.5">
                      <span className="text-[11.5px] text-muted">{label}</span>
                      <StatusBadge status={value || "unknown"} />
                    </div>
                  ))}
                </div>
                <KV columns={2} rows={[
                  ["Database path", <span className="break-all font-mono text-[10.5px]">{h.database?.path || "—"}</span>],
                  ["Workspace root", <span className="break-all font-mono text-[10.5px]">{h.workspace?.path || "—"}</span>],
                  ["OpenCode URL", <span className="break-all font-mono text-[10.5px]">{h.opencode?.service_url || "—"}</span>],
                  ["Scheduler lease holder", <span className="font-mono text-[10.5px]">{h.scheduler?.lease_holder || "—"}</span>],
                  ["Lease expires", fmtTime(h.scheduler?.lease_expires_at)],
                  ["GitHub recent events", h.github?.recent_events ?? 0],
                  ["GitHub last sync", fmtTime(h.github?.last_sync_at)],
                  ["Backups", `${h.backups?.count ?? 0} · last ${fmtTime(h.backups?.last_backup_at)}`],
                  ["Active executions (backend)", h.executions?.active ?? 0],
                ]} />
              </div>
            ) : <EmptyState icon={<Server size={15} />} title="Health details unavailable" />}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow="Dispatcher telemetry" title="Dispatcher performance (24h)"
            action={<Badge tone={m.executions ? "info" : "neutral"}>{m.executions ?? 0} executions</Badge>} />
          <div className="grid grid-cols-2 gap-px bg-line md:grid-cols-3">
            {[
              ["Avg latency", latency(m.avg_latency_ms), <Gauge key="g" size={13} />],
              ["P95 latency", latency(m.p95_latency_ms), <Activity key="a" size={13} />],
              ["Avg queue wait", latency(m.avg_queue_wait_ms), <Clock key="c" size={13} />],
              ["Tokens in / out", `${(m.tokens_in ?? 0).toLocaleString()} / ${(m.tokens_out ?? 0).toLocaleString()}`, <Cpu key="cpu" size={13} />],
              ["Retries", m.retries ?? 0, <RefreshCw key="r" size={13} />],
              ["429 limited", m.rate_limited_executions ?? 0, <Zap key="z" size={13} />],
            ].map(([label, value, icon]) => (
              <div key={String(label)} className="bg-surface px-4 py-3">
                <div className="flex items-center gap-1.5 text-faint">{icon}<span className="eyebrow">{label}</span></div>
                <div className="mt-1.5 font-mono text-[15px] tabular-nums">{value as any}</div>
              </div>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line px-4 py-3 text-[11px] text-muted">
            <span>Succeeded <strong className="font-mono text-ink">{m.succeeded ?? 0}</strong></span>
            <span>Failed <strong className="font-mono text-ink">{m.failed ?? 0}</strong></span>
            <span>Running <strong className="font-mono text-ink">{m.running ?? 0}</strong></span>
            <span>Spend <strong className="font-mono text-ink">${(m.cost_usd ?? 0).toFixed(4)}</strong></span>
          </div>
          <div className="border-t border-line px-4 py-2.5 text-[10.5px] text-faint">
            Queue wait, latency and spend are measured from stored task executions.
          </div>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card>
          <CardHeader eyebrow="Governance" title="Governance posture"
            action={govForbidden ? <Badge tone="neutral">restricted</Badge> : (
              <StatusBadge status={emergencyActive ? "blocked" : "healthy"} label={emergencyActive ? "Emergency stop active" : "Operating normally"} />
            )} />
          <div className="p-4">
            {govForbidden ? (
              <EmptyState icon={<ShieldAlert size={15} />} title="Governance state requires CEO or auditor access"
                hint="The backend enforces role permissions. Ask an administrator for access." />
            ) : governance.error && !governance.data ? (
              <ErrorState message={(governance.error as Error).message} onRetry={() => governance.refetch()} />
            ) : (
              <div className="space-y-4">
                {emergencyActive ? (
                  <div className="flex items-start gap-2 border border-rose/40 bg-rose-soft px-3 py-2 text-[11.5px] text-rose">
                    <ShieldAlert size={14} className="mt-0.5 shrink-0" />
                    <span>Emergency stop is active{emergencyReason ? `: ${emergencyReason}` : "."} New work is halted until cleared by the CEO.</span>
                  </div>
                ) : (
                  <div className="flex items-center gap-2 border border-forest/40 bg-forest-soft px-3 py-2 text-[11.5px] text-forest">
                    <CheckCircle2 size={14} /> <span>No emergency stop is active.</span>
                  </div>
                )}
                <KV columns={2} rows={[
                  ["Emergency stop", emergencyActive ? "active" : "clear"],
                  ["Audit entries", governance.data?.audit?.count ?? "—"],
                  ["Secret key", governance.data?.secret_key_fingerprint ? (
                    <span className="font-mono text-[10px]">{String(governance.data.secret_key_fingerprint).slice(0, 12)}…</span>
                  ) : "—"],
                  ["Server time", fmtTime(governance.data?.server_time)],
                ]} />
                <div>
                  <div className="eyebrow mb-1.5">Budgets</div>
                  {budgets.error && !budgets.data ? (
                    <div className="text-[11px] text-faint">Budget settings are not available for this role.</div>
                  ) : (
                    <pre className="doc-view max-h-[160px]">{JSON.stringify(budgets.data ?? {}, null, 2)}</pre>
                  )}
                </div>
                <div className="border-t border-line pt-3 text-[10.5px] text-faint">
                  Emergency stop controls and backups remain human-reserved in the backend.
                  <Link to="/settings" className="ml-1 text-sky hover:underline">Open Settings</Link>
                </div>
              </div>
            )}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow={`Active · ${activeExecutions.length}`} title="Running and waiting executions"
            action={<Link to="/executions" className="text-[10.5px] text-muted hover:text-ink">All executions</Link>} />
          <div className="p-4">
            {executions.error ? <ErrorState message={(executions.error as Error).message} onRetry={() => executions.refetch()} /> : null}
            {activeExecutions.length ? (
              <div className="divide-y divide-line border border-line">
                {activeExecutions.slice(0, 12).map((row) => (
                  <div key={row.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                    <StatusBadge status={row.state || row.status} />
                    <span className="font-mono text-[10px] text-faint">{row.task_key || "—"}</span>
                    <span className="min-w-0 flex-1 truncate text-[11.5px]">{row.task_title || "—"}</span>
                    <span className="text-[10px] text-muted">{row.agent_name || "—"}</span>
                    <span className="w-full font-mono text-[9.5px] text-faint">
                      {row.project_name || "—"} · heartbeat {fmtTime(row.heartbeat_at)} · checkpoint {statusLabel(row.checkpoint_state || "none")}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState icon={<Wrench size={15} />} title="No active executions"
                hint="Running, dispatching and waiting executions appear here." />
            )}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader eyebrow="Recent events" title="Latest activity"
          action={<Link to="/activity" className="text-[10.5px] text-muted hover:text-ink">Activity and audit</Link>} />
        <div className="p-4">
          <ActivityTimeline items={(activity.data || []).slice(0, 12)} emptyLabel="No activity recorded yet" />
        </div>
      </Card>

      <div className="grid gap-3 sm:grid-cols-3">
        <Link to="/executions" className="flex items-center gap-3 border border-line bg-surface px-3.5 py-3 hover:border-ink">
          <Activity size={15} className="text-muted" /><span className="text-[11.5px] font-medium">Agent executions</span>
        </Link>
        <Link to="/activity" className="flex items-center gap-3 border border-line bg-surface px-3.5 py-3 hover:border-ink">
          <Database size={15} className="text-muted" /><span className="text-[11.5px] font-medium">Activity and audit history</span>
        </Link>
        <Link to="/settings" className="flex items-center gap-3 border border-line bg-surface px-3.5 py-3 hover:border-ink">
          <HardDrive size={15} className="text-muted" /><span className="text-[11.5px] font-medium">System settings</span>
        </Link>
      </div>
    </div>
  );
}
