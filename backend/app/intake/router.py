"""Requirement intake: document upload/extraction + submit + directory browsing."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..db import get_db
from ..github.service import GitHubError, ensure_repo_checkout, get_repo_activity, verify_repository, resolve_git_token
from ..models import (GitHubActivity, Project, ProjectDocument, ProjectPhase,
                      Requirement, RequirementCoverage, new_id, now_ms)
from ..orchestrator.stages import create_stage_tasks
from ..projects.actions import can_pause_project, can_resume_project
from .extract import IMAGE_EXTS, SUPPORTED_EXTS, extract_text
from .ui_references import (
    extract_embedded_images,
    reference_payload,
    save_uploaded_image,
    scan_workspace_references,
    sync_references,
)
from .workspace import allowed_roots, is_within, validate_target_directory

router = APIRouter(tags=["intake"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB per file
MAX_FILES_PER_REQUEST = 10

KIND_MAP = {
    ".md": "requirement", ".txt": "requirement", ".pdf": "requirement", ".docx": "requirement",
    ".doc": "requirement", ".xlsx": "requirement", ".xls": "requirement", ".csv": "requirement",
}


class RepoVerifyRequest(BaseModel):
    repository_url: str
    branch: str | None = None


# ---------------------------------------------------------------------------
# GitHub repository verification
# ---------------------------------------------------------------------------

@router.post("/api/github/verify")
def verify_repo(payload: RepoVerifyRequest, db: Session = Depends(get_db)):
    try:
        meta = verify_repository(payload.repository_url, branch=payload.branch)
    except GitHubError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True, "repository": meta}


@router.post("/api/projects/{project_id}/github/sync")
def sync_project_repo(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not project.github_repo_url:
        raise HTTPException(400, "Project has no connected GitHub repository.")
    try:
        meta = verify_repository(project.github_repo_url)
        live = get_repo_activity(project.github_repo_url)
    except GitHubError as e:
        db.add(GitHubActivity(project_id=project.id, event_type="repository.sync_failed",
                              event_status="error", details={"error": str(e)[:300]}))
        db.commit()
        raise HTTPException(400, str(e)) from e
    project.github_connection_status = "verified"
    project.github_default_branch = meta.get("default_branch") or project.github_default_branch
    project.github_last_sync_at = now_ms()
    db.add(GitHubActivity(project_id=project.id, event_type="repository.synced", event_status="ok",
                          branch_name=project.github_default_branch,
                          details={"commits": len(live.get("commits", [])), "pull_requests": len(live.get("pull_requests", []))}))
    db.commit()
    return {"ok": True, "repository": meta, "activity": live}


# ---------------------------------------------------------------------------
# filesystem browsing (for the directory picker)
# ---------------------------------------------------------------------------

@router.get("/api/fs/dirs")
def list_dirs(path: str | None = None):
    """Directory listing restricted to allowed roots (architecture-v2 A3/A4)."""
    roots = [str(r) for r in allowed_roots()]
    if path is None or path.strip() == "":
        return {"roots": roots, "current": None, "parent": None, "dirs": roots}
    p = Path(path.strip()).expanduser()
    try:
        p = p.resolve()
    except OSError as e:
        raise HTTPException(400, f"cannot resolve path: {e}") from e
    if not any(is_within(r, p) for r in allowed_roots()):
        raise HTTPException(403, f"path '{p}' is outside allowed roots")
    if not p.exists() or not p.is_dir():
        raise HTTPException(404, f"directory not found: {p}")
    try:
        dirs = sorted(
            [str(c) for c in p.iterdir() if c.is_dir() and not c.name.startswith(".")],
            key=lambda s: s.lower(),
        )
    except OSError as e:
        raise HTTPException(500, f"cannot list directory: {e}") from e
    parent = str(p.parent) if any(is_within(r, p.parent) for r in allowed_roots()) else None
    return {"roots": roots, "current": str(p), "parent": parent, "dirs": dirs}


# ---------------------------------------------------------------------------
# document upload + extraction
# ---------------------------------------------------------------------------

def _safe_name(name: str) -> str:
    base = os.path.basename(name or "document")
    base = re.sub(r"[^a-zA-Z0-9._ -]+", "_", base).strip() or "document"
    return base[:200]


def _extract_phases_from_text(text: str) -> list[dict]:
    """Heuristic phase extraction from requirement document text."""
    lines = [l.rstrip() for l in (text or "").splitlines()]
    phases: list[dict] = []
    current: dict | None = None
    phase_re = re.compile(r"^\s*(?:#{1,4}\s*)?(?:phase\s*(\d+)\s*[:.\-)\]]\s*(.+?)|(\d+)\s*[.)]\s*(.+?))\s*$", re.I)
    bullet_re = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+)")
    for line in lines:
        m = phase_re.match(line)
        if m:
            num = int(m.group(1) or m.group(3))
            name = (m.group(2) or m.group(4) or "").strip()
            # avoid false positives like "1. something" in normal lists unless clearly phase-ish or early in structured list
            is_explicit = bool(m.group(1))
            if not is_explicit and len(name) > 80:
                continue
            if not is_explicit and not re.search(r"\b(phase|stage|milestone|sprint)\b", line, re.I):
                # only accept numbered items as phases when we have not seen explicit "Phase" markers yet
                # and line looks like a major section heading in markdown
                if not line.strip().startswith('#'):
                    continue
            current = {
                "phase_number": num,
                "phase_key": f"phase_{num}",
                "name": name[:200],
                "description": "",
                "requirements": [],
                "acceptance_criteria": [],
            }
            phases.append(current)
            continue
        if current:
            b = bullet_re.match(line)
            if b:
                item = b.group(1).strip()
                if not item:
                    continue
                low = item.lower()
                if any(k in low for k in ["acceptance", "criteria", "verify", "must pass", "done when"]):
                    current["acceptance_criteria"].append(item[:500])
                else:
                    current["requirements"].append(item[:500])
            elif line.strip() and not line.strip().startswith('#'):
                if not current["description"]:
                    current["description"] = line.strip()[:1000]
                elif len(current["description"]) < 1000:
                    current["description"] = (current["description"] + " " + line.strip())[:1000]
    # de-dup by phase number keep first
    seen = set()
    out = []
    for p in phases:
        if p["phase_number"] in seen:
            continue
        seen.add(p["phase_number"])
        out.append(p)
    return out


def _store_extracted_phases(db: Session, project: Project, text: str) -> list[ProjectPhase]:
    existing = db.query(ProjectPhase).filter_by(project_id=project.id).count()
    if existing:
        return db.query(ProjectPhase).filter_by(project_id=project.id).order_by(ProjectPhase.phase_number).all()
    phases = _extract_phases_from_text(text)
    if not phases:
        # fallback proposal - CTO/PM will finalize internally; still make phases visible.
        phases = [
            {"phase_number": 1, "phase_key": "phase_1", "name": "Requirements & Planning", "description": "Confirm requirements, inspect repository, and finalize implementation plan.", "requirements": ["Review uploaded requirement document", "Inspect existing GitHub codebase"], "acceptance_criteria": ["Requirements understood and implementation plan finalized"]},
            {"phase_number": 2, "phase_key": "phase_2", "name": "Implementation", "description": "Implement required functionality in the connected repository.", "requirements": ["Implement features from the requirement document"], "acceptance_criteria": ["Required features implemented in code"]},
            {"phase_number": 3, "phase_key": "phase_3", "name": "Testing & Delivery", "description": "Test, review, document, and prepare delivery.", "requirements": ["Run tests and validate acceptance criteria"], "acceptance_criteria": ["Tests/reviews completed and delivery artifacts prepared"]},
        ]
    rows = []
    for p in phases:
        row = ProjectPhase(
            project_id=project.id,
            phase_number=p["phase_number"],
            phase_key=p.get("phase_key") or f"phase_{p['phase_number']}",
            name=p["name"],
            description=p.get("description") or "",
            requirements=p.get("requirements") or [],
            acceptance_criteria=p.get("acceptance_criteria") or [],
            status="planned",
        )
        db.add(row)
        rows.append(row)
    db.commit()
    for r in rows:
        db.refresh(r)
    return rows


@router.post("/api/projects/{project_id}/documents")
async def upload_documents(project_id: str, files: list[UploadFile] = File(...),
                           db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not files:
        raise HTTPException(400, "no files provided")
    if len(files) > MAX_FILES_PER_REQUEST:
        raise HTTPException(400, f"max {MAX_FILES_PER_REQUEST} files per request")
    ws = Path(project.workspace_path) if project.workspace_path else None
    if ws is None:
        raise HTTPException(409, "project has no workspace")

    req_dir = ws / "requirements"
    ext_dir = req_dir / "extracted"
    req_dir.mkdir(parents=True, exist_ok=True)
    ext_dir.mkdir(parents=True, exist_ok=True)

    results = []
    reference_items: list[dict] = []
    for f in files:
        name = _safe_name(f.filename or "document")
        raw = await f.read()
        if len(raw) > MAX_UPLOAD_BYTES:
            results.append({"filename": name, "ok": False,
                            "error": f"file too large (max {MAX_UPLOAD_BYTES // (1024*1024)} MB)"})
            continue
        ext = Path(name).suffix.lower()
        warnings: list[str] = []
        if ext and ext not in SUPPORTED_EXTS:
            warnings.append(f"unsupported type '{ext}'; stored without extraction")

        if ext in IMAGE_EXTS:
            # Screenshots, mockups and wireframes are mandatory UI references:
            # preserve the original under requirements/images/ and register it.
            ref = save_uploaded_image(name, raw, ws)
            reference_items.append(ref)
            target = ws / ref["path"]
            text = ""
            kind = "ui_reference"
            processing = "stored"
            warnings.append("image preserved as a UI reference; no OCR text extraction performed")
        else:
            target = req_dir / name
            # avoid clobbering an existing requirement with the same name
            if target.exists():
                stem, suffix = target.stem, target.suffix
                n = 2
                while target.exists():
                    target = req_dir / f"{stem}-{n}{suffix}"
                    n += 1
            target.write_bytes(raw)

            text, extract_warnings = extract_text(target, raw)
            warnings.extend(extract_warnings)
            # Pull embedded screenshots/mockups out of DOCX/PDF documents so the
            # UI/UX, frontend and QA agents can analyse the originals.
            reference_items.extend(extract_embedded_images(target.name, raw, ws))
            kind = KIND_MAP.get(ext, "requirement" if ext in SUPPORTED_EXTS else "other")
            processing = "extracted" if text else ("stored" if not extract_warnings else "warning")

        sidecar_path = None
        if text:
            sidecar = ext_dir / (target.stem + ".txt")
            sidecar.write_text(text, encoding="utf-8", newline="\n")
            sidecar_path = str(sidecar.relative_to(ws))

        digest = hashlib.sha256(raw).hexdigest()[:32]
        doc = ProjectDocument(
            id=new_id("doc"), project_id=project.id,
            kind=kind,
            title=target.name, path=target.relative_to(ws).as_posix(),
            checksum=digest, status="draft", version=1,
            original_filename=f.filename or target.name,
            file_type=ext.lstrip('.') or 'unknown',
            extracted_text_path=sidecar_path,
            processing_status=processing,
        )
        db.add(doc)
        db.commit()
        emit(db, "document.uploaded", f"Document uploaded: {target.name}",
             project_id=project.id, payload={"path": doc.path, "bytes": len(raw)}, commit=True)
        results.append({
            "ok": True, "id": doc.id, "filename": target.name, "kind": doc.kind,
            "path": doc.path, "bytes": len(raw), "extracted_chars": len(text),
            "preview": text[:800], "warnings": warnings,
        })

    if reference_items:
        sync_references(ws, reference_items)
        emit(db, "ui.references.detected",
             f"{len(reference_items)} UI reference image(s) captured for analysis",
             project_id=project.id,
             payload={"count": len(reference_items),
                      "paths": [r["path"] for r in reference_items][:50]},
             commit=True)
    # mark project requirement processing
    has_text = any(r.get("ok") and (r.get("extracted_chars") or 0) > 0 for r in results)
    project.requirement_doc_name = next((r.get("filename") for r in results if r.get("ok")), project.requirement_doc_name)
    project.requirement_processing_status = "extracted" if has_text else "uploaded"
    db.commit()
    audit(db, "documents.uploaded", entity_type="project", entity_id=project.id,
          after={"count": sum(1 for r in results if r.get("ok"))}, commit=True)
    return {"project_id": project.id, "results": results,
            "ui_references": [r["path"] for r in reference_items]}


@router.get("/api/projects/{project_id}/documents")
def list_documents(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path) if project.workspace_path else None
    rows = db.query(ProjectDocument).filter_by(project_id=project_id, kind="requirement").all()
    out = []
    for d in rows:
        sidecar = None
        if ws:
            cand = ws / "requirements" / "extracted" / (Path(d.title).stem + ".txt")
            if cand.exists():
                sidecar = cand
        text = sidecar.read_text(encoding="utf-8", errors="replace") if sidecar else ""
        full = (ws / d.path) if ws else None
        out.append({
            "id": d.id, "kind": d.kind, "title": d.title, "path": d.path,
            "original_filename": d.original_filename or d.title,
            "file_type": d.file_type or Path(d.title).suffix.lstrip('.'),
            "processing_status": d.processing_status or ("extracted" if text else "stored"),
            "bytes": (full.stat().st_size if full and full.exists() else None),
            "extracted_chars": len(text), "preview": text[:1000],
            "created_at": d.created_at,
        })
    return out


@router.delete("/api/projects/{project_id}/documents/{doc_id}")
def delete_document(project_id: str, doc_id: str, db: Session = Depends(get_db)):
    doc = db.query(ProjectDocument).filter_by(id=doc_id, project_id=project_id).first()
    if not doc:
        raise HTTPException(404, "document not found")
    project = db.query(Project).filter_by(id=project_id).first()
    ws = Path(project.workspace_path) if project and project.workspace_path else None
    if ws:
        for p in ((ws / doc.path),
                  ws / "requirements" / "extracted" / (Path(doc.title).stem + ".txt")):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
    db.delete(doc)
    db.commit()
    emit(db, "document.deleted", f"Document removed: {doc.title}", project_id=project_id,
         commit=True)
    return {"deleted": True}


# ---------------------------------------------------------------------------
# submit
# ---------------------------------------------------------------------------

CATEGORY_KEYWORDS = {
    "security": ("security", "auth", "password", "permission", "rbac", "access control"),
    "performance": ("performance", "load", "latency", "speed", "throughput"),
    "usability": ("usability", "responsive", "ui", "ux", "accessibility", "tablet", "mobile"),
    "reliability": ("reliability", "persist", "backup", "error handling", "logging"),
    "integration": ("integration", "api", "webhook", "third-party"),
    "data": ("database", "data", "schema", "migration"),
}

ACCEPTANCE_KEYWORDS = ("acceptance", "criteria", "verify", "must pass", "done when",
                      "test case", "validation")

_FALLBACK_REQUIREMENTS = [
    {"req_key": "REQ-1", "title": "Core functionality",
     "description": "Implement the core features described in the requirement document.",
     "category": "functional", "priority": "high", "acceptance_criteria": [], "source": None},
    {"req_key": "REQ-2", "title": "Authentication and authorization",
     "description": "Secure access with role-based permissions.",
     "category": "security", "priority": "high", "acceptance_criteria": [], "source": None},
    {"req_key": "REQ-3", "title": "Deployment and operations",
     "description": "Provide Docker Compose deployment and documentation.",
     "category": "functional", "priority": "medium", "acceptance_criteria": [], "source": None},
]


def _categorize_requirement(text: str, section: str) -> str:
    low = (section + " " + text).lower()
    for cat, kws in CATEGORY_KEYWORDS.items():
        if any(kw in low for kw in kws):
            return cat
    return "functional"


def _priority_for(text: str, section: str) -> str:
    low = (section + " " + text).lower()
    if any(k in low for k in ("must", "critical", "required", "shall")):
        return "high"
    if any(k in low for k in ("should", "nice to have", "optional")):
        return "medium"
    return "medium"


REQUIREMENT_BEARING = (
    "feature", "requirement", "functional", "non-functional", "non functional",
    "security", "performance", "usability", "reliability", "integration", "data",
    "capability", "scope", "mvp", "core", "behaviour", "behavior", "must",
)
CONTEXT_SECTIONS = (
    "overview", "problem", "user", "target user", "stakeholder", "constraint",
    "assumption", "deliverable", "acceptance criteria", "test", "glossary",
    "out of scope", "out-of-scope",
)
META_PREFIXES = ("note", "see", "e.g", "i.e", "todo", "tbd", "n/a", "etc")


def _section_bears_requirements(section: str) -> bool:
    low = (section or "").lower()
    if not low.strip():
        return True
    if any(c in low for c in CONTEXT_SECTIONS):
        return False
    return True


def _is_requirement_bullet(item: str, section: str, indent: int) -> bool:
    item = (item or "").strip()
    if len(item) < 8 or len(item) > 400:
        return False
    low = item.lower()
    if any(low.startswith(p) for p in META_PREFIXES):
        return False
    if item.endswith(":") and len(item) < 40:
        return False
    # Explicit requirement language always counts.
    if any(k in low for k in ("must", "shall", "should", "will", "needs to", "has to", "required to")):
        return True
    # Top-level bullets only count as requirements in requirement-bearing sections.
    if indent > 0:
        return False
    if not _section_bears_requirements(section):
        return False
    return True


def _extract_requirements_from_text(text: str) -> list[dict]:
    """Heuristic extraction of uniquely-identified requirements from text.

    Only bullets that read like actual requirements become REQ-n entries;
    sub-bullets and context-only bullets are skipped or attached as acceptance
    criteria. De-duplicates near-identical titles.
    """
    lines = [l.rstrip() for l in (text or "").splitlines()]
    out: list[dict] = []
    seen_titles: set[str] = set()
    current_section = ""
    current_req: dict | None = None
    bullet_re = re.compile(r"^(\s*)(?:[-*]|\d+[.)])\s+(.+)")
    header_re = re.compile(r"^#{1,4}\s+(.+)$")
    n = 0
    for line in lines:
        hm = header_re.match(line.strip())
        if hm:
            current_section = hm.group(1).strip()[:200]
            current_req = None
            continue
        bm = bullet_re.match(line)
        if not bm:
            continue
        indent, item = len(bm.group(1)), bm.group(2).strip()
        if not item:
            continue
        low = item.lower()
        # Acceptance-criteria bullets attach to the current requirement.
        if any(k in low for k in ACCEPTANCE_KEYWORDS) and current_req is not None and indent > 0:
            current_req["acceptance_criteria"].append(item[:500])
            continue
        if not _is_requirement_bullet(item, current_section, indent):
            continue
        key = re.sub(r"\s+", " ", low)[:80]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        n += 1
        req = {
            "req_key": f"REQ-{n}",
            "title": item[:200],
            "description": item,
            "category": _categorize_requirement(item, current_section),
            "priority": _priority_for(item, current_section),
            "acceptance_criteria": [],
            "source": current_section or None,
        }
        out.append(req)
        current_req = req
    # Re-number sequentially after filtering/dedup.
    for i, r in enumerate(out, start=1):
        r["req_key"] = f"REQ-{i}"
    return out


def _store_requirements(db: Session, project: Project, text: str) -> list[Requirement]:
    existing = db.query(Requirement).filter_by(project_id=project.id).count()
    if existing:
        return db.query(Requirement).filter_by(project_id=project.id).order_by(Requirement.req_key).all()
    reqs = _extract_requirements_from_text(text) or _FALLBACK_REQUIREMENTS
    rows: list[Requirement] = []
    for r in reqs:
        row = Requirement(
            project_id=project.id,
            req_key=r["req_key"],
            title=r["title"],
            description=r.get("description") or "",
            category=r.get("category") or "functional",
            priority=r.get("priority") or "medium",
            acceptance_criteria=r.get("acceptance_criteria") or [],
            source=r.get("source"),
            status="pending",
        )
        db.add(row)
        rows.append(row)
    db.flush()
    for row in rows:
        db.add(RequirementCoverage(
            project_id=project.id,
            requirement_id=row.id,
            status="pending",
        ))
    db.commit()
    for row in rows:
        db.refresh(row)
    return rows


def _combined_requirement_text(ws: Path) -> str:
    ext_dir = ws / "requirements" / "extracted"
    if not ext_dir.exists():
        return ""
    parts = []
    for p in sorted(ext_dir.glob("*.txt")):
        try:
            t = p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            t = ""
        if t:
            parts.append(f"# {p.stem}\n\n{t}")
    return "\n\n".join(parts)


@router.post("/api/projects/{project_id}/submit")
def submit_requirements(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if project.status not in ("awaiting_requirements", "draft"):
        raise HTTPException(409, f"project already submitted (status={project.status})")
    doc_count = db.query(ProjectDocument).filter_by(project_id=project_id).count()
    if doc_count < 1:
        raise HTTPException(400, "at least one requirement document is required before submit")
    ws = Path(project.workspace_path) if project.workspace_path else None
    if not ws:
        raise HTTPException(409, "project has no workspace")

    # Process requirement doc / extract phases
    text = _combined_requirement_text(ws)
    if not text.strip():
        project.requirement_processing_status = "failed"
        db.commit()
        raise HTTPException(400, "Requirement document could not be extracted. Please upload a readable document.")

    project.requirement_processing_status = "processing"
    db.commit()
    phases = _store_extracted_phases(db, project, text)
    requirements = _store_requirements(db, project, text)
    # Store a compact summary for dashboard (no secrets, just extracted plan)
    project.requirement_summary = (text[:4000]).strip()
    project.requirement_processing_status = "processed"

    # ensure repo cloned if connected but missing (best effort)
    if project.github_repo_url:
        try:
            token = resolve_git_token(db, project)
            ensure_repo_checkout(ws, project.github_repo_url, project.github_default_branch, token=token)
            db.add(GitHubActivity(project_id=project.id, event_type="repository.clone_ready", event_status="ok",
                                  branch_name=project.github_default_branch,
                                  details={"workspace": str(ws / 'repo')}))
        except GitHubError as e:
            db.add(GitHubActivity(project_id=project.id, event_type="repository.clone_failed", event_status="error",
                                  details={"error": str(e)[:300]}))
            # do not block submission if repo was already verified; workspace still exists

    project.status = "analysis"
    db.commit()
    created = create_stage_tasks(db, project, "analysis")
    emit(db, "project.submitted", f"Requirements submitted for project {project.name}",
         project_id=project.id, payload={"documents": doc_count, "tasks": len(created), "phases": len(phases)},
         commit=True)
    audit(db, "project.submitted", entity_type="project", entity_id=project.id, commit=True)
    # orchestrator picks the tasks up on its next tick
    return {"project_id": project.id, "status": project.status,
            "documents": doc_count, "tasks_created": len(created), "phases_extracted": len(phases),
            "requirements_created": len(requirements)}


@router.get("/api/projects/{project_id}/requirements")
def list_requirements(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    rows = db.query(Requirement).filter_by(project_id=project_id).order_by(Requirement.req_key).all()
    cov_by_req = {}
    for c in db.query(RequirementCoverage).filter_by(project_id=project_id).all():
        cov_by_req.setdefault(c.requirement_id, []).append(c)
    out = []
    for r in rows:
        covs = cov_by_req.get(r.id, [])
        out.append({
            "id": r.id, "req_key": r.req_key, "title": r.title,
            "description": r.description, "category": r.category,
            "priority": r.priority, "acceptance_criteria": r.acceptance_criteria or [],
            "source": r.source, "status": r.status,
            "coverage": [{
                "id": c.id, "task_id": c.task_id, "deliverable_id": c.deliverable_id,
                "status": c.status, "evidence": c.evidence,
            } for c in covs],
        })
    return {"project_id": project_id, "count": len(out), "requirements": out}


@router.get("/api/projects/{project_id}/requirements/coverage")
def requirement_coverage(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    reqs = db.query(Requirement).filter_by(project_id=project_id).all()
    covs = db.query(RequirementCoverage).filter_by(project_id=project_id).all()
    by_status: dict[str, int] = {}
    for c in covs:
        by_status[c.status] = by_status.get(c.status, 0) + 1
    covered = sum(1 for c in covs if c.status in ("covered", "verified"))
    return {
        "project_id": project_id,
        "total_requirements": len(reqs),
        "total_coverage_links": len(covs),
        "covered": covered,
        "coverage_pct": (round(100 * covered / len(reqs), 1) if reqs else 0.0),
        "by_status": by_status,
    }


@router.post("/api/projects/{project_id}/pause")
def pause_project(project_id: str, db: Session = Depends(get_db)):
    from ..models import now_ms
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not can_pause_project(db, project):
        raise HTTPException(409, f"project in status '{project.status}' cannot be paused")
    if project.paused_at:
        return {"paused": True, "project_id": project_id}
    project.paused_at = now_ms()
    db.commit()
    emit(db, "project.paused", f"Project paused: {project.name}", project_id=project.id,
         commit=True)
    return {"paused": True, "project_id": project_id}


@router.post("/api/projects/{project_id}/resume")
def resume_project(project_id: str, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=project_id).first()
    if not project:
        raise HTTPException(404, "project not found")
    if not can_resume_project(project):
        raise HTTPException(409, f"project in status '{project.status}' is not paused")
    project.paused_at = None
    db.commit()
    emit(db, "project.resumed", f"Project resumed: {project.name}", project_id=project.id,
         commit=True)
    return {"paused": False, "project_id": project_id}


@router.get("/api/projects/{project_id}/ui-references")
def list_ui_references(project_id: str, db: Session = Depends(get_db)):
    """UI reference images, inventory and image-to-page mapping for a project."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    return reference_payload(Path(project.workspace_path))


@router.post("/api/projects/{project_id}/ui-references/rescan")
def rescan_ui_references(project_id: str, db: Session = Depends(get_db)):
    """Rescan the workspace for reference images and refresh the inventory."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path)
    items = scan_workspace_references(ws)
    data = sync_references(ws, items)
    emit(db, "ui.references.rescanned",
         f"UI reference scan found {len(data.get('references', []))} image(s)",
         project_id=project_id, payload={"count": len(data.get("references", []))}, commit=True)
    return reference_payload(ws)


@router.get("/api/projects/{project_id}/ui-reference-file")
def ui_reference_file(project_id: str, path: str, db: Session = Depends(get_db)):
    """Serve a preserved UI reference image (workspace-path validated)."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path).resolve()
    target = (ws / path).resolve()
    if not is_within(ws / "requirements", target) or target.suffix.lower() not in IMAGE_EXTS:
        raise HTTPException(403, "not a UI reference image inside requirements/")
    if not target.is_file():
        raise HTTPException(404, "reference image not found")
    return FileResponse(target)


@router.get("/api/projects/{project_id}/document-content")
def document_content(project_id: str, path: str, db: Session = Depends(get_db)):
    """Read a text file inside the project workspace. Path traversal rejected."""
    project = db.query(Project).filter_by(id=project_id).first()
    if not project or not project.workspace_path:
        raise HTTPException(404, "project not found")
    ws = Path(project.workspace_path).resolve()
    target = (ws / path).resolve()
    if not is_within(ws, target):
        raise HTTPException(403, "path outside project workspace")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "file not found")
    if target.stat().st_size > 2 * 1024 * 1024:
        raise HTTPException(413, "file too large to preview")
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise HTTPException(500, f"cannot read file: {e}") from e
    return {"path": str(target.relative_to(ws)), "content": text}


# ---------------------------------------------------------------------------
# sample requirement document (downloadable template for CEO intake)
# ---------------------------------------------------------------------------

SAMPLE_REQUIREMENT_MD = """# Sample Project Requirement Document

## 1. Project Overview
**Project name:** Acme Task Tracker  
**Goal:** Build a simple internal web application where team members can create, assign, and track tasks.

## 2. Business Problem
The team currently tracks work in spreadsheets and chat messages. This causes missed deadlines, unclear ownership, and no single source of truth for task status.

## 3. Target Users
- **Team Member:** creates and updates their own tasks.
- **Team Lead:** assigns tasks, reviews progress, and views team workload.
- **Admin:** manages users and basic settings.

## 4. Core Features (MVP)
1. **Authentication**
   - Users can sign up, log in, and log out.
   - Roles: Admin, Team Lead, Team Member.
2. **Task Management**
   - Create task with title, description, priority, due date, assignee.
   - Task statuses: Todo, In Progress, Blocked, Done.
   - Edit, delete (with confirmation), and filter tasks.
3. **Dashboard**
   - Show counts by status, overdue tasks, and tasks due this week.
   - Team Lead sees team-wide view; Team Member sees own tasks.
4. **Comments**
   - Users can add comments to a task with timestamp and author.

## 5. Non-Functional Requirements
- **Security:** Passwords hashed; role-based access control; input validation.
- **Performance:** Main pages load within 2 seconds for normal use.
- **Usability:** Responsive UI for desktop and tablet.
- **Reliability:** Data persisted in a database; basic error handling and logging.

## 6. Constraints & Assumptions
- Initial deployment is for a single internal team (under 50 users).
- Web application only for MVP (no mobile app).
- Email notifications are out of scope for MVP.

## 7. Deliverables Expected
- Requirements/SRS summary
- Architecture/design document
- Working application (frontend + backend + database)
- Test report
- Deployment/run instructions
- User documentation

## 8. Acceptance Criteria
- A user can log in, create a task, assign it, change status, and add a comment.
- Dashboard reflects task status counts accurately.
- Unauthorized users cannot access protected pages/actions.
- Automated tests cover core task and auth flows.
- Project can be run locally using documented steps.
"""


@router.get("/api/sample-requirement")
def download_sample_requirement():
    return Response(
        content=SAMPLE_REQUIREMENT_MD,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sample-requirement.md"'},
    )
