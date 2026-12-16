"""Central configuration for the orchestrator.

Everything is environment-overridable; defaults are chosen so that a plain
`python -m uvicorn app.main:app` works on both Windows and Linux.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
AGENTS_DIR = REPO_ROOT / ".opencode" / "agents"


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return default if value is None or value == "" else value


def _split_paths(raw: str) -> list[Path]:
    return [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]


def _path_env(name: str, default: str) -> Path:
    """A path setting. A relative value is resolved against the repo root."""
    path = Path(_env(name, default)).expanduser()
    return path if path.is_absolute() else REPO_ROOT / path


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# Free-tier model fallbacks used when a provider returns 429 / quota errors.
# Override with MODEL_FALLBACKS=a,b,c. The orchestrator advances through this
# chain per task instead of hammering a rate-limited model.
DEFAULT_MODEL_FALLBACKS = (
    "opencode/hy4-flash-free",
    "opencode/iceman-free",
    "opencode/flint-v1.1-free",
    "opencode/nemotron-3.5-lightning-free",
    "opencode/deepseek-v4.1-flash-free",
    "opencode/big-pickle",
)


@dataclass(frozen=True)
class Settings:
    # --- OpenCode service ---
    oc_service_url: str = _env("OC_SERVICE_URL", "http://127.0.0.1:28894")
    oc_service_config: Path = field(
        default_factory=lambda: Path(
            _env(
                "OC_SERVICE_CONFIG",
                str(Path.home() / ".config" / "opencode" / "service.json"),
            )
        ).expanduser()
    )
    oc_service_user: str = _env("OC_SERVICE_USER", "opencode")

    # --- Orchestrator ---
    host: str = _env("ORCH_HOST", "127.0.0.1")
    port: int = int(_env("ORCH_PORT", "8000"))
    db_path: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_DB_PATH", "data/orchestrator.db")
    )
    workspace_root: Path = field(
        default_factory=lambda: REPO_ROOT / _env("WORKSPACE_ROOT", "workspace")
    )
    # Checkpoint manifests and blobs live outside the project workspace.
    checkpoint_dir: Path = field(
        default_factory=lambda: _path_env("ORCH_CHECKPOINT_DIR", "data/checkpoints")
    )
    log_level: str = _env("LOG_LEVEL", "INFO")

    # --- Behaviour ---
    max_task_retries: int = int(_env("MAX_TASK_RETRIES", "2"))
    max_concurrent_executions: int = int(_env("MAX_CONCURRENT_EXECUTIONS", "5"))
    permission_ask_timeout_s: int = int(_env("PERMISSION_ASK_TIMEOUT_S", "300"))
    # Extra roots the CEO may point at when supplying a requirement document.
    requirement_read_roots: tuple[Path, ...] = field(
        default_factory=lambda: tuple(_split_paths(_env("REQUIREMENT_READ_ROOTS", "")))
    )
    dashboard_token: str | None = field(
        default_factory=lambda: os.environ.get("DASHBOARD_TOKEN") or None
    )

    # --- Sprint 1: retry policy + model fallback ---
    retry_base_delay_s: int = int(_env("RETRY_BASE_DELAY_S", "5"))
    retry_max_delay_s: int = int(_env("RETRY_MAX_DELAY_S", "300"))
    rate_limit_delay_s: int = int(_env("RATE_LIMIT_DELAY_S", "60"))
    rate_limit_max_delay_s: int = int(_env("RATE_LIMIT_MAX_DELAY_S", "1800"))
    max_rate_limit_retries: int = int(_env("MAX_RATE_LIMIT_RETRIES", "6"))
    model_fallbacks: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            _env_list("MODEL_FALLBACKS", list(DEFAULT_MODEL_FALLBACKS))
        )
    )

    # --- Phase 0: identity, security, governance ---
    ceo_email: str = _env("ORCH_CEO_EMAIL", "ceo@local")
    ceo_password: str | None = field(
        default_factory=lambda: os.environ.get("ORCH_CEO_PASSWORD") or None
    )
    session_ttl_s: int = int(_env("ORCH_SESSION_TTL_S", str(12 * 60 * 60)))
    cookie_name: str = _env("ORCH_COOKIE_NAME", "orch_session")
    cookie_secure: bool = _env_bool("ORCH_COOKIE_SECURE", False)
    cookie_samesite: str = _env("ORCH_COOKIE_SAMESITE", "lax")
    secret_key_path: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_SECRET_KEY_PATH", "data/secrets.key")
    )
    backup_dir: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_BACKUP_DIR", "data/backups")
    )
    backup_interval_s: int = int(_env("ORCH_BACKUP_INTERVAL_S", "0"))
    backup_retention_count: int = int(_env("ORCH_BACKUP_RETENTION_COUNT", "30"))
    key_backup_dir: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_KEY_BACKUP_DIR", "data/key-backups")
    )
    audit_anchor_path: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_AUDIT_ANCHOR_PATH", "data/audit-head.json")
    )
    audit_signing_key_path: Path = field(
        default_factory=lambda: REPO_ROOT / _env("ORCH_AUDIT_SIGNING_KEY_PATH", "data/audit-signing.key")
    )
    log_format: str = _env("ORCH_LOG_FORMAT", "json")
    bootstrap_password_file: Path = field(
        default_factory=lambda: REPO_ROOT
        / _env("ORCH_BOOTSTRAP_PASSWORD_FILE", "data/bootstrap-ceo-password.txt")
    )
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            _env_list(
                "ORCH_ALLOWED_ORIGINS",
                [
                    "http://localhost:5173",
                    "http://127.0.0.1:5173",
                    "http://localhost:8000",
                    "http://127.0.0.1:8000",
                ],
            )
        )
    )

    @property
    def agents_dir(self) -> Path:
        return AGENTS_DIR

    def requirement_roots(self) -> list[Path]:
        """Directories a requirement document may be read from."""
        roots = [
            Path.home() / "Documents",
            Path.home() / "Desktop",
            Path.home() / "Downloads",
            REPO_ROOT,
        ]
        return roots + list(self.requirement_read_roots)

    def oc_service_password(self) -> str:
        """Read the OpenCode service password. Never expose this value outward."""
        path: Path = self.oc_service_config
        if not path.exists():
            raise FileNotFoundError(
                f"OpenCode service config not found at {path}. "
                "Start OpenCode (or set OC_SERVICE_CONFIG)."
            )
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        password = data.get("password")
        if not password:
            raise ValueError(f"No 'password' field in {path}")
        return str(password)

    def oc_service_base_url(self) -> str:
        try:
            import urllib.request

            with urllib.request.urlopen(
                urllib.request.Request(f"{self.oc_service_url}/api/info"), timeout=3
            ) as resp:  # pragma: no cover - trivial
                info = json.loads(resp.read().decode("utf-8"))
            urls = info.get("urls") or []
            if urls:
                return urls[0]
        except Exception:
            pass
        return self.oc_service_url


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# Default model tiers. All are verified zero-cost on this machine
# (see docs/milestone-1/01-environment-assessment.md).
DEFAULT_MODEL_TIERS: dict[str, str] = {
    "manager": "opencode/iceman-free",
    "architect": "opencode/tidepool-alpha-free",
    "worker": "opencode/deepseek-v4.1-flash-free",
}
