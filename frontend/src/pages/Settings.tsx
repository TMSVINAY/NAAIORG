import { useEffect, useState } from "react";
import { Check, KeyRound, Monitor, Moon, Plus, RefreshCw, Sun, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { getDashboard, getMeta, regenerateAgents, listGitCredentials, createGitCredential, updateGitCredential, deleteGitCredential, testGitCredential } from "../lib/api";
import { useLive } from "../lib/queries";
import { useTheme } from "../lib/utils";
import { Badge, Button, Card, CardHeader, EmptyState, KV, LoadingState, PageHeader } from "../components/ui";

export default function Settings() {
  const meta = useLive(["meta"], getMeta, 10000);
  const dash = useLive(["dashboard"], getDashboard, 10000);
  const { theme, setTheme } = useTheme();
  const [regenerated, setRegenerated] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [creds, setCreds] = useState<any[]>([]);
  const [credBusy, setCredBusy] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<any>({ name: "", provider: "github", auth_method: "https_token", username: "", repository_url: "", token: "", git_name: "", git_email: "", is_default: false });

  async function loadCreds() {
    try { setCreds(await listGitCredentials()); } catch (e: any) { toast.error(e.message); }
  }
  useEffect(() => { loadCreds(); }, []);

  async function saveCred() {
    setCredBusy(true);
    try {
      await createGitCredential({ ...form, project_ids: [] });
      toast.success("Git credential saved");
      setShowForm(false);
      setForm({ name: "", provider: "github", auth_method: "https_token", username: "", repository_url: "", token: "", git_name: "", git_email: "", is_default: false });
      loadCreds();
    } catch (e: any) { toast.error(e.message); }
    finally { setCredBusy(false); }
  }

  async function removeCred(id: string) {
    if (!confirm("Delete this Git credential?")) return;
    try { await deleteGitCredential(id); toast.success("Deleted"); loadCreds(); }
    catch (e: any) { toast.error(e.message); }
  }

  async function testCred(id: string) {
    try { const r: any = await testGitCredential(id); toast.success(`Connection: ${r.status}`); loadCreds(); }
    catch (e: any) { toast.error(e.message); }
  }

  if (meta.isLoading && !meta.data) return <LoadingState rows={6} />;
  const m: any = meta.data || {};

  async function regenerate() {
    setBusy(true);
    try {
      const result: any = await regenerateAgents();
      setRegenerated(result);
      toast.success(`Regenerated ${result?.generated ?? 0} agent files`);
    } catch (e: any) { toast.error(e.message); }
    finally { setBusy(false); }
  }

  const themes = [
    { key: "light", label: "Light", icon: <Sun size={13} /> },
    { key: "dark", label: "Dark", icon: <Moon size={13} /> },
    { key: "system", label: "System", icon: <Monitor size={13} /> },
  ] as const;

  return (
    <div className="max-w-[900px] space-y-5">
      <PageHeader eyebrow="System / configuration" title="Settings"
        description="Appearance, runtime environment, organisation maintenance and governance posture." />

      <Card>
        <CardHeader eyebrow="Interface" title="Appearance" subtitle="The studio ships light-first; dark mode is a full token swap." />
        <div className="flex flex-wrap gap-2 p-4">
          {themes.map((t) => (
            <Button key={t.key} size="sm" variant={theme === t.key ? "solid" : "outline"} onClick={() => setTheme(t.key)}>
              {t.icon}{t.label}{theme === t.key ? <Check size={11} /> : null}
            </Button>
          ))}
        </div>
      </Card>

      <Card>
        <CardHeader eyebrow="Runtime" title="Environment" />
        <div className="p-4">
          <KV columns={2} rows={[
            ["OpenCode service", <span className="font-mono text-[10.5px]">{m.opencode_service_url || "—"}</span>],
            ["OpenCode configured", m.opencode_service_configured ? "yes" : "no"],
            ["Workspace root", <span className="font-mono text-[10.5px]">{m.workspace_root || "—"}</span>],
            ["Database", <span className="font-mono text-[10.5px]">{m.database_path || "—"}</span>],
            ["Log level", m.log_level || "—"],
            ["Max concurrent executions", m.env?.MAX_CONCURRENT_EXECUTIONS || "5 (default)"],
            ["Max task retries", m.env?.MAX_TASK_RETRIES || "2 (default)"],
          ]} />
        </div>
      </Card>

      <Card>
        <CardHeader eyebrow="Organisation" title="Registry"
          action={regenerated ? <Badge tone="ok">{regenerated.generated} agents regenerated</Badge> : null} />
        <div className="space-y-4 p-4">
          <KV columns={2} rows={[
            ["Departments", dash.data?.departments ?? "—"],
            ["Agents", dash.data?.agents ?? "—"],
            ["Active agents", dash.data?.active_agents ?? "—"],
            ["Open questions", dash.data?.open_questions ?? 0],
          ]} />
          <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <Button size="sm" onClick={regenerate} loading={busy}><RefreshCw size={12} />Regenerate agent files</Button>
            <span className="text-[10.5px] text-faint">Rewrites generated agent definitions from the persisted registry.</span>
          </div>
        </div>
      </Card>

      <Card>
        <CardHeader eyebrow="Policy" title="Governance posture" />
        <p className="m-0 p-4 text-[11.5px] leading-relaxed text-muted">
          The AI executive team governs delivery autonomously. The CTO holds the highest decision authority and the
          AI Approval Manager acts as Deputy CTO for routine decisions. Questions are resolved from approved
          requirements, architecture and engineering standards, recorded with rationale, and blocked tasks resume
          automatically. Routine work never requires human approval — only the operational safety controls
          (emergency stop and backup restore) remain human-reserved. All actions are recorded in the activity and
          audit trails.
        </p>
      </Card>

      <Card>
        <CardHeader eyebrow="Integrations" title="Git Configuration"
          action={<Button size="sm" onClick={() => setShowForm((v) => !v)}><Plus size={12} />Add credential</Button>} />
        <div className="space-y-3 p-4">
          {showForm ? (
            <div className="grid gap-2 sm:grid-cols-2">
              <input placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" />
              <select value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]">
                <option value="github">GitHub</option>
                <option value="gitlab">GitLab</option>
                <option value="bitbucket">Bitbucket</option>
                <option value="self_hosted">Self-hosted</option>
              </select>
              <select value={form.auth_method} onChange={(e) => setForm({ ...form, auth_method: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]">
                <option value="https_token">HTTPS token</option>
                <option value="ssh">SSH</option>
              </select>
              <input placeholder="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" />
              <input placeholder="Repository URL (optional)" value={form.repository_url} onChange={(e) => setForm({ ...form, repository_url: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px] sm:col-span-2" />
              <input placeholder="Personal access token" type="password" value={form.token} onChange={(e) => setForm({ ...form, token: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px] sm:col-span-2" />
              <input placeholder="Git identity name" value={form.git_name} onChange={(e) => setForm({ ...form, git_name: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" />
              <input placeholder="Git identity email" value={form.git_email} onChange={(e) => setForm({ ...form, git_email: e.target.value })} className="h-8 border border-line-strong bg-paper px-2 text-[11.5px]" />
              <label className="flex items-center gap-2 text-[11.5px]"><input type="checkbox" checked={form.is_default} onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />Default account</label>
              <div className="sm:col-span-2">
                <Button size="sm" loading={credBusy} onClick={saveCred}><KeyRound size={12} />Save credential</Button>
              </div>
            </div>
          ) : null}
          <div className="divide-y divide-line">
            {creds.map((c) => (
              <div key={c.id} className="flex flex-wrap items-center gap-2 py-2.5">
                <div className="min-w-0 flex-1">
                  <div className="text-[11.5px] font-medium">{c.name}</div>
                  <div className="font-mono text-[10px] text-faint">{c.provider} · {c.auth_method} · {c.has_token ? "token set" : "no token"} · {c.connection_status || "untested"}</div>
                </div>
                {c.is_default ? <Badge tone="ok">default</Badge> : null}
                <Button size="sm" onClick={() => testCred(c.id)}>Test</Button>
                <Button size="sm" variant="danger" onClick={() => removeCred(c.id)}><Trash2 size={12} /></Button>
              </div>
            ))}
            {!creds.length ? <EmptyState title="No Git credentials configured" /> : null}
          </div>
        </div>
      </Card>
    </div>
  );
}
