import { useMemo, useState } from "react";
import { LayoutGrid, List, UsersRound } from "lucide-react";
import { getAgentActivity, getAgents, getProjects, getTasks } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import {
  ActivityTimeline, Badge, Card, DataTable, Drawer, EmptyState, ErrorState, FilterDropdown, KV,
  LoadingState, PageHeader, SearchBar, StatusBadge, Tabs,
} from "../components/ui";
import { AgentCard } from "../components/cards";

export default function Agents() {
  const agents = useLive(["agents"], () => getAgents(), 5000);
  const tasks = useLive(["tasks"], () => getTasks().catch(() => []), 8000);
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 15000);

  const [selected, setSelected] = useState<any>(null);
  const [tab, setTab] = useState("profile");
  const [query, setQuery] = useState("");
  const [department, setDepartment] = useState("");
  const [status, setStatus] = useState("");
  const [role, setRole] = useState("");
  const [project, setProject] = useState("");
  const [view, setView] = useState<"grid" | "table">("grid");

  const activity = useLive(
    ["agent-activity", selected?.id],
    () => (selected ? getAgentActivity(selected.agent_key || selected.id, 60).catch(() => []) : Promise.resolve([])),
    6000,
    { enabled: !!selected },
  );

  const list: any[] = agents.data || [];
  const rows = useMemo(() => list.filter((a) => {
    if (department && a.department !== department && a.department_id !== department) return false;
    if (status && a.status !== status) return false;
    if (role && a.authority_level !== role) return false;
    if (project && a.current_project_id !== project) return false;
    const q = query.trim().toLowerCase();
    return !q || `${a.name} ${a.agent_key} ${a.designation || ""} ${a.last_action || ""}`.toLowerCase().includes(q);
  }), [list, department, status, role, project, query]);

  const departments = [...new Set(list.map((a) => a.department).filter(Boolean))].sort() as string[];
  const roles = [...new Set(list.map((a) => a.authority_level).filter(Boolean))].sort() as string[];
  const activeProjects = (projects.data || []).filter((p: any) => p.status !== "completed");
  const agentTasks = selected ? (tasks.data || []).filter((t: any) => t.assigned_agent_id === selected.id) : [];

  if (agents.isLoading && !agents.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow={`Organisation / fleet · ${list.length} registered`} title="Agent command"
        description="Live status, current task, permissions and execution history for every agent in the organisation."
        actions={
          <div className="flex border border-line-strong">
            <button onClick={() => setView("grid")} aria-label="Card view" aria-pressed={view === "grid"}
              className={`grid h-8 w-8 place-items-center ${view === "grid" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}><LayoutGrid size={14} /></button>
            <button onClick={() => setView("table")} aria-label="Table view" aria-pressed={view === "table"}
              className={`grid h-8 w-8 place-items-center ${view === "table" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}><List size={14} /></button>
          </div>
        } />

      {agents.error ? <ErrorState message={(agents.error as Error).message} onRetry={() => agents.refetch()} /> : null}

      <Card>
        <div className="flex flex-wrap items-center gap-2 p-3">
          <SearchBar value={query} onChange={setQuery} placeholder="Search agents…" className="w-[200px]" />
          <FilterDropdown label="Dept" value={department} onChange={setDepartment} options={departments.map((d) => ({ value: d, label: d }))} />
          <FilterDropdown label="Status" value={status} onChange={setStatus}
            options={["idle", "working", "blocked", "error", "offline"].map((s) => ({ value: s, label: s }))} />
          <FilterDropdown label="Authority" value={role} onChange={setRole} options={roles.map((r) => ({ value: r, label: r }))} />
          <FilterDropdown label="Project" value={project} onChange={setProject} options={activeProjects.map((p: any) => ({ value: p.id, label: p.name }))} />
          <span className="ml-auto font-mono text-[10.5px] text-faint">{rows.length} shown</span>
        </div>
      </Card>

      {view === "grid" ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {rows.map((a) => <AgentCard key={a.id} agent={a} onOpen={setSelected} />)}
          {!rows.length ? <div className="sm:col-span-2 xl:col-span-3"><EmptyState icon={<UsersRound size={15} />} title="No agents match" /></div> : null}
        </div>
      ) : (
        <Card>
          <DataTable rows={rows} rowKey={(a: any) => a.id} onRow={setSelected} pageSize={20}
            empty={<EmptyState title="No agents match" />}
            columns={[
              { key: "name", label: "Agent", render: (a: any) => (<><strong className="text-[11.5px]">{a.name}</strong><div className="font-mono text-[9.5px] text-faint">{a.agent_key}</div></>) },
              { key: "department", label: "Department", render: (a: any) => a.department || "Executive" },
              { key: "authority_level", label: "Authority", render: (a: any) => a.authority_level || "department" },
              { key: "status", label: "Status", render: (a: any) => <StatusBadge status={a.status} /> },
              { key: "current_task_key", label: "Current task", render: (a: any) => <span className="font-mono text-[10px]">{a.current_task_key || "—"}</span> },
              { key: "completed_task_count", label: "Done", align: "right", render: (a: any) => <span className="font-mono">{a.completed_task_count ?? 0}</span> },
              { key: "last_activity_at", label: "Last active", render: (a: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{fmtTime(a.last_activity_at)}</span> },
            ]} />
        </Card>
      )}

      {selected ? (
        <Drawer title={selected.name} subtitle={selected.designation || selected.agent_key} onClose={() => setSelected(null)} width="560px">
          <div className="flex flex-wrap gap-1.5">
            <StatusBadge status={selected.status} />
            <Badge>{selected.department || "Executive"}</Badge>
            {selected.authority_level ? <Badge tone="accent">{selected.authority_level}</Badge> : null}
          </div>

          <div className="mt-4">
            <Tabs active={tab} onChange={setTab} ariaLabel="Agent sections" tabs={[
              { key: "profile", label: "Profile" },
              { key: "tasks", label: `Tasks (${agentTasks.length})` },
              { key: "permissions", label: "Permissions" },
              { key: "activity", label: "Activity" },
            ]} />
          </div>

          <div className="mt-4">
            {tab === "profile" ? (
              <div className="space-y-4">
                <p className="m-0 text-[11.5px] leading-relaxed text-muted">{selected.role_description}</p>
                <div>
                  <div className="eyebrow mb-1.5">Responsibilities</div>
                  <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">{(selected.responsibilities || []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
                </div>
                <KV rows={[
                  ["Reports to", selected.reporting_manager_name || "CTO"],
                  ["Level", selected.level],
                  ["Model", <span className="font-mono text-[10.5px]">{selected.model_id || selected.model_tier}</span>],
                  ["Completed tasks", selected.completed_task_count ?? 0],
                  ["Current task", selected.current_task_key || "—"],
                  ["Last activity", fmtTime(selected.last_activity_at)],
                  ["Latest message", selected.last_action || "—"],
                ]} />
              </div>
            ) : null}

            {tab === "tasks" ? (
              agentTasks.length ? (
                <div className="divide-y divide-line">
                  {agentTasks.map((t: any) => (
                    <div key={t.id} className="flex items-center gap-2 py-2">
                      <span className="font-mono text-[10px] text-faint">{t.task_key}</span>
                      <span className="min-w-0 flex-1 truncate text-[11.5px]">{t.title}</span>
                      <StatusBadge status={t.status} />
                    </div>
                  ))}
                </div>
              ) : <EmptyState title="No assigned tasks" />
            ) : null}

            {tab === "permissions" ? (() => {
              const rules: any[] = selected.permission_rules || [];
              const denyRules = rules.filter((r: any) => String(r?.effect || r?.mode || "").toLowerCase() === "deny" || String(r?.action || "").toLowerCase().includes("deny"));
              const restrictedPaths = denyRules
                .map((r: any) => r.path || r.paths || r.resource || r.target)
                .filter((value: any) => typeof value === "string" && (value.includes("/") || /path|file|dir/i.test(value)));
              const restrictedTools = denyRules
                .map((r: any) => r.tool || r.tools || r.action)
                .filter((value: any) => typeof value === "string" && !value.includes("/"));
              const prohibited: string[] = Array.isArray(selected.prohibited) ? selected.prohibited : [];
              return (
                <div className="space-y-4">
                  <div>
                    <div className="eyebrow mb-1.5">Allowed tools</div>
                    <div className="flex flex-wrap gap-1">
                      {(selected.assigned_tools || []).map((t: string) => <span key={t} className="border border-line bg-inset px-1.5 py-0.5 font-mono text-[9.5px]">{t}</span>)}
                      {!(selected.assigned_tools || []).length ? <span className="text-[11px] text-faint">none</span> : null}
                    </div>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Allowed file paths (write scope)</div>
                    <div className="flex flex-wrap gap-1">
                      {(selected.write_scope || []).map((s: string) => <span key={s} className="border border-line bg-inset px-1.5 py-0.5 font-mono text-[9.5px]">{s}</span>)}
                      {!(selected.write_scope || []).length ? <span className="text-[11px] text-faint">none</span> : null}
                    </div>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Restricted tools</div>
                    <div className="flex flex-wrap gap-1">
                      {[...restrictedTools, ...prohibited].filter((value, index, arr) => arr.indexOf(value) === index).map((t: string) => (
                        <span key={t} className="border border-rose/40 bg-rose-soft px-1.5 py-0.5 font-mono text-[9.5px] text-rose">{t}</span>
                      ))}
                      {![...restrictedTools, ...prohibited].length ? <span className="text-[11px] text-faint">none recorded</span> : null}
                    </div>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Restricted file paths</div>
                    <div className="flex flex-wrap gap-1">
                      {restrictedPaths.map((entry: string) => (
                        <span key={entry} className="border border-rose/40 bg-rose-soft px-1.5 py-0.5 font-mono text-[9.5px] text-rose">{entry}</span>
                      ))}
                      {!restrictedPaths.length ? <span className="text-[11px] text-faint">none recorded</span> : null}
                    </div>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Prohibited actions</div>
                    <p className="m-0 text-[11px] text-muted">{prohibited.join(", ") || "none recorded"}</p>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Permission rules (read-only, enforced by backend)</div>
                    <pre className="doc-view">{JSON.stringify(rules, null, 2)}</pre>
                  </div>
                </div>
              );
            })() : null}

            {tab === "activity" ? <ActivityTimeline items={activity.data || []} emptyLabel="No recent agent activity" /> : null}
          </div>
        </Drawer>
      ) : null}
    </div>
  );
}
