# Phase 7 — Repository-first completion: implementation report

Date: 2026-12-17

## Reused functionality

- `app/github/service.py`: repository URL parsing, token resolution, pinned
  checkout (`ensure_repo_checkout`), workspace/repo Git conventions.
- `app/github/discovery.py`: repository discovery and context packets (unchanged).
- `app/projects/router.py`: manual phase start/complete, pinned `phase.started` /
  `phase.completed` GitHubActivity records, evidence endpoints, completion report
  and phase history.
- `app/quality.py`: Phase 6 quality engine and its six gates (`completion_evidence`,
  `independent_review`, `tests`, `security`, `requirements_traceability`,
  `deliverables`) remain the central gate mechanism.
- `app/evidence.py`: machine-readable completion evidence and self-approval check.
- `app/governance/policy.py`: runtime `check_write` agent scope enforcement.
- `Requirement` / `RequirementCoverage` / `TaskDeliverable` / `TaskExecution` models.
- Existing authentication middleware and route-security rules (deny-by-default,
  CEO-only mutations, authenticated reads).

No database schema change or migration was required. Migration head remains
`i3c4d5e6f7g8`.

## New functionality

### `backend/app/repository.py`

Read-only repository verification module using real local Git (no network, no
commits, no pushes, no fabricated SHAs):

- `repository_identity(db, project)` — configured repository owner/name/URL,
  working branch, local checkout presence, HEAD SHA, current branch, detached
  state, dirty files, pinned active-phase commit/branch and stale detection.
  Statuses: `verified`, `stale`, `failed`, `blocked`, `pending`. Missing checkout
  is reported as `blocked`, never verified.
- `git_change_summary(repo, base_sha)` — parses `git status --porcelain -uall`
  plus `git diff --name-status <base>..HEAD` into added, modified, deleted,
  untracked and changed files.
- `verify_reported_changes(...)` — compares agent-reported deliverable files
  with actual Git changes; flags reported-but-unchanged files, lists unreported
  changes, and rejects paths outside the agent write scope via
  `governance.policy.check_write`. Tasks with no code changes (analysis/docs/
  configuration) are not auto-failed; expected deliverables are checked instead.
- `verify_phase_deliverables(db, project, phase_number)` — repository-backed
  deliverable verification: resolves paths inside the workspace or repo checkout
  with path traversal protection, checks file existence, accessibility and
  non-empty content (whitespace-only files fail), and rejects `MISSING:` markers.
  Accepts summary-only deliverables only when a real summary exists.
- `requirement_traceability(db, project)` — maps requirements to coverage,
  tasks, deliverables and resolved repository files.
- `validate_evidence_repository(db, project, payload)` — verifies an optional
  `repository` evidence section (`repository`, `branch`, `commit_sha`, `files`)
  against actual Git state. Rejects false commit metadata, wrong branch,
  wrong repository identity, files not found, and unverifiable evidence when no
  checkout/HEAD is available.
- `repository_verification(db, project, phase_number)` — full read-only snapshot
  combining identity, pinned context, Git changes, change verification,
  deliverables and traceability.

### Quality engine integration (`backend/app/quality.py`)

- Existing `deliverables` gate now also performs repository-backed file checks
  when a real local checkout exists, and reports `repository_backed`.
- Added seventh gate `repository_verification`, evaluated when a local checkout
  exists or when evidence claims repository state:
  - repository identity must be `verified` (not stale/failed/blocked),
  - completion evidence must include a matching `repository` section,
  - reported deliverable files must match real Git changes.
- Projects without a local checkout (existing mocked/legacy tests) get
  `status: pass, applicable: false` with an explicit details message so no
  success claim is fabricated in the verification API (which reports
  `blocked`/`pending` instead).
- All Phase 6 gates and blockers keep working; failed mandatory gates still
  return HTTP 409 from phase completion and never auto-advance.

### Evidence integrity (`backend/app/evidence.py`, `projects/router.py`)

- `record_evidence(..., extra_errors=...)` merges repository errors into
  `validation_errors`; invalid repository evidence is stored with `valid=false`.
- Evidence POST audit details now include `repository_errors`.
- Requirement coverage evidence text now includes linked deliverable files
  (`app/orchestrator/service.py::_link_requirement_coverage`).

### API

- New read-only endpoint:
  `GET /api/projects/{project_id}/repository/verification?phase_number=1`
  returns repository identity, pinned phase context, Git changes, reported-change
  verification, deliverable verification, requirement traceability, quality gates
  and `completion_eligible`. It performs no Git or repository mutation, and
  validates `phase_number` (400 on invalid value). Authentication/RBAC is
  enforced by the existing deny-by-default middleware (anonymous → 401; agents
  and auditors can read; mutations remain CEO-only).
- `POST /api/projects/{id}/evidence` now validates repository metadata claims.
- `POST /api/projects/{id}/phases/{n}/complete` response includes
  `repository_verification` summary; phase completion report includes
  `repository`, `repository_changes` and `repository_deliverables`.
- No secrets or tokens are included in verification responses.

### Frontend (minimal)

- `frontend/src/lib/api.ts`: added `getRepositoryVerification`.
- `frontend/src/pages/ProjectDetail.tsx`: added a read-only
  `RepositoryVerificationPanel` in the existing Repository tab showing status
  (verified/pending/failed/blocked/stale), branch, pinned/head SHA, stale flag,
  changed files, missing deliverables, traceability and gate results.

## Permission and security behavior

- Verification is read-only (local `git rev-parse`, `status`, `diff`, file stats).
- No automatic commits, pushes, branch changes or PR creation were added.
- Scope enforcement reuses `governance.policy.check_write`.
- Existing route authorization matrix still passes (`test_route_security.py`).
- Evidence metadata is verified against the real checkout; unverifiable claims
  are rejected.

## Tests executed

Command:

```
cd backend && python -m pytest tests/test_repository_verification.py \
  tests/test_quality_engine.py tests/test_phase_flow.py \
  tests/test_operations_security.py tests/test_pinned_workspace.py \
  tests/test_git_api.py tests/test_github_branch.py tests/test_route_security.py -q
```

Result: 42 passed, exit code 0. New file `tests/test_repository_verification.py`
has 8 tests covering: identity verified/blocked/wrong repository/wrong branch and
stale detection, added/modified/deleted/untracked changes, false reported files,
out-of-scope path rejection, evidence false commit/wrong file/unverifiable
metadata, missing/empty deliverable blocking completion, successful verification
permitting completion without auto-advance, phase history accuracy, stale
context blocking completion, traceability to repository files, optional
deliverable handling, unauthenticated 401 and no secret leakage.

Frontend: `cd frontend && npx tsc --noEmit` → exit code 0.

## Not executed / limitations

- No real GitHub network call or OpenCode/Freebuff agent execution was run; tests
  use temporary local Git repositories and FastAPI TestClient/mocks.
- Frontend changes were typechecked but not visually inspected in a browser.
- The full backend suite was not rerun; earlier wider runs had pre-existing
  environment failures due to missing optional `docx` module in
  `test_intake.py::test_extraction_pdf_docx_xlsx` and docx cases in
  `test_ui_references.py`. Those were not fixed or reclassified.
- Repository-backed gates require a local checkout under `<workspace>/repo`
  (or `<workspace>/.git`). Projects using mocked/remote-only checkouts report
  repository verification as `blocked` in the new API and do not get a false
  verified status, while legacy phase-flow tests remain green.
- No commit/push/merge/deployment automation was introduced; result commit SHAs
  are only reported when a real commit exists at HEAD.

## Phase 7.1 — Verification and Hardening

Date: 2026-12-17

### Audit findings

- `backend/app/models.py` diff only adds the four Phase 4 decision-intelligence
  columns (`phase`, `confidence`, `impact`, `result`) on `Decision`. They are
  already covered by the untracked migration
  `i3c4d5e6f7g8_phase_4_decision_intelligence.py` (revision `i3c4d5e6f7g8`,
  revises `h2b3c4d5e6f7`). No Phase 7 schema change exists, so no new migration
  was needed. `scripts/verify_migrations.py` checks upgrade → downgrade base →
  upgrade and reports `MIGRATION_CHECK_OK` (head `i3c4d5e6f7g8`).
- A GitHub-configured project with no local checkout was previously given
  `repository_verification: preset, applicable: false`, so legacy-style completion
  could bypass repository verification.
- Evidence review/test/security fields were only checked structurally and
  against implementer names; reviewer identity, commit binding, execution
  references and security verification kind were not checked.
- Repository verification outcomes were logged only, not persisted in the
  existing hash-chained audit log.

### Missing-checkout handling and repository applicability

- `repository_configured(project)` derives applicability from the current
  `github_repo_url` / owner+name fields, not from the creation date. A legacy
  project that later receives a repository becomes subject to verification at
  once.
- `evaluate_quality_gates` now uses three cases:
  - **GitHub repository configured, no usable checkout** → gate fails with
    `repository_status: blocked`, `verification_status: blocked`,
    `blocked: true`, `applicable: true`. Evidence without a repository section
    cannot bypass it; phase completion returns 409 with the repository detail.
  - **Checkout present but inaccessible** (`.git` exists, HEAD unreadable) →
    `repository_identity` returns `blocked`; same blocking gate.
  - **Legacy project with no repository integration and no repository claim** →
    gate `status: not_applicable`, `applicable: false`;
    `repository_identity` reports `pending` (never `verified`). Phase completion
    keeps its earlier lifecycle compatibility. `quality_blockers`,
    `quality-gates` and `completion_eligible` treat genuinely not-applicable
    gates as satisfied.
- Manual phase start/complete ordering, pinned SHAs and no-auto-advance are
  unchanged. `test_phase_flow.py` now uses a real temporary checkout for its
  repository-backed project.

### Evidence authenticity improvements

`evidence.py` adds trusted-context validation (`validate_evidence_context`,
`validate_review_context`, `validate_tests_context`, `validate_security_context`),
called by the evidence POST endpoint and by quality gates 1–4:

- **Identity**: payload `project_id`, `phase_number`, `phase_key` and
  repository-section equivalents must match the target project/phase.
- **Independent review**: reviewer must not match any agent assigned to a phase
  task (any task status). When the request principal is an agent, the reviewer
  field must match the authenticated agent identity; an agent cannot override
  trusted identity with agent-supplied fields. A `review.execution_id` must
  reference a successful `TaskExecution` of this project, and the reviewer must
  match that execution's agent. Self-approval stays rejected.
- **Stale/fabricated review**: for repository-backed completion the review must
  carry `commit_sha` matching the real HEAD or pinned phase commit; an old
  commit or missing checkout claim fails as stale/unverifiable.
- **Test evidence**: `execution_id` must reference a successful, completed
  `TaskExecution` in the project; invalid/failed execution references are
  rejected. Passed/failed/skipped counts must be non-negative integers and a
  passing status cannot report failed tests. Timestamps must be valid. For
  repository-backed completion `execution_id` and `commit_sha` are required and
  the commit must match real HEAD/pinned state.
- **Security evidence**: `verification`/`method`/`evidence_type` classifies
  `executed_check`, `reviewed_report` or `assertion`. Repository-backed
  completion requires an executed check or reviewed report; a bare agent
  assertion is rejected. Gate output reports `verification_kind`.
- **Verification levels**: the verification API exposes `verification_levels`
  separating repository evidence, file existence, deliverable content
  inspection and requirement acceptance. Repository/file checks never claim
  requirement acceptance; `requirement_acceptance` stays
  `coverage_linked_only` / `not_proven_by_repository`.
- Legacy projects without repository integration keep Phase 6 compatibility:
  commit/execution binding is required only where repository state can be
  verified, while invalid execution references, self-approval and contradictory
  counts are rejected everywhere.

### Persistent repository audit history

Reuses the existing hash-chained `app.audit.service.audit` (no new model or
migration; existing `/api/governance/audit` CEO/auditor access rules apply):

- `record_repository_audit` writes actions `repository.verification_succeeded`,
  `_blocked`, `_stale`, `_failed`, `_pending` with project ID, phase number,
  task/execution IDs when known, actor, repository (credentials redacted),
  branch, HEAD/pinned SHA, status, failure reason, stale flag, secondary events
  (`repository.context_stale`, `repository.branch_mismatch`,
  `repository.commit_mismatch`, `repository.deliverable_verification_failed`,
  `repository.requirement_traceability_failed`, `repository.evidence_claimed`,
  `repository.verification_started`, `phase.completion_blocked_by_repository`,
  `phase.completion_permitted`) and timestamp.
- `complete_phase` records `phase.completion_blocked` (with
  `blocked_by_repository`) or `phase.completion_permitted` and the repository
  outcome; `start_phase` records verification initiation; evidence POST records
  repository claims with validity.
- The read-only verification GET audits only when the state signature changes,
  so repeated polling does not add rows. It never mutates repository or project
  state, never writes tokens, and never exposes credentials.

### Tests

New `backend/tests/test_phase71_hardening.py` (7 tests) plus updated
`test_repository_verification.py` (8) and `test_phase_flow.py` (3):
GitHub-configured missing checkout blocks completion and is audited,
inaccessible repository blocks, legacy compatibility retained, repository added
later becomes mandatory, repository success requires all other gates, spoofed
reviewer identity, self-approval, stale review commit, fabricated/failed test
execution, contradictory test counts, wrong test commit, security assertion,
mismatched project/phase evidence, audit dedupe and chain validity.

Command:

```
cd backend && python -m pytest tests/test_repository_verification.py \
  tests/test_phase71_hardening.py tests/test_quality_engine.py \
  tests/test_phase_flow.py tests/test_operations_security.py \
  tests/test_pinned_workspace.py tests/test_git_api.py \
  tests/test_github_branch.py tests/test_route_security.py -o addopts="" -q
```

Result: 49 passed, exit code 0. `tests/test_decisions.py`: passed (exit 0).
`python scripts/verify_migrations.py`: `MIGRATION_CHECK_OK` (exit 0).
Frontend files were not changed in Phase 7.1; no TypeScript run was needed.

### Remaining limitations

- No real GitHub network call or OpenCode execution was run. Test-execution
  evidence is tied to persisted `TaskExecution` rows and Git state, not to a
  live test runner transcript.
- Legacy projects without repository integration keep compatibility and are
  marked `not_applicable`; they are not repository-verified.
- Audit records are written through the existing DB append-only chain; the
  verification GET still appends an audit row on state change (never on
  unchanged polling).

## Remaining work (Phase 8–10)

- Phase 8 frontend transformation and richer repository/verification UI.
- Phase 9 deeper automation/e2e validation against real GitHub and OpenCode runs.
- Phase 10 production hardening, observability and operational runbooks.
