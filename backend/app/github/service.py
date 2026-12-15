"""GitHub integration service.

All GitHub operations run on the backend. Tokens are read from environment or the
encrypted secrets store and are never returned to clients or written to logs.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

import httpx

from ..config import get_settings

log = logging.getLogger("orchestrator.github")

GITHUB_API = "https://api.github.com"


class GitHubError(RuntimeError):
    pass


@dataclass
class RepoRef:
    owner: str
    name: str
    url: str

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"


def parse_repo_url(url: str) -> RepoRef:
    raw = (url or "").strip()
    if not raw:
        raise GitHubError("GitHub repository URL is required.")
    # allow owner/repo shorthand? No, require URL.
    m = re.match(r"^https?://github\.com/([^/\s]+)/([^/\s#?]+?)(?:\.git)?/?$", raw, re.I)
    if not m:
        raise GitHubError("Enter a valid GitHub repository URL like https://github.com/owner/repo.")
    owner, name = m.group(1), m.group(2)
    if not owner or not name:
        raise GitHubError("Could not parse repository owner/name from URL.")
    clean = f"https://github.com/{owner}/{name}"
    return RepoRef(owner=owner, name=name, url=clean)


def _token_from_secrets() -> Optional[str]:
    # Lazy import to avoid circular deps at module import time.
    try:
        from ..db import db_session
        from ..governance.secrets import get_secret
        with db_session() as db:
            for name in ("github_token", "github_pat", "GITHUB_TOKEN"):
                val = get_secret(db, name)
                if val:
                    return str(val).strip()
    except Exception:
        return None
    return None


def get_github_token() -> Optional[str]:
    for key in ("GITHUB_TOKEN", "GITHUB_PAT", "GH_TOKEN", "ORCH_GITHUB_TOKEN"):
        val = os.environ.get(key)
        if val and val.strip():
            return val.strip()
    return _token_from_secrets()


def resolve_git_token(db=None, project=None, credential_id: Optional[str] = None) -> Optional[str]:
    """Resolve a Git token from a stored credential for a project/default.

    Stored credentials are preferred over the global environment token when a
    project-specific or default credential exists. Returns None when no usable
    credential is found, allowing callers to fall back to get_github_token().
    """
    close = False
    if db is None:
        from ..db import db_session

        ctx = db_session()
        db = ctx.__enter__()
        close = True
    try:
        from ..governance.secrets import _decrypt
        from ..models import GitCredential

        query = db.query(GitCredential).filter(GitCredential.revoked_at.is_(None))
        row = None
        if credential_id:
            row = query.filter(GitCredential.id == credential_id).first()
        elif project is not None:
            candidates = [r for r in query.all() if project.id in (r.project_ids or [])]
            if candidates:
                row = candidates[0]
            else:
                row = query.filter(GitCredential.is_default.is_(True)).first()
        else:
            row = query.filter(GitCredential.is_default.is_(True)).first()
        if row is None or not row.token_ciphertext:
            return None
        try:
            value = _decrypt(row.token_ciphertext)
        except Exception:
            return None
        return str(value).strip() or None
    finally:
        if close:
            try:
                ctx.__exit__(None, None, None)
            except Exception:
                pass


def _headers(token: Optional[str]) -> dict[str, str]:
    h = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "opencode-automate",
    }
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def _request(method: str, path: str, token: Optional[str], **kwargs) -> httpx.Response:
    url = path if path.startswith("https://") else f"{GITHUB_API}{path}"
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            return client.request(method, url, headers=_headers(token), **kwargs)
    except httpx.RequestError as e:
        raise GitHubError(f"GitHub request failed: {e.__class__.__name__}.") from e


def _raise_for_github(resp: httpx.Response, owner: str, name: str) -> None:
    if resp.status_code == 200:
        return
    if resp.status_code == 401:
        raise GitHubError("GitHub authentication failed. Check the configured token.")
    if resp.status_code == 403:
        remaining = resp.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            raise GitHubError("GitHub API rate limit exceeded. Try again later or configure a token.")
        raise GitHubError("GitHub access denied. The token may lack repository access.")
    if resp.status_code == 404:
        # Could be private repo without access
        raise GitHubError("Repository not found or access is not granted for this token.")
    raise GitHubError(f"GitHub API error ({resp.status_code}).")


def list_repository_branches(repo_url: str, limit: int = 300,
                            token: Optional[str] = None) -> list[str]:
    """Return the repository's branch names (as ordered by GitHub, typically most recent)."""
    ref = parse_repo_url(repo_url)
    if token is None:
        token = get_github_token()
    branches: list[str] = []
    page = 1
    while len(branches) < limit:
        resp = _request("GET", f"/repos/{ref.owner}/{ref.name}/branches?per_page=100&page={page}", token)
        if resp.status_code != 200:
            if page == 1:
                _raise_for_github(resp, ref.owner, ref.name)
            break
        batch = resp.json()
        if not isinstance(batch, list) or not batch:
            break
        for item in batch:
            name = item.get("name")
            if name and name not in branches:
                branches.append(name)
        if len(batch) < 100:
            break
        page += 1
    return branches[:limit]


def verify_repository(repo_url: str, branch: Optional[str] = None,
                     token: Optional[str] = None) -> dict[str, Any]:
    ref = parse_repo_url(repo_url)
    if token is None:
        token = get_github_token()
    resp = _request("GET", f"/repos/{ref.owner}/{ref.name}", token)
    _raise_for_github(resp, ref.owner, ref.name)
    data = resp.json()
    default_branch = data.get("default_branch") or "main"

    # Remote branches and the branch the user selected (defaults to the repo default).
    branches = list_repository_branches(repo_url, token=token)
    selected_branch = (branch or "").strip() or default_branch
    if branches and selected_branch not in branches:
        raise GitHubError(
            f"Branch '{selected_branch}' was not found in {ref.full_name}. "
            f"Available branches: {', '.join(branches[:10])}."
        )
    if not branches:
        branches = [selected_branch]

    # branch details for the selected branch
    branch_sha = None
    b = _request("GET", f"/repos/{ref.owner}/{ref.name}/branches/{quote(selected_branch, safe='')}", token)
    if b.status_code == 200:
        branch_sha = ((b.json().get("commit") or {}).get("sha"))

    # top-level contents / structure summary on the selected branch
    tree_items: list[dict[str, Any]] = []
    truncated = False
    if branch_sha:
        t = _request("GET", f"/repos/{ref.owner}/{ref.name}/git/trees/{branch_sha}?recursive=1", token)
        if t.status_code == 200:
            tbody = t.json()
            tree_items = tbody.get("tree") or []
            truncated = bool(tbody.get("truncated"))
    if not tree_items:
        c = _request("GET", f"/repos/{ref.owner}/{ref.name}/contents?ref={quote(selected_branch, safe='')}", token)
        if c.status_code == 200 and isinstance(c.json(), list):
            tree_items = [{"path": i.get("path"), "type": i.get("type")} for i in c.json()]

    paths = [str(i.get("path")) for i in tree_items if i.get("path")]
    top_level = sorted({p.split('/')[0] for p in paths if p})[:50]
    signals = _detect_project_signals(paths)

    permissions = data.get("permissions") or {}
    can_push = bool(permissions.get("push") or permissions.get("admin") or permissions.get("maintain"))

    return {
        "provider": "github",
        "repository_url": ref.url,
        "repository_owner": ref.owner,
        "repository_name": ref.name,
        "full_name": ref.full_name,
        "default_branch": default_branch,
        "branch": selected_branch,
        "selected_branch": selected_branch,
        "branch_sha": branch_sha,
        "branches": branches,
        "visibility": "private" if data.get("private") else "public",
        "private": bool(data.get("private")),
        "description": data.get("description") or "",
        "html_url": data.get("html_url") or ref.url,
        "clone_url": data.get("clone_url") or f"{ref.url}.git",
        "ssh_url": data.get("ssh_url"),
        "last_updated": data.get("updated_at") or data.get("pushed_at"),
        "permissions": {
            "admin": bool(permissions.get("admin")),
            "push": bool(permissions.get("push")),
            "pull": bool(permissions.get("pull")),
            "maintain": bool(permissions.get("maintain")),
        },
        "can_push": can_push,
        "top_level": top_level,
        "file_count": len(paths),
        "tree_truncated": truncated,
        "detected_signals": signals,
        "access_status": "verified",
        "auth_mode": "token" if token else "public",
    }


def _detect_project_signals(paths: list[str]) -> dict[str, Any]:
    lower = {p.lower() for p in paths}
    names = {Path(p).name.lower() for p in paths}
    langs = []
    if any(p.endswith('.py') for p in lower): langs.append('python')
    if any(p.endswith(('.js', '.jsx', '.ts', '.tsx')) for p in lower): langs.append('javascript/typescript')
    if any(p.endswith('.java') for p in lower): langs.append('java')
    if any(p.endswith('.cs') for p in lower): langs.append('csharp')
    if any(p.endswith('.go') for p in lower): langs.append('go')
    frameworks = []
    if 'package.json' in names: frameworks.append('node')
    if 'requirements.txt' in names or 'pyproject.toml' in names: frameworks.append('python')
    if 'pom.xml' in names or 'build.gradle' in names: frameworks.append('java')
    if 'manage.py' in names: frameworks.append('django')
    if 'next.config.js' in names or 'next.config.mjs' in names: frameworks.append('nextjs')
    if 'vite.config.js' in names or 'vite.config.ts' in names: frameworks.append('vite')
    if 'dockerfile' in names or 'docker-compose.yml' in names: frameworks.append('docker')
    has_tests = any('test' in p or 'spec' in p for p in lower)
    return {"languages": langs, "frameworks": frameworks, "has_tests": has_tests}


def _safe_git_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    return env


def _run_git(args: list[str], cwd: Optional[Path] = None, token: Optional[str] = None) -> subprocess.CompletedProcess:
    env = _safe_git_env()
    askpass_path = None
    cmd = ["git", *args]
    try:
        if token:
            # Use askpass to avoid embedding token in argv.
            fd, askpass_path = tempfile.mkstemp(prefix="gitask", suffix=".cmd" if os.name == 'nt' else ".sh")
            os.close(fd)
            if os.name == 'nt':
                script = "@echo off\r\nif \"%1%\"==\"Username for 'https://github.com': \" echo x-access-token\r\nif \"%1%\"==\"Password for 'https://x-access-token@github.com': \" echo " + token + "\r\necho " + token + "\r\n"
            else:
                script = "#!/bin/sh\ncase \"$1\" in *Username*) echo x-access-token ;; *) echo " + token + " ;; esac\n"
            Path(askpass_path).write_text(script, encoding="utf-8")
            try:
                os.chmod(askpass_path, 0o700)
            except Exception:
                pass
            env["GIT_ASKPASS"] = askpass_path
            env["GIT_USERNAME"] = "x-access-token"
            env["GIT_PASSWORD"] = token
        proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env,
                              capture_output=True, text=True, timeout=120)
        return proc
    finally:
        if askpass_path:
            try:
                os.unlink(askpass_path)
            except Exception:
                pass


def _redact(text: str, token: Optional[str]) -> str:
    if not text:
        return text
    out = text
    if token:
        out = out.replace(token, "***")
    out = re.sub(r"https://[^@\s]+@github\.com", "https://***@github.com", out)
    return out


def clone_repository(repo_url: str, dest: Path, branch: Optional[str] = None,
                     token: Optional[str] = None) -> dict[str, Any]:
    ref = parse_repo_url(repo_url)
    if token is None:
        token = get_github_token()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and any(dest.iterdir()):
        # If it's already a git repo with same remote, treat as ok.
        if (dest / ".git").exists():
            return {"status": "already_present", "path": str(dest)}
        raise GitHubError(f"Destination {dest.name} already exists and is not empty.")

    def _clone(args: list[str]) -> subprocess.CompletedProcess:
        return _run_git(args, token=token)

    args = ["clone", "--depth", "1"]
    if branch:
        args += ["--branch", branch]
    args += [ref.url + ".git", str(dest)]
    proc = _clone(args)
    if proc.returncode != 0:
        msg = _redact(((proc.stderr or "") + "\n" + (proc.stdout or "")).strip(), token)
        lower = msg.lower()
        # Empty repos / missing remote branch: initialize a local repo so the
        # workspace is still usable and the AI org can create the first commit.
        if ("remote branch" in lower and "not found" in lower) or "empty repository" in lower or "does not contain any commits" in lower or "remote empty" in lower:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True, exist_ok=True)
            init = _run_git(["init"], cwd=dest, token=token)
            if init.returncode != 0:
                raise GitHubError(f"Repository clone failed: {msg[:500]}")
            _run_git(["remote", "add", "origin", ref.url + ".git"], cwd=dest, token=token)
            if branch:
                _run_git(["checkout", "-B", branch], cwd=dest, token=token)
            return {"status": "initialized_empty_repo", "path": str(dest), "branch": branch, "warning": "Remote repository has no commits yet; initialized an empty local checkout."}
        # Fallback: try without branch
        if branch:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            proc2 = _clone(["clone", ref.url + ".git", str(dest)])
            if proc2.returncode == 0:
                return {"status": "cloned", "path": str(dest)}
            msg2 = _redact(((proc2.stderr or "") + "\n" + (proc2.stdout or "")).strip(), token)
            lower2 = msg2.lower()
            if "empty repository" in lower2 or "does not contain any commits" in lower2:
                if dest.exists():
                    shutil.rmtree(dest, ignore_errors=True)
                dest.mkdir(parents=True, exist_ok=True)
                _run_git(["init"], cwd=dest, token=token)
                _run_git(["remote", "add", "origin", ref.url + ".git"], cwd=dest, token=token)
                if branch:
                    _run_git(["checkout", "-B", branch], cwd=dest, token=token)
                return {"status": "initialized_empty_repo", "path": str(dest), "branch": branch, "warning": "Remote repository has no commits yet; initialized an empty local checkout."}
            raise GitHubError(f"Repository clone failed: {msg2[:500]}")
        raise GitHubError(f"Repository clone failed: {msg[:500]}")
    return {"status": "cloned", "path": str(dest)}


def ensure_repo_checkout(project_workspace: Path, repo_url: str,
                        default_branch: Optional[str] = None,
                        token: Optional[str] = None,
                        commit_sha: Optional[str] = None,
                        lock_timeout_s: float = 60.0) -> Path:
    """Clone or safely refresh workspace/repo and pin it to one commit.

    Safety contract (never destroys user work):
      * an ``.git`` directory that is not a valid repo is an error, not a
        silent re-clone;
      * the existing remote ``origin`` URL must match ``repo_url``;
      * a dirty working tree (uncommitted changes) stops the sync with a
        conflict error before any fetch/checkout — no reset, no stash, no
        forced checkout;
      * a per-checkout lock file serialises concurrent syncs;
      * when ``commit_sha`` is given the checkout is detached at that exact
        commit and HEAD is verified; otherwise the configured branch is
        checked out and fast-forwarded to ``origin/<branch>``.
    Returns the repo path.
    """
    ref = parse_repo_url(repo_url)
    if token is None:
        token = get_github_token()
    repo_dir = project_workspace / "repo"
    lock_path = project_workspace / ".repo-sync.lock"
    # Serialise concurrent syncs for this workspace (file lock, best effort).
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    import time as _time

    deadline = _time.time() + lock_timeout_s
    lock_fd = None
    while lock_fd is None:
        try:
            lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _time.time() > deadline:
                raise GitHubError(
                    "Another repository synchronization for this project is "
                    "already running; try again once it finishes.")
            _time.sleep(0.25)
    try:
        return _ensure_repo_checkout_locked(
            repo_dir, ref, default_branch, token=token, commit_sha=commit_sha)
    finally:
        try:
            os.close(lock_fd)
        except OSError:
            pass
        try:
            lock_path.unlink()
        except OSError:
            pass


def _ensure_repo_checkout_locked(repo_dir: Path, ref: RepoRef,
                                 default_branch: Optional[str],
                                 token: Optional[str],
                                 commit_sha: Optional[str]) -> Path:
    if repo_dir.exists() and (repo_dir / ".git").exists():
        # Existing checkout: validate it before touching anything.
        remote = _run_git(["remote", "get-url", "origin"], cwd=repo_dir, token=token)
        if remote.returncode != 0:
            raise GitHubError("Existing repository checkout has no 'origin' remote; "
                              "refusing to modify it.")
        existing = (remote.stdout or "").strip()
        try:
            existing_ref = parse_repo_url(existing)
        except GitHubError:
            existing_ref = None
        if existing_ref is None or existing_ref.full_name != ref.full_name:
            raise GitHubError(
                f"Existing checkout remote '{_redact(existing, token)}' does not "
                f"match the configured repository '{ref.full_name}'; refusing to modify it.")
        status = working_tree_status(repo_dir, token=token)
        if not status["clean"]:
            raise GitHubError(
                "Repository has uncommitted local changes; synchronization stopped "
                "to avoid overwriting them. Commit or discard those changes yourself, "
                "then sync again.")
        fetch = _run_git(["fetch", "origin", "--prune"], cwd=repo_dir, token=token)
        if fetch.returncode != 0:
            raise GitHubError("Git fetch failed: " + _redact(
                (fetch.stderr or fetch.stdout or "").strip(), token)[:500])
        if commit_sha:
            target = commit_sha
            verify = _run_git(["cat-file", "-e", f"{target}^{{commit}}"],
                              cwd=repo_dir, token=token)
            if verify.returncode != 0:
                raise GitHubError(f"Pinned commit {commit_sha[:12]} is not present "
                                  "in the local clone after fetch.")
            chk = _run_git(["checkout", "--detach", target], cwd=repo_dir, token=token)
            if chk.returncode != 0:
                raise GitHubError("Git checkout of the pinned commit failed: " + _redact(
                    (chk.stderr or chk.stdout or "").strip(), token)[:500])
        elif default_branch:
            chk = _run_git(["checkout", default_branch], cwd=repo_dir, token=token)
            if chk.returncode != 0:
                chk = _run_git(["checkout", "-B", default_branch, f"origin/{default_branch}"],
                               cwd=repo_dir, token=token)
            if chk.returncode != 0:
                raise GitHubError("Git checkout of the configured branch failed: " + _redact(
                    (chk.stderr or chk.stdout or "").strip(), token)[:500])
            ff = _run_git(["merge", "--ff-only", f"origin/{default_branch}"],
                          cwd=repo_dir, token=token)
            if ff.returncode != 0:
                raise GitHubError("Repository branch has diverged from origin; fast-forward "
                                  "only, refusing to overwrite local history: " + _redact(
                                      (ff.stderr or ff.stdout or "").strip(), token)[:500])
        head_sha = _latest_head_sha(repo_dir, token=token)
        if commit_sha and head_sha and head_sha != commit_sha:
            raise GitHubError("Checkout did not land on the pinned commit "
                              f"(HEAD={head_sha[:12]}, expected {commit_sha[:12]}).")
        return repo_dir
    # No usable checkout yet: clone at the requested branch / pinned commit.
    clone_repository(ref.url, repo_dir, branch=default_branch, token=token)
    if commit_sha:
        chk = _run_git(["checkout", "--detach", commit_sha], cwd=repo_dir, token=token)
        if chk.returncode != 0:
            raise GitHubError("Git checkout of the pinned commit failed: " + _redact(
                (chk.stderr or chk.stdout or "").strip(), token)[:500])
    return repo_dir


def _latest_head_sha(repo_dir: Path, token: Optional[str] = None) -> Optional[str]:
    proc = _run_git(["rev-parse", "HEAD"], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        return None
    val = (proc.stdout or "").strip()
    return val or None


def create_branch(repo_dir: Path, branch_name: str, base: Optional[str] = None,
                  token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    if base:
        _run_git(["fetch", "origin", base], cwd=repo_dir, token=token)
        chk = _run_git(["checkout", base], cwd=repo_dir, token=token)
        if chk.returncode != 0:
            _run_git(["checkout", "-B", base, f"origin/{base}"], cwd=repo_dir, token=token)
    proc = _run_git(["checkout", "-B", branch_name], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        raise GitHubError(_redact(proc.stderr or proc.stdout or "branch creation failed", token)[:500])
    return {"status": "created", "branch": branch_name}


def commit_all(repo_dir: Path, message: str, token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    _run_git(["add", "-A"], cwd=repo_dir, token=token)
    proc = _run_git(["commit", "-m", message], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        out = (proc.stdout or "") + (proc.stderr or "")
        if "nothing to commit" in out.lower():
            return {"status": "no_changes"}
        raise GitHubError(_redact(out.strip() or "commit failed", token)[:500])
    sha = _run_git(["rev-parse", "HEAD"], cwd=repo_dir, token=token)
    return {"status": "committed", "sha": (sha.stdout or "").strip()}


def push_branch(repo_dir: Path, branch_name: str, token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    proc = _run_git(["push", "-u", "origin", branch_name], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        raise GitHubError(_redact(proc.stderr or proc.stdout or "push failed", token)[:500])
    return {"status": "pushed", "branch": branch_name}


def create_pull_request(repo_url: str, title: str, head: str, base: str, body: str = "") -> dict[str, Any]:
    ref = parse_repo_url(repo_url)
    token = get_github_token()
    if not token:
        raise GitHubError("A GitHub token is required to create pull requests.")
    resp = _request("POST", f"/repos/{ref.owner}/{ref.name}/pulls", token,
                    json={"title": title, "head": head, "base": base, "body": body})
    if resp.status_code in (401, 403, 404):
        _raise_for_github(resp, ref.owner, ref.name)
    if resp.status_code >= 400:
        detail = ""
        try:
            detail = resp.json().get("message") or ""
        except Exception:
            detail = resp.text[:200]
        raise GitHubError(f"Pull request creation failed: {detail[:300]}")
    data = resp.json()
    return {"number": data.get("number"), "url": data.get("html_url"), "state": data.get("state")}


def get_repo_activity(repo_url: str, limit: int = 10,
                      token: Optional[str] = None) -> dict[str, Any]:
    ref = parse_repo_url(repo_url)
    if token is None:
        token = get_github_token()
    commits = []
    prs = []
    c = _request("GET", f"/repos/{ref.owner}/{ref.name}/commits?per_page={limit}", token)
    if c.status_code == 200 and isinstance(c.json(), list):
        for item in c.json()[:limit]:
            commits.append({
                "sha": (item.get("sha") or "")[:12],
                "message": ((item.get("commit") or {}).get("message") or "").splitlines()[0][:140],
                "author": ((item.get("commit") or {}).get("author") or {}).get("name"),
                "date": ((item.get("commit") or {}).get("author") or {}).get("date"),
                "url": item.get("html_url"),
            })
    p = _request("GET", f"/repos/{ref.owner}/{ref.name}/pulls?state=all&per_page={limit}", token)
    if p.status_code == 200 and isinstance(p.json(), list):
        for item in p.json()[:limit]:
            prs.append({
                "number": item.get("number"),
                "title": item.get("title"),
                "state": item.get("state"),
                "merged": bool(item.get("merged_at")),
                "url": item.get("html_url"),
                "head": ((item.get("head") or {}).get("ref")),
                "base": ((item.get("base") or {}).get("ref")),
                "created_at": item.get("created_at"),
            })
    return {"commits": commits, "pull_requests": prs}


def list_branches(repo_dir: Path, token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    local_proc = _run_git(["branch", "--format=%(refname:short)"], cwd=repo_dir, token=token)
    local = [b.strip() for b in (local_proc.stdout or "").splitlines() if b.strip()]
    remote_proc = _run_git(["branch", "-r", "--format=%(refname:short)"], cwd=repo_dir, token=token)
    remote = [b.strip() for b in (remote_proc.stdout or "").splitlines() if b.strip() and "->" not in b]
    cur = current_branch(repo_dir, token=token)
    default = None
    # try origin/HEAD
    head_proc = _run_git(["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=repo_dir, token=token)
    if head_proc.returncode == 0:
        default = (head_proc.stdout or "").strip().split("/")[-1] or None
    # status
    st = working_tree_status(repo_dir, token=token)
    commit = latest_commit(repo_dir, token=token)
    return {
        "current_branch": cur,
        "default_branch": default,
        "local_branches": local,
        "remote_branches": remote,
        "status": st,
        "latest_commit": commit,
    }


def current_branch(repo_dir: Path, token: Optional[str] = None) -> Optional[str]:
    if token is None:
        token = get_github_token()
    proc = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        return None
    val = (proc.stdout or "").strip()
    return val if val and val != "HEAD" else None


def working_tree_status(repo_dir: Path, token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    proc = _run_git(["status", "--porcelain"], cwd=repo_dir, token=token)
    lines = [l for l in (proc.stdout or "").splitlines() if l.strip()]
    return {
        "clean": len(lines) == 0,
        "uncommitted_count": len(lines),
        "changes": lines[:50],
    }


def latest_commit(repo_dir: Path, token: Optional[str] = None) -> Optional[dict[str, Any]]:
    if token is None:
        token = get_github_token()
    proc = _run_git(["log", "-1", "--format=%H%x1f%an%x1f%aI%x1f%s"], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        return None
    parts = (proc.stdout or "").strip().split("\x1f")
    if len(parts) < 4:
        return None
    return {"sha": parts[0][:12], "author": parts[1], "timestamp": parts[2], "message": parts[3]}


def fetch_branches(repo_dir: Path, token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    proc = _run_git(["fetch", "--all", "--prune"], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        raise GitHubError(_redact(proc.stderr or proc.stdout or "fetch failed", token)[:500])
    return list_branches(repo_dir, token=token)


def switch_branch(repo_dir: Path, branch: str, create: bool = False,
                  token: Optional[str] = None) -> dict[str, Any]:
    if token is None:
        token = get_github_token()
    status = working_tree_status(repo_dir, token=token)
    if not status["clean"]:
        raise GitHubError("Uncommitted changes present. Commit or stash before switching branches.")
    if create:
        proc = _run_git(["checkout", "-b", branch], cwd=repo_dir, token=token)
    else:
        # try local then remote
        proc = _run_git(["checkout", branch], cwd=repo_dir, token=token)
        if proc.returncode != 0:
            proc = _run_git(["checkout", "-b", branch, f"origin/{branch}"], cwd=repo_dir, token=token)
    if proc.returncode != 0:
        raise GitHubError(_redact(proc.stderr or proc.stdout or "branch switch failed", token)[:500])
    return {"status": "switched", "branch": current_branch(repo_dir) or branch}
