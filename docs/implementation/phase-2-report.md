# Phase 2 implementation report

Date: 2026-12-12
Baseline: `f98084c` (staged F-33 fix preserved, not committed)
Status: implemented and fully verified against a live OpenCode v2.2.0 server and a
migrated database with history. Phase 3 not started.

## What was built

### 1. Runtime permission enforcement

- `backend/app/governance/policy.py` is the single policy. Pure functions, no I/O, default-deny.
  - `check_write`, `check_read`, `check_shell`, `check_action`, `scopes_overlap`.
  - Hard-deny list runs before every allow and grant: `.env`, `.git/config`, keys and certificates, `opencode.jsonc`, `.opencode/**`, `AGENTS.md`, `backend/app/org/catalog.py`, `backend/app/governance/**`.
  - Path sandbox: absolute paths, drive letters, `..` escapes and symlink escapes are refused.
  - Shell: compound commands are split on `;`, `&&`, `||`, `|`, `&` and newlines. Every segment must match the profile allowlist. Denylist wins. Unparsable commands (backticks, `$(`, redirects) are refused.
- `permission_rules()` no longer allows `edit **`. It asks for writes, allows only the agent scope and shared files, denies the hard list last.
- `backend/app/orchestrator/permissions.py` is the broker.
  - Every `permission.asked` event is decided by the policy. Missing or unknown data is a reject.
  - An allowed write needs a free file claim.
  - Every decision is written to the audit chain (`permission.decision`).
  - A reply failure or internal error results in a reject, never an allow.
- `backend/app/orchestrator/service.py` wires the broker into the event consumer and starts the claim sweep on every tick.
- `.opencode/agents/*` regenerated from the catalogue; `opencode.jsonc` regenerated with `edit ** ask` and hard denies.

### 2. Concurrency safety

- Dispatch mutex: two different agents with overlapping write scopes never run at the same time in one project.
- `file_claims` table: one live claim per path per project. A second agent gets a reject with a clear reason.
- Claims are renewed by the session heartbeat (`renew_claims` on every event).
- Claims are released on finish, failure and cancellation, and by a 30-minute TTL sweep.
- Workspace guard: a hash snapshot is taken before the session and when the session ends. Unauthorised changes are handled as follows:
  - restore only when the current hash equals the hash the session produced, and no other task holds a claim;
  - re-check the hash immediately before writing;
  - if a third party changed the file, leave it untouched and record `third_party_modified`;
  - if no content backup exists, copy to `.quarantine/<session>/<path>` and remove the file from the tree.
- Per-session record is stored in `task_executions.modified_files`.

### 3. Decision authority

- `approval-manager` is renamed `decision-manager` (Decision Manager / Deputy CTO). The old key is an alias.
- `PROTECTED_KINDS`: security, permission, deployment, scope, requirement, financial, destructive, phase_boundary.
- `auto_resolve_question()` records a protected question as a `proposed` decision with `risk_assessment.protected = true` and leaves the question open. It never writes a "proceed" answer.
- `resolve_decision()` refuses a protected kind for the Decision Manager and the deputy path. A phase boundary is refused for every agent; it needs a human actor.
- Routine decisions now record `confidence` (high/medium/low) and the evidence basis instead of a fixed sentence.
- The decisions module cannot advance a stage; a test checks the source for the stage driver.

### 4. Compact organisation

- 49 agents in 19 departments → 15 agents in 8 departments.
- Old rows are kept with `status = "retired"`. They keep their task and session history.
- `ALIASES` maps 40 old keys to current keys. Seeding retires any row not in the catalogue.
- Retired agents are skipped by dispatch, cannot be patched and are refused by the policy.
- Stage templates and type-eligible lists now use the current keys.

### 5. Model and token control

- `MODEL_BY_TASK_TYPE`: worker for routine work, architect for architecture/security/devops, manager for release/management.
- An explicit non-tier model from Settings wins.
- Worker steps 40 → 30. Complexity delta −10..+20, clamped 12–80.
- Prompt no longer promises "any file in the workspace"; it states the real write scope and the runtime refusal.

## Database migration

Revision `b3d7e1a9c5f2_phase2_permissions.py`, down_revision `f7b9c2d4e6a8`.

- `tasks.write_grants` JSON, nullable.
- `task_executions.modified_files` JSON, nullable.
- Table `file_claims`: id, project_id, task_id, agent_id, session_id, path, created_at, heartbeat_at, released_at, release_reason. Indexes on (project_id, path, released_at), task_id, session_id.

Verified on a fresh database: `alembic upgrade head` runs to `b3d7e1a9c5f2`, the ORM metadata has zero missing tables, and all three schema items exist. Downgrade drops them in reverse order. No `create_all()`.

## Changed files

New:
- `backend/app/governance/policy.py`
- `backend/app/orchestrator/permissions.py`
- `backend/alembic/versions/b3d7e1a9c5f2_phase2_permissions.py`
- `backend/tests/test_permissions.py`
- `backend/tests/test_coordination.py`
- `docs/AGENT_ORGANISATION.md`
- `docs/implementation/phase-2-report.md`

Modified:
- `backend/app/models.py` — `FileClaim`, `Task.write_grants`, `TaskExecution.modified_files`, `retired` status.
- `backend/app/org/catalog.py` — compact agents and departments, aliases, model routing, `steps_for`, enforced permission rules.
- `backend/app/org/seed.py` — retire missing agents, new department managers, Decision Manager settings.
- `backend/app/org/router.py` — active-only lists, retired agent 409, alias-aware detail.
- `backend/app/orchestrator/service.py` — broker wiring, scope mutex, snapshot and guard, claim release and sweep, task model routing, stage grants, retired-aware dispatch, interrupted-execution handling, reply retry.
- `backend/app/opencode/client.py` — permission reply now sends `{"decision": ...}` (integration verification).
- `backend/app/orchestrator/stages.py` — current agent keys, alias-aware `agent_id_for`.
- `backend/app/decisions/service.py` — protected kinds, Decision Manager, confidence, human-only phase boundary.
- `backend/app/agents/generate.py` — real write-scope prompt, hard denies in `opencode.jsonc`.
- `backend/tests/test_agent_files.py`, `test_authority.py`, `test_org_api.py`, `test_org_seed.py` — updated for the compact organisation and new policy.
- `.opencode/agents/*` — 15 regenerated, 34 retired files removed.
- `opencode.jsonc` — regenerated.
- `docs/CURRENT_ARCHITECTURE.md`, `docs/ENHANCEMENT_PROGRESS.md`, design document.

## Test results (observed)

- Backend: `pytest -p no:warnings` → **192 passed** in 41.4 s (was 162; 30 new).
- Frontend: `npm test` → **15 passed, 0 failed**.
- Typecheck: `tsc --noEmit` → exit 0.
- Build: `npm run build` → success.
- Migration on a fresh DB: head reached, zero missing tables.

New security and coordination tests:
- out-of-scope write denied; in-scope allowed; grant limited to its pattern;
- hard-deny holds for every tested agent even with a `**` grant;
- path escape denied; shell allowlist, denylist, compound and substitution refused;
- unknown action and retired key denied;
- claim conflict blocks the second agent; claims release on completion and expiry; heartbeat renews;
- guard restores an out-of-scope write; never overwrites a later third-party write; quarantines a new out-of-scope file;
- protected question stays open; Decision Manager refuses protected kinds; phase boundary needs a human;
- dispatcher serialises overlapping scopes, allows disjoint scopes, ignores other projects;
- broker default-deny and audit row; live event wiring denies out-of-scope and claims an allowed path.

## Integration verification (2026-12-12)

A real OpenCode v2.2.0 server (the version on `PATH`) was started on
`127.0.0.1` with a separate temporary database. No user data was touched.

### 1. Real `permission.asked` payload

Captured from a live session (prompt: "create notes.txt", config
`permission.edit = ask`):

```json
{"id":"evt_...","created":1797058510276,"type":"permission.asked",
 "location":{"directory":"C:\\...\\proj"},
 "data":{"id":"per_26908bdc3001ejok0tfNN2zqIO",
         "sessionID":"ses_...",
         "action":"edit",
         "resources":["notes.txt"],
         "save":["*"],
         "metadata":{"files":[{"file":"notes.txt","status":"added"}]},
         "source":{"type":"tool","messageID":"msg_...","id":"call_..."}}}
```

This matches the parser: `sessionID` and `id` are in `data`, `action` is a
string, and the path arrives as a one-item `resources` array relative to the
session directory. `/openapi.json` confirms the schema
(`Permission.Request`). A multi-item `resources` array is still refused, which
blocks rather than allows.

The reply endpoint takes `{"decision": "once"|"always"|"reject"}`.

### 2. Agent identity and permission resolution

- The 15 generated agents load in OpenCode v2.2.0. `/api/agent` for a copy of
  `.opencode/agents` lists all 15 keys next to the 7 built-ins.
- Sessions created with `backend-developer`, `cto`, `decision-manager` and
  `engineering-manager` all return `200` and echo the requested agent.
- The workspace path is the session `location.directory`; the request paths are
  relative to it, so the policy's path sandbox and the snapshot share one root.

### 3. Authorised and unauthorised writes (live server, real broker)

The orchestrator's own client, parser and policy were run against the live
server with agent `backend-developer` (scope `backend/**`):

| Case | Request | Decision | Reply | Session end | File |
| --- | --- | --- | --- | --- | --- |
| In scope | `backend/app/main.py` | allow, rule `scope` | `once` | `session.execution.succeeded` | written, content `hello` |
| Out of scope | `frontend/evil.tsx` | deny, rule `out-of-scope` | `reject` | `session.execution.interrupted` | absent |

`permission.replied` arrived in both cases. A direct `reject` probe also showed
`session.tool.failed` and no file on disk.

### 4. Broker timeout and failure behaviour

- A reply that raises is retried once, then the session is interrupted, so a task
  fails fast instead of waiting 30 minutes. Test: reply raises, `interrupt` is
  called once and the reply is attempted twice.
- `session.execution.interrupted` now ends the wait with a failure. Before this
  fix a rejected permission left the task waiting for the full prompt timeout.
- An event for a session with no context is answered with `reject`; a request
  with no id is ignored; any internal error replies `reject`.

### 5. Migration on a database with history

Built a database at `f7b9c2d4e6a8`, inserted one project, three agents (two with
keys that Phase 2 retires), one finished task, its execution and one activity
event, then ran `alembic upgrade head`:

- revision `f7b9c2d4e6a8` -> `b3d7e1a9c5f2`;
- all five row counts unchanged (1 / 3 / 1 / 1 / 1);
- `tasks.write_grants`, `task_executions.modified_files` present and `NULL` for
  old rows;
- `file_claims` created with all ten columns and the three indexes;
- the historical task keeps `status = done` and its old assignee, and the
  execution keeps its status and summary.

### 6. Aliases and retired agents after migration

Running `seed_organization` on the migrated database:

- `approval-manager` and `business-analyst` rows are kept with
  `status = "retired"`; their task and execution history still points at them;
- `resolve_agent_key('approval-manager')` -> `decision-manager`,
  `resolve_agent_key('business-analyst')` -> `product-manager`;
- 15 active agents after seeding, the three original rows still present.

### 7. Git state

- `git log` unchanged at `f98084c`; nothing committed.
- Staged: only `backend/app/orchestrator/service.py` (54 insertions, 41
  deletions) - the F-33 fix, untouched and still staged.
- Unstaged/untracked: the Phase 2 work only.

### Defects found and fixed in this pass

1. **Permission reply body** (`backend/app/opencode/client.py`): sent
   `{"reply": ...}`. OpenCode v2.2.0 answers `400 Missing key at ["decision"]`,
   so no decision ever reached the server and every asked permission hung.
   Now sends `{"decision": ...}` and maps an unexpected value to `reject`.
2. **Interrupted executions** (`backend/app/orchestrator/service.py`):
   `session.execution.interrupted` was not handled, and a rejected permission
   ends that way. The waiter now treats it as a failure.
3. **Reply failure** (`backend/app/orchestrator/service.py`): a failed reply only
   logged a warning. It now retries once, then interrupts the session.

New tests (5) use the captured live payload: parse, claim and reply for the real
shape (allow -> `once`, deny -> `reject`), the reply body, the interrupted event,
and the failed-reply interrupt. Backend suite: **192 passed** (was 187).

## Outstanding risks

1. The payload parser accepts several event shapes, and a shape it does not know
   is refused. A future OpenCode version may change the shape again; the failure
   mode is a blocked task, never an unauthorised write. Re-check after an
   OpenCode upgrade.
2. The workspace snapshot reads content up to 64 MB per session. Large repositories pay a start cost; files over 512 KB have no content backup and are quarantined, not restored.
3. `task_executions.modified_files` is capped at the last 500 changes.
4. Claims are cleared on restart only by the TTL sweep; a crash leaves them for up to 30 minutes. Durable session recovery is Phase 3.
5. The approvals API and data still exist for compatibility. No human approval gate remains in the flow, and the Decision Manager replaces the approval manager. Removing the screens is Phase 8.
6. `_scope_conflict` reads write scope from the catalogue, not the database, so a manual Settings change to `write_scope` does not change enforcement. That is deliberate: the database copy must not weaken the policy.
7. Token usage is not recorded. `session.usage.updated` carries `data.tokens.input`,
   `data.tokens.output` and `data.cost`, but `_extract_usage` looks for other key
   names, so `task_executions` token columns stay empty. Permission decisions,
   claims and cost limits are unaffected. This is a telemetry gap for Phase 3;
   it was not changed here.
