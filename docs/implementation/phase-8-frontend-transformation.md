# Phase 8 — Complete frontend transformation

Date: 2026-12-17
Branch: `dev` (existing uncommitted Phase 1–7.1 work preserved; no commit, push, reset or branch switch was done)

## 1. Initial frontend audit

- Confirmed actual stack: React 19, Vite 7, TypeScript strict, Tailwind CSS 4, Radix UI dialogs/dropdowns/tabs/tooltips, `@tanstack/react-query` 5, `react-router-dom` 7, `sonner`, `lucide-react`. No new dependency was added.
- Existing shell (`components/shell.tsx`) had a desktop sidebar toggle, command palette, header and breadcrumbs, but no mobile drawer and no grouped enterprise navigation.
- Existing pages: Dashboard, ProjectList, ProjectDetail, NewProject, Organisation, Agents, ModelConfig, Workflow, Reports, PostDeployment, Collaboration (DiscussionCentre, DecisionCentre, TasksCentre, DocumentationCentre), Settings, Login, NotFound.
- Working pieces reused: `lib/api.ts` (same-origin cookie fetch, `ApiError`, SSE URL), `lib/queries.ts` (`useLive` with hidden-tab pause, `useActivityStream`), `components/ui.tsx` primitives, `components/cards.tsx`, `components/TaskDrawer.tsx`, `ProjectActions` policy, `ProjectDetail` phase start/complete header controls, Phase 7 `getRepositoryVerification`, Phase 6 quality APIs, notifications SSE/persistence APIs, post-deployment and GitHub panels.
- Gaps found: no dedicated Lifecycle, Task Board, Executions, Repository Verification, Quality/Evidence, Deployments, Operations, Activity/Audit or GitHub Integration pages; dashboard lacked portfolio/task/execution/quality posture; project list lacked repository/branch/verification/active/failed task data; Settings duplicated Git credential management; project workspace lacked Lifecycle, Quality and Evidence tabs; TaskDrawer lacked requirements, repository changes, timeline/checkpoints, evidence and retry; decision history lacked detail/evidence inspection; agent permissions did not explicitly list restricted tools/paths.
- No fake statistics, fake approval queue or frontend-only authorization was added. Task drag-and-drop, execution cancel/log streaming and permission editing were omitted because no backend API supports them.

## 2. Design system and shell

- Application shell (`frontend/src/components/shell.tsx`):
  - Five navigation groups: **Overview** (Dashboard); **Engineering** (Projects, Lifecycle Management, Task Board, Agent Executions, Repository Verification, Quality and Evidence); **Organization** (Organization Structure, Agents and Departments, Decisions); **Operations** (Deployments, Operations and Monitoring, Activity and Audit History); **Administration** (GitHub Integration, Settings). Legacy routes remain available for compatibility.
  - Collapsible desktop rail, active `NavLink` highlighting, breadcrumbs, command palette, sticky header, single header toggle, mobile Radix dialog drawer (`mobile-navigation`) with focus handling, automatic collapse below 1024px.
- Shared primitives in `frontend/src/components/ui.tsx` (existing tokens/styles) plus new:
  - `components/enterprise.tsx`: `MetricCard`, `FilterPanel`, `CopyButton`, `TaskCard`, `PhaseTimeline`, `QualityGateCard`, `RepositoryStatusPanel`, `EvidenceViewer`, `AlertRow`.
  - `components/quality.tsx`: `QualityEvidencePanel`, `PhaseSelector`, `ProjectSelector`.
  - `utils/status.js`: verification presentation/explanation (`not_applicable` is neutral and never verified), task status → kanban column mapping, phase state helper, quality gate labels/presentation, activity outcome.
- Styling uses the existing design tokens, spacing, borders and status colours; light/dark/system theme support remains in Settings.

## 3. Pages and modules

New pages:
- **Lifecycle Management** (`pages/Lifecycle.tsx`): loads the eight backend phases from `GET /api/lifecycle/phases`; project/phase selectors; timeline with phase state, description, assigned agents, task counts, requirement/acceptance info, timestamps, gate summary, evidence validity; manual **Start phase** / **Complete phase** actions driven by backend `available_actions`; Complete is disabled when mandatory gates fail; confirmation dialog; completion report and history; evidence, deliverables and quality gate inspection.
- **Task Board** (`pages/TaskBoard.tsx`): real backend task statuses mapped to Backlog, Ready, In Progress, Review, Blocked, Completed, Failed lanes; board/table views, search, project/agent/phase filters, task drawer. No drag-and-drop.
- **Agent Executions** (`pages/Executions.tsx`): executions table with agent, role, project, task, state, session ID copy, duration, model, retry count; detail drawer with timeline (state transitions), checkpoints, modified files, activity, failure info, session ID copy and retry failed task (`PATCH /api/tasks/{id}` with confirmation).
- **Repository Verification** (`pages/RepositoryVerification.tsx`): Phase 7/7.1 snapshot via `RepositoryStatusPanel` with state reference, phase selection and CEO/auditor audit history (403 handled).
- **Quality and Evidence** (`pages/QualityEvidence.tsx`): project/phase selection, backend quality gate cards (six gates + repository verification), evidence viewer.
- **Deployments** (`pages/Deployments.tsx`): real completed-project deployment/post-deployment posture with links to project Deployment tab.
- **Operations and Monitoring** (`pages/Operations.tsx`): health indicators, dispatch metrics, active executions, governance state/budgets with 403 notice.
- **Activity and Audit History** (`pages/ActivityAudit.tsx`): unified activity feed with project/agent/event type/outcome/date filters, SSE merge, hash-chained audit log tab respecting CEO/auditor authorization.
- **GitHub Integration** (`pages/GitHubIntegration.tsx`): project repository configuration, selected branch, verification status, connection status, credential list/create/update/test/delete via existing secure APIs. Tokens are write-only; stored tokens are never displayed; no tokens in local storage.

Redesigned or extended existing pages/components:
- **Dashboard** (`pages/Dashboard.tsx`, title kept as "Operations overview"): real metrics for projects (total/active/completed/blocked), tasks (active/pending/failed), running agents; quality and repository verification alerts; project activity; current execution status; agent activity; recent decisions; blocked tasks; recent system events merged from `/api/stream` and activity log.
- **ProjectList** (`pages/ProjectList.tsx`, `components/cards.tsx`): search (deferred), scope tabs, phase filter, table/card views, sortable columns, pagination; shows description, repository, branch, lifecycle phase, status, progress, active/failed tasks, repository verification status and last activity.
- **ProjectDetail** (`pages/ProjectDetail.tsx`): tabs ordered as Overview, Lifecycle, Tasks, Agents, Repository, Requirements, Quality, Evidence, Activity, then preserved legacy tabs (Deployment, Post-deployment, Discussion, Architecture, API, Database, Testing, Security, Files). Lifecycle tab renders the eight phases with manual start/complete actions and a detail drawer (tasks, agents, requirements, required deliverables, gates, evidence, completion report); Quality tab embeds `QualityEvidencePanel` with phase selector; Evidence tab filters evidence; Repository tab embeds `RepositoryStatusPanel` with phase selector plus branch management; header Complete phase is disabled when backend gates fail. Legacy start-phase header button and Tasks label preserved for existing E2E tests.
- **TaskDrawer** (`components/TaskDrawer.tsx`): acceptance criteria/definition of done, dependencies, linked requirements, agent execution details, session ID copy, failure details, repository changes/related files, execution timeline, checkpoint history, execution history, deliverables with test/review evidence, and confirmed retry for failed/blocked/cancelled tasks.
- **DecisionCentre** (`pages/Collaboration.tsx`): decision history with title, category, owner, related project, related task, status, reasoning summary, impact and timestamp; row click opens a detail drawer with selected decision, reasoning, instructions, confidence, risk/impact, evidence payload/context. Autonomous decision logic is unchanged; no pending human approval UI.
- **Agents** (`pages/Agents.tsx`): permission tab lists allowed tools, allowed paths (write scope), restricted tools, restricted paths, prohibited actions and read-only backend-enforced rules. No permission editing controls.
- **NewProject** (`pages/NewProject.tsx`): button label changed to "Create project"; GitHub repository verification and branch selection logic unchanged; no document uploads.
- **Settings** (`pages/Settings.tsx`): duplicated Git credential card removed; links to GitHub Integration; appearance/runtime/registry/governance preserved.
- **Notifications** (`components/notifications.tsx`): meaningful mappings for task blocked/failed, execution completed, repository verification problems, quality gate failures, phase/project completion, deployment failure, critical security, recovery failure, architectural decision; event-key deduplication; preference categories; desktop permission requested only on explicit button click; related target navigation via stored href.

## 4. API integrations

Frontend uses the existing API client (`frontend/src/lib/api.ts`) and adds helpers for:
- `GET /api/lifecycle/phases`
- `GET /api/executions` (filters: project_id, agent_id, status, task_id, limit) and `GET /api/executions/{id}`
- `GET /api/portfolio/overview`
- `GET /api/health/details`, `GET /api/governance/state`, `/budgets`, `/audit` (existing endpoints)
- `GET /api/projects/{id}/phase-quality-gates` (existing), completion report/history, evidence, repository verification with `phase_number`
- `PATCH /api/tasks/{id}` for retry with `{ status: "backlog" }`
- Existing activity filters `event_type`, `since`, `until`.

## 5. Backend changes (minimal, read-only)

- New `backend/app/lifecycle_router.py`: read-only catalogue of the 8 backend `STAGES` with labels, descriptions, task templates and required deliverables.
- New `backend/app/executions_router.py`: read-only execution list/detail joined with task/project/agent plus state transitions and checkpoints; no secrets.
- New `backend/app/portfolio_router.py`: read-only portfolio overview per project from existing repository/quality engines; no audit or state mutation.
- `backend/app/activity_router.py`: optional `event_type`, `since`, `until` filters.
- `backend/app/main.py`: includes the three routers.
- `backend/tests/test_phase8_support_api.py`: 7 tests for the new endpoints, filters and authorization shape.
- No database migration, schema change, authentication change or authorization weakening.

## 6. Security and authorization behavior

- Same-origin cookie authentication preserved; `ApiError` and `orch:unauthorized` handling unchanged.
- GitHub tokens are never displayed or stored in localStorage; credential APIs list metadata only (`has_token`), updates leave empty token unchanged, URLs are redacted in UI.
- Audit/governance/credential 403 responses show permission notices (CEO/auditor required); no frontend bypass.
- Backend remains the only authority for phase eligibility, quality gates and repository verification; frontend disables Complete when backend `ok` is false and shows backend failure details.
- `not_applicable` verification is displayed as **Not applicable**, never Verified; gate "Not applicable" is shown separately from pass.
- No fake approvals, fake metrics, fake drag-and-drop, fake cancel/log controls or frontend permission editing.

## 7. Responsive and accessibility behavior

- Mobile navigation drawer with labelled open/close controls, focus-managed Radix dialog; desktop rail collapse persisted.
- Responsive grids and tables with hidden secondary columns; task board scrolls horizontally in a bounded container; drawers/modals use bounded widths.
- Accessibility: labelled buttons, status text plus colour (badges include labels), keyboard-operable Radix dialogs/menus, form labels on inputs, skip/breadcrumb structure retained.
- Polling uses existing `useLive` hidden-tab pause; SSE merged with deduplication; activity/governance polling uses justified intervals.

## 8. Tests and validation

Executed on 2026-12-17:

- Frontend tests: `cd frontend && npm test` → **38 passed, 0 failed** (15 existing + 23 new Phase 8 tests in `tests/phase8.test.mjs`).
- TypeScript: `cd frontend && npx tsc --noEmit` → **exit 0**.
- Production build: `cd frontend && npm run build` → **passed** (`tsc --noEmit && vite build`, 1749 modules transformed, built in 4.88s; route code-splitting present).
- Backend regression subset (Phase 8 support, repository verification, quality engine, phase flow, Phase 7.1 hardening, route security, git API, operations security, org API): first combined run produced **60 passed, 3 failed** in `test_org_api.py` because earlier tests in the same temporary database created additional agent rows (`34 == 15`); rerunning `tests/test_org_api.py` alone gave **15 passed**. Combined non-org suites: **60 passed, 0 failed**.
- E2E mock updated for new read-only endpoints (`/api/lifecycle/phases`, `/api/portfolio/overview`, `/api/executions`, `/api/tasks`, `/api/org/dashboard`, phase-history/evidence/quality-gates/repository-verification).
- Browser testing: `cd frontend && npx playwright test` → **8 passed, 0 failed** (Chromium, 13.8s): login/dashboard, project creation with repository verification, manual phase start with pinned commit, failed task recovery, project deletion confirmation, settings, post-deployment centre, and critical/serious axe accessibility on login and dashboard. These are mocked API journeys; no real GitHub/OpenCode network run was done.

## 9. Known limitations and remaining work

- No backend API exists for cancelling an execution or streaming execution logs; those controls are intentionally absent (view, retry failed task and timeline/checkpoints are available).
- No API exists for editing agent permission rules; permissions are read-only in the UI.
- Task status changes are not drag-and-drop; status editing uses supported backend actions where present (retry for failed tasks).
- Real GitHub network verification and real OpenCode execution were not exercised in this phase; no database migration check was needed because no schema changed.
- Remaining Phase 9: security and reliability hardening; Phase 10: end-to-end validation.
- Browser E2E result before 8.1: 8 Chromium Playwright tests passed against mocked APIs; no real GitHub/OpenCode network run was performed. Full visual review of every new page at all breakpoints was not done beyond the automated checks.

## 10. Phase 8.1 independent verification (2026-12-17)

Independent read-only audit first, then only confirmed defects fixed. Branch `dev`, HEAD `7cb41d4`; no commit, push, reset, clean, branch switch or Phase 9 work. Git path set after verification is unchanged from before (all earlier uncommitted/untracked work preserved); the 11 files below received content edits only.

### Confirmed defects and fixes

1. **Backend test isolation (shared temporary database agent leaks).** Root cause: `backend/tests/conftest.py` shares one session-scoped temporary database and client; `test_phase71_hardening.py` and `test_repository_verification.py` create temporary agents (`p71-impl-*`, `p71w-impl-*`, `p71w-review-*`, `impl-*`, `review-agent`) and their cleanup removed projects/tasks but not agent rows. Later `test_org_api.py` in the same run counted those rows (25 or 34 instead of 15). Fix: delete only the temporary test agents in those tests' `finally` cleanup; production catalogue and org queries untouched. Reproduction `test_phase71_hardening.py test_org_api.py` was 19 passed / 3 failed before; the combined sequence below now passes fully and `test_org_api.py` alone still passes 15/15.
2. **Portfolio router exception leak.** `item["error"] = str(exc)[:200]` could return local paths/SQL/internal text. Fix: log the exception server-side and return generic `overview unavailable`; added regression test with a secret exception string.
3. **Executions router N+1 queries.** Per-row serialization issued separate lookups for task, project, agent, department, transitions and checkpoints (up to 500 rows). Fix: bulk-load all related rows and group transitions/checkpoints; response shape preserved. Added test for project filter, state filter, newest-first ordering, limit and cross-project separation.
4. **Notification misclassification.** Regex `^(repository|repo)\.` mapped `repository.onboarded` to "Repository verification problem". Fix: only verification/failure/blocked/stale events map to that category; test updated.
5. **Deployment hash routing.** `Deployments.tsx` links to `/projects/{id}#deployment`, but `ProjectDetail.tsx` only handled `#discussion` and `#post-deployment`, so the link opened Overview. Fix: handle `#deployment` in initial tab state and hash effect; unit assertion added.
6. **Confirmed dead code in `ProjectDetail.tsx`.** Removed the unreachable `tab === "__legacy_phases"` JSX block and the unused old local `RepositoryVerificationPanel` function after confirming no references. Active `ProjectLifecyclePanel`, `ProjectRepositoryPanel`, `BranchPanel`, `QualityEvidencePanel` and legacy tabs are preserved.
7. **Dead test expression.** Removed `if False else None` workspace path expression in `test_phase8_support_api.py`.

### Independent audit findings (not changed)

- **Authorization model:** new routers are protected by the app-wide deny-by-default `AuthGateMiddleware`; anonymous requests get 401. Any authenticated principal can read executions/lifecycle/portfolio; there is no per-project ACL. Execution payloads include `workspace_path`, `log_path`, `session_id`, result summary and error text. This matches the existing app read model and was reported, not weakened or expanded.
- **Read-only support APIs:** lifecycle router returns only the backend `STAGES`/`TEMPLATES` catalogue; portfolio and executions perform no writes/audit. Query efficiency is now batched; portfolio still performs per-project Git verification on poll, so cost scales with project count.
- **Lifecycle/quality:** Phase start/complete endpoints (`backend/app/projects/router.py`) are manual; completion is refused (409) on failed quality blockers, missing evidence, incomplete tasks, open questions or missing deliverables; repository verification `not_applicable` is neutral and never verified. Frontend renders backend gate verdicts and disables Complete when backend `ok` is false. Backend catalogue labels are authoritative (Requirement Analysis, Architecture & Planning, Development, Quality Assurance, Security, Documentation, Deployment Preparation, Release Review) and differ from the names in the original Phase 8 brief.
- **Backend dead/stale code (outside Phase 8 scope, left untouched):** `orchestrator/stages.py` has a stale comment claiming automatic stage advancement, and `orchestrator/service.py` contains an unreachable legacy `stage.advanced` emit block after `return True` in `_complete_project` referencing removed variables. The live endpoints/manual tests confirm no automatic advancement; report to Phase 9.
- **Deployments/Operations/GitHub pages:** confirmed loading/empty/error handling, 403 restricted states, write-only credential fields and no localStorage token storage; no fake data or unsupported controls found.

### Validation results (final runs)

- Combined backend regression sequence: `cd backend && python -m pytest tests/test_phase8_support_api.py tests/test_repository_verification.py tests/test_quality_engine.py tests/test_phase_flow.py tests/test_phase71_hardening.py tests/test_route_security.py tests/test_org_api.py tests/test_git_api.py tests/test_operations_security.py -o addopts="" -q --disable-warnings` → **65 passed, 0 failed, 0 skipped** (exit 0). Includes `test_phase8_support_api.py` with 9 tests (7 original + 2 added).
- `cd backend && python -m pytest tests/test_org_api.py -o addopts="" -q --disable-warnings` → **15 passed, 0 failed** (exit 0).
- `cd frontend && npm test` → **38 passed, 0 failed** (exit 0).
- `cd frontend && npx tsc --noEmit` → exit 0.
- `cd frontend && npm run build` → exit 0 (1749 modules, built in 4.17s).
- `cd frontend && npx playwright test` → **19 passed, 0 failed** (Chromium, 34.2s, exit 0): 8 existing journeys plus 11 new browser tests covering Lifecycle manual start and blocked completion, Task Board + drawer, Executions session copy/retry, Repository Verification `not_applicable`, Quality and Evidence, Organisation, Activity/Audit, audit 403, GitHub credentials write-only field, and mobile navigation.
- Migration verification: not executed in 8.1 because no schema/model/migration code changed; Phase 7.1 migration check remains the last verification.

### Limitations

- All Playwright journeys use mocked API responses; no real backend, GitHub network or OpenCode execution was exercised in the browser suite, and accessibility scanning remains limited to login and dashboard. New pages were verified functionally by targeted mocked journeys, not a full visual review at every breakpoint.
- No per-project authorization scope exists for the read-only support APIs; any authenticated user can inspect project executions/lifecycle/portfolio and execution workspace/log metadata. This is an existing architectural limitation, noted for Phase 9.
- Execution cancellation and log streaming APIs still do not exist; those controls remain intentionally absent.
