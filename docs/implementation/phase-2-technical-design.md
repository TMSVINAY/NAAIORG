# Phase 2 — Technical design: enforced permissions and compact organisation

Status: design only. No application code changed. Waiting for approval.
Baseline: `f98084c`, migration head `f7b9c2d4e6a8`.
Decisions taken from the user's Phase 1 review: code-derived register accepted; manual control only for the 8 stages; 11–15 agents; upload fully removed with a safe migration (Phase 7); runtime enforcement; no conflicting concurrent writes; decision manager limited by security and phase boundaries.

## 1. Scope boundary

Phase 2 delivers four things:

1. Runtime enforcement of agent write scope and shell profiles.
2. A guard against two agents writing the same file at the same time.
3. A compact organisation of 15 agents in 8 departments, with old keys aliased.
4. Decision-manager limits and model/token routing.

Out of scope for Phase 2 (later phases, as agreed):
- Document upload removal and its migration (Phase 7).
- Manual stage start gate (Phase 5). Phase 2 only adds the boundary check that a decision may never advance a stage.
- Durable session recovery (Phase 3). Phase 2 keeps the current in-memory registries.

## 2. Where enforcement happens today

Facts verified in code:

- `backend/app/org/catalog.py::permission_rules()` builds the real permission list. It starts with `deny *`, then adds `edit *` and `edit **` allow for every agent, then the agent's `write_scope` as allow. So the scope has no effect: everything inside the workspace is allowed. `write_scope` only appears in the prompt (`agents/generate.py`, `orchestrator/prompts.py`).
- `SHELL_ALLOWLISTS` and `SHELL_DENYLIST` are used only to write prompt text. The comment says "the scanner checks every compound sub-command", but no scanner exists.
- `opencode.jsonc` has four rules only: deny `external_directory *`, deny `shell git push *`, allow `skill *`, allow `browser *`.
- `OpenCodeClient.permission_reply()` exists, but the orchestrator never consumes `permission.asked` events. `_sessions` and `_waiters` are filled at dispatch; no permission broker runs.
- `_advance_project()` advances a stage on its own. There is no user gate.
- `auto_resolve_question()` always resolves a question. For a new question it writes a fixed sentence ("Proceed using the approved requirements…") and never refuses a security, permission or phase-boundary subject.

## 3. Enforcement design

### 3.1 One policy module

New module `backend/app/governance/policy.py`. Pure functions, no database, no I/O:

- `check_write(agent_key: str, path: str, grants: list[str]) -> Decision`
- `check_shell(agent_key: str, command: str) -> Decision`
- `check_task_scope(agent_key: str, task_type: str) -> Decision`
- `Decision` is a small dataclass: `allow: bool`, `reason: str`, `matched_rule: str`.

Rules:
- Path normalisation first: reject absolute paths, `..` escapes, symlinks that leave the workspace, and drive-letter paths. This mirrors the existing intake path sandbox.
- Hard deny for every agent (`HARD_DENY_PATTERNS`), checked before any allow:
  `.env`, `.env.*` (except `.env.example` read), `**/.git/config`, `**/*.pem`, `**/*.key`,
  `opencode.jsonc`, `.opencode/**` (agents and config), `AGENTS.md`,
  `backend/app/org/catalog.py`, `backend/app/governance/**` — this blocks permission self-modification.
- Allow only if the path matches `write_scope` of the agent, or a task grant, or a small set of shared files (`shared/status.md`, `shared/decisions.md`).
- Deny message is explicit: "path is outside your write scope; report BLOCKED or request a grant". This text goes back to the agent through the permission reply.
- Shell: split the command on `;`, `&&`, `||`, `|` and newlines. Every part must match exactly one allowlist prefix (glob prefix match) and must not match any denylist pattern. Empty allowlist means deny all. A command that cannot be parsed is denied.

Policy is read from the catalogue, not from the database. An agent cannot change it at runtime. The database copy (`agents.permission_rules`) is for display only.

### 3.2 Three enforcement layers

Layer 1 — session rules. `permission_rules()` changes:
- Keep the broad `deny *`.
- Replace `edit *` / `edit **` allow with `ask` for paths outside the scope.
- Add `deny` for the hard-deny patterns above, appended last so they win.
- Keep the scope allow list.
- Shell: allow only the allowlist, `deny` the denylist, and `ask` anything else. Today "ask" never happens; after this change it does, and the broker decides.

Layer 2 — permission broker (the runtime gate). New `backend/app/orchestrator/permissions.py`:
- The event consumer (`_consume_events`) gets a branch for `permission.asked`.
- Broker looks up the session context from `_sessions` (task, project, agent), loads the task grants, calls `policy.check_*`, writes an audit row and an `ActivityEvent`, then calls `permission_reply(session_id, request_id, "once" | "reject")`.
- Timeout: if the broker cannot decide within `permission_ask_timeout_s`, reply `reject`. Deny is the safe default.
- No self-approval: broker never allows a hard-deny pattern, even with a grant.
- An allow reply is also blocked when a file claim for that path is held by another agent (see 3.3).

Layer 3 — post-execution check (defence in depth). In `_execute()`, before the prompt, record a hash snapshot of workspace files (bounded: tracked files plus files under the agent scope, not `node_modules`). After the session finishes:
- Diff the snapshot.
- Any changed path that `policy.check_write()` rejects is a violation: restore the file from the snapshot, mark the execution failed with `permission violation: <path>`, write an audit row, and emit an activity event.
- The task goes to `blocked` with a reason, not silently to `completed`.

This layer catches a bypass in the OpenCode service. It does not replace Layer 2.

### 3.3 Concurrency guard

Two mechanisms:

1. Task-level scope mutex (cheap, prevents most conflicts). In `_dispatch()`, a task is not dispatched if another running task in the same project has an overlapping `write_scope` and a different agent. Overlap = shared literal folder prefix (`backend/**` vs `backend/app/**`). Same agent is allowed up to `max_parallel_tasks`.
2. File claims (precise). New table `file_claims`:
   `id, project_id, task_id, agent_id, path, session_id, created_at, released_at`.
   - The broker inserts a claim on an allowed edit.
   - If a live claim for the same path exists from another task, the broker replies `reject` with "file is being written by another agent; wait or report BLOCKED".
   - Claims are released in the execution `finally` block and by the watchdog after `FILE_CLAIM_TTL_S = 1800`.

No file locking at the OS level. The orchestrator is the only writer gate. Manual edits by the user are outside this guard, as agreed.

### 3.4 Task grants

Recovery and management tasks need cross-folder repair rights (for example `TOP-REC-*`). Add `tasks.write_grants` (JSON list of globs).

- Only the dispatcher creates grants, from a fixed table `GRANTS_BY_TASK_KIND` (for example `top-recovery` → `**` minus hard-deny).
- Grants are recorded in the task row, so they are auditable.
- Grants never include hard-deny paths.
- The decision manager may not add grants. A security subject may not be granted.

## 4. Decision manager authority

`backend/app/decisions/service.py`:

- Add `PROTECTED_KINDS = {"security", "permission", "destructive", "scope_change", "phase_boundary", "production_deploy"}`.
- `auto_resolve_question()` returns without resolving when the classified kind is protected. It creates a decision record with status `proposed`, `escalation_required = True`, and leaves the question open for the user. It never writes "proceed" for a protected subject.
- For routine technical questions: replace the fixed fallback sentence with a record that states the evidence it used (SRS excerpt path, prior decision id, or "no evidence found"). Add `confidence` to the decision payload: `high` when a prior decision or document excerpt exists, `low` otherwise. A low-confidence routine decision still resolves, and the record says so.
- Phase boundary: the decision service has no call path to `_advance_stage`. Add an assertion-like guard and a test that the decision module does not import the orchestrator stage driver. Stage start stays a user action (Phase 5 adds the endpoint; Phase 2 only keeps the boundary closed).
- Security: `resolve_decision()` refuses `decided_by = "approval-manager"` for protected kinds. It records the refusal.

## 5. Compact organisation: 49 → 15

Departments: 8 (Executive, Product, Architecture, Engineering, QA, Security, DevOps, Delivery).

| New key | Name | Merges (old keys) | Write scope | Shell |
| --- | --- | --- | --- | --- |
| `cto` | CTO | `cto` | `reports/**`, `shared/**` | readonly |
| `approval-manager` | Approval Manager / Deputy CTO | `approval-manager` | `reports/**`, `shared/**` | readonly |
| `chief-ai-officer` | PM / Orchestrator | `chief-ai-officer`, `agent-monitor` | `reports/**`, `shared/**` | readonly |
| `product-manager` | Product Manager | `product-manager`, `business-analyst` | `product-management/**`, `shared/**` | none |
| `solution-architect` | Solution Architect | `solution-architect`, `api-architect`, `database-architect` | `architecture/**`, `shared/**` | readonly |
| `ui-ux-designer` | UI/UX Designer | `ui-ux-architect` | `design/**` | none |
| `engineering-manager` | Engineering Manager | `engineering-manager` | `reports/**`, `shared/**` | readonly |
| `frontend-developer` | Frontend Developer | `frontend-developer` | `frontend/**` | dev |
| `backend-developer` | Backend Developer | `backend-developer`, `integration-engineer` | `backend/**`, `database/**` | dev |
| `database-engineer` | Database Engineer | `database-developer` | `database/**`, `backend/**/migrations/**` | dev |
| `qa-engineer` | QA Engineer | `qa-manager`, `functional-tester`, `api-tester`, `ui-automation-tester`, `performance-tester`, `regression-tester` | `testing/**`, `reports/**` | test |
| `security-engineer` | Security Engineer | `security-manager`, `app-security-auditor`, `dependency-security-auditor`, `code-security-reviewer` | `security/**`, `reports/**` | readonly |
| `devops-engineer` | DevOps Engineer | `devops-manager`, `infrastructure-engineer`, `ci-cd-engineer`, `docker-engineer`, `deployment-engineer`, `monitoring-engineer` | `devops/**`, `Dockerfile*`, `docker-compose*`, `.env.example` | ops |
| `technical-writer` | Technical Writer | `documentation-manager`, `technical-writer`, `api-documenter`, `user-documentation-writer` | `documentation/**` | readonly |
| `release-manager` | Release Manager | `release-manager` | `releases/**`, `reports/**` | readonly |

Retired (10 business departments and their agents): `rd`, `finance`, `hr`, `marketing`, `sales`, `customer_support`, `data_analytics`, `legal`, `strategy`, `innovation`. They take no delivery task today; their duties move to `solution-architect` (R&D), `chief-ai-officer` (strategy, HR capacity) and `approval-manager` (legal, finance escalation).

Compatibility, as the user asked:
- `ALIASES: dict[str, str]` maps every old key to its new key.
- `seed_organization()` keeps old rows and sets `status = "retired"`, so task history and reports still resolve to a name.
- `AGENT_BY_KEY` keeps alias resolution, so `agent_id_for()` and `TYPE_ELIGIBLE_AGENTS` work with old keys.
- `.opencode/agents/*.md` is regenerated; retired agent files are removed from the generated folder only (not from user projects).
- The org API and UI filter on `status != "retired"`.

Self-approval rules keep their meaning: `security-engineer` cannot fix code, `engineering-manager` cannot approve security, `qa-engineer` cannot approve its own requirements.

## 6. Model and token optimisation

- `MODEL_TIERS` stays (three free models in use). Add `MODEL_BY_TASK_TYPE` in the catalogue:
  classification, documentation, simple fix → `worker`;
  architecture, security review, complex debugging → `architect`;
  arbitration, recovery, planning → `manager`.
- `_execute()` resolves the model in this order: `task.model_override` → `MODEL_BY_TASK_TYPE[task.type]` → `agent.model_id`.
- Steps: worker 30 (from 40), architect 40, manager 45, chief 60. Lower steps mean a bounded run.
- Default `max_parallel_tasks` for workers: 2 (from 3). Global ceiling stays 5.
- Prompt size: keep current caps. Remove the duplicated scope text from the prompt once enforcement is real (one source of truth).
- Record `model_used` (exists) and add token usage from `session.usage.recorded` events to the execution row if the event carries numbers. This is read-only and not a new behaviour; verify the event shape first, otherwise skip.

## 7. Affected modules

New:
- `backend/app/governance/policy.py` — policy functions.
- `backend/app/orchestrator/permissions.py` — broker, claims, audit.
- `backend/alembic/versions/<rev>_phase2_permissions.py`.
- `backend/tests/test_permission_policy.py`, `test_permission_broker.py`, `test_coordination.py`.
- `docs/AGENT_ORGANISATION.md` — the 15-agent table (Phase 2 output).

Changed:
- `backend/app/org/catalog.py` — 15 agents, 8 departments, aliases, model-by-task map, hard-deny list, `permission_rules()` rewritten.
- `backend/app/org/seed.py` — aliases, retire missing agents, no destructive delete.
- `backend/app/agents/generate.py` — regenerate prompts from the new catalogue; remove stale files.
- `backend/app/orchestrator/service.py` — broker branch in the event consumer; scope mutex in `_dispatch()`; snapshot and post-check in `_execute()`; grant assignment; release claims.
- `backend/app/models.py` — `file_claims`, `tasks.write_grants`.
- `backend/app/decisions/service.py` — protected kinds, confidence, refusal record.
- `backend/app/org/router.py` — filter retired agents.
- `opencode.jsonc` — add hard-deny rules for `.opencode/**`, `AGENTS.md`, `opencode.jsonc`; keep existing rules.
- Tests that assert 49 agents or old keys: updated deliberately, not weakened.

Not touched: intake and upload (Phase 7), stages and phase control (Phase 5), frontend screens (Phase 8).

## 8. Database migration

One new Alembic revision, `down_revision = "f7b9c2d4e6a8"`. No `create_all()`.

- `tasks.write_grants` — JSON, not null, default `[]`.
- `file_claims` — `id` (PK), `project_id` (FK projects, index), `task_id` (FK tasks, index), `agent_id` (FK agents), `session_id` (nullable), `path` (text), `created_at` (int), `released_at` (nullable int). Index on `(project_id, path, released_at)`.
- `agents.status` already exists; retirement is a data change, not schema.
- Downgrade drops the table and the column.

Data migration inside the same revision: nothing. Seeding handles retirement at start-up, and `write_grants` defaults to `[]`.

## 9. Compatibility risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Removing `edit **` allow | Agents that legitimately cross folders now get `ask` | Broker approves scope + grants; recovery task gets `**` grant |
| Broker failure or slow event stream | Session waits, then times out | Broker timeout answers `reject`; watchdog releases claims; test covers a missing event |
| Old agent keys in existing tasks | Task cannot resolve its agent | `ALIASES` resolution in `agent_id_for()`, seeding keeps retired rows |
| Org tests assert 49 agents | Test failures | Update the assertions as part of the phase, state the new expected values |
| Existing projects with `.opencode/agents` copies | Old agents still visible inside a project workspace | Regenerate workspace seed files on start-up from the new catalogue |
| Prompt drift | Different model behaviour | Prompts are generated, not hand-edited; one rendering test |
| File snapshot on large workspaces | Slow dispatch | Bound the snapshot to the agent scope plus tracked files; skip `node_modules`, `.venv`, `dist` |
| SQLite write contention with claims | Failed claim inserts | Short transactions, retry once, then deny |

## 10. Acceptance criteria

Phase 2 is done only when all of these are observed:

1. An edit outside the agent's `write_scope` is refused by the broker, the file is unchanged, and an audit row exists. Test: `test_permission_policy.py::test_out_of_scope_edit_denied`.
2. `.env`, `opencode.jsonc`, `.opencode/**`, `AGENTS.md` and `backend/app/org/catalog.py` are refused for every agent, including with a grant. Test: `test_hard_deny_blocks_every_agent`.
3. A shell command outside the allowlist is refused; `rm -rf`, `git push` and `curl` are refused; a compound `ls && rm x` is refused. Test: `test_shell_allowlist_and_denylist`.
4. Two agents writing the same path: the second gets `reject` and a blocked task, and the first completes. Test: `test_coordination.py::test_conflicting_write_is_rejected`.
5. Claims are released at execution end and by the TTL sweep. Test: `test_claims_released`.
6. A protected question (security, permission, phase boundary) is not resolved by the decision manager. Test: `test_decision.py::test_protected_question_not_auto_resolved`.
7. The organisation seeds 15 active agents in 8 departments, and every old key resolves through the alias map. Test: `test_org_seed.py` updated.
8. Generated agent files match the catalogue; no stale file remains. Test: `test_generate.py`.
9. `_advance_stage` is not reachable from the decision or policy modules. Test: import check.
10. Full backend suite passes (`pytest -q`), frontend `npm test`, `tsc --noEmit` and `npm run build` pass. Any changed test is reported with its old and new expectation.

## 11. Open questions for the user

1. Grants for recovery tasks: allow `**` (minus hard deny), or limit to the folders of the failing stage?
2. Retired business agents: keep their rows as `retired`, or delete them after a backup? Keeping them is recommended for history.
3. Step limits: accept the lower values (worker 30), or keep 40 to avoid truncated runs?

## 12. Approved corrections (implemented)

The user approved the design with these changes. Where the sections above conflict, this section wins.

1. Recovery grants are limited to the failing stage's folders (`STAGE_REPAIR_SCOPES`). An unrestricted `**` grant is never valid and is ignored.
2. Retired agents keep their rows with `status = "retired"`. Aliases and historical task/session resolution are kept. Retired rows never receive new tasks and cannot be patched.
3. Worker default is 30 steps, adjustable by task complexity (−10 to +20, clamped 12–80) and by an explicit model choice.
4. The hash guard is concurrency-safe: a file is restored only when its current hash equals the hash the session produced, and no other task holds a claim. Hashes are re-checked immediately before writing. A later third-party write is never overwritten and is recorded as `third_party_modified`.
5. Modified files are tracked per session in `task_executions.modified_files`, with before and after hashes.
6. When safe restoration is impossible, the unauthorised change is copied to `.quarantine/<session>/<path>` and removed from the tree.
7. Claims renew by heartbeat on every session event and are released on completion, failure, cancellation and a 30-minute TTL sweep.
8. The broker is default-deny, including an internal error path that replies `reject`.
9. `approval-manager` is renamed `decision-manager`. No human approval gate remains in the workflow; the approval routes stay only for old data compatibility.
10. The Decision Manager is refused for security, permission, destructive, scope and phase-boundary subjects. A phase boundary needs a human actor.
11. Executive hierarchy is flat: the CTO is the single root, and reporting lines are only those declared in the catalogue.
