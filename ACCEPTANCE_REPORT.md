# NAAIORG — Phase 3 Milestone 1 acceptance report

**Date:** 2026-12-14
**Branch:** `dev` **HEAD:** `619659f21817ba1d4e810679af55b848173a2e87`
**Source of truth:** `docs/implementation/phase-3-technical-design.md`
**Method:** every row below names the test that proves it. A row is PASS only
when that test ran in this session and passed. Code inspection alone is never
PASS.

**Independent audit (second pass, same day):** the whole implementation was
re-checked without editing it. Every suite was re-run from a clean command.
New direct evidence was added for the checkpoint write path: the orchestrator's
own `_execute()` ran under `FakeOpenCode`, and the checkpoint folders it
produced were read back from disk (§3.9, §3.10). No implementation file was
changed by this audit. Staged files: none. Commits: none.

**Verdict: M1 INCOMPLETE.** Durable state, lifecycle, lease, ownership and
checkpoint persistence are implemented and proven. Two capabilities the task
lists under M1 are not implemented here: reconciliation with the live OpenCode
session (design §7.2) and checkpoint restore/resume (design §10.3, §10.4).
The approved design places both in a later milestone, not M1 (§17.1: M2 and
M5). See "Scope conflict" below and "NOT VERIFIED".

No completion percentage is given. The brief defines no weighting for the
criteria, so a single number would be invented. Section 16 gives the status of
each criterion instead.

## 0. Safety inspection (done before any edit)

| Check | Result |
| --- | --- |
| Branch / HEAD | `dev` / `619659f21817ba1d4e810679af55b848173a2e87` |
| `git diff --cached` | **empty** (hash `e3b0c442…b855`, the empty-input hash) |
| `git diff --stat` | 13 modified files, 668 insertions, 243 deletions; all uncommitted working-tree changes |
| `git status --short` | 13 modified, 5 untracked (`checkpoints.py`, `e7c3d1a9b5f2_*.py`, `test_checkpoints.py`, `test_pinned_workspace.py`, `m1_restart_worker.py`) |
| Stashes | `stash@{0}`, `stash@{1}` (pre-existing, untouched) |
| F-33 | **Committed**, not staged. `59f8b21` "major changes" is exactly the reported patch (1 file, 54 insertions, 41 deletions) and `619659f` keeps it. `_complete_project` is still the only writer of `project.status = "completed"` (`service.py:1176`). The hashes quoted in the brief described an index that no longer exists. F-33 was not modified, restaged or reverted. |
| Unrelated user change | `.opencode/agents/product-manager.md` (`steps: 50 → 33`). Left untouched. |

Nothing was staged, unstaged, reset, amended, committed or pushed.

## 1. Durable execution state and lifecycle

**Requirement:** every execution state change is durable, has an append-only
history row, and a duplicate dispatch is refused by the database.

| # | Requirement | Implementation | Direct test | Result |
| --- | --- | --- | --- | --- |
| 1.1 | Durable state machine with compare-and-set | `app/orchestrator/lifecycle.py::transition`, `ALLOWED_TRANSITIONS`; `app/models.py::TaskExecution.state` | `test_lifecycle.py::test_transition_writes_history_and_legacy_status`, `::test_illegal_transition_is_rejected`, `::test_terminal_state_is_final` | PASS |
| 1.2 | Append-only transition history | `lifecycle.record_transition`; model `TaskStateTransition`; table `task_state_transitions` | `test_lifecycle.py::test_claim_persists_state_and_history` | PASS |
| 1.3 | Duplicate active execution refused by the DB index | `uq_active_exec` (partial unique index) in migration `c5a1e8b3d7f2` | `test_lifecycle.py::test_database_refuses_second_active_row` | PASS |
| 1.4 | Claim is committed before any session exists | `app/tasks/engine.py::claim_execution`; `service.py::_execute` step 2 | `test_m1_multiprocess.py::test_two_processes_claim_one_task` (two OS processes, one SQLite file) | PASS |
| 1.5 | Exactly one winner, one controlled conflict, one row | same | same test: one `WON:`, one `LOST:RuntimeError`, `count(*) = 1`, history `[(None,pending),(pending,dispatching)]` | PASS |
| 1.6 | Legacy rows without `state` still work | `LEGACY_ALLOWED_TRANSITIONS`, backfill in `c5a1e8b3d7f2` | `test_lifecycle.py::test_legacy_row_without_state_still_transitions`; `test_m1_migration.py` | PASS |

## 2. Ownership epoch and lease

| # | Requirement | Implementation | Direct test | Result |
| --- | --- | --- | --- | --- |
| 2.1 | Stale worker at epoch 1 cannot write after B took epoch 2 | `lifecycle.set_owner` (`WHERE ownership_epoch = :expected`); `transition` state CAS | `test_lifecycle.py::test_stale_worker_cannot_write_after_ownership_transfer` — A at epoch 1 → B at epoch 2 → A at epoch 1 and 2 both rejected → B at epoch 3 accepted; stale `transition()` also rejected | PASS |
| 2.2 | Ownership transfer cannot be replayed | `set_owner`, `test_ownership_epoch_compare_and_set` | `test_lifecycle.py::test_ownership_transfer_uses_current_epoch` | PASS |
| 2.3 | Acquisition, renewal, release, stale owner | `app/orchestrator/lease.py::acquire/renew/release/is_held_by` | `test_lifecycle.py::test_lease_acquire_renew_release` (b cannot acquire a live lease, b cannot renew or release a's lease) | PASS |
| 2.4 | Expiration and recovery | `lease.acquire` expiry filter | `test_lifecycle.py::test_expired_lease_is_taken_over` | PASS |
| 2.5 | Second process stays standby | `service._lease_required/_lease_held`; `_dispatch`/`_event_consumer` refuse | `test_m1_multiprocess.py::test_two_processes_lease_one_dispatcher` (two processes, exactly one `WON`) | PASS |
| 2.6 | Lease validation before execution | `service._dispatch` early return when the lease is not held | same test; live check: second uvicorn on :8099 logged "lease held … this process serves the API but stays standby" | PASS |

## 3. Checkpoint persistence (new, this session)

Design reference: §5.1 (`checkpoint_id`, `checkpoint_state`), §5.3
(`task_checkpoints`), §10.1, §10.2, §10.3.

| # | Requirement | Implementation | Direct test | Result |
| --- | --- | --- | --- | --- |
| 3.1 | Checkpoint model + table + migration | `app/models.py::TaskCheckpoint`; `alembic/versions/e7c3d1a9b5f2_checkpoint_persistence.py` (guarded upgrade/downgrade) | `test_m1_migration.py::test_migration_with_history_upgrade_downgrade_upgrade` | PASS |
| 3.2 | Manifest with all §10.1 fields | `app/orchestrator/checkpoints.py::save_checkpoint` (execution, task, agent, session, grants, claims, workspace, guard, integrity) | `test_checkpoints.py::test_save_writes_manifest_blobs_and_row` (asserts each identity field), `::test_manifest_records_observed_claims_and_session` | PASS |
| 3.3 | Content references and hashes | `checkpoints._workspace_section`, blobs `blobs/<sha256>` | same tests: every blob exists and its length/hash matches | PASS |
| 3.4 | Hard-deny paths hashed, never blobbed or restorable | `is_hard_denied` in `_workspace_section`; `choose_resume` never treats them as restorable | `test_checkpoints.py::test_hard_deny_file_is_hashed_but_never_blobbed` | PASS |
| 3.5 | Atomic write: `writing` → blobs → manifest → row in one transaction | `save_checkpoint` (`_atomic_write` with `.tmp` + `os.replace` + `fsync`, then row + `complete`) | `test_checkpoints.py::test_save_writes_manifest_blobs_and_row` (no `.tmp` remains) | PASS |
| 3.6 | Incomplete write is not a checkpoint | `load_manifest` refuses a `manifest.json.tmp` | `test_checkpoints.py::test_interrupted_write_is_not_a_checkpoint` | PASS |
| 3.7 | Corrupt data rejected | `validate_checkpoint`: version, `completed_at`, body hash, manifest hash, row hash, identity, workspace root, blobs | `test_checkpoints.py::test_tampered_blob_is_rejected`, `::test_tampered_manifest_hash_is_rejected`, `::test_unknown_version_is_rejected`, `::test_missing_manifest_is_invalid`, `::test_workspace_root_mismatch_is_rejected` | PASS |
| 3.8 | Retention keeps the newest two complete checkpoints | `checkpoints._prune(keep=2)`, runs after the replacement is committed | `test_checkpoints.py::test_retention_keeps_the_newest_two_complete_checkpoints` (seq 2 and 3 kept, oldest folder removed) | PASS |
| 3.9 | Pre-session checkpoint in the write path, after the claim commit and before `create_session` | `service.py::_execute` step 3 | Direct: `test_orchestrator.py` and `test_sprint1_dispatch.py` run `_execute()` under `FakeOpenCode`; the folders they wrote were read back. Every run has a `pre_session` manifest with `execution.state = "dispatching"`, that is, written after the claim (`pending → dispatching`) and before the `running` transition. Command in §10. | PASS |
| 3.10 | Post-task checkpoint only after the terminal transition | `service.py::_execute`, after the terminal state commit | Same read-back: each run has a `post_task` manifest whose `execution.state` equals the final row state — `completed` for the DONE task, `failed` for DEV-M (blocked) and DEV-9 (no report). No run produced a checkpoint that claims `completed` for a failed attempt. | PASS |
| 3.11 | A failure during `save_checkpoint` cannot leave a usable row | `checkpoints.save_checkpoint` marks `checkpoint_state='writing'`, commits, and on any exception rolls back and sets `invalid`; `_execute` catches it so dispatch is not blocked | code path only; no test injects a fault (disk full, `os.replace` error). | **NOT VERIFIED** |
| 3.12 | Crash between manifest write and row commit | The manifest exists with no row, and `checkpoint_state` stays `writing`; `latest_checkpoint()` returns `None`, so `choose_resume` returns `restart_clean`. Safe, but the orphaned folder is never deleted (`_prune` reads rows only). | inspection; no test kills the process at that point. | NOT VERIFIED (safe, but leaks disk) |
| 3.13 | Concurrent checkpoint creation cannot corrupt retention | `UNIQUE (execution_id, seq)` turns a lost race into an exception that marks the row `invalid`; `_prune` keeps the newest two valid rows per **task** and runs after the new row commits. No test runs two writers of the same execution. | inspection only | **NOT VERIFIED** |

## 4. Restart recovery

| # | Requirement | Implementation | Direct test | Result |
| --- | --- | --- | --- | --- |
| 4.1 | Boot recovers valid checkpoints and records the decision | `service._recover_orphans` → `checkpoints.choose_resume`; transition detail keeps `checkpoint_id`, `resume_decision`, `resume_reason` | `test_checkpoints.py::test_a_checkpoint_alone_never_resumes_a_task` | PASS |
| 4.2 | A checkpoint alone never resumes a task | `close_orphan(..., to_state="cancelled")`; no prompt or session call | same test: one execution row, state `cancelled`, no new session | PASS |
| 4.3 | Same outcome when the process really restarts | `tests/m1_restart_worker.py` runs `prepare` and `recover` in separate interpreters | `test_m1_multiprocess.py::test_restart_recovery_in_a_new_process_reads_the_checkpoint` | PASS |
| 4.4 | Live claims re-read at resume time; another task's claim forces repair | `choose_resume` gate 6 → `claim_holder` | `test_checkpoints.py::test_live_claim_by_another_task_forces_repair` | PASS |
| 4.5 | Workspace comparison decides resume vs restore | `choose_resume` (`resume_prompt`, `restore_then_resume`, `needs_repair`, `restart_clean`) | `test_checkpoints.py::test_choose_resume_requires_matching_workspace`, `::test_choose_resume_without_checkpoint_is_clean_restart` | PASS |
| 4.6 | **Reconcile with the live OpenCode session** (re-attach, finish from history, two-probe rule) | not implemented — design §7.2 / milestone M2 | — | **OUT OF SCOPE (M2)** |
| 4.7 | **Restore files / send a resume packet** | not implemented — design §10.3 action, §10.4 / milestone M5 | — | **OUT OF SCOPE (M5)** |

### 4a. The four levels, kept separate

| Level | State here | Evidence |
| --- | --- | --- |
| 1. Durable checkpoint persistence | **DONE** | §3 rows; files and rows survive a process restart (`test_m1_multiprocess.py::test_restart_recovery_in_a_new_process_reads_the_checkpoint`) |
| 2. Restart-time checkpoint validation | **DONE** | `validate_checkpoint` + `choose_resume` on boot; invalid manifests, blobs and hashes are rejected and marked `invalid` (`test_missing_manifest_is_invalid`, `test_tampered_blob_is_rejected`, `test_interrupted_write_is_not_a_checkpoint`) |
| 3. Live session reconciliation | **NOT IMPLEMENTED (M2)** | `_recover_orphans` never calls the OpenCode client. It does not interrupt, delete or re-attach the session. A session left alive by the dead process can still write to the workspace. |
| 4. Actual execution restoration | **NOT IMPLEMENTED (M5)** | No code reads a checkpoint to restore a file or send a resume packet. |

After a restart today the row is `cancelled`, the task is `backlog`, and only a
new claim can run it. The database index `uq_active_exec` still refuses a
second active row for the same task, so a duplicate **execution row** is
prevented. A live OpenCode **session** writing files is not prevented (level 3).

## 5. SQLite test isolation

**Root cause found:** the suite uses one shared database file, and the old
`db` fixture left an open write transaction (a compare-and-set `UPDATE` that
matched no rows) when the test ended. The next test's `DELETE` on another
connection then waited on the lock. The organisation tests then counted an
agent row left over from `test_lifecycle.py::test_compare_and_set_rejects_a_stale_writer`
(agent key `backend-developer-cas`), which produced exactly the seven failures
reported earlier.

**Fix (already in the working tree, extended here):** the `db` fixture always
rolls back and closes its session; `test_lifecycle._no_shared_state` rolls
back before its cleanup; `db.py` uses one timeout (`busy_timeout=30000`), WAL,
`foreign_keys=ON`, and now `synchronous=NORMAL` + `cache_size=-20000` (§12.2).
The eight concurrency tests that need real contention use their own processes
and their own SQLite file (`mp_claim_worker.py`, `m1_restart_worker.py`).

Evidence: full suite `235 passed`, no `database is locked` line anywhere; the
reported agent key is absent from the live database
(`select count(*) from agents where agent_key like '%-cas'` → `0`).

**Audit rerun:** full suite `235 passed in 64.73s`, exit 0. `test_org_api.py`,
`test_org_seed.py` and `test_permissions.py` together: `46 passed`. The seven
named tests were also run alone by node id: `7 passed`.

Risk left by the isolation fix: the suite now shares one database file, so a
test that commits state must clean it up itself. Order-dependent leakage is
possible for a future test that forgets to.

## 6. Organisation tests (the seven reported failures)

All seven pass, run together and inside the full suite:

```
.......  tests/test_org_api.py::test_dashboard_shape
         tests/test_org_api.py::test_agents_list_contains_every_role
         tests/test_org_api.py::test_hierarchy_tree
         tests/test_org_seed.py::test_agent_count_matches_architecture
         tests/test_org_seed.py::test_seeding_is_idempotent
         tests/test_org_seed.py::test_reporting_chain_is_complete
         tests/test_org_seed.py::test_retired_agents_are_kept_and_not_dispatchable
```

Cause of `backend-developer-cas`: a leaked test agent (see §5), not the
catalogue. `grep` finds no `-cas` agent in `app/org/catalog.py` or `seed.py`,
and the expected count stays 15. No assertion or count was changed.

## 7. Commit-pinned GitHub execution

Real local Git repository, GitHub URL rewritten through a temporary
`GIT_CONFIG_GLOBAL` (no network, no global setting changed):

- `test_pinned_workspace.py::test_pinned_checkout_ignores_branch_advance`:
  clone pinned at commit A → `HEAD == A`, `requirement.txt` = `"requirement A"`, sha256 recorded; origin advances to B → the active workspace still has `HEAD == A`, the same content and the same sha256; a new checkout pinned at B has `HEAD == B` and `"requirement B"` with a different sha256.
- `test_pinned_workspace.py::test_task_packet_names_the_pinned_commit`: the
  packet contains `PINNED COMMIT: <A>`, reports that HEAD matches while it does, and after the workspace is moved to B it contains the warning, the text `pinned snapshot mismatch`, still names A, and does **not** contain B.

Status: PASS. Audit rerun: `tests/test_pinned_workspace.py` 2 passed, inside
the 20-passed M1 set. Both tests use real `git` commands and a temporary
`GIT_CONFIG_GLOBAL`; no network call and no global setting change.

## 8. Manual phase execution (must not change)

No change was made to project creation, repository onboarding, phase start or
phase completion. Evidence: `test_intake.py` (onboarding creates no tasks,
`phase_started: False`), `test_project_actions_ui.py` (7 tests: phase actions
are offered, never automatic), `test_orchestrator.py` (15 tests: stage gates do
not auto-advance), `test_lifecycle.py::test_a_checkpoint_alone_never_resumes_a_task`
(no execution starts at boot). No automatic commit or push exists in any path
touched. Status: PASS.

## 9. Phase 2 permission enforcement (no regression)

`test_permissions.py` 18 tests PASS; `test_coordination.py` 11 tests PASS
(default-deny broker, real v2.2.0 `permission.asked` payload, claim + reply,
`decision` field, audit row). The checkpoint code reads `is_hard_denied` and
`claim_holder`; it grants nothing. Status: PASS.

## 10. Test summary (all run in this session)

| Suite | Command | Result |
| --- | --- | --- |
| Backend, full | `cd backend && .venv/Scripts/python -m pytest -p no:warnings tests/` | **235 passed**, exit 0, 69.21 s (audit rerun: 235 passed, 64.73 s) |
| M1 focused set | `pytest tests/test_m1_multiprocess.py tests/test_m1_migration.py tests/test_pinned_workspace.py tests/test_checkpoints.py` | 20 passed |
| Lease, ownership, lifecycle | `pytest tests/test_coordination.py tests/test_stall_recovery.py tests/test_lifecycle.py` | 37 passed |
| Org + permissions | `pytest tests/test_org_seed.py tests/test_org_api.py tests/test_permissions.py` | 46 passed |
| Seven reported org tests (by node id) | `pytest <7 node ids>` | 7 passed |
| Migration worker (standalone) | `.venv/Scripts/python tests/m1_migration_worker.py <tmp>/mig.db` | `MIGRATION_OK`, exit 0 |
| Fresh database, base → head | `alembic upgrade head` on a new file | revision `e7c3d1a9b5f2`; table `task_checkpoints`; columns `checkpoint_id`, `checkpoint_state`; index `ix_checkpoint_task`; FKs to `task_executions.id` and `tasks.id` |
| Checkpoint read-back from a real `_execute()` | `json.load` of every `manifest.json` under the test checkpoint root | 10 manifests: 5 × `pre_session` at `dispatching`, 5 × `post_task` at the final state (`completed`, `failed`) |
| Baseline before changes | same | 217 passed, exit 0 |
| Checkpoints | `tests/test_checkpoints.py` | 14 passed |
| Lifecycle + lease + ownership | `tests/test_lifecycle.py` | 20 passed |
| Multi-process claim / lease / restart | `tests/test_m1_multiprocess.py` | 3 passed |
| Migration up/down/up | `tests/test_m1_migration.py` | 1 passed |
| Pinned workspace | `tests/test_pinned_workspace.py` | 2 passed |
| Frontend typecheck | `npm run typecheck` | exit 0 |
| Frontend build | `npm run build` | exit 0 |
| Frontend tests | `npm test` | 15 pass, 0 fail |
| Application start | uvicorn on 127.0.0.1:8099 | `Application startup complete`, `/api/health` → 200, 0 errors, 0 event-stream drops |

## 11. Database migration details

New revision `e7c3d1a9b5f2` (down_revision `d6b2c9e4a8f1`).

- `task_executions.checkpoint_id` (`String(40)`, null) and
  `task_executions.checkpoint_state` (`String(20)`, null).
- Table `task_checkpoints` with exactly the §5.3 columns,
  `UNIQUE (execution_id, seq)`, index `ix_checkpoint_task (task_id, created_at)`,
  foreign keys `tasks.id ON DELETE CASCADE` and `task_executions.id ON DELETE SET NULL`.
- Guarded: each object is created only if absent, so a database that an older
  `create_all()` start-up already gave these objects is adopted.
- `downgrade()` drops the index, the table and the two columns. Verified by
  `test_m1_migration.py` on a database built at `b3d7e1a9c5f2` with legacy
  history (upgrade → downgrade → upgrade, row counts unchanged).
- Audit rerun, existing database: `tests/m1_migration_worker.py` printed
  `MIGRATION_OK`, exit 0. It seeds Phase 2 rows, upgrades, checks the revision,
  the `running`/`completed`/`failed` state mapping, `ownership_epoch = 0`, the
  empty transition and lease tables, the new table, columns and index, that
  row counts are unchanged, then downgrades, checks the removals, and upgrades
  again.
- Audit rerun, fresh database: `alembic upgrade head` on a new file reached
  `e7c3d1a9b5f2` and created the same table, two columns, one index and two
  foreign keys. No destructive operation ran (`upgrade()` only adds).
- Live database upgraded `d6b2c9e4a8f1` → `e7c3d1a9b5f2`; backup at
  `/tmp/orchestrator_backup_20261214_113800.db`.

## 12. Checkpoint architecture and recovery flow

1. `_execute` commits the execution row (`pending → dispatching`), then writes
   the pre-session checkpoint, then creates the OpenCode session, then
   transitions to `running`.
2. `save_checkpoint`: mark `checkpoint_state='writing'`; write blob files with
   `.tmp` + `os.replace` + `fsync`; build the manifest, set `completed_at`,
   `integrity.body_sha256`, `integrity.manifest_sha256`; write
   `manifest.json` atomically; insert the row and set
   `checkpoint_id` + `checkpoint_state='complete'` in one transaction; prune to
   the newest two.
3. On boot, each active row is closed with `reason_code="restart_orphan"` and
   its checkpoint is validated. `choose_resume` applies the §10.3 gates
   (manifest, both hashes, identity, workspace root, blobs, live claims,
   workspace comparison) and records one of `resume_prompt`,
   `restore_then_resume`, `needs_repair`, `restart_clean` in the transition
   detail.
4. Nothing resumes on its own. The row is `cancelled`, the task returns to
   `backlog`, and only a new, separately claimed attempt can run.

## 13. Scope conflict (reported, not silently resolved)

The brief calls checkpoint persistence "the largest missing M1 requirement".
The approved design puts checkpoint persistence and resume in milestone **M5**
(§17.1: "M5 | Checkpoints and resume | M1, M2"), and session reconciliation in
**M2**. The architecture implemented here follows §5.3 and §10 exactly, but
the design's own milestone labels say this work is later than M1. Where the
brief and the design disagree, this report follows the design and does not
claim M1 complete.

## 14. Remaining risks and NOT VERIFIED items

- **NOT VERIFIED:** reconciliation with the live OpenCode session (re-attach,
  finish-from-history, two-probe rule, per-task hold). Design §7.2, M2.
- **NOT VERIFIED:** checkpoint restore and resume packet. Design §10.3–§10.4,
  M5.
- **NOT VERIFIED:** revalidation of lease and ownership epoch at the moment of
  resume, because no resume path exists yet. `choose_resume` reads claims
  fresh, but the epoch gate has no caller (§10.3 step 8, M5).
- **NOT VERIFIED:** a fault injected inside `save_checkpoint` (§3.11); a crash
  between the manifest write and the row commit (§3.12); two writers of one
  execution at the same time (§3.13).
- **Risk (M2):** a live OpenCode session from the dead process is not stopped,
  so it could keep writing after the task is back in `backlog`.
- `post_task` checkpoint is written by the real `_execute()` path (§3.10) but
  only under `FakeOpenCode`; it has not run against a live OpenCode server.
- Checkpoint folders are never deleted when no row points at them (a crash
  between the two writes), and invalidated rows keep their folders.
- Checkpoint manifests copy the workspace snapshot in memory (Phase 2 rule)
  and cap at 4000 files / 512 KB per blob / 64 MB; `truncated: true` is
  recorded. No large-workspace run was measured.
- SQLite concurrency is proven with two OS processes and one writer at a time
  (WAL). It is not proven for more than one dispatcher; the design forbids that
  configuration on purpose.

## 15. Files changed in this session

| File | Reason |
| --- | --- |
| `backend/app/models.py` | `TaskCheckpoint` model; `checkpoint_id` + `checkpoint_state` on `TaskExecution` |
| `backend/alembic/versions/e7c3d1a9b5f2_checkpoint_persistence.py` | new guarded migration |
| `backend/app/orchestrator/checkpoints.py` | new: write, validate, choose resume, prune |
| `backend/app/orchestrator/service.py` | pre-session and post-task checkpoint in `_execute`; checkpoint review in `_recover_orphans` |
| `backend/app/config.py` | `checkpoint_dir` (`ORCH_CHECKPOINT_DIR`) |
| `backend/app/db.py` | `synchronous=NORMAL`, `cache_size=-20000` |
| `backend/tests/conftest.py` | isolate the checkpoint root per test session |
| `backend/tests/test_checkpoints.py` | new: 14 checkpoint tests |
| `backend/tests/test_pinned_workspace.py` | new: 2 real-Git pinning tests |
| `backend/tests/test_lifecycle.py` | stale-epoch production-path test |
| `backend/tests/test_m1_multiprocess.py` | cross-process restart recovery test |
| `backend/tests/m1_restart_worker.py` | new worker for that test |
| `backend/tests/m1_migration_worker.py` | assert the new head, columns and table, and their removal on downgrade |
| `ACCEPTANCE_REPORT.md` | this report |

## 16. Independent audit decision

| Criterion | Status |
| --- | --- |
| Durable execution state, history, duplicate-dispatch index | PASS |
| Ownership epoch, stale writer refused, lease acquire/renew/expire/release | PASS |
| Two-process atomic claim, two-process lease | PASS |
| Checkpoint model, table, migration (fresh, existing, down, up) | PASS |
| Checkpoint manifest: identifiers, hashes, workspace snapshot, epoch, observations only | PASS |
| Atomic write: tmp + fsync + `os.replace`, row after manifest, incomplete write rejected | PASS |
| Retention: newest two kept, new checkpoint committed before pruning | PASS |
| Write-path order: pre-session after claim / before session, post-task after terminal transition | PASS (read-back of real `_execute()` manifests) |
| Restart: orphan closed as `cancelled`, valid checkpoint found, corrupt checkpoint rejected, no auto-resume | PASS |
| Failures inside the checkpoint writer cannot leave a usable row | NOT VERIFIED (no fault-injection test) |
| Crash between manifest and row; concurrent checkpoint writes | NOT VERIFIED (safe by design; no test) |
| SQLite test isolation and the seven organisation tests | PASS |
| GitHub commit-pinned execution | PASS |
| Phase 2 permission enforcement, manual phase execution | PASS (no regression) |
| Live OpenCode session reconciliation | OUT OF SCOPE (M2) |
| Checkpoint restore / resume execution | OUT OF SCOPE (M5) |

**Decision: M1 is INCOMPLETE against the brief, and COMPLETE against the
approved design's M1 slice.** The design assigns session reconciliation to M2
(§7.2) and restore/resume to M5 (§10.3–§10.4). Everything the design calls M1
for durable state, ownership and checkpoints is implemented and verified. The
brief's M1 wording asks for more than the design's M1; that gap is not a defect
in the code.

Repositories: nothing staged, nothing committed, nothing pushed, no reset, no
amend, no stash changed. F-33 stays in the committed history (`619659f`).
`_complete_project` is still the only writer of `project.status = "completed"`.
`.opencode/agents/product-manager.md` keeps the user's change and was not
touched.

Waiting for explicit authorization before any further work.
