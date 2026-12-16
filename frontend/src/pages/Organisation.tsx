import { type ReactNode, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, Gavel, Network, UserRound, X } from "lucide-react";
import {
  getAgentActivity, getAgents, getAuthorityRules, getDepartments, getExecutives, getHierarchy,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import {
  Badge, Card, CardHeader, DataTable, Drawer, EmptyState, ErrorState, KV, LoadingState,
  PageHeader, StatusBadge,
} from "../components/ui";

function isConfigured(kpi: any) {
  const source = String(kpi?.source ?? "").trim().toLowerCase();
  return Boolean(source) && !["not configured", "unknown", "n/a"].includes(source);
}

function AuthorityCard({ title, sub, tag, label, icon, strong = false }: {
  title: string;
  sub: string;
  tag: string;
  label: string;
  icon: ReactNode;
  strong?: boolean;
}) {
  return (
    <div className={`relative flex h-full min-w-0 flex-col p-4 ${strong ? "bg-signal-soft" : "bg-paper"}`}>
      <div className="flex items-center gap-2">
        <span className="font-mono text-[9px] uppercase tracking-[0.14em] text-faint">{label}</span>
        <span className={`ml-auto grid h-8 w-8 place-items-center border ${strong ? "border-signal/30 text-signal" : "border-line text-muted"}`}>{icon}</span>
      </div>
      <strong className="mt-3 block text-[12.5px]">{title}</strong>
      <span className="mt-1 text-[10.5px] leading-relaxed text-muted">{sub}</span>
      <span className="mt-auto pt-3 font-mono text-[9px] uppercase tracking-[0.12em] text-faint">{tag}</span>
      {strong ? <span className="absolute inset-x-0 top-0 h-[2px] bg-signal" /> : null}
    </div>
  );
}

function KpiList({ kpis }: { kpis?: any[] }) {
  const items = Array.isArray(kpis) ? kpis : [];
  if (!items.length) return <div className="text-[10.5px] text-faint">Data source not configured</div>;
  return (
    <div className="space-y-1">
      {items.map((kpi, i) => (
        <div key={`${kpi?.name || "kpi"}-${i}`} className="flex items-center justify-between gap-2 text-[10.5px]">
          <span className="truncate text-muted">{kpi?.name || "Unnamed KPI"}</span>
          <span className="shrink-0 font-mono text-faint">
            {isConfigured(kpi) ? (kpi.target ? String(kpi.target) : "configured") : "—"}
          </span>
        </div>
      ))}
    </div>
  );
}

export default function Organisation() {
  const hierarchy = useLive(["hierarchy"], getHierarchy, 8000);
  const departments = useLive(["departments"], getDepartments, 8000);
  const agents = useLive(["agents"], () => getAgents(), 8000);
  const executives = useLive(["executives"], getExecutives, 8000);
  const authority = useLive(["authority"], getAuthorityRules, 8000);

  const [selected, setSelected] = useState<any>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const activity = useLive(
    ["agent-activity", selected?.id],
    () => (selected ? getAgentActivity(selected.agent_key || selected.id).catch(() => []) : Promise.resolve([])),
    5000,
    { enabled: !!selected },
  );

  const agentList: any[] = agents.data || [];
  const deptList: any[] = departments.data || [];
  const execList: any[] = executives.data || [];
  const rules: any[] = authority.data || [];

  const stats = useMemo(() => {
    const by = (s: string) => agentList.filter((a) => a.status === s).length;
    return { total: agentList.length, working: by("working"), idle: by("idle"), blocked: by("blocked"), error: by("error") };
  }, [agentList]);

  const expandedDepartment = deptList.find((d) => d.id === expanded) || null;
  const expandedAgents = expanded
    ? agentList.filter((a) => a.department_id === expanded || a.department === expandedDepartment?.name)
    : [];

  if (hierarchy.isLoading && !hierarchy.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Organisation / structure" title="Command structure"
        description="CTO at the top, with the AI Approval Manager and Orchestrator as parallel branches into departments and specialists."
        actions={<>
          <Badge tone="accent">{stats.total} agents</Badge>
          <Badge tone="ok">{stats.working} working</Badge>
          <Badge>{stats.idle} idle</Badge>
          {stats.blocked ? <Badge tone="warn">{stats.blocked} blocked</Badge> : null}
          {stats.error ? <Badge tone="danger">{stats.error} error</Badge> : null}
        </>} />

      {hierarchy.error ? <ErrorState message={(hierarchy.error as Error).message} onRetry={() => hierarchy.refetch()} /> : null}

      {/* Command chain */}
      <Card>
        <CardHeader eyebrow="Authority" title="Chain of command"
          subtitle="Final technical authority sits with the CTO. Governance and delivery branch in parallel beneath it."
          action={<Badge tone="accent" className="hidden sm:inline-flex">2 branches</Badge>} />
        <div className="p-4">
          <div className="mx-auto max-w-4xl border border-line bg-line">
            <div className="grid gap-px sm:grid-cols-2">
              <div className="sm:col-span-2">
                <AuthorityCard title="CTO" sub="Highest decision authority · conflict resolution · decision log"
                  tag="Root authority" label="Root" icon={<Gavel size={15} />} strong />
              </div>
              <AuthorityCard title="AI Approval Manager" sub="Deputy CTO · routine decisions · governance"
                tag="Governance branch" label="Branch 01" icon={<UserRound size={15} />} />
              <AuthorityCard title="Orchestrator" sub="Chief AI Officer · lifecycle, task board, dependencies, dispatch"
                tag="Delivery branch" label="Branch 02" icon={<Network size={15} />} />
            </div>
          </div>

          <div className="mt-4 border-t border-line pt-4">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <div className="eyebrow">Operating departments</div>
                <p className="mt-1 text-[11px] leading-relaxed text-muted">Select a department to inspect its assigned specialists.</p>
              </div>
              <span className="font-mono text-[10px] uppercase tracking-[0.1em] text-faint">{deptList.length} units</span>
            </div>
            <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 min-[1100px]:grid-cols-5">
              {deptList.map((dept) => {
                const working = dept.workload?.working_agents || 0;
                const pending = dept.workload?.pending || 0;
                return (
                  <button key={dept.id} onClick={() => setExpanded(expanded === dept.id ? null : dept.id)}
                    aria-expanded={expanded === dept.id}
                    title={`${dept.name} · ${working} working · ${pending} pending`}
                    className={`group flex min-h-10 min-w-0 items-center gap-2 border px-3 py-2 text-left transition-colors ${
                      expanded === dept.id ? "border-signal bg-signal-soft" : "border-line bg-paper hover:border-line-strong hover:bg-surface"
                    }`}>
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${working ? "bg-forest" : pending ? "bg-amber" : "bg-line-strong"}`} />
                    <span className="line-clamp-2 min-w-0 flex-1 text-[11px] font-medium leading-snug">{dept.name}</span>
                    <span className="shrink-0 font-mono text-[9.5px] text-faint">{dept.agent_count || 0}</span>
                  </button>
                );
              })}
            </div>
            {expanded && expandedDepartment ? (
              <div className="mt-3 border border-line bg-inset/40">
                <div className="flex items-center justify-between gap-3 border-b border-line px-3 py-2">
                  <div className="min-w-0">
                    <div className="eyebrow">Department roster</div>
                    <div className="truncate text-[11.5px] font-semibold">{expandedDepartment.name}</div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="font-mono text-[9.5px] text-faint">{expandedAgents.length} agents</span>
                    <button onClick={() => setExpanded(null)} aria-label="Close department roster"
                      className="text-faint hover:text-ink"><X size={13} /></button>
                  </div>
                </div>
                {expandedAgents.length ? (
                  <div className="grid max-h-[260px] gap-1 overflow-auto p-2 sm:grid-cols-2 xl:grid-cols-3">
                    {expandedAgents.map((a) => (
                      <button key={a.id} onClick={() => setSelected(a)}
                        className="flex min-w-0 items-center gap-2 border border-transparent px-2 py-1.5 text-left hover:border-line hover:bg-paper">
                        <StatusBadge status={a.status} />
                        <span className="truncate text-[11px]">{a.name}</span>
                        <span className="ml-auto truncate text-[9.5px] text-faint">{a.designation}</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="px-3 py-3 text-[11px] text-faint">No agents assigned to this department.</div>
                )}
              </div>
            ) : null}
          </div>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        {/* Hierarchy */}
        <Card className="min-w-0">
          <CardHeader eyebrow="Reporting lines" title="Hierarchy" action={<span className="text-[10px] text-faint">Click an agent</span>} />
          <div className="max-h-[380px] overflow-auto p-4">
            <div className="mb-1 flex items-center gap-2 border-b border-line pb-2 text-[11.5px]">
              <Gavel size={13} className="text-signal" /><strong>CTO</strong>
              <span className="text-[10px] text-faint">highest decision authority</span>
            </div>
            {(hierarchy.data?.tree || []).map((node: any) => (
              <TreeNode key={node.id} node={node} depth={0} onSelect={setSelected} />
            ))}
            {!(hierarchy.data?.tree || []).length ? <EmptyState title="No hierarchy recorded" /> : null}
          </div>
        </Card>

        {/* Departments */}
        <Card className="min-w-0">
          <CardHeader eyebrow={`Departments · ${deptList.length}`} title="Operating units" />
          <div className="max-h-[380px] space-y-2 overflow-auto p-4">
            {deptList.map((d) => (
              <div key={d.id} className="border border-line bg-paper p-3">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] font-semibold">{d.name}</div>
                    <div className="mt-0.5 line-clamp-2 text-[10.5px] leading-relaxed text-muted">{d.mission}</div>
                  </div>
                  <Badge>{d.agent_count}</Badge>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {d.manager_name || d.head_agent_key ? <Badge tone="accent">Head: {d.manager_name || d.head_agent_key}</Badge> : null}
                  <Badge tone="ok">{d.workload?.working_agents || 0} working</Badge>
                  <Badge>{d.workload?.pending || 0} pending</Badge>
                </div>
                <div className="mt-2 border-t border-line pt-2">
                  <div className="eyebrow mb-1.5">KPIs</div>
                  <KpiList kpis={d.kpis} />
                </div>
              </div>
            ))}
            {!deptList.length ? <EmptyState title="No departments" /> : null}
          </div>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        {/* Executives */}
        <Card className="min-w-0">
          <CardHeader eyebrow={`Council · ${execList.length}`} title="Executive council" />
          <div className="max-h-[400px] space-y-2 overflow-auto p-4">
            {execList.map((e) => (
              <div key={e.id || e.agent_key} className="border border-line bg-paper p-3">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="text-[12px] font-semibold">{e.executive_role || e.name}</div>
                    <div className="text-[10.5px] text-muted">{e.name}{e.department ? ` · ${e.department}` : ""}</div>
                  </div>
                  <StatusBadge status={e.status || "idle"} />
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {e.authority_level ? <Badge tone="accent">{e.authority_level}</Badge> : null}
                  {e.cost_center ? <Badge>{e.cost_center}</Badge> : null}
                </div>
                <div className="mt-2 grid gap-1.5 text-[10.5px] sm:grid-cols-2">
                  <div><div className="eyebrow">Decision rights</div><div className="mt-1 text-muted">{(e.decision_rights || []).join(", ") || "—"}</div></div>
                  <div><div className="eyebrow">Escalation path</div><div className="mt-1 text-muted">{(e.escalation_path || []).join(" → ") || "—"}</div></div>
                </div>
                <div className="mt-2 border-t border-line pt-2"><KpiList kpis={e.kpis} /></div>
              </div>
            ))}
            {!execList.length ? <EmptyState title="No executive data" hint="The executive council appears when agents are available." /> : null}
          </div>
        </Card>

        {/* Authority matrix */}
        <Card className="min-w-0">
          <CardHeader eyebrow={`Rules · ${rules.length}`} title="Authority matrix" />
          <div className="max-h-[400px] overflow-auto">
            <table className="w-full border-collapse text-[11px]">
              <thead>
                <tr className="border-b border-line bg-inset/60 text-left">
                  {["Scope", "Subject", "Decision", "State"].map((h) => <th key={h} className="px-3 py-2 text-[9.5px] font-semibold uppercase tracking-[0.08em] text-faint">{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {rules.map((r) => (
                  <tr key={r.id} className="border-b border-line align-top last:border-0">
                    <td className="px-3 py-2 font-mono text-[10px] text-muted">{r.scope}</td>
                    <td className="px-3 py-2">
                      <div className="font-medium">{r.subject}</div>
                      {r.description ? <div className="mt-0.5 text-[9.5px] text-faint">{r.description}</div> : null}
                    </td>
                    <td className="px-3 py-2">
                      <Badge tone={r.decision_level === "human_ceo" || r.protected ? "danger" : r.decision_level === "auto" ? "ok" : "warn"}>
                        {r.decision_level === "human_ceo" ? "Human-reserved" : r.decision_level === "auto" ? "Auto" : "AI executive"}
                        {r.protected ? " · protected" : ""}
                      </Badge>
                    </td>
                    <td className="px-3 py-2"><Badge tone={r.enabled ? "ok" : "warn"}>{r.enabled ? "enabled" : "disabled"}</Badge></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!rules.length ? <EmptyState title="No authority rules" /> : null}
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader eyebrow={`Roster · ${agentList.length}`} title="All agents" />
        <DataTable rows={agentList} rowKey={(a: any) => a.id} onRow={setSelected} pageSize={15}
          empty={<EmptyState title="No agents" />}
          columns={[
            { key: "name", label: "Agent", render: (a: any) => (<><strong className="text-[11.5px]">{a.name}</strong><div className="font-mono text-[9.5px] text-faint">{a.agent_key}</div></>) },
            { key: "department", label: "Department", render: (a: any) => <span className="text-[11px]">{a.department}</span> },
            { key: "designation", label: "Role", render: (a: any) => <span className="text-[11px] text-muted">{a.designation}</span> },
            { key: "level", label: "Lvl", align: "right" },
            { key: "reporting_manager_name", label: "Reports to", render: (a: any) => <span className="text-[11px]">{a.reporting_manager_name || "—"}</span> },
            { key: "model_id", label: "Model", render: (a: any) => <span className="font-mono text-[10px] text-muted">{a.model_id || a.model_tier}</span> },
            { key: "status", label: "Status", render: (a: any) => <StatusBadge status={a.status} /> },
          ]} />
      </Card>

      {selected ? (
        <Drawer title={selected.name} subtitle={selected.designation || selected.agent_key} onClose={() => setSelected(null)}>
          <div className="space-y-5">
            <div className="flex flex-wrap gap-1.5">
              <StatusBadge status={selected.status} />
              <Badge>{selected.department || "Executive"}</Badge>
              {selected.level ? <Badge tone="accent">L{selected.level}</Badge> : null}
            </div>
            <KV rows={[
              ["Role", selected.designation],
              ["Agent key", <span className="font-mono text-[10.5px]">{selected.agent_key}</span>],
              ["Reports to", selected.reporting_manager_name || "CTO"],
              ["Model", <span className="font-mono text-[10.5px]">{selected.model_id || selected.model_tier}</span>],
              ["Current task", selected.current_task_key || "—"],
              ["Completed", selected.completed_task_count ?? 0],
              ["Last active", fmtTime(selected.last_activity_at)],
              ["Last action", selected.last_action || "—"],
            ]} />
            <div>
              <div className="eyebrow mb-1.5">Responsibilities</div>
              <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">{(selected.responsibilities || []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
            </div>
            <div>
              <div className="eyebrow mb-1.5">Prohibited</div>
              <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">{(selected.prohibited || []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
            </div>
            <div>
              <div className="eyebrow mb-1.5">Write scope</div>
              <div className="flex flex-wrap gap-1">{(selected.write_scope || []).map((w: string, i: number) => <span key={i} className="border border-line bg-inset px-1.5 py-0.5 font-mono text-[9.5px]">{w}</span>)}</div>
            </div>
            <div>
              <div className="eyebrow mb-1.5">Permission rules</div>
              <div className="max-h-[140px] overflow-y-auto border border-line bg-inset p-2 font-mono text-[9.5px] leading-relaxed text-muted">
                {(selected.permission_rules || []).map((r: any, i: number) => <div key={i}>{r.effect === "deny" ? "✕" : "✓"} {r.action} {r.resource}</div>)}
              </div>
            </div>
            <div>
              <div className="eyebrow mb-1.5">Recent activity</div>
              {(activity.data || []).slice(0, 10).map((e: any) => (
                <div key={e.id} className="flex gap-2 border-b border-line py-1.5 last:border-0">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-sky" />
                  <div className="min-w-0"><div className="text-[11px]">{e.summary}</div><div className="font-mono text-[9.5px] text-faint">{fmtTime(e.created_at)}</div></div>
                </div>
              ))}
              {!(activity.data || []).length ? <div className="text-[11px] text-faint">No activity recorded.</div> : null}
            </div>
          </div>
        </Drawer>
      ) : null}
    </div>
  );
}

function TreeNode({ node, depth, onSelect }: { node: any; depth: number; onSelect: (node: any) => void }) {
  const [open, setOpen] = useState(depth < 2);
  const children = node.children || [];
  return (
    <div style={{ marginLeft: depth ? 12 : 0 }}>
      <div className="flex items-center gap-1 py-0.5">
        {children.length ? (
          <button onClick={() => setOpen(!open)} aria-label={`${open ? "Collapse" : "Expand"} ${node.name}`} aria-expanded={open}
            className="grid h-5 w-5 place-items-center text-faint hover:text-ink">
            {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          </button>
        ) : <span className="h-5 w-5" />}
        <button onClick={() => onSelect(node)} className="flex min-w-0 flex-1 items-center gap-2 text-left">
          <StatusBadge status={node.status || "idle"} label={node.name} />
          <span className="truncate text-[10.5px] text-muted">{node.designation}</span>
          {node.department ? <span className="ml-auto shrink-0 text-[9.5px] text-faint">{node.department}</span> : null}
        </button>
      </div>
      {open && children.length ? (
        <div className="ml-[9px] border-l border-line pl-1">{children.map((c: any) => <TreeNode key={c.id} node={c} depth={depth + 1} onSelect={onSelect} />)}</div>
      ) : null}
    </div>
  );
}
