import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowUpRight, ClipboardList, ExternalLink, FileBarChart, RefreshCw, Rocket, ShieldCheck,
} from "lucide-react";
import { getPostDeploymentOverview, getTickets } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime, timeAgo } from "../lib/utils";
import {
  Badge, Button, Card, CardHeader, EmptyState, ErrorState, FilterDropdown, LoadingState,
  PageHeader, SearchBar, Stat, StatusBadge, Tabs,
} from "../components/ui";
import { TicketDrawer, TicketTable, ReviewBadges } from "../components/postDeployment";

export default function Deployments() {
  const [view, setView] = useState<"projects" | "tickets">("projects");
  const [organisation, setOrganisation] = useState("");
  const [ticketStatus, setTicketStatus] = useState("");
  const [search, setSearch] = useState("");
  const [ticketKey, setTicketKey] = useState<string | null>(null);

  const overview = useLive(
    ["post-deployment-overview", organisation],
    () => getPostDeploymentOverview(organisation || undefined),
    8000,
  );
  const tickets = useLive(
    ["deployments-tickets", organisation, ticketStatus],
    () => getTickets({
      organisation_id: organisation || undefined,
      status: ticketStatus || undefined,
    }).catch(() => []),
    8000,
  );

  const data: any = overview.data || {};
  const projects: any[] = data.projects || [];
  const counts = data.counts || {};
  const organisations: any[] = data.organisations || [];
  const allTickets: any[] = tickets.data || [];

  const filteredTickets = useMemo(() => {
    const needle = search.trim().toLowerCase();
    if (!needle) return allTickets;
    return allTickets.filter((ticket: any) =>
      [ticket.ticket_key, ticket.title, ticket.project_name, ticket.category_label, ticket.assigned_agent_name]
        .some((value) => String(value || "").toLowerCase().includes(needle)));
  }, [allTickets, search]);

  const deploymentFailures = useMemo(
    () => allTickets.filter((ticket: any) =>
      (ticket.deployments || []).some((d: any) => d.status === "failed") ||
      ticket.status === "failed").length,
    [allTickets],
  );

  if (overview.isLoading && !overview.data) return <LoadingState rows={8} />;
  if (overview.error && !overview.data) {
    return <ErrorState message={(overview.error as Error).message} onRetry={() => overview.refetch()} />;
  }

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Operations / delivery"
        title="Deployments"
        description="Completed delivery records, deployment status and post-deployment change deployments. Project status remains completed while maintenance is tracked separately."
        actions={
          <>
            <select value={organisation} onChange={(e) => setOrganisation(e.target.value)}
              aria-label="Filter by organisation"
              className="h-8 border border-line-strong bg-surface px-2 text-[11.5px]">
              <option value="">All organisations</option>
              {organisations.map((org: any) => <option key={org.id} value={org.id}>{org.name}</option>)}
            </select>
            <Button size="sm" onClick={() => { overview.refetch(); tickets.refetch(); }}>
              <RefreshCw size={12} />Refresh
            </Button>
          </>
        } />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Completed projects" value={counts.projects ?? projects.length} icon={<Rocket size={14} />}
          hint="delivery records available" />
        <Stat label="Open tickets" value={counts.open ?? 0} icon={<ClipboardList size={14} />} tone="info"
          hint="awaiting analysis or change" />
        <Stat label="In progress" value={counts.in_progress ?? 0} icon={<ShieldCheck size={14} />} tone="warn"
          hint="assigned, implementing or testing" />
        <Stat label="Deployment failures" value={deploymentFailures} icon={<FileBarChart size={14} />}
          tone={deploymentFailures ? "danger" : undefined} hint="tickets with failed deployment records" />
      </div>

      <Tabs ariaLabel="Deployment views" active={view} onChange={(key) => setView(key as "projects" | "tickets")}
        tabs={[
          { key: "projects", label: `Projects (${projects.length})` },
          { key: "tickets", label: `Ticket deployments (${allTickets.length})` },
        ]} />

      {view === "projects" ? (
        !projects.length ? (
          <Card>
            <EmptyState icon={<Rocket size={16} />} title="No completed projects"
              hint="A project appears here after it reaches the completed stage." />
          </Card>
        ) : (
          <div className="space-y-4">
            {projects.map((project: any) => (
              <Card key={project.id}>
                <CardHeader
                  eyebrow={`${project.organisation_name || "Organisation"} · completed ${project.completion_date ? fmtTime(project.completion_date) : "—"}`}
                  title={<span className="flex flex-wrap items-center gap-2">{project.name} <StatusBadge status={project.status} /></span>}
                  action={
                    <Link to={`/projects/${project.id}#post-deployment`}
                      className="inline-flex h-8 items-center gap-1.5 border border-line-strong bg-surface px-3 text-[11.5px] text-ink hover:border-ink">
                      <ShieldCheck size={13} />Review project <ExternalLink size={11} />
                    </Link>
                  } />
                <div className="grid gap-4 p-4 lg:grid-cols-[1.1fr_1fr]">
                  <div className="space-y-3">
                    <ReviewBadges row={project} />
                    <div className="grid gap-2 text-[11px] text-muted sm:grid-cols-2">
                      <div><span className="eyebrow block">Deployment URL</span>
                        {project.deployment_url ? (
                          <a className="break-all text-sky hover:underline" href={project.deployment_url} target="_blank" rel="noreferrer">
                            {project.deployment_url}
                          </a>
                        ) : "—"}
                      </div>
                      <div><span className="eyebrow block">Production version</span>{project.production_version || "—"}</div>
                      <div><span className="eyebrow block">Last update</span>{timeAgo(project.updated_at || project.completion_date)}</div>
                      <div><span className="eyebrow block">Tickets</span>{project.ticket_counts?.total ?? 0}</div>
                    </div>
                  </div>
                  <div className="border border-line bg-paper p-3">
                    <div className="eyebrow">Deployment package</div>
                    <p className="m-0 mt-1 text-[11px] leading-relaxed text-muted">
                      Docker deployment artefacts, service state, logs and actions are on the project workspace Deployment tab.
                    </p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <Link to={`/projects/${project.id}#deployment`}
                        className="inline-flex h-7 items-center gap-1 border border-line-strong bg-surface px-2.5 text-[11px] hover:border-ink">
                        Open deployment package <ArrowUpRight size={11} />
                      </Link>
                      <Link to={`/projects/${project.id}`}
                        className="inline-flex h-7 items-center gap-1 border border-line-strong bg-surface px-2.5 text-[11px] hover:border-ink">
                        Project workspace
                      </Link>
                    </div>
                  </div>
                </div>
              </Card>
            ))}
          </div>
        )
      ) : (
        <Card>
          <div className="flex flex-wrap items-center gap-2 border-b border-line p-3">
            <SearchBar value={search} onChange={setSearch} placeholder="Search tickets…" className="w-[220px]" />
            <FilterDropdown label="Status" value={ticketStatus} onChange={setTicketStatus}
              options={["open", "analysing", "assigned", "in_progress", "under_testing", "ready_for_review",
                "resolved", "closed", "reopened", "rejected"].map((s) => ({ value: s, label: s.replace(/_/g, " ") }))} />
            <span className="ml-auto font-mono text-[10.5px] text-faint">{filteredTickets.length} shown</span>
          </div>
          {tickets.error ? <ErrorState message={(tickets.error as Error).message} onRetry={() => tickets.refetch()} /> : null}
          <div className="p-2">
            <TicketTable rows={filteredTickets} onOpen={(ticket) => setTicketKey(ticket.ticket_key)}
              emptyHint="Deployment history appears on post-deployment tickets." />
          </div>
          <div className="border-t border-line px-4 py-2.5 text-[10.5px] text-faint">
            <Badge tone="neutral">{allTickets.length} ticket(s)</Badge>
            <Link to="/post-deployment" className="ml-3 text-sky hover:underline">Open post-deployment review centre</Link>
          </div>
        </Card>
      )}

      {ticketKey ? (
        <TicketDrawer ticketKey={ticketKey} onClose={() => setTicketKey(null)}
          onChanged={() => { tickets.refetch(); overview.refetch(); }} />
      ) : null}
    </div>
  );
}
