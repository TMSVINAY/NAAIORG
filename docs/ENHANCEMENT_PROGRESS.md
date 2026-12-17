# Enhancement progress ledger

Last updated: 2026-12-17

## Status

| Phase | State | Notes |
| --- | --- | --- |
| 0. Inspection | DONE | Baseline verified. |
| 1. Audit | DONE (with one gap) | Original 47-finding report is missing; code-derived register accepted. |
| 2. Permissions and organisation | DONE (verified) | Report: `docs/implementation/phase-2-report.md`. 192 backend tests pass, live OpenCode v2.2.0 integration verified, migration verified on a database with history. |
| 3. Durable orchestration | DONE (verified) | Report: `docs/implementation/phase-3-technical-design.md`. Lease, lifecycle, checkpoints, restart recovery, bounded retries, duplicate-dispatch guard, usage-event parsing and tests verified. Migration head `h2b3c4d5e6f7`. |
| 4. Decision intelligence | DONE (verified) | Decision service with CTO authority, protected subjects, auto-resolution, confidence/impact/result fields. Migration head `i3c4d5e6f7g8`. Security override refusal and field completeness tests pass. |
| 5. Manual phase control | DONE (verified) | Explicit phase start/complete endpoints, prerequisite enforcement, no automatic next-phase execution, phase completion report and history endpoints, failed-gate blocks completion. |
| 6. Delivery quality engine | DONE (verified) | Report: `docs/implementation/phase-6-quality-engine.md`. Independent review no self-approval, six mandatory per-phase quality gates, failed gate blocks completion, real requirement coverage only. Tests: `test_quality_engine.py` 3 passed; wider subset 138 passed (3 pre-existing docx dependency failures). |
| 7. Repository-first requirements | DONE (hardened in 7.1) | Report: `docs/implementation/phase-7-repository-first-completion.md`. Repository-backed completion, evidence integrity, audit history. Tests: 49 passed. |
| 8. Frontend transformation | DONE (verified in 8.1) | Report: `docs/implementation/phase-8-frontend-transformation.md`. Phase 8.1 fixed shared-test-DB agent cleanup, portfolio exception leak, executions N+1, notification mapping and `#deployment` hash, and removed confirmed dead ProjectDetail code. Combined backend 65 passed/0 failed; org alone 15 passed; frontend 38 passed; TS/build pass; Playwright 19 passed. No migration. |
| 9. Security and reliability | NOT STARTED | |
| 10. End-to-end validation | NOT STARTED | |

## Phase 2 summary

- Runtime enforcement: policy module, permission broker, hash guard, quarantine.
- Claims: `file_claims` table, heartbeat renewal, TTL sweep, release on finish.
- Organisation: 15 agents, 8 departments, 40 aliased old keys, retired rows kept.
- Decisions: Decision Manager replaces the approval manager; protected kinds never auto-resolved; phase boundary is human-only.
- Migration: `b3d7e1a9c5f2` (additive, reversible).
- Tokens: model routing by task type; worker steps 30.

## Phase 2 integration verification (2026-12-12)

A real OpenCode v2.2.0 server was started against a temporary database. A live
agent session was asked to write one file inside the agent scope and one file
outside it. The broker answered both from the runtime policy.

- `permission.asked` payload: `requests[].data = {id, sessionID, action,
  resources[], save[], metadata, source}`. The parser reads it correctly.
- Allowed write: reply `once`, `permission.replied`, execution succeeded, file
  written with the expected content.
- Denied write: reply `reject`, `permission.replied`, tool failed, execution
  interrupted, file absent.
- Migration `b3d7e1a9c5f2` on a database with project, task, execution and
  activity history: no row lost, new columns and table present.
- Retired agents keep their rows and history; aliases resolve.

Two Phase 2 integration defects were found and fixed:
`permission_reply` sent `{"reply": ...}` (OpenCode requires `{"decision":
...}`, so every answer was a 400 and the request hung), and the waiter ignored
`session.execution.interrupted` (a rejected permission left the task waiting for
30 minutes).

## Pending defects

- Phase 3 token usage parsing fixed: `_extract_usage` now reads `data.tokens.input / output` and `data.cost` in addition to the legacy key names. Tests in `test_sprint1_dispatch.py` (13 passed) and inline verification confirm the new shape is parsed.

## Phase 3 summary

- Durable execution state: `TaskExecution` carries `state`, `instance_id`, `ownership_epoch`, `checkpoint_id`, `checkpoint_state`, `heartbeat_at`, `locked_at`, `started_at`, `finished_at`, `tokens_in`, `tokens_out`, `cost_usd`, `session_id`, `session_message_count`, `last_message_id`, `terminal_event`.
- Dispatcher lease: `OrchestratorLease` row with TTL expiry; `acquire`, `renew`, `release`, `is_held_by`. Single dispatcher at a time.
- Execution lifecycle: `orchestrator/lifecycle.py` state machine with compare-and-set transitions and append-only `task_state_transitions` history.
- Task engine: `tasks/engine.py` `claim_execution`, `complete_execution`, `fail_execution` with unique `uq_active_exec` partial index.
- Checkpoints: `orchestrator/checkpoints.py` manifest + blob writes, validation, retention, `choose_resume` (resume_prompt / restore_then_resume / restart_clean / needs_repair).
- Boot recovery: `recover_on_boot()` re-attaches or fails orphans; `set_owner` increments ownership epoch.
- Bounded retries: `MAX_AUTO_REASSIGN = 2`, `MAX_AUTO_RESTART = 2`; `_recover_tasks` breaks circular dependencies, reports failure after bounds.
- Stall recovery: `_recover_stalled_projects()` with `STALL_TRIGGER_S`; top-agent recovery for exhausted tasks.
- Duplicate dispatch: `uq_active_exec` partial index plus `claim_execution` pre-check plus ownership epoch CAS.
- Usage parsing: `_extract_usage` reads `data.tokens.input/output` and `data.cost`.
- Migration: `e7c3d1a9b5f2_checkpoint_persistence.py` (additive, reversible); head `h2b3c4d5e6f7`.

## Phase 4 summary

- Decision service: `decisions/service.py` with `create_proposal`, `resolve_decision`, `auto_resolve_question`, `resolve_open_questions`, `escalate_stale_questions`.
- CTO authority: `authority_for`, `decision_owner`, `cto_available`. Protected subjects (security, permission, deployment, scope, requirement, financial, destructive, phase_boundary) never resolved by the Decision Manager.
- Deterministic rules: `_classify_question` keyword classification. Auto-resolution reuses prior accepted decisions or searches approved SRS/architecture context.
- Decision record fields: `id`, `project_id`, `phase`, `seq`, `kind`, `status`, `title`, `body`, `requested_by_agent_id`, `source_question_id`, `source_task_id`, `authority_level`, `decision_level`, `selected_decision`, `rationale`, `alternatives`, `risk_assessment`, `instructions`, `confidence`, `impact`, `result`, `supersedes_id`, `decided_by`, `decided_at`, `created_at`, `updated_at`.
- Hard limits: `PROTECTED_KINDS` enforced in `resolve_decision` — security/permission/deployment/scope/requirement/financial/destructive/phase_boundary require CTO or human actor.
- Security override refusal: non-CTO agent attempting to resolve a protected security decision raises `ValueError`.
- Migration: `i3c4d5e6f7g8_phase_4_decision_intelligence.py` (additive, reversible) adds `phase`, `confidence`, `impact`, `result` columns.
- Tests: `test_decisions.py` 13 passed (including `test_security_override_by_non_cto_is_refused` and `test_decision_record_contains_required_fields`).

## Phase 5 summary

- Phase start: `POST /api/projects/{id}/phases/{n}/start` — pins commit SHA, creates phase tasks, records `phase.started` activity. Requires prerequisites (previous phase completed for n>1). User-only (no automatic execution).
- Phase completion: `POST /api/projects/{id}/phases/{n}/complete` — validates tasks, deliverables, open questions, valid evidence. Failed mandatory gate blocks completion with 409.
- No automatic next-phase execution: `_detect_phase_completion` records `stage.complete` but never starts or creates next phase tasks.
- Phase completion report: `GET /api/projects/{id}/phases/{n}/completion-report` — aggregates objectives, tasks, agents, files, tests, security findings, limits, deliverables, status.
- Phase history: `GET /api/projects/{id}/phase-history` — returns start/completion events from GitHubActivity log.
- Tests: `test_phase_flow.py` 3 passed (including `test_phase_completion_report_and_history`, `test_manual_phase_order_pins_commit_and_separates_task_and_phase_completion`).

## Phase 6 summary

- Independent code review: `validate_evidence(payload, implementers=...)` rejects a reviewer that matches an implementer or the review's `implementer`/`implemented_by`/`author` field (no self-approval).
- Quality gates: `app/quality.py` evaluates six gates per phase — `completion_evidence`, `independent_review`, `tests`, `security`, `requirements_traceability`, `deliverables` — from persisted rows only. No invented counts.
- Completion gate: `POST /api/projects/{id}/phases/{n}/complete` refuses (409) when any mandatory quality gate fails.
- Quality gate report: `GET /api/projects/{id}/phases/{n}/quality-gates` returns gate verdicts and real requirement coverage counts.
- Security gate: unresolved high/critical findings block; critical severity requires an accepted security decision.
- Requirement traceability gate: uses `Requirement`/`RequirementCoverage` rows and the configured threshold; applies per phase, not only at final completion.
- Tests: `test_quality_engine.py` 3 passed (self-approval rejection, failed security gate blocks completion, real coverage counts).

## Phase 7 summary

- Repository verification module: `backend/app/repository.py` (read-only real Git inspection, no commits/pushes, no schema/migration change; head `i3c4d5e6f7g8`).
- Repository identity/staleness: configured owner/name/branch, checkout presence, HEAD SHA, current branch, dirty state, pinned active-phase commit; missing checkout reports `blocked`, moved HEAD/wrong branch reports `stale`, wrong remote reports failed.
- Git change verification: added/modified/deleted/untracked files via `git status --porcelain -uall` and `git diff --name-status`; agent-reported files are compared with real Git changes; out-of-scope paths are rejected via `governance.policy.check_write`; non-code tasks are not auto-failed.
- Repository-backed deliverables: file existence, readability, path traversal checks and non-empty content; `MISSING:` markers rejected; summary-only deliverables accepted when a real summary exists.
- Evidence integrity: optional `repository` section (`repository`, `branch`, `commit_sha`, `files`) is validated against actual Git state; false commit metadata, missing files and unverifiable claims are rejected and stored as `valid=false`.
- Quality engine: existing Phase 6 gates remain central; `deliverables` gets repository-backed checks when a local checkout exists and a seventh gate `repository_verification` checks identity, pinned commit, evidence metadata and Git changes.
- API: new read-only `GET /api/projects/{id}/repository/verification?phase_number=`; evidence POST validates repository claims; completion response and completion report include repository verification snapshot. No secret/token exposure.
- Frontend minimal: `getRepositoryVerification` API + `RepositoryVerificationPanel` in the Repository tab (typechecked).
- Tests: `test_repository_verification.py` (8 new tests) plus Phase 6 quality, phase-flow, operations-security, pinned-workspace, git API, GitHub branch and route-security suites → 42 passed; `npx tsc --noEmit` passed. Real GitHub network and OpenCode execution were not tested.

## Phase 7.1 — Verification and hardening (2026-12-17)

- Missing-checkout handling: a GitHub-configured project with a missing or inaccessible checkout now fails the `repository_verification` gate as `blocked` (409 on phase completion). Evidence without a repository section cannot bypass it.
- Repository applicability: derived from current project repository fields (`github_repo_url` / owner+name). Legacy projects with no repository get `status: not_applicable, applicable: false` (never `verified`) and keep compatibility. A legacy project that later gets a repository becomes subject to verification immediately.
- Evidence authenticity: payload project/phase identity must match; reviewer identity is checked against task implementers, trusted authenticated agent context and the referenced successful `TaskExecution`; self-approval stays rejected. Repository-backed completion requires review/test `commit_sha` matching real HEAD/pinned commit, test `execution_id` of a successful execution and valid passed/failed counts; stale review/test commits are rejected. Security evidence is classified as executed check, reviewed report or assertion; assertions cannot satisfy repository-backed completion. Verification levels (repository evidence, file existence, content inspection, requirement acceptance) are reported separately.
- Model/migration investigation: `models.py` diff is only Phase 4 decision-intelligence columns already covered by migration `i3c4d5e6f7g8`; no Phase 7 schema change and no new migration. `scripts/verify_migrations.py` → `MIGRATION_CHECK_OK`.
- Persistent audit: repository verification outcomes, phase completion blocked/permitted, phase start verification and evidence claims are written through the existing hash-chained audit service with project/phase/task/execution/actor/repo/branch/SHA/status/reason fields, redacted URLs, no tokens. Polling dedupe via state signature; existing audit access policy unchanged.
- Tests: `test_phase71_hardening.py` (7 new), updated `test_repository_verification.py` (8), `test_phase_flow.py` (3), plus quality, operations-security, pinned-workspace, git API, GitHub branch and route-security suites → 49 passed; `test_decisions.py` passed; migration check OK. Real GitHub network and OpenCode execution were not tested; missing optional `docx` environment failures were not rerun or reclassified.

## Phase 8 — Complete frontend transformation (2026-12-17)

- Stack confirmed: React 19, Vite 7, TypeScript strict, Tailwind 4, Radix UI, TanStack Query 5, react-router-dom 7, sonner, lucide-react; no new dependency.
- Enterprise shell: five nav groups (Overview, Engineering, Organization, Operations, Administration), collapsible rail, active NavLink highlighting, breadcrumbs, command palette, mobile Radix navigation drawer, responsive collapse below 1024px; single desktop toggle contract preserved.
- New pages: Lifecycle Management, Task Board, Agent Executions, Repository Verification, Quality and Evidence, Deployments, Operations and Monitoring, Activity and Audit History, GitHub Integration. Redesigned Dashboard, ProjectList, ProjectDetail workspace tabs (Overview, Lifecycle, Tasks, Agents, Repository, Requirements, Quality, Evidence, Activity + preserved legacy tabs), TaskDrawer, Decision history/detail drawer, agent permission details, Settings (Git moved to GitHub Integration), notifications and NewProject label.
- Shared components: `components/enterprise.tsx` (MetricCard, FilterPanel, CopyButton, TaskCard, PhaseTimeline, QualityGateCard, RepositoryStatusPanel, EvidenceViewer, AlertRow), `components/quality.tsx` (QualityEvidencePanel, PhaseSelector, ProjectSelector), `utils/status.js` honest status/verification/gate/phase helpers (`not_applicable` never verified).
- Backend: read-only `GET /api/lifecycle/phases`, `GET /api/executions`, `GET /api/executions/{id}`, `GET /api/portfolio/overview`, optional filters on `GET /api/activity`; routers included in `main.py`; `backend/tests/test_phase8_support_api.py` 7 passed. No migration, schema change or authorization weakening.
- Security: tokens never displayed or stored in localStorage; 403 permission notices for governance/audit/credentials; backend authoritative quality gates and repository verification; manual phase start/complete only; no fake approvals, metrics, drag-and-drop or unsupported controls.
- Tests/build: frontend `npm test` 38 passed (15 existing + 23 Phase 8); `npx tsc --noEmit` exit 0; `npm run build` passed (1749 modules, 4.88s). Backend regression subset: 60 passed + 3 org failures from shared temp DB agent rows; `test_org_api.py` alone 15 passed. E2E mocks updated; Playwright Chromium browser tests 8 passed (mocked API journeys, including accessibility check).

## Phase 8.1 — Independent verification (2026-12-17)

- Read-only audit first, then only confirmed Phase 8 defects fixed; branch `dev` HEAD `7cb41d4`, no commit/push/reset/branch switch, earlier uncommitted work preserved (Git path set unchanged).
- Confirmed defects fixed: (1) shared test DB agent leaks in `test_phase71_hardening.py` and `test_repository_verification.py` cleanup (root cause of 3 org failures; production agent counts untouched); (2) `portfolio_router.py` returned raw exception text (`str(exc)[:200]`) — now logs server-side and returns `overview unavailable`; (3) `executions_router.py` per-row N+1 queries — now bulk-loads tasks/projects/agents/departments/transitions/checkpoints; (4) notifications regex misclassified `repository.onboarded`; (5) `ProjectDetail.tsx` ignored `#deployment` hash from Deployments page; (6) confirmed dead `__legacy_phases` JSX and old `RepositoryVerificationPanel` removed; (7) dead `if False` test expression removed.
- Security/audit findings reported, not weakened: new routers rely on app-wide authenticated read model (no per-project ACL); execution payloads expose workspace/log/session metadata to any authenticated reader; lifecycle backend labels are authoritative; `orchestrator/stages.py` stale auto-advance comment and unreachable legacy `stage.advanced` block in `_complete_project` left untouched as out-of-scope Phase 9 debt.
- Final validation: combined backend 65 passed / 0 failed (includes `test_phase8_support_api.py` 9 tests); `test_org_api.py` alone 15 passed; frontend `npm test` 38 passed; `npx tsc --noEmit` exit 0; `npm run build` exit 0; Playwright 19 passed / 0 failed (8 existing + 11 new mocked journeys covering Lifecycle, Task Board, Executions, Repository Verification, Quality and Evidence, Organisation, Activity/Audit, audit 403, GitHub credentials, mobile navigation). Migration check not rerun: no schema/model/migration change.
- Playwright remains mocked APIs only (no real backend/GitHub/OpenCode network); accessibility scan remains login/dashboard only; full visual review at every breakpoint not done.

## Next action

Phase 8 verified in 8.1. Awaiting user decision on Phase 9 (security and reliability) and Phase 10 (end-to-end validation).
