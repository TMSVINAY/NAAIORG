import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle, CheckCircle2, ExternalLink, GitBranch, Github, KeyRound, Plus, RefreshCw,
  Trash2,
} from "lucide-react";
import { toast } from "sonner";
import {
  createGitCredential, deleteGitCredential, getPortfolioOverview, getProjectGitHub, getProjects,
  listGitCredentials, testGitCredential, updateGitCredential,
} from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { verificationPresentation } from "../utils/status.js";
import {
  Badge, Button, Card, CardHeader, ConfirmDialog, EmptyState, ErrorState, Field, Input, KV,
  LoadingState, Modal, PageHeader, Select, StatusBadge, Tabs,
} from "../components/ui";

const EMPTY_FORM = {
  name: "", provider: "github", auth_method: "https_token", username: "",
  repository_url: "", token: "", ssh_key: "", git_name: "", git_email: "", is_default: false,
};

function redactUrl(url?: string | null) {
  if (!url) return null;
  return String(url).replace(/\/\/[^/@]*@/, "//");
}

export default function GitHubIntegration() {
  const credentials = useLive(["git-credentials"], listGitCredentials, 30000, { retry: false });
  const projects = useLive(["projects"], () => getProjects().catch(() => []), 12000);
  const overview = useLive(["portfolio-overview"], () => getPortfolioOverview().catch(() => null), 20000);
  const [selectedProject, setSelectedProject] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<any>(EMPTY_FORM);
  const [editing, setEditing] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<any>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [tab, setTab] = useState<"repositories" | "credentials">("repositories");

  const credList: any[] = Array.isArray(credentials.data) ? credentials.data : [];
  const projectList: any[] = projects.data || [];
  const overviewData: any = overview.data || {};
  const overviewProjects: Record<string, any> = overviewData.projects || {};
  const credForbidden = (credentials.error as any)?.status === 403;
  const activeProjectId = selectedProject || projectList[0]?.id || "";

  const projectGithub = useLive(
    ["project-github", activeProjectId],
    () => getProjectGitHub(activeProjectId).catch(() => null),
    20000,
    { enabled: !!activeProjectId },
  );

  useEffect(() => {
    if (!selectedProject && projectList[0]?.id) setSelectedProject(projectList[0].id);
  }, [projectList, selectedProject]);

  async function saveCredential() {
    if (!form.name.trim()) { toast.error("Credential name is required"); return; }
    setBusy(true);
    try {
      if (editing) {
        const patch: Record<string, unknown> = {
          name: form.name.trim(), provider: form.provider, auth_method: form.auth_method,
          username: form.username || undefined, repository_url: form.repository_url || undefined,
          git_name: form.git_name || undefined, git_email: form.git_email || undefined,
          is_default: Boolean(form.is_default),
        };
        if (form.token) patch.token = form.token;
        if (form.ssh_key) patch.ssh_key = form.ssh_key;
        await updateGitCredential(editing.id, patch);
        toast.success("Credential updated");
      } else {
        await createGitCredential({ ...form, project_ids: [] });
        toast.success("Credential saved");
      }
      setShowForm(false);
      setEditing(null);
      setForm(EMPTY_FORM);
      credentials.refetch();
    } catch (error: any) {
      toast.error(error.message || "Could not save credential");
    } finally {
      setBusy(false);
    }
  }

  async function removeCredential(id: string) {
    setBusy(true);
    try {
      await deleteGitCredential(id);
      toast.success("Credential deleted");
      setConfirmDelete(null);
      credentials.refetch();
    } catch (error: any) {
      toast.error(error.message || "Could not delete credential");
    } finally {
      setBusy(false);
    }
  }

  async function testCredential(id: string) {
    setTestingId(id);
    try {
      const result: any = await testGitCredential(id);
      toast.success(`Connection test: ${result?.status || "completed"}`);
      credentials.refetch();
    } catch (error: any) {
      toast.error(error.message || "Connection test failed");
    } finally {
      setTestingId(null);
    }
  }

  async function makeDefault(id: string) {
    setBusy(true);
    try {
      await updateGitCredential(id, { is_default: true });
      toast.success("Default credential updated");
      credentials.refetch();
    } catch (error: any) {
      toast.error(error.message || "Could not update default credential");
    } finally {
      setBusy(false);
    }
  }

  const configuredRepos = projectList.filter((p) => p.github_repo_url);
  const repositoryProblems = overviewData.counts?.repository_problems ?? 0;
  const defaultCredential = credList.find((c) => c.is_default);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Administration / integrations"
        title="GitHub Integration"
        description="Repository configuration, connection status and securely stored Git credentials. Tokens are encrypted by the backend and never displayed or stored in the browser."
        actions={
          <>
            <Button size="sm" onClick={() => {
              credentials.refetch(); projects.refetch(); overview.refetch();
              if (activeProjectId) projectGithub.refetch();
            }}><RefreshCw size={12} />Refresh</Button>
            {!credForbidden ? (
              <Button size="sm" variant="signal" onClick={() => { setEditing(null); setForm(EMPTY_FORM); setShowForm(true); }}>
                <Plus size={13} />Add credential
              </Button>
            ) : null}
          </>
        } />

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-4">
          <div className="eyebrow">Credential access</div>
          <div className="mt-2">
            {credForbidden ? <Badge tone="warn">restricted role</Badge> : (
              <Badge tone={credList.length ? "ok" : "neutral"} dot>{credList.length} stored</Badge>
            )}
          </div>
          <div className="mt-2 text-[10.5px] text-faint">tokens are write-only and encrypted</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Default credential</div>
          <div className="mt-2 truncate text-[13px] font-semibold">{defaultCredential?.name || "None"}</div>
          <div className="mt-1 text-[10.5px] text-faint">
            {defaultCredential ? `${defaultCredential.provider} · ${defaultCredential.connection_status || "untested"}` : "no default account configured"}
          </div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Configured repositories</div>
          <div className="mt-2 font-mono text-[24px] leading-none">{configuredRepos.length}</div>
          <div className="mt-1.5 text-[10.5px] text-faint">of {projectList.length} project(s)</div>
        </Card>
        <Card className="p-4">
          <div className="eyebrow">Repository problems</div>
          <div className={`mt-2 font-mono text-[24px] leading-none ${repositoryProblems ? "text-rose" : ""}`}>{repositoryProblems}</div>
          <div className="mt-1.5 text-[10.5px] text-faint">blocked, failed or stale verifications</div>
        </Card>
      </div>

      <Tabs ariaLabel="GitHub integration views" active={tab} onChange={(key) => setTab(key as "repositories" | "credentials")}
        tabs={[
          { key: "repositories", label: `Repositories (${configuredRepos.length})` },
          { key: "credentials", label: `Credentials (${credList.length})` },
        ]} />

      {tab === "repositories" ? (
        <div className="space-y-4">
          {overview.error ? <ErrorState message={(overview.error as Error).message} onRetry={() => overview.refetch()} /> : null}
          <Card>
            <CardHeader eyebrow="Repository configuration" title="Connected project repositories"
              subtitle="Selected branch and connection status come from each persisted project record." />
            {projects.isLoading && !projects.data ? <div className="p-4"><LoadingState rows={5} /></div> : null}
            <div className="p-4">
              {!configuredRepos.length ? (
                <EmptyState icon={<Github size={15} />} title="No project repositories configured"
                  hint="Create a project from a GitHub repository to configure one."
                  action={<Button asChild variant="signal"><Link to="/new-project">New project</Link></Button>} />
              ) : (
                <div className="divide-y divide-line border border-line">
                  {configuredRepos.map((project) => {
                    const info = overviewProjects[project.id] || {};
                    const presentation = verificationPresentation(
                      info.repository_configured === false ? "not_applicable" : info.repository_status,
                    );
                    return (
                      <div key={project.id} className="p-3">
                        <div className="flex flex-wrap items-start gap-2">
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <strong className="text-[12px]">{project.name}</strong>
                              <StatusBadge status={project.github_connection_status || "unknown"} />
                              <Badge tone={presentation.tone} dot>repo: {presentation.label}</Badge>
                            </div>
                            <a href={redactUrl(project.github_repo_url) || "#"} target="_blank" rel="noreferrer"
                              className="mt-1 inline-flex items-center gap-1 break-all font-mono text-[10.5px] text-sky hover:underline">
                              {redactUrl(project.github_repo_url)} <ExternalLink size={10} />
                            </a>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            <Button size="sm" variant="outline" onClick={() => { setSelectedProject(project.id); setTab("repositories"); }}>
                              Inspect
                            </Button>
                            <Button asChild size="sm" variant="outline">
                              <Link to={`/projects/${project.id}`}>Project</Link>
                            </Button>
                          </div>
                        </div>
                        <div className="mt-2 grid gap-2 text-[10.5px] text-muted sm:grid-cols-3">
                          <div><span className="eyebrow block">Working branch</span><span className="font-mono">{project.github_working_branch || project.github_default_branch || "—"}</span></div>
                          <div><span className="eyebrow block">Default branch</span><span className="font-mono">{project.github_default_branch || "—"}</span></div>
                          <div><span className="eyebrow block">Last sync</span>{fmtTime(project.github_last_sync_at)}</div>
                        </div>
                        {(info.repository_reasons || []).length ? (
                          <div className="mt-2 flex items-start gap-1.5 text-[10.5px] text-amber">
                            <AlertTriangle size={12} className="mt-0.5 shrink-0" />
                            <span>{(info.repository_reasons || []).slice(0, 3).join(" · ")}</span>
                          </div>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader eyebrow="Selected repository" title="Branch and last activity"
                action={
                  <select value={activeProjectId} onChange={(e) => setSelectedProject(e.target.value)}
                    aria-label="Select repository project"
                    className="h-8 max-w-[220px] border border-line-strong bg-surface px-2 text-[11px]">
                    {projectList.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                  </select>
                } />
              <div className="p-4">
                {projectGithub.data ? (
                  <div className="space-y-3">
                    <KV columns={2} rows={[
                      ["Repository", projectGithub.data.name ? `${projectGithub.data.owner || ""}/${projectGithub.data.name}` : "—"],
                      ["Connection", <StatusBadge status={projectGithub.data.connection_status || "unknown"} />],
                      ["Default branch", <span className="font-mono text-[11px]">{projectGithub.data.default_branch || "—"}</span>],
                      ["Selected branch", <span className="font-mono text-[11px]">{projectGithub.data.working_branch || "—"}</span>],
                      ["Last sync", fmtTime(projectGithub.data.last_sync_at)],
                    ]} />
                    <div>
                      <div className="eyebrow mb-1.5">Latest repository events</div>
                      {(projectGithub.data.activity || []).length ? (
                        <div className="max-h-[220px] divide-y divide-line overflow-auto border border-line">
                          {(projectGithub.data.activity || []).slice(0, 12).map((event: any) => (
                            <div key={event.id} className="flex flex-wrap items-center gap-2 px-2.5 py-1.5 text-[10.5px]">
                              <StatusBadge status={event.event_status || "recorded"} />
                              <span className="font-medium">{event.event_type}</span>
                              {event.branch_name ? <span className="text-muted">{event.branch_name}</span> : null}
                              {event.commit_sha ? <span className="font-mono text-faint">{String(event.commit_sha).slice(0, 8)}</span> : null}
                              <span className="ml-auto font-mono text-[9.5px] text-faint">{fmtTime(event.created_at)}</span>
                            </div>
                          ))}
                        </div>
                      ) : <div className="text-[11px] text-faint">No repository activity recorded yet.</div>}
                    </div>
                  </div>
                ) : projectGithub.isLoading ? <LoadingState rows={4} /> : (
                  <EmptyState icon={<GitBranch size={15} />} title="Select a repository project"
                    hint="Repository configuration appears after a project is created." />
                )}
              </div>
            </Card>

            <Card>
              <CardHeader eyebrow="Last successful verification" title="Verification status by project" />
              <div className="divide-y divide-line p-4 pt-1">
                {projectList.length ? projectList.map((project) => {
                  const info = overviewProjects[project.id] || {};
                  const presentation = verificationPresentation(
                    info.repository_configured === false ? "not_applicable" : info.repository_status,
                  );
                  return (
                    <div key={project.id} className="flex flex-wrap items-center gap-2 py-2.5">
                      <span className="min-w-0 flex-1 truncate text-[11.5px]">{project.name}</span>
                      <Badge tone={presentation.tone} dot>{presentation.label}</Badge>
                      {info.repository_head_sha ? (
                        <span className="font-mono text-[9.5px] text-faint">{String(info.repository_head_sha).slice(0, 10)}</span>
                      ) : null}
                      <Link to="/repository-verification" className="text-[10px] text-sky hover:underline">Verify</Link>
                    </div>
                  );
                }) : <EmptyState title="No projects yet" />}
              </div>
            </Card>
          </div>
        </div>
      ) : (
        <Card>
          <CardHeader eyebrow="Credentials" title="Stored Git credentials"
            subtitle="Stored tokens are never returned by the API. The browser never writes tokens to local storage."
            action={credForbidden ? <Badge tone="warn">CEO or auditor access</Badge> : null} />
          <div className="p-4">
            {credForbidden ? (
              <EmptyState icon={<KeyRound size={15} />} title="Credential metadata requires CEO or auditor access"
                hint="The backend enforces role permissions for credential listing and management." />
            ) : credentials.error && !credentials.data ? (
              <ErrorState message={(credentials.error as Error).message} onRetry={() => credentials.refetch()} />
            ) : credentials.isLoading && !credentials.data ? <LoadingState rows={5} /> : !credList.length ? (
              <EmptyState icon={<KeyRound size={15} />} title="No Git credentials configured"
                hint="Add a credential so the backend can access private repositories."
                action={!credForbidden ? <Button variant="signal" onClick={() => { setEditing(null); setForm(EMPTY_FORM); setShowForm(true); }}>
                  <Plus size={13} />Add credential
                </Button> : undefined} />
            ) : (
              <div className="divide-y divide-line border border-line">
                {credList.map((credential) => (
                  <div key={credential.id} className="flex flex-wrap items-start gap-2 p-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <strong className="text-[12px]">{credential.name}</strong>
                        {credential.is_default ? <Badge tone="ok">default</Badge> : null}
                        <StatusBadge status={credential.connection_status || "untested"} />
                        <Badge tone={credential.has_token || credential.has_ssh_key ? "info" : "neutral"}>
                          {credential.has_token ? "token stored (hidden)" : credential.has_ssh_key ? "SSH key stored (hidden)" : "no secret stored"}
                        </Badge>
                      </div>
                      <div className="mt-1 font-mono text-[10px] text-faint">
                        {credential.provider} · {credential.auth_method}
                        {credential.username ? ` · ${credential.username}` : ""}
                        {credential.repository_url ? ` · ${redactUrl(credential.repository_url)}` : ""}
                        {credential.last_tested_at ? ` · tested ${fmtTime(credential.last_tested_at)}` : ""}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Button size="sm" loading={testingId === credential.id} onClick={() => testCredential(credential.id)}>
                        Test connection
                      </Button>
                      {!credential.is_default ? (
                        <Button size="sm" variant="outline" disabled={busy} onClick={() => makeDefault(credential.id)}>
                          Make default
                        </Button>
                      ) : null}
                      <Button size="sm" variant="outline" onClick={() => {
                        setEditing(credential);
                        setForm({
                          name: credential.name || "", provider: credential.provider || "github",
                          auth_method: credential.auth_method || "https_token",
                          username: credential.username || "", repository_url: credential.repository_url || "",
                          token: "", ssh_key: "", git_name: credential.git_name || "",
                          git_email: credential.git_email || "", is_default: Boolean(credential.is_default),
                        });
                        setShowForm(true);
                      }}>Edit</Button>
                      <Button size="sm" variant="danger" onClick={() => setConfirmDelete(credential)}>
                        <Trash2 size={12} />
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <p className="m-0 mt-3 text-[10.5px] leading-relaxed text-faint">
              <CheckCircle2 size={11} className="mr-1 inline" />
              Credentials are encrypted at rest by the backend. Connection tests run through the backend API and may use the
              configured repository URL.
            </p>
          </div>
        </Card>
      )}

      {showForm ? (
        <Modal
          title={editing ? `Edit credential · ${editing.name}` : "Add Git credential"}
          subtitle="Tokens are write-only. Leave the token field empty to keep the existing secret."
          onClose={() => { setShowForm(false); setEditing(null); setForm(EMPTY_FORM); }}
          footer={
            <>
              <Button onClick={() => { setShowForm(false); setEditing(null); setForm(EMPTY_FORM); }} disabled={busy}>Cancel</Button>
              <Button variant="signal" loading={busy} onClick={saveCredential}>
                <KeyRound size={12} />{editing ? "Update credential" : "Save credential"}
              </Button>
            </>
          }>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name *"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Primary GitHub account" /></Field>
            <Field label="Provider">
              <Select value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value })}>
                <option value="github">GitHub</option>
                <option value="gitlab">GitLab</option>
                <option value="bitbucket">Bitbucket</option>
                <option value="self_hosted">Self-hosted</option>
              </Select>
            </Field>
            <Field label="Authentication">
              <Select value={form.auth_method} onChange={(e) => setForm({ ...form, auth_method: e.target.value })}>
                <option value="https_token">HTTPS token</option>
                <option value="ssh">SSH key</option>
              </Select>
            </Field>
            <Field label="Username"><Input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} placeholder="Git username (optional)" /></Field>
            <Field label="Repository URL (optional)" className="sm:col-span-2">
              <Input value={form.repository_url} onChange={(e) => setForm({ ...form, repository_url: e.target.value })}
                placeholder="https://github.com/owner/repo" />
            </Field>
            {form.auth_method === "ssh" ? (
              <Field label={editing ? "Replace SSH private key (optional)" : "SSH private key"} className="sm:col-span-2"
                hint="The key is sent directly to the backend and never stored in the browser.">
                <textarea value={form.ssh_key} onChange={(e) => setForm({ ...form, ssh_key: e.target.value })}
                  autoComplete="off" spellCheck={false} rows={4}
                  className="w-full rounded-[3px] border border-line-strong bg-paper px-2.5 py-[7px] font-mono text-[11px] text-ink outline-none focus:border-ink" />
              </Field>
            ) : (
              <Field label={editing ? "Replace personal access token (optional)" : "Personal access token"}
                hint="Sent directly to the backend over the authenticated API. Never written to local storage." className="sm:col-span-2">
                <Input type="password" autoComplete="new-password" value={form.token}
                  onChange={(e) => setForm({ ...form, token: e.target.value })}
                  placeholder={editing ? "Leave empty to keep current token" : "ghp_…"} />
              </Field>
            )}
            <Field label="Git identity name"><Input value={form.git_name} onChange={(e) => setForm({ ...form, git_name: e.target.value })} /></Field>
            <Field label="Git identity email"><Input value={form.git_email} onChange={(e) => setForm({ ...form, git_email: e.target.value })} /></Field>
            <label className="flex items-center gap-2 text-[11.5px] sm:col-span-2">
              <input type="checkbox" checked={form.is_default}
                onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />
              Use as default credential
            </label>
          </div>
        </Modal>
      ) : null}

      {confirmDelete ? (
        <ConfirmDialog title="Delete Git credential" action="delete credential" target={confirmDelete.name}
          consequences="The stored credential is revoked. Projects that depend on it may lose repository access until another credential is configured."
          confirmLabel="Delete credential" busy={busy}
          onConfirm={() => removeCredential(confirmDelete.id)} onClose={() => setConfirmDelete(null)} />
      ) : null}
    </div>
  );
}
