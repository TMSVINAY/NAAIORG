import { useState } from "react";
import { AlertTriangle, GitBranch, XCircle } from "lucide-react";
import { getProjectTasks, getProjects } from "../lib/api";
import { useLive } from "../lib/queries";
import {
  Badge, Card, CardHeader, EmptyState, ErrorState, KV, LoadingState, PageHeader, Select, StatusBadge,
} from "../components/ui";

const STAGES = [
  { key: "analysis", label: "Requirement analysis" },
  { key: "architecture", label: "Architecture & planning" },
  { key: "development", label: "Development" },
  { key: "qa", label: "Quality assurance" },
  { key: "security", label: "Security" },
  { key: "documentation", label: "Documentation" },
  { key: "deployment_prep", label: "Deployment prep" },
  { key: "release_review", label: "Release review" },
];

const LANES = ["backlog", "assigned", "in_progress", "blocked", "completed", "failed"];

function stageIndex(project: any) {
  if (project?.status === "completed") return STAGES.length;
  const index = STAGES.findIndex((s) => s.key === project?.status);
  return index < 0 ? 0 : index;
}

export default function Workflow() {
  const projects = useLive(["projects"], getProjects, 4000);
  const [projectId, setProjectId] = useState("");
  const list: any[] = projects.data || [];
  const project = list.find((p) => p.id === projectId) || list[0];
  const tasks = useLive(
    ["project-tasks", project?.id],
    () => (project ? getProjectTasks(project.id).catch(() => []) : Promise.resolve([])),
    3000,
    { enabled: !!project },
  );

  if (projects.isLoading && !projects.data) return <LoadingState rows={6} />;
  if (projects.error && !projects.data) return <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} />;
  if (!project) return <EmptyState icon={<GitBranch size={16} />} title="No projects" hint="Create a project to see its workflow." />;

  const all: any[] = tasks.data || [];
  const blocked = all.filter((t) => t.status === "blocked");
  const failed = all.filter((t) => t.status === "failed");
  const index = stageIndex(project);

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Delivery / pipeline" title="Workflow monitor"
        description="Phase-by-phase execution state, dependency blocks and the live task board."
        actions={
          <Select value={project.id} onChange={(e) => setProjectId(e.target.value)} className="max-w-[260px]">
            {list.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </Select>
        } />

      <Card>
        <CardHeader eyebrow={`Pipeline · ${project.progress_pct ?? 0}%`} title={project.name}
          action={<><StatusBadge status={project.effective_status || project.status} /><Badge>{all.length} tasks</Badge></>} />
        <div className="grid gap-px bg-line sm:grid-cols-2 xl:grid-cols-8">
          {STAGES.map((stage, i) => {
            const stageTasks = all.filter((t) => t.phase === stage.key);
            const done = stageTasks.filter((t) => t.status === "completed").length;
            const state = i < index ? "done" : i === index ? "current" : "upcoming";
            return (
              <div key={stage.key} className={`bg-surface p-3 ${state === "current" ? "relative" : ""}`}>
                {state === "current" ? <span className="absolute inset-x-0 top-0 h-[2px] bg-signal" /> : null}
                <div className="flex items-center justify-between gap-1">
                  <span className="font-mono text-[9px] text-faint">{String(i + 1).padStart(2, "0")}</span>
                  {state === "done" ? <span className="h-1.5 w-1.5 rounded-full bg-forest" />
                    : state === "current" ? <span className="h-1.5 w-1.5 rounded-full bg-signal" />
                      : <span className="h-1.5 w-1.5 rounded-full bg-line-strong" />}
                </div>
                <div className="mt-2 text-[10.5px] font-medium leading-snug">{stage.label}</div>
                <div className="mt-1 font-mono text-[9.5px] text-faint">{done}/{stageTasks.length} done</div>
              </div>
            );
          })}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader eyebrow={`Blocked · ${blocked.length}`} title="Dependency blocks" />
          <div className="max-h-[260px] overflow-auto p-4">
            {blocked.length ? blocked.map((task) => (
              <div key={task.id} className="border-b border-line py-2 last:border-0">
                <div className="flex items-center gap-2">
                  <AlertTriangle size={12} className="shrink-0 text-amber" />
                  <span className="truncate text-[11.5px]"><span className="font-mono text-[10px] text-faint">{task.task_key}</span> {task.title}</span>
                </div>
                <div className="mt-0.5 pl-5 text-[10px] text-faint">{task.blocked_reason || "waiting on dependencies"}</div>
              </div>
            )) : <div className="text-[11px] text-faint">None</div>}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow={`Failed · ${failed.length}`} title="Failed executions" />
          <div className="max-h-[260px] overflow-auto p-4">
            {failed.length ? failed.map((task) => (
              <div key={task.id} className="border-b border-line py-2 last:border-0">
                <div className="flex items-center gap-2">
                  <XCircle size={12} className="shrink-0 text-rose" />
                  <span className="truncate text-[11.5px]"><span className="font-mono text-[10px] text-faint">{task.task_key}</span> {task.title}</span>
                </div>
                <div className="mt-0.5 pl-5 text-[10px] text-faint">{task.blocked_reason || "see execution history"}</div>
              </div>
            )) : <div className="text-[11px] text-faint">None</div>}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow="Counts" title="Task distribution" />
          <div className="p-4">
            <KV columns={2} rows={[
              ["Total", all.length],
              ["Completed", all.filter((t) => t.status === "completed").length],
              ["In progress", all.filter((t) => t.status === "in_progress").length],
              ["Backlog", all.filter((t) => t.status === "backlog").length],
              ["Blocked", blocked.length],
              ["Failed", failed.length],
            ]} />
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader eyebrow="Board" title="Task board" subtitle="Live lanes straight from persisted task state." />
        <div className="flex gap-3 overflow-x-auto p-4">
          {LANES.map((lane) => {
            const items = all.filter((t) => t.status === lane);
            return (
              <div key={lane} className="w-[240px] shrink-0 border border-line bg-paper">
                <div className="flex items-center justify-between border-b border-line px-2.5 py-2">
                  <span className="font-mono text-[9.5px] uppercase tracking-[0.1em] text-muted">{lane.replace(/_/g, " ")}</span>
                  <span className="font-mono text-[9.5px] text-faint">{items.length}</span>
                </div>
                <div className="max-h-[340px] space-y-1.5 overflow-auto p-2">
                  {items.slice(0, 25).map((task) => (
                    <div key={task.id} className="border border-line bg-surface p-2">
                      <div className="font-mono text-[9px] text-faint">{task.task_key}</div>
                      <div className="mt-0.5 line-clamp-2 text-[10.5px] leading-snug">{task.title}</div>
                      <div className="mt-1 font-mono text-[9px] text-faint">{task.phase} · {task.type}</div>
                    </div>
                  ))}
                  {!items.length ? <div className="px-1 py-2 text-[10px] text-faint">empty</div> : null}
                </div>
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}
