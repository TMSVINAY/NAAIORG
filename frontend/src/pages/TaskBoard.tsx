import { useDeferredValue, useMemo, useState } from "react";
import { LayoutGrid, ListTodo, RefreshCw, Search } from "lucide-react";
import { getAgents, getExecutions, getLifecyclePhases, getProjects, getTasks } from "../lib/api";
import { useLive } from "../lib/queries";
import { cn } from "../lib/utils";
import {
  Badge, Button, Card, DataTable, EmptyState, ErrorState, FilterDropdown, LoadingState,
  PageHeader, ProgressBar, SearchBar, StatusBadge,
} from "../components/ui";
import { FilterPanel, TaskCard } from "../components/enterprise";
import { TaskDrawer } from "../components/TaskDrawer";
import { TASK_COLUMNS, columnForStatus } from "../utils/status.js";

export default function TaskBoard() {
  const tasks = useLive(["tasks", "board"], () => getTasks(), 6000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 15000);
  const executions = useLive(["executions", "board"], () => getExecutions({ limit: 500 }).catch(() => []), 6000);
  const phases = useLive(["lifecycle-phases"], () => getLifecyclePhases().catch(() => []), 60000);

  const [search, setSearch] = useState("");
  const deferredSearch = useDeferredValue(search);
  const [projectId, setProjectId] = useState("");
  const [agentId, setAgentId] = useState("");
  const [phaseFilter, setPhaseFilter] = useState("");
  const [view, setView] = useState<"board" | "table">("board");
  const [selectedTask, setSelectedTask] = useState<any>(null);

  const agentList: any[] = agents.data || [];
  const agentById = useMemo(() => Object.fromEntries(agentList.map((a) => [a.id, a])), [agentList]);
  const phaseLabel: Record<string, string> = useMemo(() => {
    const map: Record<string, string> = {};
    for (const phase of (phases.data || []) as any[]) map[phase.key] = phase.label;
    return map;
  }, [phases.data]);

  const latestExecutionByTask = useMemo(() => {
    const map: Record<string, any> = {};
    const rows = [...((executions.data || []) as any[])].sort(
      (a, b) => (b.created_at || 0) - (a.created_at || 0),
    );
    for (const row of rows) {
      if (row.task_id && !map[row.task_id]) map[row.task_id] = row;
    }
    return map;
  }, [executions.data]);

  const rows = useMemo(() => {
    const needle = deferredSearch.trim().toLowerCase();
    return ((tasks.data || []) as any[]).filter((task) => {
      if (projectId && task.project_id !== projectId) return false;
      if (agentId && task.assigned_agent_id !== agentId) return false;
      if (phaseFilter && task.phase !== phaseFilter) return false;
      if (!needle) return true;
      const agent = agentById[task.assigned_agent_id];
      return `${task.task_key} ${task.title} ${task.description || ""} ${task.id} ${agent?.name || ""}`
        .toLowerCase()
        .includes(needle);
    });
  }, [tasks.data, projectId, agentId, phaseFilter, deferredSearch, agentById]);

  const projectsWithTasks = useMemo(() => {
    const map = new Map<string, string>();
    for (const project of (projects.data || []) as any[]) map.set(project.id, project.name);
    return [...map.entries()].map(([id, name]) => ({ id, name }));
  }, [projects.data]);

  const tasksByColumn = useMemo(() => {
    const map: Record<string, any[]> = {};
    for (const col of TASK_COLUMNS) map[col.key] = [];
    for (const task of rows) {
      const key = columnForStatus(task.status);
      (map[key] ||= []).push(task);
    }
    return map;
  }, [rows]);

  if (tasks.isLoading && !tasks.data) return <LoadingState rows={8} />;

  const failedCount = rows.filter((t) => ["failed", "cancelled"].includes(t.status)).length;
  const blockedCount = rows.filter((t) => t.status === "blocked").length;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Engineering / delivery"
        title="Task Board"
        description="Organisation-wide tasks grouped by their real backend status. Drag-and-drop is not offered because no backend transition API exists for it; open a task for actions supported by the API."
        actions={
          <>
            <div className="flex border border-line-strong" role="group" aria-label="Task view">
              <button type="button" onClick={() => setView("board")} aria-label="Board view" aria-pressed={view === "board"}
                className={cn("grid h-8 w-8 place-items-center", view === "board" ? "bg-ink text-paper" : "text-muted hover:text-ink")}>
                <LayoutGrid size={14} />
              </button>
              <button type="button" onClick={() => setView("table")} aria-label="Table view" aria-pressed={view === "table"}
                className={cn("grid h-8 w-8 place-items-center", view === "table" ? "bg-ink text-paper" : "text-muted hover:text-ink")}>
                <ListTodo size={14} />
              </button>
            </div>
            <Button size="sm" onClick={() => { tasks.refetch(); executions.refetch(); }}>
              <RefreshCw size={12} />Refresh
            </Button>
          </>
        } />

      {tasks.error ? <ErrorState message={(tasks.error as Error).message} onRetry={() => tasks.refetch()} /> : null}

      <FilterPanel summary={`${rows.length} task(s) · ${blockedCount} blocked · ${failedCount} failed`}>
        <SearchBar value={search} onChange={setSearch} placeholder="Search tasks…" className="w-[220px]" />
        <FilterDropdown label="Project" value={projectId} onChange={setProjectId}
          options={projectsWithTasks.map((p) => ({ value: p.id, label: p.name }))} />
        <FilterDropdown label="Agent" value={agentId} onChange={setAgentId}
          options={agentList.map((a: any) => ({ value: a.id, label: a.name }))} />
        <FilterDropdown label="Phase" value={phaseFilter} onChange={setPhaseFilter}
          options={((phases.data || []) as any[]).map((p) => ({ value: p.key, label: `${p.phase_number}. ${p.label}` }))} />
        <Button size="sm" variant="ghost" onClick={() => { setSearch(""); setProjectId(""); setAgentId(""); setPhaseFilter(""); }}
          disabled={!search && !projectId && !agentId && !phaseFilter}>
          Clear filters
        </Button>
      </FilterPanel>

      {view === "board" ? (
        !rows.length ? (
          <Card><EmptyState icon={<Search size={15} />} title="No tasks match"
            hint="Adjust the filters or start a phase to create tasks." /></Card>
        ) : (
          <div className="flex gap-3 overflow-x-auto pb-3" role="region" aria-label="Task board columns">
            {TASK_COLUMNS.map((col) => {
              const items = tasksByColumn[col.key] || [];
              const shown = items.slice(0, 60);
              return (
                <section key={col.key} aria-label={`${col.label} column`}
                  className="flex w-[260px] shrink-0 flex-col border border-line bg-paper">
                  <header className="flex items-center justify-between border-b border-line px-3 py-2">
                    <h3 className="font-mono text-[10px] uppercase tracking-[0.1em] text-muted">{col.label}</h3>
                    <Badge tone={col.key === "failed" && items.length ? "danger" : col.key === "blocked" && items.length ? "warn" : "neutral"}>
                      {items.length}
                    </Badge>
                  </header>
                  <div className="max-h-[70vh] space-y-2 overflow-y-auto p-2">
                    {shown.map((task) => {
                      const agent = agentById[task.assigned_agent_id];
                      return (
                        <TaskCard key={task.id} task={task}
                          agentName={agent?.name}
                          department={agent?.department}
                          execution={latestExecutionByTask[task.id]}
                          onOpen={(t) => setSelectedTask(t)} />
                      );
                    })}
                    {items.length > shown.length ? (
                      <div className="px-1 py-2 text-center text-[10px] text-faint">
                        {items.length - shown.length} more — narrow the filters to see them.
                      </div>
                    ) : null}
                    {!items.length ? <div className="px-1 py-3 text-[10.5px] text-faint">No tasks in this stage.</div> : null}
                  </div>
                </section>
              );
            })}
          </div>
        )
      ) : (
        <Card>
          <DataTable rows={rows} rowKey={(t: any) => t.id} onRow={setSelectedTask} pageSize={25}
            empty={<EmptyState icon={<Search size={15} />} title="No tasks match" />}
            columns={[
              { key: "task_key", label: "Key", render: (t: any) => <span className="font-mono text-[10px] text-faint">{t.task_key}</span> },
              { key: "title", label: "Title", render: (t: any) => (
                <div className="min-w-0">
                  <div className="text-[11.5px] font-medium">{t.title}</div>
                  {t.description ? <div className="mt-0.5 line-clamp-1 text-[10px] text-muted">{t.description}</div> : null}
                </div>
              ) },
              { key: "project_id", label: "Project", className: "hidden lg:table-cell", render: (t: any) =>
                projectsWithTasks.find((p) => p.id === t.project_id)?.name || t.project_id },
              { key: "phase", label: "Phase", className: "hidden md:table-cell", render: (t: any) => phaseLabel[t.phase] || t.phase || "—" },
              { key: "assigned_agent_id", label: "Agent", get: (t: any) => agentById[t.assigned_agent_id]?.name || "",
                render: (t: any) => agentById[t.assigned_agent_id]?.name || "—" },
              { key: "priority", label: "Priority", render: (t: any) => <StatusBadge status={t.priority} /> },
              { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status} /> },
              { key: "attempt_count", label: "Attempts", align: "right", className: "hidden lg:table-cell",
                render: (t: any) => <span className="font-mono">{t.attempt_count}/{t.max_attempts}</span> },
            ]} />
        </Card>
      )}

      <div className="flex flex-wrap gap-3 text-[10.5px] text-faint">
        <span>Task statuses are read from the backend.</span>
        <span>· Execution status is the latest recorded execution per task.</span>
        {executions.error ? <span className="text-amber">Execution history unavailable.</span> : null}
      </div>

      {selectedTask ? <TaskDrawer taskId={selectedTask.id} onClose={() => setSelectedTask(null)}
        onChanged={() => { tasks.refetch(); executions.refetch(); }} /> : null}
    </div>
  );
}
