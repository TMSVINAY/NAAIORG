# Milestone 1 — Database Design

SQLite via SQLAlchemy 2.x (`data/orchestrator.db`), WAL mode, `foreign_keys=ON`, `busy_timeout=5000`.
IDs are prefixed ULID-like strings (`agt_…`, `tsk_…`) for readable logs. All timestamps UTC ms.

## Entity-relationship overview

```
departments 1─* agents
projects 1─* project_documents
projects 1─* tasks ─* task_dependencies (task_id → depends_on_task_id)
tasks 1─* task_executions *─1 agents
tasks 1─* task_deliverables
projects 1─* approvals 1─* approval_events
projects 1─* activity_events *─1 agents
projects 1─* communications
org 1─* audit_log
settings (key/value)
```

## Tables

### `departments`
`id, key(unique), name, mission, manager_agent_id, responsibilities(json), created_at`

### `agents`
`id, agent_key(unique, = OpenCode agent id), name, department_id, designation, role_description,
responsibilities(json), assigned_tools(json), permission_rules(json), reporting_manager_agent_id,
model_tier, model_id, steps_limit, status(idle|working|blocked|error|offline),
current_task_id, session_id, completed_task_count, deliverables(json), last_action, next_action,
last_activity_at, config_hash, created_at, updated_at`

### `projects`
`id, name, slug(unique), description, priority, status(phase enum), requirement_doc_path,
requirement_doc_uploaded_name, requirement_doc_hash, workspace_path, current_phase,
phase_started_at, progress_pct, paused_at, created_at, updated_at`

### `project_documents`
`id, project_id, kind(requirement|prd|frd|user_stories|backlog|architecture|db_design|api_spec|
ui_spec|tech_plan|test_strategy|test_report|security_report|deployment|release_notes|delivery|
readme|install|config_guide|user_manual|troubleshooting|other), title, path, produced_by_agent_id,
phase, version, status(draft|approved|superseded), checksum, created_at`

### `tasks`
`id, project_id, task_key(unique per project, e.g. AUTH-102), title, description, type(requirement|
architecture|development|testing|security|devops|documentation|release|management),
department_id, assigned_agent_id, reporting_agent_id, status(enum in 02 doc), priority,
definition_of_done, phase, depends_on(json list of task ids), blocked_reason,
attempt_count, max_attempts, due_at, created_at, updated_at, started_at, completed_at`

### `task_dependencies`
`id, task_id, depends_on_task_id, kind(finish_to_start|review|approval), created_at`
(enables `/dependencies` DAG endpoint; `depends_on` json is denormalized for fast reads)

### `task_executions` — **duplicate-prevention core**
`id, task_id, agent_id, session_id, status(running|succeeded|failed|interrupted|rejected_duplicate),
attempt, locked_at, heartbeat_at, finished_at, error, log_path, started_step_count`
Partial unique index: `CREATE UNIQUE INDEX ux_running_task ON task_executions(task_id)
WHERE status='running'` → a second dispatch raises `IntegrityError` → API `409`.

### `task_deliverables`
`id, task_id, project_id, kind, title, path, summary, files_changed(json), tests_executed(json),
test_results(json), known_limitations, produced_at`

### `activity_events`
`id, seq(integer, monotonic), project_id, agent_id, task_id, department_id, type(OpenCode event type |
orchestrator type), summary, payload(json), created_at`
Indexed by `(project_id, seq)` and `(created_at)`. This is the single source for live feeds and
agent "current activity / last action".

### `approvals`
`id, project_id, kind(analysis|architecture|scope_change|security_exception|milestone|
production_deploy|permission|question), title, body, requested_by_agent_id, payload(json),
documents(json), status(pending|approved|rejected|escalated|cancelled), decision, decided_by,
decision_comment, created_at, decided_at, due_at`

### `approval_events`
`id, approval_id, action(requested|commented|approved|rejected|escalated), actor, comment, created_at`

### `agent_questions`
`id, project_id, agent_id, task_id, question, context, status(open|answered), answer, answered_by,
created_at, answered_at` → "If essential information is missing, request clarification from the CEO."

### `communications`
`id, project_id, from_agent_id, to_agent_id, task_id, channel(task_dependency|handoff|escalation),
message, attachments(json), created_at` → cross-agent messages in §8 of execution architecture.

### `defects`
`id, project_id, defect_key, title, severity(critical|high|medium|low), steps_to_reproduce,
expected, actual, reported_by_agent_id, assigned_agent_id, status(open|in_progress|fixed|
retest|closed|rejected), fix_task_id, closed_at, created_at` → QA ↔ Engineering loop.

### `approvals`-adjacent `settings`
`key, value(json), updated_at, updated_by` — model tiers, `steps` defaults, `max_task_retries`,
`permission_ask_timeout_s`, workspace root, logging level, approval-required phase list.
Secrets stored as `{"configured": true}` markers only, never values.

### `audit_log`
`id, ts, actor_type(human|agent|system), actor_id, action, entity_type, entity_id, before(json),
after(json), request_id, ip`

## Key invariants enforced in SQL/code

1. One `running` execution per task (partial unique index).
2. A task cannot complete unless every `task_dependencies` row is `completed`.
3. A project cannot leave `awaiting_*_approval` without an `approvals` row `status='approved'`.
4. `release` gate: no `defects` with `severity in (critical,high) AND status != closed`,
   no `approvals` of kind `security_exception` pending, all mandatory `project_documents` present.
5. Agents only reach `completed_task_count += 1` through an execution with `status='succeeded'`.

## Workspace filesystem layout (parallel to DB)

```
workspace/projects/<slug>/
  AGENTS.md  shared/decisions.md  shared/status.md
  requirements/  product-management/  architecture/  design/
  frontend/  backend/  database/  testing/  security/
  devops/  documentation/  reports/  logs/  releases/
```
`project_documents.path` stores workspace-relative paths; the API refuses any path outside
`WORKSPACE_ROOT` (see 07).
