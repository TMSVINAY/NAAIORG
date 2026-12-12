"""Structured task packet assembly (context minimization per milestone-1 §4)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from ..agents.generate import REPORT_TEMPLATE
from ..decisions.service import list_decisions
from ..intake.ui_references import list_reference_images
from ..models import Agent, GitHubActivity, Project, Requirement, Task, TaskDependency
from ..org.catalog import AGENT_BY_KEY
from .stages import answered_questions

WORKSPACE_DIRS = (
    "requirements product-management architecture design frontend backend database testing "
    "security devops documentation reports logs releases shared"
)


def build_task_packet(db: Session, task: Task, project: Project, agent: Agent) -> str:
    spec = AGENT_BY_KEY.get(agent.agent_key)
    scope = ", ".join(spec.write_scope) if spec and spec.write_scope else "(no write access)"
    ws = Path(project.workspace_path) if project.workspace_path else Path.cwd()

    deps = db.query(TaskDependency).filter_by(task_id=task.id).all()
    dep_lines = []
    for d in deps:
        dep = db.query(Task).filter_by(id=d.depends_on_task_id).first()
        if dep:
            dep_lines.append(f"- {dep.task_key} [{dep.status}]: {dep.title}"
                             + (f" — {(dep.summary or '')[:160]}" if dep.summary else ""))
    deps_txt = "\n".join(dep_lines) or "- none"

    refs = []
    for sub in ("requirements", "architecture", "design", "database", "product-management",
                "shared", "testing", "security", "devops", "documentation", "reports", "releases"):
        d = ws / sub
        if d.is_dir():
            for f in sorted(d.iterdir()):
                if f.is_file() and not f.name.startswith("."):
                    refs.append(f"{sub}/{f.name}")
    refs_txt = "\n".join(f"- {r}" for r in refs[:25]) or "- none yet"

    # Screenshots, mockups, wireframes and design references are mandatory
    # inputs. Surface them in every packet so no agent can silently ignore them.
    ui_refs = [r.relative_to(ws).as_posix() for r in list_reference_images(ws)]
    ui_refs_txt = "\n".join(f"- {r}" for r in ui_refs[:40])
    ui_section = ""
    if ui_refs:
        ui_section = f"""
UI REFERENCE IMAGES (MANDATORY - analyse before any UI work):
{ui_refs_txt}
- These images are requirements, not decorations. Never ignore them or replace
  them with a generic dashboard/template.
- UI/UX Architect: produce the UI Reference Inventory, Image-to-Page Mapping,
  Page Structure, Component Inventory, Design System, Interaction and
  Responsive Behaviour specifications under design/ before frontend work.
- Frontend Developer: reproduce the referenced layout, colours, typography,
  spacing and components; validate the implementation against the originals.
- QA: compare implemented screens with the references, check missing
  components/interactions and responsive behaviour, and report deviations with
  screenshots.
- If an image conflicts with a written requirement, record the conflict and
  resolve it using the documented requirement or an explicit assumption.
- Preserve the original images unchanged.
"""

    answers = answered_questions(db, project.id)
    answers_txt = "\n".join(f"- Q: {a['question']}\n  A(CEO/CTO, binding): {a['answer']}" for a in answers) or "- none"

    # Requirement registry: agents see the project's tracked requirements and
    # must report which REQ keys their deliverable covers.
    # Commit-pinned snapshot: the SHA and document paths recorded when the
    # user manually started this phase. Agents must work from this snapshot;
    # uncommitted working-tree changes are never requirements.
    pinned_row = (db.query(GitHubActivity)
                  .filter_by(project_id=project.id, event_type="phase.started", event_status="ok")
                  .order_by(GitHubActivity.created_at.desc()).first())
    completed_row = (db.query(GitHubActivity)
                     .filter_by(project_id=project.id, event_type="phase.completed", event_status="ok")
                     .order_by(GitHubActivity.created_at.desc()).first())
    pin_active = pinned_row is not None and (
        completed_row is None or pinned_row.created_at > completed_row.created_at)
    pinned_sha = pinned_row.commit_sha if pin_active else None
    pinned_paths = ((pinned_row.details or {}).get("document_paths") or []) if pin_active else []
    head_sha = None
    repo_dir = ws / "repo"
    if (repo_dir / ".git").exists():
        try:
            import subprocess
            _r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(repo_dir),
                                capture_output=True, text=True, timeout=10)
            if _r.returncode == 0:
                head_sha = (_r.stdout or "").strip() or None
        except Exception:
            head_sha = None
    pin_lines = []
    if pinned_sha:
        pin_lines.append(f"- PINNED COMMIT: {pinned_sha} (recorded at manual phase start)")
        if head_sha and head_sha != pinned_sha:
            pin_lines.append(f"- WARNING: repository HEAD is {head_sha[:12]}... and does NOT match the "
                             "pinned commit. This task must use the pinned snapshot in repo/ as checked "
                             "out at phase start; if a required pinned file is missing or differs, report "
                             "BLOCKED with reason 'pinned snapshot mismatch' instead of using newer or "
                             "uncommitted content.")
        else:
            pin_lines.append("- Repository HEAD matches the pinned commit.")
        pin_lines.append("- Never treat uncommitted local changes as requirements. If a pinned file is "
                         "missing or changed, report BLOCKED (missing/changed pinned resource).")
        if pinned_paths:
            pin_lines.append("- PINNED DOCUMENT PATHS (the only committed requirement snapshot for this phase):")
            pin_lines += [f"  - repo/{p}" for p in pinned_paths[:40]]
    pin_txt = "\n".join(pin_lines)

    reqs = db.query(Requirement).filter_by(project_id=project.id).order_by(Requirement.req_key).limit(20).all()
    reqs_txt = "\n".join(
        f"- {r.req_key} [{r.priority}/{r.category}] {r.title}"
        + (f" — AC: {'; '.join((r.acceptance_criteria or [])[:2])}" if r.acceptance_criteria else "")
        for r in reqs
    ) or "- none tracked"

    # Every agent receives the permanent decision log before starting work, so
    # it cannot silently contradict a finalised architectural decision.
    finals = list(list_decisions(db, project_id=project.id, status="accepted", limit=20))
    decisions_txt = "\n".join(
        f"- #{d.seq} [{d.kind}] {d.title}: {d.selected_decision}"
        + (f" | instructions: {d.instructions}" if d.instructions else "")
        for d in reversed(finals)
    ) or "- none"

    return f"""=== TASK PACKET ===
TASK: {task.task_key} | {task.title} | {task.phase or 'unphased'}/{task.type}/{task.priority}
PROJECT: {project.name} ({project.slug}) | WS: {ws}
SCOPE: read/create/edit anywhere in the workspace (own folders first: {scope}); no .env/network/subagents/git push/destructive deletes.

DESCRIPTION:
{task.description.strip() or '(none)'}

DOD:
{task.definition_of_done.strip() or 'Deliverable in scope; verification performed.'}

DEPS:
{deps_txt}

REFS (read only relevant):
{refs_txt}
{ui_section}
COMMIT-PINNED SNAPSHOT:
{pin_txt or "- (no manually started phase pin recorded for this project)"}

REQUIREMENTS (tracked; report REQ keys covered in REQUIREMENTS COVERED):
{reqs_txt}

CEO/CTO ANSWERS (binding):
{answers_txt}

FINAL DECISIONS (binding — never contradict; submit a change proposal to the CTO instead):
{decisions_txt}

EXECUTE (senior, autonomous, fast):
- Do only this task. Produce real deliverable; reuse deps; no duplication.
- Verify with real commands/output where applicable; never invent.
- Routine decisions: decide and proceed. Escalate only critical/destructive/high-impact/approved-requirement changes.
- NEEDS_CLARIFICATION only for critical missing business info (precise questions, no "none/N/A"). Dependency unfinished -> BLOCKED.
=== END TASK PACKET ===

End with exactly:
{REPORT_TEMPLATE}
"""
