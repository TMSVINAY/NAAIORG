# ENHANCEMENT_BACKLOG.md

**Last verified:** 2026-12-16

## Update: production improvements

- CI workflow added at `.github/workflows/ci.yml`.
- Route-matrix, restart-safety, evidence, operations-security tests added.
- Playwright critical journeys and accessibility checks added.
- Audit anchoring, secret rotation, backup restore drill, budgets, evidence gate, observability and request IDs added.

## Current baseline

- Backend: 281 collected, 280 passed, 1 skipped, 0 failed.
- Frontend: 15 tests passed; TypeScript typecheck passed; production build passed.
- Shell policy: deny-by-default allowlist. Three permission tests now expect denial for unsupported commands.
- `ENHANCEMENT_BACKLOG.md` is tracked in Git.
- Working tree status at review: shell test fix uncommitted.

---

## Open and pending points

| # | Point | Status | Current code and test status |
|---|-------|--------|------------------------------|
| 1 | **Shell test-policy mismatch** | **Implemented** | Tests now expect denial for `npm test`, `python -m pytest`, and the reassembled `python -m pytest` payload. `pytest -q` remains allowed for QA under the `test` profile. See `backend/tests/test_permissions.py:71`, `:84`, `:111`, and `backend/app/governance/policy.py:259`. |
| 2 | **CEO global session revocation API/UI** | **Partial** | `revoke_all_sessions()` exists at `backend/app/auth/service.py:192`. Password change at `backend/app/auth/router.py:227` and CLI reset at `backend/app/cli.py:48` revoke sessions. No CEO API route or UI button exists for global revocation. |
| 3 | **Restart recovery and orphan cleanup** | **Implemented / covered by tests** | Restart recovery in a new process, boot recovery, stale worker rejection, stale epoch protection, and orphan-session close are covered by `backend/tests/test_m1_multiprocess.py:98`, `backend/tests/test_m1_reliability.py:254`, `backend/tests/test_gates.py:120`, and related checkpoint, lifecycle, and stall-recovery tests. |
| 4 | **RBAC route coverage** | **Pending verification** | Auth, project, decision, ticket, governance, and audit routes exist with tests in multiple files. There is no complete route-by-route coverage matrix yet. |
| 5 | **Manual phase control** | **Implemented** | `POST /{project_id}/phases/{phase_number}/start` at `backend/app/projects/router.py:539` and `POST /{project_id}/phases/{phase_number}/complete` at `:634`. |
| 6 | **Catalogue compact counts** | **Implemented** | Compact lists are the live source: `COMPACT_DEPARTMENTS` at `backend/app/org/catalog.py:1521`, `COMPACT_AGENTS` at `:1549`, and aliases at `:1870-1871`. |
| 7 | **Secret key rotation / re-encryption** | **Missing** | AES-256-GCM encryption and value updates exist in `backend/app/governance/secrets.py`. There is no function or route to rotate the encryption key and re-encrypt existing secrets. |
| 8 | **Backup/restore CI integration** | **Partial** | Backup and restore routes exist at `backend/app/governance/router.py:281`, `:304`, `:329`, `:342`. Backup and restore behavior is tested in `backend/tests/test_phase0.py`. No `.github` workflow or CI pipeline exists. |
| 9 | **Frontend screen coverage** | **Implemented** | `DiscussionCentre`, `DecisionCentre`, `TasksCentre`, and `DocumentationCentre` lazy-load from `frontend/src/App.tsx:24-27` and call real APIs. |

---

## Status summary

| Status | Count | Points |
|--------|-------|--------|
| Implemented | 5 | Shell tests, restart recovery, manual phases, catalogue counts, frontend screens |
| Partial | 2 | CEO global session revocation API/UI, backup/restore CI integration |
| Pending verification | 1 | RBAC route coverage |
| Missing | 1 | Secret key rotation and re-encryption |
