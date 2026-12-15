"""Docker Compose deployment inspection and control.

Every project developed by the organisation must ship an independently
deployable Docker Compose package plus a project access guide (``login.txt``).
This module is the single source of truth for that standard:

* inspect a project workspace for Docker artefacts and Compose services;
* expose real Compose actions (start/stop/restart/rebuild/logs/health);
* read only allow-listed, non-secret deployment files;
* report the mandatory deployment checklist used by the completion gate.

Safety rules enforced here:
* ``docker compose down`` is never executed and volumes are never removed.
* ``.env`` and secret-looking files can never be read through the API.
* Production credentials are never hardcoded by this module.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from ..activity import emit
from ..audit.service import audit
from ..models import Project, Setting, now_ms

COMPOSE_NAMES = (
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
)
DEPLOYMENT_ACTIONS = {"start", "stop", "restart", "rebuild", "logs", "health"}
ACTION_TIMEOUT_S = {
    "start": 900,
    "stop": 180,
    "restart": 300,
    "rebuild": 1800,
    "logs": 60,
    "health": 60,
}
MAX_OUTPUT_CHARS = 20_000
MAX_READ_BYTES = 512 * 1024
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    ".next", ".cache", "coverage", ".pytest_cache",
}
SECRET_SUFFIXES = (".key", ".pem", ".p12", ".pfx", ".crt")
SECRET_NAMES = {"id_rsa", "id_ed25519", ".npmrc", ".pypirc", "credentials.json"}
VIEWABLE_SUFFIXES = {".md", ".yml", ".yaml", ".conf", ".sh", ".txt", ".json", ".example", ".env"}


# ---------------------------------------------------------------------------
# Workspace helpers
# ---------------------------------------------------------------------------

def workspace_root(project: Project) -> Optional[Path]:
    if not project.workspace_path:
        return None
    root = Path(project.workspace_path)
    try:
        root = root.resolve()
    except OSError:
        return None
    return root if root.exists() and root.is_dir() else None


def find_compose_file(root: Path) -> Optional[Path]:
    for name in COMPOSE_NAMES:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def docker_available() -> bool:
    return shutil.which("docker") is not None


def compose_available() -> bool:
    """True when the Docker Compose plugin is usable."""
    if not docker_available():
        return False
    try:
        result = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _run(cmd: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    started = now_ms()
    try:
        result = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            timeout=timeout, check=False, shell=False,
        )
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        return {
            "ok": result.returncode == 0,
            "exit_code": result.returncode,
            "command": " ".join(cmd),
            "output": output[-MAX_OUTPUT_CHARS:],
            "duration_ms": now_ms() - started,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False, "exit_code": -1, "command": " ".join(cmd),
            "output": f"Command timed out after {timeout}s.",
            "duration_ms": now_ms() - started,
        }
    except OSError as exc:
        return {
            "ok": False, "exit_code": -1, "command": " ".join(cmd),
            "output": f"Could not execute command: {exc}",
            "duration_ms": now_ms() - started,
        }


def _compose(root: Path, compose_file: Path, *args: str) -> list[str]:
    return ["docker", "compose", "-f", str(compose_file), *args]


# ---------------------------------------------------------------------------
# File discovery / reading
# ---------------------------------------------------------------------------

def _is_secret_file(path: Path) -> bool:
    name = path.name.lower()
    if name == ".env.example":
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    if name in SECRET_NAMES:
        return True
    return any(name.endswith(suffix) for suffix in SECRET_SUFFIXES)


def _viewable(rel: Path) -> bool:
    name = rel.name
    if name in {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml",
                "login.txt", "README.md", ".env.example"}:
        return True
    if name.startswith("Dockerfile") or name.startswith("docker-compose"):
        return True
    parts = {p.lower() for p in rel.parts}
    if {"deployment", "docs"} & parts and rel.suffix.lower() in VIEWABLE_SUFFIXES:
        return True
    return False


def list_deployment_files(root: Path) -> list[dict[str, Any]]:
    """List deployment-relevant files without ever exposing secrets."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if len(rel.parts) > 5:
            continue
        if not _viewable(rel) or _is_secret_file(path):
            continue
        key = rel.as_posix()
        if key in seen:
            continue
        seen.add(key)
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        out.append({
            "path": key,
            "name": path.name,
            "size": size,
            "kind": _file_kind(rel),
            "required": key in REQUIRED_FILES,
        })
    out.sort(key=lambda item: (not item["required"], item["path"]))
    return out


REQUIRED_FILES = {"docker-compose.yml", ".env.example", "login.txt"}


def _file_kind(rel: Path) -> str:
    name = rel.name
    if name.startswith("Dockerfile"):
        return "dockerfile"
    if name.startswith("docker-compose") or name in ("compose.yml", "compose.yaml"):
        return "compose"
    if name == ".env.example":
        return "env"
    if name == "login.txt":
        return "access"
    if name == "README.md":
        return "readme"
    if name.endswith((".sh", ".ps1")):
        return "script"
    if rel.parts and rel.parts[0] == "deployment":
        return "deployment"
    if rel.parts and rel.parts[0] == "docs":
        return "documentation"
    return "other"


def read_deployment_file(project: Project, rel_path: str) -> dict[str, Any]:
    root = workspace_root(project)
    if root is None:
        raise FileNotFoundError("project workspace not found")
    rel = Path(rel_path.replace("\\", "/"))
    if rel.is_absolute() or ".." in rel.parts:
        raise PermissionError("path must be relative to the project workspace")
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise PermissionError("path outside project workspace")
    if _is_secret_file(target) or not _viewable(rel):
        raise PermissionError("file is not an allow-listed deployment document")
    if not target.is_file():
        raise FileNotFoundError(rel_path)
    if target.stat().st_size > MAX_READ_BYTES:
        raise ValueError("deployment file is too large to preview")
    return {
        "path": rel.as_posix(),
        "content": target.read_text(encoding="utf-8", errors="replace"),
        "size": target.stat().st_size,
    }


# ---------------------------------------------------------------------------
# Compose parsing
# ---------------------------------------------------------------------------

def _compose_config(root: Path, compose_file: Path) -> dict[str, Any]:
    if not compose_available():
        return {"ok": False, "error": "Docker Compose is not available", "services": {}}
    result = _run(_compose(root, compose_file, "config", "--format", "json"), root, 60)
    if not result["ok"]:
        # `config` may fail when mandatory env vars are unset; surface the error
        # without executing anything.
        return {"ok": False, "error": result["output"][-4000:], "services": {}}
    try:
        data = json.loads(result["output"])
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid compose config: {exc}", "services": {}}
    services: dict[str, Any] = {}
    for name, spec in (data.get("services") or {}).items():
        spec = spec or {}
        ports = []
        for port in spec.get("ports") or []:
            if isinstance(port, dict):
                published = port.get("published")
                target = port.get("target")
                if published:
                    ports.append({"published": str(published), "target": str(target or "")})
        services[name] = {
            "name": name,
            "image": spec.get("image"),
            "build": bool(spec.get("build")),
            "ports": ports,
            "healthcheck": bool(spec.get("healthcheck")),
            "depends_on": list((spec.get("depends_on") or {}).keys())
            if isinstance(spec.get("depends_on"), dict)
            else list(spec.get("depends_on") or []),
            "environment_keys": sorted((spec.get("environment") or {}).keys())
            if isinstance(spec.get("environment"), dict)
            else [],
            "volumes": len(spec.get("volumes") or []),
        }
    return {"ok": True, "services": services, "raw": data}


def _compose_ps(root: Path, compose_file: Path) -> dict[str, Any]:
    if not compose_available():
        return {"ok": False, "error": "Docker Compose is not available", "containers": []}
    result = _run(_compose(root, compose_file, "ps", "--format", "json"), root, 60)
    if not result["ok"]:
        return {"ok": False, "error": result["output"][-4000:], "containers": []}
    containers: list[dict[str, Any]] = []
    raw = result["output"].strip()
    if raw:
        # Compose emits either one JSON object per line or a JSON array.
        try:
            parsed = json.loads(raw)
            rows = parsed if isinstance(parsed, list) else [parsed]
        except json.JSONDecodeError:
            rows = []
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            containers.append({
                "name": row.get("Name") or row.get("name"),
                "service": row.get("Service") or row.get("service"),
                "state": row.get("State") or row.get("state"),
                "status": row.get("Status") or row.get("status"),
                "health": row.get("Health") or row.get("health"),
                "ports": row.get("Publishers") or row.get("ports") or [],
            })
    return {"ok": True, "containers": containers}


def _env_status(root: Path, compose_file: Path, config: dict[str, Any]) -> dict[str, Any]:
    example = root / ".env.example"
    real_env = root / ".env"
    documented: set[str] = set()
    if example.is_file():
        for line in example.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            documented.add(line.split("=", 1)[0].strip())
    referenced: set[str] = set()
    try:
        text = compose_file.read_text(encoding="utf-8", errors="ignore")
        referenced |= set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)", text))
    except OSError:
        pass
    for service in (config.get("services") or {}).values():
        referenced |= set(service.get("environment_keys") or [])
    missing = sorted(name for name in referenced if name not in documented)
    return {
        "example_exists": example.is_file(),
        "env_exists": real_env.is_file(),  # boolean only; contents are never read
        "documented": sorted(documented),
        "referenced": sorted(referenced),
        "missing": missing,
    }


def _ports_and_urls(config: dict[str, Any]) -> dict[str, Any]:
    ports: list[dict[str, Any]] = []
    urls: dict[str, str] = {}
    for name, service in (config.get("services") or {}).items():
        for port in service.get("ports") or []:
            published = port.get("published")
            target = port.get("target")
            if not published:
                continue
            ports.append({"service": name, "published": published, "target": target})
            scheme = "https" if str(published) == "443" else "http"
            url = f"{scheme}://localhost:{published}"
            if name in ("frontend", "web", "nginx", "ui"):
                urls.setdefault("frontend", url)
            elif name in ("backend", "api", "server"):
                urls.setdefault("backend", url)
                urls.setdefault("api_docs", f"{url}/api/v1/openapi.json")
                urls.setdefault("admin", url)
            else:
                urls.setdefault(name, url)
    # The backend is commonly internal-only and reached through the frontend
    # reverse proxy; still surface usable access URLs.
    if "frontend" in urls:
        base = urls["frontend"].rstrip("/")
        urls.setdefault("backend", f"{base}/api/v1")
        urls.setdefault("api_docs", f"{base}/api/v1/openapi.json")
        urls.setdefault("admin", base)
    return {"ports": ports, "urls": urls}


# ---------------------------------------------------------------------------
# Deployment state
# ---------------------------------------------------------------------------

def _state_key(project_id: str) -> str:
    return f"deployment:{project_id}"


def load_state(db: Session, project_id: str) -> dict[str, Any]:
    row = db.get(Setting, _state_key(project_id))
    return dict(row.value or {}) if row is not None else {}


def _save_state(db: Session, project_id: str, value: dict[str, Any]) -> None:
    key = _state_key(project_id)
    row = db.get(Setting, key)
    if row is None:
        row = Setting(key=key, value=value, updated_at=now_ms(), updated_by="deployment")
        db.add(row)
    else:
        row.value = value
        row.updated_at = now_ms()
        row.updated_by = "deployment"


def _workspace_version(root: Path, compose_file: Optional[Path]) -> str:
    if compose_file is not None and compose_file.is_file():
        digest = hashlib.sha256(compose_file.read_bytes()).hexdigest()
        return f"compose-{digest[:12]}"
    return "unversioned"


# ---------------------------------------------------------------------------
# Readiness checklist
# ---------------------------------------------------------------------------

def _has_dockerfile(root: Path) -> bool:
    return any(
        p.is_file() and p.name.startswith("Dockerfile")
        for p in root.rglob("Dockerfile*")
        if not any(part in SKIP_DIRS for part in p.relative_to(root).parts)
    )


def _has_docs(root: Path) -> bool:
    if (root / "README.md").is_file():
        return True
    deployment = root / "deployment"
    if deployment.is_dir() and any(deployment.rglob("*.md")):
        return True
    docs = root / "docs"
    return docs.is_dir() and any(docs.rglob("*.md"))


def _verified(state: dict[str, Any]) -> bool:
    return bool(state.get("ok")) and str(state.get("action")) in {"start", "rebuild", "health"}


def _verification_doc(root: Path) -> Optional[str]:
    """Accept a documented deployment verification as evidence."""
    candidates = [
        root / "deployment" / "verification.md",
        root / "deployment" / "docker-validation.md",
        root / "docs" / "deployment-verification.md",
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if re.search(r"\b(pass|passed|verified|ok)\b", text, re.IGNORECASE):
            return path.relative_to(root).as_posix()
    return None


def readiness(project: Project, db: Optional[Session] = None) -> list[dict[str, Any]]:
    """Mandatory deployment checklist (also used by the completion gate)."""
    root = workspace_root(project)
    state = load_state(db, project.id) if db is not None else {}
    checks: list[dict[str, Any]] = []

    def add(key: str, label: str, ok: bool, detail: str = "") -> None:
        checks.append({"key": key, "label": label, "ok": ok, "detail": detail})

    add("workspace", "Project workspace exists", root is not None)
    add("compose", "docker-compose.yml present", bool(root and find_compose_file(root)))
    add("dockerfiles", "Dockerfile(s) present", bool(root and _has_dockerfile(root)))
    add("env_example", ".env.example present", bool(root and (root / ".env.example").is_file()))
    add("login_txt", "login.txt access guide present", bool(root and (root / "login.txt").is_file()))
    add("docs", "Deployment documentation present", bool(root and _has_docs(root)))
    add("secrets", ".env excluded from version control",
        bool(root and _env_is_ignored(root)),
        "Add .env to .gitignore")
    verification_doc = _verification_doc(root) if root else None
    add("verified", "Deployment verified (start/health/rebuild recorded)",
        _verified(state) or bool(verification_doc),
        verification_doc or "Run the Compose start/health action from the Deployment tab")
    return checks


def _env_is_ignored(root: Path) -> bool:
    gitignore = root / ".gitignore"
    if not gitignore.is_file():
        return False
    try:
        lines = {line.strip() for line in gitignore.read_text(encoding="utf-8", errors="ignore").splitlines()}
    except OSError:
        return False
    return any(line in {".env", ".env*", "*.env"} for line in lines)


def deployment_blockers(project: Project, db: Optional[Session] = None) -> list[str]:
    return [check["label"] for check in readiness(project, db) if not check["ok"]]


# ---------------------------------------------------------------------------
# Inspection
# ---------------------------------------------------------------------------

def inspect(project: Project, db: Optional[Session]) -> dict[str, Any]:
    root = workspace_root(project)
    state = load_state(db, project.id) if db is not None else {}
    if root is None:
        return {
            "workspace_path": project.workspace_path,
            "workspace_exists": False,
            "docker_available": docker_available(),
            "compose_available": compose_available(),
            "compose_file": None,
            "files": [],
            "services": [],
            "ports": [],
            "urls": {},
            "env": {"example_exists": False, "env_exists": False, "documented": [],
                    "referenced": [], "missing": []},
            "containers": [],
            "checklist": readiness(project, db),
            "blockers": deployment_blockers(project, db),
            "last_deployment": state,
            "version": _workspace_version(root, None) if root else "unversioned",
        }
    compose_file = find_compose_file(root)
    config = _compose_config(root, compose_file) if compose_file else {"ok": False, "services": {}}
    ps = _compose_ps(root, compose_file) if compose_file else {"ok": False, "containers": []}
    env = _env_status(root, compose_file, config) if compose_file else {
        "example_exists": (root / ".env.example").is_file(),
        "env_exists": (root / ".env").is_file(),
        "documented": [], "referenced": [], "missing": [],
    }
    port_info = _ports_and_urls(config)
    return {
        "workspace_path": str(root),
        "workspace_exists": True,
        "docker_available": docker_available(),
        "compose_available": compose_available(),
        "compose_file": compose_file.name if compose_file else None,
        "compose_valid": bool(config.get("ok")),
        "compose_error": config.get("error"),
        "files": list_deployment_files(root),
        "services": list((config.get("services") or {}).values()),
        "ports": port_info["ports"],
        "urls": port_info["urls"],
        "env": env,
        "containers": ps.get("containers", []),
        "container_status_ok": bool(ps.get("ok")),
        "checklist": readiness(project, db),
        "blockers": deployment_blockers(project, db),
        "last_deployment": state,
        "version": _workspace_version(root, compose_file),
    }


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

def run_action(
    project: Project,
    action: str,
    db: Session,
    *,
    actor_id: str | None = None,
    tail: int = 200,
) -> dict[str, Any]:
    if action not in DEPLOYMENT_ACTIONS:
        raise ValueError(f"unsupported deployment action: {action}")
    root = workspace_root(project)
    if root is None:
        raise FileNotFoundError("project workspace not found")
    compose_file = find_compose_file(root)
    if compose_file is None:
        raise FileNotFoundError("docker-compose.yml not found in the project workspace")
    if not compose_available():
        raise RuntimeError("Docker Compose is not available on this host")

    if action == "start":
        cmd = _compose(root, compose_file, "up", "-d")
    elif action == "stop":
        # `stop` keeps containers and named volumes; `down -v` is never used.
        cmd = _compose(root, compose_file, "stop")
    elif action == "restart":
        cmd = _compose(root, compose_file, "restart")
    elif action == "rebuild":
        cmd = _compose(root, compose_file, "up", "-d", "--build")
    elif action == "logs":
        cmd = _compose(root, compose_file, "logs", "--no-color", "--tail", str(max(10, min(tail, 500))))
    else:  # health
        cmd = _compose(root, compose_file, "ps", "--format", "json")

    result = _run(cmd, root, ACTION_TIMEOUT_S[action])
    state = load_state(db, project.id)
    if action in {"start", "rebuild", "health"}:
        state.update({
            "action": action,
            "ok": result["ok"],
            "at": now_ms(),
            "version": _workspace_version(root, compose_file),
            "exit_code": result["exit_code"],
            "output_tail": result["output"][-2000:],
        })
        _save_state(db, project.id, state)
    summary = f"Docker Compose {action} {'succeeded' if result['ok'] else 'failed'} for {project.name}"
    emit(db, f"deployment.{action}", summary, project_id=project.id, commit=False)
    audit(
        db, f"deployment.{action}", actor_type="agent" if actor_id else "system",
        actor_id=actor_id, entity_type="project", entity_id=project.id,
        after={"ok": result["ok"], "exit_code": result["exit_code"]}, commit=False,
    )
    db.commit()
    return {
        "action": action,
        "ok": result["ok"],
        "exit_code": result["exit_code"],
        "command": result["command"],
        "output": result["output"],
        "duration_ms": result["duration_ms"],
        "state": state,
    }
