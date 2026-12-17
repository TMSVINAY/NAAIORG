import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { History, RefreshCw, ShieldCheck } from "lucide-react";
import {
  getGovernanceAudit, getLifecyclePhases, getProject, getProjects, getRepositoryVerification,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { verificationPresentation } from "../utils/status.js";
import {
  Badge, Button, Card, CardHeader, EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge,
} from "../components/ui";
import { RepositoryStatusPanel } from "../components/enterprise";
import { PhaseSelector, ProjectSelector } from "../components/quality";

export default function RepositoryVerification() {
  const projects = useLive(["projects"], getProjects, 10000);
  const phases = useLive(["lifecycle-phases"], () => getLifecyclePhases().catch(() => []), 60000);
  const [projectId, setProjectId] = useState("");
  const [phaseSelection, setPhaseSelection] = useState(0);

  const projectList: any[] = projects.data || [];
  const catalogue: any[] = phases.data || [];
  const selectedProjectId = projectId || projectList[0]?.id || "";

  const project = useLive(
    ["project", selectedProjectId],
    () => getProject(selectedProjectId),
    8000,
    { enabled: !!selectedProjectId },
  );
  const activePhaseNumber = useMemo(() => {
    const status = project.data?.status;
    const match = catalogue.find((phase) => phase.key === status);
    return match?.phase_number || 1;
  }, [catalogue, project.data?.status]);
  const effectivePhase = phaseSelection || activePhaseNumber;

  useEffect(() => { setPhaseSelection(0); }, [selectedProjectId]);

  const verification = useLive(
    ["project-repository-verification", selectedProjectId, effectivePhase],
    () => getRepositoryVerification(selectedProjectId, effectivePhase),
    15000,
    { enabled: !!selectedProjectId && !!effectivePhase },
  );
  const audit = useLive(
    ["verification-audit", selectedProjectId],
    () => getGovernanceAudit({ entity_type: "project", entity_id: selectedProjectId, limit: 30 }),
    20000,
    { enabled: !!selectedProjectId, retry: false },
  );

  if (projects.isLoading && !projects.data) return <LoadingState rows={8} />;
  if (projects.error && !projects.data) {
    return <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} />;
  }
  if (!selectedProjectId) {
    return (
      <div className="space-y-5">
        <PageHeader eyebrow="Engineering / repository" title="Repository Verification"
          description="Verify repository identity, pinned commit, Git changes, deliverables and requirement traceability." />
        <Card>
          <EmptyState icon={<ShieldCheck size={16} />} title="No projects yet"
            hint="Create a project with a GitHub repository to verify it."
            action={<Button asChild variant="signal"><Link to="/new-project">New project</Link></Button>} />
        </Card>
      </div>
    );
  }

  const snapshot: any = verification.data;
  const auditRows: any[] = Array.isArray(audit.data) ? audit.data.filter((row) =>
    String(row.action || "").startsWith("repository.") ||
    String(row.action || "").startsWith("phase.completion") ||
    String(row.action || "").startsWith("phase.started"),
  ) : [];
  const auditForbidden = (audit.error as any)?.status === 403;

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Engineering / repository"
        title="Repository Verification"
        description="Read-only repository verification from the Phase 7.1 backend. Repository evidence, file existence, deliverable content review and requirement acceptance are shown as separate levels."
        actions={
          <>
            <ProjectSelector projects={projectList} value={selectedProjectId} onChange={setProjectId} />
            <PhaseSelector phases={catalogue} value={effectivePhase} onChange={setPhaseSelection} />
            <Button size="sm" onClick={() => { verification.refetch(); audit.refetch(); }}>
              <RefreshCw size={12} />Refresh
            </Button>
          </>
        } />

      <Card>
        <CardHeader eyebrow="State reference" title="Verification states"
          subtitle="Not applicable means no repository is configured. It is never displayed as verified." />
        <div className="grid gap-px bg-line sm:grid-cols-3 xl:grid-cols-6">
          {["verified", "pending", "failed", "blocked", "stale", "not_applicable"].map((state) => {
            const presentation = verificationPresentation(state);
            return (
              <div key={state} className="bg-surface p-3">
                <Badge tone={presentation.tone} dot>{presentation.label}</Badge>
                <p className="m-0 mt-1.5 text-[10px] leading-relaxed text-muted">
                  {state === "not_applicable" ? "No repository configured; gate does not apply and is not verified."
                    : state === "verified" ? "Repository, branch and commit match the pinned context."
                      : state === "stale" ? "Checkout moved after the pinned phase commit."
                        : state === "blocked" ? "Checkout missing or unreadable; verification cannot run."
                          : state === "failed" ? "Identity or reported changes did not verify."
                            : "Verification has not completed yet."}
                </p>
              </div>
            );
          })}
        </div>
      </Card>

      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="neutral">Project: {project.data?.name || "—"}</Badge>
        <Badge tone="neutral">Phase {effectivePhase} of {catalogue.length || 8}</Badge>
        {snapshot?.status ? <StatusBadge status={snapshot.status} /> : null}
      </div>

      {verification.error && !snapshot ? (
        <ErrorState message={(verification.error as Error).message} onRetry={() => verification.refetch()} />
      ) : (
        <RepositoryStatusPanel snapshot={snapshot} loading={verification.isLoading}
          error={(verification.error as Error | null)?.message} onRetry={() => verification.refetch()} />
      )}

      <Card>
        <CardHeader eyebrow="Persistent audit" title="Recent verification audit history"
          subtitle="Recorded through the existing hash-chained audit log when verification state changes, phase starts, or completion is blocked or permitted."
          action={<Badge tone="neutral"><History size={11} className="mr-1 inline" />{auditRows.length} event(s)</Badge>} />
        <div className="p-4">
          {auditForbidden ? (
            <EmptyState title="Audit history requires CEO or auditor access"
              hint="The backend audit API enforces role permissions. Ask an administrator for access." />
          ) : audit.error && !audit.data ? (
            <ErrorState message={(audit.error as Error).message} onRetry={() => audit.refetch()} />
          ) : auditRows.length ? (
            <div className="divide-y divide-line border border-line">
              {auditRows.map((row) => (
                <div key={row.id} className="flex flex-wrap items-start gap-2 px-3 py-2">
                  <span className="font-mono text-[9.5px] text-faint">#{row.seq}</span>
                  <Badge tone={/blocked|failed|stale/.test(row.action) ? "danger" : /succeeded|permitted/.test(row.action) ? "ok" : "neutral"}>
                    {String(row.action).replace(/^repository\./, "").replace(/_/g, " ")}
                  </Badge>
                  <div className="min-w-0 flex-1 text-[10.5px] text-muted">
                    <span className="font-mono">{row.actor_type}:{row.actor_id || "system"}</span>
                    {row.after?.status ? ` · status ${row.after.status}` : ""}
                    {row.after?.phase_number ? ` · phase ${row.after.phase_number}` : ""}
                    {Array.isArray(row.after?.reasons) && row.after.reasons.length
                      ? ` · ${row.after.reasons.slice(0, 2).join("; ")}` : ""}
                    {row.after?.detail ? ` · ${String(row.after.detail).slice(0, 120)}` : ""}
                  </div>
                  <span className="whitespace-nowrap font-mono text-[9.5px] text-faint">{fmtTime(row.ts)}</span>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState title="No verification audit entries yet"
              hint="Entries are written when the verification state changes or a phase action is attempted." />
          )}
        </div>
      </Card>
    </div>
  );
}
