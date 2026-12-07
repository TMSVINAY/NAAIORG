import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  ClipboardList, ExternalLink, FileBarChart, History, RefreshCw, ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";
import {
  Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, FilterDropdown,
  Input, LoadingState, PageHeader, SearchBar, Stat, StatusBadge, Tabs,
} from "../components/ui";
import {
  ReviewBadges, TicketDrawer, TicketTable, TICKET_CATEGORIES, TICKET_PRIORITIES,
  TICKET_STATUSES,
} from "../components/postDeployment";
import { useLive } from "../lib/queries";
import { getPostDeploymentOverview, getTickets } from "../lib/api";
import { fmtTime, timeAgo } from "../lib/utils";

type View = "overview" | "tickets";

export default function PostDeployment() {
  const [view, setView] = useState<View>("overview");
  const [organisation, setOrganisation] = useState("");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [ticketKey, setTicketKey] = useState<string | null>(null);

  const overview = useLive(
    ["post-deployment-overview", organisation],
    () => getPostDeploymentOverview(organisation || undefined),
    6000,
  );
  const filterParams = useMemo(() => ({
    organisation_id: organisation || undefined,
    status: status || undefined,
    category: category || undefined,
    priority: priority || undefined,
    created_from: from ? new Date(`${from}T00:00:00`).getTime() : undefined,
    created_to: to ? new Date(`${to}T23:59:59`).getTime() : undefined,
  }), [organisation, status, category, priority, from, to]);
  const tickets = useLive(
    ["post-deployment-tickets", filterParams],
    () => getTickets(filterParams),
    5000,
  );

  const data: any = overview.data || {};
  const projects: any[] = data.projects || [];
  const counts = data.counts || {};
  const organisations: any[] = data.organisations || [];
  const allTickets: any[] = tickets.data || [];

  const filteredTickets = useMemo(() => {
    const needle = search.trim().toLowerCase();
    if (!needle) return allTickets;
    return allTickets.filter((t: any) =>
      [t.ticket_key, t.title, t.project_name, t.category_label, t.assigned_agent_name]
        .some((value) => String(value || "").toLowerCase().includes(needle)));
  }, [allTickets, search]);

  function refresh() {
    overview.refetch();
    tickets.refetch();
    toast.success("Post-deployment data refreshed");
  }

  if (overview.isLoading && !overview.data) return <LoadingState rows={8} />;
  if (overview.error && !overview.data) {
    return <ErrorState message={(overview.error as Error).message} onRetry={() => overview.refetch()} />;
  }

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Organisation / post-deployment review"
        title="Post-deployment centre"
        description="Review completed projects, track deployment health and process user feedback as permanent, audited tickets. Project status stays Completed; maintenance progress is tracked separately."
        actions={<>
          <select value={organisation} onChange={(e) => setOrganisation(e.target.value)}
            aria-label="Filter by organisation"
            className="h-8 border border-line-strong bg-surface px-2 text-[11.5px]">
            <option value="">All organisations</option>
            {organisations.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}
          </select>
          <Button variant="outline" onClick={refresh}><RefreshCw size={13} /> Refresh</Button>
        </>}
      />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <Stat label="Completed projects" value={counts.projects ?? projects.length} hint="Reviewable delivery records" />
        <Stat label="Open tickets" value={counts.open ?? 0} tone="info" hint="Awaiting analysis or change" />
        <Stat label="In progress" value={counts.in_progress ?? 0} tone="warn" hint="Assigned, implementing or testing" />
        <Stat label="Resolved" value={counts.resolved ?? 0} tone="ok" hint="Verified and closed changes" />
        <Stat label="Reopened" value={counts.reopened ?? 0} tone="danger" hint="Previously resolved tickets" />
      </div>

      <Tabs ariaLabel="Post-deployment views" active={view} onChange={(k) => setView(k as View)}
        tabs={[
          { key: "overview", label: `Projects (${projects.length})` },
          { key: "tickets", label: `Ticket management (${counts.total ?? allTickets.length})` },
        ]} />

      {view === "overview" ? (
        <div className="space-y-4">
          {!projects.length ? (
            <Card>
              <EmptyState icon={<ClipboardList size={16} />} title="No completed projects"
                hint="Once a project reaches the completed stage, it appears here with its deployment and review controls." />
            </Card>
          ) : projects.map((project) => (
            <Card key={project.id}>
              <CardHeader
                eyebrow={`${project.organisation_name || "Organisation"} · completed ${project.completion_date ? fmtTime(project.completion_date) : "—"}`}
                title={<span className="flex flex-wrap items-center gap-2">{project.name} <StatusBadge status={project.status} /></span>}
                action={<>
                  <Link to={`/projects/${project.id}#post-deployment`}
                    className="inline-flex h-8 items-center gap-1.5 border border-line-strong bg-surface px-3 text-[11.5px] text-ink hover:border-ink">
                    <ShieldCheck size={13} /> Review project <ExternalLink size={11} />
                  </Link>
                </>}
              />
              <div className="grid gap-4 p-4 lg:grid-cols-[1.1fr_1fr]">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <ReviewBadges row={project} />
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <div className="border border-line bg-paper p-2.5">
                      <div className="eyebrow">Deployment</div>
                      <div className="mt-1 text-[11.5px]">
                        {project.deployment_url
                          ? <a className="break-all text-sky hover:underline" href={project.deployment_url} target="_blank" rel="noreferrer">{project.deployment_url}</a>
                          : <span className="text-faint">No URL recorded</span>}
                      </div>
                      <div className="mt-1 font-mono text-[10.5px] text-faint">
                        {project.production_version || "unversioned"} · {project.last_deployment_at ? timeAgo(project.last_deployment_at) : "never deployed"}
                      </div>
                    </div>
                    <div className="border border-line bg-paper p-2.5">
                      <div className="eyebrow">Tickets</div>
                      <div className="mt-1 flex flex-wrap gap-1.5">
                        <Badge tone="info">{project.ticket_counts?.open ?? 0} open</Badge>
                        <Badge tone="warn">{project.ticket_counts?.in_progress ?? 0} in progress</Badge>
                        <Badge tone="ok">{project.ticket_counts?.resolved ?? 0} resolved</Badge>
                      </div>
                    </div>
                  </div>
                  <div>
                    <div className="eyebrow mb-1.5">Latest modifications</div>
                    {(project.latest_modifications || []).length ? (
                      <div className="space-y-1">
                        {project.latest_modifications.slice(0, 3).map((e: any) => (
                          <div key={e.id} className="flex items-center gap-2 text-[11px]">
                            <span className="font-mono text-[10px] text-faint">{timeAgo(e.created_at)}</span>
                            <span className="truncate">{e.action.replace(/_/g, " ")}</span>
                            <span className="min-w-0 flex-1 truncate text-faint">{e.detail}</span>
                          </div>
                        ))}
                      </div>
                    ) : <div className="text-[11px] text-faint">No post-deployment changes yet.</div>}
                  </div>
                </div>
                <div>
                  <div className="eyebrow mb-1.5">Deployment history</div>
                  {(project.deployment_history || []).length ? (
                    <div className="divide-y divide-line border border-line bg-paper">
                      {project.deployment_history.slice(0, 4).map((d: any) => (
                        <div key={d.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-[11px]">
                          <Badge tone={d.status === "deployed" ? "ok" : d.status === "failed" ? "danger" : "warn"}>{d.status}</Badge>
                          <span className="font-mono">{d.version}</span>
                          <span className="text-faint">{fmtTime(d.deployed_at)}</span>
                          {d.url ? <a className="min-w-0 truncate text-sky hover:underline" href={d.url} target="_blank" rel="noreferrer">{d.url}</a> : null}
                        </div>
                      ))}
                    </div>
                  ) : <div className="text-[11px] text-faint">No ticket deployments recorded.</div>}
                </div>
              </div>
            </Card>
          ))}
        </div>
      ) : (
        <Card>
          <CardHeader eyebrow="Feedback" title="Ticket management"
            subtitle="Filter by status, category, priority and date. Each ticket keeps its own workflow, verification and deployment history."
            action={<>
              <Button size="sm" variant="outline" onClick={() => tickets.refetch()}><History size={13} /> Refresh</Button>
            </>} />
          <div className="space-y-3 border-b border-line p-3">
            <div className="flex flex-wrap items-center gap-2">
              <SearchBar value={search} onChange={setSearch} placeholder="Search tickets…" className="min-w-[200px] flex-1" />
              <FilterDropdown label="Status" value={status} onChange={setStatus}
                options={TICKET_STATUSES.map((s) => ({ value: s, label: s.replace(/_/g, " ") }))} />
              <FilterDropdown label="Category" value={category} onChange={setCategory}
                options={TICKET_CATEGORIES} />
              <FilterDropdown label="Priority" value={priority} onChange={setPriority}
                options={TICKET_PRIORITIES.map((p) => ({ value: p, label: p }))} />
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Raised from" className="w-[160px]">
                <Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
              </Field>
              <Field label="Raised to" className="w-[160px]">
                <Input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
              </Field>
              <Button size="sm" variant="ghost" onClick={() => { setFrom(""); setTo(""); setStatus(""); setCategory(""); setPriority(""); setSearch(""); }}>
                Clear filters
              </Button>
              <span className="ml-auto inline-flex items-center gap-1.5 text-[11px] text-faint">
                <FileBarChart size={13} /> {filteredTickets.length} matching ticket(s)
              </span>
            </div>
          </div>
          <div className="p-2">
            <TicketTable rows={filteredTickets} onOpen={(t: any) => setTicketKey(t.ticket_key)}
              emptyHint="No tickets match the current filters." />
          </div>
        </Card>
      )}

      {ticketKey ? (
        <TicketDrawer ticketKey={ticketKey} onClose={() => setTicketKey(null)}
          onChanged={() => { overview.refetch(); tickets.refetch(); }} />
      ) : null}
    </div>
  );
}
