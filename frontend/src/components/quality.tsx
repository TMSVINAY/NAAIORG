import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight } from "lucide-react";
import { getPhaseQualityGates, getProjectEvidence } from "../lib/api";
import { useLive } from "../lib/queries";
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, LoadingState, StatusBadge } from "./ui";
import { EvidenceViewer, QualityGateCard } from "./enterprise";

/**
 * Reusable quality gate + evidence panel. The backend quality engine is the
 * only authority for pass/fail and `ok`; this component renders its response.
 */
export function QualityEvidencePanel({ projectId, phaseNumber, showEvidence = true }: {
  projectId: string; phaseNumber: number; showEvidence?: boolean;
}) {
  const gates = useLive(
    ["phase-quality-gates", projectId, phaseNumber],
    () => getPhaseQualityGates(projectId, phaseNumber),
    10000,
    { enabled: !!projectId && !!phaseNumber },
  );
  const evidence = useLive(
    ["project-evidence", projectId],
    () => getProjectEvidence(projectId).catch(() => []),
    12000,
    { enabled: !!projectId },
  );

  const gateData: any = gates.data;
  const list: any[] = gateData?.gates || [];
  const phaseEvidence = ((evidence.data || []) as any[]).filter(
    (row) => row.phase_number === phaseNumber,
  );

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          eyebrow={`Quality gates · phase ${phaseNumber}`}
          title="Mandatory quality gates"
          subtitle="Computed by the backend quality engine. Repository-backed completion requires every applicable gate to pass."
          action={gateData ? (
            <Badge tone={gateData.ok ? "ok" : "danger"} dot>
              {gateData.ok ? "All mandatory gates passed" : "Completion blocked"}
            </Badge>
          ) : null}
        />
        {gates.isLoading && !gateData ? <div className="p-4"><LoadingState rows={5} /></div> : null}
        {gates.error && !gateData ? (
          <div className="p-4"><ErrorState message={(gates.error as Error).message} onRetry={() => gates.refetch()} /></div>
        ) : null}
        {gateData ? (
          <div className="space-y-4 p-4">
            {list.length ? (
              <div className="grid gap-3 lg:grid-cols-2">
                {list.map((gate) => <QualityGateCard key={gate.key} gate={gate} />)}
              </div>
            ) : <EmptyState title="No quality gates reported" />}
            {!gateData.ok ? (
              <div className="flex items-start gap-2 border border-rose/40 bg-rose-soft px-3 py-2 text-[11.5px] text-rose">
                <AlertTriangle size={14} className="mt-0.5 shrink-0" />
                <span>
                  Phase completion is blocked by failing mandatory gates. The backend rejects completion until every
                  applicable gate passes.
                </span>
              </div>
            ) : (
              <div className="flex items-center gap-2 border border-forest/40 bg-forest-soft px-3 py-2 text-[11.5px] text-forest">
                <CheckCircle2 size={14} className="shrink-0" />
                <span>All applicable gates passed in the backend quality engine.</span>
              </div>
            )}
          </div>
        ) : null}
      </Card>

      {showEvidence ? (
        <Card>
          <CardHeader
            eyebrow={`Evidence · phase ${phaseNumber}`}
            title={`Completion evidence (${phaseEvidence.length})`}
            subtitle="Recorded evidence with reviewer identity, execution references, commit SHA and verification levels."
            action={<StatusBadge status={phaseEvidence.some((r) => r.valid) ? "verified" : "pending"}
              label={phaseEvidence.some((r) => r.valid) ? "Valid evidence present" : "No valid evidence"} />}
          />
          <div className="p-4">
            {evidence.isLoading && !evidence.data ? <LoadingState rows={4} /> : null}
            {evidence.error && !evidence.data ? (
              <ErrorState message={(evidence.error as Error).message} onRetry={() => evidence.refetch()} />
            ) : null}
            {evidence.data ? <EvidenceViewer records={phaseEvidence} /> : null}
          </div>
        </Card>
      ) : null}
    </div>
  );
}

/** Shared phase selector used by lifecycle, quality and verification pages. */
export function PhaseSelector({ phases, value, onChange }: {
  phases: any[]; value: number; onChange: (value: number) => void;
}) {
  const total = Math.max(1, phases.length || 8);
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Phase selector">
      <Button size="icon-sm" variant="outline" aria-label="Previous phase" disabled={value <= 1}
        onClick={() => onChange(Math.max(1, value - 1))}>
        <ChevronLeft size={13} />
      </Button>
      <select value={value} onChange={(e) => onChange(Number(e.target.value))} aria-label="Phase"
        className="h-8 min-w-[220px] border border-line-strong bg-surface px-2 text-[11.5px] text-ink outline-none focus:border-ink">
        {(phases.length ? phases : Array.from({ length: total }, (_, i) => ({ phase_number: i + 1, label: `Phase ${i + 1}` }))).map((phase: any) => (
          <option key={phase.phase_number} value={phase.phase_number}>
            Phase {phase.phase_number} · {phase.label}
          </option>
        ))}
      </select>
      <Button size="icon-sm" variant="outline" aria-label="Next phase" disabled={value >= total}
        onClick={() => onChange(Math.min(total, value + 1))}>
        <ChevronRight size={13} />
      </Button>
    </div>
  );
}

/** Shared project selector used across global engineering pages. */
export function ProjectSelector({ projects, value, onChange, allowAll = false }: {
  projects: any[]; value: string; onChange: (value: string) => void; allowAll?: boolean;
}) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} aria-label="Project"
      className="h-8 max-w-[280px] border border-line-strong bg-surface px-2 text-[11.5px] text-ink outline-none focus:border-ink">
      {allowAll ? <option value="">All projects</option> : null}
      {!allowAll && !projects.length ? <option value="">No projects</option> : null}
      {projects.map((project: any) => (
        <option key={project.id} value={project.id}>{project.name}</option>
      ))}
    </select>
  );
}
