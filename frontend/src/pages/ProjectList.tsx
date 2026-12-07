import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { FolderKanban, LayoutGrid, List, Plus } from "lucide-react";
import { getProjects } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import {
  Button, Card, DataTable, EmptyState, ErrorState, FilterDropdown, LoadingState, PageHeader,
  ProgressBar, SearchBar, StatusBadge, Tabs,
} from "../components/ui";
import { ProjectActions, ProjectCard } from "../components/cards";

const STATUSES = ["draft", "awaiting_requirements", "analysis", "architecture", "development",
  "qa", "security", "documentation", "deployment_prep", "release_review", "completed", "paused", "failed", "cancelled"];

export default function ProjectList() {
  const nav = useNavigate();
  const projects = useLive(["projects"], getProjects, 6000);
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [scope, setScope] = useState("all");
  const [view, setView] = useState<"table" | "grid">("table");

  const rows = useMemo(() => {
    const all: any[] = projects.data || [];
    const q = query.trim().toLowerCase();
    return all.filter((p) => {
      const s = p.effective_status || p.status;
      if (status && s !== status) return false;
      if (scope === "active" && (["completed", "failed", "cancelled"].includes(s) || p.paused)) return false;
      if (scope === "completed" && s !== "completed") return false;
      if (!q) return true;
      return `${p.name} ${p.slug} ${p.description || ""}`.toLowerCase().includes(q);
    }).sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));
  }, [projects.data, query, status, scope]);

  if (projects.isLoading && !projects.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="Delivery / portfolio" title="Projects"
        description={`${rows.length} of ${(projects.data || []).length} projects. Actions follow the persisted lifecycle state — the UI never invents transitions.`}
        actions={<Button variant="signal" size="sm" onClick={() => nav("/new-project")}><Plus size={13} />New project</Button>} />

      {projects.error ? <ErrorState message={(projects.error as Error).message} onRetry={() => projects.refetch()} /> : null}

      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5">
          <Tabs ariaLabel="Project scope" active={scope} onChange={setScope} tabs={[
            { key: "all", label: "All" }, { key: "active", label: "Active" }, { key: "completed", label: "Completed" },
          ]} />
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <SearchBar value={query} onChange={setQuery} placeholder="Search projects…" className="w-[190px]" />
            <FilterDropdown label="Stage" value={status} onChange={setStatus}
              options={STATUSES.map((s) => ({ value: s, label: s.replace(/_/g, " ") }))} />
            <div className="flex border border-line-strong">
              <button onClick={() => setView("grid")} aria-label="Grid view" aria-pressed={view === "grid"}
                className={`grid h-8 w-8 place-items-center ${view === "grid" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}>
                <LayoutGrid size={14} />
              </button>
              <button onClick={() => setView("table")} aria-label="Table view" aria-pressed={view === "table"}
                className={`grid h-8 w-8 place-items-center ${view === "table" ? "bg-ink text-paper" : "text-muted hover:text-ink"}`}>
                <List size={14} />
              </button>
            </div>
          </div>
        </div>

        {view === "grid" ? (
          <div className="grid gap-3 p-4 sm:grid-cols-2 xl:grid-cols-3">
            {rows.map((p) => <ProjectCard key={p.id} project={p} onChanged={() => projects.refetch()} />)}
            {!rows.length ? (
              <div className="sm:col-span-2 xl:col-span-3">
                <EmptyState icon={<FolderKanban size={15} />} title="No projects match" hint="Adjust the filters or start a new delivery." />
              </div>
            ) : null}
          </div>
        ) : (
          <DataTable rows={rows} rowKey={(p) => p.id} onRow={(p) => nav(`/projects/${p.id}`)} pageSize={12}
            empty={<EmptyState icon={<FolderKanban size={15} />} title="No projects match" />}
            columns={[
              { key: "name", label: "Project", render: (p) => (<><strong className="text-[12px] font-semibold">{p.name}</strong><div className="font-mono text-[10px] text-faint">{p.slug}</div></>) },
              { key: "effective_status", label: "Stage", get: (p) => p.effective_status || p.status, render: (p) => <StatusBadge status={p.effective_status || p.status} /> },
              { key: "progress_pct", label: "Progress", get: (p) => p.progress_pct, width: "170px", className: "hidden sm:table-cell", render: (p) => <ProgressBar value={p.progress_pct} label="" /> },
              { key: "tasks_completed", label: "Tasks", get: (p) => p.tasks_completed, align: "right", className: "hidden md:table-cell", render: (p) => <span className="font-mono">{p.tasks_completed || 0}/{p.tasks_total || 0}</span> },
              { key: "open_questions", label: "Qs", get: (p) => p.open_questions || 0, align: "right", className: "hidden lg:table-cell", render: (p) => <span className="font-mono">{p.open_questions || 0}</span> },
              { key: "updated_at", label: "Updated", get: (p) => p.updated_at, className: "hidden min-[1100px]:table-cell", render: (p) => <span className="whitespace-nowrap text-[11px] text-muted">{fmtTime(p.updated_at)}</span> },
              { key: "actions", label: "", sortable: false, render: (p) => <div onClick={(e) => e.stopPropagation()}><ProjectActions project={p} onChanged={() => projects.refetch()} compact /></div> },
            ]} />
        )}
      </Card>
    </div>
  );
}
