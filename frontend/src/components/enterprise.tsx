import * as React from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle, Check, Copy, FileText, GitBranch, ListChecks, RefreshCw, ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";
import {
  Badge, Button, Card, CardHeader, EmptyState, ErrorState, KV, LoadingState, ProgressBar,
  Stat, StatusBadge,
} from "./ui";
import { cn, fmtTime, statusLabel, timeAgo } from "../lib/utils";
import {
  QUALITY_GATES, gatePresentation, verificationExplanation, verificationPresentation,
} from "../utils/status.js";

/* ------------------------------------------------------------- primitives */
export function MetricCard(props: React.ComponentProps<typeof Stat>) {
  return <Stat {...props} />;
}

export function FilterPanel({ children, summary }: { children: React.ReactNode; summary?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2 border border-line bg-surface p-3"
      role="group" aria-label="Filters">
      {children}
      {summary ? <span className="ml-auto font-mono text-[10.5px] text-faint">{summary}</span> : null}
    </div>
  );
}

export function CopyButton({ value, label = "Copy", showLabel = false, className }: {
  value?: string | null; label?: string; showLabel?: boolean; className?: string;
}) {
  const [copied, setCopied] = React.useState(false);
  if (!value) return null;
  async function copy() {
    try {
      await navigator.clipboard.writeText(String(value));
      setCopied(true);
      toast.success(`${label} copied`);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Could not copy to clipboard");
    }
  }
  return (
    <button type="button" onClick={copy} aria-label={`${label}: ${value}`} title={label}
      className={cn("inline-flex shrink-0 items-center gap-1 text-faint hover:text-ink", className)}>
      {copied ? <Check size={12} /> : <Copy size={12} />}
      {showLabel ? <span className="text-[10px]">{copied ? "Copied" : label}</span> : null}
    </button>
  );
}

function redactUrl(url?: string | null) {
  if (!url) return null;
  return String(url).replace(/\/\/[^/@]*@/, "//");
}

/* ------------------------------------------------------------------- task */
export function TaskCard({ task, agentName, department, execution, onOpen }: {
  task: any; agentName?: string; department?: string; execution?: any;
  onOpen?: (task: any) => void;
}) {
  return (
    <button type="button" onClick={() => onOpen?.(task)}
      className="group w-full border border-line bg-surface p-2.5 text-left transition-colors hover:border-line-strong hover:bg-panel">
      <div className="flex items-center gap-2">
        <span className="font-mono text-[9.5px] text-faint">{task.task_key}</span>
        <span className="ml-auto"><StatusBadge status={task.priority || "medium"} /></span>
      </div>
      <div className="mt-1 line-clamp-2 text-[11.5px] font-medium leading-snug">{task.title}</div>
      {task.description ? (
        <p className="m-0 mt-1 line-clamp-2 text-[10px] leading-relaxed text-muted">{task.description}</p>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <StatusBadge status={task.status} />
        {execution ? (
          <Badge tone="neutral">{statusLabel(execution.state || execution.status)}</Badge>
        ) : null}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 font-mono text-[9.5px] text-faint">
        {agentName ? <span>{agentName}</span> : <span>Unassigned</span>}
        {department ? <span>· {department}</span> : null}
        {task.phase ? <span>· {task.phase}</span> : null}
        <span className="ml-auto">{timeAgo(task.updated_at || task.created_at)}</span>
      </div>
    </button>
  );
}

/* ------------------------------------------------------------------ phase */
export type PhaseTimelineItem = {
  phase_number: number;
  key: string;
  label: string;
  description?: string;
  state: string;
  agents?: string[];
  taskCount?: { total: number; completed: number; failed: number; blocked: number };
  started_at?: number | null;
  completed_at?: number | null;
  requirements?: string[];
  acceptance?: string[];
  gateSummary?: { ok: boolean; failed: string[] } | null;
  evidence?: string | null;
  actions?: React.ReactNode;
};

const PHASE_TONE: Record<string, "ok" | "info" | "neutral" | "danger" | "warn"> = {
  completed: "ok", in_progress: "info", planned: "neutral", blocked: "danger", failed: "danger",
};

export function PhaseTimeline({ items, activeKey, onSelect }: {
  items: PhaseTimelineItem[];
  activeKey?: string | null;
  onSelect?: (key: string) => void;
}) {
  if (!items.length) return <EmptyState title="No lifecycle phases available" />;
  return (
    <ol className="m-0 list-none space-y-0 p-0">
      {items.map((item, index) => {
        const active = activeKey === item.key;
        const state = item.state || "planned";
        const tone = PHASE_TONE[state] || "neutral";
        return (
          <li key={item.key} className="relative">
            {index < items.length - 1 ? (
              <span className="absolute left-[19px] top-10 bottom-0 w-px bg-line" aria-hidden />
            ) : null}
            <div className={cn("relative border-b border-line p-4 last:border-0", active && "bg-inset/40")}
              aria-current={active ? "step" : undefined}>
              <div className="flex flex-wrap items-start gap-3">
                <span className={cn(
                  "z-[1] grid h-8 w-8 shrink-0 place-items-center rounded-full border font-mono text-[11px]",
                  state === "completed" ? "border-forest bg-forest-soft text-forest"
                    : state === "in_progress" ? "border-sky bg-sky-soft text-sky"
                      : "border-line bg-paper text-faint",
                )}>
                  {String(item.phase_number).padStart(2, "0")}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <button type="button" onClick={() => onSelect?.(item.key)}
                      className="text-left text-[12.5px] font-semibold hover:text-signal">
                      {item.label}
                    </button>
                    <Badge tone={tone} dot>{statusLabel(state)}</Badge>
                    {item.gateSummary ? (
                      <Badge tone={item.gateSummary.ok ? "ok" : "danger"}>
                        {item.gateSummary.ok ? "Gates passed" : `${item.gateSummary.failed.length} gate(s) failed`}
                      </Badge>
                    ) : null}
                  </div>
                  {item.description ? (
                    <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted">{item.description}</p>
                  ) : null}
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-faint">
                    {item.agents?.length ? (
                      <span>Agents: {item.agents.slice(0, 4).join(", ")}{item.agents.length > 4 ? ` +${item.agents.length - 4}` : ""}</span>
                    ) : <span>No agents assigned in this phase</span>}
                    {item.taskCount ? (
                      <span className="font-mono">
                        {item.taskCount.completed}/{item.taskCount.total} tasks
                        {item.taskCount.failed ? ` · ${item.taskCount.failed} failed` : ""}
                        {item.taskCount.blocked ? ` · ${item.taskCount.blocked} blocked` : ""}
                      </span>
                    ) : null}
                    {item.requirements?.length ? <span>{item.requirements.length} requirement(s)</span> : null}
                    {item.evidence ? (
                      <span>Evidence: {item.evidence}</span>
                    ) : null}
                  </div>
                  {item.started_at || item.completed_at ? (
                    <div className="mt-1 font-mono text-[9.5px] text-faint">
                      started {fmtTime(item.started_at)} · completed {fmtTime(item.completed_at)}
                    </div>
                  ) : null}
                  {item.gateSummary && !item.gateSummary.ok ? (
                    <div className="mt-1 text-[10.5px] text-rose">
                      Blocking gates: {item.gateSummary.failed.join(", ")}
                    </div>
                  ) : null}
                </div>
                {item.actions ? <div className="flex flex-wrap items-center gap-2">{item.actions}</div> : null}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/* ------------------------------------------------------------ quality gate */
export function QualityGateCard({ gate }: { gate: any }) {
  const meta = QUALITY_GATES.find((g) => g.key === gate?.key) || {
    key: gate?.key, label: statusLabel(gate?.key || "gate"),
  };
  const presentation = gatePresentation(gate);
  const coverage = gate?.coverage;
  return (
    <Card className={cn("p-4", presentation.applicable === false && "bg-paper")}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h4 className="text-[12.5px] font-semibold">{meta.label}</h4>
          <div className="mt-0.5 font-mono text-[9.5px] text-faint">{meta.key}</div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {presentation.applicable === false ? <Badge tone="neutral">not applicable</Badge> : null}
          <Badge tone={presentation.tone} dot>{presentation.label}</Badge>
        </div>
      </div>
      <p className="m-0 mt-2 break-words text-[11.5px] leading-relaxed text-muted">
        {gate?.details || (presentation.applicable === false
          ? "This gate does not apply to the current project configuration."
          : "No detail reported by the quality engine.")}
      </p>
      {gate?.verification_kind ? (
        <div className="mt-2 text-[10.5px] text-faint">Verification kind: <span className="font-mono text-muted">{gate.verification_kind}</span></div>
      ) : null}
      {gate?.key === "repository_verification" ? (
        <div className="mt-2 grid gap-1 font-mono text-[10px] text-faint sm:grid-cols-2">
          <span>Repository: {gate?.repository_status || "—"}</span>
          <span>Stale: {gate?.stale ? "yes" : "no"}</span>
          <span>HEAD: {gate?.head_sha ? String(gate.head_sha).slice(0, 12) : "—"}</span>
          <span>Pinned: {gate?.pinned_commit_sha ? String(gate.pinned_commit_sha).slice(0, 12) : "—"}</span>
          {(gate?.unreported_changes || []).length ? (
            <span className="sm:col-span-2 text-amber">
              Unreported changes: {(gate.unreported_changes || []).slice(0, 6).join(", ")}
            </span>
          ) : null}
        </div>
      ) : null}
      {coverage && typeof coverage === "object" ? (
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-faint">
          <span>Requirements: <strong className="font-mono text-muted">{coverage.covered}/{coverage.total}</strong></span>
          {(coverage.uncovered || []).length ? (
            <span>Uncovered: <span className="font-mono text-amber">{(coverage.uncovered || []).slice(0, 8).join(", ")}</span></span>
          ) : null}
          {coverage.links !== undefined ? <span>Coverage links: <span className="font-mono text-muted">{coverage.links}</span></span> : null}
        </div>
      ) : null}
    </Card>
  );
}

/* ------------------------------------------------- repository verification */
function fileList(label: string, values: string[], tone: string) {
  if (!values?.length) return null;
  return (
    <div>
      <div className="eyebrow">{label} · {values.length}</div>
      <div className={cn("mt-1 max-h-[140px] overflow-auto border border-line bg-paper p-2 font-mono text-[10px]", tone)}>
        {values.map((v) => <div key={v} className="break-all">{v}</div>)}
      </div>
    </div>
  );
}

const LEVEL_TONE: Record<string, "ok" | "danger" | "warn" | "neutral" | "info"> = {
  verified: "ok", inspected_non_empty: "info", coverage_linked_only: "info",
  failed: "danger", not_covered: "danger", unavailable: "neutral", not_proven_by_repository: "warn",
};

export function RepositoryStatusPanel({ snapshot, loading, error, onRetry }: {
  snapshot: any; loading?: boolean; error?: string | null; onRetry?: () => void;
}) {
  if (loading && !snapshot) return <LoadingState rows={8} label="Loading repository verification" />;
  if (error && !snapshot) return <ErrorState message={error} onRetry={onRetry} />;
  if (!snapshot) return <EmptyState icon={<ShieldCheck size={15} />} title="Repository verification unavailable" hint="Select a project with repository access." />;

  const repo = snapshot.repository || {};
  const changes = snapshot.changes || {};
  const changeVerification = snapshot.change_verification || {};
  const deliverables = snapshot.deliverables || null;
  const trace = snapshot.requirement_traceability || {};
  const levels = snapshot.verification_levels || {};
  const rawStatus = snapshot.status || repo.status;
  const displayStatus = (!repo.repository_url && ["pending", "", undefined, null, "not_applicable"].includes(rawStatus))
    ? "not_applicable" : rawStatus;
  const presentation = verificationPresentation(displayStatus);
  const reasons: string[] = Array.isArray(repo.reasons) ? repo.reasons : [];
  const explanation = verificationExplanation(displayStatus, reasons);
  const levelRows: [string, string, string][] = [
    ["repository_evidence", "Repository evidence", levels.repository_evidence],
    ["file_existence", "File existence", levels.file_existence],
    ["deliverable_content", "Deliverable content", levels.deliverable_content],
    ["requirement_acceptance", "Requirement acceptance", levels.requirement_acceptance],
  ];
  const outOfScope: any[] = Array.isArray(changeVerification.out_of_scope) ? changeVerification.out_of_scope : [];
  const missingFiles: string[] = deliverables?.missing_files || [];
  const emptyFiles: string[] = deliverables?.empty_files || [];
  const changed = Array.isArray(changes.changed) ? changes.changed : [];
  const requirements: any[] = trace.requirements || [];

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader eyebrow="Repository identity" title="Repository verification"
          subtitle="Read-only verification from the backend. Repository state never proves requirement acceptance on its own."
          action={<>
            <Badge tone={presentation.tone} dot>{presentation.label}</Badge>
            <Badge tone={snapshot.completion_eligible ? "ok" : "neutral"}>
              {snapshot.completion_eligible ? "completion eligible" : "completion not proven"}
            </Badge>
          </>} />
        <div className="space-y-4 p-4">
          {displayStatus === "not_applicable" ? (
            <div className="flex items-start gap-2 border border-line bg-inset px-3 py-2 text-[11.5px] text-muted">
              <AlertTriangle size={14} className="mt-0.5 shrink-0 text-faint" />
              <span>Not applicable: no GitHub repository is configured for this project. This state is never shown as verified.</span>
            </div>
          ) : (
            <div className={cn(
              "flex items-start gap-2 border px-3 py-2 text-[11.5px]",
              presentation.tone === "ok" ? "border-forest/40 bg-forest-soft text-forest"
                : presentation.tone === "danger" ? "border-rose/40 bg-rose-soft text-rose"
                  : "border-amber/40 bg-amber-soft text-amber",
            )}>
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <span>{explanation}</span>
            </div>
          )}

          <KV columns={2} rows={[
            ["Repository", repo.full_name || redactUrl(repo.repository_url) || "—"],
            ["Repository URL", redactUrl(repo.repository_url) ? (
              <a className="break-all text-sky hover:underline" href={redactUrl(repo.repository_url)!} target="_blank" rel="noreferrer">
                {redactUrl(repo.repository_url)}
              </a>
            ) : "—"],
            ["Branch", <span className="font-mono text-[11px]">{repo.current_branch || repo.configured_branch || "—"}</span>],
            ["Pinned commit SHA", repo.pinned_commit_sha ? (
              <span className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                {repo.pinned_commit_sha}
                <CopyButton value={repo.pinned_commit_sha} label="Pinned commit SHA" />
              </span>
            ) : "—"],
            ["Current HEAD SHA", repo.head_sha ? (
              <span className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                {repo.head_sha}
                <CopyButton value={repo.head_sha} label="Current HEAD SHA" />
              </span>
            ) : "—"],
            ["Stale context", <StatusBadge status={repo.stale ? "stale" : "clean"} label={repo.stale ? "Stale" : "Current"} />],
            ["Checkout", repo.checkout_exists ? "available" : "missing or unreadable"],
            ["Working tree", repo.dirty ? `${(repo.dirty_files || []).length} changed file(s)` : "clean"],
          ]} />

          {reasons.length ? (
            <div>
              <div className="eyebrow mb-1.5">Verification failures and reasons</div>
              <ul className="m-0 list-disc space-y-1 pl-4 text-[11.5px] text-rose">
                {reasons.map((reason, i) => <li key={i}>{reason}</li>)}
              </ul>
            </div>
          ) : null}

          {(changeVerification.reason || outOfScope.length || (changeVerification.reported_not_changed || []).length) ? (
            <div className="space-y-2 border-t border-line pt-3">
              <div className="eyebrow">Change verification</div>
              {changeVerification.reason ? <p className="m-0 text-[11.5px] text-rose">{changeVerification.reason}</p> : null}
              {outOfScope.length ? (
                <div>
                  <div className="eyebrow mb-1">Out-of-scope changes · {outOfScope.length}</div>
                  <ul className="m-0 list-disc space-y-0.5 pl-4 font-mono text-[10.5px] text-amber">
                    {outOfScope.slice(0, 12).map((item: any, i: number) => (
                      <li key={i}>{item.path} — {item.reason}</li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {(changeVerification.reported_not_changed || []).length ? (
                <div>
                  <div className="eyebrow mb-1">Reported but not changed in Git</div>
                  <div className="font-mono text-[10.5px] text-amber">
                    {(changeVerification.reported_not_changed || []).slice(0, 12).join(", ")}
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader eyebrow="Git changes" title="Working tree changes"
            action={<Badge tone={changed.length ? "info" : "neutral"}>{changed.length} changed</Badge>} />
          <div className="space-y-3 p-4">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                ["Added", (changes.added || []).length, "text-forest"],
                ["Modified", (changes.modified || []).length, "text-sky"],
                ["Deleted", (changes.deleted || []).length, "text-rose"],
                ["Untracked", (changes.untracked || []).length, "text-amber"],
              ].map(([label, count, tone]) => (
                <div key={String(label)} className="border border-line bg-paper p-2.5">
                  <div className="eyebrow">{label}</div>
                  <div className={cn("mt-1 font-mono text-[18px]", tone as string)}>{count as number}</div>
                </div>
              ))}
            </div>
            {!changes.available ? (
              <p className="m-0 text-[11px] text-faint">
                Git change summary is unavailable because the checkout could not be read.
              </p>
            ) : null}
            {fileList("Added files", changes.added || [], "text-forest")}
            {fileList("Modified files", changes.modified || [], "text-sky")}
            {fileList("Deleted files", changes.deleted || [], "text-rose")}
            {fileList("Untracked files", changes.untracked || [], "text-amber")}
            {!changed.length && changes.available ? (
              <p className="m-0 text-[11px] text-faint">No changed files recorded against the pinned commit.</p>
            ) : null}
          </div>
        </Card>

        <Card>
          <CardHeader eyebrow="Deliverables & traceability" title="Deliverable and requirement checks" />
          <div className="space-y-4 p-4">
            {deliverables ? (
              <div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="eyebrow">Deliverable files</div>
                  <StatusBadge status={deliverables.status} />
                </div>
                <div className="mt-2 grid gap-1 text-[11px] text-muted sm:grid-cols-2">
                  <span>Missing files: <strong className="font-mono">{missingFiles.length}</strong></span>
                  <span>Empty files: <strong className="font-mono">{emptyFiles.length}</strong></span>
                </div>
                {missingFiles.length ? (
                  <div className="mt-2 border border-rose/40 bg-rose-soft px-2.5 py-2 font-mono text-[10px] text-rose">
                    {missingFiles.slice(0, 20).join(", ")}
                  </div>
                ) : null}
                {emptyFiles.length ? (
                  <div className="mt-2 border border-amber/40 bg-amber-soft px-2.5 py-2 font-mono text-[10px] text-amber">
                    {emptyFiles.slice(0, 20).join(", ")}
                  </div>
                ) : null}
                {(deliverables.deliverables || []).length ? (
                  <div className="mt-2 max-h-[180px] divide-y divide-line overflow-auto border border-line">
                    {(deliverables.deliverables || []).map((row: any, i: number) => (
                      <div key={i} className="flex items-start gap-2 px-2.5 py-1.5 text-[10.5px]">
                        <StatusBadge status={row.verified ? "verified" : "failed"} label={row.verified ? "Verified" : "Failed"} />
                        <span className="min-w-0 flex-1">
                          <span className="font-mono">{row.task_key}</span>
                          <span className="block text-faint">{row.reason || "—"}</span>
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : <p className="m-0 text-[11px] text-faint">No phase deliverables evaluated for this selection.</p>}

            <div className="border-t border-line pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="eyebrow">Requirement traceability</div>
                <Badge tone={trace.total && trace.covered === trace.total ? "ok" : "warn"}>
                  {trace.covered ?? 0}/{trace.total ?? 0} covered
                </Badge>
              </div>
              {trace.total ? (
                <div className="mt-2">
                  <ProgressBar value={trace.total ? (100 * (trace.covered || 0)) / trace.total : 0} label="coverage" />
                  <div className="mt-2 max-h-[180px] divide-y divide-line overflow-auto border border-line">
                    {requirements.map((req: any) => (
                      <div key={req.requirement_id || req.req_key} className="flex items-start gap-2 px-2.5 py-1.5 text-[10.5px]">
                        <span className="font-mono text-faint">{req.req_key}</span>
                        <span className="min-w-0 flex-1 truncate">{req.title}</span>
                        <StatusBadge status={req.covered ? "covered" : "pending"} />
                      </div>
                    ))}
                  </div>
                  {(trace.missing_files || []).length ? (
                    <p className="m-0 mt-2 text-[10.5px] text-rose">
                      Missing requirement files: {(trace.missing_files || []).slice(0, 8).join(", ")}
                    </p>
                  ) : null}
                </div>
              ) : (
                <p className="m-0 mt-2 text-[11px] text-faint">No tracked requirements for this project.</p>
              )}
            </div>
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader eyebrow="Verification levels" title="What the repository evidence proves" />
        <div className="grid gap-px bg-line sm:grid-cols-2 xl:grid-cols-4">
          {levelRows.map(([key, label, value]) => (
            <div key={key} className="bg-surface p-4">
              <div className="eyebrow">{label}</div>
              <div className="mt-2">
                <Badge tone={LEVEL_TONE[String(value)] || "neutral"} dot>{statusLabel(value || "unavailable")}</Badge>
              </div>
              <p className="m-0 mt-2 text-[10.5px] leading-relaxed text-muted">
                {levels[`${key}_meaning`] || "Reported by the backend verification snapshot."}
              </p>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}

/* ---------------------------------------------------------------- evidence */
export function EvidenceViewer({ records }: { records: any[] }) {
  if (!records?.length) {
    return <EmptyState icon={<FileText size={15} />} title="No completion evidence recorded"
      hint="Evidence appears when a phase submission is recorded through the backend." />;
  }
  return (
    <div className="space-y-4">
      {records.map((record) => {
        const payload = record?.payload || {};
        const review = payload.independent_code_review || {};
        const tests = payload.test_report || {};
        const security = payload.security_findings || {};
        const repo = payload.repository || {};
        const errors: string[] = Array.isArray(record?.validation_errors) ? record.validation_errors : [];
        return (
          <Card key={record.id}>
            <CardHeader
              eyebrow={`Phase ${record.phase_number ?? "—"} · ${record.phase_key || "unscoped"}`}
              title={<span className="flex flex-wrap items-center gap-2">Completion evidence <StatusBadge status={record.valid ? "verified" : "failed"} label={record.valid ? "Valid" : "Invalid"} /></span>}
              action={<span className="font-mono text-[10px] text-faint">{fmtTime(record.created_at)}</span>} />
            <div className="space-y-4 p-4">
              <KV columns={2} rows={[
                ["Recorded by", record.created_by || "—"],
                ["Evidence ID", <span className="font-mono text-[10.5px]">{record.id}</span>],
                ["Reviewer identity", review.reviewer || "—"],
                ["Review verdict", review.verdict || "—"],
                ["Review execution reference", review.execution_id ? <span className="flex items-center gap-1.5 font-mono text-[10.5px]">{review.execution_id}<CopyButton value={review.execution_id} label="Review execution ID" /></span> : "—"],
                ["Review commit SHA", review.commit_sha ? <span className="font-mono text-[10.5px]">{review.commit_sha}</span> : "—"],
                ["Test execution reference", tests.execution_id ? <span className="flex items-center gap-1.5 font-mono text-[10.5px]">{tests.execution_id}<CopyButton value={tests.execution_id} label="Test execution ID" /></span> : "—"],
                ["Test commit SHA", tests.commit_sha ? <span className="font-mono text-[10.5px]">{tests.commit_sha}</span> : "—"],
                ["Test result", `${tests.status || "—"}${tests.passed !== undefined ? ` · ${tests.passed} passed / ${tests.failed ?? 0} failed` : ""}`],
                ["Security verification", security.verification || security.method || security.evidence_type || "—"],
                ["Repository claim", repo.repository || repo.repository_url || "—"],
                ["Claimed branch", repo.branch || "—"],
                ["Claimed commit", repo.commit_sha ? <span className="font-mono text-[10.5px]">{repo.commit_sha}</span> : "—"],
              ]} />
              {errors.length ? (
                <div>
                  <div className="eyebrow mb-1.5">Validation errors</div>
                  <ul className="m-0 list-disc space-y-1 pl-4 text-[11.5px] text-rose">
                    {errors.map((error, i) => <li key={i}>{error}</li>)}
                  </ul>
                </div>
              ) : (
                <div className="text-[11px] text-forest">No validation errors recorded.</div>
              )}
              <details className="border border-line">
                <summary className="cursor-pointer select-none px-3 py-2 text-[11.5px] font-medium">
                  Evidence payload and records
                </summary>
                <pre className="doc-view m-0 max-h-[360px] border-0 border-t border-line">
                  {JSON.stringify(payload, null, 2)}
                </pre>
              </details>
            </div>
          </Card>
        );
      })}
    </div>
  );
}

/* Small helper cards used by the dashboard/operations. */
export function AlertRow({ icon, title, detail, to }: {
  icon?: React.ReactNode; title: React.ReactNode; detail?: React.ReactNode; to?: string;
}) {
  const body = (
    <div className="flex items-start gap-2.5 border-b border-line px-4 py-2.5 last:border-0">
      <span className="mt-0.5 shrink-0 text-faint">{icon ?? <ListChecks size={13} />}</span>
      <div className="min-w-0 flex-1">
        <div className="truncate text-[11.5px] font-medium">{title}</div>
        {detail ? <div className="mt-0.5 break-words text-[10.5px] text-muted">{detail}</div> : null}
      </div>
    </div>
  );
  return to ? <Link to={to} className="block hover:bg-inset/60">{body}</Link> : body;
}

export { GitBranch, RefreshCw };
