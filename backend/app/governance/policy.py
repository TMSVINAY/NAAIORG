"""Runtime permission policy for organisation agents.

Pure functions only: no database, no I/O. The callers pass the agent key, the
path or command, and any task grants. Every decision is default-deny.

This module is the single source of truth for what an agent may write and which
shell commands it may run. Agent prompts and generated permission files are
derived from the same catalogue, so prompt text can never be more permissive
than the runtime check.
"""

from __future__ import annotations

import fnmatch
import posixpath
import re
from dataclasses import dataclass

# Paths no agent may ever write, with or without a grant. Checked before any
# scope or grant rule.
HARD_DENY_PATTERNS: tuple[str, ...] = (
    ".env",
    ".env.*",
    "**/.env",
    "**/.env.*",
    ".git/config",
    "**/.git/config",
    ".git/**",
    "**/.git/**",
    "*.pem",
    "**/*.pem",
    "*.key",
    "**/*.key",
    "opencode.jsonc",
    "**/opencode.jsonc",
    ".opencode/**",
    "**/.opencode/**",
    "AGENTS.md",
    "**/AGENTS.md",
    "backend/app/org/catalog.py",
    "**/backend/app/org/catalog.py",
    "backend/app/governance/**",
    "**/backend/app/governance/**",
)

# Files every agent may append to inside the project workspace.
SHARED_WRITE_PATHS: tuple[str, ...] = (
    "shared/status.md",
    "shared/decisions.md",
)

# Read-only paths that stay readable even though writes are denied.
READ_ALLOW_PATHS: tuple[str, ...] = (".env.example", "**/.env.example")

DENY_ACTIONS = (
    "external_directory",
    "webfetch",
    "websearch",
    "subagent",
    "question",
)

WRITE_ACTIONS = ("edit", "write", "patch", "multiedit", "create")
SHELL_ACTIONS = ("shell", "bash", "command")

SHELL_CONTROL_CHARS = ("`", "$(", "${")  # Removed > and < - safe redirections now allowed


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: str
    rule: str = "default-deny"

    def as_dict(self) -> dict:
        return {"allowed": self.allowed, "reason": self.reason, "rule": self.rule}


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate a scope glob to a regex.

    ``**`` matches across separators, ``*`` stays inside one path segment.
    A pattern with no ``/`` matches the basename at any depth (gitignore-like).
    """
    pattern = pattern.replace("\\", "/").strip().lstrip("./")
    anywhere = "/" not in pattern
    out: list[str] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern[i:i + 2] == "**":
                i += 2
                if pattern[i:i + 1] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(ch))
        i += 1
    body = "".join(out)
    prefix = "(?:.*/)?" if anywhere else ""
    return re.compile("^" + prefix + body + "$", re.IGNORECASE)


_SCOPE_CACHE: dict[str, re.Pattern[str]] = {}


def _matches(path: str, pattern: str) -> bool:
    rx = _SCOPE_CACHE.get(pattern)
    if rx is None:
        rx = _glob_regex(pattern)
        _SCOPE_CACHE[pattern] = rx
    return bool(rx.match(path))


def normalize_path(path: str, workspace: str | None = None) -> str | None:
    """Return a workspace-relative POSIX path, or None when unsafe."""
    raw = (path or "").strip().strip('"').strip("'")
    if not raw:
        return None
    raw = raw.replace("\\", "/")
    if raw.startswith("file://"):
        raw = raw[len("file://"):]
    if workspace:
        ws = workspace.replace("\\", "/").rstrip("/")
        if raw.lower().startswith(ws.lower()):
            raw = raw[len(ws):]
    # Windows drive paths and UNC paths are outside the workspace.
    if re.match(r"^[a-zA-Z]:", raw) or raw.startswith("//"):
        return None
    if raw.startswith("/"):
        return None
    rel = posixpath.normpath(raw)
    if rel in ("", ".") or rel.startswith("..") or "/../" in f"/{rel}/":
        return None
    return rel


def _resolve(agent_key: str):
    from ..org import catalog

    # A retired key resolves for history and display only. It never receives a
    # runtime permission: that would let a removed role act again.
    if not agent_key or agent_key in catalog.RETIRED_AGENT_KEYS:
        return None
    return catalog.AGENT_BY_KEY.get(agent_key)


def is_hard_denied(path: str) -> bool:
    return any(_matches(path, pattern) for pattern in HARD_DENY_PATTERNS)


def check_read(agent_key: str, path: str, workspace: str | None = None) -> PermissionDecision:
    spec = _resolve(agent_key)
    if spec is None:
        return PermissionDecision(False, f"unknown or retired agent '{agent_key}'")
    rel = normalize_path(path, workspace)
    if rel is None:
        return PermissionDecision(False, "path is outside the project workspace")
    if any(_matches(rel, pattern) for pattern in READ_ALLOW_PATHS):
        return PermissionDecision(True, "explicit read allowance", "read-allow")
    if is_hard_denied(rel):
        return PermissionDecision(False, "path is protected by organisation policy", "hard-deny")
    return PermissionDecision(True, "reads inside the workspace are allowed", "read")


def check_write(agent_key: str, path: str, grants: list[str] | tuple[str, ...] = (),
                workspace: str | None = None) -> PermissionDecision:
    spec = _resolve(agent_key)
    if spec is None:
        return PermissionDecision(False, f"unknown or retired agent '{agent_key}'")
    rel = normalize_path(path, workspace)
    if rel is None:
        return PermissionDecision(False, "path is outside the project workspace", "path-sandbox")
    if is_hard_denied(rel):
        return PermissionDecision(False, "path is protected by organisation policy", "hard-deny")
    if any(_matches(rel, pattern) for pattern in SHARED_WRITE_PATHS):
        return PermissionDecision(True, "shared context file", "shared")
    for pattern in spec.write_scope:
        if _matches(rel, pattern):
            return PermissionDecision(True, f"in write scope '{pattern}'", "scope")
    for pattern in grants or ():
        if pattern in ("**", "*"):
            # Unrestricted grants are never valid.
            continue
        if _matches(rel, pattern):
            return PermissionDecision(True, f"task grant '{pattern}'", "grant")
    return PermissionDecision(
        False,
        f"'{rel}' is outside your write scope; write only to {', '.join(spec.write_scope) or 'no folder'} "
        "or report BLOCKED",
        "out-of-scope",
    )


def split_shell(command: str) -> list[str] | None:
    """Split a compound command into simple commands.

    Returns None when the command cannot be checked safely.
    """
    text = (command or "").strip()
    if not text:
        return None
    if any(ch in text for ch in SHELL_CONTROL_CHARS):
        return None
    # A bare & is backgrounding and must stay unparsable.
    if re.search(r"(?<![0-9<>])&(?![>&])", text):
        return None
    # Safe redirections (>, >>, <, 2>, 2>&1, &) are stripped before the
    # command-name check; reject only targets outside the working tree.
    def _redirect_target(target: str) -> str:
        raw = target.strip().strip(chr(34) + chr(39))
        if not raw or raw in ("&1", "&2", "&0"):
            return ""
        norm = raw.replace(chr(92), "/")
        if re.match(r"^[A-Za-z]:/", norm) or norm.startswith(("/", "~")):
            return None  # type: ignore[return-value]
        if ".." in norm.split("/"):
            return None  # type: ignore[return-value]
        return raw
    cleaned = text
    for pattern in (
        r"2>&1", r"1>&2", r"2>&2", r"&1", r"&2",
        r">>\s*\S+", r">\s*\S+", r"<\s*\S+",
    ):
        for match in list(re.finditer(pattern, cleaned)):
            token = match.group(0)
            if ">" in token or "<" in token:
                target = re.sub(r"^[0-9]*>?>?", "", token).strip() if ">" in token else re.sub(r"^<", "", token).strip()
                if _redirect_target(target) is None:
                    return None
            cleaned = cleaned[:match.start()] + " " + cleaned[match.end():]
    if any(ch in cleaned for ch in SHELL_CONTROL_CHARS):
        return None
    parts = re.split(r"\|\||&&|;|\||\r?\n", cleaned)
    out = [p.strip() for p in parts if p and p.strip()]
    return out or None


def _segment_allowed(segment: str, allowlist: list[str]) -> bool:
    lowered = segment.lower()
    for pattern in allowlist:
        pat = pattern.lower()
        if pat.endswith(" *"):
            prefix = pat[:-2]
            if lowered == prefix or lowered.startswith(prefix + " "):
                return True
        elif fnmatch.fnmatchcase(lowered, pat):
            return True
    return False


def check_shell(agent_key: str, command: str) -> PermissionDecision:
    spec = _resolve(agent_key)
    if spec is None:
        return PermissionDecision(False, f"unknown or retired agent '{agent_key}'")
    from ..org.catalog import SHELL_ALLOWLISTS, SHELL_DENYLIST

    profile = spec.shell_profile
    allowlist = list(SHELL_ALLOWLISTS.get(profile, []))
    if not allowlist:
        return PermissionDecision(False, "this agent has no shell access", "profile-none")
    segments = split_shell(command)
    if segments is None:
        return PermissionDecision(False, "command cannot be checked safely", "unparsable")
    lowered = command.lower()
    for pattern in SHELL_DENYLIST:
        pat = pattern.lower()
        if pat.endswith(" *"):
            prefix = pat[:-2]
            if lowered.startswith(prefix + " ") or f" {prefix} " in lowered:
                return PermissionDecision(False, f"command blocked by rule '{pattern}'", "denylist")
        elif fnmatch.fnmatchcase(lowered, pat):
            return PermissionDecision(False, f"command blocked by rule '{pattern}'", "denylist")
    for segment in segments:
        if not _segment_allowed(segment, allowlist):
            return PermissionDecision(
                False,
                f"'{segment[:120]}' is not in the {profile} shell allowlist",
                "shell-allowlist",
            )
    return PermissionDecision(True, "all command segments are allowed", "shell-allowlist")


def check_action(agent_key: str, action: str, resource: str,
                 grants: list[str] | tuple[str, ...] = (),
                 workspace: str | None = None) -> PermissionDecision:
    """Decide one permission request. Unknown actions are denied."""
    name = (action or "").strip().lower()
    if name in DENY_ACTIONS:
        return PermissionDecision(False, f"action '{name}' is denied for every agent", "action-deny")
    if name in WRITE_ACTIONS:
        return check_write(agent_key, resource, grants, workspace)
    if name in SHELL_ACTIONS:
        return check_shell(agent_key, resource)
    if name in ("read", "glob", "grep", "list"):
        return check_read(agent_key, resource, workspace)
    return PermissionDecision(False, f"unknown action '{name or 'empty'}'", "default-deny")


def scopes_overlap(first: list[str], second: list[str]) -> bool:
    """True when two scope lists can write the same file.

    Conservative: a literal prefix of one scope inside the other counts as an
    overlap, so two agents sharing a folder never run at the same time.
    """
    for a in first or ():
        a_norm = a.replace("\\", "/").strip().lstrip("./").rstrip("*").rstrip("/")
        for b in second or ():
            b_norm = b.replace("\\", "/").strip().lstrip("./").rstrip("*").rstrip("/")
            if not a_norm or not b_norm:
                return True
            if a_norm == b_norm:
                return True
            if a_norm.startswith(b_norm + "/") or b_norm.startswith(a_norm + "/"):
                return True
            if _matches(a_norm + "/x", b) or _matches(b_norm + "/x", a):
                return True
    return False
