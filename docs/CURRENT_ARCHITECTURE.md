# Current Architecture (verified)

Verified: 2026-12-12, branch `dev`, commit `f98084c`, on Windows (Git Bash).

## Verified baseline

| Check | Command | Result |
| --- | --- | --- |
| Backend tests | `backend/.venv/Scripts/python.exe -m pytest -q` | 162 passed |
| Frontend tests | `npm test` (frontend) | 15 passed |
| TypeScript | `tsc --noEmit` | pass |
| Production build | `npm run build` | pass |
| Migration head | `alembic/versions` | `f7b9c2d4e6a8` |
| ORM tables | `Base.metadata.tables` | 35 |
| API routes | `app.openapi()["paths"]` | 114 |
| Agents | `org/catalog.py` | 49 |
| Departments | `org/catalog.py` | 19 |
| Migrations | `backend/alembic/versions` | 9 |
| Backend modules | `backend/app` | 75 Python files |
| Frontend modules | `frontend/src` | 27 TS/TSX files |

## Backend

`backend/app` (75 modules):

- `main.py` — app factory; mounts 18 routers; CORS; auth middleware.
- `db.py` — engine, sessions, `init_db()` runs `alembic upgrade head`. No `create_all`, no ALTER shims.
- `models.py` — 35 tables and all status vocabularies in one file (1,218 lines).
- `auth/` — session cookies, CEO seed, RBAC (`ceo`, `auditor`), agent credentials.
- `org/` — catalogue (15 agents, 8 departments, 40 retired keys mapped by alias), seeding, hierarchy API, model list.
- `agents/` — `.opencode/agents/*.md` generation from the catalogue.
- `orchestrator/` — `service.py` (1,900 lines loop), `stages.py` (8 stages + task templates), `prompts.py` (task packet).
- `tasks/` — dependency-aware engine: claim, complete, fail, retry, duplicate guard.
- `projects/` — project CRUD, detail payload, action policy, phases, deliverables.
- `intake/` — document upload and extraction, submit, workspace creation, UI references.
- `decisions/` — decision log, question resolution, decision centre API.
- `tickets/` — post-deployment reviews and `POST-n` maintenance tickets.
- `github/`, `git/` — repo verification, checkout, branches, credentials.
- `deployment/` — Docker Compose inspection and actions.
- `notifications/`, `metrics/`, `activity_router.py`, `governance/`, `audit/`, `secrets`, backups.

## Execution flow (as implemented)

1. Project is created (`POST /api/projects`).
2. Documents are uploaded (`POST /api/projects/{id}/documents`); images become UI references.
3. `POST /api/projects/{id}/submit` extracts phases and requirements, sets status `analysis`, creates stage tasks.
4. The orchestrator loop dispatches ready tasks to OpenCode sessions, records executions, retries and falls back to other models.
5. `_stage_driver` calls `_advance_project`; when the current stage is complete it **moves to the next stage automatically**.
6. After `release_review`, `_complete_project` runs the completion gate. It is the only writer of `status = "completed"`.
7. Completed projects can be reviewed and given maintenance tickets, each on its own branch, without changing project status.

## Frontend

`frontend/src` (16 routes): `/`, `/projects`, `/projects/:id`, `/new-project`, `/organisation`, `/agents`, `/discussion`, `/decisions`, `/tasks`, `/workflow`, `/reports`, `/post-deployment`, `/documentation`, `/notifications`, `/models`, `/settings`.

Stack: React 19, TypeScript, Vite 7, Tailwind 4, React Query, Radix UI. `lib/api.ts` is the single API client; Vite proxies `/api` to `127.0.0.1:8000`.

## Data and schema

Alembic is the only schema definition. A database built by the old `create_all()` path is adopted by stamping at head.

## AI execution

Local OpenCode HTTP service at `OC_SERVICE_URL` (`http://127.0.0.1:28894`), basic auth from `OC_SERVICE_CONFIG`.
Model tiers and fallback chain come from configuration (`MODEL_FALLBACKS`).
Agent prompts are generated into `.opencode/agents/*.md`; `opencode.jsonc` holds four global permission rules.

## Known structural limits (verified in code)

- Orchestrator state for running sessions lives in process globals (`_sessions`, `_waiters`, `_agent_runs`, `_scheduled_tasks`); a restart loses that view.
- `write_scope` and `shell_profile` are enforced at runtime by `governance/policy.py` and the permission broker. Writes outside scope are rejected; unauthorised changes are restored or quarantined.
- File claims prevent two agents from writing the same path at the same time.
- Stage progression is automatic; there is no user-started phase control. A decision may not advance a stage.
- Requirement intake is upload-first. The GitHub checkout lands in `<workspace>/repo` and the task packet never names that folder.
- 114 backend routes exist; the UI calls far fewer.
- Discussion, decision and documentation centre screens still exist.
