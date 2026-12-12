"""Structured task packet assembly (context minimization per milestone-1 §4)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from ..agents.generate import REPORT_TEMPLATE
from ..decisions.service import list_decisions
from ..models import Agent, Project, Requirement, Task, TaskDependency
from ..org.catalog import AGENT_BY_KEY
from .stages import answered_questions

WORKSPACE_DIRS = (
    "requirements product-management architecture design frontend backend database testing "
    "security devops documentation reports logs releases shared"
)


def _ui_reference_block(ws: Path) -> str:
    """Reference images that must be analysed before any UI work."""
    from ..intake.ui_references import INVENTORY_PATH, MAPPING_PATH, load_manifest

    rows = load_manifest(ws).get("references") or []
    if not rows:
        return ""
    lines = [
        f"- {row.get('id')} {row.get('path')} (source: {row.get('source')})"
        for row in rows[:40]
    ]
    return (
        "UI REFERENCE IMAGES (mandatory — these are requirements, not decorations):\n"
        + "\n".join(lines)
        + f"\n- Analyse every image before building UI. Keep the originals unchanged.\n"
        + f"- Fill in the Image-to-Page Mapping in {MAPPING_PATH} (inventory: {INVENTORY_PATH}).\n\n"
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

    answers = answered_questions(db, project.id)
    answers_txt = "\n".join(f"- Q: {a['question']}\n  A(CEO/CTO, binding): {a['answer']}" for a in answers) or "- none"

    # Requirement registry: agents see the project's tracked requirements and
    # must report which REQ keys their deliverable covers.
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

{_ui_reference_block(ws)}REQUIREMENTS (tracked; report REQ keys covered in REQUIREMENTS COVERED):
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
