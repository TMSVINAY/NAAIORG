import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle, ArrowUpRight, CheckCircle2, ClipboardList, FileText, RotateCcw,
  Rocket, ShieldCheck, Wrench,
} from "lucide-react";
import { toast } from "sonner";
import {
  Badge, Button, Card, CardHeader, DataTable, Drawer, EmptyState, Field, Input,
  KV, Select, StatusBadge, Textarea,
} from "./ui";
import { useLive } from "../lib/queries";
import {
  closeTicket, deployTicket, getProjectPostDeployment, getTicket,
  recordTicketDeployment, recordTicketRootCause, rejectTicket, reopenTicket,
  resolveTicket, rollbackTicket, startTicketWorkflow, updateProjectReview,
  updateTicketStatus, uploadTicketAttachments, verifyTicket,
  createTicket, ticketAttachmentUrl,
} from "../lib/api";
import { fmtTime, timeAgo } from "../lib/utils";

/* ------------------------------------------------------------- vocabulary */
export const TICKET_CATEGORIES = [
  { value: "bug", label: "Bug / Functional Issue" },
  { value: "ui_ux", label: "UI/UX Improvement" },
  { value: "new_feature", label: "New Feature Request" },
  { value: "feature_change", label: "Existing Feature Modification" },
  { value: "performance", label: "Performance Issue" },
  { value: "security", label: "Security Issue" },
  { value: "deployment", label: "Deployment Issue" },
  { value: "documentation", label: "Documentation Update" },
  { value: "other", label: "Other" },
];

export const TICKET_PRIORITIES = ["low", "medium", "high", "critical"];

export const TICKET_STATUSES = [
  "open", "analysing", "assigned", "in_progress", "under_testing",
  "ready_for_review", "resolved", "closed", "reopened", "rejected",
];

export const ROOT_CAUSES = [
  "missed_requirement", "implementation_defect", "design_problem", "testing_gap", "unknown",
];

export const REVIEW_STATUSES = ["pending", "in_progress", "reviewed"];

const ENVIRONMENTS = ["development", "staging", "production"];

const labelOf = (options: { value: string; label: string }[], value: string) =>
  options.find((o) => o.value === value)?.label ?? value;

const TICKET_TRANSITIONS: Record<string, string[]> = {
  open: ["analysing", "rejected"],
  analysing: ["assigned", "in_progress", "rejected"],
  assigned: ["in_progress", "rejected"],
  in_progress: ["under_testing", "ready_for_review", "rejected"],
  under_testing: ["in_progress", "ready_for_review", "rejected"],
  ready_for_review: ["in_progress", "rejected"],
  resolved: ["closed", "reopened"],
  closed: ["reopened"],
  reopened: ["analysing", "assigned", "in_progress", "rejected"],
  rejected: ["reopened"],
};

export function ReviewBadges({ row }: { row: any }) {
  const counts = row?.ticket_counts || {};
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <StatusBadge status={row?.review_status || "pending"} />
      <StatusBadge status={row?.deployment_status || "unknown"} />
      <StatusBadge status={row?.maintenance_status || "clear"} />
      <Badge tone="neutral">{counts.total ?? 0} ticket{counts.total === 1 ? "" : "s"}</Badge>
    </div>
  );
}

/* ---------------------------------------------------------- ticket table */
export function TicketTable({ rows, onOpen, emptyHint }: {
  rows: any[]; onOpen: (ticket: any) => void; emptyHint?: string;
}) {
  return (
    <DataTable
      rows={rows}
      rowKey={(r: any) => r.id}
      onRow={onOpen}
      pageSize={10}
      initialSort={{ key: "created_at", dir: "desc" }}
      empty={<EmptyState icon={<ClipboardList size={16} />} title="No tickets yet" hint={emptyHint} />}
      columns={[
        { key: "ticket_key", label: "Ticket", width: "110px", render: (r: any) => <span className="font-mono text-[11px] font-semibold">{r.ticket_key}</span> },
        {
          key: "title", label: "Title",
          render: (r: any) => (
            <div className="min-w-0">
              <div className="truncate text-[12px] font-medium">{r.title}</div>
              {r.project_name ? <div className="text-[10px] text-faint">{r.project_name}</div> : null}
            </div>
          ),
        },
        { key: "category", label: "Category", width: "150px", render: (r: any) => <span className="text-[11px]">{r.category_label || labelOf(TICKET_CATEGORIES, r.category)}</span> },
        { key: "priority", label: "Priority", width: "90px", render: (r: any) => <StatusBadge status={r.priority} /> },
        { key: "status", label: "Status", width: "130px", render: (r: any) => <StatusBadge status={r.status} /> },
        { key: "environment", label: "Env", width: "90px" },
        { key: "assigned_agent_name", label: "Owner", width: "150px", render: (r: any) => <span className="truncate text-[11px] text-muted">{r.assigned_agent_name || "—"}</span> },
        { key: "created_at", label: "Raised", width: "130px", render: (r: any) => <span className="font-mono text-[10.5px] text-faint">{timeAgo(r.created_at)}</span> },
      ]}
    />
  );
}

/* --------------------------------------------------------- raise ticket */
export function RaiseTicketForm({ projectId, onCreated, compact }: {
  projectId: string; onCreated?: (ticket: any) => void; compact?: boolean;
}) {
  const [form, setForm] = useState({
    title: "", description: "", category: "bug", priority: "medium",
    environment: "production", steps_to_reproduce: "", expected_behaviour: "",
    actual_behaviour: "", reported_by: "",
  });
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const set = (key: string, value: string) => setForm((f) => ({ ...f, [key]: value }));

  async function submit() {
    if (!form.title.trim()) { toast.error("A ticket title is required"); return; }
    setBusy(true);
    try {
      const ticket: any = await createTicket(projectId, form);
      if (files.length) {
        try { await uploadTicketAttachments(ticket.ticket_key, files); }
        catch (e: any) { toast.error(`Ticket created, attachment upload failed: ${e.message}`); }
      }
      toast.success(`${ticket.ticket_key} raised and handed to the workflow`);
      setForm({
        title: "", description: "", category: "bug", priority: "medium",
        environment: "production", steps_to_reproduce: "", expected_behaviour: "",
        actual_behaviour: "", reported_by: "",
      });
      setFiles([]);
      onCreated?.(ticket);
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  return (
    <div className={compact ? "space-y-3" : "space-y-4"}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Title" className="sm:col-span-2">
          <Input value={form.title} onChange={(e) => set("title", e.target.value)} placeholder="Short, specific summary of the issue or request" />
        </Field>
        <Field label="Description" className="sm:col-span-2">
          <Textarea value={form.description} onChange={(e) => set("description", e.target.value)} placeholder="What happened, where, and what should change?" />
        </Field>
        <Field label="Category">
          <Select value={form.category} onChange={(e) => set("category", e.target.value)}>
            {TICKET_CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
          </Select>
        </Field>
        <Field label="Priority">
          <Select value={form.priority} onChange={(e) => set("priority", e.target.value)}>
            {TICKET_PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
          </Select>
        </Field>
        <Field label="Environment">
          <Select value={form.environment} onChange={(e) => set("environment", e.target.value)}>
            {ENVIRONMENTS.map((env) => <option key={env} value={env}>{env}</option>)}
          </Select>
        </Field>
        <Field label="Reported by">
          <Input value={form.reported_by} onChange={(e) => set("reported_by", e.target.value)} placeholder="Your name or email" />
        </Field>
        <Field label="Steps to reproduce" className="sm:col-span-2">
          <Textarea value={form.steps_to_reproduce} onChange={(e) => set("steps_to_reproduce", e.target.value)} placeholder="1. …&#10;2. …" />
        </Field>
        <Field label="Expected behaviour">
          <Textarea value={form.expected_behaviour} onChange={(e) => set("expected_behaviour", e.target.value)} />
        </Field>
        <Field label="Actual behaviour">
          <Textarea value={form.actual_behaviour} onChange={(e) => set("actual_behaviour", e.target.value)} />
        </Field>
        <Field label="Attachments / screenshots" hint="PNG, JPG, PDF, TXT, LOG, JSON, CSV or ZIP · max 10 MB each" className="sm:col-span-2">
          <input type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files || []))}
            className="w-full border border-line-strong bg-paper px-2.5 py-2 text-[11.5px] text-muted" />
        </Field>
      </div>
      <div className="flex items-center justify-end gap-2">
        <Button variant="signal" onClick={submit} loading={busy}>Raise ticket</Button>
      </div>
    </div>
  );
}

/* -------------------------------------------------------- ticket drawer */
export function TicketDrawer({ ticketKey, onClose, onChanged }: {
  ticketKey: string; onClose: () => void; onChanged?: () => void;
}) {
  const query = useLive(["ticket", ticketKey], () => getTicket(ticketKey), 4000);
  const t: any = query.data;
  const [note, setNote] = useState("");
  const [nextStatus, setNextStatus] = useState("");
  const [resolution, setResolution] = useState("");
  const [reason, setReason] = useState("");
  const [passed, setPassed] = useState(true);
  const [rootCause, setRootCause] = useState({ category: "implementation_defect", detail: "" });
  const [deployment, setDeployment] = useState({ version: "", status: "deployed", url: "", notes: "" });
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<any>, message: string) {
    setBusy(true);
    try {
      await fn();
      toast.success(message);
      await query.refetch();
      onChanged?.();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  const transitions = t ? (TICKET_TRANSITIONS[t.status] || []).filter((s) => s !== "rejected") : [];

  return (
    <Drawer title={t ? `${t.ticket_key} · ${t.title}` : "Ticket"} subtitle={t ? `${t.project_name} · ${t.category_label}` : "Loading ticket…"} onClose={onClose} width="620px">
      {!t ? <div className="text-[12px] text-muted">Loading ticket detail…</div> : (
        <div className="space-y-5">
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge status={t.status} />
            <StatusBadge status={t.priority} />
            <Badge tone="neutral">{t.category_label}</Badge>
            <Badge tone="neutral">{t.environment}</Badge>
            {t.is_major ? <Badge tone="warn">major change</Badge> : null}
            {t.verified ? <Badge tone="ok">verified</Badge> : <Badge tone="warn">unverified</Badge>}
          </div>

          <KV columns={2} rows={[
            ["Project", t.project_name],
            ["Organisation", t.organisation_name || "—"],
            ["Reported by", t.reported_by || "—"],
            ["Assigned to", t.assigned_agent_name || "—"],
            ["Raised", fmtTime(t.created_at)],
            ["Last update", fmtTime(t.updated_at)],
            ["Branch", t.branch_name ? <span className="font-mono text-[11px]">{t.branch_name}</span> : "—"],
            ["Base commit", t.base_commit ? <span className="font-mono text-[11px]">{t.base_commit.slice(0, 12)}</span> : "—"],
            ["Deployment version", t.deployment_version || "—"],
            ["Reopened", `${t.reopened_count || 0} time(s)`],
          ]} />

          {t.description ? (
            <section>
              <div className="eyebrow mb-1.5">Description</div>
              <p className="m-0 whitespace-pre-wrap text-[12px] leading-relaxed">{t.description}</p>
            </section>
          ) : null}

          <div className="grid gap-4 sm:grid-cols-2">
            {[
              ["Steps to reproduce", t.steps_to_reproduce],
              ["Expected behaviour", t.expected_behaviour],
              ["Actual behaviour", t.actual_behaviour],
              ["Resolution", t.resolution],
            ].map(([label, value]) => (
              <section key={String(label)}>
                <div className="eyebrow mb-1.5">{label}</div>
                <p className="m-0 whitespace-pre-wrap text-[11.5px] leading-relaxed text-muted">{value || "—"}</p>
              </section>
            ))}
          </div>

          {t.rejection_reason ? (
            <div className="border border-rose/40 bg-rose-soft px-3 py-2 text-[11.5px] text-rose">
              <strong>Rejected:</strong> {t.rejection_reason}
            </div>
          ) : null}

          {t.root_cause_category ? (
            <section>
              <div className="eyebrow mb-1.5">Root cause</div>
              <p className="m-0 text-[11.5px] text-muted">
                <strong>{t.root_cause_category}</strong> — {t.root_cause || "no detail"}
              </p>
            </section>
          ) : null}

          {t.attachments?.length ? (
            <section>
              <div className="eyebrow mb-1.5">Attachments</div>
              <div className="flex flex-wrap gap-2">
                {t.attachments.map((a: any) => (
                  <a key={a.stored_name} href={ticketAttachmentUrl(t.ticket_key, a.stored_name)} target="_blank" rel="noreferrer"
                    className="inline-flex items-center gap-1.5 border border-line bg-paper px-2 py-1 text-[11px] text-sky hover:border-ink">
                    <FileText size={11} /> {a.name}
                  </a>
                ))}
              </div>
            </section>
          ) : null}

          <Card>
            <CardHeader eyebrow="Workflow" title="Incremental tasks"
              subtitle="Only the affected modules are touched; the original project workflow is never restarted." />
            <div className="divide-y divide-line">
              {(t.workflow_tasks || []).length ? t.workflow_tasks.map((task: any) => (
                <div key={task.id} className="flex items-center gap-3 px-4 py-2">
                  <span className="font-mono text-[10px] text-faint">{task.task_key}</span>
                  <span className="min-w-0 flex-1 truncate text-[11.5px]">{task.title}</span>
                  <span className="text-[10.5px] text-muted">{task.assigned_agent_name || "—"}</span>
                  <StatusBadge status={task.status} />
                </div>
              )) : <div className="p-4 text-[11.5px] text-faint">No workflow tasks recorded yet.</div>}
            </div>
          </Card>

          <Card>
            <CardHeader eyebrow="Actions" title="Ticket lifecycle" />
            <div className="space-y-4 p-4">
              <div className="flex flex-wrap items-end gap-2">
                <Field label="Advance status" className="min-w-[180px] flex-1">
                  <Select value={nextStatus} onChange={(e) => setNextStatus(e.target.value)}>
                    <option value="">Choose next status…</option>
                    {transitions.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
                  </Select>
                </Field>
                <Button variant="outline" disabled={!nextStatus || busy}
                  onClick={() => run(() => updateTicketStatus(t.ticket_key, nextStatus, note), "Ticket status updated")}>
                  Move
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => run(() => startTicketWorkflow(t.ticket_key), "Workflow started")}>
                  <Wrench size={13} /> Start workflow
                </Button>
              </div>

              <Field label="Action note / reason / resolution">
                <Textarea value={note} onChange={(e) => setNote(e.target.value)} placeholder="Applies to status moves and close notes." />
              </Field>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-2 border border-line bg-paper p-3">
                  <div className="eyebrow">Verification</div>
                  <Select value={passed ? "passed" : "failed"} onChange={(e) => setPassed(e.target.value === "passed")}>
                    <option value="passed">Tests passed</option>
                    <option value="failed">Tests failed</option>
                  </Select>
                  <Button size="sm" disabled={busy}
                    onClick={() => run(() => verifyTicket(t.ticket_key, {
                      tests: [{ name: "Manual post-deployment verification", status: passed ? "passed" : "failed" }],
                      passed, notes: note || "Recorded from the review console.",
                    }), "Verification recorded")}>
                    <ShieldCheck size={13} /> Record verification
                  </Button>
                </div>

                <div className="space-y-2 border border-line bg-paper p-3">
                  <div className="eyebrow">Resolve</div>
                  <Input value={resolution} onChange={(e) => setResolution(e.target.value)} placeholder="Resolution summary" />
                  <Button size="sm" variant="signal" disabled={busy}
                    onClick={() => run(() => resolveTicket(t.ticket_key, resolution || note), "Ticket resolved")}>
                    <CheckCircle2 size={13} /> Resolve
                  </Button>
                  <Button size="sm" variant="outline" disabled={busy}
                    onClick={() => run(() => closeTicket(t.ticket_key), "Ticket closed")}>
                    Close
                  </Button>
                </div>

                <div className="space-y-2 border border-line bg-paper p-3">
                  <div className="eyebrow">Reopen / reject</div>
                  <Input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (required)" />
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline" disabled={busy}
                      onClick={() => run(() => reopenTicket(t.ticket_key, reason), "Ticket reopened")}>
                      <RotateCcw size={13} /> Reopen
                    </Button>
                    <Button size="sm" variant="danger" disabled={busy}
                      onClick={() => run(() => rejectTicket(t.ticket_key, reason), "Ticket rejected")}>
                      Reject
                    </Button>
                  </div>
                </div>

                <div className="space-y-2 border border-line bg-paper p-3">
                  <div className="eyebrow">Learning</div>
                  <Select value={rootCause.category} onChange={(e) => setRootCause((r) => ({ ...r, category: e.target.value }))}>
                    {ROOT_CAUSES.map((c) => <option key={c} value={c}>{c.replace(/_/g, " ")}</option>)}
                  </Select>
                  <Input value={rootCause.detail} onChange={(e) => setRootCause((r) => ({ ...r, detail: e.target.value }))} placeholder="Root cause detail" />
                  <Button size="sm" variant="outline" disabled={busy || !rootCause.detail}
                    onClick={() => run(() => recordTicketRootCause(t.ticket_key, rootCause.category, rootCause.detail), "Root cause recorded")}>
                    Record root cause
                  </Button>
                </div>
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader eyebrow="Deployment" title="Deployment history"
              action={<Button size="sm" variant="outline" disabled={busy}
                onClick={() => run(() => deployTicket(t.ticket_key), "Deployment started")}>
                <Rocket size={13} /> Deploy change
              </Button>} />
            <div className="space-y-3 p-4">
              <div className="grid gap-2 sm:grid-cols-2">
                <Input value={deployment.version} onChange={(e) => setDeployment((d) => ({ ...d, version: e.target.value }))} placeholder="Version (e.g. 1.2.0)" />
                <Select value={deployment.status} onChange={(e) => setDeployment((d) => ({ ...d, status: e.target.value }))}>
                  <option value="deployed">deployed</option>
                  <option value="staged">staged</option>
                  <option value="failed">failed</option>
                  <option value="rolled_back">rolled back</option>
                </Select>
                <Input value={deployment.url} onChange={(e) => setDeployment((d) => ({ ...d, url: e.target.value }))} placeholder="URL" />
                <Input value={deployment.notes} onChange={(e) => setDeployment((d) => ({ ...d, notes: e.target.value }))} placeholder="Notes" />
              </div>
              <div className="flex gap-2">
                <Button size="sm" disabled={busy || !deployment.version}
                  onClick={() => run(() => recordTicketDeployment(t.ticket_key, deployment), "Deployment recorded")}>
                  Record deployment
                </Button>
                <Button size="sm" variant="danger" disabled={busy}
                  onClick={() => run(() => rollbackTicket(t.ticket_key), "Rollback recorded")}>
                  Roll back
                </Button>
              </div>
              <div className="divide-y divide-line">
                {(t.deployments || []).length ? t.deployments.map((d: any) => (
                  <div key={d.id} className="flex flex-wrap items-center gap-2 py-2 text-[11.5px]">
                    <Badge tone={d.status === "deployed" ? "ok" : d.status === "failed" ? "danger" : "warn"}>{d.status}</Badge>
                    <span className="font-mono text-[11px]">{d.version}</span>
                    <span className="text-faint">{fmtTime(d.deployed_at)}</span>
                    {d.url ? <a className="text-sky hover:underline" href={d.url} target="_blank" rel="noreferrer">{d.url}</a> : null}
                    <span className="w-full text-[10.5px] text-muted">{d.notes}</span>
                  </div>
                )) : <div className="py-2 text-[11.5px] text-faint">No ticket deployments recorded.</div>}
              </div>
            </div>
          </Card>

          <Card>
            <CardHeader eyebrow="Audit" title="Ticket history" />
            <div className="divide-y divide-line">
              {(t.status_history || []).length ? t.status_history.map((e: any) => (
                <div key={e.id} className="flex flex-wrap items-center gap-2 px-4 py-2 text-[11px]">
                  <span className="font-mono text-[10px] text-faint">{fmtTime(e.created_at)}</span>
                  <span className="font-medium">{e.action.replace(/_/g, " ")}</span>
                  {e.from_status ? <Badge tone="neutral">{e.from_status} → {e.to_status}</Badge> : null}
                  <span className="min-w-0 flex-1 truncate text-muted">{e.detail}</span>
                  <span className="text-[10px] text-faint">{e.actor}</span>
                </div>
              )) : <div className="p-4 text-[11.5px] text-faint">No history yet.</div>}
            </div>
          </Card>
        </div>
      )}
    </Drawer>
  );
}

/* ------------------------------------------------ project review panel */
export function ProjectPostDeploymentPanel({ projectId, project, onOpenTab }: {
  projectId: string; project: any; onOpenTab?: (tab: string) => void;
}) {
  const query = useLive(["project-post-deployment", projectId], () => getProjectPostDeployment(projectId), 5000);
  const data: any = query.data;
  const [raise, setRaise] = useState(false);
  const [reviewStatus, setReviewStatus] = useState("");
  const [reviewNotes, setReviewNotes] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const summary = data || {};
  const review = summary.review || {};
  const counts = summary.ticket_counts || {};
  const deployment = summary.deployment || {};
  const effectiveReviewStatus = reviewStatus || review.status || "pending";

  async function saveReview(status?: string) {
    setBusy(true);
    try {
      await updateProjectReview(projectId, {
        status: status || effectiveReviewStatus,
        notes: reviewNotes || undefined,
      });
      toast.success("Review updated");
      setReviewStatus("");
      setReviewNotes("");
      await query.refetch();
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  if (project?.status !== "completed") {
    return (
      <Card>
        <CardHeader eyebrow="Post-deployment" title="Review starts after completion"
          subtitle="The project must reach the completed stage before a review or post-deployment ticket can be raised." />
        <div className="p-4">
          <EmptyState icon={<ClipboardList size={16} />} title="No review available yet"
            hint={`Current project status: ${project?.status ?? "unknown"}. The delivery record stays immutable.`} />
        </div>
      </Card>
    );
  }

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-4">
          <div className="eyebrow">Deployment</div>
          <div className="mt-2 flex items-center gap-2"><StatusBadge status={deployment.status || "unknown"} /></div>
          <div className="mt-2 truncate text-[11px] text-muted">{deployment.production_version || "unversioned"}</div>
          <div className="mt-1 text-[10.5px] text-faint">{deployment.last_deployment_at ? fmtTime(deployment.last_deployment_at) : "no deployment recorded"}</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Review status</div>
          <div className="mt-2"><StatusBadge status={review.status || "pending"} /></div>
          <div className="mt-2 text-[10.5px] text-faint">{review.reviewed_at ? fmtTime(review.reviewed_at) : "Not reviewed yet"}</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Maintenance</div>
          <div className="mt-2"><StatusBadge status={summary.maintenance_status || "clear"} /></div>
          <div className="mt-2 text-[10.5px] text-faint">Tracked independently of project status</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Tickets</div>
          <div className="mt-2 font-mono text-[24px] leading-none">{counts.total ?? 0}</div>
          <div className="mt-1 text-[10.5px] text-faint">
            {counts.open ?? 0} open · {counts.in_progress ?? 0} in progress · {counts.resolved ?? 0} resolved
          </div>
        </Card>
      </div>

      <Card>
        <CardHeader eyebrow="Deployment record" title="Delivered project"
          action={<>
            <Button size="sm" variant="outline" onClick={() => onOpenTab?.("deployment")}>Deployment package</Button>
            <Button size="sm" variant="outline" onClick={() => onOpenTab?.("files")}>Deliverables</Button>
            <Button size="sm" variant="signal" onClick={() => setRaise((v) => !v)}>
              {raise ? "Close form" : "Raise ticket"}
            </Button>
          </>} />
        <div className="grid gap-4 p-4 lg:grid-cols-2">
          <KV columns={2} rows={[
            ["Project status", <StatusBadge status={project.status} />],
            ["Completed", fmtTime(summary.completion_date || project.updated_at)],
            ["Deployment URL", deployment.url ? <a className="text-sky hover:underline" href={deployment.url} target="_blank" rel="noreferrer">{deployment.url}</a> : "—"],
            ["Production version", deployment.production_version || "—"],
            ["Organisation", summary.organisation?.name || "—"],
            ["Repository", project.github_repo_url ? <a className="text-sky hover:underline" href={project.github_repo_url} target="_blank" rel="noreferrer">open repository <ArrowUpRight size={11} className="inline" /></a> : "—"],
            ["Documents", project.documents ?? 0],
            ["Deliverables", project.deliverables ?? 0],
          ]} />
          <div className="border border-line bg-paper p-3">
            <div className="eyebrow mb-2">Mark review</div>
            <div className="flex flex-wrap items-center gap-2">
              <Select value={effectiveReviewStatus} onChange={(e) => setReviewStatus(e.target.value)} className="max-w-[180px]">
                {REVIEW_STATUSES.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}
              </Select>
              <Button size="sm" variant="outline" disabled={busy} onClick={() => saveReview()}>Save</Button>
              <Button size="sm" variant="signal" disabled={busy} onClick={() => saveReview("reviewed")}>
                <CheckCircle2 size={13} /> Mark reviewed
              </Button>
            </div>
            <Textarea className="mt-2 min-h-16" value={reviewNotes} onChange={(e) => setReviewNotes(e.target.value)}
              placeholder={review.notes || "Review notes (optional)"} />
            {deployment.blockers?.length ? (
              <div className="mt-2 flex items-start gap-2 text-[11px] text-amber">
                <AlertTriangle size={13} className="mt-0.5 shrink-0" />
                <span>{deployment.blockers.length} deployment blocker(s) reported by the deployment package.</span>
              </div>
            ) : null}
          </div>
        </div>
      </Card>

      {raise ? (
        <Card>
          <CardHeader eyebrow="New feedback" title="Raise a post-deployment ticket"
            subtitle="The ticket is triaged by AI, assigned to the affected module owner, implemented on its own branch and verified before it can be resolved." />
          <div className="p-4">
            <RaiseTicketForm projectId={projectId} onCreated={() => { setRaise(false); query.refetch(); }} />
          </div>
        </Card>
      ) : null}

      <Card>
        <CardHeader eyebrow="Existing tickets" title="Post-deployment tickets"
          subtitle="Open a ticket to inspect its workflow, verification, root cause and deployment history." />
        <div className="p-2">
          <TicketTable rows={summary.tickets || []} onOpen={(t) => setSelected(t.ticket_key)}
            emptyHint="Raise the first ticket to start a post-deployment review." />
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader eyebrow="Deployments" title="Deployment history" />
          <div className="divide-y divide-line">
            {(summary.deployment_history || []).length ? summary.deployment_history.map((d: any) => (
              <div key={d.id} className="flex flex-wrap items-center gap-2 px-4 py-2.5 text-[11.5px]">
                <Badge tone={d.status === "deployed" ? "ok" : d.status === "failed" ? "danger" : "warn"}>{d.status}</Badge>
                <span className="font-mono">{d.version}</span>
                <span className="text-faint">{fmtTime(d.deployed_at)}</span>
                {d.url ? <a className="text-sky hover:underline" href={d.url} target="_blank" rel="noreferrer">{d.url}</a> : null}
              </div>
            )) : <div className="p-4 text-[11.5px] text-faint">No ticket deployments recorded for this project.</div>}
          </div>
        </Card>
        <Card>
          <CardHeader eyebrow="Latest modifications" title="Change history" />
          <div className="divide-y divide-line">
            {(summary.latest_modifications || []).length ? summary.latest_modifications.map((e: any) => (
              <div key={e.id} className="flex flex-wrap items-center gap-2 px-4 py-2.5 text-[11.5px]">
                <span className="font-mono text-[10px] text-faint">{fmtTime(e.created_at)}</span>
                <span className="font-medium">{e.action.replace(/_/g, " ")}</span>
                <span className="min-w-0 flex-1 truncate text-muted">{e.detail}</span>
              </div>
            )) : <div className="p-4 text-[11.5px] text-faint">No post-deployment modifications yet.</div>}
          </div>
        </Card>
      </div>

      <div className="flex justify-end">
        <Link to="/post-deployment" className="text-[11.5px] text-sky hover:underline">
          Open the organisation-wide post-deployment centre <ArrowUpRight size={12} className="inline" />
        </Link>
      </div>

      {selected ? (
        <TicketDrawer ticketKey={selected} onClose={() => setSelected(null)} onChanged={() => query.refetch()} />
      ) : null}
    </div>
  );
}

/* Small reusable filter value lists for the ticket management screen. */
export function ticketFilterOptions() {
  return useMemo(() => ({
    statuses: TICKET_STATUSES.map((s) => ({ value: s, label: s.replace(/_/g, " ") })),
    categories: TICKET_CATEGORIES,
    priorities: TICKET_PRIORITIES.map((p) => ({ value: p, label: p })),
  }), []);
}
