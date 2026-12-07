# Milestone 1 — Frontend & Backend Architecture

## 1. Repository layout

```
opencode_automate/
├── docs/milestone-1/            # this architecture
├── opencode.jsonc                # org agents, permissions, model tiers, experimental flags
├── .opencode/agents/*.md         # 33 agent definitions (generated + maintained)
├── scripts/
│   ├── install.ps1 | install.sh  # create venv, pip install, npm install, generate agents
│   └── start.ps1  | start.sh     # start backend + frontend dev servers
├── backend/
│   ├── app/
│   │   ├── main.py               # FastAPI app, CORS, SSE, static mount
│   │   ├── config.py             # settings (env-driven), paths, model tiers
│   │   ├── db.py                 # SQLAlchemy engine/session, SQLite pragmas
│   │   ├── models.py             # ORM tables
│   │   ├── schemas.py            # Pydantic request/response models
│   │   ├── security.py           # service auth, secret redaction, path sandbox
│   │   ├── org/                  # seed departments + agents, org queries
│   │   ├── projects/             # project CRUD, requirement intake, workspace bootstrap
│   │   ├── tasks/                # task engine: DAG, ownership, locks, retries
│   │   ├── lifecycle/            # phase state machine + release gates
│   │   ├── approvals/            # approval workflow + OpenCode permission replies
│   │   ├── opencode/             # HTTP client, event bridge, session runner, report parser
│   │   ├── activity/             # activity feed + SSE hub
│   │   └── audit/                # audit log service
│   ├── tests/                    # pytest (unit + fake-OpenCode integration + e2e lifecycle)
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/                  # typed REST client + SSE hook
│   │   ├── pages/                # 10 screens
│   │   ├── components/           # agent cards, org chart, task board, feed, approval cards
│   │   └── state/                # store + live reducer
│   ├── vite.config.ts            # dev proxy /api → :8000
│   └── package.json
└── workspace/projects/<slug>/    # per-product artifacts (see 08 roadmap)
```

## 2. Backend (FastAPI)

- **Python 3.14 + FastAPI + uvicorn + SQLAlchemy 2.x + Pydantic v2**, SQLite file
  (`data/orchestrator.db`) with `WAL`, `foreign_keys=ON`, `busy_timeout`.
- Routers (all under `/api`):
  - `GET  /api/org/dashboard` — counters, hierarchy, department progress
  - `GET  /api/org/departments`, `/api/org/departments/{id}/activity`
  - `GET  /api/org/agents`, `/api/org/agents/{id}` (profile + tasks + deliverables + logs)
  - `PATCH /api/org/agents/{id}` — model, steps, permissions (regenerates `.opencode/agents/*.md`)
  - `POST /api/projects` (name, description, priority, doc path/file) · `GET /api/projects` ·
    `GET /api/projects/{id}` · `POST /api/projects/{id}/start|pause|resume`
  - `POST /api/projects/{id}/actions/analyze|approve-analysis|approve-architecture|…` (phase transitions)
  - `GET/POST /api/projects/{id}/tasks`, `PATCH /api/tasks/{id}`, `POST /api/tasks/{id}/approve`
  - `GET /api/projects/{id}/dependencies` — DAG for the UI
  - `GET /api/projects/{id}/documents` — artifact listing from the workspace
  - `GET /api/approvals?status=pending`, `POST /api/approvals/{id}/decision`
  - `GET /api/activity` (paged), `GET /api/activity/stream` (SSE)
  - `GET /api/settings`, `PATCH /api/settings` — model tiers, execution limits, retry policy, logging
- **Phase transitions are gated**: e.g. `start_analysis` requires a resolvable requirement document path;
  `approve-architecture` requires all architecture deliverables present; `release` requires QA + security
  + docs gates. Violations return `409` with the failing gate list — never silently skipped.
- **No secrets in responses.** Settings endpoints return `{"key":"OPENCODE_SERVICE_PASSWORD","configured":true}`.

## 3. Frontend (React + Vite)

- Vite dev server on `:5173`, proxying `/api` → `http://127.0.0.1:8000` (no CORS in dev; CORS enabled anyway).
- Screens (hash routing): `dashboard`, `org-chart`, `agent/:id`, `departments`, `projects`,
  `project/:id`, `activity`, `tasks`, `approvals`, `documents`, `settings`.
- Live data: single `EventSource('/api/activity/stream')` feeding a reducer store; all "current activity /
  last action / next action" values come from persisted execution events, never placeholder strings.
- Enterprise styling: CSS custom properties, sidebar + topbar layout, dense tables, status chips,
  kanban columns for the task board, org-chart tree, agent cards with initials avatar.

## 4. Data flow for one lifecycle step

```
CEO clicks "Start requirement analysis"
 → POST /api/projects/{id}/actions/analyze   (validates doc path exists)
 → lifecycle sets phase=analysis, creates tasks (PM-*, BA-*) with deps
 → task engine dispatches PM task: OpenCode session (agent=product-manager)
 → event bridge records session.created/tool.called/… → activity SSE → dashboard
 → prompt returns → report parsed → task completed + deliverables saved
 → next runnable task (BA) dispatched → …
 → phase becomes awaiting_analysis_approval → Approval Center card appears
 → CEO approves → architecture phase begins
```

## 5. Configuration (Windows + Linux)

- `backend/app/config.py` reads env vars with defaults: `OC_SERVICE_URL`, `OC_SERVICE_CONFIG`
  (defaults to `~/.config/opencode/service.json`), `ORCH_DB_PATH`, `WORKSPACE_ROOT`, `LOG_LEVEL`,
  `MAX_TASK_RETRIES`, `PERMISSION_ASK_TIMEOUT_S`.
- `.env.example` committed; `.env` git-ignored.
- Scripts detect `python` vs `python3`, `npm`, and create `.venv` accordingly.

## 6. Testing approach

| Layer | Tool | What |
| --- | --- | --- |
| Unit | pytest | phase machine gates, DAG resolution, lock/duplicate rejection, path sandbox, permission rule generation |
| Integration | pytest + `FakeOpenCode` (in-process ASGI stub implementing session/prompt/event routes) | agent config → session → prompt → event → report parse; failure/retry; permission ask → approval → reply |
| API contract | pytest + httpx `ASGITransport` | every router incl. SSE frame shape |
| Frontend | Vitest + Testing Library | api client, live reducer, board/approval rendering |
| E2E lifecycle | pytest against `FakeOpenCode` full run: create project → requirements → architecture → development → QA → security → docs → release gates |
| Real engine smoke (opt-in) | `pytest -m integration_real` | one real `product-manager` analysis against OpenCode |

Tests run on every milestone; results are reported verbatim in the milestone report.
