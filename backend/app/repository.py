"""Repository-backed verification for Phase 7.

Read-only helpers that inspect the local Git checkout and the persisted phase
state.  They never create commits, branches or pulls, and never fabricate a
commit SHA, branch or file list.  Missing or unverifiable repository state is
reported as ``blocked`` or ``stale``, never as verified.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from .github.service import parse_repo_url
from .models import GitHubActivity, Project, Requirement, RequirementCoverage, Task, TaskDeliverable
from .orchestrator.stages import STAGES, stage_tasks

log = logging.getLogger("orchestrator.repository")

TEXT_SUFFIXES = (
    ".md", ".txt", ".rst", ".adoc", ".json", ".yaml", ".yml", ".toml",
    ".cfg", ".ini", ".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".css",
    ".scss", ".sh", ".bash", ".sql", ".xml", ".csv", ".env.example",
)


# ---------------------------------------------------------------------------
# Git primitives (real Git, no network)
# ---------------------------------------------------------------------------

def _git(repo_dir: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update({
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "Never",
        "GIT_CONFIG_NOSYSTEM": "1",
    })
    try:
        return subprocess.run(
            ["git", *args], cwd=str(repo_dir), env=env,
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - platform edge
        log.warning("git command failed in %s: %s", repo_dir, exc)
        return subprocess.CompletedProcess(args=["git", *args], returncode=1, stdout="", stderr=str(exc))


def repository_configured(project: Project) -> bool:
    """True when the project has repository integration (now, not at creation).

    Applicability is derived from the current project fields so a legacy
    project that later receives a GitHub repository becomes subject to
    repository verification immediately.
    """
    if (project.github_repo_url or "").strip():
        return True
    return bool(
        (project.github_repo_owner or "").strip()
        and (project.github_repo_name or "").strip()
    )


def repo_root(project: Project) -> Optional[Path]:
    """Local clone directory for the project (workspace/repo) when present."""
    if not project.workspace_path:
        return None
    root = Path(project.workspace_path) / "repo"
    if root.is_dir():
        return root
    return None


def git_checkout(project: Project) -> Optional[Path]:
    """Return the checkout root only when it is a real Git repository."""
    root = repo_root(project)
    if root is not None and (root / ".git").exists():
        return root
    if project.workspace_path:
        ws = Path(project.workspace_path)
        if (ws / ".git").exists():
            return ws
    return None


def _head_sha(repo: Path) -> Optional[str]:
    proc = _git(repo, "rev-parse", "HEAD")
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value or None


def _current_branch(repo: Path) -> Optional[str]:
    proc = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value if value and value != "HEAD" else None


def _remote_url(repo: Path) -> Optional[str]:
    proc = _git(repo, "remote", "get-url", "origin")
    if proc.returncode != 0:
        return None
    value = (proc.stdout or "").strip()
    return value or None


def _dirty_lines(repo: Path) -> list[str]:
    proc = _git(repo, "status", "--porcelain", "-uall")
    if proc.returncode != 0:
        return []
    return [line for line in (proc.stdout or "").splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# Phase pin / repository identity
# ---------------------------------------------------------------------------

def active_phase_pin(db: Session, project: Project) -> Optional[dict[str, Any]]:
    """Return the active manually-started phase snapshot, if any."""
    started = (db.query(GitHubActivity)
               .filter_by(project_id=project.id, event_type="phase.started", event_status="ok")
               .order_by(GitHubActivity.created_at.desc()).first())
    if started is None:
        return None
    completed = (db.query(GitHubActivity)
                 .filter_by(project_id=project.id, event_type="phase.completed", event_status="ok")
                 .order_by(GitHubActivity.created_at.desc()).first())
    if completed is not None and completed.created_at > started.created_at:
        return None
    details = started.details or {}
    return {
        "phase_number": details.get("phase_number"),
        "phase_key": details.get("phase_key"),
        "commit_sha": started.commit_sha or details.get("commit_sha"),
        "branch": details.get("branch") or started.branch_name,
        "document_paths": details.get("document_paths") or [],
        "started_at": started.created_at,
    }


def _sha_matches(claimed: str, actual: Optional[str]) -> bool:
    if not claimed or not actual:
        return False
    claimed = str(claimed).strip().lower()
    actual = str(actual).strip().lower()
    if len(claimed) < 7:
        return claimed == actual
    return actual.startswith(claimed) or claimed.startswith(actual)


def repository_identity(db: Session, project: Project) -> dict[str, Any]:
    """Inspect the configured repository, checkout, branch and pinned commit."""
    reasons: list[str] = []
    configured = (project.github_repo_url or "").strip() or None
    owner = project.github_repo_owner
    name = project.github_repo_name
    if configured:
        try:
            ref = parse_repo_url(configured)
            owner = owner or ref.owner
            name = name or ref.name
        except Exception:  # noqa: BLE001 - invalid URL is a failed identity
            reasons.append("configured repository URL is invalid")
    configured_branch = project.github_working_branch or project.github_default_branch
    pin = active_phase_pin(db, project)
    checkout = git_checkout(project)

    state: dict[str, Any] = {
        "repository_url": configured,
        "repository_owner": owner,
        "repository_name": name,
        "full_name": f"{owner}/{name}" if owner and name else None,
        "configured_branch": configured_branch,
        "checkout_path": str(checkout) if checkout else None,
        "checkout_exists": checkout is not None,
        "head_sha": None,
        "current_branch": None,
        "detached": False,
        "dirty": False,
        "dirty_files": [],
        "pinned_commit_sha": pin.get("commit_sha") if pin else None,
        "pinned_branch": pin.get("branch") if pin else None,
        "pinned_phase_number": pin.get("phase_number") if pin else None,
        "pinned_phase_key": pin.get("phase_key") if pin else None,
        "stale": False,
        "status": "pending",
        "reasons": reasons,
    }

    if not configured:
        state["status"] = "pending"
        if not reasons:
            reasons.append("no GitHub repository is connected to this project")
        return state

    if checkout is None:
        state["status"] = "blocked"
        reasons.append("repository checkout is not available in the workspace")
        return state

    head = _head_sha(checkout)
    branch = _current_branch(checkout)
    remote = _remote_url(checkout)
    state["head_sha"] = head
    state["current_branch"] = branch
    state["detached"] = branch is None
    dirty = _dirty_lines(checkout)
    state["dirty"] = bool(dirty)
    state["dirty_files"] = dirty[:100]

    if head is None:
        state["status"] = "blocked"
        reasons.append("repository checkout is not accessible (no HEAD commit)")
        return state
    if remote:
        try:
            remote_ref = parse_repo_url(remote)
            if configured and remote_ref.full_name.lower() != f"{owner}/{name}".lower():
                reasons.append(
                    f"checkout origin '{remote_ref.full_name}' does not match configured "
                    f"repository '{owner}/{name}'"
                )
        except Exception:  # noqa: BLE001 - local file remotes / invalid URL
            pass
    else:
        reasons.append("repository checkout has no origin remote")

    if pin and pin.get("commit_sha") and head and not _sha_matches(pin["commit_sha"], head):
        state["stale"] = True
        reasons.append(
            f"repository HEAD {head[:12]} does not match the pinned base commit "
            f"{str(pin['commit_sha'])[:12]} of phase {pin.get('phase_number')}"
        )

    if branch and configured_branch and branch != configured_branch:
        # A detached checkout pinned at the phase start is expected; a different
        # attached branch means the project branch context changed.
        state["stale"] = True
        reasons.append(
            f"checkout branch '{branch}' differs from configured branch '{configured_branch}'"
        )

    if reasons and any("does not match" in r or "differs" in r or "invalid" in r for r in reasons):
        state["status"] = "stale" if state["stale"] else "failed"
    elif reasons:
        state["status"] = "failed"
    else:
        state["status"] = "verified"
    return state


# ---------------------------------------------------------------------------
# Git change summary
# ---------------------------------------------------------------------------

def _parse_porcelain(lines: list[str]) -> dict[str, set[str]]:
    added: set[str] = set()
    modified: set[str] = set()
    deleted: set[str] = set()
    untracked: set[str] = set()
    for line in lines:
        if line.startswith("?? "):
            untracked.add(line[3:].strip())
            continue
        code = line[:2]
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        if "A" in code:
            added.add(path)
        elif "D" in code:
            deleted.add(path)
        elif "R" in code:
            modified.add(path)
        elif "M" in code or "T" in code:
            modified.add(path)
        elif "U" in code or "C" in code:
            modified.add(path)
    return {"added": added, "modified": modified, "deleted": deleted, "untracked": untracked}


def git_change_summary(repo: Optional[Path], base_sha: Optional[str] = None) -> dict[str, Any]:
    """Actual added / modified / deleted / untracked files between base and HEAD/working tree."""
    result: dict[str, Any] = {
        "available": False,
        "base_sha": base_sha,
        "head_sha": None,
        "added": [],
        "modified": [],
        "deleted": [],
        "untracked": [],
        "changed": [],
    }
    if repo is None:
        return result
    head = _head_sha(repo)
    result["head_sha"] = head
    result["available"] = head is not None
    parsed = _parse_porcelain(_dirty_lines(repo))
    added = set(parsed["added"])
    modified = set(parsed["modified"])
    deleted = set(parsed["deleted"])
    untracked = set(parsed["untracked"])
    if base_sha:
        proc = _git(repo, "diff", "--name-status", f"{base_sha}..HEAD")
        if proc.returncode == 0:
            for line in (proc.stdout or "").splitlines():
                parts = line.split("\t")
                if len(parts) < 2:
                    continue
                code = parts[0].strip()
                path = parts[-1].strip()
                if path.startswith("b/"):
                    path = path[2:]
                if code.startswith("A"):
                    added.add(path)
                elif code.startswith("D"):
                    deleted.add(path)
                elif code.startswith(("M", "R", "C", "T")):
                    modified.add(path)
    result["added"] = sorted(added)
    result["modified"] = sorted(modified - added)
    result["deleted"] = sorted(deleted - added - set(result["modified"]))
    result["untracked"] = sorted(untracked)
    result["changed"] = sorted(set(added) | set(modified) | set(deleted) | untracked)
    return result


# ---------------------------------------------------------------------------
# Deliverable file resolution and verification
# ---------------------------------------------------------------------------

def resolve_deliverable_file(project: Project, path: str) -> dict[str, Any]:
    """Resolve a workspace-relative deliverable path, checking workspace and repo."""
    raw = (path or "").strip().strip('"').strip("'")
    info: dict[str, Any] = {
        "path": raw, "exists": False, "accessible": False, "non_empty": False,
        "resolved": None, "location": None, "bytes": 0, "reason": "",
    }
    if not raw:
        info["reason"] = "empty path"
        return info
    norm = raw.replace("\\", "/").lstrip("./")
    if norm.startswith("/") or ".." in norm.split("/") or ":" in norm.split("/")[0]:
        info["reason"] = "path is outside the project workspace"
        return info
    ws = Path(project.workspace_path).resolve() if project.workspace_path else None
    roots: list[tuple[str, Path]] = []
    if ws is not None:
        roots.append(("workspace", ws))
        repo = ws / "repo"
        if repo.is_dir():
            roots.append(("repository", repo))
    for label, root in roots:
        candidate = (root / norm).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if candidate.exists():
            info["exists"] = True
            info["accessible"] = True
            info["location"] = label
            info["resolved"] = str(candidate)
            try:
                size = candidate.stat().st_size
                info["bytes"] = size
                if candidate.is_file():
                    if candidate.suffix.lower() in TEXT_SUFFIXES or candidate.name.lower().startswith(".env"):
                        text = candidate.read_text(encoding="utf-8", errors="replace")
                        info["non_empty"] = bool(text.strip())
                    else:
                        info["non_empty"] = size > 0
                if not info["non_empty"]:
                    info["reason"] = "file is empty"
            except OSError as exc:
                info["reason"] = f"cannot read file: {exc}"
            return info
    info["reason"] = "file not found in workspace or repository"
    return info


def verify_phase_deliverables(db: Session, project: Project, phase_number: int) -> dict[str, Any]:
    """Repository-backed deliverable verification for one phase."""
    if phase_number < 1 or phase_number > len(STAGES):
        raise ValueError(f"phase_number must be 1..{len(STAGES)}")
    stage = STAGES[phase_number - 1]
    tasks = stage_tasks(db, project.id, stage.key)
    repo_available = git_checkout(project) is not None
    items: list[dict[str, Any]] = []
    missing: list[str] = []
    empty: list[str] = []
    for task in tasks:
        deliverable = db.query(TaskDeliverable).filter_by(task_id=task.id).first()
        row: dict[str, Any] = {
            "task_key": task.task_key,
            "task_status": task.status,
            "deliverable_id": deliverable.id if deliverable else None,
            "deliverable_kind": deliverable.kind if deliverable else None,
            "summary": (deliverable.summary or "") if deliverable else "",
            "files": [],
            "verified": False,
            "reason": "",
        }
        if deliverable is None:
            row["reason"] = "no deliverable recorded"
            items.append(row)
            continue
        raw_files = list(deliverable.files_changed or [])
        bad_markers = [f for f in raw_files if "MISSING:" in (f or "")]
        declared = [f for f in raw_files if f and "MISSING:" not in (f or "")]
        if deliverable.path and deliverable.path not in declared:
            declared.append(deliverable.path)
        if bad_markers:
            row["reason"] = "deliverable has missing files"
        file_rows = []
        for path in declared:
            resolved = resolve_deliverable_file(project, path)
            file_rows.append(resolved)
            if not resolved["exists"]:
                missing.append(f"{task.task_key}:{path}")
            elif not resolved["non_empty"]:
                empty.append(f"{task.task_key}:{path}")
        row["files"] = file_rows
        if not declared and not bad_markers:
            # Documentation/analysis/configuration tasks can be valid with no
            # code file list only when the deliverable declares a real summary.
            if (deliverable.summary or "").strip():
                row["verified"] = True
                row["reason"] = "no file list; deliverable summary recorded"
            else:
                row["reason"] = "deliverable has no files and no summary"
        elif file_rows and all(f["exists"] and f["non_empty"] for f in file_rows) and not bad_markers:
            row["verified"] = True
            row["reason"] = "all deliverables exist and are non-empty"
        elif not row["reason"]:
            row["reason"] = "one or more deliverables are missing or empty"
        items.append(row)
    status = "verified" if items and all(i["verified"] for i in items) else "failed"
    if not tasks:
        status = "pending"
    return {
        "phase_number": phase_number,
        "phase_key": stage.key,
        "repository_checkout_available": repo_available,
        "status": status,
        "deliverables": items,
        "missing_files": sorted(missing),
        "empty_files": sorted(empty),
    }


def verify_reported_changes(project: Project, reported_files: list[str],
                            agent_key: Optional[str] = None,
                            grants: Optional[list[str]] = None,
                            base_sha: Optional[str] = None) -> dict[str, Any]:
    """Compare agent-reported files against actual Git changes and agent scope."""
    repo = git_checkout(project)
    summary = git_change_summary(repo, base_sha=base_sha)
    reported = []
    for path in reported_files or []:
        p = str(path or "").strip().replace("\\", "/")
        if p and "MISSING:" not in p and p.lower() not in ("none", "n/a", "-"):
            reported.append(p)
    out: dict[str, Any] = {
        "available": summary["available"],
        "status": "blocked",
        "reported": sorted(set(reported)),
        "actual": summary,
        "unreported_changes": [],
        "reported_not_changed": [],
        "out_of_scope": [],
        "reason": "",
    }
    if not summary["available"]:
        out["reason"] = "repository checkout is not available for change verification"
        return out
    actual_changed = set(summary["changed"])
    actual_with_repo_prefix = actual_changed | {f"repo/{p}" for p in actual_changed}
    reported_set = set(reported)
    reported_norm = {p[5:] if p.startswith("repo/") else p for p in reported_set}
    out["unreported_changes"] = sorted(actual_changed - reported_norm)
    out["reported_not_changed"] = sorted(
        p for p in reported_set if p not in actual_with_repo_prefix and p not in actual_changed
    )
    if agent_key:
        from .governance.policy import check_write
        for path in reported:
            normalized = path[5:] if path.startswith("repo/") else path
            decision = check_write(agent_key, normalized, grants or [])
            if not decision.allowed:
                out["out_of_scope"].append({"path": path, "reason": decision.reason})
    problems = []
    if out["reported_not_changed"]:
        problems.append(
            "reported files not changed in Git: " + ", ".join(out["reported_not_changed"][:10])
        )
    if out["out_of_scope"]:
        problems.append(
            "reported files outside agent scope: " + ", ".join(x["path"] for x in out["out_of_scope"][:10])
        )
    if problems:
        out["status"] = "failed"
        out["reason"] = "; ".join(problems)
    else:
        out["status"] = "verified"
    return out


# ---------------------------------------------------------------------------
# Requirement traceability
# ---------------------------------------------------------------------------

def requirement_traceability(db: Session, project: Project) -> dict[str, Any]:
    """Map requirements to coverage tasks/deliverables and repository files."""
    reqs = db.query(Requirement).filter_by(project_id=project.id).order_by(Requirement.req_key).all()
    covs = db.query(RequirementCoverage).filter_by(project_id=project.id).all()
    by_req: dict[str, list[RequirementCoverage]] = {}
    for cov in covs:
        by_req.setdefault(cov.requirement_id, []).append(cov)
    repo_available = git_checkout(project) is not None
    rows = []
    missing_files: list[str] = []
    for req in reqs:
        links = []
        for cov in by_req.get(req.id, []):
            task = db.query(Task).filter_by(id=cov.task_id).first() if cov.task_id else None
            dlv = db.query(TaskDeliverable).filter_by(id=cov.deliverable_id).first() if cov.deliverable_id else None
            files = list(dlv.files_changed or []) if dlv else []
            file_rows = []
            for f in files:
                if "MISSING:" in (f or ""):
                    continue
                resolved = resolve_deliverable_file(project, f)
                file_rows.append(resolved)
                if not resolved["exists"]:
                    missing_files.append(f"{req.req_key}:{f}")
            links.append({
                "id": cov.id,
                "status": cov.status,
                "task_id": cov.task_id,
                "task_key": task.task_key if task else None,
                "deliverable_id": cov.deliverable_id,
                "files": file_rows,
                "evidence": cov.evidence,
            })
        covered = any(l["status"] in ("covered", "verified") for l in links)
        rows.append({
            "requirement_id": req.id,
            "req_key": req.req_key,
            "title": req.title,
            "status": req.status,
            "covered": covered,
            "links": links,
        })
    return {
        "repository_checkout_available": repo_available,
        "total": len(rows),
        "covered": len([r for r in rows if r["covered"]]),
        "requirements": rows,
        "missing_files": sorted(missing_files),
    }


# ---------------------------------------------------------------------------
# Evidence repository integrity
# ---------------------------------------------------------------------------

def validate_evidence_repository(db: Session, project: Project,
                                 payload: Any) -> list[str]:
    """Validate the optional ``repository`` section of completion evidence.

    Claims are checked against the real checkout when one exists.  A claim
    that cannot be verified is rejected instead of being accepted.
    """
    errors: list[str] = []
    if not isinstance(payload, dict):
        return errors
    section = payload.get("repository")
    if section is None:
        return errors
    if not isinstance(section, dict):
        return ["repository evidence must be a JSON object"]
    identity = repository_identity(db, project)
    if not identity.get("repository_url"):
        errors.append("repository evidence claimed but project has no connected repository")
        return errors
    if not identity.get("checkout_exists") or not identity.get("head_sha"):
        errors.append("repository evidence cannot be verified: repository checkout is unavailable")
        return errors
    claimed_sha = str(section.get("commit_sha") or "").strip()
    if not claimed_sha:
        errors.append("repository.commit_sha is required when repository evidence is provided")
    elif not (_sha_matches(claimed_sha, identity.get("head_sha"))
              or _sha_matches(claimed_sha, identity.get("pinned_commit_sha"))):
        errors.append(
            "repository.commit_sha does not match the actual repository state "
            f"(head={str(identity.get('head_sha'))[:12]})"
        )
    claimed_branch = str(section.get("branch") or "").strip()
    if claimed_branch:
        allowed = {
            b for b in (
                identity.get("current_branch"),
                identity.get("configured_branch"),
                identity.get("pinned_branch"),
            ) if b
        }
        if allowed and claimed_branch not in allowed:
            errors.append(
                f"repository.branch '{claimed_branch}' does not match the actual branch "
                f"({', '.join(sorted(allowed))})"
            )
    claimed_repo = str(section.get("repository") or section.get("full_name") or "").strip()
    if claimed_repo and identity.get("full_name"):
        if claimed_repo.lower() != identity["full_name"].lower():
            errors.append(
                f"repository identity '{claimed_repo}' does not match '{identity['full_name']}'"
            )
    files = section.get("files")
    if files is not None:
        if not isinstance(files, list):
            errors.append("repository.files must be a list")
        else:
            for path in files:
                resolved = resolve_deliverable_file(project, str(path))
                if not resolved["exists"]:
                    errors.append(f"repository file not found: {path}")
    return errors


def repository_context(db: Session, project: Project) -> dict[str, Any]:
    """Applicability and real checkout state for evidence validation."""
    identity = repository_identity(db, project)
    return {
        "configured": repository_configured(project),
        # An accessible checkout has a readable HEAD; a corrupt/inaccessible
        # checkout is reported as blocked by the repository gate instead.
        "checkout_exists": git_checkout(project) is not None and bool(identity.get("head_sha")),
        "head_sha": identity.get("head_sha"),
        "pinned_commit_sha": identity.get("pinned_commit_sha"),
        "identity": identity,
    }


def _verification_levels(identity: dict[str, Any],
                         deliverables: Optional[dict[str, Any]],
                         traceability: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Separate verification levels so one level is never treated as another."""
    repo_level = identity.get("status")
    file_level = "unavailable"
    if deliverables is not None:
        file_level = "verified" if deliverables.get("status") == "verified" else "failed"
    content_level = "inspected_non_empty" if identity.get("checkout_exists") else "unavailable"
    acceptance_level = "not_proven_by_repository"
    if traceability is not None and traceability.get("total"):
        acceptance_level = (
            "coverage_linked_only"
            if traceability.get("covered")
            else "not_covered"
        )
    return {
        "repository_evidence": repo_level,
        "repository_evidence_meaning": "repository, branch and commit confirmed against the local checkout",
        "file_existence": file_level,
        "file_existence_meaning": "referenced deliverable files exist and are non-empty",
        "deliverable_content": content_level,
        "deliverable_content_meaning": "file content was readable; semantic review is not proven by this check",
        "requirement_acceptance": acceptance_level,
        "requirement_acceptance_meaning": "requirement coverage links and evidence exist; repository state alone does not prove acceptance",
    }


def repository_verification(db: Session, project: Project,
                            phase_number: Optional[int] = None) -> dict[str, Any]:
    """Full read-only repository verification snapshot for one project/phase."""
    identity = repository_identity(db, project)
    pin = active_phase_pin(db, project)
    base_sha = pin.get("commit_sha") if pin else None
    changes = git_change_summary(git_checkout(project), base_sha=base_sha)
    raw_reported: list[str] = []
    verify_phase = phase_number or (pin or {}).get("phase_number")
    if verify_phase:
        stage = STAGES[verify_phase - 1]
        for task in stage_tasks(db, project.id, stage.key):
            dlv = db.query(TaskDeliverable).filter_by(task_id=task.id).first()
            if dlv:
                raw_reported.extend(f for f in (dlv.files_changed or []) if f and "MISSING:" not in f)
    change_verification = verify_reported_changes(
        project, raw_reported, base_sha=base_sha)
    deliverables = verify_phase_deliverables(db, project, verify_phase) if verify_phase else None
    traceability = requirement_traceability(db, project)
    log.info(
        "repository verification project=%s phase=%s repo=%s status=%s head=%s pinned=%s stale=%s",
        project.id, verify_phase, identity.get("full_name"), identity.get("status"),
        identity.get("head_sha"), identity.get("pinned_commit_sha"), identity.get("stale"),
    )
    return {
        "project_id": project.id,
        "phase_number": verify_phase,
        "repository": identity,
        "pinned_phase": pin,
        "changes": changes,
        "change_verification": change_verification,
        "deliverables": deliverables,
        "requirement_traceability": traceability,
        "verification_levels": _verification_levels(identity, deliverables, traceability),
    }


# ---------------------------------------------------------------------------
# Persistent repository verification audit (reuses app.audit.service)
# ---------------------------------------------------------------------------

_AUDIT_ACTIONS = {
    "verified": "repository.verification_succeeded",
    "blocked": "repository.verification_blocked",
    "stale": "repository.verification_stale",
    "failed": "repository.verification_failed",
    "pending": "repository.verification_pending",
}


def _safe_repo_url(url: Optional[str]) -> Optional[str]:
    """Never write credentials or tokens into audit records."""
    if not url:
        return None
    value = str(url).strip()
    if "@" in value:
        scheme, _, rest = value.partition("://")
        if rest:
            value = f"{scheme}://***@{rest.split('@', 1)[1]}" if scheme else f"***@{rest.split('@', 1)[1]}"
    if "token" in value.lower() and "github.com" not in value.lower():
        value = "[redacted]"
    return value


def record_repository_audit(db: Session, project: Project, *, identity: dict[str, Any],
                            phase_number: Optional[int] = None,
                            actor_type: str = "system", actor_id: Optional[str] = None,
                            task_id: Optional[str] = None,
                            execution_id: Optional[str] = None,
                            snapshot: Optional[dict[str, Any]] = None,
                            events: Optional[list[str]] = None,
                            extra: Optional[dict[str, Any]] = None,
                            dedupe: bool = True) -> Optional[Any]:
    """Append one persistent audit row for a repository verification outcome.

    Uses the existing hash-chained ``app.audit.service.audit``. ``dedupe``
    suppresses identical repeated records from read-only polling: a row is
    written only when the verification state signature changes.
    """
    from .audit.service import audit
    from .models import AuditLog

    status = str(identity.get("status") or "failed")
    action = _AUDIT_ACTIONS.get(status, "repository.verification_failed")
    reasons = list(identity.get("reasons") or [])[:10]
    found_events = list(events or [])
    if identity.get("stale"):
        found_events.append("repository.context_stale")
    if any("configured branch" in r for r in reasons):
        found_events.append("repository.branch_mismatch")
    if any("pinned base commit" in r for r in reasons):
        found_events.append("repository.commit_mismatch")
    deliverables = (snapshot or {}).get("deliverables")
    traceability = (snapshot or {}).get("requirement_traceability")
    if isinstance(deliverables, dict) and deliverables.get("status") not in (None, "verified", "pending"):
        found_events.append("repository.deliverable_verification_failed")
    if isinstance(traceability, dict) and traceability.get("missing_files"):
        found_events.append("repository.requirement_traceability_failed")
    after: dict[str, Any] = {
        "project_id": project.id,
        "phase_number": phase_number,
        "task_id": task_id,
        "execution_id": execution_id,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "repository": _safe_repo_url(identity.get("repository_url")),
        "repository_full_name": identity.get("full_name"),
        "branch": identity.get("current_branch") or identity.get("configured_branch"),
        "commit_sha": identity.get("head_sha"),
        "pinned_commit_sha": identity.get("pinned_commit_sha"),
        "verification_status": status,
        "stale": bool(identity.get("stale")),
        "failure_reason": "; ".join(reasons) if reasons else None,
        "events": sorted(set(found_events)),
    }
    if isinstance(deliverables, dict):
        after["deliverables_status"] = deliverables.get("status")
    if isinstance(traceability, dict):
        after["missing_files"] = list(traceability.get("missing_files") or [])[:20]
    if extra:
        after.update(extra)
    signature = json.dumps({
        k: after.get(k) for k in (
            "phase_number", "branch", "commit_sha", "pinned_commit_sha",
            "verification_status", "stale", "failure_reason",
            "deliverables_status", "operation",
        )
    } | {"phase_number": after.get("phase_number")}, sort_keys=True, default=str)
    after["signature"] = signature
    if dedupe:
        previous = (
            db.query(AuditLog)
            .filter(AuditLog.action.like("repository.verification_%"),
                    AuditLog.entity_type == "project",
                    AuditLog.entity_id == project.id)
            .order_by(AuditLog.seq.desc())
            .first()
        )
        if previous is not None and (previous.after or {}).get("signature") == signature:
            return None
    return audit(db, action, actor_type=actor_type, actor_id=actor_id,
                 entity_type="project", entity_id=project.id,
                 after=after, commit=True)
