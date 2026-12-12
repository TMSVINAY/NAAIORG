# NAAIORG Enhancement Master Plan

Version: 1.0 (Phase 1 output)
Date: 2026-12-12
Baseline commit: `f98084c`, branch `dev`, migration head `f7b9c2d4e6a8`.

## Goal

Turn NAAIORG into an organisation that plans, builds, tests, secures, deploys and maintains real software, with:
- autonomous internal coordination,
- user-started phases,
- one decision authority,
- enforced permissions,
- evidence-based completion,
- controlled model and token use.

## Working rules for every phase

1. One phase at a time. The user starts each phase.
2. No destructive Git operations. The user controls commits.
3. Alembic is the only schema authority. Every model change ships with a migration.
4. No feature is "done" without a passing check. Report real results only.
5. Keep `docs/ENHANCEMENT_PROGRESS.md` current.
6. Tests and build must pass at the end of each phase, or the phase is reported as blocked.

## Phase order and scope

Order follows dependency: enforcement first, then durability, then product behaviour.

### Phase 1 — Audit (this output)

Deliverables: `docs/CURRENT_ARCHITECTURE.md`, `docs/implementation/phase-1-audit-verification.md`, this plan, `docs/ENHANCEMENT_PROGRESS.md`.

Exit criteria: baseline verified; named findings classified; dependency order agreed.

Open item: the original 47-finding report file is missing. Either restore it or accept the code-derived register.

### Phase 2 — Permission enforcement and organisation compaction

Scope:
- Enforce `write_scope` and shell profiles at the execution boundary, not in prompt text. Deny outside-scope edits, deny commands not on the allowlist, deny self-modification of permissions.
- Add a concurrency guard for two agents writing the same file.
- Compact 49 agents / 19 departments into about 11–15 agents with clear ownership. Keep specialists only where the work needs them.
- Regenerate `.opencode/agents` and the catalogue from one source.
- Audit every permission decision.

Exit criteria: an out-of-scope write is rejected by the system (test proves it); a denied shell command is rejected; agent count reduced with no lost responsibility; prompt regeneration deterministic; 162+ backend tests pass.

Risks: existing projects reference agent keys; seeding must migrate or alias old keys. Prompt changes can shift model behaviour.

### Phase 3 — Durable orchestration

Scope:
- Persist session and execution state (agent, task, session, start, last activity, duration) in the database.
- Resume interrupted work from a persisted checkpoint; never leave tasks `in_progress` after a restart.
- Detect idle and unresponsive sessions; reassign work.
- Bounded retries with backoff, deadlines and explicit terminal states.
- Detect circular dependencies, no-progress loops, repeated approaches and duplicate dispatch.
- Recover the running state on start-up.

Exit criteria: kill the backend mid-task, restart, and the task resumes or fails cleanly with a recorded reason (test proves it); duplicate dispatch is rejected; no unbounded retry loop.

Risks: SQLite write contention; session semantics of the OpenCode API.

### Phase 4 — Decision intelligence

Scope:
- One decision service used by all agents and internal questions.
- Deterministic rules for routine cases; model reasoning for complex ones, with confidence and risk.
- Record: id, project, phase, task, agent, problem, alternatives, chosen option, reason, confidence, risk, impact, timestamp, result.
- Hard limits: cannot override security policy, permissions, user requirements, phase boundaries or external approvals.
- Hide discussion/decision-centre screens; keep records in the background, surface only exceptions.

Exit criteria: an open agent question is resolved without user input and the task unblocks (test proves it); a blocked security override attempt is refused; decision records contain every required field.

Risks: added model calls increase cost; mitigate with rules first and small models.

### Phase 5 — Manual phase control

Scope:
- Add explicit "start phase" API and UI action; require prerequisites; no automatic next-phase execution.
- Phase-level tasks, dependencies, checkpoints, resume, deliverable validation, failure reasons, controlled retries, phase history.
- Phase completion report with objectives, tasks, agents, files, tests, security findings, limits, deliverables, status.
- A failed mandatory validation blocks phase completion.

Exit criteria: a project waits after each phase until the user starts the next one (test proves it); a phase with a failed gate cannot be completed.

Risks: changes `_stage_driver` behaviour; existing automated tests assume automatic advance and must be updated deliberately.

### Phase 6 — Delivery quality engine

Scope: requirements traceability, architecture consistency, coding standards, type safety, layered tests, security checks (secrets, input validation, dependency and permission review), independent code review with no self-approval, quality gates tied to project requirements.

Exit criteria: every stage produces machine-checkable evidence; the completion gate consumes that evidence; no invented coverage numbers.

### Phase 7 — Repository-first requirements

Scope:
- Project creation takes name, description, repository URL and branch.
- Discover requirement documents, phase specifications and UI images in the repository; preserve structure; index them; map images to pages.
- Track repository changes; detect missing or inconsistent requirements.
- Remove the upload UI and its backend only after all dependencies are mapped and migrated.
- Keep credentials out of logs and API responses.

Exit criteria: a project is fully specified from a repository with no upload step; image-to-page mapping is produced; no orphan upload endpoints, tables or components remain.

Risks: removing upload breaks existing projects; provide a read-only legacy path or a migration step.

### Phase 8 — Frontend transformation

Scope: dashboard, organisation, projects, task board with session ids and copy action, execution monitoring, post-deployment, settings. Responsive, accessible, real states, browser notifications. Remove decoration-only controls and the discussion/decision centres.

Exit criteria: every screen is backed by an existing endpoint; no dead client calls; mobile layout works; build and typecheck pass.

### Phase 9 — Security and reliability

Scope: auth and session review, RBAC on every route, secrets handling, file and workspace isolation, Git credential protection, agent permission audit, backups and restore drills, structured logs, health checks, connection and concurrency safety, indexes justified by measured queries.

Exit criteria: security review with evidence; restore drill recorded; `.env.example` matches real configuration.

### Phase 10 — End-to-end validation

Scope: the 19-step journey and the 12 failure scenarios from the specification, on a real repository.

Exit criteria: a project reaches `completed` only through the single gate with all evidence; maintenance ticket runs on its own branch and is verified; failure scenarios behave as specified.

## Cross-cutting priorities

- Token strategy: small models for classification and routine edits, strong models for architecture and hard debugging, context reuse, relevance filtering, budgets per project/phase/task/agent.
- Observability: usage and duration per task, phase and agent; surfaced in the UI.
- Documentation: keep the deliverable set in `docs/` current; add reports under `docs/implementation/`.

## Acceptance for the whole programme

1. One completion path, guarded by evidence.
2. One decision authority with audit records.
3. Permissions enforced by code, not by prompt text.
4. Phase starts under user control; recovery without duplicate side effects.
5. Requirement source is the repository.
6. Compact organisation with no lost responsibility.
7. Every screen backed by a working endpoint.
8. All checks green at each phase end, with real results reported.

## Immediate decision points for the user

1. The 47-finding report is missing. Restore it, or accept the new register?
2. Does "the user starts every phase" apply to the existing 8 stages only, or also to development sub-tasks inside a stage?
3. Organisation size target: 11–15 agents (recommended) or a different number?
4. After Phase 7, should upload stay as a read-only legacy path, or be removed fully?
