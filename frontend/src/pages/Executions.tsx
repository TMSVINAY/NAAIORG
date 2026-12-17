import { useMemo, useState } from "react";
import {
  Activity, AlertTriangle, CheckCircle2, Clock, RefreshCw, RotateCcw, Terminal,
} from "lucide-react";
import { toast } from "sonner";
import { getActivity, getAgents, getExecution, getExecutions, getProjects, patchTask } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtDuration, fmtTime, statusLabel, timeAgo } from "../lib/utils";
import {
  ActivityTimeline, Badge, Button, Card, CardHeader, ConfirmDialog, DataTable, Drawer,
  EmptyState, ErrorState, FilterDropdown, KV, LoadingState, PageHeader, SearchBar, StatusBadge,
} from "../components/ui";
import { CopyButton, FilterPanel } from "../components/enterprise";

export default function Executions() {
  const [projectId, setProjectId] = useState("");
  const [agentId, setAgentId] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const params: Record<string, unknown> = { limit: 300 };
  if (projectId) params.project_id = projectId;
  if (agentId) params.agent_id = agentId;
  if (status) params.status = status;

  const executions = useLive(["executions", params], () => getExecutions(params), 6000);
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 15000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);

  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return ((executions.data || []) as any[]).filter((row) => {
      if (!needle) return true;
      return `${row.id} ${row.session_id || ""} ${row.agent_name || ""} ${row.agent_role || ""} ${row.task_key || ""} ${row.task_title || ""} ${row.project_name || ""}`
        .toLowerCase()
        .includes(needle);
    });
  }, [executions.data, search]);

  const statuses = useMemo(() => {
    const set = new Set<string>();
    for (const row of (executions.data || []) as any[]) {
      if (row.status) set.add(row.status);
      if (row.state) set.add(row.state);
    }
    return [...set].sort();
  }, [executions.data]);

  if (executions.isLoading && !executions.data) return <LoadingState rows={8} />;

  const running = ((executions.data || []) as any[]).filter((r) => ["running", "dispatching", "waiting"].includes(r.state || r.status)).length;
  const failed = ((executions.data || []) as any[]).filter((r) => ["failed", "error", "cancelled"].includes(r.status || r.state)).length;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Engineering / agent activity"
        title="Agent Executions"
        description="Every recorded agent execution with its session, timeline, checkpoint, repository changes and failure information."
        actions={<Button size="sm" onClick={() => executions.refetch()}><RefreshCw size={12} />Refresh</Button>} />

      {executions.error ? <ErrorState message={(executions.error as Error).message} onRetry={() => executions.refetch()} /> : null}

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-4">
          <div className="eyebrow">Executions loaded</div>
          <div className="mt-2 font-mono text-[24px] leading-none">{rows.length}</div>
          <div className="mt-1.5 text-[10.5px] text-faint">latest {executions.data?.length ?? 0} records</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Active</div>
          <div className="mt-2 font-mono text-[24px] leading-none text-sky">{running}</div>
          <div className="mt-1.5 text-[10.5px] text-faint">dispatching, running or waiting</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Failed</div>
          <div className="mt-2 font-mono text-[24px] leading-none text-rose">{failed}</div>
          <div className="mt-1.5 text-[10.5px] text-faint">failed, error or cancelled</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Agents with executions</div>
          <div className="mt-2 font-mono text-[24px] leading-none">
            {new Set(((executions.data || []) as any[]).map((r) => r.agent_id).filter(Boolean)).size}
          </div>
          <div className="mt-1.5 text-[10.5px] text-faint">distinct agent IDs</div>
        </Card>
      </div>

      <FilterPanel summary={`${rows.length} shown`}>
        <SearchBar value={search} onChange={setSearch} placeholder="Search executions…" className="w-[220px]" />
        <FilterDropdown label="Project" value={projectId} onChange={setProjectId}
          options={((projects.data || []) as any[]).map((p) => ({ value: p.id, label: p.name }))} />
        <FilterDropdown label="Agent" value={agentId} onChange={setAgentId}
          options={((agents.data || []) as any[]).map((a: any) => ({ value: a.id, label: a.name }))} />
        <FilterDropdown label="Status" value={status} onChange={setStatus}
          options={statuses.map((s) => ({ value: s, label: s.replace(/_/g, " ") }))} />
        <Button size="sm" variant="ghost" onClick={() => { setProjectId(""); setAgentId(""); setStatus(""); setSearch(""); }}
          disabled={!projectId && !agentId && !status && !search}>Clear filters</Button>
      </FilterPanel>

      <Card>
        <DataTable rows={rows} rowKey={(row: any) => row.id} onRow={(row: any) => setSelectedId(row.id)}
          pageSize={20} initialSort={{ key: "created_at", dir: "desc" }}
          empty={<EmptyState icon={<Activity size={15} />} title="No executions recorded"
            hint="Executions appear when the orchestrator dispatches tasks to agents." />}
          columns={[
            { key: "agent_name", label: "Agent", render: (row: any) => (
              <div className="min-w-0">
                <div className="text-[11.5px] font-semibold">{row.agent_name || "Unknown agent"}</div>
                <div className="text-[10px] text-muted">{row.agent_role || row.agent_key || "—"}{row.department ? ` · ${row.department}` : ""}</div>
              </div>
            ) },
            { key: "task_key", label: "Task", render: (row: any) => (
              <div className="min-w-0">
                <div className="text-[11px]"><span className="font-mono text-[10px] text-faint">{row.task_key || "—"}</span> {row.task_title || ""}</div>
                <div className="text-[10px] text-faint">{row.project_name || "—"}</div>
              </div>
            ) },
            { key: "status", label: "Status", render: (row: any) => (
              <div className="flex flex-col gap-1">
                <StatusBadge status={row.state || row.status} />
                {row.task_status ? <span className="font-mono text-[9.5px] text-faint">task: {row.task_status}</span> : null}
              </div>
            ) },
            { key: "session_id", label: "Session", className: "hidden lg:table-cell", render: (row: any) => row.session_id ? (
              <span className="flex items-center gap-1.5 font-mono text-[10px] text-muted">
                {String(row.session_id).slice(0, 18)}
                <CopyButton value={row.session_id} label="Session ID" />
              </span>
            ) : <span className="text-[10px] text-faint">unavailable</span> },
            { key: "locked_at", label: "Started", get: (row: any) => row.locked_at || row.created_at,
              render: (row: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{fmtTime(row.locked_at || row.created_at)}</span> },
            { key: "duration_ms", label: "Duration", align: "right", render: (row: any) => (
              <span className="font-mono text-[10.5px]">{row.duration_ms ? fmtDuration(row.duration_ms) : (row.finished_at ? "—" : "running")}</span>
            ) },
            { key: "checkpoint_state", label: "Checkpoint", className: "hidden xl:table-cell", render: (row: any) => (
              <StatusBadge status={row.checkpoint_state || (row.checkpoints?.length ? "complete" : "none")} />
            ) },
            { key: "error", label: "Failure", className: "hidden xl:table-cell", get: (row: any) => row.error || "",
              render: (row: any) => row.error ? <span className="line-clamp-2 text-[10.5px] text-rose">{row.error}</span> : <span className="text-[10px] text-faint">—</span> },
          ]} />
      </Card>

      {selectedId ? (
        <ExecutionDrawer executionId={selectedId} onClose={() => setSelectedId(null)}
          onChanged={() => { executions.refetch(); }} />
      ) : null}
    </div>
  );
}

function ExecutionDrawer({ executionId, onClose, onChanged }: {
  executionId: string; onClose: () => void; onChanged?: () => void;
}) {
  const execution = useLive(["execution", executionId], () => getExecution(executionId), 4000);
  const [retryOpen, setRetryOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const exec: any = execution.data;
  const activity = useLive(
    ["execution-activity", exec?.project_id, exec?.agent_id, exec?.session_id],
    () => getActivity({ project_id: exec.project_id, limit: 200 }).catch(() => []),
    8000,
    { enabled: !!exec?.project_id },
  );

  const relatedActivity = useMemo(() => {
    const rows = (activity.data || []) as any[];
    if (!exec) return [];
    return rows.filter((event) =>
      (exec.session_id && event.session_id === exec.session_id) ||
      (exec.task_id && event.task_id === exec.task_id) ||
      (exec.id && event.payload?.execution_id === exec.id),
    ).slice(0, 30);
  }, [activity.data, exec]);

  async function retry() {
    if (!exec?.task_id) return;
    setBusy(true);
    try {
      await patchTask(exec.task_id, { status: "backlog" });
      toast.success("Task queued for retry");
      setRetryOpen(false);
      execution.refetch();
      onChanged?.();
    } catch (error: any) {
      toast.error(error.message || "Could not retry task");
    } finally {
      setBusy(false);
    }
  }

  const status = exec ? (exec.state || exec.status) : "";
  const canRetry = exec && ["failed", "error", "cancelled"].includes(exec.status || exec.state) &&
    ["failed", "blocked"].includes(exec.task_status);
  const modifiedFiles: any[] = Array.isArray(exec?.modified_files) ? exec.modified_files : [];
  const checkpoints: any[] = exec?.checkpoints || [];
  const transitions: any[] = exec?.transitions || [];

  return (
    <Drawer title={exec ? `${exec.task_key || "Execution"} · ${exec.agent_name || "Agent"}` : "Execution"}
      subtitle={exec ? <span className="flex flex-wrap items-center gap-2"><StatusBadge status={status} /><span className="font-mono text-[10px]">{exec.id}</span></span> : undefined}
      onClose={onClose} width="660px">
      {execution.isLoading && !exec ? <LoadingState rows={8} /> : null}
      {execution.error && !exec ? <ErrorState message={(execution.error as Error).message} onRetry={() => execution.refetch()} /> : null}
      {exec ? (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={status} />
            {exec.task_status ? <Badge tone="neutral">task {exec.task_status}</Badge> : null}
            <Badge tone="neutral">attempt {exec.attempt} / {exec.task_max_attempts ?? "—"}</Badge>
            {canRetry ? (
              <Button size="sm" variant="outline" onClick={() => setRetryOpen(true)}>
                <RotateCcw size={12} />Retry failed task
              </Button>
            ) : null}
          </div>

          <KV columns={2} rows={[
            ["Agent", exec.agent_name || "—"],
            ["Agent role", exec.agent_role || exec.agent_key || "—"],
            ["Department", exec.department || "—"],
            ["Project", exec.project_name || "—"],
            ["Current task", `${exec.task_key || "—"} · ${exec.task_title || ""}`],
            ["Task phase", exec.task_phase || "—"],
            ["Session ID", exec.session_id ? (
              <span className="flex flex-wrap items-center gap-1.5 font-mono text-[10.5px]">
                {exec.session_id}
                <CopyButton value={exec.session_id} label="Session ID" showLabel />
              </span>
            ) : <span className="text-[11px] text-faint">unavailable</span>],
            ["Execution status", <StatusBadge status={status} />],
            ["Start time", fmtTime(exec.locked_at || exec.created_at)],
            ["Finished", fmtTime(exec.finished_at)],
            ["Duration", exec.duration_ms ? fmtDuration(exec.duration_ms) : (exec.finished_at ? "—" : "in progress")],
            ["Model / provider", <span className="font-mono text-[10.5px]">{exec.model_used || "—"}</span>],
            ["Retry count", Math.max(0, Number(exec.attempt || 1) - 1)],
            ["Checkpoint status", <StatusBadge status={exec.checkpoint_state || (checkpoints.length ? "complete" : "none")} />],
            ["Last activity", fmtTime(exec.heartbeat_at)],
            ["Last heartbeat", exec.heartbeat_at ? timeAgo(exec.heartbeat_at) : "—"],
            ["Workspace", <span className="break-all font-mono text-[10px]">{exec.workspace_path || "—"}</span>],
            ["Branch", exec.branch_name || "—"],
          ]} />

          {exec.error ? (
            <div className="flex items-start gap-2 border border-rose/40 bg-rose-soft px-3 py-2 text-[11.5px] text-rose">
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <div>
                <strong className="block text-[10.5px] uppercase tracking-[0.06em]">Failure reason</strong>
                <span className="break-words text-ink">{exec.error}</span>
              </div>
            </div>
          ) : null}

          <section>
            <div className="eyebrow mb-2">Agent output</div>
            <pre className="doc-view max-h-[200px]">{exec.result_summary || "No result summary recorded."}</pre>
          </section>

          <section>
            <div className="eyebrow mb-2">Execution timeline</div>
            {transitions.length ? (
              <ol className="m-0 list-none space-y-0 p-0">
                {transitions.map((transition) => (
                  <li key={transition.id} className="flex items-start gap-2 border-b border-line py-2 last:border-0">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-sky" />
                    <div className="min-w-0 flex-1">
                      <div className="text-[11.5px]">
                        <span className="font-mono">{transition.from_state || "start"}</span>
                        {" → "}
                        <span className="font-mono font-semibold">{transition.to_state}</span>
                        {transition.reason_code ? <span className="text-muted"> · {transition.reason_code}</span> : null}
                      </div>
                      <div className="mt-0.5 font-mono text-[9.5px] text-faint">
                        {fmtTime(transition.created_at)} · {transition.actor || "orchestrator"}
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            ) : <div className="text-[11px] text-faint">No state transitions recorded for this execution.</div>}
          </section>

          <section>
            <div className="eyebrow mb-2">Tool and activity trail</div>
            <ActivityTimeline items={relatedActivity} emptyLabel="No activity events recorded for this execution" />
          </section>

          <section>
            <div className="eyebrow mb-2">Repository changes ({modifiedFiles.length})</div>
            {modifiedFiles.length ? (
              <div className="max-h-[140px] divide-y divide-line overflow-auto border border-line">
                {modifiedFiles.map((file: any, i: number) => {
                  const path = typeof file === "string" ? file : (file.path || file.file || JSON.stringify(file));
                  const statusText = typeof file === "object" ? (file.status || "") : "";
                  return (
                    <div key={`${path}-${i}`} className="flex items-center gap-2 px-2.5 py-1.5 font-mono text-[10px]">
                      <span className="min-w-0 flex-1 break-all">{path}</span>
                      {statusText ? <Badge tone="neutral">{statusText}</Badge> : null}
                    </div>
                  );
                })}
              </div>
            ) : <div className="text-[11px] text-faint">No file changes recorded for this execution.</div>}
          </section>

          <section>
            <div className="eyebrow mb-2">Checkpoint history ({checkpoints.length})</div>
            {checkpoints.length ? (
              <div className="divide-y divide-line border border-line">
                {checkpoints.map((checkpoint) => (
                  <div key={checkpoint.id} className="flex flex-wrap items-center gap-2 px-2.5 py-1.5 text-[10.5px]">
                    <span className="font-mono text-faint">#{checkpoint.seq}</span>
                    <Badge tone="neutral">{checkpoint.kind}</Badge>
                    <span className="text-muted">{checkpoint.file_count} file(s) · {(checkpoint.total_bytes / 1024).toFixed(1)} KB</span>
                    <span className="ml-auto"><StatusBadge status={checkpoint.is_valid ? "valid" : "invalidated"} /></span>
                    <span className="w-full font-mono text-[9.5px] text-faint">{fmtTime(checkpoint.created_at)}</span>
                  </div>
                ))}
              </div>
            ) : <div className="text-[11px] text-faint">No checkpoints recorded for this execution.</div>}
          </section>

          <div className="flex items-start gap-2 border-t border-line pt-3 text-[10.5px] text-faint">
            <Terminal size={12} className="mt-0.5 shrink-0" />
            <span>
              Log file path (if recorded): <span className="break-all font-mono">{exec.log_path || "not recorded"}</span>.
              There is no API to stream execution logs or cancel a running execution, so those controls are not shown.
            </span>
          </div>
        </div>
      ) : null}

      {retryOpen && exec ? (
        <ConfirmDialog title="Retry failed task" action="queue for retry" target={`${exec.task_key || exec.task_id}`}
          consequences="The task moves back to backlog with a fresh attempt cycle. The backend dispatcher decides when it runs again."
          confirmLabel="Retry task" danger={false} busy={busy}
          onConfirm={retry} onClose={() => setRetryOpen(false)} />
      ) : null}
    </Drawer>
  );
}

export { CheckCircle2, Clock };
