# Milestone 2 Report — Organization, Agents & Permissions

## Completed Work

### OpenCode session-create contract proven
- `POST /api/session` body fields: `id`, `parentID`, `title`, `agent`, `model` (as `{"id","providerID"}`), `location` (`{"directory": "<abs path>"}`), `metadata`, `permissions`. `additionalProperties: false`.
- Agent discovery is location-scoped: `GET /api/agent?location[directory]=<repo>` returns the 33 generated org agents plus 7 built-ins (40 total). Verified by creating a repo-scoped probe session and querying `/api/agent` with the location query; both probe sessions deleted afterward.
- Model reference uses object form `{"id":"deepseek-v4.1-flash-free","providerID":"opencode"}`.

### Backend (FastAPI) — implemented
- `backend/app/config.py`, `db.py`, `models.py`, `main.py`, `.env.example`, `pytest.ini`
- `backend/app/org/catalog.py` — single source of truth: 8 departments, 33 agents, permission generation, shell allow/denylists, model tiers.
- `backend/app/org/seed.py` — idempotent seeding + default settings.
- `backend/app/org/router.py` — `/api/org/dashboard|hierarchy|departments|agents|generate-agents|seed`.
- `backend/app/agents/generate.py` — renders `.opencode/agents/<key>.md`, system prompts, `opencode.jsonc`.
- `backend/app/audit/service.py` — audit log.
- 8 departments (executive department removed; chief-ai-officer has `department_id=NULL`, displayed as "Executive").

### Agent files generated
- 33 files under `.opencode/agents/*.md` with `mode: all`, `model`, `steps`, `color`, ordered permissions (deny-baseline → narrow allows → hard denies last).

## Changed Files (Milestone 2)
- `backend/` (full scaffold), `.opencode/agents/*.md`, `opencode.jsonc`, `docs/milestone-2-report.md`.

## Tests Run
- Command: `python -m pytest` (workdir `backend`), venv `.venv`.
- Result: **34 passed, 1 warning in 1.78s** — seeds idempotent, reporting chain, permission rules, agent file generation/frontmatter/permission parity, full org REST API contract, audit log.

## Failures
- None in the test suite. One exploratory failure: `POST /api/session` with `model` as a string rejected ("Expected Model.Ref | null"); resolved by using object form. Probe sessions cleaned up.

## Remaining Work
- Milestone 3: OpenCode HTTP client (`backend/app/opencode/`), session runner, SSE event bridge (`GET /api/event`), task engine (DAG, execution lock via partial unique index, retries), `FakeOpenCode` test double.
- Milestones 4–10: projects/tasks/lifecycle routers, 10-screen React/Vite dashboard, install/start scripts, full test matrix, git history.