import { useMemo, useState } from "react";
import { Check, Copy, RotateCcw } from "lucide-react";
import { toast } from "sonner";
import { getTask, getAgents, getExecution, getExecutions, getRequirements, patchTask } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { Badge, Button, Drawer, EmptyState, ErrorState, KV, LoadingState, Modal, StatusBadge } from "./ui";

export function TaskDrawer({ taskId, onClose, onChanged }: {
  taskId: string; onClose: () => void; onChanged?: () => void;
}) {
  const task = useLive(["task", taskId], () => getTask(taskId).catch(() => null), 4000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const t: any = task.data;
  const agentList: any[] = agents.data || [];
  const agentById = Object.fromEntries(agentList.map((a) => [a.id, a]));
  const assignedAgent = t ? agentById[t.assigned_agent_id] : null;
  const executions: any[] = t?.executions || [];
  const [copied, setCopied] = useState(false);

  const requirementData = useLive(
    ["task-requirements", t?.project_id],
    () => (t?.project_id ? getRequirements(t.project_id).catch(() => ({ requirements: [] })) : Promise.resolve({ requirements: [] })),
    15000,
    { enabled: !!t?.project_id },
  );
  const linkedRequirements = useMemo(() => {
    const rows: any[] = requirementData.data?.requirements || [];
    return rows.filter((req: any) => (req.coverage || []).some((c: any) =>
      c.task_id === t?.id || (c.task_key && c.task_key === t?.task_key)));
  }, [requirementData.data, t?.id, t?.task_key]);

  const executionRows = useLive(
    ["task-executions", taskId],
    () => getExecutions({ task_id: taskId, limit: 20 }).catch(() => []),
    5000,
    { enabled: !!taskId },
  );
  const execList: any[] = Array.isArray(executionRows.data) && executionRows.data.length
    ? executionRows.data
    : [...executions].reverse();
  const latestExec: any = execList[0] || null;
  const latestExecId = latestExec?.id;
  const executionDetail = useLive(
    ["execution-detail", latestExecId],
    () => (latestExecId ? getExecution(latestExecId).catch(() => null) : Promise.resolve(null)),
    5000,
    { enabled: !!latestExecId },
  );
  const detail: any = executionDetail.data || latestExec || {};
  const sessionId = detail.session_id || latestExec?.session_id || null;
  const transitions: any[] = detail.transitions || [];
  const checkpoints: any[] = detail.checkpoints || [];
  const modifiedFiles: string[] = Array.isArray(detail.modified_files)
    ? detail.modified_files
    : Array.isArray(latestExec?.modified_files) ? latestExec.modified_files : [];
  const deliverables: any[] = t?.deliverables || [];
  const deliverableFiles = [...new Set(deliverables.flatMap((del: any) => del.files_changed || []))] as string[];
  const relatedFiles = [...new Set([...modifiedFiles, ...deliverableFiles])];
  const state = detail.state || detail.status || latestExec?.state || latestExec?.status;
  const failureText = detail.error || latestExec?.error || t?.blocked_reason || t?.failure_reason || null;
  const canRetry = t && ["failed", "blocked", "cancelled"].includes(t.status);

  const [retryOpen, setRetryOpen] = useState(false);
  const [retryBusy, setRetryBusy] = useState(false);

  async function retry() {
    if (!t) return;
    setRetryBusy(true);
    try {
      await patchTask(t.id, { status: "backlog" });
      toast.success(`${t.task_key} queued for retry`);
      setRetryOpen(false);
      task.refetch();
      executionRows.refetch();
      onChanged?.();
    } catch (error: any) {
      toast.error(error.message || "Could not retry task");
    } finally {
      setRetryBusy(false);
    }
  }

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
    <>
      <Drawer title={t ? `${t.task_key} · ${t.title}` : "Task"} subtitle={t ? <StatusBadge status={t.status} /> : undefined} onClose={onClose} width="640px">
        {task.isLoading && !t ? <LoadingState rows={6} /> : null}
        {task.error && !t ? <ErrorState message={(task.error as Error).message} onRetry={() => task.refetch()} /> : null}
        {t ? (
          <div className="space-y-5">
            {canRetry ? (
              <div className="flex flex-wrap items-center gap-2 border border-rose/40 bg-rose-soft px-3 py-2">
                <span className="min-w-0 flex-1 text-[11px] text-rose">
                  {failureText || `This task is ${t.status}. Retry queues a fresh attempt cycle.`}
                </span>
                <Button size="sm" variant="outline" onClick={() => setRetryOpen(true)}><RotateCcw size={12} />Retry failed task</Button>
              </div>
            ) : null}

            <KV columns={2} rows={[
              ["Task ID", <span className="font-mono text-[10.5px]">{t.id}</span>],
              ["Task key", <span className="font-mono text-[10.5px]">{t.task_key}</span>],
              ["Type", t.type || "—"],
              ["Status", <StatusBadge status={t.status} />],
              ["Priority", <StatusBadge status={t.priority || "medium"} />],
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
              <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-muted">{t.description || "No description recorded."}</p>
            </div>
            <div>
              <div className="eyebrow mb-1">Acceptance criteria / definition of done</div>
              <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-muted">{t.definition_of_done || "Not specified."}</p>
            </div>
            <div>
              <div className="eyebrow mb-1">Dependencies</div>
              {(t.dependencies || []).length ? (
                <div className="flex flex-wrap gap-1.5">
                  {(t.dependencies || []).map((dep: any) => typeof dep === "string"
                    ? <Badge key={dep}>{dep}</Badge>
                    : (
                      <Badge key={dep.id || dep.task_key} tone={dep.status === "completed" ? "ok" : "neutral"}>
                        {dep.task_key || dep.id} · {dep.status || "unknown"}
                      </Badge>
                    ))}
                </div>
              ) : <span className="text-[11px] text-faint">none</span>}
            </div>

            <div>
              <div className="eyebrow mb-1">Related requirements</div>
              {linkedRequirements.length ? (
                <div className="divide-y divide-line border border-line">
                  {linkedRequirements.map((req: any) => (
                    <div key={req.id} className="flex items-center gap-2 px-2.5 py-2">
                      <span className="font-mono text-[10px] text-faint">{req.req_key}</span>
                      <span className="min-w-0 flex-1 truncate text-[11px]">{req.title}</span>
                      <Badge tone="neutral">{req.priority || req.category || "requirement"}</Badge>
                    </div>
                  ))}
                </div>
              ) : <span className="text-[11px] text-faint">No requirement coverage link recorded for this task.</span>}
            </div>

            {/* Agent execution info */}
            <div className="border-t border-line pt-3">
              <div className="eyebrow mb-2">Agent execution</div>
              {latestExec ? (
                <KV columns={2} rows={[
                  ["Execution ID", <span className="font-mono text-[10.5px]">{latestExec.id}</span>],
                  ["Agent", assignedAgent?.name || detail.agent_name || detail.agent_id || "—"],
                  ["Role", assignedAgent?.designation || "—"],
                  ["Execution status", <StatusBadge status={state} />],
                  ["Model / provider", detail.model_used || "—"],
                  ["Attempt", `${detail.attempt ?? latestExec.attempt ?? "—"}${t.max_attempts ? ` / ${t.max_attempts}` : ""}`],
                  ["Start time", fmtTime(detail.started_at || detail.locked_at || latestExec.locked_at || latestExec.created_at)],
                  ["Finished", fmtTime(detail.finished_at || latestExec.finished_at)],
                  ["Duration", detail.duration_ms ? `${Math.round(detail.duration_ms / 1000)}s` : "—"],
                  ["Last heartbeat", fmtTime(detail.heartbeat_at || latestExec.heartbeat_at)],
                  ["Checkpoint status", detail.checkpoint_state || detail.checkpoint_id ? (
                    <span className="font-mono text-[10px]">{detail.checkpoint_state || detail.checkpoint_id}</span>
                  ) : "—"],
                  ["OpenCode session ID", (
                    <span className="flex items-center gap-1.5">
                      <span className="font-mono text-[10.5px]">{sessionId || "unavailable"}</span>
                      {sessionId ? (
                        <button onClick={() => copySession(sessionId)} aria-label="Copy session ID" className="text-faint hover:text-ink">
                          {copied ? <Check size={12} /> : <Copy size={12} />}
                        </button>
                      ) : null}
                    </span>
                  )],
                  ["Result summary", detail.result_summary || latestExec.result_summary || "—"],
                ]} />
              ) : (
                <EmptyState title="No execution recorded" />
              )}
            </div>

            <div>
              <div className="eyebrow mb-1">Failure details</div>
              {failureText
                ? <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-rose">{failureText}</p>
                : <span className="text-[11px] text-faint">No failure recorded for this task.</span>}
            </div>

            <div>
              <div className="eyebrow mb-2">Repository changes and related files</div>
              {relatedFiles.length ? (
                <div className="space-y-2">
                  {modifiedFiles.length ? (
                    <div>
                      <div className="mb-1 text-[10.5px] text-faint">Modified by latest execution ({modifiedFiles.length})</div>
                      <div className="flex flex-wrap gap-1.5">
                        {modifiedFiles.slice(0, 40).map((file) => (
                          <span key={file} className="border border-line bg-paper px-1.5 py-0.5 font-mono text-[10px]">{file}</span>
                        ))}
                      </div>
                    </div>
                  ) : null}
                  {deliverableFiles.length ? (
                    <div>
                      <div className="mb-1 text-[10.5px] text-faint">Deliverable files ({deliverableFiles.length})</div>
                      <div className="flex flex-wrap gap-1.5">
                        {deliverableFiles.slice(0, 40).map((file) => (
                          <span key={file} className="border border-line bg-paper px-1.5 py-0.5 font-mono text-[10px]">{file}</span>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : <span className="text-[11px] text-faint">No repository file changes recorded.</span>}
            </div>

            <div>
              <div className="eyebrow mb-2">Execution timeline</div>
              {transitions.length ? (
                <ol className="m-0 list-none space-y-0 p-0">
                  {transitions.map((transition: any, index: number) => (
                    <li key={`${transition.created_at}-${index}`} className="relative flex gap-3 pb-3 last:pb-0">
                      {index < transitions.length - 1 ? <span className="absolute bottom-0 left-[3px] top-3 w-px bg-line" /> : null}
                      <span className="relative z-[1] mt-1.5 h-[7px] w-[7px] shrink-0 rounded-full bg-sky" />
                      <div className="min-w-0 flex-1">
                        <div className="text-[11px]">
                          <span className="font-mono">{transition.from_state || "—"}</span> → <span className="font-mono">{transition.to_state || "—"}</span>
                          {transition.reason_code ? <span className="ml-1.5 text-muted">{transition.reason_code}</span> : null}
                        </div>
                        <div className="font-mono text-[9.5px] text-faint">
                          {transition.actor || "system"} · {fmtTime(transition.created_at)}
                          {transition.detail ? ` · ${transition.detail}` : ""}
                        </div>
                      </div>
                    </li>
                  ))}
                </ol>
              ) : <span className="text-[11px] text-faint">No state transitions recorded for the latest execution.</span>}
            </div>

            <div>
              <div className="eyebrow mb-2">Checkpoint history</div>
              {checkpoints.length ? (
                <div className="divide-y divide-line border border-line">
                  {checkpoints.map((cp: any) => (
                    <div key={cp.id || cp.seq} className="flex flex-wrap items-center gap-2 px-2.5 py-2 text-[11px]">
                      <span className="font-mono text-[10px] text-faint">#{cp.seq}</span>
                      <Badge tone={cp.invalidated_at ? "warn" : "neutral"}>{cp.kind || "checkpoint"}</Badge>
                      <span className="font-mono text-[10px] text-muted">{String(cp.manifest_sha256 || "").slice(0, 12) || "—"}</span>
                      <span className="text-[10px] text-faint">{cp.file_count ?? 0} files · {cp.total_bytes ?? 0} bytes</span>
                      <span className="ml-auto font-mono text-[9.5px] text-faint">
                        {fmtTime(cp.created_at)}{cp.invalidated_at ? ` · invalidated ${fmtTime(cp.invalidated_at)}` : ""}
                      </span>
                    </div>
                  ))}
                </div>
              ) : <span className="text-[11px] text-faint">No checkpoints recorded.</span>}
            </div>

            <div>
              <div className="eyebrow mb-2">Execution history</div>
              {execList.length ? execList.map((e: any) => (
                <div key={e.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2 last:border-0">
                  <StatusBadge status={e.state || e.status} />
                  <span className="font-mono text-[10px] text-faint">attempt {e.attempt} · {fmtTime(e.created_at)}</span>
                  {e.session_id ? <span className="font-mono text-[10px] text-muted">session {e.session_id}</span> : <Badge tone="neutral">no session</Badge>}
                  <span className="w-full text-[11px] text-muted">{e.error || e.result_summary || ""}</span>
                </div>
              )) : <EmptyState title="No executions recorded" />}
            </div>

            <div>
              <div className="eyebrow mb-2">Deliverables, test and review evidence</div>
              {deliverables.length ? deliverables.map((del: any) => (
                <div key={del.id || del.deliverable_id} className="border-b border-line py-2.5 last:border-0">
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <Badge tone="neutral">{del.kind || "deliverable"}</Badge>
                    <span className="min-w-0 flex-1 font-medium">{del.title || del.path || del.kind}</span>
                    <span className="font-mono text-[10px] text-faint">{(del.files_changed || []).length} files</span>
                  </div>
                  {del.summary ? <p className="m-0 mt-1 whitespace-pre-wrap text-[11px] leading-relaxed text-muted">{del.summary}</p> : null}
                  {del.test_results ? (
                    <pre className="doc-view mt-2 max-h-[180px]">{typeof del.test_results === "string" ? del.test_results : JSON.stringify(del.test_results, null, 2)}</pre>
                  ) : null}
                  {(del.files_changed || []).length ? (
                    <div className="mt-1.5 flex flex-wrap gap-1">
                      {(del.files_changed || []).slice(0, 20).map((file: string) => (
                        <span key={file} className="border border-line bg-paper px-1.5 py-0.5 font-mono text-[9.5px]">{file}</span>
                      ))}
                    </div>
                  ) : null}
                </div>
              )) : <EmptyState title="No deliverables recorded" />}
              <p className="m-0 mt-2 text-[10px] text-faint">
                Independent review evidence is shown when a deliverable records review results; otherwise it is absent.
              </p>
            </div>
          </div>
        ) : null}
      </Drawer>

      {retryOpen && t ? (
        <Modal title={`Retry ${t.task_key}?`} onClose={() => setRetryOpen(false)}>
          <p className="m-0 text-[12px] leading-relaxed text-muted">
            This resets the task to backlog with a fresh attempt cycle. The backend will assign and execute it again.
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <Button size="sm" variant="outline" onClick={() => setRetryOpen(false)} disabled={retryBusy}>Cancel</Button>
            <Button size="sm" variant="signal" loading={retryBusy} onClick={retry}><RotateCcw size={12} />Retry task</Button>
          </div>
        </Modal>
      ) : null}
    </>
  );
}
