import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, FileText, Github, Loader2, Upload } from "lucide-react";
import { toast } from "sonner";
import { createProject, getProject, submitProject, uploadDocuments, verifyGitHubRepo } from "../lib/api";
import { useLive } from "../lib/queries";
import { fmtTime } from "../lib/utils";
import { Badge, Button, Card, CardHeader, ErrorState, Field, Input, PageHeader, ProgressBar, Select, StatusBadge, Textarea } from "../components/ui";

const ACCEPT = ".pdf,.docx,.doc,.md,.txt,.markdown,.csv,.xlsx";

export default function NewProject() {
  const fileRef = useRef<HTMLInputElement>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [repoUrl, setRepoUrl] = useState("");
  const [repo, setRepo] = useState<any>(null);
  const [branch, setBranch] = useState("");
  const [repoError, setRepoError] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [drag, setDrag] = useState(false);
  const [busy, setBusy] = useState(false);
  const [stage, setStage] = useState("");
  const [created, setCreated] = useState<any>(null);
  const [submitted, setSubmitted] = useState(false);

  const canSubmit = name.trim().length > 0 && !!repo && !!file && !busy && !submitted;

  function changeRepo(value: string) {
    setRepoUrl(value);
    setRepo(null);
    setBranch("");
    setRepoError("");
  }

  async function verify(branchOverride?: string) {
    const url = repoUrl.trim();
    if (!url) { setRepoError("Enter a GitHub repository URL."); return; }
    const wanted = (branchOverride ?? branch) || undefined;
    setVerifying(true);
    setRepoError("");
    try {
      const res: any = await verifyGitHubRepo(url, wanted);
      setRepo(res.repository);
      setBranch(res.repository?.selected_branch || res.repository?.default_branch || "");
      setRepoUrl(res.repository?.repository_url || url);
      toast.success("Repository verified");
    } catch (e: any) {
      if (branchOverride) {
        setBranch(repo?.selected_branch || repo?.default_branch || "");
      } else {
        setRepo(null);
        setBranch("");
      }
      setRepoError(e.message || "Repository verification failed.");
    } finally {
      setVerifying(false);
    }
  }

  async function selectBranch(next: string) {
    setBranch(next);
    await verify(next);
  }

  function pickFile(next?: File | null) {
    if (!next) return;
    const ext = "." + (next.name.split(".").pop() || "").toLowerCase();
    if (!ACCEPT.split(",").includes(ext)) {
      toast.error("Unsupported file type. Use PDF, DOCX, DOC, Markdown, TXT or CSV.");
      return;
    }
    setFile(next);
  }

  async function submit() {
    if (!canSubmit) return;
    setBusy(true);
    try {
      setStage("Creating the project and verifying the repository…");
      const project: any = await createProject({
        name: name.trim(),
        description: description.trim(),
        github_repo_url: repo.repository_url || repoUrl.trim(),
        github_verified: true,
        github_branch: branch || repo.selected_branch || repo.default_branch || undefined,
      });
      setCreated(project);

      setStage("Uploading the requirement document…");
      const upload: any = await uploadDocuments(project.id, [file!]);
      const first = (upload.results || [])[0];
      if (!first?.ok) throw new Error(first?.error || "Document upload failed.");

      setStage("Extracting phases and starting the organisation…");
      await submitProject(project.id);
      setSubmitted(true);
      toast.success("Project created. The AI organisation is taking over.");
    } catch (e: any) {
      toast.error(e.message || "Project creation failed.");
      if (created) setSubmitted(true);
    } finally {
      setBusy(false);
      setStage("");
    }
  }

  if (submitted && created) return <ProcessingStatus projectId={created.id} />;

  return (
    <div className="mx-auto max-w-[940px] space-y-5">
      <PageHeader eyebrow="Delivery / intake" title="New project"
        description="Provide the brief, connect a repository and upload the full requirement document. The executive team takes it from there." />

      <div className="grid gap-4 lg:grid-cols-[1.6fr_1fr]">
        <Card>
          <CardHeader eyebrow="Brief" title="Project details" />
          <div className="space-y-5 p-4">
            <Field label="Project name *" hint="Used for display and the internal workspace identifier.">
              <Input value={name} onChange={(e) => setName(e.target.value)} autoFocus
                placeholder="e.g. Jira Clone, CRM Platform, Inventory System" />
            </Field>
            <Field label="Description" hint="What you are building and the business problem it solves.">
              <Textarea rows={5} value={description} onChange={(e) => setDescription(e.target.value)}
                placeholder="Describe the product, its users and the outcome you expect." />
            </Field>

            <div>
              <Field label="GitHub repository *" hint="Public or private. Access is verified before the project is created.">
                <div className="flex flex-wrap gap-2">
                  <Input className="h-[34px] min-w-[240px] flex-1" value={repoUrl}
                    onChange={(e) => changeRepo(e.target.value)} placeholder="https://github.com/owner/project" />
                  <Button className="h-[34px]" onClick={() => verify()} disabled={verifying || !repoUrl.trim()}>
                    {verifying ? <Loader2 size={13} className="animate-spin" /> : <Github size={13} />}
                    {repo ? "Re-verify" : "Verify repository"}
                  </Button>
                </div>
              </Field>
              {repoError ? <div className="mt-2"><ErrorState message={repoError} /></div> : null}
              {repo ? (
                <div className="mt-3 border border-forest/40 bg-forest-soft/50 p-3.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <CheckCircle2 size={15} className="text-forest" />
                    <strong className="text-[12px]">Repository verified</strong>
                    <StatusBadge status={repo.access_status || "verified"} />
                  </div>
                  <div className="mt-3 grid gap-3 sm:grid-cols-3">
                    {[
                      ["Repository", repo.full_name],
                      ["Owner", repo.repository_owner],
                      ["Default branch", repo.default_branch],
                      ["Visibility", repo.visibility],
                      ["Last updated", repo.last_updated ? fmtTime(repo.last_updated) : "—"],
                      ["Access", repo.can_push ? "read / write" : "read"],
                    ].map(([label, value]) => (
                      <div key={label}>
                        <div className="eyebrow">{label}</div>
                        <div className="mt-1 break-words text-[11.5px]">{value || "—"}</div>
                      </div>
                    ))}
                  </div>
                  <div className="mt-3 border-t border-forest/20 pt-3">
                    <Field label="Working branch *" hint="The project will clone and work on this branch. Switching re-verifies it.">
                      <Select
                        value={branch || repo.default_branch || ""}
                        onChange={(e) => selectBranch(e.target.value)}
                        disabled={verifying}
                      >
                        {(repo.branches?.length ? repo.branches : [repo.default_branch])
                          .filter(Boolean)
                          .map((b: string) => (
                            <option key={b} value={b}>{b}{b === repo.default_branch ? " (default)" : ""}</option>
                          ))}
                      </Select>
                    </Field>
                  </div>
                  {repo.detected_signals?.frameworks?.length || repo.detected_signals?.languages?.length ? (
                    <div className="mt-3 flex flex-wrap gap-1.5 border-t border-forest/20 pt-2.5">
                      {[...(repo.detected_signals?.languages || []), ...(repo.detected_signals?.frameworks || [])].map((tag: string) => (
                        <Badge key={tag}>{tag}</Badge>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            <div>
              <Field label="Requirement document *" hint="The organisation extracts phases, requirements and acceptance criteria from this file.">
                <div
                  onClick={() => fileRef.current?.click()}
                  onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
                  onDragLeave={() => setDrag(false)}
                  onDrop={(e) => { e.preventDefault(); setDrag(false); pickFile(e.dataTransfer.files?.[0]); }}
                  role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && fileRef.current?.click()}
                  className={`flex cursor-pointer flex-col items-center justify-center gap-2 border border-dashed px-6 py-10 text-center transition-colors ${
                    drag ? "border-signal bg-signal-soft" : "border-line-strong bg-paper hover:border-ink"}`}>
                  <Upload size={20} className="text-faint" />
                  <strong className="text-[12.5px]">Drag & drop the requirement document</strong>
                  <span className="text-[11px] text-faint">PDF, DOCX, DOC, Markdown, TXT · 1 file</span>
                  <span className="mt-1 font-mono text-[10px] uppercase tracking-[0.1em] text-signal">browse files</span>
                  <input ref={fileRef} type="file" accept={ACCEPT} className="hidden"
                    onChange={(e) => pickFile(e.target.files?.[0])} />
                </div>
              </Field>
              {file ? (
                <div className="mt-3 flex flex-wrap items-center gap-3 border border-line bg-panel p-3">
                  <FileText size={16} className="text-faint" />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[12px] font-medium">{file.name}</div>
                    <div className="font-mono text-[10px] text-faint">{file.type || "document"} · {(file.size / 1024).toFixed(1)} KB</div>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => fileRef.current?.click()}>Replace</Button>
                  <Button size="sm" variant="ghost" onClick={() => setFile(null)}>Remove</Button>
                </div>
              ) : null}
            </div>

            {busy ? (
              <div className="border border-line bg-paper p-3.5">
                <div className="mb-2 flex items-center gap-2 text-[11.5px]">
                  <Loader2 size={13} className="animate-spin text-signal" />{stage || "Working…"}
                </div>
                <ProgressBar value={stage.includes("Extract") ? 85 : stage.includes("Upload") ? 55 : 25} />
              </div>
            ) : null}

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
              <Link to="/projects" className="text-[11.5px] text-muted hover:text-ink">Cancel</Link>
              <Button variant="signal" disabled={!canSubmit} onClick={submit} loading={busy}>
                Create project & start organisation
              </Button>
            </div>
            <p className="m-0 text-[10.5px] leading-relaxed text-faint">
              Submission unlocks once the name, a verified repository and a requirement document are present.
              Workspace creation and phase planning are automatic.
            </p>
          </div>
        </Card>

        <div className="space-y-4">
          <Card>
            <CardHeader eyebrow="Protocol" title="What happens next" />
            <ol className="m-0 list-none space-y-0 p-4 text-[11.5px]">
              {[
                ["Intake", "Requirement document is parsed and phases extracted."],
                ["Planning", "Architecture, task graph and dependencies are produced."],
                ["Execution", "Agents pick up tasks with capacity-aware dispatch."],
                ["Verification", "QA, security and review gates run before release."],
                ["Deployment", "Compose package, access guide and delivery report."],
              ].map(([title, text], i) => (
                <li key={title} className="flex gap-3 border-b border-line py-2.5 last:border-0">
                  <span className="font-mono text-[10px] text-signal">{String(i + 1).padStart(2, "0")}</span>
                  <div>
                    <strong className="block text-[11.5px]">{title}</strong>
                    <span className="text-[10.5px] leading-relaxed text-muted">{text}</span>
                  </div>
                </li>
              ))}
            </ol>
          </Card>
          <Card className="p-4">
            <div className="eyebrow">Requirements</div>
            <ul className="m-0 mt-2 list-disc space-y-1 pl-4 text-[11px] text-muted">
              <li>Project name and optional description</li>
              <li>Verified GitHub repository (read or write)</li>
              <li>One complete requirement document</li>
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}

function ProcessingStatus({ projectId }: { projectId: string }) {
  const project = useLive(["project", projectId], () => getProject(projectId), 3000);
  const p: any = project.data;
  return (
    <div className="mx-auto max-w-[760px] space-y-5">
      <PageHeader eyebrow="Delivery / intake" title="Project submitted"
        description="The AI organisation is analysing requirements, inspecting the repository and planning execution." />
      <Card>
        <CardHeader eyebrow="Live status" title={p?.name || "New project"}
          action={<StatusBadge status={p?.effective_status || p?.status || "analysis"} />} />
        <div className="space-y-4 p-5">
          <ProgressBar value={p?.progress_pct || 5} label="analysis" />
          <p className="m-0 text-[12px] leading-relaxed text-muted">
            Requirements are being extracted, the repository is being inspected and phase-wise execution
            will be planned automatically. You can leave this page — execution continues server-side.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="signal"><Link to={`/projects/${projectId}`}>Open project</Link></Button>
            <Button asChild><Link to="/workflow">Workflow monitor</Link></Button>
            <Button asChild><Link to="/decisions">Decision centre</Link></Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
