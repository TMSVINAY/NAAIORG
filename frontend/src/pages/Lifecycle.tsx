import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  CheckCircle2, ChevronLeft, ChevronRight, Clock, FileText, GitBranch, ListChecks, Play, RefreshCw,
} from "lucide-react";
import { toast } from "sonner";
import {
  completePhase, getAgents, getDeliverables, getLifecyclePhases, getPhaseCompletionReport,
  getPhaseHistory, getPhaseQualityGates, getProject, getProjectEvidence, getProjectTasks, getProjects,
  startPhase,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { phaseState } from "../utils/status.js";
import {
  Badge, Button, Card, CardHeader, ConfirmDialog, Drawer, EmptyState, ErrorState, KV,
  LoadingState, PageHeader, ProgressBar, StatusBadge,
} from "../components/ui";
import {
  EvidenceViewer, FilterPanel, PhaseTimeline, QualityGateCard, type PhaseTimelineItem,
} from "../components/enterprise";
import { ProjectSelector } from "../components/quality";

function phaseNumberForKey(phases: any[], key?: string | null) {
  const match = phases.find((p) => p.key === key);
  return match ? match.phase_number : 1;
}

export default function Lifecycle() {
  const projects = useLive(["projects"], getProjects, 8000);
  const phases = useLive(["lifecycle-phases"], getLifecyclePhases, 60000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const [projectId, setProjectId] = useState("");
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [phaseBusy, setPhaseBusy] = useState(false);
  const [confirmComplete, setConfirmComplete] = useState<any>(null);
  const [reportPhase, setReportPhase] = useState<any>(null);

  const projectList: any[] = projects.data || [];
  const catalogue: any[] = phases.data || [];
  const selectedProjectId = projectId || projectList[0]?.id || "";

  const project = useLive(
    ["project", selectedProjectId],
    () => getProject(selectedProjectId),
    5000,
    { enabled: !!selectedProjectId },
  );
  const tasks = useLive(
    ["project-tasks", selectedProjectId],
    () => getProjectTasks(selectedProjectId).catch(() => []),
    6000,
    { enabled: !!selectedProjectId },
  );
  const history = useLive(
    ["phase-history", selectedProjectId],
    () => getPhaseHistory(selectedProjectId).catch(() => []),
    8000,
    { enabled: !!selectedProjectId },
  );
  const evidence = useLive(
    ["project-evidence", selectedProjectId],
    () => getProjectEvidence(selectedProjectId).catch(() => []),
    10000,
    { enabled: !!selectedProjectId },
  );
  const deliverables = useLive(
    ["project-deliverables", selectedProjectId],
    () => getDeliverables(selectedProjectId).catch(() => ({ deliverables: [], documents: [] })),
    10000,
    { enabled: !!selectedProjectId },
  );
  const gatesByPhase = useLive(
    ["lifecycle-gates", selectedProjectId, catalogue.length],
    () => Promise.all(
      catalogue.map((phase) =>
        getPhaseQualityGates(selectedProjectId, phase.phase_number)
          .then((res: any) => ({ phase_number: phase.phase_number, ...res }))
          .catch(() => null),
      ),
    ),
    20000,
    { enabled: !!selectedProjectId && catalogue.length > 0 },
  );

  const p: any = project.data;
  const availableActions: string[] = p?.available_actions || [];
  const phaseHistory: any[] = history.data || [];
  const taskList: any[] = tasks.data || [];
  const evidenceList: any[] = evidence.data || [];
  const deliverableList: any[] = deliverables.data?.deliverables || [];
  const agentList: any[] = agents.data || [];
  const agentById = useMemo(
    () => Object.fromEntries(agentList.map((a) => [a.id, a])),
    [agentList],
  );

  const activeKey = useMemo(() => {
    if (p?.status === "completed") return null;
    return catalogue.find((phase) => phase.key === p?.status)?.key || catalogue[0]?.key || null;
  }, [catalogue, p?.status]);

  useEffect(() => {
    if (!selectedKey && activeKey) setSelectedKey(activeKey);
    if (selectedKey && catalogue.length && !catalogue.some((phase) => phase.key === selectedKey)) {
      setSelectedKey(activeKey || catalogue[0].key);
    }
  }, [activeKey, catalogue, selectedKey]);

  if (projects.isLoading && !projects.data) return <LoadingState rows={8} />;
  if (projects.error && !projects.data) {
    return <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} />;
  }
  if (!selectedProjectId) {
    return (
      <div className="space-y-5">
        <PageHeader eyebrow="Engineering / lifecycle" title="Lifecycle Management"
          description="The eight manually controlled development phases." />
        <Card>
          <EmptyState icon={<GitBranch size={16} />} title="No projects yet"
            hint="Create a project from a GitHub repository to manage its lifecycle."
            action={<Button asChild variant="signal"><Link to="/new-project">New project</Link></Button>} />
        </Card>
      </div>
    );
  }

  const gateListByPhase = new Map<number, any[]>();
  const gateOkByPhase = new Map<number, boolean>();
  for (const row of (gatesByPhase.data || []) as any[]) {
    if (!row) continue;
    gateListByPhase.set(row.phase_number, row.gates || []);
    gateOkByPhase.set(row.phase_number, Boolean(row.ok));
  }
  const phaseRowByNumber = new Map<number, any>();
  for (const row of p?.phases || []) phaseRowByNumber.set(row.phase_number, row);

  function startActionFor(phaseNumber: number, key: string) {
    return availableActions.includes(`phase_start:${phaseNumber}:${key}`);
  }
  function completeActionFor(phaseNumber: number, key: string) {
    return availableActions.includes(`phase_complete:${phaseNumber}:${key}`);
  }

  const timelineItems: PhaseTimelineItem[] = catalogue.map((phase) => {
    const phaseTasks = taskList.filter((t) => t.phase === phase.key);
    const gateRow = phaseRowByNumber.get(phase.phase_number);
    const gates = gateListByPhase.get(phase.phase_number);
    const failed = (gates || [])
      .filter((g) => g.status === "fail" && g.applicable !== false)
      .map((g) => g.key);
    const phaseEvidence = evidenceList.filter((row) => row.phase_number === phase.phase_number);
    const state = phaseState({
      phaseKey: phase.key, phaseNumber: phase.phase_number, project: p, history: phaseHistory,
    });
    const startEvents = phaseHistory.filter((h) => h.event_type === "phase.started" &&
      (h.phase_key === phase.key || h.phase_number === phase.phase_number));
    const completeEvents = phaseHistory.filter((h) => h.event_type === "phase.completed" &&
      (h.phase_key === phase.key || h.phase_number === phase.phase_number));
    const assignedAgents = [...new Set(phaseTasks
      .map((t) => agentById[t.assigned_agent_id]?.name)
      .filter(Boolean))] as string[];
    const gateReady = gates !== undefined;
    const canComplete = completeActionFor(phase.phase_number, phase.key);
    const blockedByGates = canComplete && gateReady && failed.length > 0;
    return {
      phase_number: phase.phase_number,
      key: phase.key,
      label: phase.label,
      description: phase.description,
      state,
      agents: assignedAgents.length
        ? assignedAgents
        : [...new Set((phase.task_templates || []).map((t: any) => t.agent).filter(Boolean))] as string[],
      taskCount: {
        total: phaseTasks.length,
        completed: phaseTasks.filter((t) => t.status === "completed").length,
        failed: phaseTasks.filter((t) => ["failed", "cancelled"].includes(t.status)).length,
        blocked: phaseTasks.filter((t) => t.status === "blocked").length,
      },
      started_at: gateRow?.started_at || startEvents[startEvents.length - 1]?.created_at || null,
      completed_at: gateRow?.completed_at || completeEvents[completeEvents.length - 1]?.created_at || null,
      requirements: gateRow?.requirements || [],
      acceptance: gateRow?.acceptance_criteria || [],
      gateSummary: gates ? { ok: !failed.length, failed } : null,
      evidence: phaseEvidence.length
        ? (phaseEvidence.some((row) => row.valid) ? "valid" : "invalid")
        : null,
      actions: (
        <>
          {startActionFor(phase.phase_number, phase.key) ? (
            <Button size="sm" variant="signal" loading={phaseBusy}
              onClick={() => runPhase("start", phase.phase_number)}>
              <Play size={12} />Start phase {phase.phase_number}
            </Button>
          ) : null}
          {canComplete ? (
            <Button size="sm" variant="outline" disabled={phaseBusy || blockedByGates}
              title={blockedByGates ? "Mandatory quality gates have failed" : undefined}
              onClick={() => setConfirmComplete({ phase_number: phase.phase_number, key: phase.key, label: phase.label })}>
              <CheckCircle2 size={12} />Complete phase {phase.phase_number}
            </Button>
          ) : null}
          <Button size="sm" variant="ghost" onClick={() => setSelectedKey(phase.key)}>View progress</Button>
          <Button size="sm" variant="ghost" onClick={() => setReportPhase(phase)}>
            <FileText size={12} />Report
          </Button>
        </>
      ),
    };
  });

  const selectedPhase = catalogue.find((phase) => phase.key === selectedKey) || catalogue[0];
  const selectedNumber = selectedPhase?.phase_number || 1;
  const selectedGates = gateListByPhase.get(selectedNumber) || [];
  const selectedPhaseTasks = taskList.filter((t) => t.phase === selectedPhase?.key);
  const selectedTaskIds = new Set(selectedPhaseTasks.map((t) => t.id));
  const selectedDeliverables = deliverableList.filter((d) => selectedTaskIds.has(d.task_id));
  const selectedEvidence = evidenceList.filter((row) => row.phase_number === selectedNumber);
  const selectedHistory = phaseHistory.filter(
    (h) => h.phase_key === selectedPhase?.key || h.phase_number === selectedNumber,
  );
  const selectedPhaseRow = phaseRowByNumber.get(selectedNumber);
  const selectedItem = timelineItems.find((item) => item.key === selectedPhase?.key);

  async function runPhase(action: "start" | "complete", phaseNumber: number) {
    setPhaseBusy(true);
    try {
      if (action === "start") {
        const result: any = await startPhase(selectedProjectId, phaseNumber);
        toast.success(`Phase ${phaseNumber} started at ${String(result.commit_sha || "").slice(0, 7)}`);
      } else {
        await completePhase(selectedProjectId, phaseNumber);
        toast.success(`Phase ${phaseNumber} completed. No next phase was started automatically.`);
      }
      setConfirmComplete(null);
      project.refetch();
      tasks.refetch();
      history.refetch();
      evidence.refetch();
      deliverables.refetch();
      gatesByPhase.refetch();
    } catch (error: any) {
      toast.error(error.message || "Phase action failed");
    } finally {
      setPhaseBusy(false);
    }
  }

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Engineering / lifecycle"
        title="Lifecycle Management"
        description="Eight phases with explicit manual start and completion. Completing a phase never starts the next one, and the backend blocks completion while mandatory quality gates fail."
        actions={
          <>
            <ProjectSelector projects={projectList} value={selectedProjectId} onChange={setProjectId} />
            <Button size="sm" onClick={() => {
              project.refetch(); tasks.refetch(); history.refetch(); evidence.refetch();
              deliverables.refetch(); gatesByPhase.refetch();
            }}><RefreshCw size={12} />Refresh</Button>
          </>
        } />

      {project.error ? <ErrorState message={(project.error as Error).message} onRetry={() => project.refetch()} /> : null}
      {project.isLoading && !p ? <LoadingState rows={8} /> : p ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Card className="p-4">
              <div className="eyebrow">Project</div>
              <div className="mt-2 truncate text-[14px] font-semibold">{p.name}</div>
              <div className="mt-2"><StatusBadge status={p.effective_status || p.status} /></div>
            </Card>
            <Card className="p-4">
              <div className="eyebrow">Lifecycle progress</div>
              <div className="mt-2 font-mono text-[24px] leading-none">{p.progress_pct ?? 0}%</div>
              <div className="mt-3"><ProgressBar value={p.progress_pct} /></div>
            </Card>
            <Card className="p-4">
              <div className="eyebrow">Active phase</div>
              <div className="mt-2 text-[13px] font-semibold">
                {activeKey ? `Phase ${phaseNumberForKey(catalogue, activeKey)}` : "None"}
              </div>
              <div className="mt-1 text-[10.5px] text-muted">
                {catalogue.find((phase) => phase.key === activeKey)?.label || (p.paused ? "Project paused" : "No phase in progress")}
              </div>
            </Card>
            <Card className="p-4">
              <div className="eyebrow">Server action policy</div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {availableActions.length
                  ? availableActions.map((action) => <Badge key={action} tone="neutral">{action}</Badge>)
                  : <span className="text-[11px] text-faint">no phase action available</span>}
              </div>
            </Card>
          </div>

          <Card>
            <CardHeader eyebrow="Manual control" title="Eight development phases"
              subtitle="Start and complete actions appear only when the persisted project state allows them. Quality gate results come from the backend."
              action={<Badge tone="accent">{catalogue.length || 8} phases</Badge>} />
            {phases.isLoading && !catalogue.length ? <div className="p-4"><LoadingState rows={6} /></div> : null}
            {phases.error && !catalogue.length ? (
              <div className="p-4"><ErrorState message={(phases.error as Error).message} onRetry={() => phases.refetch()} /></div>
            ) : null}
            {catalogue.length ? (
              <PhaseTimeline items={timelineItems} activeKey={selectedPhase?.key} onSelect={setSelectedKey} />
            ) : null}
          </Card>

          {selectedPhase ? (
            <div className="grid gap-4 xl:grid-cols-[1.2fr_1fr]">
              <Card>
                <CardHeader
                  eyebrow={`Phase ${selectedNumber} detail`}
                  title={selectedPhase.label}
                  subtitle={selectedPhase.description}
                  action={<StatusBadge status={selectedItem?.state || "planned"} />} />
                <div className="space-y-4 p-4">
                  <KV columns={2} rows={[
                    ["Started", fmtTime(selectedItem?.started_at)],
                    ["Completed", fmtTime(selectedItem?.completed_at)],
                    ["Assigned agents", (selectedItem?.agents || []).join(", ") || "—"],
                    ["Related tasks", selectedPhaseTasks.length],
                    ["Requirements", (selectedPhaseRow?.requirements || []).length || "—"],
                    ["Completion evidence", selectedEvidence.length
                      ? `${selectedEvidence.length} record(s), ${selectedEvidence.some((r) => r.valid) ? "valid" : "invalid"}`
                      : "none recorded"],
                  ]} />

                  <div>
                    <div className="eyebrow mb-2">Related tasks</div>
                    {selectedPhaseTasks.length ? (
                      <div className="divide-y divide-line border border-line">
                        {selectedPhaseTasks.map((task) => (
                          <div key={task.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                            <span className="font-mono text-[10px] text-faint">{task.task_key}</span>
                            <span className="min-w-0 flex-1 truncate text-[11.5px]">{task.title}</span>
                            <span className="text-[10px] text-muted">{agentById[task.assigned_agent_id]?.name || "unassigned"}</span>
                            <StatusBadge status={task.status} />
                          </div>
                        ))}
                      </div>
                    ) : <EmptyState title="No tasks created for this phase yet"
                      hint={selectedItem?.state === "planned"
                        ? "Tasks are created by the backend only when you start this phase."
                        : "No tasks recorded."} />}
                  </div>

                  <div>
                    <div className="eyebrow mb-2">Required deliverables</div>
                    {(selectedPhase.required_deliverables || []).length ? (
                      <ul className="m-0 list-disc space-y-1 pl-4 text-[11px] text-muted">
                        {(selectedPhase.required_deliverables || []).map((item: string, i: number) => <li key={i}>{item}</li>)}
                      </ul>
                    ) : <div className="text-[11px] text-faint">No required deliverables listed.</div>}
                  </div>

                  <div>
                    <div className="eyebrow mb-2">Deliverables recorded for this phase ({selectedDeliverables.length})</div>
                    {selectedDeliverables.length ? (
                      <div className="divide-y divide-line border border-line">
                        {selectedDeliverables.map((item: any) => (
                          <div key={item.id} className="px-3 py-2">
                            <div className="flex flex-wrap items-center gap-2">
                              <strong className="text-[11.5px]">{item.title || item.kind}</strong>
                              <Badge>{item.kind}</Badge>
                            </div>
                            <div className="mt-0.5 text-[10.5px] text-muted">{item.summary || "no summary"}</div>
                            {(item.files_changed || []).length ? (
                              <div className="mt-1 font-mono text-[10px] text-faint">
                                {(item.files_changed || []).slice(0, 10).join(", ")}
                              </div>
                            ) : null}
                          </div>
                        ))}
                      </div>
                    ) : <div className="text-[11px] text-faint">No deliverables recorded for phase tasks.</div>}
                  </div>

                  <div>
                    <div className="eyebrow mb-2">Phase history</div>
                    {selectedHistory.length ? (
                      <ol className="m-0 list-none space-y-1 p-0 text-[11px]">
                        {selectedHistory.map((event, i) => (
                          <li key={`${event.event_type}-${i}`} className="flex flex-wrap items-center gap-2 border-b border-line py-1.5 last:border-0">
                            <StatusBadge status={event.event_type === "phase.completed" ? "completed" : "started"} />
                            <span className="font-mono text-[10px] text-faint">{fmtTime(event.created_at)}</span>
                            {event.commit_sha ? <span className="font-mono text-[10px] text-muted">commit {String(event.commit_sha).slice(0, 12)}</span> : null}
                          </li>
                        ))}
                      </ol>
                    ) : <div className="text-[11px] text-faint">No start or completion events recorded.</div>}
                  </div>
                </div>
              </Card>

              <div className="space-y-4">
                <Card>
                  <CardHeader eyebrow={`Quality gates · phase ${selectedNumber}`} title="Gate results"
                    action={gateOkByPhase.has(selectedNumber) ? (
                      <Badge tone={gateOkByPhase.get(selectedNumber) ? "ok" : "danger"}>
                        {gateOkByPhase.get(selectedNumber) ? "gates passed" : "completion blocked"}
                      </Badge>
                    ) : null} />
                  <div className="space-y-3 p-4">
                    {gatesByPhase.isLoading && !selectedGates.length ? <LoadingState rows={4} /> : null}
                    {selectedGates.length ? selectedGates.map((gate) => (
                      <QualityGateCard key={gate.key} gate={gate} />
                    )) : !gatesByPhase.isLoading ? (
                      <EmptyState title="No gate results available" hint="The backend reports gates for each phase." />
                    ) : null}
                  </div>
                </Card>

                <Card>
                  <CardHeader eyebrow={`Evidence · phase ${selectedNumber}`} title="Completion evidence" />
                  <div className="p-4">
                    <EvidenceViewer records={selectedEvidence} />
                  </div>
                </Card>
              </div>
            </div>
          ) : null}
        </>
      ) : null}

      {confirmComplete ? (
        <ConfirmDialog
          title={`Complete phase ${confirmComplete.phase_number}`}
          action="mark complete"
          target={confirmComplete.label}
          consequences="The phase is marked complete only when the backend quality gates pass and all phase tasks are complete. The next phase is NOT started automatically."
          confirmLabel="Complete phase"
          danger={false}
          busy={phaseBusy}
          onConfirm={() => runPhase("complete", confirmComplete.phase_number)}
          onClose={() => setConfirmComplete(null)} />
      ) : null}

      {reportPhase ? (
        <CompletionReportDrawer projectId={selectedProjectId} phase={reportPhase} onClose={() => setReportPhase(null)} />
      ) : null}
    </div>
  );
}

function CompletionReportDrawer({ projectId, phase, onClose }: {
  projectId: string; phase: any; onClose: () => void;
}) {
  const [state, setState] = useState<{ loading: boolean; data: any; error: string | null }>({
    loading: true, data: null, error: null,
  });

  useEffect(() => {
    let cancelled = false;
    setState({ loading: true, data: null, error: null });
    getPhaseCompletionReport(projectId, phase.phase_number)
      .then((data) => { if (!cancelled) setState({ loading: false, data, error: null }); })
      .catch((error: any) => { if (!cancelled) setState({ loading: false, data: null, error: error.message || "Failed to load report" }); });
    return () => { cancelled = true; };
  }, [projectId, phase.phase_number]);

  const report: any = state.data;
  return (
    <Drawer title={`Phase ${phase.phase_number} completion report`} subtitle={phase.label} onClose={onClose} width="640px">
      {state.loading ? <LoadingState rows={6} /> : null}
      {state.error ? <ErrorState message={state.error} /> : null}
      {report ? (
        <div className="space-y-4">
          <KV columns={2} rows={[
            ["Status", <StatusBadge status={report.status} />],
            ["Phase", `${report.phase_number} · ${report.label}`],
            ["Started", fmtTime(report.started_at)],
            ["Completed", fmtTime(report.completed_at)],
            ["Pinned commit", report.commit_sha ? <span className="font-mono text-[10.5px]">{report.commit_sha}</span> : "—"],
            ["Repository status", report.repository ? <StatusBadge status={report.repository.status || "pending"} /> : "—"],
            ["Evidence valid", report.evidence_valid ? "yes" : "no"],
            ["Evidence ID", report.evidence_id ? <span className="font-mono text-[10.5px]">{report.evidence_id}</span> : "—"],
          ]} />
          <section>
            <div className="eyebrow mb-1.5">Tasks ({(report.tasks || []).length})</div>
            {(report.tasks || []).length ? (report.tasks || []).map((t: any) => (
              <div key={t.task_key} className="flex items-center gap-2 border-b border-line py-1.5 text-[11px] last:border-0">
                <span className="font-mono text-[10px] text-faint">{t.task_key}</span>
                <span className="min-w-0 flex-1 truncate">{t.title}</span>
                <StatusBadge status={t.status} />
              </div>
            )) : <div className="text-[11px] text-faint">No tasks recorded.</div>}
          </section>
          <section>
            <div className="eyebrow mb-1.5">Files changed ({(report.files || []).length})</div>
            <div className="max-h-[140px] overflow-auto border border-line bg-paper p-2 font-mono text-[10px] text-muted">
              {(report.files || []).length ? (report.files || []).map((f: string) => <div key={f} className="break-all">{f}</div>) : "none"}
            </div>
          </section>
          <section>
            <div className="eyebrow mb-1.5">Tests</div>
            <pre className="doc-view max-h-[160px]">{report.tests ? JSON.stringify(report.tests, null, 2) : "no test report recorded"}</pre>
          </section>
          <section>
            <div className="eyebrow mb-1.5">Security findings</div>
            <pre className="doc-view max-h-[160px]">{report.security_findings ? JSON.stringify(report.security_findings, null, 2) : "no security evidence recorded"}</pre>
          </section>
          <section>
            <div className="eyebrow mb-1.5">Known limitations</div>
            {(report.limits || []).length ? (
              <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">
                {(report.limits || []).map((limit: string, i: number) => <li key={i}>{limit}</li>)}
              </ul>
            ) : <div className="text-[11px] text-faint">None recorded.</div>}
          </section>
          <section>
            <div className="eyebrow mb-1.5">Deliverables ({(report.deliverables || []).length})</div>
            {(report.deliverables || []).length ? (report.deliverables || []).map((d: any, i: number) => (
              <div key={`${d.task_key}-${i}`} className="border-b border-line py-1.5 text-[11px] last:border-0">
                <span className="font-mono text-[10px] text-faint">{d.task_key}</span> · {d.title || d.kind}
              </div>
            )) : <div className="text-[11px] text-faint">No deliverables recorded.</div>}
          </section>
          <div className="border-t border-line pt-3">
            <Link to={`/projects/${projectId}`} className="text-[11.5px] text-sky hover:underline">
              Open project workspace
            </Link>
          </div>
        </div>
      ) : null}
    </Drawer>
  );
}
