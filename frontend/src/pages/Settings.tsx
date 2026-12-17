import { useState } from "react";
import { Link } from "react-router-dom";
import { Check, Github, Monitor, Moon, RefreshCw, Sun } from "lucide-react";
import { toast } from "sonner";
import { getDashboard, getMeta, regenerateAgents } from "../lib/api";
import { useLive } from "../lib/queries";
import { useTheme } from "../lib/utils";
import { Badge, Button, Card, CardHeader, KV, LoadingState, PageHeader } from "../components/ui";

export default function Settings() {
  const meta = useLive(["meta"], getMeta, 10000);
  const dash = useLive(["dashboard"], getDashboard, 10000);
  const { theme, setTheme } = useTheme();
  const [regenerated, setRegenerated] = useState<any>(null);
  const [busy, setBusy] = useState(false);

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
        <CardHeader eyebrow="Integrations" title="GitHub and Git configuration"
          subtitle="Repository credentials are managed in the dedicated GitHub Integration module so secrets stay in one secure place." />
        <div className="flex flex-wrap items-center gap-3 p-4">
          <Github size={16} className="text-muted" />
          <div className="min-w-0 flex-1 text-[11.5px] text-muted">
            Configure credentials, test connections and review repository access without exposing stored tokens.
          </div>
          <Button size="sm" asChild><Link to="/github">Open GitHub Integration</Link></Button>
        </div>
      </Card>
    </div>
  );
}
