# Phase 3 — Technical design: durable execution, agent reliability and recovery

Status: **design only, revision 2**. No application code, model, migration, test or
configuration was changed. Nothing was staged or committed. Implementation waits for explicit
authorization.

Revision 2 applies the user's architectural requirements A–E (sections 7, 8, 11, 13, 14) and
resolves the five open decisions from revision 1 (section 20). Where revision 1 and revision 2
disagree, revision 2 wins. The main change: an orphan session is **re-attached and monitored**,
not interrupted on sight.

Baseline: branch `dev`, HEAD `f98084c`, migration head `b3d7e1a9c5f2`.
Phase 2 is implemented and verified (see `docs/implementation/phase-2-report.md`).

---

## 1. Scope, rules and boundaries

### 1.1 What Phase 3 must deliver

1. Durable execution state that survives a backend restart.
2. Agent health monitoring that separates "slow" from "stuck".
3. Bounded automatic recovery, retry and reassignment.
4. Checkpoint and resume, so a restart does not restart a whole stage.
5. Scheduling with dependencies, ordering, concurrency limits and file-conflict safety.
6. One consistent execution lifecycle with no illegal terminal states.
7. Real token and cost monitoring, with idempotent persistence and budgets.
8. A database/concurrency review that keeps SQLite, or states a measured reason to leave it.

### 1.2 Rules this design obeys

- The user starts each of the eight major stages. Agents work autonomously inside a stage.
  Phase 3 does not touch `_advance_project()` / `_advance_stage()`. No recovery path may
  advance a stage. A regression test asserts that.
- The Phase 2 permission broker and the default-deny policy are preserved. No recovery
  feature may add a write allow, relax a scope, or skip the workspace guard.
- No discussion centre, approval centre or new human gate. Budget exhaustion pauses
  *dispatch*; it does not ask a human for permission.
- The organisation stays at 15 active agents. No new agent.
- Existing data, history and retired rows are preserved. All schema changes are additive.

### 1.3 Out of scope

- Manual stage-start endpoint (Phase 5).
- Repository-first requirements and upload removal (Phase 7).
- New screens (Phase 8). Phase 3 adds API endpoints and worker behaviour only.
- Multi-process workers, Redis, Celery, a message broker. Section 12 gives the measured
  reason this is not needed yet.

---

## 2. Verified current behaviour (code facts, not documentation)

I read the code before writing this design. The following facts are the starting point.
Each one is a limitation Phase 3 must fix.

### 2.1 Orchestration state is entirely in memory

`backend/app/orchestrator/service.py` keeps:

| Registry | Contents | Lost on restart |
| --- | --- | --- |
| `_sessions` | sessionID → task, project, agent, execution, workspace, grants | yes |
| `_waiters` | sessionID → asyncio future | yes |
| `_agent_runs` | agent id → running count | yes |
| `_busy_agents` | set of busy agent ids | yes |
| `_scheduled_tasks` | tasks already handed to a session | yes |
| `_file_snapshots` | sessionID → pre-session workspace hash/content map | **yes** |
| `_rr_cursor` | fairness rotation | yes |
| `_last_action_written` | write throttle | yes |

The database holds `tasks`, `task_executions`, `file_claims`, `agents`, but nothing that
says *which process owns which session and what it was doing*.

**Consequence 1 — lost guard.** `_file_snapshots` holds the only pre-session image. After a
crash, `verify_and_recover()` has no `before` map, so an unauthorised change made by an
orphaned session is never detected, restored or quarantined. The Phase 2 guard silently
degrades to nothing across a restart.

**Consequence 2 — no ownership.** Nothing prevents a second backend process from
dispatching the same task.

### 2.2 Boot recovery does not look at the OpenCode server

`recover_on_boot()` marks every `task_executions.status == "running"` row as `interrupted`,
puts the task back to `backlog`, and clears the agent. It never asks the server whether the
session is still alive, still working, or already finished.

So after a restart:

- A **still-running** OpenCode session keeps running. It keeps spending tokens and writing
  files. The task is simultaneously re-dispatched to a new session → **duplicate work and
  file contention**.
- The only accidental brake is the permission broker: an event for an unknown session is
  answered `reject` (`_handle_permission_event`), so an orphan dies at its first permission
  request. A session that needs no permission keeps running.
- A session that had **already finished successfully** before the crash is thrown away. Its
  report exists in the server message history (`GET /api/session/{id}/message`, already used
  by `_final_text`), but nothing reads it. Full work is redone.

### 2.3 One hard 30-minute wall clock

`PROMPT_TIMEOUT_S = 1800` is used for the client timeout and for
`asyncio.wait_for(asyncio.shield(fut))`. The wait ends at 30 minutes no matter how much
progress the session is making. A healthy long task (large test suite, many files) is
killed and retried from zero.

`settings.permission_ask_timeout_s` is declared and seeded (`backend/app/config.py`,
`backend/app/org/seed.py`) but **never enforced** anywhere.

### 2.4 Heartbeats measure traffic, not progress

`_handle_oc_event()` writes `exe.heartbeat_at = now_ms()` for every event of the session.
No event → no heartbeat, even if the model is legitimately working. `session.tool.called`
only updates `agent.last_action` (throttled to 2 s); it is not recorded as progress.

`_watchdog_stale_executions()` then treats "no DB heartbeat for 20 minutes" as stale, but
skips any execution whose session id is still in `_sessions`. Net effect: the watchdog
mostly catches rows left from a crash, and the live-session case is covered only by the
30-minute wall clock.

### 2.5 Retry accounting is stored in free text

`_fail()`, `_fail_db()` and `_recover_tasks()` keep counters by regex over
`tasks.blocked_reason`: `[auto-reassign:n]`, `[auto-restart:n]`, `[auto-transient:n]`,
`[auto-ratelimit:n]`. `_tag_count` / `_set_tag` strip and rewrite that text.

Problems: the counter is not a column, so it cannot be indexed, filtered or reported; every
writer must remember the tag name; `_recover_tasks()` and `_raise_top_recovery()` strip tags
with different regexes; `attempt_count` is reset to 0 on reassign, so "how many times did
this fail in total" is unrecoverable.

### 2.6 Duplicate-dispatch protection has a gap

The guard is the partial unique index `uq_running_exec` on
`task_executions(task_id) WHERE status = 'running'`, plus `_scheduled_tasks`, plus the
pre-check in `claim_execution()`.

But `_execute()` **creates the OpenCode session first** and claims the execution second.
If the claim raises (another attempt won the race), the session already exists and is never
prompted and never deleted → an orphan session. The claim also cannot stop a second process
whose in-memory `_scheduled_tasks` is empty.

### 2.7 Scheduling is recomputed from scratch every 1.5 s

`_tick()` calls the stage driver, the watchdog, stale-agent cleanup, question resolution,
task recovery, stall recovery and a claim sweep — each with its own `db_session()` and its
own full table scans — then `_dispatch()`, which loads all live projects, all agents, and
calls `ready_tasks()` (which loads all tasks of the project and re-runs
`dependencies_done()` per task) inside a per-project loop. `_scope_conflict()` then queries
`Task` twice per other running task, inside a triple loop.

Capacity is `max_concurrent_executions - sum(_agent_runs.values())`, an in-memory number that
is wrong after a restart (it restarts at 0 while rows still say `running`).

`task_dependencies` is the real edge table, but `tasks.depends_on` is a second, unsynchronised
JSON copy. Cycles are only broken after the fact in `_break_circular_dependencies()`.

### 2.8 File claims have no unique constraint

`claim_path()` does read-then-insert: `claim_holder()` then `db.add(FileClaim(...))`.
There is no unique index for `(project_id, path) WHERE released_at IS NULL`. Two concurrent
inserts (two tasks in one process, or two processes) can both succeed. The Phase 2 tests do
not cover the race because the orchestrator is single-threaded.

### 2.9 Token usage is discarded

`_extract_usage()` looks for `inputTokens`, `promptTokens`, `tokensIn`, … The real payload
uses `data.tokens.input` / `data.tokens.output`, so nothing matches and
`task_executions.tokens_in/tokens_out/cost_usd` stay `NULL`. This is the known Phase 2
telemetry gap. Even when it matches, the code **overwrites** the column with the latest
value, so a cumulative event and a per-turn event cannot both be stored correctly.

Section 11 gives the verified schema and the corrected mapping.

---

## 3. Required-capability map

| Requirement | Where it is designed |
| --- | --- |
| Durable execution state | §5, §6 |
| Recovery after restart | §7 |
| Server reconciliation and session re-attach | §7.2, §7.4 |
| Server unavailable during recovery | §7.5 |
| Ownership transfer between processes | §7.6 |
| Resolved decision table | §20 |
| Health monitoring, slow vs stuck | §8 |
| Combined progress model and loop ladder | §8.1, §8.6 |
| Checkpoint contents, atomic write, integrity | §10.1, §10.2 |
| Budget scope, overlap and isolation | §11.4, §11.4.1 |
| Multi-worker safety | §7.7 |
| Final safety confirmation | §21 |
| Remaining unresolved risks | §22 |
| Automatic recovery, bounded retry, reassignment | §9 |
| Checkpoint and resume | §10 |
| Dependencies, ordering, concurrency, file conflicts, load balance | §4, §10.5 |
| Lifecycle and terminal states | §4.3 |
| Cancellation, timeout, interruption | §4.4, §8.3 |
| Token and cost monitoring, budgets | §11 |
| SQLite and concurrency review | §12 |
| No permission bypass | §13 |
| Race conditions and duplicate dispatch | §14 |
| Test matrix | §16 |
| Implementation breakdown | §17 |

---

## 4. Design overview

### 4.1 One rule for all state

> The database is the source of truth. In-memory registries are a cache that must be
> rebuildable from the database at any moment.

Every registry in §2.1 gets a database representation:

| Registry | Database representation |
| --- | --- |
| `_sessions` | `task_executions` row: `session_id`, `state`, `project_id`, `task_id`, `agent_id`, `workspace_path`, `grants` (from task) |
| `_waiters` | `task_executions.deadline_at` + `last_progress_at`; the waiter is re-created on demand |
| `_agent_runs` | `count(task_executions WHERE agent_id = ? AND state IN active)` |
| `_busy_agents` | the same count > 0 |
| `_scheduled_tasks` | `task_executions` row in `dispatching`/`running` state (unique index) |
| `_file_snapshots` | `task_checkpoints` rows on disk + manifest |
| `_rr_cursor` | derivable; the persisted `queued_at` gives the same fairness |

The in-memory dicts stay, as a fast path, but every decision must be valid when a dict is
empty (that is exactly the post-restart situation). A startup self-check rebuilds the dicts
from rows in an active state.

### 4.2 One dispatcher at a time (lease)

New table `orchestrator_leases` with a single logical row `id = 'dispatcher'`.

- On start, the orchestrator tries to take the lease: insert, or update when
  `expires_at < now`.
- The main loop renews the lease every 15 s with `expires_at = now + 60 s`.
- A process that cannot take the lease starts the API but **does not dispatch**, does not
  reconcile, and logs one clear error. `GET /health` reports `dispatcher: "standby"`.
- On graceful shutdown the lease is released.

This is the primary defence against duplicate dispatch. It costs one row and one UPDATE per
15 s. It is not a distributed lock service and it does not need one.

### 4.3 Execution lifecycle (state machine)

Task status stays the coarse, UI-facing value (`backlog`, `assigned`, `in_progress`,
`blocked`, `completed`, `failed`, `cancelled`). The **execution** gets the fine-grained
state. This keeps the current API and frontend valid.

States (the user's list, plus one necessary intermediate):

| State | Meaning | Terminal |
| --- | --- | --- |
| `pending` | row created, no session yet | no |
| `queued` | dependencies satisfied, waiting for capacity or backoff expiry | no |
| `dispatching` | this process owns the right to create the session | no |
| `running` | session created and prompt accepted | no |
| `waiting` | blocked on something external (`wait_kind`: `permission`, `capacity`, `vendor`) | no |
| `retrying` | attempt ended, backoff scheduled | no |
| `completed` | terminal success | **yes** |
| `failed` | terminal failure, recovery exhausted | **yes** |
| `cancelled` | terminal, stopped by the user or by emergency stop | **yes** |

`dispatching` is the only addition. It exists because a session id can be created while the
row is not yet `running`; without it, a crash between "session created" and "prompt sent"
leaves a session the system does not admit owning.

**All transitions go through one function:**

```python
def transition(db, execution, to_state, *, reason_code, actor="orchestrator", detail=None) -> None
```

It checks the transition against `ALLOWED_TRANSITIONS`, writes the execution columns, inserts
one `task_state_transitions` row, and updates the coarse `Task.status` through an explicit
map. An unknown or illegal transition raises `IllegalTransition`; the caller must not swallow
it. A refused transition is itself recorded with `actor="guard"` and `reason_code="illegal"`.

```mermaid
stateDiagram-v2
    [*] --> pending: claim_execution (row committed before session)
    pending --> queued: dependencies satisfied
    queued --> dispatching: scheduler takes the task (lease held)
    dispatching --> running: session created + prompt accepted
    dispatching --> retrying: session create failed / crash recovered
    running --> waiting: permission.asked
    waiting --> running: permission replied (once or reject)
    waiting --> retrying: permission ask timeout
    running --> completed: DONE report + verification + guard clean
    running --> retrying: recoverable error, backoff scheduled
    running --> failed: non-recoverable error, or recovery budget exhausted
    running --> cancelled: cancel requested / emergency stop
    queued --> cancelled: cancel requested
    waiting --> cancelled: cancel requested
    retrying --> queued: backoff elapsed, dependencies still satisfied
    retrying --> failed: retry budget exhausted
    completed --> [*]
    failed --> [*]
    cancelled --> [*]
```

Terminal states are final for that execution row. A re-run is always a **new execution row**
with `attempt = previous + 1`. Nothing edits a finished row except the reconciled fields
(`reconciled_at`, `reconcile_state`).

### 4.4 Illegal terminal states we must prevent

| Bad state | How the design prevents it |
| --- | --- |
| Two `running` executions for one task | unique partial index on active states + row-committed-before-session |
| `running` row with no session after 60 s | reconciler: `dispatching` + no `session_id` → `retrying` |
| Task `in_progress` after restart | reconciliation always ends every active row in a decided state |
| Execution `completed` while task is `blocked` | transitions write task status in the same transaction |
| Task `completed` twice | `completed` is terminal; `complete_execution()` refuses a non-active row |
| Execution `failed` but agent still `working` | transition to a terminal state clears the agent only when its active count is 0 |
| Cancelled task later resumed by a retry tick | `cancelled` is terminal; recovery filters on active states only |
| Two agents write one path | existing claims + new partial unique index (§12.3) |

---

## 5. Database schema change proposal

One Alembic revision, `down_revision = "b3d7e1a9c5f2"`. All changes are additive. No
`create_all()`. Every new table has a `downgrade()` that drops exactly what `upgrade()`
created.

### 5.1 `task_executions` — new columns (durable state)

| Column | Type | Default | Purpose |
| --- | --- | --- | --- |
| `state` | String(20) | backfilled `running`/`succeeded`/`failed`/`interrupted` → see 5.7 | fine state |
| `state_changed_at` | Integer | now | for stuck detection |
| `deadline_at` | Integer | null | absolute session deadline |
| `last_progress_at` | Integer | null | last *progress* signal, not traffic |
| `progress_count` | Integer | 0 | tool calls / messages observed |
| `instance_id` | String(60) | null | which process owns it |
| `reconcile_state` | String(30) | null | `unresolved`, `attached`, `verified_finished`, `verified_failed`, `resumed`, `restarted`, `gone` |
| `reconciled_at` | Integer | null | when reconciliation last decided |
| `reconcile_attempts` | Integer | 0 | bounded retries for an unresolved row |
| `next_reconcile_at` | Integer | null | backoff for the next reconciliation try |
| `ownership_epoch` | Integer | 0 | compare-and-set guard for ownership transfer (§7.6) |
| `checkpoint_id` | String(40) | null | last valid checkpoint |
| `cancel_requested_at` | Integer | null | cancellation requested |
| `cancel_reason` | String(120) | null | why |
| `last_progress_kind` | String(30) | null | strongest progress signal seen (§8.1) |
| `loop_signature` | String(64) | null | hash of the repeated action, for loop detection |
| `loop_count` | Integer | 0 | repeat count of the same signature |
| `progress_score` | Integer | 0 | weighted progress in the current window |
| `session_message_count` | Integer | null | last observed message count, for probing |
| `last_message_id` | String(80) | null | newest assistant message id |
| `terminal_event` | String(60) | null | terminal SSE event recorded when it arrived |
| `terminal_event_at` | Integer | null | when that event arrived |
| `checkpoint_state` | String(20) | null | `none`, `writing`, `complete`, `invalid` (§10.2) |

Keep `status` for one phase (dual write) so every current reader, the metrics router and the
frontend keep working. `state` is authoritative for the orchestrator.

### 5.2 `task_state_transitions` (new, append-only)

```
id TEXT PK
task_id TEXT NOT NULL FK tasks(id) ON DELETE CASCADE
execution_id TEXT NULL FK task_executions(id) ON DELETE SET NULL
project_id TEXT NULL
from_state TEXT NULL
to_state TEXT NOT NULL
reason_code TEXT NOT NULL DEFAULT ''
actor TEXT NOT NULL DEFAULT 'orchestrator'
detail TEXT NOT NULL DEFAULT '{}'      -- JSON, capped 2 KB
created_at INTEGER NOT NULL
INDEX (task_id, created_at)
INDEX (execution_id, created_at)
INDEX (project_id, created_at)
```

This is the execution history the requirement asks for ("preserve previous execution history
and failure reasons") and the evidence for every terminal state.

### 5.3 `task_checkpoints` (new)

```
id TEXT PK
task_id TEXT NOT NULL FK tasks(id) ON DELETE CASCADE
execution_id TEXT NULL FK task_executions(id) ON DELETE SET NULL
project_id TEXT NOT NULL
seq INTEGER NOT NULL
kind TEXT NOT NULL                      -- pre_session | post_task | resume
manifest_sha256 TEXT NOT NULL
manifest_path TEXT NOT NULL             -- data/checkpoints/<execution>/<seq>.json
file_count INTEGER NOT NULL DEFAULT 0
total_bytes INTEGER NOT NULL DEFAULT 0
workspace_path TEXT NOT NULL
created_at INTEGER NOT NULL
invalidated_at INTEGER NULL
invalid_reason TEXT NULL
UNIQUE (execution_id, seq)
INDEX (task_id, created_at)
```

The manifest is a JSON file on disk: `[{path, sha256, size, blob}]`, where `blob` is present
only for files under the size cap. Content is copied to
`data/checkpoints/<execution_id>/<seq>/<path>` — outside the project workspace, so a
checkpoint can never be mistaken for a deliverable and can never be written by an agent.

### 5.4 `usage_events` and `usage_totals` (new)

```
usage_events
  id TEXT PK
  dedupe_key TEXT NOT NULL UNIQUE
  execution_id TEXT NULL, session_id TEXT NULL, project_id TEXT NULL,
  task_id TEXT NULL, agent_id TEXT NULL, model TEXT NULL
  kind TEXT NOT NULL                    -- session_updated | session_recorded
  tokens_input INTEGER DEFAULT 0
  tokens_output INTEGER DEFAULT 0
  tokens_reasoning INTEGER DEFAULT 0
  cache_read INTEGER DEFAULT 0
  cache_write INTEGER DEFAULT 0
  cost_usd REAL DEFAULT 0
  cumulative INTEGER NOT NULL DEFAULT 1
  source_title TEXT NULL
  observed_at INTEGER NOT NULL
  raw TEXT NULL                          -- trimmed payload, 1 KB cap
  INDEX (project_id, observed_at), (task_id), (agent_id, observed_at), (session_id)

usage_totals                              -- one row per session, idempotent by key
  session_id TEXT PK
  execution_id, project_id, task_id, agent_id, model
  tokens_input, tokens_output, tokens_reasoning, cache_read, cache_write INTEGER
  cost_usd REAL
  first_seen_at, last_event_at INTEGER
  INDEX (project_id), (task_id), (agent_id), (execution_id)
```

### 5.5 `usage_budgets` (new)

```
id TEXT PK
scope_type TEXT NOT NULL          -- organisation | project | phase | task | agent
scope_id TEXT NULL                -- project id, phase key, task id, agent id
period TEXT NOT NULL DEFAULT 'project'   -- project | stage | day | execution
token_limit INTEGER NULL
cost_limit_usd REAL NULL
warn_pct INTEGER NOT NULL DEFAULT 80
action TEXT NOT NULL DEFAULT 'warn'      -- warn | hold
enabled INTEGER NOT NULL DEFAULT 1
state TEXT NOT NULL DEFAULT 'active'     -- active | warning | held
held_at INTEGER NULL
held_reason TEXT NULL
resumed_at INTEGER NULL
resumed_by TEXT NULL
created_at, updated_at INTEGER
UNIQUE (scope_type, scope_id, period)
```

### 5.6 `orchestrator_leases` (new)

```
id TEXT PK                    -- constant 'dispatcher'
instance_id TEXT NOT NULL
host TEXT NOT NULL
pid INTEGER NOT NULL
started_at, heartbeat_at, expires_at INTEGER NOT NULL
status TEXT NOT NULL DEFAULT 'active'   -- active | released
```

### 5.7 Small additive columns elsewhere

| Table | Column | Default | Purpose |
| --- | --- | --- | --- |
| `tasks` | `retry_count` | 0 | structured retry counter |
| `tasks` | `reassign_count` | 0 | structured reassignment counter |
| `tasks` | `last_error_code` | null | `rate_limit`, `transient`, `timeout`, `permission`, `no_report`, `vendor_error` |
| `tasks` | `last_error_detail` | null | capped reason text |
| `tasks` | `queued_at` | null | fairness + queue-wait measurement |
| `agents` | `health` | `'unknown'` | `healthy`, `slow`, `unresponsive`, `cooldown` |
| `agents` | `failure_streak` | 0 | consecutive failed executions |
| `agents` | `cooldown_until` | null | stop assigning after repeated failure |
| `agents` | `last_heartbeat_at` | null | liveness of the agent's sessions |
| `projects` | `max_concurrent_tasks` | 3 | per-project fan-out |
| `projects` | `tokens_used`, `cost_used_usd` | null | cheap rollup for the UI |

### 5.8 Data migration inside the same revision

1. `state` backfill:
   - `status='running'` → `state='running'`
   - `status='succeeded'` → `completed`
   - `status='failed'` → `failed`
   - `status='interrupted'` → `failed` with `reason_code='legacy_interrupted'`
   - `status='rejected_duplicate'` → `cancelled`
   - Leave `state_changed_at` = `COALESCE(finished_at, updated_at, created_at)`.
2. `retry_count` / `reassign_count`: parse the legacy `[auto-*:n]` tags once, write the
   numbers to the columns, and **keep the text unchanged** (it is history). New code reads
   the columns.
3. `file_claims` de-duplication before the new unique index (see 12.3): keep the oldest live
   claim per `(project_id, path)`, release the others with `release_reason='migration_dedupe'`.
   The migration must report how many claims it released; if the count is unexpected, stop and
   report rather than guess.
4. No row is deleted. No column is renamed or dropped.

### 5.9 Index changes

```
CREATE UNIQUE INDEX uq_active_exec ON task_executions(task_id)
  WHERE state IN ('dispatching','running','waiting');
CREATE UNIQUE INDEX uq_live_claim ON file_claims(project_id, path)
  WHERE released_at IS NULL;
```

`uq_running_exec` (on `status='running'`) stays until dual-write of `status` ends, so a
rollback keeps its guard. Creating `uq_live_claim` is the one risky step: SQLite refuses the
index if duplicate live claims exist, so the migration cleans them first and aborts loudly
if the cleanup fails.

---

## 6. Durable execution state: the write path

The current order in `_execute()` is: create session → claim execution → prompt. Change it to:

```
1. transition(task, queued -> dispatching)           # short txn
2. exe = claim_execution(db, task, agent, None)      # row committed, no session id yet
   -> IntegrityError means another attempt owns the task: stop, create nothing
3. save pre-session checkpoint (manifest + blobs), write checkpoint_id
4. session = await oc.create_session(...)
5. transition(dispatching -> running, session_id=session["id"], instance_id=...)
6. register waiter, start progress watcher
7. await oc.prompt(...)                              # only after 5 is committed
```

If the process dies between 4 and 5, the reconciler finds a `dispatching` row with no session
id but with a `checkpoint_id`. It cannot know whether a session was created. It therefore
leaves the row active with `reconcile_state='unresolved'`, holds dispatch for that task, and
retries on its backoff (§7.5). It never assumes nothing happened, and it never creates a second
session while the row is undecided. The window is milliseconds, and the cost of being wrong is
one unused session, not corrupted state.

Step 2 must commit before step 4. Claiming before creating reverses today's order and is the
single most important change for duplicate prevention.

---

## 7. Restart recovery and server reconciliation

### 7.1 Boot sequence (ordered, each step committed)

```
init_db()                      # Alembic, as today
seed_organization()            # as today
take_lease()                   # or standby, no dispatch
reconcile_active_executions()  # §7.2: re-attach, verify, or mark unresolved
rebuild_runtime_cache()        # §4.1
probe_vendor()                 # §7.5: reachability, not a gate
start loops()                  # §15
write system_state["last_recovery"] = report
```

Reconciliation must finish before dispatch starts, because an active execution that is still
owns its scope. Two different holds exist and they are not the same:

- **Per-task hold.** An execution whose state is `unresolved` keeps its row active. The task
  is not dispatchable, and the scope mutex sees the row as occupying its folders, so no
  overlapping task starts either. New work in other scopes continues.
- **Global dispatch hold.** If the OpenCode server is unreachable (health probe fails), no
  session can be created, so dispatch is held with `system_state["dispatch_hold"] =
  "vendor_unreachable"`. The loop re-probes every 60 s and clears the hold itself.

Neither hold is an approval gate. Neither hold can advance a stage. Both are visible in
`/health` and in the recovery report.

### 7.2 Reconciliation: re-attach, do not kill

Every repair starts from a persisted row. Reconciliation never interrupts a healthy session,
and never creates a second session for one execution. The decision comes from the **actual
server state**, read through the API.

```
for each execution with an active state (pending, queued, dispatching, running, waiting),
        owned by this instance or by a previous boot:

  STEP 0 - ownership claim, one transaction (compare-and-set, §7.6)
    UPDATE task_executions
       SET instance_id = :me, ownership_epoch = ownership_epoch + 1
     WHERE id = :id AND ownership_epoch = :seen
    A zero-row update means another process owns the row: stop, do not touch it.

  STEP 1 - no session id (state = pending or dispatching)
    -> state = retrying, reason "no_session", retry_count += 1.
       Nothing was created, so nothing is orphaned.

  STEP 2 - session id present: ask the server what the session is now
    probe = GET /api/session/{id}/message   (3 tries, 2 s apart)

    (a) RUNNING and progressing
        two probes 20 s apart show new content (message count or part count grew)
        -> RE-ATTACH. State stays running. Rebuild the context, register the waiter and
           the progress watcher (STEP 3). No new execution. No new session. No prompt.

    (b) RUNNING but no new content
        -> still not a failure. Re-attach and let the health rules decide (§8).
           A session is only interrupted by a progress timeout, a hard deadline, or a
           cancel request. Never by boot alone.

    (c) COMPLETED with a complete "=== TASK REPORT ==="
        -> reconcile from history: parse the report, run the normal verification gate and
           the workspace guard, then transition exactly as a live completion would
           (completed / blocked / needs clarification). No new prompt, no new session.

    (d) COMPLETED without a report
        -> state = retrying, reason "no_report". The partial workspace is checkpointed.

    (e) FAILED or INTERRUPTED at the server
        -> recover from a verified checkpoint: the resume decision (§10.3) chooses
           restore_then_resume or restart_clean, then state = retrying.

    (f) NOT FOUND (404)
        -> the session is gone: state = retrying, reason "session_gone",
           reconcile_state = "gone". The checkpoint is the only state left.

    (g) UNREACHABLE (network error, 5xx, auth error, after 3 tries)
        -> leave the row ACTIVE, reconcile_state = "unresolved",
           reconcile_attempts += 1, next_reconcile_at = now + backoff
           (60 s, doubling, cap 15 min).
           DISPATCH IS BLOCKED FOR THIS TASK (§7.5). Never assume a session is dead.

  STEP 3 - monitoring an attached session
    - rebuild the session context from the row: task, project, agent, workspace, grants.
    - register a waiter and a progress watcher, exactly as a fresh run does.
    - renew file claims for the same task; never take a claim from another task.
    - the guard's `before` image is the persisted pre-session checkpoint, not a dict.

  STEP 4 - workspace guard after a recovery decision
    compare the persisted checkpoint with the current workspace and apply the Phase 2 rules
    unchanged (allow / restore / quarantine / third_party_modified). A violation recorded
    after a crash blocks the task exactly as in a normal run.
```

**Authoritative evidence, in priority order.** A session verdict is never guessed. The
evidence is ranked, and a conflict produces `unknown`, not an action.

| Rank | Evidence | Read from | Proves | Limit |
| --- | --- | --- | --- | --- |
| E1 | Recorded terminal event | `task_executions.terminal_event` / `terminal_event_at`, written when the SSE event arrived | the session reached a terminal state, and when | only if the event arrived before the crash |
| E2 | Newest assistant message with a complete `=== TASK REPORT ===` | `GET /api/session/{id}/message` | completion, and the report text | the report is not proof of correctness; the verification gate still runs |
| E3 | Message content and growth across two probes 20 s apart | same | running, and running with progress | a long model turn can look unchanged |
| E4 | Session existence | `200` vs `404` on the same GET | present vs gone | says nothing about state |
| E5 | Usage growth (`session.usage.updated`) on the global stream | SSE | tokens are still being spent | live only; not available after a restart |
| E6 | No evidence at all | — | **unknown** | never read as "not running" |

| Verdict | Evidence combination |
| --- | --- |
| `running` | E4 present **and** (E3 growth **or** E5 growth) |
| `running, quiet` | E4 present, E3 no growth, no terminal event, under the idle budget |
| `completed` | E1 terminal `succeeded`, **or** E2 report with `DONE` |
| `failed` / `interrupted` | E1 terminal `failed`/`interrupted`, **or** a terminal report with `BLOCKED` |
| `gone` | E4 returns 404 and no E1 success is recorded for that session |
| `unavailable` | transport error, 5xx or 401/403 after 3 tries |
| `unknown` | evidence contradicts itself (for example 404 **and** a live terminal event; or two probes disagree on existence; or the payload cannot be parsed) |

**Conflict order.** E1 beats E4 (a completed session may be cleaned up and answer 404). E2
beats "no report". E4 alone never proves `completed`. If any two of E1–E4 disagree, the verdict
is `unknown`.

**`unknown` never permits dispatch.** The rule is the same for all unknown cases: the row stays
active, `reconcile_state='unresolved'`, the task gets a per-task dispatch hold, and the
reconciler retries with backoff. After `ORCH_MAX_UNRESOLVED_RECONCILES` (default 12, about 2
hours with the capped backoff), the row becomes `failed` with
`reason_code="recovery_unresolved"`, the task becomes `blocked`, and the normal CTO decision and
notification path runs. Even then, no dispatch happens on top of an undecided session.

Re-attach works because the event stream is global: `GET /api/event` carries events for every
session on the server. Once the context is rebuilt, the existing `_handle_oc_event()` path
works unchanged, including `permission.asked`.

**The broker must not refuse an attached session.** `_handle_permission_event()` reads the
context from `_sessions`. Phase 3 adds a fallback lookup by `session_id` in the database when
the dict misses. Without it, a re-attached session would be refused on its next write even
though it is legitimate. The fallback returns the same agent key and the same grants; it adds
no permission and bypasses no rule.

**Endpoints used are the ones already verified in Phase 2:**
`GET /api/session/{id}/message`, `POST /api/session/{id}/prompt`,
`POST /api/session/{id}/interrupt`. This design deliberately does **not** depend on a
session-list endpoint: every session the orchestrator created has a row, so reconciliation
never needs to enumerate sessions. A listing endpoint is a diagnostic only and must be
checked against `/openapi.json` before use.

**The two-probe rule.** "Still running" is not enough to re-attach blindly, and "no new
content" is not enough to kill. Two probes 20 s apart separate the three cases the user asked
for: progressing (a), alive but quiet (b), and gone (f). A quiet session is handed to the
health monitor with a full progress budget (§8), not interrupted here.

### 7.3 Restart recovery sequence

```mermaid
sequenceDiagram
    autonumber
    participant P as Process (boot)
    participant L as orchestrator_leases
    participant DB as SQLite
    participant OC as OpenCode server
    participant R as Reconciler
    participant S as Scheduler

    P->>L: INSERT/UPDATE lease where expires_at < now
    L-->>P: lease held (or standby: dispatch stays off)
    P->>DB: SELECT active executions (this boot or a previous boot)
    loop each active execution
        R->>DB: CAS ownership (instance_id, ownership_epoch)
        alt no session id
            R->>DB: state = retrying (no_session)
        else session id present
            R->>OC: GET /api/session/{id}/message (3 tries)
            alt running and progressing
                R->>DB: reconcile_state = attached
                R->>M: rebuild context, waiter, watcher, renew claims
                Note over M,OC: session keeps running.<br/>No second execution. No new prompt.
            else running but quiet
                R->>DB: reconcile_state = attached
                R->>M: monitor with the full progress budget (§8)
            else completed with a report
                R->>DB: verify + guard, then completed / blocked
            else completed without a report
                R->>DB: state = retrying (no_report)
            else failed or interrupted
                R->>DB: load checkpoint, choose resume, state = retrying
            else 404 not found
                R->>DB: state = retrying (session_gone)
            else unreachable
                R->>DB: reconcile_state = unresolved, retry_at = now + backoff
                R->>DB: per-task dispatch hold
            end
        end
    end
    R->>DB: write system_state.last_recovery
    P->>S: start scheduler
    S->>DB: dispatch only rows that are queued/retrying and not held
```

### 7.4 Why this cannot duplicate an active session

1. The execution row is committed in `dispatching` **before** the session is created.
2. Only one process holds the lease, so only one process can enter `dispatching`.
3. The partial unique index makes a second `dispatching`/`running`/`waiting` row for the same
   task impossible, even if two processes tried.
4. Reconciliation never calls `create_session` while an execution row is active. It re-attaches
   (a, b), finishes from history (c), or moves the row to `retrying` (d, e, f, g).
5. Ownership transfer is a compare-and-set on `ownership_epoch`, so exactly one process owns a
   row and therefore exactly one monitor exists per session.
6. `uq_active_exec` is the last line of defence in the database itself.

Re-attach does not loosen this argument. It removes a session creation instead of adding one.

---

### 7.5 If the OpenCode server itself is unavailable

This is the case where a session's fate cannot be learned. The design does not guess.

| Situation | Detection | Action |
| --- | --- | --- |
| Server process down or port closed | health probe fails (connection refused) | global `dispatch_hold="vendor_unreachable"`; every active row stays as it is |
| Server up, session endpoint returns 5xx | probe retries 3 times | row → `unresolved`, backoff, per-task hold |
| Auth failure (bad credentials) | 401/403 on the probe | row → `unresolved`; one error log; an operator must fix the credentials; no dispatch |
| Server up, session returns 404 | probe succeeds | session is gone: `retrying (session_gone)` and the checkpoint path |

**What happens while the server is down:**

1. The lease is still held. No other process takes over.
2. No new session is created (the call would fail). Dispatch is held globally, so no task is
   started and then failed for a vendor reason.
3. Every active execution stays in its state with `reconcile_state='unresolved'` and a
   `next_reconcile_at`. Nothing is marked `failed`, nothing is retried, no duplicate is
   created.
4. `next_reconcile_at` uses 60 s, then doubling, capped at 15 min. The reconciler runs on the
   same timer as its normal 60 s sweep.
5. The workspace guard is **not** run for an unresolved row: without the server's answer we do
   not know whether the session is still writing. Running the guard now could restore a file
   the session is about to write. The guard runs when the row is decided.
6. `/health` shows `unresolved_executions > 0` and the hold reason. The recovery report keeps
   the attempt count and the last error.
7. If the server never returns, nothing is lost and nothing loops: the rows wait, the tasks
   stay undispatchable, and the operator sees why. No stage advances, because a stage advances
   only when its tasks complete.

**When the server comes back:** the next reconciler pass decides each unresolved row by the
normal tree (§7.2). A session that survived the restart of the vendor process is re-attached. A
session the vendor lost returns 404, and the checkpoint path applies. A session that reached a
terminal state is reconciled from its history.

**Why no global "mark everything failed" fallback.** That would create exactly the duplicate
work this phase exists to prevent: the session may still be alive and still writing. Waiting is
cheap; a duplicated writer is not.

### 7.6 Ownership transfer between processes

A lease tells one process that it may run the scheduler. It does not by itself say which
process owns a row, because the previous owner may have died between two lease renewals.
ownership is therefore decided per row:

```
BEGIN IMMEDIATE
  UPDATE task_executions
     SET instance_id = :me,
         ownership_epoch = ownership_epoch + 1,
         state_changed_at = :now
   WHERE id = :id
     AND ownership_epoch = :epoch_seen_at_read
COMMIT
```

- One row updated means this process owns the execution. It may re-attach, decide it, or
  cancel it.
- Zero rows means another actor changed the row first. This process re-reads and does nothing
  else. No log error, no retry; the winner is correct.
- Every later write by the monitor (heartbeat aside) uses the same `ownership_epoch`. A stale
  monitor from a previous boot cannot write a terminal state over the new owner's decision.
- Heartbeat and progress writes are the only exception, and they are throttled and idempotent
  (`max()` on timestamps), so two writers cannot corrupt them.

`BEGIN IMMEDIATE` is used for this one statement so SQLite takes the write lock up front and the
read-modify-write cannot interleave with another writer under WAL.

### 7.7 More than one backend worker

The design allows one dispatcher, and it does not leave the multi-worker semantics undefined.
If a second backend process runs — by accident, or by a future deployment change — everything
still holds:

| Activity | Standby process | Lease holder | Safety rule |
| --- | --- | --- | --- |
| Consume `/api/event` | **does not** | does | the event stream is opened only while the lease is held; a standby opens no stream, so two processes never answer one permission request |
| Dispatch | no | yes | lease check at the top of every dispatch pass |
| Reconcile a row | no | yes | ownership compare-and-set per row (§7.6) |
| Write a terminal state | no | yes | `transition()` uses `WHERE state = from_state`, and the row's `instance_id` must be the writer |
| Renew claims / heartbeat | no | yes | writes carry `instance_id`; a stale writer's update affects 0 rows |
| Budget hold | reads | writes | a hold is a row, so it is correct across processes even if both read it |

**If the lease is lost mid-run** (a database lock starves the renewal, or the clock jumps):

1. the loop stops consuming events and stops dispatching;
2. in-flight monitors finish their current await, then every state write fails the ownership or
   state compare-and-set and is discarded (no terminal state is written by a non-owner);
3. the process reports `dispatcher: "standby"` in `/health` and retries the lease;
4. the session keeps running on the server, and the next lease holder re-attaches to it by
   §7.2. Re-attach is idempotent, so this converges.

**Restart safety.** Rows are durable, `ownership_epoch` increments on every boot, and monitors
are rebuilt from rows. A monitor from a previous boot cannot write because its epoch is stale.
This is the only reason the design can promise "one monitor per session" without a distributed
lock manager.

## 8. Agent health monitoring

### 8.1 A combined progress model

One signal is not enough. The design combines six, in one weighted model. No workspace change
is required for a session to be considered alive and working.

| # | Signal | Where it comes from | What it proves | Weight |
| --- | --- | --- | --- | --- |
| P1 | Session event | any SSE event for the session | liveness only: the server still knows the session | 0 |
| P2 | Tool activity | `session.tool.called` and the tool result | useful activity, unless it repeats | 1 (0 when repeated) |
| P3 | Task or subtask state transition | `task_state_transitions`, task status, a new deliverable or requirement link | durable progress: the work changed shape | 3 |
| P4 | Agent progress update | `agent.last_action` change, a status note, a permission decision | the agent reports new intent | 1 |
| P5 | Test or validation result | a tool result classified as test, build, lint or typecheck, with a new pass/fail or count | verification happened | 3 |
| P6 | Workspace change | manifest hash change over one probe window | files changed | 2 |
| — | Time since last meaningful progress | `now - last_progress_at` | not a signal; the clock that consumes a budget | — |

`progress_score` for the current window is the sum of the distinct weights observed. A window is
`ORCH_PROGRESS_WINDOW_S` (default 300 s) long, sliding. `last_progress_at` moves whenever the
score is at least `ORCH_PROGRESS_MIN_SCORE` (default 1). P3 and P5 alone are enough to keep a
session alive for a full idle timeout, because they are durable facts, not traffic.

**Reading the signals.** `session.tool.called` is already handled in `_handle_oc_event()` (it
updates `agent.last_action`). The tool result carries the tool name and its output summary; the
monitor classifies it. The message content is read from
`GET /api/session/{id}/message`, which the code already uses. Nothing here needs a new OpenCode
endpoint.

**Four classes of behaviour, not two:**

| Class | Signal pattern | Meaning | Action |
| --- | --- | --- | --- |
| **Active investigation** | P1 present; P2 with read/glob/grep/list tools; P4 updates; little or no P6 | normal for analysis, architecture, QA and security review. Reading 40 files is work | none; keep monitoring. Do not treat "no writes" as stuck |
| **Active implementation** | P2 with edit/write tools, P6, P5, P3 | normal delivery work | none |
| **Repetitive tool loop** | the same tool with the same normalised arguments (P2 signature hash) at least `ORCH_LOOP_REPEATS` (default 3) times, and `loop_count >= 2`, and no P3/P5 in the window | the agent is spinning | intervention ladder (§8.6). Not an immediate kill |
| **Genuinely stuck** | no P3/P4/P5/P6 and no P2 progress for `ORCH_IDLE_TIMEOUT_S`, **or** liveness lost for `ORCH_HEARTBEAT_LOST_S` (default 300 s **and** the message probe fails) | the work cannot continue on its own | wind-down, checkpoint, interrupt, retry (§8.3) |

**Slow is not stuck.** `slow` means the score is below the expected rate but above zero. The
monitor raises the probe frequency and writes one event. It changes no state.

**The loop signature** is `sha256(tool_name + normalised_arguments)` where arguments are
normalised by removing timestamps, absolute paths inside the workspace, and line numbers. It is
stored on the execution (`loop_signature`, `loop_count`) so loop detection survives a restart.

**Why this is better than workspace hashes alone.** A session that reads a large codebase, runs
a long test suite, or waits for a vendor response changes no file for minutes at a time. Under
the revision 2 rule it could be declared idle. Under this model it keeps a full budget from P2,
P4 and P5, and its class stays "active investigation".

**Where it is computed.** One shared monitor sweep every 10 s. For sessions with events in the
window it costs no network call. For silent sessions it makes one message-count probe after
`ORCH_PROBE_AFTER_S` (default 180 s). One probe per silent session per 3 minutes, not per tick.

### 8.2 Deadlines are computed, not fixed

Four inputs decide whether a session is healthy, slow or stuck:

1. **Task type** → a base deadline.
2. **Heartbeat age** → is the server still sending anything for this session?
3. **Last meaningful progress** → did real work happen (files, tools, messages)?
4. **Execution history** → how long did this task type really take before?

| Setting | Default | Meaning |
| --- | --- | --- |
| `ORCH_PROGRESS_STALL_S` | 600 | no progress → `slow`, probe more often |
| `ORCH_IDLE_TIMEOUT_S` | 900 | no progress → wind-down, then interrupt |
| `ORCH_DEADLINE_BY_TYPE` | dev 7200, qa 5400, security 3600, docs 3600, mgmt 1800 | base hard cap |
| `ORCH_DEADLINE_HISTORY_FACTOR` | 3.0 | hard cap may grow to N × p95 of past runs |
| `ORCH_DEADLINE_ABS_MAX_S` | 14400 | absolute ceiling, whatever the history says |
| `ORCH_DEADLINE_EXTENSION_S` | 1800 | extension granted while progress continues |
| `ORCH_MAX_DEADLINE_EXTENSIONS` | 2 | bounded extensions per attempt |
| `ORCH_PERMISSION_ASK_TIMEOUT_S` | 300 | now actually enforced (§8.4) |
| `ORCH_RECONCILE_INTERVAL_S` | 60 | periodic reconciliation sweep |
| `ORCH_VENDOR_POLL_S` | 60 | vendor reachability probe |

**Computed deadline for an attempt:**

```
base   = ORCH_DEADLINE_BY_TYPE[task.type] or ORCH_DEADLINE_BY_TYPE["default"]
p95    = p95(latency_ms of completed executions of the same task.type, last 30 days)
cap    = clamp(max(base, ORCH_DEADLINE_HISTORY_FACTOR * p95), base, ORCH_DEADLINE_ABS_MAX_S)
deadline_at = attempt_started_at + cap
```

When there is no history, `p95` is absent and `cap = base`. When history exists but is short,
`max(base, 3 × p95)` keeps the configured base as a floor. This is why a large test suite that
usually takes 50 minutes is not killed at 30.

**Progress always wins over the clock.** At `deadline_at`, the health monitor checks progress
since `deadline_at - ORCH_PROGRESS_STALL_S`. If progress happened, it grants one extension of
`ORCH_DEADLINE_EXTENSION_S`, up to `ORCH_MAX_DEADLINE_EXTENSIONS`. Only after the extensions
are used does the hard cap apply. A session that keeps writing files is never classified as
stuck.

**Progress is the weighted score of §8.1**, not one signal. A workspace change alone is enough
to keep a session alive, and so are a task transition, a test result, or a tool call that is not
a repeat. A busy loop of identical calls with no state change scores zero, which is the only
case that loses its budget.

A task that is `slow` is **not** interrupted. `slow` records `agents.health='slow'`, raises the
probe frequency and writes one activity event. Only a progress timeout, the spent hard cap, or
a cancel request changes the state.

### 8.3 Timeout behaviour: wind down, then stop

A timeout is not a kill. It is a three-step sequence that tries to keep the work.

**Step 1 — wind-down request (soft).** At the idle timeout or the spent hard cap the monitor
sends one prompt into the *same* session (`POST /api/session/{id}/prompt`, an endpoint already
in use):

```
Time limit reached. Stop starting new work now. Save what you have, then answer with the
normal === TASK REPORT === block, using status DONE only if the definition of done is met,
otherwise BLOCKED with the exact remaining work.
```

**Step 2 — grace window.** The monitor waits `ORCH_WIND_DOWN_S` (default 180 s) for a report.
The session keeps its claims and its scope during this window.

**Step 3 — stop and preserve.** If no report arrives:

1. Write a checkpoint (manifest + blobs) before anything else, so the partial work survives.
2. Set `cancel_requested_at`, `cancel_reason = "idle_timeout"` / `"execution_deadline"`.
3. `POST /interrupt` (idempotent).
4. Wait up to 30 s for the terminal event, then read the messages once more.
5. If a complete DONE report is present, finish normally. A healthy task that reported just as
   the deadline hit is not thrown away.
6. Otherwise `running -> retrying` with the reason code, and the retry policy (§9) decides the
   next step. The report and the checkpoint are preserved.

### 8.4 Permission ask timeout (fixes an unused setting)

The broker replies immediately today, so a timeout is only reachable when the reply cannot be
delivered (already covered by the Phase 2 retry-then-interrupt). Phase 3 adds the real timer:
the broker records `permission_asked_at` on the execution when it handles `permission.asked`,
schedules a deadline of `permission_ask_timeout_s`, and if the request is still unanswered at
the deadline it replies `reject` and transitions to `waiting → retrying`. Default deny is
unchanged.

### 8.5 Repeated failure at agent level

`agents.failure_streak` increments on each terminal `failed` execution for that agent. At
`failure_streak >= 3` the agent gets `health='cooldown'` and `cooldown_until = now + 15 min`,
and dispatch skips it. The next successful execution resets the streak. Cooldown never
changes a permission decision; it only changes *who gets the work*.

---

### 8.6 Loop intervention ladder

A detected loop is not an immediate failure. Three bounded steps, each recorded as a transition
with `reason_code="tool_loop"`:

1. **Nudge** (once per attempt). Send one prompt into the same session: "You are repeating the
   same action. Change approach, or report BLOCKED with what you need." The session keeps its
   claims and its scope.
2. **Wind-down** (§8.3). If the loop is detected again in the next window, send the wind-down
   prompt and start the grace window.
3. **Stop and retry** with a different approach. The retry entry (the resume packet) names the
   looped action and asks for a different method. If the task type has another eligible agent,
   reassignment (§9.3) may follow the normal retry policy.

A loop never changes a permission decision, never adds a grant and never skips the guard. It is a
scheduling decision only.

## 9. Retry and reassignment strategy

### 9.1 Error classes and policy

One table in code, `backend/app/orchestrator/retry.py`:

| `error_code` | Examples | Max attempts | Backoff | Reassign | Model change |
| --- | --- | --- | --- | --- | --- |
| `rate_limit` | 429, quota, free-limit | 6 | 60 s × 2ⁿ, cap 1800 s, ±20 % jitter | after 2 | step down the fallback chain |
| `transient` | 503, connection reset, timeout, upstream failed | 3 | 5 s × 2ⁿ, cap 300 s, ±20 % jitter | after 2 | no |
| `idle_timeout` | no progress for 900 s | 2 | immediate | after 1 | no |
| `execution_deadline` | absolute cap hit | 1 | immediate | yes | no |
| `no_report` | session ended without a report | 2 | 5 s | after 1 | no |
| `session_gone` | 404 on the session | 1 | immediate | no | no |
| `unresolved_recovery` | session state unknown during recovery | 3 | 60 s, doubling | no | no |
| `permission` | a denied write or a guard violation | **0** | — | no | no |
| `validation` | missing deliverable, no verification output | 2 | 30 s | no | no |
| `vendor_error` | 5xx from create_session | 3 | 30 s × 2ⁿ | yes (after 3) | yes |

`permission` never retries automatically: an agent that tried to leave its scope must not be
looped. It goes to `failed` (task `blocked`) with the exact path and reason, and the existing
`_report_recovery_failure()` CTO decision path applies if the bounded management recovery also
fails.

Bound total: `sum of per-class limits`, and a hard ceiling
`ORCH_MAX_ATTEMPTS_PER_TASK` (default 8) counted on `tasks.retry_count`, so no combination of
classes can loop. Reassignment is separately bounded by `task.reassign_count <= 2`, matching
`MAX_AUTO_REASSIGN`.

### 9.2 Where the counters live

`tasks.retry_count`, `tasks.reassign_count`, `tasks.last_error_code`, `tasks.last_error_detail`,
`tasks.next_attempt_at` (exists), `task_executions.attempt` (exists).

The text tags are read once in the migration (§5.8) and then ignored. They stay in
`blocked_reason` as history only. This removes the `_tag_count` / `_set_tag` fragility
without rewriting any historical text.

### 9.3 Reassignment

Reassignment never edits history:

1. The failed execution row is closed (`failed`, with `error`, `reason_code`, `finished_at`).
2. The task gets a **new** execution row on the next dispatch (`attempt + 1`).
3. The previous agent keeps its record, `completed_task_count` unchanged, and
   `failure_streak` incremented.
4. Candidate agents come from `TYPE_ELIGIBLE_AGENTS` only (same discipline), filtered by:
   not retired, not the failed agent (unless it is the only option and the failure was not
   `permission`), health not `cooldown`, free slots > 0.
5. Choice: most free slots, then least recently assigned, then lowest active task count. This
   replaces today's "first match in query order".
6. The reason is written to the transition log and emitted as `task.reassigned`, as today.

Restricted reassignment stays inside the same discipline so write scopes and quality
expectations hold. The recovery task path (`TOP-REC-*`, `STAGE_REPAIR_SCOPES`) is unchanged.

### 9.4 Task-level terminal decision

Bounded recovery exhausted → `_report_recovery_failure()` (existing): one accepted CTO
decision, one Product Owner notification, task `failed`, project stays live. No new human
gate, no discussion centre.

---

## 10. Checkpoint and resume

### 10.1 What a checkpoint contains

A checkpoint is one JSON manifest plus blob copies of the changed files. It is not a git commit,
it does not touch the user's index, and it lives outside the project:

```
data/checkpoints/<execution_id>/<seq>/manifest.json
data/checkpoints/<execution_id>/<seq>/blobs/<sha256>
```

```json
{
  "version": 1,
  "checkpoint_id": "ckp_...", "seq": 1, "kind": "pre_session",
  "created_at": 1765400000000, "completed_at": 1765400000400,
  "execution": {
    "id": "exe_...", "attempt": 2, "state": "running",
    "instance_id": "inst_...", "ownership_epoch": 7,
    "started_at": 1765399000000, "last_progress_at": 1765399980000,
    "terminal_event": null
  },
  "task": {
    "id": "tsk_...", "task_key": "DEV-3", "project_id": "prj_...",
    "phase": "development", "status": "in_progress",
    "retry_count": 1, "reassign_count": 0,
    "grants_sha256": "...",
    "last_completed_operation": {
      "kind": "tool_result", "tool": "bash", "summary": "pytest: 42 passed",
      "at": 1765399970000
    }
  },
  "agent": {"id": "agt_...", "agent_key": "backend-developer", "model_used": "..."},
  "session": {"session_id": "ses_...", "message_count": 37, "last_message_id": "msg_..."},
  "grants_in_force": ["backend/**"],
  "claims_observed": [{"path": "backend/app/main.py", "task_id": "tsk_...",
                       "agent_id": "agt_...", "session_id": "ses_...",
                       "heartbeat_at": 1765399960000}],
  "workspace": {
    "root": "C:/.../workspace/acme", "manifest_sha256": "...",
    "file_count": 812, "total_bytes": 4184300, "truncated": false,
    "files": [{"path": "backend/app/main.py", "sha256": "...", "size": 1843,
                "blob": "blobs/ab12..."}]
  },
  "guard": {"pre_session_manifest_sha256": "...", "violations": 0},
  "integrity": {"body_sha256": "...", "manifest_sha256": "..."}
}
```

| Part | Why it is there | Authority on resume |
| --- | --- | --- |
| Execution and task state | proves which attempt the checkpoint belongs to | informational; the row is authoritative |
| OpenCode session id | links the checkpoint to one session | informational; used to refuse a checkpoint from another session |
| Workspace snapshot references | the file list and blob paths | authoritative for file comparison |
| File hashes | restore and third-party detection | authoritative |
| File-claim ownership (observed) | shows who held which path at write time | **informational only**; live `file_claims` decide |
| Grants and agent identity | shows what the session was allowed to do | informational; grants and key are re-read live |
| Last completed operation | tells the resume prompt where to continue | informational, used in the prompt |

The rule is simple: **a checkpoint records observations, not power.** It cannot grant a claim,
change a grant, or add a permission. Restore is allowed only by re-checking the live policy.

Limits reuse the Phase 2 snapshot constants: 4000 files, files over 512 KB are hashed but not
blobbed, 64 MB total. A checkpoint that hits a limit sets `truncated: true` and is treated as
"restore only the files it holds", never as complete. A path matching `HARD_DENY_PATTERNS` is
listed with `sha256` and `blob: null` and is never restored; the resume report names it.

### 10.2 When it is written, and how a partial write is detected

| Kind | When | Cost |
| --- | --- | --- |
| `pre_session` | before the prompt (replaces the in-memory `_file_snapshots` entry) | one workspace scan |
| `post_task` | after a task completes, before the next task of the stage starts | one scan |
| `wind_down` | before any interrupt that follows a timeout or a budget hold | one scan |
| `resume` | just before a resumed prompt | one scan |

Per-tool-call checkpoints are rejected: the token and disk cost is high and the value is low,
because a task's report is the real unit of progress.

**Atomic write, in this order:**

1. Write blobs to `blobs/<sha256>.tmp`, `fsync`, then `os.replace` to `blobs/<sha256>`.
2. Write `manifest.json.tmp`, `fsync` the file, `os.replace` to `manifest.json`, `fsync` the
   directory.
3. Only then insert or update the `task_checkpoints` row and set
   `task_executions.checkpoint_state='complete'` / `checkpoint_id`, in one transaction.

The database row points at a manifest that already exists on disk. A crash can therefore leave
an unreferenced file, but never a referenced file that is half written.

`checkpoint_state` on the execution:

| Value | Meaning | Usable for resume |
| --- | --- | --- |
| `none` | no checkpoint yet | no |
| `writing` | a write is in progress (set before step 1, cleared in step 3) | no |
| `complete` | row committed and the manifest validated | yes |
| `invalid` | validation failed, or the manifest or a blob is missing | no |

**Detecting an incomplete or damaged checkpoint:**

- `manifest.json.tmp` present, or `manifest.json` absent while the row exists → `invalid`;
- `completed_at` missing, or `integrity.manifest_sha256` does not match the file → `invalid`;
- a listed blob is missing or its hash does not match → `invalid`;
- `version` unknown → `invalid` (never guessed);
- a row whose manifest lives under a different `workspace.root` than the project → `invalid`.

**The previous valid checkpoint is preserved.** Retention keeps the newest two `complete`
checkpoints per task (§20.5). A checkpoint is marked `invalid` in place; its row is never
deleted while it is the newest, so the failure stays visible. Resume uses the newest `complete`
checkpoint, which in that case is the previous one. The 30-day sweep removes old blobs only for
checkpoints that no active execution references.

### 10.3 Resume decision

A checkpoint is used only after these gates pass. Any failed gate means "not this checkpoint",
never "ignore the guard":

1. the manifest parses, and both integrity hashes match;
2. `workspace.root` equals the project's current workspace path;
3. `execution.id` matches the row, and the manifest's `ownership_epoch` is not newer than the
   row's (a checkpoint cannot describe a future state);
4. every referenced blob exists and hashes to its declared value;
5. the policy still resolves the agent key, and the grants are re-read from the task row
   (`grants_sha256` mismatch is recorded, not obeyed);
6. live `file_claims` are read fresh; a claim named in the manifest that is now held by another
   task makes the affected file `third_party_modified`.

`choose_resume(execution)` returns one of:

| Decision | Condition | Action |
| --- | --- | --- |
| `finish_from_history` | newest assistant message has a complete DONE report | complete, no prompt |
| `resume_prompt` | workspace hashes equal the checkpoint manifest | new session, resume packet |
| `restore_then_resume` | workspace differs only in files the checkpoint holds, and their current hash equals the hash the crashed session produced | restore those files, then resume |
| `needs_repair` | a file was changed by a third party, or by nobody we can attribute | task `blocked`, `reason_code="resume_conflict"`, top-agent recovery task |
| `restart_clean` | checkpoint invalid, truncated beyond usefulness, or no checkpoint | new attempt, no restore |

`restore_then_resume` applies the Phase 2 safety rules unchanged: re-check the hash
immediately before writing, never overwrite a third-party change, never write a hard-deny path,
and record every restore in the audit chain and in `modified_files`.

**Hard-deny paths are never restored.** If a checkpoint manifest contains `.env`, `.git/**`,
`opencode.jsonc` or any other hard-deny path, that entry is skipped and reported. The policy
module stays the only authority on what may be written.

### 10.4 Resume packet

The new session gets the same task packet (`build_task_packet`) plus a short prefix:

```
RESUME AFTER INTERRUPTION
Previously completed in this attempt: <last checkpoint summary, <= 1200 chars>
Files already present (do not redo): <up to 40 paths with hashes>
Do not repeat completed work. Verify the current state, finish the remaining work,
then report with the normal === TASK REPORT === format.
```

The prompt size stays bounded, which keeps the token cost of a resume low — the point of
resuming instead of restarting.

### 10.5 Stage-level resume

Resume is per task. A stage is never restarted: `create_stage_tasks()` already skips existing
task keys, and completed tasks keep their deliverables. Because the plan and the requirement
coverage are in the database, a restart resumes at the first task that is not `completed`.
`recompute_progress()` then reports the real value.

---

## 11. Token and cost monitoring

### 11.1 Verified OpenCode payload (v2.2.0)

I read the event schema out of the installed v2.2.0 binary
(`@opencode/cli-windows-x64/bin/opencode.exe`). The two relevant definitions are:

```
TokenUsage.Info = { input, output, reasoning, cache: { read, write } }     // numbers
session.usage.updated  = { ...session envelope fields, cost: Money.USD, tokens: TokenUsage.Info }
session.usage.recorded = { ...session envelope fields, source: {title, compaction},
                           cost: Money.USD, tokens: TokenUsage.Info }
```

The event envelope is the shape already captured in Phase 2:
`{id, created, type, location: {directory}, data: {...}}`, and the store code reads
`data.sessionID`, `data.cost`, `data.tokens`. So the real mapping is:

| Target | Source path | Note |
| --- | --- | --- |
| `tokens_in` | `data.tokens.input` | cumulative for `updated` |
| `tokens_out` | `data.tokens.output` | cumulative for `updated` |
| `tokens_reasoning` | `data.tokens.reasoning` | new column |
| `cache_read` | `data.tokens.cache.read` | new column |
| `cache_write` | `data.tokens.cache.write` | new column |
| `cost_usd` | `data.cost` | number in USD (`Money.USD`) |

`session.usage.updated` is **cumulative per session**; `session.usage.recorded` is per turn and
carries `source` (`title` for a turn, `compaction` for a compaction event). The current
`_extract_usage()` matches none of the keys and then assigns (overwrites) the columns, so even
a correct value would be wrong for a cumulative stream.

**Implementation guard:** the extractor must accept only finite non-negative numbers, reject
booleans and strings, and leave the field `None` when the shape is unknown. An unknown shape is
logged once per session, never retried in a loop.

### 11.2 Idempotent persistence

| Event | `dedupe_key` | Write |
| --- | --- | --- |
| `session.usage.updated` | `upd:<sessionID>` | upsert `usage_totals`; insert a `usage_events` row only when a value **changed** (append-on-change), so a replay of the same cumulative event writes nothing |
| `session.usage.recorded` | `rec:<sessionID>:<sha256(source, tokens, cost, messageID)>` | insert one row; a duplicate key is ignored |

Both writes use `INSERT ... ON CONFLICT(dedupe_key) DO NOTHING` and `UPDATE usage_totals SET
x = MAX(x, new)` for cumulative fields. `MAX` makes replay safe; a late, smaller cumulative
event can never reduce a stored total.

`usage_totals` is trimmed on `task_executions` at execution end
(`tokens_in`, `tokens_out`, `cost_usd`) so the existing `/api/metrics/dispatch` endpoint starts
returning real numbers with no change to its contract.

### 11.3 Aggregation

New service `backend/app/usage/service.py`:

- `record_event(db, event)` — the only writer, called from the event consumer.
- `summary(db, *, group_by, project_id, since_ms)` — `group_by` ∈ `project | phase | task |
  agent | model | model_tier`. Phase comes from `tasks.phase`; model from
  `task_executions.model_used`.
- `execution_usage(db, execution_id)` — per-attempt detail.

All reads are plain grouped SQL over `usage_totals` joined to `tasks`. No new storage for
aggregation, no nightly job required; one 60 s rollup refreshes `projects.tokens_used` /
`cost_used_usd` for cheap UI reads.

### 11.4 Budgets: warning level and hard limit

Two levels, both configurable per scope (`organisation`, `project`, `phase`, `task`, `agent`):

| Level | Default | What happens |
| --- | --- | --- |
| Warning | `warn_pct` = 80 % of the limit | one notification per scope per period, `usage_budgets.state='warning'`; work continues |
| Hard limit | 100 % of `token_limit` / `cost_limit_usd` | the sequence below |

Checked before every dispatch and during every session.

**At the hard limit, in this order:**

1. **Stop dispatching new tasks** in the scope. No new execution row enters `dispatching`.
   The task stays `queued` with `reason_code="budget_hold"`.
2. **Manage running sessions safely.** Do not kill them. Each one gets the wind-down prompt of
   §8.3 and its grace window. A session that reports DONE in the window completes normally and
   its work is kept. A session that does not report is checkpointed and interrupted.
3. **Preserve evidence.** The checkpoint, the execution row, the transition log and the usage
   rows stay. Nothing is deleted, and no history is rewritten.
4. **Set the hold.** `usage_budgets.state='held'`, `held_at`, `held_reason`, and
   `system_state["budget_hold"]` with the scope, the measured spend and the limit.
5. **Require an explicit user decision.** Nothing resumes automatically, not on the next tick
   and not when a period rolls over. The user either raises the limit or resumes the scope:
   `POST /api/usage/budgets/{id}/resume` with a `reason` (CEO role). That single operator
   action writes: an audit row, a `Decision` row with `kind="financial"` decided by the user
   (not by an agent), and `resumed_at` / `resumed_by` on the budget.
6. **One scope, one hold.** An organisation-wide hard limit holds every project. A project
   limit holds that project only. A task limit interrupts that task and hands it to the normal
   top-agent recovery, which may split it.

**No budget action can change a permission decision.** A hold never adds a grant, never widens
a scope, never skips the guard and never advances a stage. It only stops dispatch.

**Why a user decision and not an approval workflow.** The manual phase boundary already exists,
and the hard limit is a spend boundary of the same kind. The resume is one endpoint call on one
object, not a queue, not an approval centre and not a per-task request. It is recorded so the
spend decision has an owner. If you prefer, the endpoint can be restricted to the organisation
scope only; the design does not depend on that.

### 11.4.1 Scope, overlap and isolation

A budget exists at five scopes. Each scope has its own counter and its own state.

| Scope | Counter window (`period`) | A hold at this scope stops | Does not stop |
| --- | --- | --- | --- |
| `organisation` | since the organisation was created, or `day` | every project, every agent | nothing outside the organisation (there is only one) |
| `project` | since the project started (`projects.created_at`), or `stage` | that project's tasks only | any other project, any other agent's work in another project |
| `phase` | since `projects.phase_started_at` for the current stage | tasks of that phase in that project | other phases already complete, and other projects |
| `task` | since the task's first attempt | that task only | sibling tasks in the same phase |
| `agent` | rolling window (`day`) per agent | new dispatch **to that agent** | the task itself: it is reassigned to an eligible peer (same discipline) or waits |

**Overlap.** All applicable limits are checked before dispatch and during a session. The
effective limit is the **tightest one** (`min` over applicable scopes), but the **blast radius
is only the scope that was crossed**. A project at 100 % holds that project; it does not raise
the organisation counter into a hold, and it does not touch another project.

```
check(task) ->
  for scope in [organisation, project, phase, task, agent]:
      if budget(scope) exists and measured(scope) >= limit(scope):
          return HOLD(scope)        # the narrowest scope that is already crossed wins in the report
  return ALLOW
```

Because the widest scope is checked first, a crossed organisation limit is reported as an
organisation hold, and a crossed project limit as a project hold. A task is never dispatched
while any applicable scope is held.

**Isolation is a dispatch rule, not an early return.** Today `_dispatch()` returns as soon as
one project has no ready work. Phase 3 changes the loop to skip a held project and continue with
the next one. A held project must never stop an unrelated project from dispatching. This is a
named test (§16 row 34).

**An agent hold is not a task hold.** The task keeps its eligibility and moves to the next
candidate agent (`TYPE_ELIGIBLE_AGENTS`). If no peer has capacity, the task waits with
`reason_code="agent_budget_hold"`; it is not failed and it is not reassigned outside its
discipline.

**Warning ordering.** The highest-priority crossed `warn_pct` (organisation, then project, then
phase, then task, then agent) sends one notification per period. Lower scopes do not send a
second one for the same crossing.

**Denormalised totals.** `usage_totals` is authoritative. `projects.tokens_used` /
`cost_used_usd` is a cached rollup refreshed every 60 s for cheap dispatch checks, and it is
recomputed from `usage_totals` after every hold so a stale cache cannot fake a limit.

### 11.5 Cost control that is not a budget

- Model routing stays as Phase 2 (`MODEL_BY_TASK_TYPE`), now falling back on `rate_limit`
  using the persisted `tasks.model_override`.
- A resume prompt is shorter than a fresh packet (§10.4), so resume saves tokens by design.
- `usage_totals.cost_usd` per agent feeds the existing dispatch metrics, so an expensive agent
  becomes visible rather than invisible.

---

## 12. Database and concurrency

### 12.1 Is SQLite enough?

Yes, for the current shape:

- one backend process (enforced by the lease),
- ≤ 5 concurrent sessions (`MAX_CONCURRENT_EXECUTIONS=5`),
- event rate of a few events per second per session,
- short write transactions.

SQLite in WAL mode allows one writer and many readers. This workload is far below the point
where a second writer engine is needed. **Redis, Celery and microservices are not introduced.**
The documented trigger for revisiting that decision: more than one dispatcher process, more
than ~20 concurrent sessions, or sustained `database is locked` errors in the logs after the
retry policy in §12.4 is in place.

### 12.2 Current pragma settings and the change

`backend/app/db.py` sets `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=10000`, and
`connect_args={"timeout": 30, "check_same_thread": False}`. Two timeouts disagree (10 s pragma
vs 30 s driver).

Proposed:

| Setting | Now | Proposed | Why |
| --- | --- | --- | --- |
| `busy_timeout` | 10000 | 30000 | match the driver timeout; a long reader cannot make a writer fail early |
| `synchronous` | default (`FULL` in WAL) | `NORMAL` | WAL + NORMAL is durable across process crash (the case that matters here), and much cheaper per commit; a machine power loss can lose the last few commits of telemetry, not task state transitions (which are committed with the transition) |
| `wal_autocheckpoint` | default | 1000 pages (keep default, make it explicit) | predictable checkpointing |
| `cache_size` | default | −20000 (≈20 MB) | fewer page faults on the hot tables |

Every one of these is a `PRAGMA` at connect time; no schema effect.

### 12.3 Transaction and locking rules

1. **No transaction may span an `await`.** `_execute()` already opens and closes sessions
   around awaits; the rule becomes explicit and is covered by review. The SSE handler
   (`_handle_oc_event`) stays fully synchronous.
2. **One writer at a time per logical operation.** A transition + task status + agent status
   change happen in one transaction, so no reader sees a task `in_progress` with a `completed`
   execution.
3. **Heartbeat writes are throttled.** `exe.heartbeat_at` / `last_progress_at` are written at
   most once per 10 s per session (was once per event). This removes most write contention.
4. **File claims get a unique partial index** (§5.9). `claim_path()` catches `IntegrityError`,
   re-reads the holder, and returns `(False, "file is being written by another agent")`.
   This closes the read-then-write race that the Phase 2 check cannot close.
5. **Retry on `database is locked`.** A small helper wraps write operations:
   3 attempts, 50 ms / 150 ms / 400 ms jittered, then re-raise with a clear log line. Applied
   to the scheduler, the reconciler and the claim paths, not to the API read paths.
6. **Compare-and-set for ownership.** `reconcile` and `cancel` change a row only with
   `WHERE id = ? AND ownership_epoch = ?` (or `AND state = ?` for a transition). A zero-row
   update is a lost race, not an error: the other actor owns the decision. This is what stops
   two processes from both "owning" one session after a lease change.
7. **Dispatch query cost.** `_dispatch()` is rewritten to one query per project
   (`ready_tasks` with a single join to `task_dependencies`, ordered by priority) instead of a
   per-task dependency check, and `_scope_conflict()` reads preloaded active executions and
   agents from one snapshot per tick. Same 1.5 s tick, far less I/O.

### 12.4 Read paths that must not block writes

The recovery report, the usage summary and the execution timeline are read-only and may run
without a write transaction. They use `db_session()` as today; no change.

### 12.5 Disk growth

`task_state_transitions`, `usage_events` and checkpoint blobs grow without bound. Phase 3 adds:

- checkpoint retention: keep the last 2 checkpoints per task and the last 50 per project;
- `data/checkpoints` pruned by the same sweep that releases expired claims (30 min);
- transitions and usage rows are **not** pruned: they are the history the requirement asks
  for. A note records the expected size (one row per transition, a few KB per execution).

---

## 13. Security analysis: no permission bypass

| Recovery or reliability feature | Bypass risk | Control |
| --- | --- | --- |
| Resume a session | A resumed prompt could ask for a wider scope | The prompt is rebuilt from the same task and the same agent key; the broker and the policy are unchanged. Resume packet text adds no permission |
| Restore a checkpoint | Writing files outside the agent's scope | Restore is a system action, allowed **only** for paths in the manifest that are not hard-denied and whose hash is attributable; every restore is audited; hard-deny paths are skipped |
| New session for a retry | A different agent could get wider rights | Reassignment is limited to `TYPE_ELIGIBLE_AGENTS`; scopes come from the catalogue; `write_grants` still come only from `STAGE_REPAIR_SCOPES` |
| Cancel / interrupt | An operator endpoint could interrupt other users' work | `POST /api/executions/{id}/cancel` requires the `ceo` role, like every other mutating route |
| Budget pause | Could be used to stop a project quietly | Only dispatch is paused; a notification and a transition row are always written; no permission or stage effect |
| Lease | A second process could act as the dispatcher | The lease row is the only authority; a standby process refuses to dispatch and says so in `/health` |
| Reconciliation reading message history | Could complete a task with a forged report | The same verification gate runs: files must exist, verification output must be present, the workspace guard must pass. A report alone never completes a task |
| `permission_ask_timeout_s` | A slow reply could be turned into an allow | The timeout path replies `reject` |
| New tables in the audit chain | Silent changes | Every transition, restore, reassignment and budget action is written to `audit_log` (hash chain) as well as to the transition log |

### 13.1 What recovery preserves, control by control

| Phase 2 control | What recovery does | Never does |
| --- | --- | --- |
| Default-deny policy (`governance/policy.py`) | calls the same `check_write` / `check_shell` / `check_action` | add a rule, skip a rule, import a bypass |
| Agent write scope | the re-attached or resumed execution keeps the **same agent key** as the row | swap the agent to gain a wider scope |
| Task grants (`write_grants`, `STAGE_REPAIR_SCOPES`) | re-read from the task row | widen a grant, allow `**`, mint a new grant during recovery |
| File claims | renewed for the same task/session; `claim_path()` with `excluding_task_id` keeps the current owner | take a live claim from another task |
| Pre-session snapshot | persisted as a `pre_session` checkpoint; used as the guard's `before` image | trust the agent's report instead |
| Hash-based change detection | same `sha256` compare, same re-check immediately before writing | restore a file whose hash changed since the session wrote it |
| Protected files (`HARD_DENY_PATTERNS`) | checkpoint entries for hard-deny paths are skipped and reported | restore `.env`, `.git/**`, keys, `opencode.jsonc`, `.opencode/**`, `AGENTS.md`, catalogue or governance files |
| Quarantine | same `.quarantine/<session>/<path>` copy-then-remove rule | leave an unsafe change in the tree |
| Audit chain | every restore, violation, hold and resume is audited | summarise away a violation |
| Retired agents | the policy refuses the key | revive a retired agent to recover work |

### 13.2 Re-attach does not weaken the broker

Re-attaching restores *context*, not *authority*. The attached session gets the same agent key,
the same scope and the same grants as the row records. If the row is incomplete (missing task,
missing agent, unknown key), the fallback context returns nothing and the broker answers
`reject`, which is the Phase 2 default. The database fallback lookup is therefore fail-closed:
it can only find what the orchestrator itself wrote.

Hard rules kept from Phase 2, stated for Phase 3:

1. `governance/policy.py` stays the only write authority. No code in Phase 3 imports
   `fnmatch` to bypass it.
2. `.env`, `.git/**`, `*.pem`, `*.key`, `opencode.jsonc`, `.opencode/**`, `AGENTS.md`,
   `backend/app/org/catalog.py`, `backend/app/governance/**` stay hard-denied for every path,
   including restore, including recovery.
3. `**` is never a valid grant.
4. A retired agent key is refused by the policy, so a resumed task that points at a retired
   agent is refused rather than allowed (the alias resolution runs first).
5. The agent's own report is never evidence of compliance; only the guard and the verification
   gate are.

---

## 14. Race conditions and duplicate dispatch

### 14.1 The four required cases

| Required case | Mechanism that prevents it | What happens when the mechanism fails |
| --- | --- | --- |
| **Two workers claim the same task** | (1) `orchestrator_leases` allows one dispatcher. (2) `task_executions` is inserted in a committed transaction before the session exists. (3) `uq_active_exec` (partial unique index on `task_id` for active states) refuses the second row. (4) `claim_execution()` converts `IntegrityError` into a clean `RuntimeError` and the loser creates nothing. | The loser logs `duplicate execution rejected`, releases nothing (it never owned anything), and stops. The winner is untouched. A second process cannot reach this point without the lease. |
| **Two OpenCode sessions for one execution** | A session is created in exactly one place, `_execute()` step 4, and only after the `dispatching` row is committed. Step 5 writes the session id with a compare-and-set on `state='dispatching'`. There is no other `create_session` caller. Reconciliation re-attaches and never creates. | If step 5 loses (row no longer `dispatching`), the new session id is interrupted at once and the row is left to whoever owns it. One orphan costs one session, not a duplicated task. |
| **Two agents modifying conflicting files** | (1) `file_claims` live-claim unique index `(project_id, path) WHERE released_at IS NULL`. (2) `claim_path()` handles `IntegrityError` by re-reading the holder and refusing. (3) The dispatch scope mutex keeps two overlapping scopes out of one project at once. (4) The post-session guard restores or quarantines anything that bypassed both. | A refused claim replies `reject` to the agent with the holder's task id. The agent must wait or report BLOCKED. The guard covers the case where a write happened without a permission request. |
| **A restart dispatches an already-running task** | (1) The old execution row is still active, so `ready_tasks()` does not offer the task. (2) Reconciliation decides the row before dispatch starts. (3) `uq_active_exec` refuses a new active row. (4) `unresolved` rows keep a per-task hold. (5) Capacity is counted from the database, not from a dict that resets to zero. | If reconciliation cannot decide (vendor down), dispatch is held for that task and the row stays active. Once the server answers, the row is decided and the task can run. A task is never dispatched on top of an undecided row. |

### 14.2 Additional races

| # | Race | Current result | Design control |
| --- | --- | --- | --- |
| 1 | Two processes dispatch the same task | duplicate sessions | lease + unique active-execution index + row committed before session |
| 2 | Two tasks insert a claim for one path | both allowed | unique partial index + `IntegrityError` handling |
| 3 | `_dispatch` and the reconciler act on one row | double interrupt / double retry | all state moves go through `transition()` with a `WHERE state = from_state` guard; a no-op update means another actor won |
| 4 | Timeout and a terminal event arrive together | task retried after success | transition guard: `completed` is terminal, so the timeout path's `running → retrying` is refused and logged |
| 5 | Cancel and completion arrive together | cancelled but delivered | cancel sets `cancel_requested_at` only; the terminal event decides. A completed task is never rewritten |
| 6 | Two `updated` usage events with the same numbers | duplicate cost rows | `dedupe_key` + `MAX()` upsert |
| 7 | Claim sweep and a live session | claim released under a working agent | sweep compares `heartbeat_at` to `last_progress_at`, and skips sessions with an active execution owned by this instance |
| 8 | Agent status cleared while another parallel task runs | agent shows `idle` while working | the terminal path clears the agent only when its active execution count reaches 0 (computed from the DB) |
| 9 | Reassignment while the old session is still alive | two live sessions for one task | reassignment is only allowed from a terminal-state execution; the old session is interrupted first and the interrupt is awaited (bounded 30 s) |
| 10 | Reconciliation and boot recovery both run | conflicting states | one reconciler, lease-guarded, called from one place |

**The uniqueness argument for sessions** (the requirement's "never duplicate an active
OpenCode session"):

```
A session is created only in the dispatching -> running step.
That step requires (a) the lease, (b) an execution row in `dispatching`,
    (c) the unique active-execution index.
(a) gives one process, (b)+(c) give one row per task.
No other code path calls create_session.
```

---

## 15. API and background-worker changes

### 15.1 API (all mutating routes use the existing CEO auth dependency)

| Method | Path | Purpose | Notes |
| --- | --- | --- | --- |
| GET | `/api/executions` | list executions | filters: `project_id`, `state`, `agent_id`, `since`; paginated |
| GET | `/api/executions/{id}` | one execution + transitions + guard records | reuses `_detail` shape |
| POST | `/api/executions/{id}/cancel` | request cancellation | writes `cancel_requested_at`; idempotent |
| POST | `/api/tasks/{id}/retry` | clear backoff and requeue | refuses a non-terminal active execution |
| GET | `/api/system/recovery` | last reconciliation report | rows examined, decisions, vendor reachability |
| POST | `/api/system/recovery/run` | run reconciliation now | CEO role; refuses when the lease is not held |
| GET | `/api/usage/summary` | aggregation | `group_by`, `project_id`, `since` |
| GET | `/api/usage/budgets` | list budgets | |
| POST | `/api/usage/budgets` | create/update a budget | validated scope and action |
| POST | `/api/usage/budgets/{id}/resume` | clear a hard-limit hold | CEO role, `reason` required; writes a user `financial` decision + audit row (§11.4) |
| GET | `/api/metrics/dispatch` | **unchanged contract** | now returns real tokens and cost |

`GET /health` gains `dispatcher` (`active`/`standby`), `lease_expires_at`,
`dispatch_hold` (null or a reason code), `unresolved_executions`, `budget_holds` and
`last_recovery_at`. This is the one place an operator can see that recovery did not finish.

No existing endpoint changes shape. `GET /api/tasks/{id}` gains the new execution columns
automatically because it serialises all table columns.

### 15.2 Background workers (still one process, several named coroutines)

| Worker | Interval | Responsibility | Idempotent |
| --- | --- | --- | --- |
| `lease_renewer` | 15 s | renew `orchestrator_leases` | yes |
| `scheduler` | 1.5 s | stage driver (unchanged), dispatch, capacity from the DB | yes |
| `health_monitor` | 10 s | progress probe, slow/idle/deadline decisions, agent cooldown | yes |
| `reconciler` | 60 s | sweep for rows that are active but not owned by this instance | yes |
| `claim_sweeper` | 30 s | expired claims, checkpoint retention | yes |
| `usage_rollup` | 60 s | project/agent rollups, budget checks, warnings | yes |
| `reaper` | 5 s | cancellation requests, timeout interrupts, terminal awaits | yes |

Each worker is wrapped so an exception logs and the loop continues; each writes its last-run
timestamp to `system_state` so a silent stall is visible. The existing `_tick()` becomes the
`scheduler` worker; the question resolver stays where it is, because Phase 3 does not change
decision authority.

---

## 16. Failure-scenario and recovery test matrix

Levels: **U** unit (no server), **I** integration (fake or live client), **C** chaos
(kill/restart simulation with a temporary database).

| # | Scenario | Expected result | Level | Test |
| --- | --- | --- | --- | --- |
| 1 | Kill the process while a session is `running`; restart | row reconciled; DONE report in history completes the task; no new session | C | `test_recovery.py::test_restart_completes_from_history` |
| 2 | Restart while the session is mid-work; workspace matches checkpoint | `retrying` → resumed session with a resume packet; no stage restart | C | `test_recovery.py::test_resume_from_checkpoint` |
| 3 | Restart while a third party changed a file in the manifest | `resume_conflict`, task `blocked`, top-agent recovery, no overwrite | C | `test_recovery.py::test_resume_never_overwrites_third_party` |
| 4 | Restart with a live, progressing session | re-attached: state stays `running`, no new execution, no new prompt, permissions still decided | C | `test_recovery.py::test_running_session_reattached` |
| 4b | Restart with a live session that then stops progressing | re-attached, then the normal idle timeout wind-down and interrupt | C | `test_recovery.py::test_attached_session_idle_timeout` |
| 5 | Restart with the server unreachable | per-task hold, `unresolved`, backoff retries, no duplicate dispatch | C | `test_recovery.py::test_unresolved_holds_task` |
| 5b | Server unreachable, no active rows | global `dispatch_hold`, cleared automatically when the probe succeeds | I | `test_recovery.py::test_vendor_unreachable_global_hold` |
| 5c | Unresolved row, server returns and the session is gone | `404` → `retrying (session_gone)`, checkpoint resume path | C | `test_recovery.py::test_unresolved_then_gone` |
| 6 | Two processes start | second takes standby, dispatches nothing, `/health` says standby | I | `test_lease.py::test_second_process_stands_by` |
| 7 | Lease expires while the holder is dead | the surviving process takes over and reconciles | I | `test_lease.py::test_lease_takeover` |
| 8 | Dispatch twice for one task | unique index refuses; one session created | U | `test_lifecycle.py::test_duplicate_execution_refused` |
| 9 | Crash between session creation and prompt | `dispatching` with session id is reconciled, not duplicated | U | `test_lifecycle.py::test_dispatch_crash_window` |
| 10 | No events for 20 min but messages increase | `slow`, not interrupted, no retry | U | `test_health.py::test_no_events_but_progress` |
| 11 | No events and no message growth | `idle_timeout` interrupt, one retry, then `failed` | I | `test_health.py::test_idle_timeout` |
| 12 | Healthy task exceeds 30 min | runs until its type deadline, then completes normally | U | `test_health.py::test_long_task_not_killed_early` |
| 13 | Rate limit ×3 | backoff grows, model steps down, budget respected, then success | U | `test_retry.py::test_rate_limit_backoff_and_model_fallback` |
| 14 | Rate limit exhausted | `failed`, CTO decision, one notification | U | `test_retry.py::test_rate_limit_exhausted` |
| 15 | Permission denied during a run | no retry loop; `failed` with `reason_code="permission"` | U | `test_retry.py::test_permission_failure_not_retried` |
| 16 | Total attempts across classes exceed the ceiling | `failed`, never a loop | U | `test_retry.py::test_global_attempt_ceiling` |
| 17 | Reassign after 2 failures | new execution row, new agent, history intact | U | `test_retry.py::test_reassignment_preserves_history` |
| 18 | Reassign to an agent in cooldown | skipped; least-loaded eligible agent chosen | U | `test_retry.py::test_cooldown_agent_skipped` |
| 19 | Cancel a running task | interrupt, `cancelled`, claims released, no retry | I | `test_lifecycle.py::test_cancel_is_terminal` |
| 20 | Cancel and complete at the same time | exactly one terminal state; both recorded | U | `test_lifecycle.py::test_cancel_and_complete_race` |
| 21 | Illegal transition attempted | `IllegalTransition`, state unchanged, refusal logged | U | `test_lifecycle.py::test_illegal_transition_refused` |
| 22 | Two agents claim one path at the same instant | one claim wins, one gets a clear reason | U | `test_claims.py::test_claim_unique_index` |
| 23 | Usage `updated` event replayed 5 times | one total, unchanged cost | U | `test_usage.py::test_cumulative_event_idempotent` |
| 24 | Usage `recorded` event replayed | duplicate ignored | U | `test_usage.py::test_recorded_event_deduplicated` |
| 25 | Real `session.usage.updated` payload | tokens and cost mapped from `data.tokens.*` and `data.cost` | U | `test_usage.py::test_real_payload_mapping` |
| 26 | Usage aggregation by project, phase, task, agent | correct grouping, no double count | U | `test_usage.py::test_aggregation_grouping` |
| 27 | Project budget reaches the hard limit | no new dispatch; running sessions wind down; checkpoint and history kept; `held` | I | `test_budget.py::test_hard_limit_hold` |
| 27b | Budget hold, then a period rolls over | still held; no automatic resume | U | `test_budget.py::test_hold_survives_period_rollover` |
| 27c | User resumes with a reason | dispatch resumes; one audit row and one user `financial` decision | I | `test_budget.py::test_user_resume_recorded` |
| 28 | Task budget reached | wind-down, interrupt, `retrying` with `token_budget`, permission unaffected | U | `test_budget.py::test_task_budget_wind_down` |
| 28b | Budget hold cannot widen access | a held project dispatches nothing and grants nothing | U | `test_budget.py::test_hold_never_grants` |
| 29 | Dependency cycle created | refused at creation (new), broken if legacy | U | `test_scheduling.py::test_cycle_refused_at_creation` |
| 30 | Independent tasks, limit 3 | 3 concurrent, 4th waits, ordering respected | U | `test_scheduling.py::test_concurrency_and_ordering` |
| 31 | Stage must not advance | reconciler and recovery never call `_advance_stage`; test asserts the import graph and behaviour | U | `test_recovery.py::test_recovery_never_advances_stage` |
| 32 | Out-of-scope write after restart | guard still restores/quarantines using the persisted checkpoint | C | `test_recovery.py::test_guard_works_after_restart` |
| 33 | Migration on a database with history | row counts unchanged, `state` backfilled, counters parsed, no text rewritten | I | `test_migration_phase3.py::test_upgrade_with_history` |
| 34 | Held project next to a healthy project | the held project skips dispatch; the healthy project still dispatches in the same tick | U | `test_budget.py::test_hold_isolation_between_projects` |
| 35 | Agent budget hold with an eligible peer | the task moves to the peer; it does not fail | U | `test_budget.py::test_agent_hold_reassigns` |
| 36 | Overlapping project and task limits | the tighter limit holds first; the reported scope is the narrowest crossed | U | `test_budget.py::test_overlapping_limits` |
| 37 | Long read-only investigation, no file writes | not stuck; class `active_investigation`; full budget retained | U | `test_health.py::test_investigation_is_progress` |
| 38 | Same tool and arguments repeated 4 times | loop detected; nudge once, then wind-down, then retry | U | `test_health.py::test_tool_loop_ladder` |
| 39 | Test-run progress with a failing-to-passing change | class `active_implementation`; weight from the validation result | U | `test_health.py::test_validation_progress` |
| 40 | Checkpoint written, then the process dies mid-write | manifest tmp or missing blob → `invalid`; the previous `complete` checkpoint is used | I | `test_checkpoint.py::test_partial_write_detected` |
| 41 | Checkpoint with a hard-deny path in the manifest | the path is skipped and reported; never restored | U | `test_checkpoint.py::test_hard_deny_never_restored` |
| 42 | Stale checkpoint from an older `ownership_epoch` | refused; the row keeps its newer state | U | `test_checkpoint.py::test_stale_checkpoint_refused` |
| 43 | 404 session with a recorded success terminal event | verdict `completed`, reconciled from history, no dispatch | U | `test_recovery.py::test_evidence_conflict_completed` |
| 44 | Two probes disagree on whether the session exists | verdict `unknown`, per-task hold, no dispatch | U | `test_recovery.py::test_unknown_never_dispatches` |
| 45 | Reconcile retries exhausted | `failed / recovery_unresolved`, task `blocked`, CTO decision, still no dispatch | I | `test_recovery.py::test_unresolved_exhausted` |
| 46 | Standby process receives a permission event | does not answer; the lease holder answers once | U | `test_lease.py::test_standby_does_not_consume_events` |
| 47 | Lease lost mid-run, then regained | old monitor writes are discarded; the new monitor re-attaches once | I | `test_lease.py::test_lease_loss_discards_stale_writes` |

"Kill the process" tests use a temporary database, a fake OpenCode client with a controllable
message history, and an explicit `kill`-and-recreate of the orchestrator module state — not a
real process kill, which would make the suite flaky. This is stated so nobody claims more than
was tested; the process-level kill belongs to the Phase 10 end-to-end check.

---

## 17. Phased implementation breakdown

Each step is independently shippable and testable. Order matters: durability first, because
everything else depends on state that survives a restart.

### 3.1 Durable state and the lease — **M** (medium), no dependencies

- Migration: §5 columns and tables (`orchestrator_leases`, `task_state_transitions`), plus
  the backfill.
- `backend/app/orchestrator/lifecycle.py`: states, `ALLOWED_TRANSITIONS`, `transition()`,
  `IllegalTransition`.
- `backend/app/orchestrator/lease.py`: take / renew / release / is_held.
- `_execute()` reordered (§6).
- Replace the in-memory counters' authority with DB counts.

**Acceptance:** every state change writes a transition row; a forced duplicate dispatch is
refused by the index; a second process stays standby; `/health` reports the lease.

### 3.2 Reconciliation, re-attach and boot recovery — **L**, needs 3.1

- `backend/app/orchestrator/reconcile.py`: the decision tree in §7.2, ownership transfer
  (§7.6), the recovery report, the per-task and global holds (§7.5).
- Broker fallback lookup by `session_id` so an attached session is not refused.
- Replace `recover_on_boot()` with lease + reconcile + cache rebuild.
- `GET /api/system/recovery`, `POST /api/system/recovery/run`.

**Acceptance:** scenarios 1–5c and 32 pass; a progressing session is re-attached and never
re-prompted; an unreachable server never leads to a duplicate dispatch; no task stays
`in_progress` after a restart.

### 3.3 Health, combined progress and deadlines — **M**, needs 3.1

- `backend/app/orchestrator/health.py`: the six-signal progress model (§8.1), the four classes,
  the loop ladder (§8.6), slow/idle/deadline decisions, agent cooldown.
- Enforce `permission_ask_timeout_s`.
- Per-type deadlines with the history factor and bounded extensions.

**Acceptance:** scenarios 10–12 and 19–21 pass; a 45-minute healthy task is not killed.

### 3.4 Retry, backoff and reassignment — **M**, needs 3.1 and 3.3

- `backend/app/orchestrator/retry.py`: error classes, counters, ceilings, model fallback.
- Replace `_tag_count` / `_set_tag` usage; keep the text as history.
- Load-aware agent choice.

**Acceptance:** scenarios 13–18 pass; no failure path can exceed the global ceiling.

### 3.5 Checkpoints and resume — **L**, needs 3.1 and 3.2

- `backend/app/orchestrator/checkpoints.py`: write, validate, restore, prune.
- Persist the pre-session manifest (replaces `_file_snapshots` as the only image).
- Resume packet in `prompts.py`.

**Acceptance:** scenario 2 and 3 pass; a restart never scans the whole workspace twice.

### 3.6 Scheduling, dependencies, claims — **S**–**M**, needs 3.1

- Rewrite `_dispatch()` queries (§12.3 item 6).
- Cycle check at task creation (`create_task`).
- `uq_live_claim` + `IntegrityError` handling in `claim_path`.
- `projects.max_concurrent_tasks`.

**Acceptance:** scenarios 22, 29, 30 pass; the tick query count drops (measured, reported).

### 3.7 Token, cost and budgets — **M**, needs 3.1

- `backend/app/usage/service.py`, the event mappings, `usage_events` / `usage_totals`.
- Fix `_extract_usage()` per §11.1.
- Aggregation endpoints and the rollup worker.
- `usage_budgets` + the three check points.

**Acceptance:** scenarios 23–28 pass; `/api/metrics/dispatch` reports real tokens and cost; a
replayed event changes no total.

### 3.8 Hardening, docs and the reliability report — **S**, needs 3.1–3.7

- Pragma changes (§12.2), the lock retry helper, heartbeat throttling.
- Retention and disk sweep.
- `docs/implementation/phase-3-report.md` with measured evidence.
- Update `docs/CURRENT_ARCHITECTURE.md` and `docs/ENHANCEMENT_PROGRESS.md`.

**Acceptance:** full backend suite green; a restart drill recorded with real output; no
regression in the Phase 2 permission tests.

### 17.1 Milestone summary

| # | Milestone | Depends on | Acceptance criteria |
| --- | --- | --- | --- |
| M1 | Durable state, lifecycle, lease | — | every state change has a transition row; a duplicate dispatch is refused by the index; a second process stands by |
| M2 | Reconciliation, re-attach, holds | M1 | a progressing session is re-attached with no new session; completed work is recovered from history; an unreachable server holds the task and retries; nothing stays `in_progress` |
| M3 | Health, combined progress and computed deadlines | M1 | a read-only investigation keeps its budget; a tool loop gets nudge → wind-down → retry; a long but progressing task is never interrupted; a silent session winds down, then stops; type deadlines and history widening are used; the permission-ask timeout is enforced |
| M4 | Retry, backoff, reassignment | M1, M3 | bounded per class and in total; permission failures never retry; reassignment keeps history and respects cooldown |
| M5 | Checkpoints and resume | M1, M2 | restore uses hashes and quarantine; hard-deny paths are never restored; a restart resumes instead of restarting the stage |
| M6 | Scheduling, dependencies, claims | M1 | the live-claim unique index holds under a forced race; cycles are refused at creation; independent tasks respect the concurrency limit; tick query count drops (measured) |
| M7 | Usage, cost, budgets | M1 | real payload mapped; replay changes no total; warning and hard limit behave as §11.4; a hold needs a user decision to clear |
| M8 | Hardening, docs, evidence | M1–M7 | pragma and lock-retry changes in place; restart drill recorded; full suite green; Phase 2 permission tests unchanged |

### 17.2 Complexity estimate

| Step | Size | Rough effort | Main risk |
| --- | --- | --- | --- |
| 3.1 | M | 2–3 days | reordering `_execute()` without breaking the Phase 2 guard |
| 3.2 | L | 4–5 days | server behaviour after a restart; mitigation: verified endpoints only, two-probe rule |
| 3.3 | M | 2 days | false-positive idle detection |
| 3.4 | M | 2 days | subtle counter regressions; needs the migration backfill |
| 3.5 | L | 3–4 days | restore safety and disk growth |
| 3.6 | S–M | 1–2 days | index creation on existing claims |
| 3.7 | M | 2–3 days | payload assumptions; mitigated by the verified schema |
| 3.8 | S | 1 day | none |

Total ≈ 17–22 working days, plus the test suite work in §16 (about 38 tests). The largest
single risk is not performance; it is the restart reconciliation, because it is the only part
that depends on the vendor's behaviour under a process that died.

### 17.3 Test effort

- ~33 new tests, of which 4 are chaos-style restart tests.
- 2 updated tests: the Phase 2 execution-status assertions move to `state`.
- Migration test on a database built at `b3d7e1a9c5f2` with history.

---

## 18. Migration and backward-compatibility risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| `uq_live_claim` creation fails on duplicate claim rows | migration aborts | the migration deduplicates first, reports the count, and aborts only if it cannot release cleanly |
| `state` backfill maps an unknown legacy status | row has no state | unknown → `failed` with `reason_code="legacy_unknown"`, logged in the migration output; no row deleted |
| Dual `status`/`state` drift | readers disagree | both written in one transaction by `transition()`; a consistency check runs at boot and reports mismatches |
| Old `[auto-*]` tags still in text | double counting | counters come from columns only; the migration parses once |
| Frontend reads `executions[].status` | unchanged | `status` still written; new fields are additive |
| Checkpoint disk usage | large repositories | size and count caps, retention, pruning; a truncated manifest is marked and never treated as complete |
| Reconciliation interrupts a session that would have succeeded | one task retried | history is read **before** the interrupt; a DONE report completes the task |
| SQLite `synchronous=NORMAL` on power loss | last commits of telemetry may be lost | task state transitions and completions are committed before the prompt returns; the documented trade-off is telemetry-only |
| A long checkpoint write blocks the tick | scheduling jitter | checkpoint writes run in a worker with a 5 s budget per file and are skipped when a previous write is still running |
| Rollback after a partial phase | schema ahead of code | every step is additive and independently revertible; `downgrade()` drops only Phase 3 objects |

---

## 19. Final review

### 19.1 Does this align with Phase 2?

Yes. Every Phase 2 control is kept and used, not replaced:

- The broker still decides every permission request, default-deny.
- `file_claims` gains a unique index instead of a bypass.
- `snapshot_workspace` / `verify_and_recover` keep their rules; the snapshot is now persisted,
  which makes the guard survive a restart (it currently does not).
- `STAGE_REPAIR_SCOPES` and grants are untouched; `**` stays invalid.
- Retired agents stay refused.
- The decision service is not touched; recovery still records a CTO decision and one
  notification, and never advances a stage.

### 19.2 How active sessions are reconciled after a restart

In one sentence: by taking ownership of each active execution row, asking the server what that
session is now, and then either re-attaching to it, finishing from its history, resuming from a
verified checkpoint, or leaving it unresolved with dispatch held. Section 7.2 is the decision
tree; sections 7.4–7.6 explain why it cannot create or duplicate a session.

### 19.3 Designs that could bypass permission enforcement (rejected)

- *"Grant `**` during recovery so the repair can finish."* Rejected: recovery uses
  `STAGE_REPAIR_SCOPES`.
- *"Skip the guard on resume because the snapshot is lost."* Rejected: the snapshot is
  persisted as a checkpoint; if it is unusable, the task is blocked, not allowed.
- *"Let the budget pause be approved by a human."* Rejected: it is dispatch throttling with a
  notification.
- *"Trust the recovered session's last message as the deliverable."* Rejected: the
  verification gate and the guard run exactly as in a normal completion.
- *"Auto-retry a permission failure with a different agent."* Rejected: `permission` is not
  retryable.
- *"Interrupt every session on boot, then retry."* Rejected (revision 1 position): it throws
  away paid work, forces checkpoints and restores, and can leave a half-written tree. Re-attach
  is cheaper and safer.
- *"Run a second dispatcher for throughput."* Rejected: the lease forbids it.

### 19.4 Race conditions and duplicate dispatch

Covered in §14 with a uniqueness argument for sessions. The two changes that matter most:
commit the execution row before creating the session, and hold a lease.

### 19.5 Complexity and testing requirement

16–21 working days of implementation and about 33 tests, including four restart simulations.
The suite must stay green at the end of each step; each step reports real results.

### 19.6 Mandatory Phase 3 vs optional future work

**Mandatory (this phase):**

1. Lease, durable execution state, lifecycle state machine (§4.2, §4.3, §5, §6).
2. Boot reconciliation: re-attach a running session, complete from history, resume from a
   checkpoint, keep an unreachable session unresolved with dispatch held (§7).
3. Progress-based health detection, computed per-type deadlines with history, wind-down before
   any stop, agent cooldown (§8).
4. Structured retry, backoff, bounded reassignment (§9).
5. Persisted pre-session and post-task checkpoints, resume decisions (§10).
6. Query-level scheduling cleanup, cycle check at creation, claim unique index (§12.3).
7. Correct usage mapping, idempotent persistence, aggregation, warning and hard budgets with a
   user decision to resume (§11).

**Optional, later:**

- A session-list-based orphan audit (needs a vendor endpoint; only useful as a diagnostic).
- Per-tool-call checkpoints.
- Git-commit checkpoints on a private branch (touches the user's repository; needs a decision).
- A usage dashboard screen (Phase 8).
- Multiple dispatcher workers or a real queue (only with a measured need, §12.1).
- Automatic task splitting when a budget is hit (a decision-service feature, Phase 4).

---

## 20. Decision review (revision 1 questions, now resolved)

Five decisions were open in revision 1. Each one is stated as a decision, with the
alternatives, the recommendation, the reasoning, the operational risk and the cost of choosing
wrongly. Decision 1 is already settled by the user's revision 2 direction; decisions 2–5 become
the design baseline when you authorize implementation.

| # | Decision | Options considered | Resolved choice | Status |
| --- | --- | --- | --- | --- |
| 1 | What to do with a live orphan session after a restart | interrupt always; re-attach and monitor; do nothing | **Re-attach and monitor** | Settled by user (A) |
| 2 | How to bound session duration | one fixed 30 min; fixed per type; computed from type + heartbeat + progress + history | **Computed, progress-aware** | Recommended |
| 3 | What the hard budget limit does | warn only; pause and auto-resume; hold and require a user decision | **Warn, then hold with a user decision** | Recommended |
| 4 | Whether `status` and `state` coexist | replace now; dual-write one phase; keep both forever | **Dual-write one phase** | Recommended |
| 5 | Checkpoint retention | keep all; last 1; last 2 per task | **Last 2 per task** | Recommended |

### 20.1 Decision 1 — orphan session policy

**Question.** When the backend restarts and finds an execution whose OpenCode session still
exists, should it interrupt that session, or re-attach to it and keep monitoring?

**Alternatives.**

- A. Interrupt on sight, then retry the task. Simple, one code path, no ownership question.
- B. Re-attach: read the actual session state, keep monitoring a running session, complete from
  a finished session, resume from a checkpoint for a failed one, and hold when the state is
  unknown.
- C. Do nothing and let the operator decide. Explicit, but it stalls a running organisation.

**Recommended.** B.

**Reasoning.** A session is the unit of work the user paid for. Interrupting it converts a
recoverable state into a retry: new tokens, new chance of an inconsistent tree, a checkpoint
restore that may conflict with a third party. Re-attach is feasible with the endpoints already
verified in Phase 2: the event stream is global, the message history is readable, and the
prompt and interrupt endpoints are in use. The only new requirement is that the broker can
rebuild its context from the database row, which Phase 3 needs anyway for durability.

**Operational risk.** Two processes could monitor the same session, or two completions could
race. Both are closed by the lease, the per-row ownership epoch (§7.6) and the terminal-state
transition guard. A re-attached stuck session holds a slot until the progress rules stop it;
that is bounded by §8.

**Cost of choosing wrongly.** Choosing A throws away work that was already paid for, increases
retry volume and raises the chance of a half-written workspace. Choosing C leaves an
autonomous system idle and needs a human for a routine event.

**Status.** Settled by requirement A. The design no longer interrupts on boot.

### 20.2 Decision 2 — execution deadlines

**Question.** Should each session have one fixed wall-clock limit, a fixed limit per task type,
or a deadline computed from task type, heartbeat age, last meaningful progress and execution
history?

**Alternatives.**

- A. One fixed limit (today: 30 minutes for every task).
- B. One fixed limit per task type.
- C. Computed limit: type base, widened by the 95th percentile of past runs of the same type,
  capped absolutely, extended while real progress continues, with a wind-down before any stop.

**Recommended.** C, with B as the floor when there is no history.

**Reasoning.** A single number cannot fit a 3-minute documentation task and a 50-minute test
suite. History is the only cheap, real signal of how long a type takes. Progress is the only
signal that separates slow from stuck. The absolute ceiling (`ORCH_DEADLINE_ABS_MAX_S`, 4 h)
keeps a wrong estimate from holding a slot for ever.

**Operational risk.** A bad history estimate can extend a genuinely stuck task. Mitigated by:
the progress definition requires a workspace change, not just tool calls; the idle timeout is
independent of the deadline; extensions are capped at two per attempt. A first-run task has no
history and uses the base value, so the change is safe on an empty database.

**Cost of choosing wrongly.** Too tight: healthy work is killed, retried and paid for twice,
and the stage never finishes. Too loose: a stuck agent holds capacity, blocks its scope and
delays the stage while spending tokens.

### 20.3 Decision 3 — budget behaviour at the hard limit

**Question.** When a configured hard token or cost limit is reached, should the system only
warn, pause dispatch and resume automatically, or hold the scope and require an explicit user
decision to resume?

**Alternatives.**

- A. Warn only. Nothing stops.
- B. Pause dispatch for the scope and resume automatically at the next period.
- C. Warn at 80 %, and at 100 %: stop dispatch, wind down running sessions safely, keep
  checkpoints and history, and require one explicit user decision to resume.

**Recommended.** C.

**Reasoning.** A hard limit is only a limit if work stops at it. Automatic resume at the next
period re-spends without anyone deciding, so the limit is a speed bump. A user decision matches
the existing manual stage boundary: the user already controls when a major stage starts, and
spend is the same kind of boundary. It is one endpoint call on one object, with a required
reason, recorded in the audit chain and in the decision log. It is not an approval queue and it
adds no per-task gate.

**Operational risk.** A project can sit held until the user acts. Mitigated by: a notification
at the warning and at the hold, `/health` reporting holds, the recovery report listing them,
and running sessions still finishing their current work through the wind-down window.

**Cost of choosing wrongly.** A (warn only) means unbounded spend. B means the limit is
bypassed by waiting one period. A hard stop with no wind-down loses the current session's work
and leaves a tree without a report.

### 20.4 Decision 4 — dual `status` and `state` columns

**Question.** Should `task_executions.status` be replaced by the new `state` immediately, or
should both be written for a period?

**Alternatives.**

- A. Replace now. One vocabulary, no drift.
- B. Dual-write for one phase, remove `status` in a later phase.
- C. Keep both permanently.

**Recommended.** B.

**Reasoning.** `status` is read by the task detail endpoint, the metrics router and the
frontend. Phase 3 already changes dispatch, recovery and the guard; changing the read contract
at the same time mixes two failure modes and makes a rollback harder. Dual-write costs one
assignment inside `transition()`, and a boot consistency check reports any mismatch.

**Operational risk.** Drift between the two columns. Mitigated by a single writer
(`transition()`), one transaction, and a startup check that reports mismatches instead of
hiding them.

**Cost of choosing wrongly.** A breaks readers and makes a rollback to Phase 2 unsafe. C leaves
two vocabularies for ever and every future reader has to know which one is true.

### 20.5 Decision 5 — checkpoint retention

**Question.** How many checkpoints should be kept per task, given that each one copies changed
files to disk?

**Alternatives.**

- A. Keep all checkpoints. Best rollback, unbounded disk.
- B. Keep only the newest.
- C. Keep the last 2 per task, plus the checkpoint referenced by the current attempt, with
  blobs older than 30 days removed.

**Recommended.** C.

**Reasoning.** Resume needs the newest checkpoint. A second one is needed when the newest is a
partial write from a killed session. Two covers both and bounds growth to roughly two workspace
copies per active task. Reference counting protects a checkpoint an active execution still
points at, so retention cannot delete live state.

**Operational risk.** An old task cannot be rolled back to an arbitrary earlier point. Mitigated
by: the task's own deliverable and report record, and the fact that a completed task does not
need its checkpoints.

**Cost of choosing wrongly.** A grows without bound and can fill the disk, which would stop the
whole system. B can delete the only usable checkpoint when the newest one is corrupt or
partial.

---

## 21. Final implementation safety confirmation

| Guarantee | How this design keeps it | How it is checked |
| --- | --- | --- |
| **No Phase 2 security guarantee is weakened** | the policy module stays the only write authority; the broker stays default-deny; claims gain a unique index (stronger); the guard gains a persisted image (stronger); grants, hard-deny and quarantine are unchanged; re-attach restores context, not authority (§13.1, §13.2) | the Phase 2 tests `test_permissions.py` and `test_coordination.py` run unchanged; new tests 40–42 cover the restore path |
| **Existing projects and executions stay compatible** | the migration is additive; no row is deleted; `status` is dual-written for one phase; legacy `[auto-*]` text stays as history; `EXECUTION_STATUSES` values remain readable; retired agents stay retired; the backfill never guesses an unknown status | migration test on a database built at `b3d7e1a9c5f2` with history (§16 row 33) |
| **The staged F-33 change is untouched** | this design changes no file; implementation of §6 reorders `_execute()` only after your authorization, adds code around the F-33 fix, and does not revert or re-stage it. The index keeps `service.py` at 54 insertions / 41 deletions until you commit | `git diff --cached --stat` before and after each milestone |
| **Alembic is the only schema authority** | one new revision with `down_revision = b3d7e1a9c5f2`; `init_db()` keeps using `alembic upgrade head`; no `Base.metadata.create_all()` anywhere, including in tests and the checkpoint code | review + the migration test |
| **No automatic major-phase progression** | `_advance_project()` and `_advance_stage()` are not touched. Recovery, resume, retry, budget hold and reconciliation never import or call them. A stage advances only when its tasks complete, inside the existing driver, and the user still starts each major stage | an import-graph test plus `test_recovery.py::test_recovery_never_advances_stage` |
| **No unnecessary external infrastructure** | one SQLite file, one local checkpoint directory, the existing asyncio loop. The lease is a table row, not a service. No Redis, no Celery, no broker, no extra daemon. No new Python package; checkpoints use `os.replace` and `os.fsync` from the standard library | dependency review: `pyproject`/requirements unchanged |
| **Organisation size unchanged** | no new agent, no new department, no new role | `test_org_seed.py` stays at 15 active agents |
| **Data protection** | checkpoints live outside the workspace, are never served by the API, and never contain `.env`, keys or secrets: those paths are hard-denied and are listed without a blob | test 41 |

No implementation starts before your explicit authorization, and no step of Phase 3 may be
merged with a change that weakens any row of this table.

## 22. Remaining unresolved risks

These are known and accepted for Phase 3. Each one has a monitor or a bound; none of them can
cause an unauthorised write or a duplicate session.

| # | Risk | Impact | Bound or monitor |
| --- | --- | --- | --- |
| R1 | OpenCode exposes no verified session-status endpoint, so the verdict comes from message history and growth | A session that changes nothing for a long time can be classified late | verdict is conservative; no action on doubt; interval capped by the idle timeout and the hard cap |
| R2 | Message and tool-part shapes may change in a future OpenCode version | Progress and report parsing degrade | unknown shapes produce `unknown`, never an action; one log per session; re-check after each OpenCode upgrade |
| R3 | Progress scoring is heuristic | An unusual but healthy run can be declared slow, or a clever loop can hide | P3/P5 weight, extension budget, loop ladder, and the absolute cap |
| R4 | Loop signature normalisation is approximate | A slightly varied repeat can escape detection | idle timeout is the backstop; no permission effect |
| R5 | Checkpoint atomicity assumes a local filesystem (`os.replace` is atomic on one volume) | A checkpoint on a network share can be damaged | the checkpoint directory must be on local disk; the integrity hash marks a damaged manifest `invalid` and the previous one is used |
| R6 | Restore after a crash can meet a manual user edit | The task blocks for repair instead of resuming | by design: third-party changes are never overwritten; the top-agent recovery path handles it |
| R7 | A usage event lost during a crash undercounts tokens | Budgets are conservative, not exact financial accounting | usage is re-derived at the next event; holds are recorded with the measured value; not a billing guarantee |
| R8 | Multi-worker behaviour is argued and unit-tested, not proven on a real second process | A future deployment change could surprise | the lease, the epoch CAS and the standby rule are tested (§16 rows 46–47); Phase 10 can run a real two-process drill |
| R9 | Retention keeps two checkpoints per task | No deep rollback for old work | reported; a completed task does not need a checkpoint |
| R10 | `synchronous=NORMAL` in WAL | A machine power loss can lose the last commits | task state changes are committed before the prompt returns; only telemetry may lose the last few rows |
| R11 | Restart tests simulate a crash inside one process | A real `kill -9` drill is not in this suite | Phase 10 end-to-end check; the simulation still exercises the durable rows and the decision tree |
| R12 | SQLite remains the only writer engine | Throughput ceiling | adequate for one dispatcher and ≤ 5 sessions; the documented trigger for review is §12.1 |

## 23. What was inspected for this design

Code read in full or in the relevant parts:

- `backend/app/orchestrator/service.py` (all 2091 lines), `permissions.py`, `stages.py`,
  `prompts.py`, `report.py`.
- `backend/app/governance/policy.py`, `backend/app/opencode/client.py`, `events.py`,
  `runner.py`, `backend/app/opencode/fake.py`.
- `backend/app/tasks/engine.py`, `backend/app/tasks/router.py`,
  `backend/app/metrics/router.py`.
- `backend/app/decisions/service.py`, `backend/app/models.py`, `backend/app/db.py`,
  `backend/app/config.py`, `backend/app/main.py`.
- `backend/alembic/versions/b3d7e1a9c5f2_phase2_permissions.py` and the revision chain head.
- `backend/tests/conftest.py`, the Phase 2 test list and the Phase 2 report.
- The installed OpenCode v2.2.0 binary, for the `session.usage.*` schema.

Nothing in the repository was modified, staged or committed for this document other than this
new file.
