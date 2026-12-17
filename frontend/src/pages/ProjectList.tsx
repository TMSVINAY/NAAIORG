import { useDeferredValue, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ChevronLeft, ChevronRight, FolderKanban, LayoutGrid, List, Plus } from "lucide-react";
import { getLifecyclePhases, getPortfolioOverview, getProjects } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime, timeAgo } from "../lib/utils";
import { verificationPresentation } from "../utils/status.js";
import {
  Badge, Button, Card, DataTable, EmptyState, ErrorState, FilterDropdown, LoadingState, PageHeader,
  ProgressBar, SearchBar, StatusBadge, Tabs,
} from "../components/ui";
import { FilterPanel } from "../components/enterprise";
import { ProjectActions, ProjectCard } from "../components/cards";

const STATUSES = ["awaiting_requirements", "analysis", "architecture", "development", "qa", "security",
  "documentation", "deployment_prep", "release_review", "completed", "paused", "failed", "cancelled"];
const ACTIVE_TASK_STATUSES = ["assigned", "in_progress", "under_review", "testing"];

function activeTaskCount(project: any) {
  const byStatus = project.tasks_by_status || {};
  return ACTIVE_TASK_STATUSES.reduce((sum, status) => sum + Number(byStatus[status] || 0), 0);
}

export default function ProjectList() {
  const nav = useNavigate();
  const projects = useLive(["projects"], getProjects, 8000);
  const overview = useLive(["portfolio-overview"], () => getPortfolioOverview().catch(() => null), 20000);
  const phases = useLive(["lifecycle-phases"], () => getLifecyclePhases().catch(() => []), 60000);
  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query);
  const [status, setStatus] = useState("");
  const [scope, setScope] = useState("all");
  const [view, setView] = useState<"table" | "grid">("table");
  const [page, setPage] = useState(0);

  const overviewData: any = (overview.data && typeof overview.data === "object" && !Array.isArray(overview.data)) ? overview.data : {};
  const overviewProjects: Record<string, any> = overviewData.projects || {};
  const phaseLabels: Record<string, string> = useMemo(() => {
    const map: Record<string, string> = {};
    for (const phase of (phases.data || []) as any[]) {
      map[phase.key] = `Phase ${phase.phase_number} · ${phase.label}`;
    }
    return map;
  }, [phases.data]);

  const rows = useMemo(() => {
    const all = Array.isArray(projects.data) ? projects.data : [];
    const q = deferredQuery.trim().toLowerCase();
    return all.filter((p) => {
      const s = p.effective_status || p.status;
      if (status && s !== status) return false;
      if (scope === "active" && (["completed", "failed", "cancelled"].includes(s) || p.paused)) return false;
      if (scope === "completed" && s !== "completed") return false;
      if (scope === "blocked" && !(p.paused || ["paused", "failed"].includes(s))) return false;
      if (!q) return true;
      return `${p.name} ${p.slug} ${p.description || ""} ${p.github_repo_url || ""} ${p.github_working_branch || ""}`
        .toLowerCase()
        .includes(q);
    }).sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));
  }, [projects.data, deferredQuery, status, scope]);

  const pageSize = 12;
  const pages = Math.max(1, Math.ceil(rows.length / pageSize));
  const currentPage = Math.min(page, pages - 1);
  const gridRows = rows.slice(currentPage * pageSize, currentPage * pageSize + pageSize);

  function verificationFor(projectId: string) {
    const info = overviewProjects[projectId];
    if (!info) return null;
    return verificationPresentation(
      info.repository_configured === false ? "not_applicable" : info.repository_status,
    );
  }

  if (projects.isLoading && !projects.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Engineering / portfolio" title="Projects"
        description={`${rows.length} of ${(projects.data || []).length} projects. Repository verification and lifecycle state come from the backend; actions follow the persisted lifecycle policy.`}
        actions={<Button variant="signal" size="sm" onClick={() => nav("/new-project")}><Plus size={13} />New project</Button>} />

      {projects.error ? <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} /> : null}
      {overview.error && !overview.data ? (
        <div className="text-[10.5px] text-amber">Repository verification summary is unavailable right now.</div>
      ) : null}

      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5">
          <Tabs ariaLabel="Project scope" active={scope} onChange={(next) => { setScope(next); setPage(0); }} tabs={[
            { key: "all", label: "All" }, { key: "active", label: "Active" },
            { key: "blocked", label: "Blocked" }, { key: "completed", label: "Completed" },
          ]} />
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <SearchBar value={query} onChange={(value) => { setQuery(value); setPage(0); }}
              placeholder="Search name, repo, branch…" className="w-[220px]" />
            <FilterDropdown label="Phase" value={status} onChange={(value) => { setStatus(value); setPage(0); }}
              options={STATUSES.map((s) => ({ value: s, label: phaseLabels[s] || s.replace(/_/g, " ") }))} />
            <div className="flex border border-line-strong">
              <button type="button" onClick={() => setView("grid")} aria-label="Card view" aria-pressed={view === "grid"}
                className={`grid h-8 w-8 place-items-center ${view === "grid" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}>
                <LayoutGrid size={14} />
              </button>
              <button type="button" onClick={() => setView("table")} aria-label="Table view" aria-pressed={view === "table"}
                className={`grid h-8 w-8 place-items-center ${view === "table" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}>
                <List size={14} />
              </button>
            </div>
          </div>
        </div>

        <div className="border-b border-line px-4 py-2">
          <FilterPanel summary={`${rows.length} shown`}>
            <span className="text-[10.5px] text-faint">
              Search, scope and phase filters apply to both views. Sort table columns by clicking headers.
            </span>
            {(query || status || scope !== "all") ? (
              <Button size="sm" variant="ghost" onClick={() => { setQuery(""); setStatus(""); setScope("all"); setPage(0); }}>
                Clear filters
              </Button>
            ) : null}
          </FilterPanel>
        </div>

        {view === "grid" ? (
          <>
            <div className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3">
              {gridRows.map((p) => (
                <ProjectCard key={p.id} project={p} onChanged={() => { projects.refetch(); overview.refetch(); }}
                  verification={verificationFor(p.id)} />
              ))}
              {!rows.length ? (
                <div className="sm:col-span-2 xl:col-span-3">
                  <EmptyState icon={<FolderKanban size={15} />} title="No projects match"
                    hint="Adjust the filters or start a new delivery." />
                </div>
              ) : null}
            </div>
            {rows.length > pageSize ? (
              <div className="flex items-center justify-between gap-3 border-t border-line px-3 py-2 text-[11px] text-faint">
                <span className="font-mono">{currentPage * pageSize + 1}–{Math.min(rows.length, (currentPage + 1) * pageSize)} of {rows.length}</span>
                <div className="flex items-center gap-1">
                  <Button size="icon-sm" variant="ghost" disabled={currentPage === 0}
                    onClick={() => setPage(currentPage - 1)} aria-label="Previous page"><ChevronLeft size={14} /></Button>
                  <span className="font-mono">{currentPage + 1}/{pages}</span>
                  <Button size="icon-sm" variant="ghost" disabled={currentPage >= pages - 1}
                    onClick={() => setPage(currentPage + 1)} aria-label="Next page"><ChevronRight size={14} /></Button>
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <DataTable rows={rows} rowKey={(p) => p.id} onRow={(p) => nav(`/projects/${p.id}`)} pageSize={12}
            empty={<EmptyState icon={<FolderKanban size={15} />} title="No projects match" />}
            columns={[
              { key: "name", label: "Project", sortable: true, get: (p: any) => p.name, render: (p: any) => (
                <div className="min-w-0 max-w-[260px]">
                  <strong className="text-[12px] font-semibold">{p.name}</strong>
                  <div className="truncate font-mono text-[10px] text-faint">{p.slug}</div>
                  {p.description ? <div className="mt-0.5 line-clamp-1 text-[10px] text-muted">{p.description}</div> : null}
                </div>
              ) },
              { key: "github_repo_url", label: "Repository", className: "hidden xl:table-cell",
                get: (p: any) => p.github_repo_url || "", render: (p: any) => p.github_repo_url ? (
                  <div className="min-w-0">
                    <div className="font-mono text-[10px] text-sky">
                      {p.github_repo_owner && p.github_repo_name ? `${p.github_repo_owner}/${p.github_repo_name}` : p.github_repo_url}
                    </div>
                    <div className="font-mono text-[9.5px] text-faint">branch: {p.github_working_branch || p.github_default_branch || "—"}</div>
                  </div>
                ) : <span className="text-[10px] text-faint">—</span> },
              { key: "current_stage", label: "Lifecycle phase", get: (p: any) => phaseLabels[p.status] || p.status,
                render: (p: any) => (
                  <div className="min-w-0">
                    <div className="text-[10.5px] text-muted">{phaseLabels[p.status] || p.status.replace(/_/g, " ")}</div>
                    <div className="mt-1"><StatusBadge status={p.effective_status || p.status} /></div>
                  </div>
                ) },
              { key: "progress_pct", label: "Progress", get: (p: any) => p.progress_pct, width: "150px",
                className: "hidden sm:table-cell", render: (p: any) => <ProgressBar value={p.progress_pct} label="" /> },
              { key: "active_tasks", label: "Active", sortable: true, align: "right", className: "hidden md:table-cell",
                get: (p: any) => activeTaskCount(p), render: (p: any) => <span className="font-mono">{activeTaskCount(p)}</span> },
              { key: "tasks_failed", label: "Failed", sortable: true, align: "right", className: "hidden md:table-cell",
                get: (p: any) => p.tasks_failed || 0,
                render: (p: any) => <span className={`font-mono ${p.tasks_failed ? "text-rose" : ""}`}>{p.tasks_failed || 0}</span> },
              { key: "repo_verification", label: "Repo verification", sortable: false,
                className: "hidden lg:table-cell", render: (p: any) => {
                  const v = verificationFor(p.id);
                  return v ? <Badge tone={v.tone} dot>{v.label}</Badge> : <span className="text-[10px] text-faint">—</span>;
                } },
              { key: "updated_at", label: "Last activity", get: (p: any) => p.updated_at,
                className: "hidden min-[1250px]:table-cell",
                render: (p: any) => <span className="whitespace-nowrap text-[10.5px] text-muted">{timeAgo(p.updated_at)}</span> },
              { key: "actions", label: "", sortable: false,
                render: (p: any) => <div onClick={(e) => e.stopPropagation()}><ProjectActions project={p} onChanged={() => { projects.refetch(); overview.refetch(); }} compact /></div> },
            ]} />
        )}
      </Card>
      <p className="m-0 text-[10px] text-faint">
        Repository verification states: verified, pending, failed, blocked, stale, not applicable. Not applicable is never shown as verified.
      </p>
    </div>
  );
}
