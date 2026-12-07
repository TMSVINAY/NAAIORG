# Milestone 1 — Agent Execution Architecture

Goal: **real OpenCode execution**, with durable organization state owned by the orchestrator.

## 1. Why an orchestrator is required

OpenCode v2.2.0 does not provide persistent autonomous workers. An agent definition is a prompt +
permissions + model preference; work only happens when a session receives a prompt. Subagents run in
child sessions that end when idle. Therefore:

- **OpenCode = execution engine** (models, tools, permissions, sessions, logs).
- **Orchestrator (FastAPI) = the organization** (roles, tasks, dependencies, approvals, audit, memory).

## 2. Components

```
┌────────────── Dashboard (React/Vite) ──────────────┐
│ 10 screens · SSE live feed · approval actions       │
└───────────────┬────────────────────────────────────┘
                │ REST + SSE (localhost)
┌───────────────▼────────────────────────────────────┐
│ Orchestrator API (FastAPI)                          │
│  org/ │ projects/ │ tasks/ │ approvals/ │ activity/  │
├─────────────────────────────────────────────────────┤
│ Lifecycle engine   Task engine   Approval engine     │
│ (phase state machine, gate checks)                  │
│ (DAG deps, ownership, exec lock, retry)             │
│ (CEO gates, OpenCode permission replies)            │
├─────────────────────────────────────────────────────┤
│ Event bridge ── subscribes GET /api/event (SSE)     │
│ Execution client ── session create/prompt/wait      │
└───────────────┬────────────────────────────────────┘
                │ HTTP + Basic auth (service.json)
┌───────────────▼────────────────────────────────────┐
│ OpenCode service :28894                             │
│ .opencode/agents/*.md (33 org agents)              │
│ sessions run with cwd = workspace/projects/<slug>   │
└────────────────────────────────────────────────────┘
```

## 3. Agent definitions

Each org agent is a Markdown file, e.g. `.opencode/agents/backend-developer.md`:

```yaml
---
description: Develops backend APIs and business logic within backend/ only
mode: all
model: opencode/<free worker model>
steps: 40
color: "#3b82f6"
permissions:
  - { action: "*", resource: "*", effect: deny }
  - { action: read, resource: "*", effect: allow }
  - { action: glob, resource: "*", effect: allow }
  - { action: grep, resource: "*", effect: allow }
  - { action: edit, resource: backend/**, effect: allow }
  - { action: edit, resource: shared/**, effect: allow }
  - { action: shell, resource: "python *", effect: allow }
  - { action: shell, resource: "node *", effect: allow }
  - { action: shell, resource: "git status *", effect: allow }
  - { action: external_directory, resource: "*", effect: deny }
  - { action: webfetch, resource: "*", effect: deny }
  - { action: subagent, resource: "*", effect: deny }
---
<System prompt: identity, department, reporting manager, responsibilities,
prohibited work, dependencies, definition of done, output report format.>
```

`mode: all` lets the orchestrator select the agent directly as the session agent (no parent session is
needed). `steps:` is the per-turn execution limit (config-level execution limit requirement).

Because agent config reloads live, the orchestrator can regenerate agent files from DB settings
(model, steps, permissions) via `POST /api/location/reload`.

## 4. Task → execution mapping

One **execution attempt** = one OpenCode session turn.

1. Task engine picks a runnable task (status `assigned`, all dependencies `completed`, no lock).
2. `POST /api/session { title, agent: <agent_id>, subpath/metadata }` scoped to the project workspace.
3. `POST /api/session/{id}/prompt` with a **context packet** containing only what that agent needs:
   - identity brief (from its Markdown system prompt — already applied)
   - project + phase + task id/title/description/definition-of-done
   - read-only references (approved requirement doc path, architecture docs, API contracts)
   - its department's folder scope + prohibited folders
4. Execution lock: `task_executions` row with `owner_agent`, `session_id`, `locked_at`, `heartbeat_at`.
   A second attempt on a locked task is rejected (`409 duplicate execution`).
5. Wait for `session.idle` / `session.execution.succeeded|failed` via the event bridge, then read
   `GET /api/session/{id}/message` to capture the final report.
6. Parse the structured report (files changed, summary, tests, results, limitations) → task deliverable.
7. Unlock, update task status, emit activity, notify the reporting manager.

## 5. Event bridge (source of all "live activity")

Single authenticated SSE connection to `GET /api/event`. For each event we persist an `activity_events`
row (`seq`, `type`, `session_id`, `agent_id`, `task_id`, `project_id`, `summary`, `payload`, `created_at`)
and forward a compacted form to the dashboard over its own SSE endpoint.

Mapping examples (real events only):

| OpenCode event | Dashboard line |
| --- | --- |
| `session.created` | `<Agent> started execution for <TASK-ID>` |
| `session.tool.called` | `<Agent> executed <tool>: <target>` |
| `session.execution.succeeded` | `<Agent> completed <TASK-ID>` |
| `session.execution.failed` | `<Agent> failed on <TASK-ID>` |
| `permission.asked` | `<Agent> requests approval: <action> <resource>` |

Reconnect with backoff; on reconnect, replay from the last persisted `seq`.

## 6. Failure handling

| Condition | Behaviour |
| --- | --- |
| `session.execution.failed` | store failure + full session log path, mark attempt failed, notify manager |
| Retryable, attempts < retry limit | retry with same task owner, exponential backoff, recorded attempt # |
| Attempts exhausted | task → `failed`, agent → `error`, escalation row for Chief AI Officer → CEO |
| Session busy (`SessionBusyError`) | wait and re-poll; never start a second run on that session |
| Permission `ask` unanswered > timeout | surface in Approval Center; if still unanswered, `reject` and mark task `blocked` |
| Agent writes outside scope | denied by OpenCode permissions; the denial is recorded as a failed tool event |
| Orchestrator restart | on boot, reconcile: any task with an open lock is re-checked against live sessions; orphaned locks released |

## 7. Duplicate prevention & ownership

- `task_executions.status ∈ {running, succeeded, failed}`; a task can have at most one `running` row
  (DB unique partial index). All state changes go through a transaction with `BEGIN IMMEDIATE`.
- Only the owner agent of a running execution may append to that task.

## 8. Shared project memory

- `workspace/projects/<slug>/AGENTS.md` — project constitution (product, phases, conventions, file map).
- `shared/decisions.md`, `shared/status.md` — rolling context each agent reads before working.
- Each agent's prompt packet is assembled by the orchestrator (context minimization), so agents do not
  scan the whole repo to learn their job.

## 9. Audit trail

Every orchestration action writes `audit_log(actor, action, entity, before, after, request_id)`:
task assignment, status change, approval decision, retry, escalation, permission reply, file deletion
attempts. Session transcripts are additionally retrievable from OpenCode
(`GET /api/session/{id}/message`, `.../log`), and session IDs are stored on the task execution row.
