# Architecture v2 — AI Software Development Organisation (Implementation Contract)

Status: **approved, binding** for all implementation work.
Replaces the gap analysis in `docs/audit-2026-11-30.md`. Follows the execution architecture
decided in `docs/milestone-1/04-agent-execution-architecture.md`.

---

## 0. Verified platform facts (probed against live OpenCode service v2.2.0)

1. `POST /api/session` accepts `{title, agent, model:{id,providerID}, location:{directory}}`;
   returns immediately with session object (`cost: 0` for free models).
2. `POST /api/session/{id}/prompt` is **async** — returns instantly (`delivery: steer`).
   Completion is observed as event **`session.execution.succeeded` / `session.execution.failed`**
   carrying `data.sessionID`, or by polling `GET /api/session/{sid}/message` until a message
   with `type == "idle"` exists.
3. Final agent answer = newest assistant message whose `content` contains an item
   `{type:"text", text:"..."}` (messages are returned newest-first).
4. Permission model: out-of-scope actions hit explicit `effect: deny` rules and are
   **auto-denied** — no blocking `permission.ask` events observed. Autonomous runs are safe.
   Keep `permission_reply()` wired for safety, but no ask-loop is required.
5. Agent discovery (`GET /api/agent?location[directory]=`) is location-scoped: directories
   **inside this repo** see all 40 agents (33 org + 7 built-in). Directories outside see only
   built-ins **unless** the project workspace contains its own `.opencode/agents/*.md`, which
   is then loaded (verified: session created with org agent in an external dir, config reload
   event fired). → **Every project workspace is seeded with `.opencode/` (agents + config).**
6. Events observed on `/api/event` (SSE): `session.created`, `session.execution.started`,
   `session.execution.succeeded`, `session.step.started/ended/streamed`,
   `session.tool.called`, `session.tool.success`, `session.reasoning.*`, `session.text.*`,
   `session.usage.updated`, `session.inbox.*`, `agent.updated`, `project.updated`.
7. Models configured in tiers all exist and are active:
   manager `opencode/seaglass-alpha-free`, architect `opencode/tidepool-alpha-free`,
   worker `opencode/deepseek-v4.1-flash-free`.

---

## 1. Component map (unchanged stack: FastAPI + SQLAlchemy/SQLite + React/Vite)

```
React SPA (vite :5173, proxy /api → :8000)
   │ REST + SSE
FastAPI orchestrator (:8000)
   ├─ routers: org, projects(+intake), tasks, approvals, questions, activity, fs, reports
   ├─ orchestrator service (asyncio loop, started in lifespan)
   │    ├─ stage driver   (stage completion → approval gate → next stage)
   │    ├─ task dispatcher (DAG-ready tasks → OpenCode sessions, concurrency-limited)
   │    ├─ report parser  (=== TASK REPORT === → TaskDeliverable)
   │    └─ event consumer (OpenCode /api/event → activity_events + agent status + /api/stream)
   └─ SQLite (existing schema — **no new tables, no new columns**)
OpenCode service :28894  (execution engine; sessions run in the project workspace)
```

Design rule: the browser never talks to OpenCode directly; everything goes through the
orchestrator. Long work runs in background tasks; endpoints return immediately.

---

## 2. Project lifecycle (state machine)

`Project.status` uses the existing vocabulary; `paused_at IS NOT NULL` means paused
(**derived** status `paused` in serializers — no schema change).

```
draft ──create──► awaiting_requirements ──submit──► analysis ──tasks done──► awaiting_analysis_approval
                        ▲                              ▲                          │ approved
                        │                              └────── rejected ─────────┤ (revision task)
                        │                                                       ▼
                  (created)                                              architecture
                                                                               │ tasks done
                                                                               ▼
                                                       awaiting_architecture_approval
                                                                               │ approved ▼
development ◄────────────────────────────────────────────────────────────────────┘
   │  (dev-plan.json → real Task rows)
   ▼
qa ──(tests + defect fix loops, max 2 rounds)──► security ──► documentation ──► deployment_prep
        │                                          │ critical findings
        │                                          └─► Approval(kind=security_exception) gate
        ▼
release_review ──(CTO review + delivery report)──► Approval(kind=milestone) ──approved──► completed

Any active status ──pause──► paused ──resume──► previous status.
```

Gates requiring CEO approval: `analysis`, `architecture`, `security_exception` (only when
critical findings), `milestone` (final delivery), plus `question` approvals (clarifications).
Routine development runs autonomously.

---

## 3. Workspace layout (created on project creation)

```
<target_directory>/<project-slug>/          ← session cwd
├── opencode.jsonc                          ← copy of repo config (deny baseline)
├── .opencode/agents/*.md                   ← copy of the 33 organisation agents
├── AGENTS.md                               ← project constitution (generated)
├── requirements/  (+ extracted/ sidecars)  ← uploaded docs live here
├── product-management/ architecture/ design/ frontend/ backend/ database/
├── testing/ security/ devops/ documentation/ reports/ logs/ releases/ shared/
└── shared/status.md, shared/decisions.md   ← rolling context, appended by agents
```

Target directory validation: absolute path, inside `REPO_ROOT` or `Path.home()`, must exist
(orchestrator creates it if missing only when parent exists), must be writable.
`GET /api/fs/dirs` provides server-side directory browsing restricted to the same roots.

---

## 4. API contract (backend)

All responses JSON. Errors: `{"detail": "..."}` with proper 4xx/5xx. New/changed endpoints:

### Intake & projects
| Method | Path | Body / params | Response |
|---|---|---|---|
| POST | `/api/projects` | `{name, description?, priority?, target_directory}` | project (status `awaiting_requirements`); validates dir, unique slug, creates workspace |
| GET | `/api/projects` | — | list + `tasks_total/completed/failed`, `pending_approvals`, `documents`, `stage`, `effective_status` |
| GET | `/api/projects/{id}` | — | detail + counts + `stages[]` (per-stage task counts) + `open_questions` |
| POST | `/api/projects/{id}/documents` | multipart `files[]` (1..10) | saved docs with extraction result (`chars`, `preview`, `warnings`) |
| GET | `/api/projects/{id}/documents` | — | docs + extracted preview (from sidecar) |
| DELETE | `/api/projects/{id}/documents/{doc_id}` | — | `{deleted:true}` (removes file + row) |
| POST | `/api/projects/{id}/submit` | — | requires ≥1 doc; creates Stage-1 tasks; status→`analysis`; audit |
| POST | `/api/projects/{id}/pause` / `/resume` | — | toggles `paused_at` |
| GET | `/api/fs/dirs` | `path?` | `{roots[], current, parent, dirs[]}` for the directory picker |

Supported upload types: `.txt .md .pdf .docx .xlsx .csv .json .yaml .yml .html .rtf`
(+ images accepted and stored, noted "no text extraction"). Extraction libs: `pypdf`,
`python-docx`, `openpyxl` (add to requirements.txt). Extraction failure → doc saved with
warning, never blocks submission.

### Tasks
| Method | Path | Notes |
|---|---|---|
| GET | `/api/tasks?project_id=&status=&phase=` | list (existing, extended filters) |
| GET | `/api/tasks/{id}` | detail + `executions[]` + `dependencies[]` + `deliverables[]` |
| PATCH | `/api/tasks/{id}` | CEO override: `{status?, assigned_agent_id?, priority?, blocked_reason?}`; setting status `backlog` clears block and re-queues (retry) |
| GET | `/api/projects/{id}/tasks` | alias with grouping by phase |

### Approvals & questions
| Method | Path | Notes |
|---|---|---|
| GET | `/api/approvals?status=&project_id=` | extended filters; include linked project name |
| POST | `/api/approvals/{id}/decide` | `{decision: approved\|rejected, note?}` — **fixes the `decision_note` bug** (writes `decision_comment`, creates `ApprovalEvent`, audit, and resumes the stage driver) |
| GET | `/api/questions?project_id=&status=` | AgentQuestion rows |
| POST | `/api/questions/{id}/answer` | `{answer}` — fills answer, resolves linked `question` approval, unblocks the linked task (status→`backlog`) |

### Activity, reports, streaming
| Method | Path | Notes |
|---|---|---|
| GET | `/api/activity?project_id=&agent_id=&limit=` | persisted `activity_events`, newest first |
| GET | `/api/stream` | SSE: broadcasts persisted activity events as `event: activity` (in-process pub/sub; heartbeat comments every 15 s) |
| GET | `/api/projects/{id}/deliverables` | `task_deliverables` + `project_documents` grouped by kind, with paths |
| GET | `/api/projects/{id}/document-content?path=` | safe read of a workspace text file (preview in Reports screen; path must resolve inside workspace) |
| GET | `/api/org/dashboard` | extended: `pending_approvals`, `recent_activity[]`, `paused_projects`, `agents_by_status` |

`GET /api/bridge/events` (raw OpenCode passthrough) is **kept unchanged**.

---

## 5. Orchestrator service

Started in `lifespan` as a background asyncio task; stops cleanly on shutdown.

### 5.1 Event consumer
Single task: connect `OpenCodeClient.event_stream()`, reconnect with exponential backoff
(1s→30s). For each event: resolve `sessionID` → running execution (in-memory registry) →
update `heartbeat_at`, `Agent.last_action` (throttled ≥2 s), persist selected
`ActivityEvent` rows (`execution.started/succeeded/failed`, first tool call per task,
permission anomalies), broadcast to `/api/stream`. `session.usage.updated` updates token/cost
into the execution's payload summary.

### 5.2 Dispatcher (every ~2 s)
```
while running_executions < MAX_CONCURRENT_EXECUTIONS:
    for each non-paused project in a live stage:
        for t in ready_tasks(project) where t.status in (backlog, assigned):
            agent = assigned agent; skip if agent.status != 'idle'
            if agent already has a running execution: skip
            spawn execute_task(t, agent)
```
`execute_task`:
1. agent → `working`, `current_task_id`; `claim_execution(db, task, agent_id, session_id)`
   (duplicate guard already in engine).
2. `POST /api/session {directory: workspace, agent: agent_key, model: tier model}`.
3. `prompt(build_task_packet(task, project))` → wait for
   `session.execution.succeeded|failed` for that session (timeout = 30 min, then interrupt).
4. Parse final assistant text → `=== TASK REPORT ===` block
   (`STATUS: DONE|BLOCKED|NEEDS_CLARIFICATION`, `FILES CHANGED`, `SUMMARY`, `VERIFICATION`,
   `KNOWN LIMITATIONS`, `OPEN QUESTIONS`).
5. Outcome:
   - **DONE** → `complete_execution(..., status "succeeded")`, create `TaskDeliverable`
     (verify listed files exist under workspace; missing → warning in deliverable),
     agent stats++, `ActivityEvent`, `Communication` handoff to reporting manager,
     `shared/status.md` append (agent does this; orchestrator verifies presence).
   - **BLOCKED** → task `blocked` + `blocked_reason`, activity event, agent back to idle.
   - **NEEDS_CLARIFICATION** → create `AgentQuestion` + `Approval(kind="question")`,
     task `blocked` (unblocked when the CEO answers).
   - **no report / parse failure** → `fail_execution` with retry per `max_attempts`;
     attempts exhausted → task `failed`, activity event, escalation Approval
     (kind `milestone`, title "Task failed: …") only for stage-lead tasks.
   - **transport error** → same failure path.
6. finally: agent → `idle`, clear `current_task_id`; scheduler continues.

Restart recovery on boot: any `running` execution with `locked_at` older than 45 min or
orphaned → marked `interrupted`, task → `backlog`, agent → `idle`.

### 5.3 Stage driver (every ~2 s, per project)
- All tasks with `phase == current stage` completed → (gated stages: create Approval once,
  status→`awaiting_*`; ungated: advance immediately).
- Approval approved → advance: status→next stage, generate that stage's tasks (see §6),
  activity event.
- Approval rejected → status back to stage, create `REV-<n>` revision task for the stage lead
  carrying the CEO note; when it completes, re-create the approval.
- Open `question` approvals block stage completion until answered.
- `progress_pct` = completed/total task ratio ×100 (recomputed on every transition).

### 5.4 Concurrency & safety
- One process; SQLite WAL + busy_timeout already configured.
- Max `MAX_CONCURRENT_EXECUTIONS` executions globally; one execution per agent; one per task.
- Agents only ever receive their own task packet; file isolation enforced by OpenCode
  permissions (deny baseline + per-agent `write_scope`).
- All orchestrator state changes go through the existing engine helpers + audit log.

---

## 6. Stage task templates (created by stage driver)

Agent keys are the `.opencode/agents/*.md` ids. `phase` = stage status at creation.

**analysis** (deps in brackets)
- `ANL-1` business-analyst → `requirements/srs-draft.md` — extract FR/NFR, contradictions,
  ambiguities, missing info, constraints, dependencies, complexity/effort estimate.
- `ANL-2` product-manager → `product-management/scope.md` [ANL-1] — scope, out-of-scope,
  assumptions, development roadmap.
- `ANL-3` chief-ai-officer → `requirements/srs.md` [ANL-1, ANL-2] — consolidated SRS +
  explicit `OPEN QUESTIONS` for the CEO (each becomes an AgentQuestion).

**architecture**
- `ARC-1` solution-architect → `architecture/system-design.md`
- `ARC-2` api-architect → `architecture/api-spec.md` [ARC-1]
- `ARC-3` database-architect → `database/schema.md` [ARC-1]
- `ARC-4` ui-ux-architect → `design/ui-spec.md` [ARC-1]
- `ARC-5` engineering-manager → `architecture/dev-plan.json` [ARC-1..4] — machine-readable
  breakdown, schema:
  ```json
  [{"task_key":"DEV-1","title":"…","description":"…","type":"development",
    "assigned_agent":"backend-developer","depends_on":[],"definition_of_done":"…"}]
  ```
  Validation: JSON array, ≤60 items, `assigned_agent` must be a known org agent key,
  `depends_on` must reference in-plan keys, unique `task_key` prefixed `DEV-`.
  Invalid → task fails and is retried once with the validation error appended; still invalid
  → orchestrator logs a warning and generates a **default plan** (frontend/backend/database/
  integration tasks) so the project never dead-ends.

**development** — Task rows parsed from `dev-plan.json` (status `backlog`, deps mapped to
`TaskDependency`). Cap 60.

**qa**
- `QAT-1` functional-tester → `testing/test-report.md` (execute real tests, record results;
  file defects as `Defect` rows + fix tasks assigned to the owning dev, max 2 fix rounds)
- `QAT-2` regression-tester → `testing/regression-report.md` [QAT-1]

**security**
- `SEC-1` app-security-auditor → `security/security-report.md`
- `SEC-2` code-security-reviewer → `security/code-review.md` [SEC-1]
- If either report contains severity `critical` → Approval `security_exception` gate;
  rejection creates remediation tasks for the reported files' owners.

**documentation**
- `DOC-1` technical-writer → `README.md` + `documentation/user-manual.md`
- `DOC-2` api-documenter → `documentation/api.md` (skipped when no API surface detected)

**deployment_prep**
- `DEP-1` deployment-engineer → `devops/deployment.md` (environment, install, run, verify,
  rollback — instructions only; no external deployment ever happens without CEO approval)

**release_review**
- `REL-1` chief-ai-officer → `reports/cto-review.md` (implementation review vs SRS)
- `REL-2` release-manager → `reports/delivery-report.md` [REL-1] (deliverables, test
  results, docs, limitations) → then Approval `milestone` "Final delivery review" →
  approved → `completed`.

---

## 7. Frontend contract

### 7.1 Routes / screens (all required sections)
| Route | Screen | Key endpoints |
|---|---|---|
| `/` | **Executive Dashboard** — KPI cards (total/active/completed projects, pending approvals, active agents, failed tasks), task-status visualisation, recent activity (SSE), recent project updates with progress | `/api/org/dashboard`, `/api/activity`, `/api/projects` |
| `/organisation` | **Organisation** — hierarchy tree (`/api/org/hierarchy`), departments grid w/ workload, agents table (filter/sort/search), agent profile drawer (responsibilities, permissions, reporting line, activity) | hierarchy, departments, agents, agents/{id}/activity |
| `/agents` | **Agent Command Centre** — all agents w/ status, current task, last action, throughput; detail: assigned tasks, execution history, errors/warnings, handoff history | agents, tasks?assigned, activity?agent_id, communications (via project detail) |
| `/new-project` | **Requirement Intake** — 3-step wizard: (1) name/description/priority, (2) directory picker via `/api/fs/dirs` + validation feedback, (3) drag-&-drop upload w/ previews → **Submit** → live processing status | POST projects, POST documents, GET fs/dirs, submit |
| `/projects`, `/projects/:id` | **Project Management** — list (search/filter/sort) + detail tabs: Overview (stage timeline, progress, pause/resume), Requirements, Architecture, Tasks (per-phase, dependencies, assignee, status), Files & Deliverables | projects, tasks, deliverables, documents, document-content |
| `/workflow` | **Workflow Monitoring** — stage pipeline visual (per stage: completed/total, blocked, failed), task board grouped by status with filters, blocked/failed panels, approval requests inline, live via `/api/stream` | projects/{id}, tasks, approvals, stream |
| `/approvals` | **CEO Approval Centre** — pending first: approvals + questions w/ detail (payload, attached docs), approve/reject/comment, answer questions | approvals, decide, questions, answer |
| `/reports` | **Reports & Deliverables** — grouped by project and kind (SRS, architecture, test report, security report, review, delivery report, user docs), inline text preview, download/open path | deliverables, document-content |
| `/settings` | **Settings** — theme, environment/meta info, model tiers, org settings (read), regenerate agents action | meta, org/settings (read-only display) |

404 route included. No placeholder buttons — every control is wired.

### 7.2 Design system (hand-rolled CSS, no UI framework)
- **Tokens** in `:root` (dark default) + `[data-theme="light"]`; persisted in
  `localStorage.theme`, `<html data-theme>` set before render (no flash).
  Palette: neutral slate/zinc surfaces, single accent (indigo/blue), semantic
  success/warning/danger/info; typography scale (12/13/14/16/20/24px), spacing scale
  (4/8/12/16/24/32), 6px radius, 1px borders, subtle shadows only where needed.
- **Layout**: fixed sidebar (240px, collapsible on <1024px), topbar (page title, global
  search on projects/agents, theme toggle, pending-approval badge), content max-width none
  (dense enterprise tables), sticky table headers.
- **Components**: Card, StatCard, DataTable (search/sort/pagination), StatusChip (all
  status vocabularies, colour-coded), Button (primary/secondary/danger/ghost), Input/
  Select/Textarea, Modal, Drawer (agent/task detail), Tabs, Stepper (intake + pipeline),
  Progressbar, Toast, Skeleton loaders, EmptyState, ErrorState (with retry), Breadcrumbs.
- **States**: every async view renders loading → empty/error → data. All fetches via a
  shared `api()` helper that throws typed errors; polling hook (`usePoll(ms)`) pauses when
  the tab is hidden; SSE hook reconnects with backoff.
- **Motion**: none beyond 100–150 ms opacity/colour transitions. No gradients-as-decoration.
- Responsive: sidebar collapses, tables scroll horizontally, cards stack at <768px.

### 7.3 Frontend file structure
```
frontend/src/
├── main.jsx  App.jsx (shell, routes, theme)
├── api.js            (base fetch client + endpoint functions + SSE helpers)
├── hooks.js          (usePoll, useSSE, useDebounce)
├── ui/               (Card, StatCard, Table, Chip, Button, Input, Modal, Drawer, Tabs,
│                      Stepper, Toast, States, Progress)
├── pages/            (Dashboard, Organisation, Agents, NewProject, ProjectList,
│                      ProjectDetail, Workflow, Approvals, Reports, Settings, NotFound)
└── styles.css        (tokens + components; single stylesheet)
```

---

## 8. Testing contract

- Backend: pytest for — intake validation (dir roots, slug collision, submit-without-docs),
  document extraction (txt/md/pdf/docx/xlsx fixtures), stage-driver transitions with
  `FakeOpenCode`, report parser (DONE/BLOCKED/NEEDS_CLARIFICATION/garbage), approval decide
  (note persisted), question answer (unblock), dispatcher concurrency caps, restart
  recovery, fs/dirs containment. Existing 36 tests must stay green.
- `FakeOpenCode.prompt` must be scriptable per test (canned report text).
- E2E (manual, real service): create project in `workspace/e2e-test` → upload a real
  requirement `.md` → submit → observe **real** agent sessions execute Stage 1 → answer a
  question if raised → approve analysis → verify SRS file on disk → pause/resume → report
  honestly which stages ran for real. Browser: all routes render, no console errors,
  upload works, directory picker works, approvals decide works, theme toggle works.

## 9. Rules for all implementation work
- No new tables/columns; no new frontend dependencies; no mock data anywhere in shipped UI.
- Existing endpoints keep their response shapes (extend additively only).
- Every state change writes an `ActivityEvent` + audit where the audit service is already used.
- Windows-first (paths, PowerShell), Python 3.14, Node 24.
