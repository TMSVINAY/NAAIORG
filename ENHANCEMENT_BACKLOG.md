# ENHANCEMENT_BACKLOG.md

**Baseline (verified at commit `51d3d94`):**
- Backend: 281 collected, 277 passed, 3 failed, 1 skipped.
- Frontend: 15 tests passed; TypeScript `tsc --noEmit` passed.
- Catalogue: 15 agents (compact), 8 departments (compact); live runtime counts override older lists.
- OpenAPI: 115 paths.
- `ENHANCEMENT_BACKLOG.md`: untracked.

---

## Execution Order

1. **Shell test-policy mismatch** — resolve deny-by-default vs 3 permission tests (update tests or implement strict exact-command confinement; document decision).
2. **CI** — run full backend and frontend suites from the repo root; verify no-regression after policy change.
3. **Verify restart recovery** — prove restart recovery, live session-context reconstruction, stale-worker handling, orphan-session cleanup.
4. **RBAC route coverage** — verify all auth/project/phase/decision routes have test coverage; name exact router files.
5. **Manual phase control & repository-first flows** — verify `start_phase`/`complete_phase` UI/API; repository/branch is primary source; upload-endpoint removal verified.
6. **Observability, budgets, long-term enhancements** — budgets, audit chain, secrets rotation, backup/restore.

---

## Gap Summary (with exact file:line references)

| # | Gap | Decision / Status | File:Line |
|---|-----|-------------------|----------|
| 1 | **Shell test-policy mismatch**<br>Three permission tests expect `npm test` / `python -m pytest -q 2>&1 | tee results.log` to be allowed, conflicting with deny-by-default `shell-allowlist` policy. | **Partial** — update tests to expect denial for arbitrary Python/npm/node execution (safer default). Do **not** add broad `python *`/`npm *`/`node *` allowlist entries. | `backend/tests/test_permissions.py:71` `test_shell_allowlist_and_denylist`<br>`backend/tests/test_permissions.py:83` `test_shell_safe_read_test_git_and_redirect_are_allowed`<br>`backend/tests/test_permissions.py:108` `test_real_v251_shell_payload_is_reassembled_and_checked` |
| 2 | **Session revocation — CEO global revocation UI/API**<br>`revoke_all_sessions()` exists; password change already revokes sessions. Missing: CEO-facing API/UI + route tests for global revocation. | **Partial** — `revoke_all_sessions()` and password-change revocation are implemented; remaining work is CEO UI/API and route tests. | `backend/app/auth/service.py:192` `revoke_all_sessions()`<br>`backend/app/auth/router.py:227` password change revokes sessions |
| 3 | **Restart-safe orchestration — prove recovery**<br>Durable state, checkpoints, lifecycle, leases, ownership epochs already exist. Remaining: prove restart recovery, live session-context reconstruction, stale-worker handling, orphan-session cleanup. | **Needs verification** — verify/extend: durable checkpoints (`backend/app/orchestrator/checkpoints.py`), dispatcher lease (`backend/app/orchestrator/lease.py`), lifecycle close-orphan (`backend/app/orchestrator/lifecycle.py:337`), `_recover_orphans` (`backend/app/orchestrator/service.py:283`), `_watchdog_stale_executions` (`backend/app/orchestrator/service.py:452`), `_cleanup_stale_agents` (`backend/app/orchestrator/service.py:1130`). |
| 4 | **RBAC route coverage**<br>Verify all auth/project/decision/ticket/phase routes have test coverage; name exact router files instead of “API registry audit.” | **Needs verification** — routes exist in the named files below; full route-by-route test coverage is not yet proved. Repository-first upload removal is implemented separately (see Corrected Claims 6). | `backend/app/auth/router.py`; `backend/app/projects/router.py`; `backend/app/decisions/router.py` (prefix `:24`); `backend/app/governance/router.py` (prefix `:32`); `backend/app/audit/service.py:96` `append_hash_chain`, `:171` `verify_audit_chain` |
| 5 | **Manual phase control**<br>`start_phase`/`complete_phase` routes exist at `/phases/{phase_number}/start` and `/phases/{phase_number}/complete`. | **Implemented** — paths verified at `projects/router.py:542-543` (`start_phase`) and `:637-638` (`complete_phase`). | `backend/app/projects/router.py:542` `start_phase`<br>`backend/app/projects/router.py:637` `complete_phase` |
| 6 | **Catalogue compact counts vs older lists**<br>Compact `DEPARTMENTS` (8) and `AGENTS` (15) at `catalog.py:1871-1872` override the older full lists; live runtime counts are authoritative. | **Implemented** — compact lists are the live runtime source; no agent/compaction claim reframe needed. | `backend/app/org/catalog.py:1522` `COMPACT_DEPARTMENTS`<br>`backend/app/org/catalog.py:1550` `COMPACT_AGENTS`<br>`backend/app/org/catalog.py:1871` `DEPARTMENTS = COMPACT_DEPARTMENTS`<br>`backend/app/org/catalog.py:1872` `AGENTS = COMPACT_AGENTS` |
| 7 | **Secrets rotation / re-encryption**<br>`load_or_create_key`, `_encrypt/_decrypt`, `set_secret` set `last_rotated_at` but no key-rotation/re-encryption function found. | **Needs verification** — `backend/app/governance/secrets.py`; no key-rotation function identified; decide on implementation. |
| 8 | **Backup/restore CI integration**<br>`create_backup`/`restore_backup` exist in `governance/backup.py`; routes in `governance/router.py:281,304,329,342`; not yet in CI. | **Needs verification** — add CI coverage. |
| 10 | **Frontend screen coverage**<br>`DiscussionRoom`, `DecisionCentre`, `DocumentationCentre` lazy-load from `Collaboration.tsx`; all call real APIs; no broad “unsupported screens” claim supported. | **Implemented** — `frontend/src/App.tsx:88-94` routes `/discussion`, `/decisions`, `/documentation`. |

---

## Corrected Claims (every line re-verified against `51d3d94`)

1. **Baseline kept verbatim**: commit `51d3d94`; Backend 281 collected, 277 passed, 3 failed, 1 skipped; Frontend 15 tests passed; TypeScript passed; Catalogue 15 agents, 8 departments; OpenAPI 115 paths; `ENHANCEMENT_BACKLOG.md` untracked.
2. **Shell test-policy mismatch resolved**: the three permission tests (`test_shell_allowlist_and_denylist:71`, `test_shell_safe_read_test_git_and_redirect_are_allowed:83`, `test_real_v251_shell_payload_is_reassembled_and_checked:108`) expect allowances that conflict with the deny-by-default `shell-allowlist` rule. The fix is to **update the tests to expect denial** for arbitrary `npm test` / `python -m pytest` commands — not to add broad `python *`/`npm *`/`node *` allowlist entries.
3. **e2e_run.py removed from gaps**: deleted in `51d3d94`; it is not an unresolved user decision.
4. **Session revocation status corrected**: `revoke_all_sessions()` exists at `service.py:192`; password change at `router.py:227` already revokes sessions. Remaining work is a CEO-facing API/UI for global revocation plus route tests. Mark as **Partial**, not Missing.
5. **Restart-safe orchestration status corrected**: durable execution state, checkpoints, lifecycle transitions, leases, and ownership epochs already exist. Remaining work is to **prove** restart recovery, live session-context reconstruction, stale-worker handling, and orphan-session cleanup. Mark as **verify/extend**, not Missing.
6. **Repository-first status corrected**: repository/branch is already the primary source; upload-endpoint removal is verified (migration `d6b2c9e4a8f1`, test `test_upload_endpoint_is_removed`). Mark as **Implemented/verify-end-to-end**, not “upload remains as a read-only legacy path.”
7. **Catalogue compact counts**: compact `DEPARTMENTS` (8) and `AGENTS` (15) at `catalog.py:1871-1872` are the live runtime overrides; the full lists above them are historical. No 49-agent/19-department claim.
8. **Manual phase control implemented**: `start_phase` at `projects/router.py:542`; `complete_phase` at `projects/router.py:637`. Path is `/phases/{phase_number}/start|complete`, not `/start-phase`.
9. **RBAC route coverage**: exact router files named — `backend/app/auth/router.py`, `projects/router.py`, `decisions/router.py`, `governance/router.py`, `audit/service.py:96/171`. No broad “API registry audit” without naming current files.
10. **Frontend screens**: `DiscussionCentre`, `DecisionCentre`, `DocumentationCentre` at `frontend/src/App.tsx:88-94`; all call real APIs. No unsupported-screens claim supported.

---

## Implementation-Status Table

| Label | How many gaps | Gaps |
|-------|--------------|------|
| **Implemented** | 4 | Repository-first; manual phase control; catalogue compact counts; frontend screen routes |
| **Partial** | 2 | Shell test-policy mismatch; session revocation (CEO global UI/API missing) |
| **Needs verification** | 4 | Restart recovery proof; RBAC route coverage; secrets rotation; backup/restore CI |
| **Missing** | 0 | No gaps labelled Missing after the three corrections above |

---

## Exact File-Reference Table (every gap pinpointed)

| Concern | File | Lines |
|---------|------|-------|
| `test_shell_allowlist_and_denylist` | `backend/tests/test_permissions.py` | 71–78 |
| `test_shell_safe_read_test_git_and_redirect_are_allowed` | `backend/tests/test_permissions.py` | 83–89 |
| `test_real_v251_shell_payload_is_reassembled_and_checked` | `backend/tests/test_permissions.py` | 108–118 |
| `check_shell` deny-by-default rule `shell-allowlist` | `backend/app/governance/policy.py` | 259 |
| `SHELL_ALLOWLISTS` dev profile | `backend/app/org/catalog.py` | 67 |
| `revoke_all_sessions()` | `backend/app/auth/service.py` | 192 |
| Password change revokes sessions | `backend/app/auth/router.py` | 227 |
| `_recover_orphans` | `backend/app/orchestrator/service.py` | 283 |
| `_watchdog_stale_executions` | `backend/app/orchestrator/service.py` | 452 |
| `_cleanup_stale_agents` | `backend/app/orchestrator/service.py` | 1130 |
| `close_orphan` (lifecycle) | `backend/app/orchestrator/lifecycle.py` | 337 |
| `verify_audit_chain` | `backend/app/audit/service.py` | 171 |
| `create_backup` / `restore_backup` | `backend/app/governance/backup.py` | 48, 161 |
| Backup routes | `backend/app/governance/router.py` | 281, 304, 329, 342 |
| `COMPACT_DEPARTMENTS` / `COMPACT_AGENTS` | `backend/app/org/catalog.py` | 1522, 1550 |
| `DEPARTMENTS = COMPACT_DEPARTMENTS` / `AGENTS = COMPACT_AGENTS` | `backend/app/org/catalog.py` | 1871–1872 |
| `start_phase` | `backend/app/projects/router.py` | 542 |
| `complete_phase` | `backend/app/projects/router.py` | 637 |
| `revoke_session` / `revoke_agent_token` | `backend/app/auth/service.py` | 186–209 |
| `change-password` route | `backend/app/auth/router.py` | 209–238 |
| Frontend API `api.ts` routes (Discussion, Decisions, etc.) | `frontend/src/lib/api.ts` | 161–172, 115–119 |
| Frontend `App.tsx` routes | `frontend/src/App.tsx` | 88–94 |
| Frontend `ProjectDetail.tsx` discussion tab | `frontend/src/pages/ProjectDetail.tsx` | 37, 58 |
