# Milestone 1 — Implementation Roadmap

Rule for every milestone: build → run relevant tests → report failures honestly → list changed files →
update docs. No milestone is silently skipped.

| # | Milestone | Deliverables | Tests that must run |
| --- | --- | --- | --- |
| 1 | Environment inspection + architecture | `docs/milestone-1/*` (8 docs) | n/a (verification was live inspection: `opencode --version`, `/api/info`, `/api/agent`, `/openapi.json`, Basic-auth probe, `node:sqlite`, PyPI/npm reachability) |
| 2 | Organization hierarchy + agent definitions | DB schema + seed (8 departments, 33 agents), `.opencode/agents/*.md` generator, `opencode.jsonc`, responsibility matrix API, org REST endpoints | pytest: seeding idempotent, agent files match DB config, permission rules generated per role, org/dashboard payload shape |
| 3 | OpenCode execution + orchestration core | `opencode/` client, session runner, event bridge, task engine (DAG, lock, retry), `FakeOpenCode` test double | pytest: session create+prompt, event → activity rows, duplicate dispatch rejected, dependency gating, failure→retry→escalation, permission ask→approval→reply, **real smoke test against running OpenCode (opt-in)** |
| 4 | Backend + persistent database | FastAPI routers, SQLite persistence, workspace bootstrap, requirement intake with path sandbox, phase state machine | pytest: API contract for all routers, path sandbox rejects traversal, phase gate 409s, persistence across restart |
| 5 | Frontend organization dashboard | React/Vite app: screens 1–5 (dashboard, org chart, agent detail, departments, projects) | Vitest: API client, org chart + agent card rendering, agent detail from live data |
| 6 | Live activity + task management | SSE hub + feed, screens 6–7 (activity, task board), agent live panel | pytest SSE frames; Vitest live reducer + board columns; integration: fake events → feed → UI state |
| 7 | Approval workflows | approval engine, permission replies, screen 8 (Approval Center), agent questions | pytest: analysis/architecture/deploy gates, permission reply, rejected approval blocks phase |
| 8 | Complete product lifecycle automation | phase engine end-to-end, document registry, screen 9 (Documents), screen 10 (Settings), generation of agent config from settings | e2e pytest: full lifecycle on `FakeOpenCode` with gate enforcement + final delivery report |
| 9 | Logging, recovery, security, audit | audit log, reconciliation on boot, retry/escalation policy UI, security redaction, path sandbox hardening, install/start scripts | pytest: audit rows, boot reconciliation, redaction filter, script smoke test |
| 10 | End-to-end validation | real OpenCode run of requirement analysis → architecture for a sample product; README with evidence | `pytest -m integration_real` + Vitest suite + recorded transcripts in `docs/validation/` |

## Acceptance mapping (Definition of Success → milestone)

| Success criterion | Milestone |
| --- | --- |
| 1–3 open dashboard, view departments/agents/responsibilities | 5 |
| 4–6 create product, upload/provide requirement path | 4 |
| 7–10 start analysis, watch real agents execute with real activity | 3, 5, 6 |
| 11 review/approve architecture & decisions | 7 |
| 12–14 watch development, QA, security, DevOps work | 8 |
| 15 review final delivery report | 8, 10 |

## Risks & mitigations

| Risk | Mitigation |
| --- | --- |
| Free model rate limits / latency | per-role `steps` limits, bounded concurrency (configurable `MAX_CONCURRENT_EXECUTIONS`), queue with visible `blocked` states |
| Agent goes idle mid-task without finishing | report parsing validates `definition_of_done`; incomplete → follow-up turn in same session (max N), else blocked |
| OpenCode API shape drift | all calls isolated in `backend/app/opencode/client.py`, contract-tested against recorded responses |
| Long-running e2e cost | default test suite uses `FakeOpenCode`; real runs are opt-in markers |
