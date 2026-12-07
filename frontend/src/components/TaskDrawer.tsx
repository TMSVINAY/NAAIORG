import { useEffect, useState } from "react";
import { Copy, Check } from "lucide-react";
import { toast } from "sonner";
import { getTask, getAgents } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { Badge, Button, Drawer, EmptyState, ErrorState, KV, LoadingState, StatusBadge } from "./ui";

export function TaskDrawer({ taskId, onClose }: { taskId: string; onClose: () => void }) {
  const task = useLive(["task", taskId], () => getTask(taskId).catch(() => null), 4000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const t: any = task.data;
  const agentList: any[] = agents.data || [];
  const agentById = Object.fromEntries(agentList.map((a) => [a.id, a]));
  const assignedAgent = t ? agentById[t.assigned_agent_id] : null;
  const executions: any[] = t?.executions || [];
  const latestExec = executions.length ? executions[executions.length - 1] : null;
  const [copied, setCopied] = useState(false);

  async function copySession(id: string) {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
      toast.success("Session ID copied");
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Could not copy");
    }
  }

  return (
    <Drawer title={t ? `${t.task_key} · ${t.title}` : "Task"} subtitle={t ? <StatusBadge status={t.status} /> : undefined} onClose={onClose} width="620px">
      {task.isLoading && !t ? <LoadingState rows={6} /> : null}
      {task.error && !t ? <ErrorState message={(task.error as Error).message} onRetry={() => task.refetch()} /> : null}
      {t ? (
        <div className="space-y-5">
          <KV columns={2} rows={[
            ["Task ID", <span className="font-mono text-[10.5px]">{t.id}</span>],
            ["Task key", t.task_key],
            ["Type", t.type],
            ["Status", <StatusBadge status={t.status} />],
            ["Priority", t.priority],
            ["Phase", t.phase || "—"],
            ["Project", t.project_id],
            ["Department", t.department_id || "—"],
            ["Assigned agent", assignedAgent?.name || t.assigned_agent_id || "—"],
            ["Agent role", assignedAgent?.designation || assignedAgent?.agent_key || "—"],
            ["Created", fmtTime(t.created_at)],
            ["Started", fmtTime(t.started_at)],
            ["Updated", fmtTime(t.updated_at)],
            ["Completed", fmtTime(t.completed_at)],
            ["Attempts", `${t.attempt_count}/${t.max_attempts}`],
          ]} />

          <div>
            <div className="eyebrow mb-1">Description</div>
            <p className="m-0 text-[11.5px] leading-relaxed text-muted">{t.description || "No description recorded."}</p>
          </div>
          <div>
            <div className="eyebrow mb-1">Definition of done</div>
            <p className="m-0 text-[11.5px] leading-relaxed text-muted">{t.definition_of_done || "Not specified."}</p>
          </div>
          <div>
            <div className="eyebrow mb-1">Dependencies</div>
            <p className="m-0 font-mono text-[11px] text-muted">
              {(t.dependencies || []).length ? (t.dependencies || []).map((d: any) => (typeof d === "string" ? d : d.task_key || d.id)).join(", ") : "none"}
            </p>
          </div>

          {/* Agent execution info */}
          <div className="border-t border-line pt-3">
            <div className="eyebrow mb-2">Agent execution</div>
            {latestExec ? (
              <KV columns={2} rows={[
                ["Execution ID", <span className="font-mono text-[10.5px]">{latestExec.id}</span>],
                ["Agent", assignedAgent?.name || latestExec.agent_id || "—"],
                ["Role", assignedAgent?.designation || "—"],
                ["Status", <StatusBadge status={latestExec.status} />],
                ["Current activity", latestExec.result_summary || latestExec.error || "—"],
                ["Stage", latestExec.status],
                ["Start time", fmtTime(latestExec.locked_at || latestExec.created_at)],
                ["Last heartbeat", fmtTime(latestExec.heartbeat_at)],
                ["OpenCode session ID", (
                  <span className="flex items-center gap-1.5">
                    <span className="font-mono text-[10.5px]">{latestExec.session_id || "unavailable"}</span>
                    {latestExec.session_id ? (
                      <button onClick={() => copySession(latestExec.session_id)} aria-label="Copy session ID" className="text-faint hover:text-ink">
                        {copied ? <Check size={12} /> : <Copy size={12} />}
                      </button>
                    ) : null}
                  </span>
                )],
                ["Workspace path", <span className="font-mono text-[10px]">{latestExec.workspace_path || t.workspace_path || "—"}</span>],
                ["Git repository", latestExec.repository_id || t.project_id || "—"],
                ["Current branch", latestExec.branch_name || "—"],
              ]} />
            ) : (
              <EmptyState title="No execution recorded" />
            )}
          </div>

          {/* Executions history */}
          <div>
            <div className="eyebrow mb-2">Execution history</div>
            {executions.length ? executions.map((e: any) => (
              <div key={e.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2 last:border-0">
                <StatusBadge status={e.status} />
                <span className="font-mono text-[10px] text-faint">attempt {e.attempt} · {fmtTime(e.created_at)}</span>
                {e.session_id ? <span className="font-mono text-[10px] text-muted">session {e.session_id}</span> : <Badge tone="neutral">no session</Badge>}
                <span className="w-full text-[11px] text-muted">{e.error || e.result_summary || ""}</span>
              </div>
            )) : <EmptyState title="No executions recorded" />}
          </div>

          {/* Error messages */}
          {t.blocked_reason ? (
            <div>
              <div className="eyebrow mb-1">Blocked reason</div>
              <p className="m-0 text-[11.5px] text-rose">{t.blocked_reason}</p>
            </div>
          ) : null}

          <div>
            <div className="eyebrow mb-2">Deliverables</div>
            {(t.deliverables || []).length ? (t.deliverables || []).map((del: any) => (
              <div key={del.id} className="flex items-center gap-2 border-b border-line py-2 text-[11px] last:border-0">
                <span className="flex-1">{del.title || del.kind}</span>
                <span className="font-mono text-[10px] text-faint">{(del.files_changed || []).length} files</span>
              </div>
            )) : <EmptyState title="No deliverables recorded" />}
          </div>
        </div>
      ) : null}
    </Drawer>
  );
}
