import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { ClipboardCheck, RefreshCw } from "lucide-react";
import { getLifecyclePhases, getProject, getProjects } from "../lib/api";
import { useLive } from "../lib/queries";
import {
  Badge, Button, Card, EmptyState, ErrorState, LoadingState, PageHeader, StatusBadge,
} from "../components/ui";
import { PhaseSelector, ProjectSelector, QualityEvidencePanel } from "../components/quality";

export default function QualityEvidence() {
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
    const match = catalogue.find((phase) => phase.key === project.data?.status);
    return match?.phase_number || 1;
  }, [catalogue, project.data?.status]);
  const effectivePhase = phaseSelection || activePhaseNumber;

  useEffect(() => { setPhaseSelection(0); }, [selectedProjectId]);

  if (projects.isLoading && !projects.data) return <LoadingState rows={8} />;
  if (projects.error && !projects.data) {
    return <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} />;
  }
  if (!selectedProjectId) {
    return (
      <div className="space-y-5">
        <PageHeader eyebrow="Engineering / quality" title="Quality and Evidence"
          description="Quality gates and completion evidence from the backend quality engine." />
        <Card>
          <EmptyState icon={<ClipboardCheck size={16} />} title="No projects yet"
            hint="Create a project to inspect its quality gates and evidence."
            action={<Button asChild variant="signal"><Link to="/new-project">New project</Link></Button>} />
        </Card>
      </div>
    );
  }

  const p: any = project.data;
  const activePhase = catalogue.find((phase) => phase.key === p?.status);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Engineering / quality"
        title="Quality and Evidence"
        description="Seven mandatory gates from the backend quality engine: completion evidence, independent review, tests, security, requirements traceability, deliverables and repository verification. The frontend never calculates pass or fail."
        actions={
          <>
            <ProjectSelector projects={projectList} value={selectedProjectId} onChange={setProjectId} />
            <PhaseSelector phases={catalogue} value={effectivePhase} onChange={setPhaseSelection} />
            <Button size="sm" onClick={() => project.refetch()}><RefreshCw size={12} />Refresh</Button>
          </>
        } />

      {project.error ? <ErrorState message={(project.error as Error).message} onRetry={() => project.refetch()} /> : null}

      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="neutral">Project: {p?.name || "—"}</Badge>
        {p ? <StatusBadge status={p.effective_status || p.status} /> : null}
        <Badge tone="neutral">Phase {effectivePhase}: {catalogue.find((x) => x.phase_number === effectivePhase)?.label || "—"}</Badge>
        {activePhase ? <Badge tone="info">current phase: {activePhase.label}</Badge> : null}
      </div>

      {p ? (
        <QualityEvidencePanel projectId={selectedProjectId} phaseNumber={effectivePhase} />
      ) : project.isLoading ? (
        <LoadingState rows={6} />
      ) : null}
    </div>
  );
}
