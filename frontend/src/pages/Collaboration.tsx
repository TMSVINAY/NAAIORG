import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  AlertTriangle, CheckCircle2, FileText, Gavel, HelpCircle, Layers, MessagesSquare, Plus, RefreshCw,
} from "lucide-react";
import { toast } from "sonner";
import {
  getAgents, getDecisionCentre, getDecisions, getDeliverables, getDepartments, getDocumentContent,
  getProjects, getQuestions, getTasks, resolveOpenQuestions,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtDuration, fmtTime } from "../lib/utils";
import {
  Badge, Button, Card, CardHeader, DataTable, Drawer, EmptyState, ErrorState, FilterDropdown, KV,
  LoadingState, Modal, PageHeader, SearchBar, Stat, StatusBadge, Tabs,
} from "../components/ui";
import { DecisionCard } from "../components/cards";
import { TaskDrawer } from "../components/TaskDrawer";

/* --------------------------------------------------------------- discussion */
export function DiscussionCentre() {
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 8000);
  const questions = useLive(["questions"], () => getQuestions().catch(() => []), 6000);
  const decisions = useLive(["decisions", 20], () => getDecisions({ limit: 20 }).catch(() => []), 6000);
  const [query, setQuery] = useState("");

  const list = ((projects.data || []) as any[]).filter((p) => !query || p.name.toLowerCase().includes(query.toLowerCase()));
  const open = ((questions.data || []) as any[]).filter((q) => q.status === "open");

  if (projects.isLoading && !projects.data) return <LoadingState rows={6} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Organisation / conversation" title="Discussion centre"
        description="Every project shares one discussion room. Questions, answers and decisions stay in a single auditable thread."
        actions={<SearchBar value={query} onChange={setQuery} placeholder="Find a project…" className="w-[220px]" />} />

      {projects.error ? <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} /> : null}

      <div className="grid gap-4 xl:grid-cols-3">
        <Card>
          <CardHeader eyebrow={`Rooms · ${list.length}`} title="Project discussions" />
          <div className="divide-y divide-line">
            {list.map((p) => (
              <Link key={p.id} to={`/projects/${p.id}#discussion`} className="flex items-center gap-2 px-4 py-2.5 hover:bg-inset/60">
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[11.5px] font-medium">{p.name}</div>
                  <div className="font-mono text-[9.5px] text-faint">{p.tasks_completed || 0}/{p.tasks_total || 0} tasks · {fmtTime(p.updated_at)}</div>
                </div>
                <StatusBadge status={p.effective_status || p.status} />
              </Link>
            ))}
            {!list.length ? <EmptyState icon={<MessagesSquare size={15} />} title="No projects found" /> : null}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow={`Open · ${open.length}`} title="Unresolved questions" />
          <div className="max-h-[420px] overflow-auto px-4 py-1">
            {open.slice(0, 20).map((q) => (
              <div key={q.id} className="border-b border-line py-2.5 last:border-0">
                <div className="text-[11.5px] font-medium leading-snug">{q.question}</div>
                <div className="mt-1 font-mono text-[9.5px] text-faint">{q.context || "no context"} · {fmtTime(q.created_at)}</div>
              </div>
            ))}
            {!open.length ? <EmptyState icon={<CheckCircle2 size={15} />} title="No open questions" /> : null}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow="Executive" title="Recent decisions" action={<Link to="/decisions" className="text-[10.5px] text-muted hover:text-ink">All</Link>} />
          <div className="px-4 py-1">
            {(decisions.data || []).slice(0, 5).map((d: any) => <DecisionCard key={d.id} decision={d} />)}
            {!(decisions.data || []).length ? <EmptyState icon={<Gavel size={15} />} title="No decisions yet" /> : null}
          </div>
        </Card>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- decisions */
function ExecutiveStatus({ title, subtitle, info, owner }: { title: string; subtitle: string; info: any; owner: boolean }) {
  return (
    <Card>
      <CardHeader eyebrow={owner ? "Decision owner" : "Fallback"} title={title} subtitle={subtitle} />
      <div className="space-y-3 p-4">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <div className="truncate text-[12px] font-semibold">{info?.name || "Not configured"}</div>
            <div className="truncate text-[10px] text-faint">{info?.designation || info?.agent_key || ""}</div>
          </div>
          <StatusBadge status={info?.status || "not configured"} />
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-muted">
          <span>Available: {info?.available ? "yes" : "no"}</span>
          <span>Owner: {owner ? "yes" : "fallback"}</span>
          {info?.last_activity_at ? <span>Active {fmtTime(info.last_activity_at)}</span> : null}
        </div>
        {info?.last_action ? <p className="m-0 text-[10.5px] leading-relaxed text-muted">{info.last_action}</p> : null}
        {!info?.available ? <p className="m-0 text-[10.5px] leading-relaxed text-amber">Routine decisions are delegated to the Deputy CTO while unavailable.</p> : null}
      </div>
    </Card>
  );
}

export function DecisionCentre() {
  const [projectId, setProjectId] = useState("");
  const [department, setDepartment] = useState("");
  const [category, setCategory] = useState("");
  const [status, setStatus] = useState("");
  const [tab, setTab] = useState("questions");
  const [resolving, setResolving] = useState(false);
  const [selectedDecision, setSelectedDecision] = useState<any>(null);

  const params: Record<string, string> = {};
  if (projectId) params.project_id = projectId;
  if (department) params.department = department;
  if (category) params.category = category;
  if (status) params.status = status;

  const centre = useLive(["decision-centre", params], () => getDecisionCentre(params).catch(() => null), 6000);
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 15000);
  const departments = useLive(["departments"], () => getDepartments().catch(() => []), 30000);

  const data: any = centre.data || {};
  const counts = data.counts || {};
  const execution = data.autonomous_execution || {};
  const history: any[] = data.history || [];
  const pending: any[] = data.pending_questions || [];
  const escalated: any[] = data.escalated_technical_issues || [];
  const conflicts: any[] = data.conflicting_decisions || [];
  const byExecutive: any[] = data.decisions_by_executive || [];
  const owner = data.current_decision_owner === "cto" ? "CTO" : "Deputy CTO (AI Approval Manager)";
  const health = counts.escalated > 0 || counts.conflicting > 0 ? "pending" : execution.failed_tasks > 0 ? "failed" : "healthy";

  async function resolveAll() {
    setResolving(true);
    try {
      const result: any = await resolveOpenQuestions(projectId || undefined);
      toast.success(`Resolved ${result?.resolved ?? 0} question(s)`);
      centre.refetch();
    } catch (e: any) { toast.error(e.message); }
    finally { setResolving(false); }
  }

  if (centre.isLoading && !centre.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Organisation / governance" title="AI Executive Decision Centre"
        description="Autonomous governance and the full decision record. No human approvals for routine work — only the CTO and Deputy CTO resolve."
        actions={<>
          <Button size="sm" onClick={() => centre.refetch()}><RefreshCw size={12} />Refresh</Button>
          <Button size="sm" variant="signal" loading={resolving} onClick={resolveAll}><Gavel size={12} />Resolve open questions</Button>
        </>} />

      {centre.error ? <ErrorState message={(centre.error as Error).message} onRetry={() => centre.refetch()} /> : null}

      <Card>
        <div className="flex flex-wrap items-center gap-2 p-3">
          <FilterDropdown label="Project" value={projectId} onChange={setProjectId}
            options={(projects.data || []).map((p: any) => ({ value: p.id, label: p.name }))} />
          <FilterDropdown label="Department" value={department} onChange={setDepartment}
            options={(departments.data || []).map((d: any) => ({ value: d.key || d.id, label: d.name }))} />
          <FilterDropdown label="Category" value={category} onChange={setCategory}
            options={["technical", "architecture", "question", "security", "scope", "deployment", "process", "financial", "destructive"].map((v) => ({ value: v, label: v }))} />
          <FilterDropdown label="Status" value={status} onChange={setStatus}
            options={["proposed", "accepted", "rejected", "superseded"].map((v) => ({ value: v, label: v }))} />
        </div>
      </Card>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Pending questions" value={counts.pending_questions ?? 0} icon={<HelpCircle size={14} />} tone={counts.pending_questions ? "warn" : undefined} />
        <Stat label="Auto-resolved" value={counts.auto_resolved_questions ?? 0} icon={<CheckCircle2 size={14} />} tone="ok" />
        <Stat label="Escalated" value={counts.escalated ?? 0} icon={<AlertTriangle size={14} />} tone={counts.escalated ? "warn" : undefined} />
        <Stat label="Conflicts" value={counts.conflicting ?? 0} icon={<Layers size={14} />} tone={counts.conflicting ? "danger" : undefined} />
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Proposed" value={counts.proposed ?? 0} icon={<Gavel size={14} />} />
        <Stat label="Accepted" value={counts.accepted ?? 0} icon={<CheckCircle2 size={14} />} tone="ok" />
        <Stat label="Rejected" value={counts.rejected ?? 0} />
        <Stat label="Avg resolution" value={fmtDuration(counts.avg_resolution_ms)} icon={<RefreshCw size={14} />} />
      </div>

      <div className="grid gap-4 xl:grid-cols-3">
        <ExecutiveStatus title="CTO" subtitle="Highest decision authority (L1)" info={data.cto} owner={data.current_decision_owner === "cto"} />
        <ExecutiveStatus title="AI Approval Manager" subtitle="Deputy CTO · routine decisions (L2)" info={data.approval_manager} owner={data.current_decision_owner === "approval-manager"} />
        <Card>
          <CardHeader eyebrow="Live" title="Current decision owner" action={<StatusBadge status={health} />} />
          <div className="space-y-3 p-4">
            <div className="text-[12px] font-semibold">{owner}</div>
            <div className="divide-y divide-line border border-line">
              {[
                ["Active projects", execution.active_projects ?? 0],
                ["Running agents", execution.running_agents ?? 0],
                ["Blocked tasks", execution.blocked_tasks ?? 0],
                ["Failed tasks", execution.failed_tasks ?? 0],
                ["Open questions", execution.open_questions ?? 0],
                ["Autonomy", execution.enabled ? "enabled" : "disabled"],
              ].map(([label, value]) => (
                <div key={String(label)} className="flex items-center justify-between px-2.5 py-1.5">
                  <span className="text-[10.5px] text-muted">{label}</span>
                  <span className="font-mono text-[10.5px]">{value}</span>
                </div>
              ))}
            </div>
          </div>
        </Card>
      </div>

      <Tabs active={tab} onChange={setTab} ariaLabel="Decision centre sections" tabs={[
        { key: "questions", label: `Pending questions (${pending.length})` },
        { key: "executive", label: `By executive (${byExecutive.length})` },
        { key: "conflicts", label: `Conflicts & escalations (${conflicts.length + escalated.length})` },
        { key: "history", label: `History (${history.length})` },
      ]} />

      {tab === "questions" ? (
        <Card>
          {pending.length ? (
            <DataTable rows={pending} rowKey={(q: any) => q.id} pageSize={12}
              empty={<EmptyState title="No open questions" />}
              columns={[
                { key: "question", label: "Question" },
                { key: "context", label: "Context", render: (q: any) => <span className="font-mono text-[10px] text-muted">{q.context || "—"}</span> },
                { key: "project_id", label: "Project", get: (q: any) => q.project_id,
                  render: (q: any) => (projects.data || []).find((p: any) => p.id === q.project_id)?.name || "—" },
                { key: "created_at", label: "Asked", get: (q: any) => q.created_at, render: (q: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{fmtTime(q.created_at)}</span> },
              ]} />
          ) : <EmptyState icon={<CheckCircle2 size={15} />} title="No open questions" hint="Every agent question has been resolved autonomously." />}
        </Card>
      ) : null}

      {tab === "executive" ? (
        <Card>
          <CardHeader title="Decisions by executive" subtitle="Final decisions recorded per authority." />
          <div className="divide-y divide-line">
            {byExecutive.map((row) => (
              <div key={row.decided_by} className="flex items-center justify-between px-4 py-3">
                <span className="text-[11.5px]">{row.decided_by}</span>
                <span className="font-mono text-[12px]">{row.count}</span>
              </div>
            ))}
            {!byExecutive.length ? <EmptyState title="No decisions recorded yet" /> : null}
          </div>
        </Card>
      ) : null}

      {tab === "conflicts" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card>
            <CardHeader title="Conflicting decisions" subtitle="Multiple active decisions in the same category." />
            <div className="px-4">
              {conflicts.map((c, i) => (
                <div key={`${c.project_id}-${c.kind}-${i}`} className="border-b border-line py-2.5 last:border-0">
                  <div className="text-[11.5px] font-medium">{c.kind} · {c.reason}</div>
                  <div className="mt-1 text-[10.5px] text-muted">{(c.decisions || []).map((d: any) => d.title).join(" | ")}</div>
                </div>
              ))}
              {!conflicts.length ? <EmptyState icon={<CheckCircle2 size={15} />} title="No conflicts detected" /> : null}
            </div>
          </Card>
          <Card>
            <CardHeader title="Escalated technical issues" subtitle="High-risk items owned by the CTO." />
            <div className="px-4">
              {escalated.map((item) => (
                <div key={item.id} className="border-b border-line py-2.5 last:border-0">
                  <div className="text-[11.5px] font-medium">{item.title || item.question || "Escalated item"}</div>
                  <div className="mt-1 font-mono text-[9.5px] text-faint">{item.kind ? `${item.kind} · ` : ""}{fmtTime(item.created_at)}</div>
                </div>
              ))}
              {!escalated.length ? <EmptyState icon={<CheckCircle2 size={15} />} title="Nothing escalated" /> : null}
            </div>
          </Card>
        </div>
      ) : null}

      {tab === "history" ? (
        <Card>
          <CardHeader eyebrow="Autonomous decision record" title="Decision history"
            subtitle="Click a decision to inspect its reasoning, impact and recorded evidence. Decisions are made by the AI executive team; no human approvals are pending." />
          <DataTable rows={history} rowKey={(d: any) => d.id} pageSize={15} onRow={setSelectedDecision}
            empty={<EmptyState title="No decision history" />}
            columns={[
              { key: "seq", label: "#", render: (d: any) => <span className="font-mono text-[10px] text-faint">#{d.seq}</span> },
              { key: "title", label: "Decision", get: (d: any) => d.title, render: (d: any) => (
                <div className="min-w-0 max-w-[260px]">
                  <strong className="text-[11.5px]">{d.title}</strong>
                  {d.selected_decision ? <div className="mt-0.5 line-clamp-1 text-[10.5px] text-muted">{d.selected_decision}</div> : null}
                </div>
              ) },
              { key: "kind", label: "Category", get: (d: any) => d.kind, render: (d: any) => <Badge>{d.kind}</Badge> },
              { key: "decided_by", label: "Owner", get: (d: any) => d.decided_by, render: (d: any) => d.decided_by || "—" },
              { key: "project_id", label: "Project", className: "hidden lg:table-cell", get: (d: any) => d.project_id,
                render: (d: any) => {
                  const project = (projects.data || []).find((p: any) => p.id === d.project_id);
                  return project ? <Link to={`/projects/${project.id}`} className="text-[11px] text-sky hover:underline">{project.name}</Link> : <span className="text-[10.5px] text-faint">—</span>;
                } },
              { key: "source_task_id", label: "Related task", className: "hidden xl:table-cell",
                render: (d: any) => <span className="font-mono text-[10px]">{d.source_task_id || "—"}</span> },
              { key: "status", label: "Status", render: (d: any) => <StatusBadge status={d.status} /> },
              { key: "rationale", label: "Reasoning", className: "hidden min-[1500px]:table-cell",
                render: (d: any) => <span className="line-clamp-2 block max-w-[240px] text-[10.5px] text-muted">{d.rationale || d.body || "—"}</span> },
              { key: "impact", label: "Impact", className: "hidden min-[1250px]:table-cell",
                render: (d: any) => {
                  const impact = typeof d.impact === "string" ? d.impact : d.impact ? JSON.stringify(d.impact) : d.risk_assessment ? JSON.stringify(d.risk_assessment) : "—";
                  return <span className="line-clamp-2 block max-w-[180px] text-[10.5px] text-muted">{impact}</span>;
                } },
              { key: "decided_at", label: "Timestamp", get: (d: any) => d.decided_at || d.created_at,
                render: (d: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{fmtTime(d.decided_at || d.created_at)}</span> },
            ]} />
        </Card>
      ) : null}

      {selectedDecision ? (
        <Drawer title={selectedDecision.title || "Decision"}
          subtitle={<span className="flex flex-wrap items-center gap-1.5"><Badge>{selectedDecision.kind || "decision"}</Badge><StatusBadge status={selectedDecision.status || "recorded"} /></span>}
          onClose={() => setSelectedDecision(null)} width="640px">
          <div className="space-y-5">
            <KV columns={2} rows={[
              ["Decision ID", <span className="font-mono text-[10.5px]">{selectedDecision.id}</span>],
              ["Category", selectedDecision.kind || "—"],
              ["Owner", selectedDecision.decided_by || "—"],
              ["Status", <StatusBadge status={selectedDecision.status || "recorded"} />],
              ["Related project", selectedDecision.project_id ? (
                <Link to={`/projects/${selectedDecision.project_id}`} className="text-sky hover:underline" onClick={() => setSelectedDecision(null)}>
                  {(projects.data || []).find((p: any) => p.id === selectedDecision.project_id)?.name || selectedDecision.project_id}
                </Link>
              ) : "—"],
              ["Related task", selectedDecision.source_task_id || "—"],
              ["Lifecycle phase", selectedDecision.phase || "—"],
              ["Decision owner / role", selectedDecision.decided_by_role || selectedDecision.authority || "AI executive team"],
              ["Impact", typeof selectedDecision.impact === "string" ? selectedDecision.impact : selectedDecision.impact ? JSON.stringify(selectedDecision.impact) : "—"],
              ["Confidence", selectedDecision.confidence != null ? `${Math.round(Number(selectedDecision.confidence) * (Number(selectedDecision.confidence) <= 1 ? 100 : 1))}%` : "—"],
              ["Decided at", fmtTime(selectedDecision.decided_at || selectedDecision.created_at)],
              ["Created at", fmtTime(selectedDecision.created_at)],
            ]} />
            {selectedDecision.selected_decision ? (
              <div>
                <div className="eyebrow mb-1">Selected decision</div>
                <p className="m-0 text-[12px] font-medium leading-relaxed">{selectedDecision.selected_decision}</p>
              </div>
            ) : null}
            <div>
              <div className="eyebrow mb-1">Reasoning summary</div>
              <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-muted">{selectedDecision.rationale || selectedDecision.body || "No reasoning summary recorded."}</p>
            </div>
            {selectedDecision.instructions ? (
              <div>
                <div className="eyebrow mb-1">Instructions</div>
                <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-muted">{selectedDecision.instructions}</p>
              </div>
            ) : null}
            <div>
              <div className="eyebrow mb-2">Evidence and recorded context</div>
              <pre className="doc-view max-h-[320px]">{JSON.stringify({
                rationale: selectedDecision.rationale,
                alternatives: selectedDecision.alternatives,
                risk_assessment: selectedDecision.risk_assessment,
                impact: selectedDecision.impact,
                confidence: selectedDecision.confidence,
                evidence: selectedDecision.evidence ?? selectedDecision.payload ?? null,
                project_id: selectedDecision.project_id,
                source_task_id: selectedDecision.source_task_id,
                phase: selectedDecision.phase,
              }, null, 2)}</pre>
            </div>
          </div>
        </Drawer>
      ) : null}
    </div>
  );
}

/* -------------------------------------------------------------------- tasks */
export function TasksCentre() {
  const tasks = useLive(["tasks"], () => getTasks().catch(() => []), 5000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const [status, setStatus] = useState("");
  const [selectedTask, setSelectedTask] = useState<any>(null);

  const rows = ((tasks.data || []) as any[]).filter((t) => !status || t.status === status);
  const names = Object.fromEntries(((agents.data || []) as any[]).map((a) => [a.id, a.name]));

  if (tasks.isLoading && !tasks.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow={`Workspace / queue · ${rows.length} shown`} title="Task board"
        description="Organisation-wide task state with assignment, attempts and the blocked/retry posture."
        actions={<FilterDropdown label="Status" value={status} onChange={setStatus}
          options={["backlog", "assigned", "in_progress", "under_review", "testing", "blocked", "completed", "failed"].map((s) => ({ value: s, label: s }))} />} />

      <Card>
        <DataTable rows={rows} rowKey={(t: any) => t.id} onRow={setSelectedTask} pageSize={20}
          empty={<EmptyState icon={<Layers size={15} />} title="No tasks" />}
          columns={[
            { key: "task_key", label: "Key", render: (t: any) => <span className="font-mono text-[10px] text-faint">{t.task_key}</span> },
            { key: "title", label: "Title" },
            { key: "phase", label: "Phase", render: (t: any) => <span className="text-[11px] text-muted">{t.phase}</span> },
            { key: "assigned_agent_id", label: "Agent", get: (t: any) => names[t.assigned_agent_id] || "", render: (t: any) => names[t.assigned_agent_id] || "—" },
            { key: "status", label: "Status", render: (t: any) => <StatusBadge status={t.status} /> },
            { key: "attempt_count", label: "Attempts", align: "right", render: (t: any) => <span className="font-mono">{t.attempt_count}/{t.max_attempts}</span> },
            { key: "updated_at", label: "Updated", get: (t: any) => t.updated_at, render: (t: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{fmtTime(t.updated_at)}</span> },
          ]} />
      </Card>
      {selectedTask ? <TaskDrawer taskId={selectedTask.id} onClose={() => setSelectedTask(null)} /> : null}
    </div>
  );
}

/* ------------------------------------------------------------ documentation */
const DOC_KINDS = ["prd", "architecture", "db_design", "api_spec", "test_report", "security_report", "deployment", "release_notes"];

export function DocumentationCentre() {
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 10000);
  const [projectId, setProjectId] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const nav = useNavigate();
  const list: any[] = projects.data || [];
  const selected = list.find((p) => p.id === projectId) || list[0];
  const deliverables = useLive(
    ["project-deliverables", selected?.id],
    () => (selected ? getDeliverables(selected.id).catch(() => ({ deliverables: [], documents: [] })) : Promise.resolve({ deliverables: [], documents: [] })),
    8000,
    { enabled: !!selected },
  );

  if (projects.isLoading && !projects.data) return <LoadingState rows={6} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Delivery / knowledge" title="Documentation"
        description="Persisted project artefacts — no generated placeholders."
        actions={<FilterDropdown label="Project" value={selected?.id || ""} onChange={setProjectId}
          options={list.map((p) => ({ value: p.id, label: p.name }))} />} />

      {!selected ? (
        <EmptyState icon={<FileText size={16} />} title="No projects yet"
          action={<Button variant="signal" onClick={() => nav("/new-project")}><Plus size={13} />Create project</Button>} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {DOC_KINDS.map((kind) => {
            const items = ((deliverables.data?.deliverables || []) as any[]).filter((d) => d.kind === kind);
            return (
              <Card key={kind}>
                <CardHeader eyebrow={kind.replace(/_/g, " ")} title={kind.replace(/_/g, " ")}
                  action={<Badge tone={items.length ? "ok" : "neutral"}>{items.length ? `${items.length} files` : "pending"}</Badge>} />
                {items.length ? (
                  <div className="divide-y divide-line">
                    {items.map((d) => (
                      <button key={d.id} onClick={() => setPreview(d.path)}
                        className="flex w-full items-center gap-2 px-4 py-2.5 text-left text-[11.5px] hover:text-signal">
                        <FileText size={13} className="shrink-0 text-faint" />
                        <span className="min-w-0 flex-1 truncate">{d.title || d.path.split("/").pop()}</span>
                        <span className="shrink-0 font-mono text-[9.5px] text-faint">{fmtTime(d.created_at)}</span>
                      </button>
                    ))}
                  </div>
                ) : <EmptyState title="Not produced yet" />}
              </Card>
            );
          })}
        </div>
      )}

      {preview && selected ? <DocPreview projectId={selected.id} path={preview} onClose={() => setPreview(null)} /> : null}
    </div>
  );
}

function DocPreview({ projectId, path, onClose }: { projectId: string; path: string; onClose: () => void }) {
  const [state, setState] = useState<{ loading: boolean; content: any; error: string | null }>({ loading: true, content: null, error: null });
  useEffect(() => {
    setState({ loading: true, content: null, error: null });
    getDocumentContent(projectId, path)
      .then((content) => setState({ loading: false, content, error: null }))
      .catch((e: any) => setState({ loading: false, content: null, error: e.message }));
  }, [projectId, path]);
  return (
    <Modal title={path} onClose={onClose} wide>
      {state.error ? <ErrorState message={state.error} /> : null}
      {!state.error && state.loading ? <LoadingState rows={5} /> : null}
      {state.content != null ? <pre className="doc-view">{typeof state.content === "string" ? state.content : JSON.stringify(state.content, null, 2)}</pre> : null}
    </Modal>
  );
}
