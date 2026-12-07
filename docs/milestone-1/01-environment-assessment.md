# Milestone 1 — Environment Assessment

Inspected: 2026-11-28. All facts below were observed by running commands on this machine, not assumed.

## 1. Host

| Item | Value |
| --- | --- |
| OS | Windows 11/10 (win32), user `vinaykumar.DEEPIJATEL` |
| Hostname | DEV-VinayKumarK |
| Working directory | `C:\Users\vinaykumar.DEEPIJATEL\Documents\work\opencode_automate` (empty, not a git repo) |
| Workspace root | same as working directory |

## 2. Runtimes

| Tool | Version | Notes |
| --- | --- | --- |
| OpenCode | **v2.2.0** | installed and on `PATH` |
| Node.js | v24.16.0 | `node:sqlite` built in and working (`DatabaseSync` verified) |
| npm | 11.16.0 | registry reachable (`npm ping` → PONG) |
| Python | 3.14.5 | `pip 26.1.1`, PyPI reachable (HTTP 200) |
| Git | 2.48.1.windows.1 | available |

`fastapi` / `uvicorn` are **not** installed yet — they will be installed by the project setup script.

## 3. OpenCode installation

- Background service running: `http://127.0.0.1:28894` (`opencode service status`).
- `GET /api/info` → `{"version":"2.2.0","pid":19636,...,"capabilities":{"persistentPty":true}}`.
- Global config `~/.config/opencode/opencode.jsonc` currently contains only `$schema` and `lsp: true`.
  No `agents`, `permissions`, `mcp`, or `plugins` configured yet.
- Data dir `~/.local/share/opencode` contains `auth.json`, `opencode.db`, `log/`, `storage/`, `shell/`.
- Service auth: `~/.config/opencode/service.json` holds a `password`. Verified that the HTTP API accepts
  `Authorization: Basic base64("opencode:<password>")` (Bearer was rejected with 401). The backend reads
  this file at runtime; it is never returned by any API endpoint.

### 3.1 Verified API surface (from `/openapi.json`, 195 operations)

Endpoints the orchestrator will actually use:

| Purpose | Endpoint |
| --- | --- |
| Server info | `GET /api/info` |
| List agents | `GET /api/agent`, `GET /api/agent/{agentID}` |
| Create session | `POST /api/session` |
| Send task prompt | `POST /api/session/{sessionID}/prompt` |
| Read messages | `GET /api/session/{sessionID}/message` |
| Wait for idle | `POST /api/experimental/session/{sessionID}/wait` |
| Interrupt | `POST /api/session/{sessionID}/interrupt` |
| Session log | `GET /api/experimental/session/{sessionID}/log` |
| Live events (SSE) | `GET /api/event` |
| Permission requests | `GET /api/session/{sessionID}/permission` |
| Reply to permission | `POST /api/session/{sessionID}/permission/{requestID}/reply` |
| Session diff / files | `GET /api/session/{sessionID}/diff` |
| List models | `GET /api/model` |

Verified session-creation payload fields include `title`, `agent`, `model`, `subpath`, `metadata`,
`projectID` and — importantly — **`permissions` (`Permission.Ruleset`)**, so a session can be given
its own ordered allow/ask/deny rules on top of agent configuration.

Verified prompt payload shape: `{ "text": "...", "files"?, "agents"?, "skills"?, "metadata"? }`.

### 3.2 Event vocabulary (verified from OpenAPI `V2Event`)

Real events available for the live activity feed include:
`session.created`, `session.agent.selected`, `session.execution.started`, `session.execution.succeeded`,
`session.execution.failed`, `session.execution.interrupted`, `session.step.started`, `session.step.ended`,
`session.step.failed`, `session.tool.called`, `session.tool.success`, `session.tool.failed`,
`session.text.started`, `session.text.ended`, `session.idle`, `permission.asked`, `permission.replied`,
`session.retry.scheduled`, `filesystem.changed`, `session.usage.recorded`.

These are the *only* sources the dashboard uses for agent activity. No fabricated messages.

### 3.3 Built-in agents observed on this machine

`build` (primary), `plan` (primary), `general` (subagent), `explore` (subagent), plus hidden
`compaction`, `title`, `summary`. The docs confirm V2 has **no** built-in `scout` agent.

### 3.4 Documented capabilities relied upon

- **Markdown/JSONC custom agents** at `.opencode/agents/<name>.md` with `description`, `mode`, `model`,
  `steps`, `color`, and `permissions` frontmatter; body = system prompt.
- **Agent modes**: `primary`, `subagent`, `all`. Custom agents default to `primary`.
- **Permissions**: ordered rules `{action, resource, effect}`, last match wins, wildcards `*`/`?`,
  actions `read|edit|shell|glob|grep|subagent|webfetch|websearch|skill|external_directory|execute`.
  Base policy for every agent starts with `{action:"*",resource:"*",effect:"allow"}`.
- **`steps`**: positive max model steps per turn — used as the per-agent execution limit.
- **Config precedence**: system → global `~/.config/opencode/opencode.json` → project `opencode.jsonc`
  → `.opencode/opencode.jsonc` (highest). Config reloads live; no restart needed.
- **`experimental.subagent_depth`**, **`experimental.todo`** available.
- **Session-level `permissions`** override/extend for a single execution.

## 4. Limitations found (and the chosen alternative)

| Wanted | Reality in v2.2.0 | Alternative chosen |
| --- | --- | --- |
| Persistent per-agent workers that stay alive | Subagents are child sessions that run per launch and go idle; agent definitions alone do **not** create running workers | The orchestrator owns persistent agent identity in its own DB and opens/resumes an OpenCode **session per (agent, task)**; agent state (status, last action, next action) is derived from real execution events |
| A single "organization" API | No such API | Backend orchestration service owns org state, tasks, dependencies, approvals, audit |
| Non-interactive approval of `ask` permissions | `ask` blocks until a client replies | Explicit `allow`/`deny` rules for routine work; a deliberately small set of `ask` rules is surfaced to the CEO's Approval Center and answered via the permission reply endpoint |
| Guaranteed one-shot long agent runs | Sessions can go idle mid-task, fail, or retry | Task state machine + execution lock + `session.idle`/execution events + retry policy |

## 5. Chosen stack (user-confirmed)

- **Backend:** Python 3.14 + FastAPI + uvicorn, SQLAlchemy ORM, SQLite persistence, SSE for live feed.
- **Frontend:** React + Vite (TypeScript), SPA dashboard.
- **Agent engine:** OpenCode HTTP API (Basic auth from `service.json`), custom Markdown agents.
- **Model tier:** free `opencode/*` models, tiered by role (managers/architecture get the strongest
  free models, individual contributors get the fast free models).
- **Tests:** pytest (backend + integration against a recorded fake OpenCode server), Vitest (frontend).
- Windows + Linux: `scripts/install.ps1|sh`, `scripts/start.ps1|sh`.
