# Phase 2 Upgrade — Collaborative Discussion, CTO Decision Log and Autonomous Query Resolution

Date: 2026-12-04
Status: implemented and verified (see §5). This is an **incremental upgrade** of the
existing organisation — no agent, department, prompt, permission rule, workflow or
frontend screen was deleted or replaced.

---

## 1. Inspection findings (before any change)

| Area | Existing state | Reused / gap |
|---|---|---|
| OpenCode config | `opencode.jsonc` + `.opencode/agents/*.md` (54 generated agents), deny-baseline permission rules, model tiers, `subagent_depth: 1` | Reused unchanged |
| Agent catalog | `backend/app/org/catalog.py` is the single source of truth; 35 original agents preserved byte-identical by tests, plus 14 Phase-1 executives/heads | Reused; not modified |
| Backend | FastAPI + SQLAlchemy/SQLite; routers for org, projects, tasks, approvals, questions, intake, activity, governance | Extended additively |
| Orchestration | `backend/app/orchestrator/` asyncio dispatcher, 8-stage machine, DAG tasks, retries, recovery on boot, `FakeOpenCode` | Reused; task packet extended |
| Authority | `AuthorityRule` matrix with protected human-CEO subjects, auto rules, fail-closed resolution | Reused as the safety boundary |
| Audit | Append-only hash-chained `AuditLog`, `verify_audit_chain` | Reused for every new transition |
| Frontend | React 18/Vite dashboard with 13 screens, polling + SSE | Extended; no new dependency |
| **Gap found** | No permanent project decision log; CTO decisions were only free-text approval comments. No shared discussion view, no timeout/escalation of unanswered agent questions, no decision context in agent task packets, no configurable fallback when CTO unavailable | **Implemented below** |

The human Product Owner (CEO) remains the only authority for protected decisions.
The CTO (`cto`) is the highest-authority **AI** decision maker for in-scope technical,
architecture, process and query decisions.

---

## 2. What was implemented

### 2.1 Permanent decision log (master §2, §7, §12)

* New ORM table `decisions` in `backend/app/models.py`:
  project ID, per-project sequence, kind, status (`proposed`/`accepted`/`rejected`/`superseded`),
  requesting agent, source question/task, selected decision, reasoning, alternatives,
  risk assessment, instructions, `supersedes_id`, decider, timestamps.
* Alembic revision `c2f5a8b4d6e1_phase_2_decision_log.py` (revises `b1e6d4f2a9c7`).
  Additive only; `init_db()` also creates the table on existing local databases.
* `backend/app/decisions/service.py`:
  * `create_proposal` — records a proposal/change request; never edits a final decision.
  * `resolve_decision` — publishes a final decision with reasoning, alternatives and
    risk; resolves the linked question and unblocks its task; supersedes the previous
    final decision when the new one is published; writes an ActivityEvent and an
    audit record with before/after snapshots.
  * **No silent contradictions**: only an explicit change proposal with `supersedes_id`
    can replace a final decision.
  * Protected kinds (`security`, `deployment`, `scope`, `requirement`, `financial`,
    `destructive`) are resolved through the existing `AuthorityRule` matrix and fail
    closed — the CTO cannot decide them; only the human CEO can.
* `backend/app/decisions/router.py` — `GET /api/decisions`, `POST /api/decisions`,
  `POST /api/decisions/{id}/resolve`, `POST /api/decisions/escalate-stale`.

### 2.2 Shared discussion room (master §3, §7, §9C)

`GET /api/projects/{id}/discussion` aggregates, under one `disc_*` discussion ID:
project/status, participating agents, all `Communication` messages, all
`AgentQuestion`s and the full decision log. It is assembled from existing tables —
no duplicate chat store — so it survives restarts.

`build_task_packet` now injects all accepted project decisions into **every** agent
task packet (`FINAL DECISIONS (binding …)`), so agents retrieve shared context before
starting work and cannot silently contradict a finalised decision.

### 2.3 Autonomous query resolution and fallback (master §6, §10)

* `POST /api/decisions/escalate-stale` turns unanswered questions older than the
  configured timeout into CTO decision proposals (idempotent — one decision per
  question). Publishing the decision answers the asking agent and unblocks the task.
* `Setting("query_resolution", timeout_s=900)` and `Setting("governance",
  cto_available=true, deputy_cto_agent_key=chief-ai-officer,
  fallback_decision_level=deputy_fallback)` seeded idempotently.
* When `cto_available=false`, stale escalations are resolved by the designated Deputy
  CTO under a restricted fallback policy, recorded as `authority_level:
  deputy_fallback`; protected subjects remain pending for the human.
* Human configuration via `GET/PATCH /api/governance/settings/{key}` (CEO only,
  validated, audited). Existing protected authority rules remain guarded by
  `PATCH /api/governance/authority/{id}`.

### 2.4 Frontend (master §9D/F)

`ProjectDetail.jsx` gains a **Discussion & Decisions** tab: discussion ID/status,
participants, agent messages, questions/answers, and a CTO decision centre showing
decision, reasoning, alternatives, risk and a publish action for proposals.
`api.js` gains `getDiscussion`, `getDecisions`, `proposeDecision`, `resolveDecision`,
`escalateStaleQuestions`. No new frontend dependencies.

### 2.5 Tests

New `backend/tests/test_decisions.py` covers propose→publish, CTO in-scope authority,
protected-subject rejection, supersession, question answer + task unblocking,
idempotent stale escalation, deputy fallback, discussion aggregation, task-packet
context, human configuration and audit-chain integrity.

---

## 3. Files changed

```
backend/app/models.py                       (Decision table)
backend/app/decisions/__init__.py           (new)
backend/app/decisions/service.py            (new)
backend/app/decisions/router.py             (new)
backend/app/main.py                         (router registration)
backend/app/org/seed.py                     (two new default settings)
backend/app/projects/router.py              (discussion room endpoint)
backend/app/orchestrator/prompts.py         (final decisions in task packets)
backend/app/governance/router.py            (human configuration API)
backend/alembic/versions/c2f5a8b4d6e1_phase_2_decision_log.py (new)
backend/tests/test_decisions.py             (new, 11 tests)
frontend/src/api.js
frontend/src/pages/ProjectDetail.jsx
docs/phase-2-collaboration-and-decision-upgrade.md (this file)
```

---

## 4. Configuration changes

No `.env` change is required. New policy is DB-backed and human-configurable:

```
PATCH /api/governance/settings/query_resolution   {"value":{"timeout_s":900}}
PATCH /api/governance/settings/governance         {"value":{"cto_available":false,
                                                            "deputy_cto_agent_key":"chief-ai-officer"}}
```

Upgrade existing databases with `alembic upgrade head` (or simply restart the API —
`init_db()` uses `create_all` and adds the table safely).

---

## 5. Verification actually run (2026-12-04)

| Check | Command | Result |
|---|---|---|
| Backend + new tests | `.venv\Scripts\python.exe -m pytest backend/tests -p no:cacheprovider` | **100 passed**, 1 deprecation warning (pytest-asyncio setting only) |
| Alembic upgrade on a fresh DB | `ORCH_DB_PATH=<temp> .venv\Scripts\python.exe -m alembic upgrade head` | 3 revisions applied, `decisions` table with 22 columns present |
| Frontend production build | `node_modules\.bin\vite.cmd build --outDir ../_tmp_org_build --emptyOutDir` | **built successfully** (50 modules, 251 kB JS) |
| Audit chain after decision writes | test `test_decision_log_does_not_break_audit_chain` | chain valid (`ok: true`) |

Not run: live end-to-end sessions. The local backend (`127.0.0.1:8000`) and OpenCode
service (`127.0.0.1:28894`) were not running in this environment, so the real-agent
acceptance scenarios below could not be executed here. `e2e_run.py` remains the
driver for them.

Pre-existing, unrelated failure: running plain `pytest` from the repo root also
collects the two generated sample apps under `workspace/`; 24 tests fail and 6 error
there because their own venvs/dependencies are not installed. `backend/tests` itself
is fully green (100 passed).

---

## 6. Acceptance-test status (master §14)

| # | Test | Status | Evidence / limitation |
|---|---|---|---|
| 1 | Shared discussion | **Partially verified** | `GET /api/projects/{id}/discussion` tested with messages + decisions under one ID; real multi-agent participation needs live OpenCode |
| 2 | Agent collaboration | **Existing capability, not re-run live** | `Communication` handoffs + `answered_questions` in task packets; existing orchestrator tests cover handoffs |
| 3 | CTO authority | **Verified (service/API)** | `test_cto_can_decide_in_scope_without_human`, protected-kind rejection test |
| 4 | Autonomous execution | **Existing capability, not re-run live** | Stage driver/dispatcher unchanged; `ORCH_DISPATCH_ENABLED=1` |
| 5 | Independent execution | **Existing capability** | DAG `ready_tasks` + `max_concurrent_executions` unchanged; tested in `test_task_engine.py` |
| 6 | Query resolution | **Verified** | CTO decision answers question + unblocks task; stale escalation idempotent; deputy fallback tested |
| 7 | Permissions | **Existing capability, preserved** | Generated agent permission rules + write scopes unchanged; existing `test_agent_files.py` pass |
| 8 | Failure recovery | **Existing capability** | Retry limit, `recover_on_boot`, escalation approvals unchanged; tested in `test_orchestrator.py` |
| 9 | Quality control | **Existing capability** | Stage gates + DoD + defect loop unchanged; `test_gates.py` pass |
| 10 | Dashboard | **Implemented + build verified** | Discussion & Decisions tab; live browser smoke not run |
| 11 | Persistence | **Verified structurally** | Decision log and discussion are DB-backed; alembic upgrade verified; live restart test pending |
| 12 | Production safety | **Verified** | Protected decisions fail closed for AI actors (`test_protected_decisions_cannot_be_made_by_ai`) and authority rules remain non-downgradeable |

---

## 7. Pending (next increments, not claimed as done)

1. Run `e2e_run.py` with the backend and OpenCode service running to exercise Tests 1, 2, 4, 5, 9, 10, 11 end-to-end with real agents.
2. Add an org-wide CTO Decision Centre card on the Dashboard page (currently project-scoped).
3. Add an explicit `POST /api/projects/{id}/discussion/finalize` CTO confirmation step; the current status is derived from the project stage.
4. Reconcile hierarchy naming: Phase 1 placed `cto` under the AI CEO; master instruction §2 places the CTO at Level 1. This was deliberately left unchanged to avoid breaking the 54-agent org and its tests; needs a human Product Owner decision.
5. Add browser-level smoke coverage (Playwright) for the new Discussion & Decisions tab.
6. Fix the unrelated generated sample-app tests under `workspace/` if those apps are in scope.

No working functionality was removed. All existing 89 backend tests still pass.
