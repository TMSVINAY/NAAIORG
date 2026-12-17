import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Activity, AlertTriangle, Boxes, CheckCircle2, Code2, FileText,
  Github, Lock, MessageSquare, Play, RefreshCw, Square,
} from "lucide-react";
import { toast } from "sonner";
import {
  completePhase, escalateStaleQuestions, getActivity, getAgents,   getDeliverables, getDeploymentFile,
  getRequirements, getRequirementCoverage, getRepositoryVerification,
  getDeploymentLogs, getDiscussion, getDocumentContent, getProject, getProjectDeployment,
  getProjectGitHub, getProjectTasks, resolveDecision, runDeploymentAction,
  getProjectBranches, fetchProjectBranches, switchProjectBranch, createProjectBranch, getProjectGitStatus,
  startPhase, getLifecyclePhases, getPhaseQualityGates, getPhaseHistory, getProjectEvidence,
  getPhaseCompletionReport,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime, timeAgo } from "../lib/utils";
import {
  AvatarGroup, Badge, Button, Card, CardHeader, CheckMark, DataTable, Drawer,
  EmptyState, ErrorState, KV, LoadingState, Modal, PageHeader, ProgressBar, SearchBar,
  StatusBadge, Tabs,
} from "../components/ui";
import {
  EvidenceViewer, PhaseTimeline, QualityGateCard, RepositoryStatusPanel, type PhaseTimelineItem,
} from "../components/enterprise";
import { PhaseSelector, QualityEvidencePanel } from "../components/quality";
import { AgentCard, DecisionCard, FileList as DomainFileList, ProjectActions } from "../components/cards";
import { ProjectPostDeploymentPanel } from "../components/postDeployment";
import { UiReferencePanel } from "../components/uiReferences";
import { TaskDrawer } from "../components/TaskDrawer";
import { isProjectReadOnly } from "../utils/projectActions.js";
import { phaseState } from "../utils/status.js";

const TABS = [
  { key: "overview", label: "Overview" },
  { key: "lifecycle", label: "Lifecycle" },
  { key: "tasks", label: "Tasks" },
  { key: "agents", label: "Agents" },
  { key: "repository", label: "Repository" },
  { key: "requirements", label: "Requirements" },
  { key: "quality", label: "Quality" },
  { key: "evidence", label: "Evidence" },
  { key: "activity", label: "Activity" },
  { key: "deployment", label: "Deployment" },
  { key: "post-deployment", label: "Post-deployment" },
  { key: "discussion", label: "Discussion" },
  { key: "architecture", label: "Architecture" },
  { key: "api", label: "API" },
  { key: "database", label: "Database" },
  { key: "testing", label: "Testing" },
  { key: "security", label: "Security" },
  { key: "files", label: "Files" },
];

export default function ProjectDetail() {
  const { id = "" } = useParams();
  const location = useLocation();
  const nav = useNavigate();
  const project = useLive(["project", id], () => getProject(id), 4000);
  const tasks = useLive(["project-tasks", id], () => getProjectTasks(id).catch(() => []), 5000);
  const deliverables = useLive(["project-deliverables", id], () => getDeliverables(id).catch(() => ({ deliverables: [], documents: [] })), 8000);
  const requirements = useLive(["project-requirements", id], () => getRequirements(id).catch(() => ({ requirements: [], count: 0 })), 8000);
  const reqCoverage = useLive(["project-req-coverage", id], () => getRequirementCoverage(id).catch(() => ({ total_requirements: 0, covered: 0, coverage_pct: 0, by_status: {} })), 8000);
  const activity = useLive(["project-activity", id], () => getActivity({ project_id: id, limit: 80 }).catch(() => []), 5000);
  const discussion = useLive(["project-discussion", id], () => getDiscussion(id).catch(() => null), 5000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const github = useLive(["project-github", id], () => getProjectGitHub(id).catch(() => null), 15000);
  const phasesCatalogQuery = useLive(["lifecycle-phases"], () => getLifecyclePhases().catch(() => []), 60000);

  const [tab, setTab] = useState(
    location.hash === "#discussion" ? "discussion"
      : location.hash === "#post-deployment" ? "post-deployment"
        : location.hash === "#deployment" ? "deployment" : "overview",
  );
  const [selectedTask, setSelectedTask] = useState<any>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [phaseBusy, setPhaseBusy] = useState(false);

  const rawProject: any = project.data;
  const rawActions: string[] = rawProject?.available_actions || [];
  const rawComplete = rawActions.find((a) => a.startsWith("phase_complete:"));
  const completeNumForGate = rawComplete ? Number(rawComplete.split(":")[1]) : null;
  const completeGate = useLive(
    ["project-complete-gates", id, completeNumForGate],
    () => (completeNumForGate ? getPhaseQualityGates(id, completeNumForGate).catch(() => null) : Promise.resolve(null)),
    10000,
    { enabled: completeNumForGate != null },
  );

  useEffect(() => {
    if (location.hash === "#discussion") setTab("discussion");
    else if (location.hash === "#post-deployment") setTab("post-deployment");
    else if (location.hash === "#deployment") setTab("deployment");
  }, [location.hash]);

  const p = project.data as any;
  if (project.isLoading && !p) return <LoadingState rows={10} />;
  if (project.error && !p) return <ErrorState message={(project.error as Error).message} onRetry={() => project.refetch()} />;
  if (!p) return <EmptyState title="Project not found" action={<Button onClick={() => nav("/projects")}>Back to projects</Button>} />;

  const status = p.effective_status || p.status;
  const readOnly = isProjectReadOnly(p);
  const agentList: any[] = agents.data || [];
  const agentById = Object.fromEntries(agentList.map((a) => [a.id, a]));
  const d = (discussion.data || {}) as any;
  const assigned = agentList.filter((a) => (d.participants || []).some((x: any) => x.id === a.id));
  const files: any[] = deliverables.data?.deliverables || [];
  const workspaceDocs: any[] = deliverables.data?.documents || [];
  const byKind = (kind: string) => files.filter((f) => f.kind === kind);
  const stages: any[] = p.stages || [];
  const availableActions: string[] = p.available_actions || [];
  const catalogue: any[] = (phasesCatalogQuery.data as any[]) || [];
  const activePhaseNumber = catalogue.find((phase) => phase.key === p.status)?.phase_number
    || (status === "completed" ? 8 : 1);

  async function publish(decisionId: string, selected: string) {
    try {
      await resolveDecision(decisionId, {
        selected_decision: selected, rationale: "CTO final decision", alternatives: [],
        risk_assessment: {}, instructions: "Proceed with the selected approach.",
      });
      toast.success("Decision published");
      discussion.refetch();
    } catch (e: any) { toast.error(e.message); }
  }

  async function escalate() {
    try {
      const r: any = await escalateStaleQuestions();
      toast.success(`Escalated ${r?.created ?? 0} question(s)`);
      discussion.refetch();
    } catch (e: any) { toast.error(e.message); }
  }

  // Manual phase execution: each phase starts only after explicit user action.
  async function runPhase(action: "start" | "complete", phaseNumber: number) {
    setPhaseBusy(true);
    try {
      if (action === "start") {
        const r: any = await startPhase(id, phaseNumber);
        toast.success(`Phase ${phaseNumber} started at ${String(r.commit_sha || "").slice(0, 7)}`);
      } else {
        await completePhase(id, phaseNumber);
        toast.success(`Phase ${phaseNumber} completed. Start the next phase explicitly when ready.`);
      }
      project.refetch(); tasks.refetch(); deliverables.refetch();
    } catch (e: any) { toast.error(e.message || "Phase action failed"); }
    finally { setPhaseBusy(false); }
  }

  const startAction = availableActions.find((a) => a.startsWith("phase_start:"));
  const completeAction = availableActions.find((a) => a.startsWith("phase_complete:"));
  const startPhaseNum = startAction ? Number(startAction.split(":")[1]) : null;
  const completePhaseNum = completeAction ? Number(completeAction.split(":")[1]) : null;

  return (
    <div className="space-y-5">
      {readOnly ? (
        <div className="flex flex-wrap items-center gap-3 border border-forest/40 bg-forest-soft px-4 py-3 text-forest">
          <CheckCircle2 size={16} />
          <div className="min-w-0 flex-1">
            <strong className="block text-[12px]">Delivery record closed</strong>
            <span className="text-[11px] text-muted">Execution history is read-only and retained for audit. Only an explicit delete removes it.</span>
          </div>
          <Badge tone="ok">{p.progress_pct}% complete</Badge>
        </div>
      ) : null}

      <PageHeader eyebrow={`Project / ${p.slug || "workspace"}`} title={p.name}
        description={<span className="break-all font-mono text-[11px]">{p.workspace_path || p.slug}</span>}
        actions={<>
          <StatusBadge status={status} />
          {p.status === "completed" ? (
            <Button size="sm" variant="signal" onClick={() => setTab("post-deployment")}>
              <CheckCircle2 size={13} /> Review project
            </Button>
          ) : null}
          {startPhaseNum != null ? (
            <Button size="sm" variant="signal" loading={phaseBusy} onClick={() => runPhase("start", startPhaseNum)}>
              <Play size={13} /> Start phase {startPhaseNum}
            </Button>
          ) : null}
          {completePhaseNum != null ? (
            <Button size="sm" variant="outline" loading={phaseBusy}
              disabled={phaseBusy || completeGate.data?.ok === false}
              title={completeGate.data?.ok === false ? "Mandatory quality gates have failed; completion is blocked" : undefined}
              onClick={() => runPhase("complete", completePhaseNum)}>
              <CheckCircle2 size={13} /> Complete phase {completePhaseNum}
            </Button>
          ) : null}
          <ProjectActions project={p} onChanged={() => project.refetch()} />
        </>} />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-4">
          <div className="eyebrow">Progress</div>
          <div className="mt-2 font-mono text-[26px] leading-none">{p.progress_pct ?? 0}%</div>
          <div className="mt-3"><ProgressBar value={p.progress_pct} /></div>
          <p className="mt-2 text-[10.5px] text-faint">
            {p.tasks_completed || 0}/{p.tasks_total || 0} tasks · {p.tasks_failed || 0} failed · {p.tasks_blocked || 0} blocked
          </p>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Current stage</div>
          <div className="mt-2 truncate text-[14px] font-semibold">
            {stages.find((s) => s.completed < s.total)?.label || (readOnly ? "Completed" : "Not started")}
          </div>
          <div className="mt-4 flex gap-1">
            {stages.map((s) => (
              <span key={s.key} title={`${s.label}: ${s.completed}/${s.total}`}
                className={`h-1.5 flex-1 ${s.completed === s.total && s.total > 0 ? "bg-forest" : "bg-inset"}`} />
            ))}
            {!stages.length ? <span className="h-1.5 flex-1 bg-inset" /> : null}
          </div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Participating agents</div>
          <div className="mt-3"><AvatarGroup items={assigned} max={7} /></div>
          <p className="mt-3 text-[10.5px] text-faint">{assigned.length || 0} agents in the shared room</p>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Last activity</div>
          <div className="mt-2 text-[14px] font-semibold">{timeAgo(p.updated_at)}</div>
          <p className="mt-3 text-[10.5px] leading-relaxed text-faint">{fmtTime(p.created_at)} created</p>
        </Card>
      </div>

      {p.status === "completed" ? (
        <Card className="p-4">
          <div className="flex flex-wrap items-center gap-3">
            <CheckCircle2 size={16} className="text-forest" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-1.5">
                <strong className="text-[12px]">Post-deployment review</strong>
                <StatusBadge status={p.post_deployment?.review_status || "pending"} />
                <StatusBadge status={p.post_deployment?.deployment_status || "unknown"} />
                <StatusBadge status={p.post_deployment?.maintenance_status || "clear"} />
                <Badge tone="neutral">{p.post_deployment?.ticket_counts?.total ?? 0} tickets</Badge>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-muted">
                Deployment: {p.post_deployment?.deployment_url || "no URL recorded"} · version {p.post_deployment?.production_version || "unversioned"}.
                The project record remains completed while maintenance is tracked independently.
              </p>
            </div>
            <Button size="sm" variant="outline" onClick={() => setTab("post-deployment")}>Open review &amp; tickets</Button>
          </div>
        </Card>
      ) : null}

      <Tabs ariaLabel="Project sections" active={tab} onChange={setTab}
        tabs={TABS.map((t) => ({
          ...t,
          label: t.key === "tasks" ? `Tasks (${(tasks.data || []).length})`
            : t.key === "discussion" ? `Discussion (${(d.decisions || []).length})` : t.label,
        }))} />

      {tab === "overview" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Record" title="Project parameters" />
            <div className="p-4">
              <KV columns={2} rows={[
                ["Repository", p.github_repo_url ? <a className="text-sky hover:underline" href={p.github_repo_url} target="_blank" rel="noreferrer">{p.github_repo_owner}/{p.github_repo_name}</a> : "—"],
                ["Repo status", <StatusBadge status={p.github_connection_status || "unknown"} />],
                ["Stage", <StatusBadge status={status} />],
                ["Priority", p.priority || "—"],
                ["Documents", p.documents ?? 0],
                ["Deliverables", p.deliverables ?? 0],
                ["Created", fmtTime(p.created_at)],
                ["Updated", fmtTime(p.updated_at)],
              ]} />
              {p.description ? <p className="mt-4 border-t border-line pt-3 text-[11.5px] leading-relaxed text-muted">{p.description}</p> : null}
            </div>
          </Card>
          <Card>
            <CardHeader eyebrow="Telemetry" title="Recent activity" />
            <div className="p-4"><ActivityList items={(activity.data || []).slice(0, 12)} /></div>
          </Card>
        </div>
      ) : null}

      {tab === "requirements" ? (
        <>
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Discovery" title="Requirement documents" />
            <div className="p-4">
              {workspaceDocs.length ? workspaceDocs.map((doc: any) => (
                <div key={doc.id} className="flex items-start gap-2 border-b border-line py-2 last:border-0">
                  <button onClick={() => setPreview(doc.path)} className="flex min-w-0 flex-1 items-center gap-2 text-left text-[11.5px] hover:text-signal">
                    <FileText size={13} className="shrink-0 text-faint" />
                    <span className="truncate">{doc.original_filename || doc.title || doc.path}</span>
                  </button>
                  <span className="shrink-0 font-mono text-[10px] text-faint">
                    {doc.file_type || ""}{doc.bytes ? ` · ${(doc.bytes / 1024).toFixed(1)} KB` : ""}
                  </span>
                  <StatusBadge status={doc.processing_status || "stored"} />
                </div>
              )) : <EmptyState title="No requirement documents discovered yet" hint="Documentation is discovered from the connected GitHub repository when a phase is started." />}
              <div className="mt-4 border-t border-line pt-3">
                <KV rows={[
                  ["Processing status", <StatusBadge status={p.requirement_processing_status || "pending"} />],
                  ["Primary document", p.requirement_doc_name || "—"],
                ]} />
              </div>
            </div>
          </Card>
          <Card>
            <CardHeader eyebrow="Extraction" title="Requirements summary" />
            <div className="space-y-3 p-4">
              {p.requirement_summary
                ? <pre className="doc-view max-h-[320px]">{p.requirement_summary}</pre>
                : <EmptyState title="No extracted summary yet" hint="Appears once the repository documentation is discovered in a started phase." />}
              <DomainFileList items={[...byKind("prd"), ...byKind("requirement"), ...byKind("frd"), ...byKind("user_stories")]} onPreview={setPreview} />
            </div>
          </Card>
        </div>
        <Card>
          <CardHeader eyebrow="Traceability" title="Requirement registry & coverage"
            subtitle="Requirements discovered from the repository and linked to completed task deliverables." />
          <div className="p-4">
            {(() => {
              const r: any = requirements.data || {};
              const c: any = reqCoverage.data || {};
              const list: any[] = r.requirements || [];
              return (
                <div className="space-y-4">
                  <div className="grid gap-3 sm:grid-cols-3">
                    <div className="border border-line bg-paper p-3">
                      <div className="eyebrow">Requirements</div>
                      <div className="mt-1 font-mono text-[20px]">{c.total_requirements ?? list.length}</div>
                    </div>
                    <div className="border border-line bg-paper p-3">
                      <div className="eyebrow">Covered</div>
                      <div className="mt-1 font-mono text-[20px]">{c.covered ?? 0}</div>
                    </div>
                    <div className="border border-line bg-paper p-3">
                      <div className="eyebrow">Coverage</div>
                      <div className="mt-1 font-mono text-[20px]">{c.coverage_pct ?? 0}%</div>
                    </div>
                  </div>
                  {list.length ? (
                    <div className="divide-y divide-line">
                      {list.map((req: any) => {
                        const cov: any[] = req.coverage || [];
                        const isCovered = cov.some((x) => x.status === "covered" || x.status === "verified");
                        return (
                          <div key={req.id} className="flex flex-wrap items-start gap-3 py-2.5">
                            <span className="font-mono text-[11px] text-faint">{req.req_key}</span>
                            <div className="min-w-0 flex-1">
                              <div className="text-[12px] font-medium">{req.title}</div>
                              <div className="mt-0.5 text-[10.5px] text-muted">
                                {req.category} · {req.priority}
                                {cov.length ? ` · ${cov.map((x: any) => x.task_id || "?").join(", ")}` : ""}
                              </div>
                            </div>
                            <span className={`font-mono text-[10.5px] ${isCovered ? "text-forest" : "text-amber"}`}>
                              {isCovered ? "covered" : "pending"}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  ) : <EmptyState title="No requirements tracked yet" hint="Requirements appear after a phase is started and repository documentation is processed." />}
                </div>
              );
            })()}
          </div>
        </Card>
        </>
      ) : null}

      {tab === "lifecycle" ? (
        <ProjectLifecyclePanel projectId={id} project={p} tasks={tasks.data || []} agents={agentList}
          catalogue={catalogue}
          onChanged={() => { project.refetch(); tasks.refetch(); deliverables.refetch(); activity.refetch(); }} />
      ) : null}

      {tab === "quality" ? (
        <ProjectQualityPanel projectId={id} catalogue={catalogue} activePhase={activePhaseNumber} />
      ) : null}

      {tab === "evidence" ? (
        <ProjectEvidencePanel projectId={id} catalogue={catalogue} />
      ) : null}

      {tab === "repository" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Source" title="GitHub repository" />
            <div className="p-4">
              {p.github_repo_url ? (
                <>
                  <KV rows={[
                    ["Repository", <a className="text-sky hover:underline" href={p.github_repo_url} target="_blank" rel="noreferrer">{p.github_repo_owner}/{p.github_repo_name}</a>],
                    ["Default branch", p.github_default_branch || "—"],
                    ["Working branch", p.github_working_branch || p.github_default_branch || "—"],
                    ["Connection", <StatusBadge status={p.github_connection_status || "unknown"} />],
                    ["Last sync", fmtTime(p.github_last_sync_at)],
                  ]} />
                  <Button size="sm" className="mt-4" onClick={() => github.refetch()}><RefreshCw size={12} />Refresh</Button>
                </>
              ) : <EmptyState icon={<Github size={15} />} title="No repository connected" />}
            </div>
          </Card>
          <Card>
            <CardHeader eyebrow="History" title="GitHub activity" />
            <div className="space-y-1 p-4">
              {((github.data?.activity || p.github_activity || []) as any[]).map((a) => (
                <div key={a.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2 last:border-0">
                  <StatusBadge status={a.event_status || "recorded"} />
                  <span className="text-[11.5px]"><strong>{a.event_type}</strong>{a.branch_name ? ` · ${a.branch_name}` : ""}{a.commit_sha ? ` · ${a.commit_sha.slice(0, 7)}` : ""}{a.pull_request_number ? ` · PR #${a.pull_request_number}` : ""}</span>
                  <span className="ml-auto font-mono text-[10px] text-faint">{fmtTime(a.created_at)}</span>
                </div>
              ))}
              {!(github.data?.activity || p.github_activity || []).length ? <EmptyState title="No GitHub activity recorded yet" /> : null}
              {github.data?.live?.commits?.length ? (
                <div className="pt-3">
                  <div className="eyebrow mb-1.5">Latest commits</div>
                  {github.data.live.commits.slice(0, 5).map((c: any) => (
                    <div key={c.sha} className="flex items-center gap-2 py-1 text-[11px]">
                      <span className="font-mono text-[10px] text-signal">{c.sha.slice(0, 7)}</span>
                      <span className="truncate">{c.message}</span>
                      <span className="ml-auto text-[10px] text-faint">{c.author || ""}</span>
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "repository" ? (
        <div className="space-y-4">
          <ProjectRepositoryPanel projectId={id} catalogue={catalogue} activePhase={activePhaseNumber} />
          <BranchPanel projectId={id} onChanged={() => { project.refetch(); github.refetch(); }} />
        </div>
      ) : null}

      {tab === "deployment" ? <DeploymentPanel projectId={id} /> : null}

      {tab === "post-deployment" ? (
        <ProjectPostDeploymentPanel projectId={id} project={p} onOpenTab={setTab} />
      ) : null}

      {tab === "architecture" ? (
        <Card>
          <CardHeader eyebrow="Design" title="Architecture artefacts" />
          <div className="p-4">
            <DomainFileList items={[...byKind("architecture"), ...byKind("tech_plan"), ...byKind("ui_spec")]} onPreview={setPreview} />
          </div>
        </Card>
      ) : null}

      {tab === "discussion" ? (
        <DiscussionRoom discussion={d} agents={agentList} projectId={id}
          onPublish={publish} onEscalate={escalate} onRefresh={() => discussion.refetch()} />
      ) : null}

      {tab === "tasks" ? (
        <Card>
          <DataTable rows={tasks.data || []} rowKey={(t: any) => t.id} onRow={setSelectedTask} pageSize={15}
            empty={<EmptyState title="No tasks yet" />}
            columns={[
              { key: "task_key", label: "Key", render: (t: any) => <span className="font-mono text-[10.5px] text-faint">{t.task_key}</span> },
              { key: "title", label: "Title" },
              { key: "phase", label: "Phase", className: "hidden md:table-cell", render: (t: any) => <span className="text-[11px] text-muted">{t.phase}</span> },
              { key: "assigned_agent_id", label: "Agent", get: (t: any) => agentById[t.assigned_agent_id]?.name || "", className: "hidden sm:table-cell", render: (t: any) => agentById[t.assigned_agent_id]?.name || "—" },
              { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status} /> },
              { key: "attempt_count", label: "Attempts", align: "right", className: "hidden lg:table-cell", render: (t: any) => <span className="font-mono">{t.attempt_count}/{t.max_attempts}</span> },
            ]} />
        </Card>
      ) : null}

      {tab === "agents" ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {assigned.map((a: any) => <AgentCard key={a.id} agent={a} />)}
          {!assigned.length ? <div className="sm:col-span-2 xl:col-span-3"><EmptyState title="No agents assigned yet" hint="Agents appear when tasks are assigned." /></div> : null}
        </div>
      ) : null}
      {tab === "api" ? <ArtefactCard eyebrow="Contract" title="API specification" items={byKind("api_spec")} onPreview={setPreview} /> : null}
      {tab === "database" ? <ArtefactCard eyebrow="Schema" title="Database design" items={byKind("db_design")} onPreview={setPreview} /> : null}
      {tab === "security" ? <ArtefactCard eyebrow="Review" title="Security report" items={byKind("security_report")} onPreview={setPreview} /> : null}

      {tab === "testing" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Quality" title="QA results" />
            <div className="p-4"><DomainFileList items={[...byKind("test_report"), ...byKind("test_strategy")]} onPreview={setPreview} /></div>
          </Card>
          <Card>
            <CardHeader eyebrow="Events" title="Verification trail" />
            <div className="p-4">
              <ActivityList items={(activity.data || []).filter((e: any) => /test|qa|defect|execution/.test(e.type || "")).slice(0, 12)} />
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "files" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Output" title={`Deliverables (${files.length})`} />
            <div className="p-4"><DomainFileList items={files} onPreview={setPreview} /></div>
          </Card>
          <Card>
            <CardHeader eyebrow="Workspace" title={`Documents (${workspaceDocs.length})`} />
            <div className="p-4">
              <DomainFileList items={workspaceDocs.map((x: any) => ({ id: x.id, title: x.title, kind: x.kind, path: x.path }))} onPreview={setPreview} />
            </div>
          </Card>
          <div className="lg:col-span-2">
            <UiReferencePanel projectId={id} />
          </div>
        </div>
      ) : null}

      {tab === "activity" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader eyebrow="Executions" title="Task history" />
            <div className="p-4">
              {(tasks.data || []).map((t: any) => (
                <div key={t.id} className="flex flex-wrap items-center gap-2 border-b border-line py-2 last:border-0">
                  <span className="font-mono text-[10px] text-faint">{t.task_key}</span>
                  <StatusBadge status={t.status} />
                  <span className="min-w-0 flex-1 truncate text-[11px] text-muted">{t.attempt_count}/{t.max_attempts} attempts · {t.summary || "no summary"}</span>
                  <Button size="sm" variant="ghost" onClick={() => setSelectedTask(t)}>Details</Button>
                </div>
              ))}
              {!(tasks.data || []).length ? <EmptyState title="No executions yet" /> : null}
            </div>
          </Card>
          <Card>
            <CardHeader eyebrow="Audit" title="Activity trail" />
            <div className="p-4">
              <ActivityList items={(activity.data || []).filter((e: any) => /execut|decision|task|stage/.test(e.type || "")).slice(0, 20)} />
            </div>
          </Card>
        </div>
      ) : null}

      {selectedTask ? <TaskDrawer taskId={selectedTask.id} onClose={() => setSelectedTask(null)}
        onChanged={() => { tasks.refetch(); activity.refetch(); project.refetch(); }} /> : null}
      {preview ? <PreviewDrawer projectId={id} path={preview} onClose={() => setPreview(null)} /> : null}
    </div>
  );
}

/* ------------------------------------------------------------- fragments */
function ActivityList({ items }: { items: any[] }) {
  if (!items?.length) return <EmptyState title="Nothing recorded yet" />;
  return (
    <ol className="m-0 list-none space-y-0 p-0">
      {items.map((item, i) => (
        <li key={item.id ?? i} className="relative flex gap-3 pb-3 last:pb-0">
          {i < items.length - 1 ? <span className="absolute left-[3px] top-3 bottom-0 w-px bg-line" /> : null}
          <span className="relative z-[1] mt-1.5 h-[7px] w-[7px] shrink-0 rounded-full bg-sky" />
          <div className="min-w-0 flex-1">
            <p className="m-0 text-[11.5px] leading-snug">{item.summary || item.message || item.type}</p>
            <div className="mt-0.5 font-mono text-[10px] text-faint">{item.type} · {fmtTime(item.created_at)}</div>
          </div>
        </li>
      ))}
    </ol>
  );
}

function ArtefactCard({ eyebrow, title, items, onPreview }: { eyebrow: string; title: string; items: any[]; onPreview: (p: string) => void }) {
  return (
    <Card>
      <CardHeader eyebrow={eyebrow} title={title} />
      <div className="p-4"><DomainFileList items={items} onPreview={onPreview} /></div>
    </Card>
  );
}

function PreviewDrawer({ projectId, path, onClose }: { projectId: string; path: string; onClose: () => void }) {
  const [content, setContent] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    getDocumentContent(projectId, path).then(setContent).catch((e: any) => setError(e.message));
  }, [projectId, path]);
  return (
    <Drawer title={path} subtitle="Rendered from the workspace" onClose={onClose} width="720px">
      {error ? <ErrorState message={error} /> : null}
      {!error && content == null ? <LoadingState rows={6} /> : null}
      {content != null ? <pre className="doc-view">{typeof content === "string" ? content : JSON.stringify(content, null, 2)}</pre> : null}
    </Drawer>
  );
}

/* ------------------------------------------------------------- discussion */
function DiscussionRoom({ discussion, agents, projectId, onPublish, onEscalate, onRefresh }: {
  discussion: any; agents: any[]; projectId: string;
  onPublish: (id: string, choice: string) => void; onEscalate: () => void; onRefresh: () => void;
}) {
  const [query, setQuery] = useState("");
  const [agentFilter, setAgentFilter] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const nameOf = (id: string) => agents.find((a) => a.id === id)?.name || (id ? id.slice(0, 8) : "System");

  const messages = (discussion.messages || []).filter((m: any) =>
    (!query || `${m.message || ""} ${nameOf(m.from_agent_id)}`.toLowerCase().includes(query.toLowerCase()))
    && (!agentFilter || m.from_agent_id === agentFilter));
  const decisions = (discussion.decisions || []).filter((x: any) => !kindFilter || x.kind === kindFilter);
  const questions = (discussion.questions || []).filter((q: any) => !statusFilter || q.status === statusFilter);

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader eyebrow="Shared context" title="Project discussion room"
          subtitle={`One discussion per project — every agent reads and writes the same context. ID ${discussion.discussion_id || `disc_${projectId}`}`}
          action={<>
            <StatusBadge status={discussion.status || "open"} />
            <Button size="sm" onClick={onRefresh}><RefreshCw size={12} />Refresh</Button>
            <Button size="sm" onClick={onEscalate}><AlertTriangle size={12} />Escalate stale</Button>
          </>} />
        <div className="flex flex-wrap items-center gap-3 px-4 py-3">
          <AvatarGroup items={agents} max={9} />
          <span className="text-[11px] text-muted">{(discussion.participants || []).length} participating agents</span>
        </div>
      </Card>
      <div className="grid gap-4 xl:grid-cols-3">
        <Card>
          <CardHeader eyebrow={`Messages · ${messages.length}`} title="Thread" />
          <div className="space-y-2 p-3">
            <SearchBar value={query} onChange={setQuery} placeholder="Search messages…" />
            <select value={agentFilter} onChange={(e) => setAgentFilter(e.target.value)} aria-label="Filter by agent"
              className="h-8 w-full border border-line-strong bg-paper px-2 text-[11.5px]">
              <option value="">All agents</option>
              {(discussion.participants || []).map((a: any) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select>
            <div className="max-h-[360px] space-y-2 overflow-auto pt-1">
              {messages.slice(-40).map((m: any) => (
                <article key={m.id} className="border border-line bg-paper p-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <strong className="text-[11px]">{nameOf(m.from_agent_id)}</strong>
                    <span className="font-mono text-[9.5px] text-faint">{fmtTime(m.created_at)}</span>
                  </div>
                  <p className="m-0 mt-1 text-[11.5px] leading-relaxed">{m.message}</p>
                </article>
              ))}
              {!messages.length ? <EmptyState icon={<MessageSquare size={15} />} title="No messages yet" /> : null}
            </div>
          </div>
        </Card>
        <Card>
          <CardHeader eyebrow={`Questions · ${questions.length}`} title="Open threads"
            action={<select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Question status"
              className="h-7 border border-line-strong bg-paper px-1.5 text-[10.5px]">
              <option value="">All</option>{["open", "answered", "escalated"].map((s) => <option key={s}>{s}</option>)}
            </select>} />
          <div className="max-h-[430px] space-y-2 overflow-auto p-3">
            {questions.map((q: any) => (
              <article key={q.id} className="border border-line bg-paper p-2.5">
                <div className="flex items-center justify-between gap-2">
                  <StatusBadge status={q.status} />
                  <span className="font-mono text-[9.5px] text-faint">{fmtTime(q.created_at)}</span>
                </div>
                <p className="m-0 mt-1.5 text-[11.5px] font-medium leading-snug">{q.question}</p>
                {q.answer ? <p className="m-0 mt-1.5 text-[11px] text-muted">Answer: {q.answer}</p> : null}
              </article>
            ))}
            {!questions.length ? <EmptyState title="No questions" /> : null}
          </div>
        </Card>
        <Card>
          <CardHeader eyebrow={`Decisions · ${decisions.length}`} title="CTO decision log"
            action={<select value={kindFilter} onChange={(e) => setKindFilter(e.target.value)} aria-label="Decision kind"
              className="h-7 border border-line-strong bg-paper px-1.5 text-[10.5px]">
              <option value="">All</option>{["technical", "architecture", "question", "security", "scope", "process"].map((s) => <option key={s}>{s}</option>)}
            </select>} />
          <div className="max-h-[430px] overflow-auto px-3">
            {decisions.map((decision: any) => <DecisionCard key={decision.id} decision={decision} showActions onResolve={onPublish} />)}
            {!decisions.length ? <EmptyState title="No decisions recorded" /> : null}
          </div>
        </Card>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- deployment */
const DEPLOY_ACTIONS = [
  { key: "start", label: "Start", icon: <Play size={12} />, variant: "signal" as const },
  { key: "stop", label: "Stop", icon: <Square size={12} /> },
  { key: "restart", label: "Restart", icon: <RefreshCw size={12} /> },
  { key: "rebuild", label: "Rebuild", icon: <Boxes size={12} /> },
  { key: "health", label: "Health", icon: <Activity size={12} /> },
];

function DeploymentPanel({ projectId }: { projectId: string }) {
  const deployment = useLive(["deployment", projectId], () => getProjectDeployment(projectId).catch(() => null), 8000);
  const [busy, setBusy] = useState("");
  const [logs, setLogs] = useState<string | null>(null);
  const [file, setFile] = useState<any>(null);
  const d: any = deployment.data;
  const last = d?.last_deployment || {};

  async function run(action: string) {
    setBusy(action);
    try {
      const result: any = await runDeploymentAction(projectId, action);
      if (result.ok) toast.success(`Compose ${action}: succeeded`);
      else toast.error(`Compose ${action}: failed`);
      deployment.refetch();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(""); }
  }

  async function showLogs() {
    setBusy("logs");
    try { const r: any = await getDeploymentLogs(projectId); setLogs(r.output || "No log output."); }
    catch (e: any) { toast.error(e.message); }
    finally { setBusy(""); }
  }

  async function view(path: string) {
    setFile({ path, loading: true });
    try { setFile(await getDeploymentFile(projectId, path)); }
    catch (e: any) { setFile({ path, error: e.message }); }
  }

  if (deployment.isLoading && !d) return <LoadingState rows={8} />;
  if (!d) return <ErrorState message={(deployment.error as Error)?.message || "Deployment information unavailable"} onRetry={() => deployment.refetch()} />;

  const checklist: any[] = d.checklist || [];
  const passed = checklist.filter((c) => c.ok).length;
  const urls = d.urls || {};
  const canRun = Boolean(d.compose_file) && d.compose_available;

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader eyebrow="Runtime" title="Docker deployment"
          subtitle="Every project must be independently deployable with Docker Compose and ship a project access guide."
          action={<StatusBadge status={d.blockers?.length ? "attention" : "ready"} label={d.blockers?.length ? `${passed}/${checklist.length} checks` : "Deployment ready"} />} />
        <div className="grid gap-4 p-4 sm:grid-cols-2 xl:grid-cols-4">
          {[
            ["Compose file", d.compose_file || "missing"],
            ["Version", d.version || "unversioned"],
            ["Host tooling", `${d.docker_available ? "Docker" : "no Docker"} · ${d.compose_available ? "Compose" : "no Compose"}`],
            ["Last deployment", last.at ? `${fmtTime(last.at)} · ${last.ok ? "ok" : "failed"}` : "never"],
          ].map(([label, value]) => (
            <div key={label}>
              <div className="eyebrow">{label}</div>
              <div className="mt-1 font-mono text-[11px]">{value}</div>
            </div>
          ))}
        </div>
        {d.compose_error ? <p className="m-0 border-t border-line px-4 py-2.5 text-[11px] text-rose"><strong>Compose validation:</strong> {String(d.compose_error).slice(0, 400)}</p> : null}
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader eyebrow={`Checklist · ${passed}/${checklist.length}`} title="Mandatory gates" />
          <div className="divide-y divide-line">
            {checklist.map((c) => (
              <div key={c.key} className="flex items-center gap-2.5 px-4 py-2.5">
                <CheckMark ok={c.ok} />
                <span className="flex-1 text-[11.5px]">{c.label}</span>
                <span className="font-mono text-[10px] text-faint">{c.ok ? "pass" : (c.detail || "missing")}</span>
              </div>
            ))}
            {!checklist.length ? <EmptyState title="No checklist available" /> : null}
          </div>
        </Card>
        <Card>
          <CardHeader eyebrow="Access" title="Endpoints"
            action={<>
              {urls.frontend ? <Button size="sm" asChild><a href={urls.frontend} target="_blank" rel="noreferrer">Open app</a></Button> : null}
              {urls.api_docs ? <Button size="sm" asChild><a href={urls.api_docs} target="_blank" rel="noreferrer">API docs</a></Button> : null}
            </>} />
          <div className="p-4">
            <KV rows={[
              ["Frontend", urls.frontend || "not exposed"],
              ["Backend", urls.backend || "not exposed"],
              ["API documentation", urls.api_docs || "not exposed"],
              ["Admin", urls.admin || "not exposed"],
              ["Database", "internal service (db)"],
            ]} />
            <div className="mt-4 flex flex-wrap gap-2">
              <Button size="sm" onClick={() => view("login.txt")}><Lock size={12} />View login.txt</Button>
              {d.files?.some((f: any) => f.path === "docker-compose.yml") ? (
                <Button size="sm" onClick={() => view("docker-compose.yml")}><Code2 size={12} />Compose file</Button>
              ) : null}
            </div>
          </div>
        </Card>
      </div>
      <Card>
        <CardHeader eyebrow="Operations" title="Deployment actions"
          subtitle="Actions run real Docker Compose commands inside the project workspace. Volumes are never removed." />
        <div className="space-y-3 p-4">
          <div className="flex flex-wrap gap-2">
            {DEPLOY_ACTIONS.map((a) => (
              <Button key={a.key} size="sm" variant={a.variant ?? "outline"} disabled={!canRun || (!!busy && busy !== a.key)}
                loading={busy === a.key} onClick={() => run(a.key)}>{a.icon}{a.label}</Button>
            ))}
            <Button size="sm" disabled={!canRun} loading={busy === "logs"} onClick={showLogs}><FileText size={12} />Logs</Button>
          </div>
          {!canRun ? <p className="m-0 text-[11px] text-muted">Start actions need a docker-compose.yml in the workspace and Docker Compose on the host.</p> : null}
          {logs != null ? <pre className="log-view">{logs}</pre> : null}
        </div>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader eyebrow={`Services · ${(d.services || []).length}`} title="Compose services" />
          <div className="divide-y divide-line">
            {(d.services || []).map((s: any) => (
              <div key={s.name} className="flex items-start gap-3 px-4 py-2.5">
                <strong className="min-w-[110px] text-[11.5px]">{s.name}</strong>
                <span className="flex-1 text-[11px] text-muted">
                  {s.image || (s.build ? "build" : "service")}
                  {s.ports?.length ? ` · ${s.ports.map((p: any) => `${p.published}→${p.target}`).join(", ")}` : ""}
                  {s.healthcheck ? " · healthcheck" : ""}
                </span>
              </div>
            ))}
            {!(d.services || []).length ? <EmptyState title="No running containers" hint="Start the services to see live status." /> : null}
          </div>
        </Card>
        <Card>
          <CardHeader eyebrow={`Containers · ${(d.containers || []).length}`} title="Live containers" />
          <div className="divide-y divide-line">
            {(d.containers || []).map((c: any) => (
              <div key={c.name || c.service} className="flex items-center gap-2 px-4 py-2.5">
                <span className="flex-1 text-[11.5px]">{c.service || c.name}</span>
                <StatusBadge status={c.health || c.state || "unknown"} />
                <span className="font-mono text-[10px] text-faint">{c.status || ""}</span>
              </div>
            ))}
            {!(d.containers || []).length ? <EmptyState title="No running containers" hint="Start the services to see live status." /> : null}
          </div>
        </Card>
      </div>
      <Card>
        <CardHeader eyebrow={`Files · ${(d.files || []).length}`} title="Deployment package"
          subtitle="Allow-listed deployment documents. .env and secrets are never exposed." />
        <div className="grid gap-1 p-4 sm:grid-cols-2">
          {(d.files || []).map((f: any) => (
            <button key={f.path} onClick={() => view(f.path)}
              className="flex items-center gap-2 border-b border-line py-2 text-left font-mono text-[10.5px] hover:text-signal">
              <FileText size={12} className="shrink-0 text-faint" />
              <span className="flex-1 truncate">{f.path}</span>
              {f.required ? <Badge tone="accent">required</Badge> : null}
            </button>
          ))}
          {!(d.files || []).length ? <div className="sm:col-span-2"><EmptyState title="No deployment files" hint="The deployment package has not been generated yet." /></div> : null}
        </div>
      </Card>
      {file ? (
        <Drawer title={file.path} onClose={() => setFile(null)} width="680px">
          {file.loading ? <LoadingState rows={6} /> : null}
          {file.error ? <ErrorState message={file.error} /> : null}
          {file.content != null ? <pre className="doc-view">{file.content}</pre> : null}
        </Drawer>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------- project lifecycle / quality */
function ProjectLifecyclePanel({ projectId, project, tasks, agents, catalogue, onChanged }: {
  projectId: string; project: any; tasks: any[]; agents: any[]; catalogue: any[]; onChanged: () => void;
}) {
  const history = useLive(["phase-history", projectId], () => getPhaseHistory(projectId).catch(() => []), 8000);
  const evidence = useLive(["project-evidence", projectId], () => getProjectEvidence(projectId).catch(() => []), 10000);
  const gatesAll = useLive(
    ["project-lifecycle-gates", projectId, catalogue.length],
    () => Promise.all(catalogue.map((phase) => getPhaseQualityGates(projectId, phase.phase_number)
      .then((res: any) => ({ phase_number: phase.phase_number, ...res }))
      .catch(() => null))),
    15000,
    { enabled: catalogue.length > 0 },
  );
  const [busy, setBusy] = useState(false);
  const [confirmComplete, setConfirmComplete] = useState<any>(null);
  const [detailKey, setDetailKey] = useState<string | null>(null);

  if (!catalogue.length) {
    return (
      <Card>
        <CardHeader eyebrow="Lifecycle" title="Eight-phase lifecycle" />
        <div className="p-4">
          <EmptyState title="Lifecycle catalogue unavailable" hint="The backend phase catalogue could not be loaded." />
        </div>
      </Card>
    );
  }

  const availableActions: string[] = project.available_actions || [];
  const phaseHistory: any[] = Array.isArray(history.data) ? history.data : [];
  const evidenceList: any[] = Array.isArray(evidence.data) ? evidence.data : [];
  const agentById = Object.fromEntries(agents.map((a) => [a.id, a]));
  const gateListByPhase = new Map<number, any[]>();
  for (const row of (gatesAll.data || []) as any[]) {
    if (row) gateListByPhase.set(row.phase_number, row.gates || []);
  }
  const phaseRowByNumber = new Map<number, any>();
  for (const row of project.phases || []) phaseRowByNumber.set(row.phase_number, row);
  const activeKey = catalogue.find((phase) => phase.key === project.status)?.key || null;
  const selectedPhase = catalogue.find((phase) => phase.key === detailKey) || null;

  function startActionFor(phaseNumber: number, key: string) {
    return availableActions.includes(`phase_start:${phaseNumber}:${key}`);
  }
  function completeActionFor(phaseNumber: number, key: string) {
    return availableActions.includes(`phase_complete:${phaseNumber}:${key}`);
  }
  async function runPhase(action: "start" | "complete", phaseNumber: number) {
    setBusy(true);
    try {
      if (action === "start") {
        const result: any = await startPhase(projectId, phaseNumber);
        toast.success(`Phase ${phaseNumber} started at ${String(result.commit_sha || "").slice(0, 7)}`);
      } else {
        await completePhase(projectId, phaseNumber);
        toast.success(`Phase ${phaseNumber} completed. Start the next phase explicitly when ready.`);
      }
      history.refetch(); evidence.refetch(); gatesAll.refetch(); onChanged();
    } catch (error: any) {
      toast.error(error.message || "Phase action failed");
    } finally { setBusy(false); }
  }

  const items: PhaseTimelineItem[] = catalogue.map((phase) => {
    const phaseTasks = tasks.filter((t) => t.phase === phase.key);
    const phaseRow = phaseRowByNumber.get(phase.phase_number);
    const gates = gateListByPhase.get(phase.phase_number);
    const failed = (gates || []).filter((g) => g.status === "fail" && g.applicable !== false).map((g) => g.key);
    const phaseEvidence = evidenceList.filter((row) => row.phase_number === phase.phase_number);
    const state = phaseState({ phaseKey: phase.key, phaseNumber: phase.phase_number, project, history: phaseHistory });
    const startEvents = phaseHistory.filter((h) => h.event_type === "phase.started" && (h.phase_key === phase.key || h.phase_number === phase.phase_number));
    const completeEvents = phaseHistory.filter((h) => h.event_type === "phase.completed" && (h.phase_key === phase.key || h.phase_number === phase.phase_number));
    const assignedAgents = [...new Set(phaseTasks.map((t) => agentById[t.assigned_agent_id]?.name).filter(Boolean))] as string[];
    const canStart = startActionFor(phase.phase_number, phase.key);
    const canComplete = completeActionFor(phase.phase_number, phase.key);
    const blockedByGates = canComplete && gates !== undefined && failed.length > 0;
    return {
      phase_number: phase.phase_number,
      key: phase.key,
      label: phase.label,
      description: phase.description,
      state,
      agents: assignedAgents.length
        ? assignedAgents
        : [...new Set((phase.task_templates || []).map((tpl: any) => tpl.agent).filter(Boolean))] as string[],
      taskCount: {
        total: phaseTasks.length,
        completed: phaseTasks.filter((t) => t.status === "completed").length,
        failed: phaseTasks.filter((t) => ["failed", "cancelled"].includes(t.status)).length,
        blocked: phaseTasks.filter((t) => t.status === "blocked").length,
      },
      started_at: phaseRow?.started_at || startEvents[startEvents.length - 1]?.created_at || null,
      completed_at: phaseRow?.completed_at || completeEvents[completeEvents.length - 1]?.created_at || null,
      requirements: phaseRow?.requirements || [],
      acceptance: phaseRow?.acceptance_criteria || [],
      gateSummary: gates ? { ok: failed.length === 0, failed } : null,
      evidence: phaseEvidence.length ? (phaseEvidence.some((row) => row.valid) ? "valid" : "invalid") : null,
      actions: (
        <>
          {canStart ? (
            <Button size="sm" variant="signal" loading={busy} onClick={() => runPhase("start", phase.phase_number)}>
              <Play size={12} />Start phase {phase.phase_number}
            </Button>
          ) : null}
          {canComplete ? (
            <Button size="sm" variant="outline" disabled={busy || blockedByGates}
              title={blockedByGates ? "Mandatory quality gates have failed" : undefined}
              onClick={() => setConfirmComplete({ phase_number: phase.phase_number, key: phase.key, label: phase.label })}>
              <CheckCircle2 size={12} />Complete phase {phase.phase_number}
            </Button>
          ) : null}
          <Button size="sm" variant="ghost" onClick={() => setDetailKey(phase.key)}>
            View details
          </Button>
        </>
      ),
    };
  });

  return (
    <Card>
      <CardHeader eyebrow="Manual lifecycle control" title="Eight-phase lifecycle"
        subtitle="Phases never advance automatically. Start each phase explicitly; the backend blocks completion while mandatory quality gates fail."
        action={<Button size="sm" variant="ghost" asChild><Link to={`/lifecycle`}>Open Lifecycle Management</Link></Button>} />
      <PhaseTimeline items={items} activeKey={activeKey} onSelect={setDetailKey} />

      {selectedPhase ? (
        <PhaseDetailDrawer projectId={projectId} phase={selectedPhase} project={project} tasks={tasks} agents={agents}
          gates={gateListByPhase.get(selectedPhase.phase_number) || []} evidence={evidenceList}
          onClose={() => setDetailKey(null)} />
      ) : null}

      {confirmComplete ? (
        <Modal title={`Complete phase ${confirmComplete.phase_number}?`} onClose={() => setConfirmComplete(null)}
          footer={<>
            <Button size="sm" variant="outline" onClick={() => setConfirmComplete(null)} disabled={busy}>Cancel</Button>
            <Button size="sm" variant="signal" loading={busy}
              onClick={async () => { const target = confirmComplete; setConfirmComplete(null); await runPhase("complete", target.phase_number); }}>
              <CheckCircle2 size={12} />Complete phase {confirmComplete.phase_number}
            </Button>
          </>}>
          <p className="m-0 text-[12px] leading-relaxed text-muted">
            Complete <strong>{confirmComplete.label}</strong>? The backend re-checks mandatory quality gates before recording completion.
            The next phase will not start automatically.
          </p>
        </Modal>
      ) : null}
    </Card>
  );
}

function PhaseDetailDrawer({ projectId, phase, project, tasks, agents, gates, evidence, onClose }: {
  projectId: string; phase: any; project: any; tasks: any[]; agents: any[];
  gates: any[]; evidence: any[]; onClose: () => void;
}) {
  const report = useLive(["phase-completion-report", projectId, phase.phase_number],
    () => getPhaseCompletionReport(projectId, phase.phase_number).catch(() => null), 15000);
  const phaseHistory = useLive(["phase-history", projectId], () => getPhaseHistory(projectId).catch(() => []), 8000);
  const phaseRow = (project.phases || []).find((row: any) => row.phase_number === phase.phase_number) || {};
  const phaseTasks = tasks.filter((t) => t.phase === phase.key);
  const phaseEvidence = evidence.filter((row) => row.phase_number === phase.phase_number);
  const agentById = Object.fromEntries(agents.map((a) => [a.id, a]));
  const state = phaseState({ phaseKey: phase.key, phaseNumber: phase.phase_number, project, history: phaseHistory.data || [] });
  const reportData: any = report.data;
  return (
    <Drawer title={`Phase ${phase.phase_number} · ${phase.label}`}
      subtitle={<span className="flex flex-wrap items-center gap-2"><StatusBadge status={state} />{phase.key ? <Badge>{phase.key}</Badge> : null}</span>}
      onClose={onClose} width="720px">
      <div className="space-y-5">
        {phase.description ? <p className="m-0 text-[11.5px] leading-relaxed text-muted">{phase.description}</p> : null}
        <KV columns={2} rows={[
          ["Started", fmtTime(phaseRow.started_at)],
          ["Completed", fmtTime(phaseRow.completed_at)],
          ["Progress", `${phaseRow.progress_pct ?? 0}%`],
          ["Tasks", `${phaseTasks.filter((t) => t.status === "completed").length}/${phaseTasks.length} completed`],
          ["Assigned agents", phaseTasks.length
            ? [...new Set(phaseTasks.map((t) => agentById[t.assigned_agent_id]?.name).filter(Boolean))].join(", ") || "—"
            : "—"],
        ]} />
        <div>
          <div className="eyebrow mb-1.5">Related tasks</div>
          {phaseTasks.length ? (
            <div className="divide-y divide-line border border-line">
              {phaseTasks.map((t) => (
                <div key={t.id} className="flex flex-wrap items-center gap-2 px-2.5 py-2">
                  <span className="font-mono text-[10px] text-faint">{t.task_key}</span>
                  <span className="min-w-0 flex-1 truncate text-[11px]">{t.title}</span>
                  <span className="text-[10px] text-muted">{agentById[t.assigned_agent_id]?.name || "Unassigned"}</span>
                  <StatusBadge status={t.status} />
                </div>
              ))}
            </div>
          ) : <span className="text-[11px] text-faint">No tasks created for this phase yet.</span>}
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <div className="eyebrow mb-1.5">Requirements</div>
            {(phaseRow.requirements || []).length
              ? <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">{phaseRow.requirements.slice(0, 12).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
              : <span className="text-[11px] text-faint">No extracted requirements.</span>}
          </div>
          <div>
            <div className="eyebrow mb-1.5">Required deliverables</div>
            {(phase.required_deliverables || []).length
              ? <ul className="m-0 list-disc space-y-0.5 pl-4 text-[11px] text-muted">{phase.required_deliverables.slice(0, 10).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
              : <span className="text-[11px] text-faint">No required deliverables listed.</span>}
          </div>
        </div>
        <div>
          <div className="eyebrow mb-2">Quality gate results</div>
          {gates.length ? (
            <div className="grid gap-3">
              {gates.map((gate) => <QualityGateCard key={gate.key} gate={gate} />)}
            </div>
          ) : <span className="text-[11px] text-faint">No quality gate results reported for this phase.</span>}
        </div>
        <div>
          <div className="eyebrow mb-2">Completion evidence ({phaseEvidence.length})</div>
          <EvidenceViewer records={phaseEvidence} />
        </div>
        <div>
          <div className="eyebrow mb-2">Completion report</div>
          {report.isLoading && !reportData ? <LoadingState rows={3} /> : null}
          {reportData ? (
            <pre className="doc-view max-h-[240px]">{JSON.stringify(reportData, null, 2)}</pre>
          ) : !report.isLoading ? <span className="text-[11px] text-faint">No completion report reported yet.</span> : null}
        </div>
      </div>
    </Drawer>
  );
}

function ProjectQualityPanel({ projectId, catalogue, activePhase }: {
  projectId: string; catalogue: any[]; activePhase: number;
}) {
  const [phase, setPhase] = useState<number>(activePhase);
  useEffect(() => { setPhase(activePhase); }, [activePhase]);
  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3 p-4">
          <div>
            <div className="eyebrow">Quality gates</div>
            <p className="m-0 mt-1 text-[11px] text-muted">Select a phase to inspect backend-computed quality gates and evidence.</p>
          </div>
          <PhaseSelector phases={catalogue} value={phase} onChange={setPhase} />
        </div>
      </Card>
      <QualityEvidencePanel projectId={projectId} phaseNumber={phase} />
    </div>
  );
}

function ProjectEvidencePanel({ projectId, catalogue }: { projectId: string; catalogue: any[] }) {
  const evidence = useLive(["project-evidence", projectId], () => getProjectEvidence(projectId).catch(() => []), 10000);
  const [phase, setPhase] = useState<number | "all">("all");
  const records: any[] = Array.isArray(evidence.data) ? evidence.data : [];
  const filtered = phase === "all" ? records : records.filter((row) => row.phase_number === phase);
  return (
    <Card>
      <CardHeader eyebrow="Quality evidence" title={`Completion evidence (${filtered.length})`}
        subtitle="Recorded evidence with reviewer identity, execution references, commit SHA and verification levels."
        action={<select value={phase} onChange={(event) => setPhase(event.target.value === "all" ? "all" : Number(event.target.value))}
          aria-label="Filter evidence by phase" className="h-8 border border-line-strong bg-surface px-2 text-[11.5px]">
          <option value="all">All phases</option>
          {(catalogue.length ? catalogue : Array.from({ length: 8 }, (_, i) => ({ phase_number: i + 1, label: `Phase ${i + 1}` }))).map((item: any) => (
            <option key={item.phase_number} value={item.phase_number}>Phase {item.phase_number} · {item.label}</option>
          ))}
        </select>} />
      <div className="p-4">
        {evidence.isLoading && !evidence.data ? <LoadingState rows={4} /> : null}
        {evidence.error && !evidence.data ? <ErrorState message={(evidence.error as Error).message} onRetry={() => evidence.refetch()} /> : null}
        {evidence.data ? <EvidenceViewer records={filtered} /> : null}
      </div>
    </Card>
  );
}

function ProjectRepositoryPanel({ projectId, catalogue, activePhase }: {
  projectId: string; catalogue: any[]; activePhase: number;
}) {
  const [phase, setPhase] = useState<number>(activePhase);
  useEffect(() => { setPhase(activePhase); }, [activePhase]);
  const verification = useLive(
    ["project-repository-verification", projectId, phase],
    () => getRepositoryVerification(projectId, phase).catch((err: any) => { throw err; }),
    12000,
  );
  return (
    <Card>
      <CardHeader eyebrow="Phase 7 + 7.1" title="Repository verification"
        subtitle="Read-only verification of repository identity, pinned commit, Git changes, deliverables and requirement traceability."
        action={<PhaseSelector phases={catalogue} value={phase} onChange={setPhase} />} />
      <div className="p-4">
        <RepositoryStatusPanel snapshot={verification.data} loading={verification.isLoading}
          error={(verification.error as Error)?.message} onRetry={() => verification.refetch()} />
      </div>
    </Card>
  );
}

function BranchPanel({ projectId, onChanged }: { projectId: string; onChanged: () => void }) {
  const branches = useLive(["project-branches", projectId], () => getProjectBranches(projectId).catch(() => null), 10000);
  const status = useLive(["project-git-status", projectId], () => getProjectGitStatus(projectId).catch(() => null), 10000);
  const [newBranch, setNewBranch] = useState("");
  const [busy, setBusy] = useState(false);
  const b: any = branches.data;
  const s: any = status.data;

  async function switchBranch(branch: string) {
    setBusy(true);
    try {
      await switchProjectBranch(projectId, branch);
      toast.success(`Switched to ${branch}`);
      branches.refetch(); status.refetch(); onChanged();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  async function createBranch() {
    if (!newBranch.trim()) return;
    setBusy(true);
    try {
      await createProjectBranch(projectId, newBranch.trim());
      toast.success(`Created ${newBranch}`);
      setNewBranch("");
      branches.refetch(); status.refetch(); onChanged();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  async function fetchAll() {
    setBusy(true);
    try {
      await fetchProjectBranches(projectId);
      toast.success("Fetched");
      branches.refetch(); status.refetch();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  if (!b) return null;
  return (
    <Card>
      <CardHeader eyebrow="Git" title="Branch management"
        action={<Button size="sm" onClick={fetchAll} loading={busy}><RefreshCw size={12} />Fetch</Button>} />
      <div className="space-y-3 p-4">
        <KV rows={[
          ["Repository", b.repository_name || s?.repository_url || "—"],
          ["Current branch", b.current_branch || "—"],
          ["Default branch", b.default_branch || "—"],
          ["Working tree", s?.status?.clean ? "clean" : `${s?.status?.uncommitted_count ?? 0} uncommitted`],
          ["Latest commit", s?.latest_commit ? `${s.latest_commit.sha} · ${s.latest_commit.message}` : "—"],
        ]} />
        <div className="flex flex-wrap items-center gap-2">
          <select value={b.current_branch || ""} onChange={(e) => switchBranch(e.target.value)}
            className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" disabled={busy}>
            {(b.local_branches || []).map((br: string) => <option key={br} value={br}>{br}</option>)}
          </select>
          <span className="text-[10.5px] text-faint">local branches: {(b.local_branches || []).length}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input value={newBranch} onChange={(e) => setNewBranch(e.target.value)} placeholder="new-branch-name"
            className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" />
          <Button className="h-8" size="sm" onClick={createBranch} loading={busy}>Create branch</Button>
        </div>
        {!s?.status?.clean ? (
          <p className="m-0 text-[11px] text-amber">Uncommitted changes present. Commit or stash before switching.</p>
        ) : null}
      </div>
    </Card>
  );
}
