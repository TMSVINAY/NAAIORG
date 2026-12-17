import * as React from "react";
import { Link } from "react-router-dom";
import {
  ArrowUpRight, CircleDot, FileText, Gavel, MoreHorizontal, Pause, Play, Trash2,
} from "lucide-react";
import { toast } from "sonner";
import {
  deleteProject, pauseProject, resumeProject,
} from "../lib/api";
import { fmtTime, timeAgo } from "../lib/utils";
import {
  Badge, Button, Card, ConfirmDialog, DropdownMenuRoot, EmptyState, ProgressBar, StatusBadge,
} from "./ui";
import {
  PROJECT_ACTION_LABELS, canDeleteProject, canPauseProject, canResumeProject, getProjectAvailableActions,
} from "../utils/projectActions.js";

export function ProjectActions({ project, onChanged, compact }: {
  project: any; onChanged?: () => void; compact?: boolean;
}) {
  const [confirm, setConfirm] = React.useState<null | "pause" | "resume" | "delete">(null);
  const [busy, setBusy] = React.useState(false);
  const actions = getProjectAvailableActions(project) as string[];

  async function run(action: "pause" | "resume" | "delete") {
    setBusy(true);
    try {
      if (action === "pause") await pauseProject(project.id);
      else if (action === "resume") await resumeProject(project.id);
      else await deleteProject(project.id, true);
      toast.success(action === "delete" ? "Project deleted" : `Project ${action}d`);
      setConfirm(null);
      onChanged?.();
    } catch (e: any) {
      toast.error(e.message || `Could not ${action} project`);
    } finally {
      setBusy(false);
    }
  }

  if (!actions.length) return null;

  const items = [
    ...(canPauseProject(project) ? [{ key: "pause", label: PROJECT_ACTION_LABELS.pause, icon: <Pause size={13} />, onClick: () => setConfirm("pause") }] : []),
    ...(canResumeProject(project) ? [{ key: "resume", label: PROJECT_ACTION_LABELS.resume, icon: <Play size={13} />, onClick: () => setConfirm("resume") }] : []),
    ...(canDeleteProject(project) ? [{ separator: true }, { key: "delete", label: PROJECT_ACTION_LABELS.delete, icon: <Trash2 size={13} />, danger: true, onClick: () => setConfirm("delete") }] : []),
  ];

  return (
    <>
      <div className="inline-flex items-center">
        {!compact && actions.includes("pause") && (
          <Button size="sm" onClick={() => setConfirm("pause")}><Pause size={12} />Pause</Button>
        )}
        {!compact && actions.includes("resume") && (
          <Button size="sm" variant="signal" onClick={() => setConfirm("resume")}><Play size={12} />Resume</Button>
        )}
        <DropdownMenuRoot ariaLabel="Project actions" trigger={
          <Button size="icon-sm" variant="ghost" aria-label="Project actions"><MoreHorizontal size={15} /></Button>
        } items={items} />
      </div>

      {confirm && confirm !== "delete" && (
        <ConfirmDialog title={`${confirm === "pause" ? "Pause" : "Resume"} project`}
          action={confirm === "pause" ? "pause execution for" : "resume execution for"}
          target={project.name}
          consequences={confirm === "pause"
            ? "Running agents finish their current step, then no new tasks are dispatched until the project resumes."
            : "The dispatcher picks the project up again at the next scheduling tick and restores its queue."}
          confirmLabel={confirm === "pause" ? "Pause project" : "Resume project"}
          danger={confirm === "pause"} busy={busy} onConfirm={() => run(confirm)} onClose={() => setConfirm(null)} />
      )}
      {confirm === "delete" && (
        <ConfirmDialog title="Delete project" action="permanently delete" target={project.name}
          consequences="The project record, its tasks, discussions and workspace files are removed. This cannot be undone."
          confirmLabel="Delete project" busy={busy} onConfirm={() => run("delete")} onClose={() => setConfirm(null)} />
      )}
    </>
  );
}

export function ProjectCard({ project, onChanged, verification }: {
  project: any; onChanged?: () => void;
  verification?: { label: string; tone: "ok" | "danger" | "warn" | "info" | "neutral" | "accent" } | null;
}) {
  const status = project.effective_status || project.status;
  const activeTasks = ["assigned", "in_progress", "under_review", "testing"]
    .reduce((sum, key) => sum + Number(project.tasks_by_status?.[key] || 0), 0);
  return (
    <Card className="group flex flex-col p-4 transition-colors hover:border-line-strong">
      <div className="flex items-start gap-2">
        <Link to={`/projects/${project.id}`} className="min-w-0 flex-1 no-underline">
          <h4 className="truncate text-[13.5px] font-semibold tracking-[-0.01em] group-hover:text-signal">{project.name}</h4>
          <div className="mt-0.5 truncate font-mono text-[10.5px] text-faint">{project.slug}</div>
        </Link>
        <ProjectActions project={project} onChanged={onChanged} compact />
      </div>

      {project.description ? <p className="mt-2.5 line-clamp-2 text-[11.5px] leading-relaxed text-muted">{project.description}</p> : null}

      {project.github_repo_url ? (
        <div className="mt-2 truncate font-mono text-[10px] text-sky">
          {project.github_repo_owner && project.github_repo_name
            ? `${project.github_repo_owner}/${project.github_repo_name}`
            : project.github_repo_url}
          <span className="text-faint"> · {project.github_working_branch || project.github_default_branch || "—"}</span>
        </div>
      ) : null}

      <div className="mt-3.5">
        <ProgressBar value={project.progress_pct} label={`${project.name} progress`} />
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[10.5px] text-faint">
        <span className="inline-flex items-center gap-1"><CircleDot size={10} />{project.current_stage || status}</span>
        <span className="font-mono">{project.tasks_completed || 0}/{project.tasks_total || 0} tasks</span>
        <span className="font-mono">{activeTasks} active</span>
        {project.tasks_failed ? <span className="font-mono text-rose">{project.tasks_failed} failed</span> : null}
        {project.open_questions ? <span className="text-amber">{project.open_questions} questions</span> : null}
        <span className="ml-auto">{timeAgo(project.updated_at)}</span>
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-line pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={status} />
          {verification ? <Badge tone={verification.tone} dot>{verification.label}</Badge> : null}
        </div>
        <Link to={`/projects/${project.id}`} className="inline-flex items-center gap-1 text-[10.5px] font-medium text-muted no-underline hover:text-ink">
          Open <ArrowUpRight size={11} />
        </Link>
      </div>
    </Card>
  );
}

export function AgentCard({ agent, onOpen }: { agent: any; onOpen?: (agent: any) => void }) {
  return (
    <button type="button" onClick={() => onOpen?.(agent)}
      className="group flex flex-col border border-line bg-surface p-4 text-left transition-colors hover:border-line-strong hover:bg-panel">
      <div className="flex items-start gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center border border-line bg-inset font-mono text-[10px] font-semibold text-muted">
          {(agent.name || "?").split(" ").map((p: string) => p[0]).slice(0, 2).join("").toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h4 className="truncate text-[12.5px] font-semibold group-hover:text-signal">{agent.name}</h4>
          <div className="truncate text-[10.5px] text-muted">{agent.designation || agent.agent_key}</div>
          <div className="mt-0.5 truncate font-mono text-[10px] text-faint">{agent.department || "Executive"}</div>
        </div>
        <StatusBadge status={agent.status} />
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {agent.authority_level ? <Badge tone="accent">{agent.authority_level}</Badge> : null}
        {agent.model_tier ? <Badge>{agent.model_tier}</Badge> : null}
        {agent.completed_task_count ? <Badge tone="ok">{agent.completed_task_count} done</Badge> : null}
      </div>

      <div className="mt-3 flex items-center justify-between border-t border-line pt-2.5 text-[10.5px] text-faint">
        <span className="truncate font-mono">{agent.current_task_key || agent.last_action || "no active task"}</span>
        <span className="shrink-0">{agent.last_activity_at ? timeAgo(agent.last_activity_at) : "—"}</span>
      </div>
    </button>
  );
}

export function DecisionCard({ decision, showActions, onResolve }: {
  decision: any; showActions?: boolean; onResolve?: (id: string, choice: string) => void;
}) {
  return (
    <article className="border-b border-line py-3 last:border-0">
      <div className="flex items-start gap-2">
        <Gavel size={13} className="mt-0.5 shrink-0 text-faint" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <strong className="text-[12px] font-semibold leading-snug">{decision.title || decision.question}</strong>
            <StatusBadge status={decision.status} />
          </div>
          {decision.selected_decision ? <p className="mt-1 text-[11.5px] leading-relaxed text-muted">{decision.selected_decision}</p> : null}
          <div className="mt-1 flex flex-wrap items-center gap-2 font-mono text-[10px] text-faint">
            {decision.kind ? <span>{decision.kind}</span> : null}
            {decision.decided_by ? <span>· {decision.decided_by}</span> : null}
            {decision.created_at ? <span>· {fmtTime(decision.created_at)}</span> : null}
          </div>
          {showActions && decision.options?.length ? (
            <div className="mt-2 flex flex-wrap gap-1.5">
              {decision.options.map((option: any) => (
                <Button key={option.key || option.label} size="sm" variant="outline"
                  onClick={() => onResolve?.(decision.id, option.key || option.label)}>
                  {option.label || option.key}
                </Button>
              ))}
            </div>
          ) : null}
        </div>
      </div>
    </article>
  );
}

export function TaskRow({ task, agentName, onOpen }: { task: any; agentName?: string; onOpen?: () => void }) {
  return (
    <button type="button" onClick={onOpen}
      className="flex w-full items-center gap-3 border-b border-line px-1 py-2 text-left last:border-0 hover:bg-inset/60">
      <span className="shrink-0 font-mono text-[10px] text-faint">{task.task_key}</span>
      <span className="min-w-0 flex-1 truncate text-[11.5px]">{task.title}</span>
      {agentName ? <span className="hidden shrink-0 text-[10.5px] text-muted sm:block">{agentName}</span> : null}
      <StatusBadge status={task.status} className="shrink-0" />
    </button>
  );
}

export function FileList({ items = [], onPreview }: { items: any[]; onPreview: (path: string) => void }) {
  if (!items.length) return <EmptyState icon={<FileText size={15} />} title="No files produced" />;
  return (
    <div className="divide-y divide-line">
      {items.map((file, i) => (
        <button key={file.id ?? file.path ?? i} onClick={() => onPreview(file.path)}
          className="flex w-full items-center gap-2.5 py-2 text-left text-[11.5px] hover:text-signal">
          <FileText size={13} className="shrink-0 text-faint" />
          <span className="min-w-0 flex-1 truncate">{file.title || String(file.path || "").split("/").pop()}</span>
          <span className="shrink-0 font-mono text-[10px] text-faint">{file.created_at ? fmtTime(file.created_at) : ""}</span>
        </button>
      ))}
    </div>
  );
}

export function QuickAction({ icon, label, hint, onClick }: {
  icon: React.ReactNode; label: string; hint?: string; onClick: () => void;
}) {
  return (
    <button type="button" onClick={onClick}
      className="flex items-center gap-3 border border-line bg-surface px-3.5 py-3 text-left transition-colors hover:border-ink hover:bg-panel">
      <span className="grid h-8 w-8 shrink-0 place-items-center border border-line bg-inset text-muted">{icon}</span>
      <span className="min-w-0">
        <span className="block truncate text-[11.5px] font-medium">{label}</span>
        {hint ? <span className="block truncate text-[10px] text-faint">{hint}</span> : null}
      </span>
    </button>
  );
}
