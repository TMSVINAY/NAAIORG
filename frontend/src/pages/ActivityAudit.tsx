import { useDeferredValue, useMemo, useState } from "react";
import { History, RefreshCw, Search } from "lucide-react";
import { getActivity, getAgents, getGovernanceAudit, getProjects } from "../lib/api";
import { useActivityStream, useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { activityOutcome } from "../utils/status.js";
import {
  ActivityTimeline, Badge, Button, Card, CardHeader, DataTable, Drawer, EmptyState, ErrorState,
  FilterDropdown, KV, LoadingState, PageHeader, SearchBar, StatusBadge, Tabs,
} from "../components/ui";
import { FilterPanel } from "../components/enterprise";

function dateToMs(value: string, end = false) {
  if (!value) return undefined;
  const parsed = Date.parse(`${value}T${end ? "23:59:59" : "00:00:00"}`);
  return Number.isNaN(parsed) ? undefined : parsed;
}

export default function ActivityAudit() {
  const [tab, setTab] = useState<"activity" | "audit">("activity");
  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Operations / audit"
        title="Activity and Audit History"
        description="Organisation activity events and the hash-chained audit log. Backend permissions are respected: audit records require CEO or auditor access." />
      <Tabs ariaLabel="History views" active={tab} onChange={(key) => setTab(key as "activity" | "audit")}
        tabs={[
          { key: "activity", label: "Activity history" },
          { key: "audit", label: "Audit log" },
        ]} />
      {tab === "activity" ? <ActivityView /> : <AuditView />}
    </div>
  );
}

function ActivityView() {
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 15000);
  const agents = useLive(["agents"], () => getAgents().catch(() => []), 15000);
  const [projectId, setProjectId] = useState("");
  const [agentId, setAgentId] = useState("");
  const [eventType, setEventType] = useState("");
  const deferredType = useDeferredValue(eventType);
  const [outcome, setOutcome] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [live, setLive] = useState<any[]>([]);

  const params: Record<string, unknown> = { limit: 400 };
  if (projectId) params.project_id = projectId;
  if (agentId) params.agent_id = agentId;
  if (deferredType.trim()) params.event_type = deferredType.trim();
  if (from) params.since = dateToMs(from);
  if (to) params.until = dateToMs(to, true);

  const activity = useLive(["activity", "history", params], () => getActivity(params), 8000);

  useActivityStream((event) => {
    if (!event?.type) return;
    setLive((current) => {
      if (current.some((row) => (row.id && row.id === event.id) || (row.seq && row.seq === event.seq))) {
        return current;
      }
      return [event, ...current].slice(0, 60);
    });
  });

  const projectNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const project of (projects.data || []) as any[]) map[project.id] = project.name;
    return map;
  }, [projects.data]);
  const agentNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const agent of (agents.data || []) as any[]) map[agent.id] = agent.name;
    return map;
  }, [agents.data]);

  const rows = useMemo(() => {
    const merged = [...live, ...((activity.data || []) as any[])];
    const seen = new Set<string>();
    const unique = merged.filter((event) => {
      const key = String(event.id ?? event.seq ?? `${event.type}-${event.created_at}`);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    return unique.filter((event) => {
      if (outcome && activityOutcome(event) !== outcome) return false;
      const since = dateToMs(from);
      const until = dateToMs(to, true);
      if (since !== undefined && event.created_at < since) return false;
      if (until !== undefined && event.created_at > until) return false;
      return true;
    });
  }, [live, activity.data, outcome, from, to]);

  const eventTypes = useMemo(() => {
    const set = new Set<string>();
    for (const event of ((activity.data || []) as any[])) if (event.type) set.add(event.type);
    return [...set].sort();
  }, [activity.data]);

  return (
    <div className="space-y-4">
      {activity.error ? <ErrorState message={(activity.error as Error).message} onRetry={() => activity.refetch()} /> : null}
      <FilterPanel summary={`${rows.length} event(s)`}>
        <SearchBar value={eventType} onChange={setEventType} placeholder="Event type…" className="w-[180px]" />
        <FilterDropdown label="Event" value={eventType} onChange={setEventType}
          options={eventTypes.map((type) => ({ value: type, label: type }))} />
        <FilterDropdown label="Project" value={projectId} onChange={setProjectId}
          options={((projects.data || []) as any[]).map((p) => ({ value: p.id, label: p.name }))} />
        <FilterDropdown label="Agent" value={agentId} onChange={setAgentId}
          options={((agents.data || []) as any[]).map((a: any) => ({ value: a.id, label: a.name }))} />
        <FilterDropdown label="Outcome" value={outcome} onChange={setOutcome}
          options={[
            { value: "success", label: "Success" }, { value: "failure", label: "Failure" },
            { value: "attention", label: "Attention" }, { value: "info", label: "Info" },
          ]} />
        <label className="flex h-8 items-center gap-1.5 border border-line-strong bg-paper px-2 text-[10.5px] text-muted">
          From
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From date"
            className="bg-transparent text-[10.5px] text-ink outline-none" />
        </label>
        <label className="flex h-8 items-center gap-1.5 border border-line-strong bg-paper px-2 text-[10.5px] text-muted">
          To
          <input type="date" value={to} onChange={(e) => setTo(e.target.value)} aria-label="To date"
            className="bg-transparent text-[10.5px] text-ink outline-none" />
        </label>
        <Button size="sm" variant="ghost"
          onClick={() => { setEventType(""); setProjectId(""); setAgentId(""); setOutcome(""); setFrom(""); setTo(""); }}
          disabled={!eventType && !projectId && !agentId && !outcome && !from && !to}>Clear filters</Button>
        <Button size="sm" onClick={() => activity.refetch()}><RefreshCw size={12} />Refresh</Button>
      </FilterPanel>

      {activity.isLoading && !activity.data ? <LoadingState rows={8} /> : (
        <div className="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
          <Card>
            <CardHeader eyebrow="Event log" title="Activity events" />
            <DataTable rows={rows} rowKey={(row: any) => String(row.id ?? row.seq)}
              pageSize={20} initialSort={{ key: "created_at", dir: "desc" }}
              empty={<EmptyState icon={<History size={15} />} title="No activity matches" hint="Adjust the filters." />}
              columns={[
                { key: "created_at", label: "Time", get: (row: any) => row.created_at,
                  render: (row: any) => <span className="whitespace-nowrap font-mono text-[10px] text-muted">{fmtTime(row.created_at)}</span> },
                { key: "type", label: "Event", render: (row: any) => (
                  <div className="flex items-center gap-2">
                    <Badge tone={activityOutcome(row) === "failure" ? "danger" : activityOutcome(row) === "success" ? "ok" : "neutral"}>
                      {row.type}
                    </Badge>
                  </div>
                ) },
                { key: "summary", label: "Summary", render: (row: any) => (
                  <div className="min-w-0">
                    <div className="text-[11.5px]">{row.summary || "—"}</div>
                    {row.payload && Object.keys(row.payload).length ? (
                      <div className="mt-0.5 line-clamp-1 font-mono text-[9.5px] text-faint">
                        {JSON.stringify(row.payload).slice(0, 140)}
                      </div>
                    ) : null}
                  </div>
                ) },
                { key: "project_id", label: "Project", className: "hidden lg:table-cell", render: (row: any) =>
                  row.project_id ? (projectNames[row.project_id] || row.project_id) : "—" },
                { key: "agent_id", label: "Agent", className: "hidden xl:table-cell", render: (row: any) =>
                  row.agent_id ? (agentNames[row.agent_id] || row.agent_id) : "—" },
              ]} />
          </Card>
          <Card>
            <CardHeader eyebrow="Live stream" title="Recent timeline"
              action={<Badge tone="ok" dot>streaming</Badge>} />
            <div className="p-4"><ActivityTimeline items={rows.slice(0, 18)} /></div>
          </Card>
        </div>
      )}
    </div>
  );
}

function AuditView() {
  const [search, setSearch] = useState("");
  const [entityType, setEntityType] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [selected, setSelected] = useState<any>(null);

  const audit = useLive(
    ["governance-audit", "page"],
    () => getGovernanceAudit({ limit: 500 }),
    30000,
    { retry: false },
  );

  const forbidden = (audit.error as any)?.status === 403;
  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const since = dateToMs(from);
    const until = dateToMs(to, true);
    return ((audit.data || []) as any[]).filter((row) => {
      if (entityType && row.entity_type !== entityType) return false;
      if (since !== undefined && row.ts < since) return false;
      if (until !== undefined && row.ts > until) return false;
      if (!needle) return true;
      return `${row.action} ${row.actor_type} ${row.actor_id || ""} ${row.entity_type || ""} ${row.entity_id || ""}`
        .toLowerCase()
        .includes(needle);
    });
  }, [audit.data, search, entityType, from, to]);

  const entityTypes = useMemo(() => {
    const set = new Set<string>();
    for (const row of ((audit.data || []) as any[])) if (row.entity_type) set.add(row.entity_type);
    return [...set].sort();
  }, [audit.data]);

  return (
    <div className="space-y-4">
      {forbidden ? (
        <Card>
          <EmptyState icon={<Search size={15} />} title="Audit log access is restricted"
            hint="The backend audit API allows only CEO and auditor roles. Sign in with an authorised account to view audit records." />
        </Card>
      ) : (
        <>
          {audit.error ? <ErrorState message={(audit.error as Error).message} onRetry={() => audit.refetch()} /> : null}
          <FilterPanel summary={`${rows.length} of ${(audit.data || []).length} audit rows`}>
            <SearchBar value={search} onChange={setSearch} placeholder="Search action, actor, entity…" className="w-[230px]" />
            <FilterDropdown label="Entity" value={entityType} onChange={setEntityType}
              options={entityTypes.map((type) => ({ value: type, label: type }))} />
            <label className="flex h-8 items-center gap-1.5 border border-line-strong bg-paper px-2 text-[10.5px] text-muted">
              From
              <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="From date"
                className="bg-transparent text-[10.5px] text-ink outline-none" />
            </label>
            <label className="flex h-8 items-center gap-1.5 border border-line-strong bg-paper px-2 text-[10.5px] text-muted">
              To
              <input type="date" value={to} onChange={(e) => setTo(e.target.value)} aria-label="To date"
                className="bg-transparent text-[10.5px] text-ink outline-none" />
            </label>
            <Button size="sm" variant="ghost" onClick={() => { setSearch(""); setEntityType(""); setFrom(""); setTo(""); }}
              disabled={!search && !entityType && !from && !to}>Clear filters</Button>
            <Button size="sm" onClick={() => audit.refetch()}><RefreshCw size={12} />Refresh</Button>
          </FilterPanel>
          <Card>
            {audit.isLoading && !audit.data ? <div className="p-4"><LoadingState rows={8} /></div> : (
              <DataTable rows={rows} rowKey={(row: any) => String(row.id ?? row.seq)} onRow={setSelected}
                pageSize={20} initialSort={{ key: "seq", dir: "desc" }}
                empty={<EmptyState icon={<History size={15} />} title="No audit records match" />}
                columns={[
                  { key: "seq", label: "#", render: (row: any) => <span className="font-mono text-[10px] text-faint">#{row.seq}</span> },
                  { key: "ts", label: "Time", get: (row: any) => row.ts,
                    render: (row: any) => <span className="whitespace-nowrap font-mono text-[10px] text-muted">{fmtTime(row.ts)}</span> },
                  { key: "action", label: "Action", render: (row: any) => <span className="font-medium text-[11.5px]">{row.action}</span> },
                  { key: "actor_id", label: "Actor", render: (row: any) => (
                    <span className="text-[11px] text-muted">{row.actor_type}:{row.actor_id || "system"}</span>
                  ) },
                  { key: "entity_type", label: "Entity", className: "hidden md:table-cell", render: (row: any) => (
                    <span className="font-mono text-[10px] text-faint">{row.entity_type || "—"}{row.entity_id ? `:${String(row.entity_id).slice(0, 12)}` : ""}</span>
                  ) },
                  { key: "hash", label: "Hash", className: "hidden xl:table-cell", render: (row: any) => (
                    <span className="font-mono text-[9.5px] text-faint">{String(row.hash || "").slice(0, 12)}</span>
                  ) },
                ]} />
            )}
          </Card>
          <p className="m-0 text-[10.5px] text-faint">
            Audit records are hash-chained by the backend. The audit API is read-only here; permission denials are enforced server-side.
          </p>
        </>
      )}

      {selected ? (
        <Drawer title={`Audit #${selected.seq} · ${selected.action}`} subtitle={fmtTime(selected.ts)} onClose={() => setSelected(null)} width="620px">
          <div className="space-y-4">
            <KV columns={2} rows={[
              ["Actor", `${selected.actor_type}:${selected.actor_id || "system"}`],
              ["Entity", `${selected.entity_type || "—"}${selected.entity_id ? ` · ${selected.entity_id}` : ""}`],
              ["Request ID", <span className="font-mono text-[10px]">{selected.request_id || "—"}</span>],
              ["Record hash", <span className="font-mono text-[10px]">{selected.hash || "—"}</span>],
              ["Previous hash", <span className="font-mono text-[10px]">{selected.prev_hash || "—"}</span>],
            ]} />
            <section>
              <div className="eyebrow mb-1.5">Before</div>
              <pre className="doc-view max-h-[200px]">{JSON.stringify(selected.before ?? null, null, 2)}</pre>
            </section>
            <section>
              <div className="eyebrow mb-1.5">After</div>
              <pre className="doc-view max-h-[260px]">{JSON.stringify(selected.after ?? null, null, 2)}</pre>
            </section>
          </div>
        </Drawer>
      ) : null}
    </div>
  );
}
