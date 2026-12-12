"""Target-directory validation + project workspace seeding (architecture-v2 §3)."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from ..config import AGENTS_DIR, REPO_ROOT

WORKSPACE_FOLDERS = (
    "requirements", "requirements/extracted", "product-management", "architecture", "design",
    "frontend", "backend", "database", "testing", "security", "devops", "documentation",
    "reports", "logs", "releases", "shared",
)

AGENTS_MD = """# AGENTS.md — Project Constitution

You are working inside an **AI software development organisation** project workspace.
You are one agent; the orchestrator assigns you tasks; the CEO (human) approves decisions.

## Workspace rules
- **This directory is your project root.** Never touch anything outside it.
- Create/edit files **only inside your own write scope** (see your agent definition); plus append
  one line to `shared/status.md`.
- Read `requirements/` first; read `architecture/`, `design/`, `database/` before building.
- Shared context: read `shared/status.md` before starting; append a one-line update when done.
- Never invent critical business rules: return STATUS: NEEDS_CLARIFICATION with precise OPEN
  QUESTIONS. Never claim a test passed unless you ran it. Never read `.env`.
- End every task with the exact `=== TASK REPORT ===` block required by your agent definition.

## UI reference images (mandatory)
- Screenshots, UI mockups, wireframes, diagrams and design-reference images in `requirements/`
  are **requirements**, not decorative attachments. Never ignore them.
- Before UI implementation, produce the UI Reference Inventory, Image-to-Page Mapping, Page
  Structure, Component Inventory, Design System, Interaction and Responsive Behaviour specs.
  Keep them in `design/` and preserve the original images unchanged.
- Reproduce the referenced layout and visual style; do not replace detailed references with a
  generic template. Validate the implementation against the original images.
- If an image conflicts with written requirements, record the conflict and resolve it using the
  documented requirement or an explicit, recorded assumption.
- QA compares implemented screens with the references and reports visual deviations with screenshots.

## Folders
- `requirements/` — original CEO documents + extracted text (+ `srs-draft.md`, `srs.md`)
- `product-management/` — scope, roadmap
- `architecture/` — system-design.md, api-spec.md, dev-plan.json/md
- `design/` — ui-spec.md
- `frontend/` `backend/` `database/` — implementation
- `testing/` — test reports, defects.json
- `security/` — security reports
- `devops/` — deployment instructions
- `documentation/` — user manual, api docs
- `reports/` — cto-review.md, delivery-report.md
- `shared/` — status.md, decisions.md
"""

STATUS_MD = "# Status\n\n(one-line progress notes appended by agents; newest last)\n"
DECISIONS_MD = "# Decisions\n\n(architecture decisions recorded by agents; append-only)\n"


def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    return s or "project"


def allowed_roots() -> list[Path]:
    roots = [REPO_ROOT.resolve(), Path.home().resolve()]
    extra = os.environ.get("REQUIREMENT_READ_ROOTS", "")
    for p in extra.split(os.pathsep):
        if p.strip():
            try:
                roots.append(Path(p).expanduser().resolve())
            except OSError:
                pass
    # de-duplicate
    out: list[Path] = []
    for r in roots:
        if r not in out:
            out.append(r)
    return out


def is_within(root: Path, target: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def validate_target_directory(raw: str) -> Path:
    """Validate a CEO-chosen development directory. Returns the resolved path.

    Rules (architecture-v2 §3): absolute, within allowed roots, existing or creatable,
    writable. Raises ValueError with a human-readable message.
    """
    if not raw or not raw.strip():
        raise ValueError("target directory is required")
    p = Path(raw.strip()).expanduser()
    if not p.is_absolute():
        raise ValueError(f"target directory must be an absolute path, got '{raw}'")
    try:
        p = p.resolve()
    except OSError as e:
        raise ValueError(f"cannot resolve path: {e}") from e

    roots = allowed_roots()
    if not any(is_within(r, p) for r in roots):
        raise ValueError(
            f"target directory '{p}' is outside allowed roots "
            f"({', '.join(str(r) for r in roots)}); ask the operator to extend "
            "REQUIREMENT_READ_ROOTS")

    if p.exists():
        if not p.is_dir():
            raise ValueError(f"'{p}' exists but is not a directory")
    else:
        parent = p.parent
        if not parent.exists():
            raise ValueError(f"parent directory '{parent}' does not exist")
        # creatable check without creating yet
        if not os.access(parent, os.W_OK):
            raise ValueError(f"parent directory '{parent}' is not writable")
    if not _writable(p):
        raise ValueError(f"directory '{p}' is not writable")
    return p


def _writable(p: Path) -> bool:
    probe_root = p if p.exists() else p.parent
    probe = probe_root / f".orch-write-probe-{os.getpid()}"
    try:
        probe.touch()
        probe.unlink()
        return True
    except OSError:
        return os.access(probe_root, os.W_OK)


def create_workspace(target: Path, slug: str, project_name: str, description: str = "") -> Path:
    """Create `<target>/<slug>/` with the standard skeleton. Idempotent."""
    ws = (target / slug).resolve()
    target.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    for folder in WORKSPACE_FOLDERS:
        (ws / folder).mkdir(parents=True, exist_ok=True)

    # seed .opencode with the organisation agents + config so discovery works anywhere
    oc_dir = ws / ".opencode"
    agents_out = oc_dir / "agents"
    agents_out.mkdir(parents=True, exist_ok=True)
    if AGENTS_DIR.is_dir():
        for f in AGENTS_DIR.glob("*.md"):
            shutil.copy2(f, agents_out / f.name)
    repo_cfg = REPO_ROOT / "opencode.jsonc"
    if repo_cfg.exists():
        shutil.copy2(repo_cfg, ws / "opencode.jsonc")

    agents_md = ws / "AGENTS.md"
    if not agents_md.exists():
        header = f"# Project: {project_name}\n\n{description.strip()}\n\n" if description.strip() else \
                 f"# Project: {project_name}\n\n"
        agents_md.write_text(header + AGENTS_MD, encoding="utf-8", newline="\n")

    shared = ws / "shared"
    if not (shared / "status.md").exists():
        (shared / "status.md").write_text(STATUS_MD, encoding="utf-8", newline="\n")
    if not (shared / "decisions.md").exists():
        (shared / "decisions.md").write_text(DECISIONS_MD, encoding="utf-8", newline="\n")
    return ws
