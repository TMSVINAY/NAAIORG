import { useMemo, useState } from "react";
import { Cpu, Pencil } from "lucide-react";
import { toast } from "sonner";
import { getAgents, getModels, patchAgent } from "../lib/api";
import { useLive } from "../lib/queries";
import {
  Badge, Button, Card, CardHeader, ConfirmDialog, DataTable, EmptyState, ErrorState, Field, Input,
  LoadingState, Modal, PageHeader, Select, StatusBadge,
} from "../components/ui";

export default function ModelConfig() {
  const agents = useLive(["agents"], () => getAgents(), 5000);
  const modelsRes = useLive(["models"], getModels, 60000);
  const models: any[] = modelsRes.data?.models || [];

  const [department, setDepartment] = useState("");
  const [bulkModel, setBulkModel] = useState("");
  const [scope, setScope] = useState("filtered");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<any>(null);
  const [editModel, setEditModel] = useState("");
  const [editTier, setEditTier] = useState("worker");
  const [saving, setSaving] = useState(false);
  const [confirmBulk, setConfirmBulk] = useState<{ model_id: string; targets: any[] } | null>(null);

  const rows = useMemo(() => {
    const all: any[] = agents.data || [];
    return department ? all.filter((a) => a.department === department) : all;
  }, [agents.data, department]);
  const departments = useMemo(
    () => [...new Set(((agents.data || []) as any[]).map((a) => a.department).filter(Boolean))].sort() as string[],
    [agents.data],
  );

  async function saveOne() {
    if (!editing) return;
    const model_id = editModel.trim();
    if (!model_id) { toast.error("Model ID is required"); return; }
    setSaving(true);
    try {
      await patchAgent(editing.id, { model_id, model_tier: editTier || editing.model_tier });
      toast.success(`Updated ${editing.name}`);
      setEditing(null);
      agents.refetch();
    } catch (e: any) { toast.error(e.message); }
    finally { setSaving(false); }
  }

  async function bulk() {
    const model_id = bulkModel.trim();
    if (!model_id) { toast.error("Enter a model ID to apply"); return; }
    const targets = scope === "all" ? (agents.data || []) : rows;
    if (!targets.length) { toast.error("No agents to update"); return; }
    setConfirmBulk({ model_id, targets });
  }

  async function applyBulk() {
    if (!confirmBulk) return;
    const { model_id, targets } = confirmBulk;
    setConfirmBulk(null);
    setBusy(true);
    let ok = 0;
    const errors: string[] = [];
    for (const agent of targets) {
      try { await patchAgent(agent.id, { model_id }); ok += 1; }
      catch (e: any) { errors.push(`${agent.name}: ${e.message}`); }
    }
    setBusy(false);
    agents.refetch();
    if (errors.length) toast.error(`Updated ${ok}/${targets.length}. ${errors[0]}`);
    else toast.success(`Updated model for ${ok} agent(s)`);
  }

  if (agents.isLoading && !agents.data) return <LoadingState rows={8} />;

  return (
    <div className="space-y-5">
      <PageHeader eyebrow="System / inference" title="Model configuration"
        description="Inspect and change the model assigned to each agent. Writes go through the real agent API and regenerate agent definitions."
        actions={<Badge tone="accent">{rows.length} agents</Badge>} />

      {agents.error ? <ErrorState message={(agents.error as Error).message} onRetry={() => agents.refetch()} /> : null}

      <Card>
        <CardHeader eyebrow="Bulk operation" title="Apply a model" subtitle="Sets model_id for every selected agent; use per-agent edit for tier changes." />
        <div className="p-4">
          <div className="grid gap-3 sm:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_auto] sm:items-start">
            <div className="min-w-0">
              <Field label="Model ID">
                <Input className="h-[34px]" list="model-options" value={bulkModel} onChange={(e) => setBulkModel(e.target.value)} placeholder="provider/model-id" />
              </Field>
              <p className="mt-1 text-[11px] leading-relaxed text-faint">
                provider/model, e.g. opencode/deepseek-v4.1-flash-free
              </p>
            </div>
            <Field label="Apply to">
              <Select className="h-[34px]" value={scope} onChange={(e) => setScope(e.target.value)}>
                <option value="filtered">Filtered agents ({rows.length})</option>
                <option value="all">All agents ({(agents.data || []).length})</option>
              </Select>
            </Field>
            <div className="flex flex-col">
              <span className="mb-1.5 hidden text-[11px] font-semibold uppercase tracking-[0.07em] text-muted sm:block" aria-hidden="true">&nbsp;</span>
              <Button className="h-[34px]" variant="signal" disabled={busy || !bulkModel.trim()} onClick={bulk}>
                {busy ? "Applying…" : "Apply model"}
              </Button>
            </div>
          </div>
        </div>
        <datalist id="model-options">
          {models.map((m) => <option key={m.id} value={m.id}>{m.name}{m.status && m.status !== "active" ? ` (${m.status})` : ""}</option>)}
        </datalist>
        {modelsRes.data?.error ? <p className="m-0 border-t border-line px-4 py-2 text-[10.5px] text-faint">Model suggestions unavailable: {modelsRes.data.error}</p> : null}
      </Card>

      <div className="flex flex-wrap items-center gap-3">
        <Select value={department} onChange={(e) => setDepartment(e.target.value)} className="max-w-[240px]">
          <option value="">All departments</option>
          {departments.map((d) => <option key={d} value={d}>{d}</option>)}
        </Select>
        <span className="font-mono text-[10.5px] text-faint">{rows.length} agent(s)</span>
      </div>

      <Card>
        <DataTable rows={rows} rowKey={(a: any) => a.id} pageSize={20}
          empty={<EmptyState title="No agents found" />}
          columns={[
            { key: "name", label: "Agent", render: (a: any) => (<><strong className="text-[11.5px]">{a.name}</strong><div className="font-mono text-[9.5px] text-faint">{a.agent_key}</div></>) },
            { key: "department", label: "Department", className: "hidden sm:table-cell" },
            { key: "status", label: "Status", render: (a: any) => <StatusBadge status={a.status} /> },
            { key: "model_tier", label: "Tier", className: "hidden lg:table-cell", render: (a: any) => <Badge>{a.model_tier || "—"}</Badge> },
            { key: "model_id", label: "Model", className: "hidden min-[1100px]:table-cell", render: (a: any) => <span className="font-mono text-[10px] text-muted">{a.model_id || "—"}</span> },
            { key: "steps_limit", label: "Steps", align: "right", className: "hidden md:table-cell", render: (a: any) => <span className="font-mono">{a.steps_limit ?? "—"}</span> },
            { key: "edit", label: "", sortable: false, render: (a: any) => (
              <Button size="sm" variant="ghost" onClick={(e) => {
                e.stopPropagation();
                setEditing(a); setEditModel(a.model_id || ""); setEditTier(a.model_tier || "worker");
              }}><Pencil size={11} />Edit</Button>
            ) },
          ]} />
      </Card>

      {editing ? (
        <Modal title={`Edit model · ${editing.name}`} subtitle={<span className="font-mono">{editing.agent_key} · {editing.department}</span>}
          onClose={() => !saving && setEditing(null)}
          footer={<>
            <Button onClick={() => setEditing(null)} disabled={saving}>Cancel</Button>
            <Button variant="signal" onClick={saveOne} disabled={saving || !editModel.trim()} loading={saving}>Save</Button>
          </>}>
          <div className="space-y-4">
            <Field label="Model ID" hint="Provider/model used for this agent's OpenCode sessions.">
              <Input list="model-options" value={editModel} onChange={(e) => setEditModel(e.target.value)} placeholder="provider/model-id" />
            </Field>
            <Field label="Model tier" hint="Tier label stored on the agent.">
              <Select value={editTier} onChange={(e) => setEditTier(e.target.value)}>
                <option value="manager">manager</option>
                <option value="architect">architect</option>
                <option value="worker">worker</option>
              </Select>
            </Field>
          </div>
        </Modal>
      ) : null}

      {confirmBulk ? (
        <ConfirmDialog title="Bulk model update" action={`apply ${confirmBulk.model_id}`} target={`${confirmBulk.targets.length} agent(s)`}
          consequences="Each agent definition is regenerated with the selected model. Project data is unchanged."
          confirmLabel="Apply model" danger={false} busy={busy} onConfirm={applyBulk} onClose={() => setConfirmBulk(null)} />
      ) : null}

      <Card className="p-4">
        <div className="flex items-start gap-2.5 text-[11px] leading-relaxed text-muted">
          <Cpu size={14} className="mt-0.5 shrink-0 text-faint" />
          <p className="m-0">
            Model changes take effect on the next execution. Running sessions keep their current model until they finish.
            Fallback models are applied per task when a provider returns a rate limit.
          </p>
        </div>
      </Card>
    </div>
  );
}
