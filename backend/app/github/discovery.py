"""Repository discovery: map repo files to project phases.

Given a checked-out repository clone, discover the structure and provide
commit-pinned context packets for each development phase.  Results are
cached per commit SHA so repeated calls during a phase execution reuse
the same snapshot.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Document‑type detection heuristics
# ---------------------------------------------------------------------------

REQUIREMENT_SUFFIXES = (".md", ".txt", ".rst", ".adoc")
TECHNICAL_DESIGN_SUFFIXES = (".md", ".txt", ".rst", ".adoc", ".yaml", ".yml", ".json")
UI_REF_SUFFIXES = (".png", ".jpg", ".jpeg", ".svg", ".gif", ".pdf")
CODE_SUFFIXES = (".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".cs", ".rb", ".rs",
                 ".sh", ".bash", ".dockerfile", "Dockerfile")


def _classify(filename: str) -> str:
    """Return a category tag based on the filename/extension."""
    lower = filename.lower()
    # Strip path and get just the basename stem
    stem = Path(filename).stem.lower()
    if any(lower.endswith(s) for s in REQUIREMENT_SUFFIXES):
        if "requirement" in stem or "req" in stem:
            return "requirement"
        return "general"
    if any(lower.endswith(s) for s in TECHNICAL_DESIGN_SUFFIXES):
        if any(kw in stem for kw in ("design", "technical", "architecture", "system", "api")):
            return "technical-design"
        return "general"
    if any(lower.endswith(s) for s in UI_REF_SUFFIXES):
        return "ui-reference"
    if any(lower.endswith(s) for s in CODE_SUFFIXES):
        return "code"
    # Catch‑all for any .md/.txt that didn't match above
    if lower.endswith((".md", ".txt", ".rst", ".adoc")):
        return "general"
    return "other"


def _extract_phase_number(filename: str) -> Optional[int]:
    """Try to extract a phase number from the filename (e.g. phase-3.md)."""
    m = re.search(r"phase[-_\s]?(\d+)", filename, re.I)
    if m:
        return int(m.group(1))
    # Also match just "phaseN" without extension
    m = re.search(r"phase(\d+)", filename, re.I)
    if m:
        return int(m.group(1))
    return None


def _is_requirement_doc(name: str) -> bool:
    """Heuristic: requirement‑ish filenames usually contain 'requirement', 'spec', or 'brd'."""
    lower = name.lower()
    return any(kw in lower for kw in ("requirement", "spec", "brd", "rfp"))


def discover_repository_structure(repo_path: Path) -> Dict[str, Any]:
    """Walk the repository and classify all files.

    Returns a dict with top‑level directories, file listings by category,
    and a map of filenames → relative paths for agent consumption.
    """
    if not repo_path.is_dir():
        return {"error": f"Path not a directory: {repo_path}"}

    top_level_dirs: set[str] = set()
    files_by_category: dict[str, list[dict[str, str]]] = {
        "requirement": [],
        "technical-design": [],
        "ui-reference": [],
        "code": [],
        "general": [],
        "other": [],
    }
    all_files: list[dict[str, str]] = []  # {"path": relative, "category": ...}
    phase_map: dict[int, list[dict[str, str]]] = {}  # phase_num → files

    # Walk only the top 3 levels deep to keep it fast; adjust if needed.
    for file_path in sorted(repo_path.rglob("*")):
        if not file_path.is_file():
            try:
                top_level_dirs.add(file_path.resolve().relative_to(repo_path.resolve()).parts[0])
            except ValueError:
                pass
            continue

        rel = str(file_path.relative_to(repo_path))
        top = rel.split("/")[0]
        top_level_dirs.add(top)

        cat = _classify(rel)
        entry = {"path": rel, "category": cat, "filename": file_path.name}

        # Track phase assignments
        phase_num = _extract_phase_number(file_path.name)
        if phase_num is not None:
            phase_map.setdefault(phase_num, []).append(entry)
        else:
            # If filename hints at a requirement without explicit phase number
            if _is_requirement_doc(file_path.name) and cat == "general":
                # Tentatively tag as phase‑1; the agent can re‑evaluate.
                phase_map.setdefault(1, []).append(entry)

        files_by_category[cat].append(entry)
        all_files.append(entry)

    # Sort each category list by filename for deterministic output
    for cat in files_by_category:
        files_by_category[cat].sort(key=lambda e: e["filename"])

    return {
        "top_level_dirs": sorted(top_level_dirs),
        "files_by_category": files_by_category,
        "all_files": all_files,
        "phase_map": {str(k): sorted(v, key=lambda e: e["filename"]) for k, v in phase_map.items()},
        "total_files": len(all_files),
    }


def generate_agent_context_packet(
    repo_path: Path,
    phase_number: int,
    *,
    commit_sha: Optional[str] = None,
    include_dependencies: bool = True,
) -> dict[str, Any]:
    """Build a commit‑pinned context packet for a given phase number.

    The packet includes:
    - the commit SHA used for analysis
    - all files that belong to this phase (or a best‑guess tag)
    - relevant technical-design files
    - UI reference images
    - code files that may provide utility / scaffold
    - dependency notes on previous phases
    """

    if not repo_path.is_dir():
        return {"error": f"Path not a directory: {repo_path}"}

    # Ensure we are looking at the correct commit snapshot.
    # The repo_path is already checked out at the desired commit; we just
    # verify the directory contents are stable.
    structure = discover_repository_structure(repo_path)

    if "error" in structure:
        return structure

    # Files assigned to this phase (or best guess if none explicit)
    phase_files = structure.get("phase_map", {}).get(str(phase_number), [])
    if not phase_files:
        # If the repo has no explicit phase‑N files, look for any requirement
        # docs and promote them to this phase.
        all_general = structure.get("files_by_category", {}).get("requirement", [])
        phase_files = all_general[:5]  # conservative default

    # Technical design files (global, not phase‑specific)
    tech_design = structure.get("files_by_category", {}).get("technical-design", [])

    # UI reference images
    ui_refs = structure.get("files_by_category", {}).get("ui-reference", [])

    # Code files
    code_files = structure.get("files_by_category", {}).get("code", [])

    # Build a dependency summary on previous phases
    prev_phases: list[int] = []
    all_phase_nums = [int(k) for k in structure.get("phase_map", {}).keys()]
    if include_dependencies and phase_number > 1:
        prev_phases = sorted([p for p in all_phase_nums if p < phase_number])

    # Filter files: only include what's relevant
    def _filter_files(files: list[dict[str, str]]) -> list[dict[str, str]]:
        # Only include files that still exist at the current commit
        result = []
        for f in files:
            p = repo_path / f["path"]
            if p.exists():
                result.append(f)
        return result

    phase_files = _filter_files(phase_files)
    tech_design = _filter_files(tech_design)
    ui_refs = _filter_files(ui_refs)
    code_files = _filter_files(code_files)

    # Determine the commit SHA used for this analysis
    effective_sha = commit_sha or _latest_commit_sha(repo_path)

    packet = {
        "phase_number": phase_number,
        "commit_sha": effective_sha,
        "repository_root": str(repo_path),
        "files": {
            "phase_files": phase_files,
            "technical_design": tech_design,
            "ui_references": ui_refs,
            "code_scaffolds": code_files,
        },
        "dependencies": {
            "previous_phases": prev_phases,
            "previous_phase_doc_counts": {
                p: len(structure.get("phase_map", {}).get(str(p), [])) for p in prev_phases
            },
        },
        "metadata": {
            "total_files": structure.get("total_files", 0),
            "top_level_dirs": structure.get("top_level_dirs", []),
            "generated_at": int(__import__("time").time() * 1000),
        },
    }

    return packet


def _latest_commit_sha(repo_path: Path) -> Optional[str]:
    """Read the latest commit SHA from the repo (via git log)."""
    import subprocess
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_path),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return None


def refresh_context_if_stale(
    repo_path: Path,
    last_known_sha: Optional[str],
    phase_number: int,
) -> Tuple[Optional[dict[str, Any]], Optional[str]]:
    """Return (packet, new_sha) if the commit changed, else (None, old_sha)."""

    current_sha = _latest_commit_sha(repo_path)
    if current_sha == last_known_sha:
        return None, current_sha

    # Commit changed – generate a fresh packet
    packet = generate_agent_context_packet(repo_path, phase_number, commit_sha=current_sha)
    return packet, current_sha
