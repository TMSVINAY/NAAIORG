# Phase 6 — Delivery quality engine: implementation report

Date: 2026-12-17

## Audit: what already existed (reused, not duplicated)

- `app/evidence.py`: machine-readable phase evidence model (`CompletionEvidence`)
  with required sections (requirement coverage, architecture consistency, API
  schema consistency, test report, security findings, independent code review,
  documentation, deployment package, Docker Compose, residual limitations).
- `app/intake/router.py`: requirement registry endpoints and coverage endpoint
  (`/api/projects/{id}/requirements`, `/requirements/coverage`).
- `app/orchestrator/service.py`: `_link_requirement_coverage` (task report →
  `RequirementCoverage`), requirement coverage threshold + waiver gate and
  critical-finding gate in `_completion_blockers`.
- `app/projects/router.py`: evidence endpoints, phase completion cycle
  (`/phases/{n}/start|complete`), phase completion report and history.
- Migration head `i3c4d5e6f7g8`; requirement tables were added earlier
  (`a1b2c3d4e5f6`). No schema change was needed for this phase.

## Gaps closed

1. Independent code review with no self-approval was not enforced. Evidence
   validation accepted any non-empty `reviewer`, including the implementing
   agent.
2. There was no per-phase machine-checkable gate evaluation. Phase completion
   checked evidence validity and task/deliverable state, but did not evaluate
   test, security, review or requirement traceability gates as one report.
3. Security findings inside accepted evidence were not checked for unresolved
   high/critical items.
4. Requirement traceability was only enforced at final project completion, not
   per phase, and there was no endpoint exposing gate verdicts.

## Changes

- `backend/app/evidence.py`
  - `validate_evidence(payload, implementers=None)`: optional implementer list;
    rejects a reviewer that matches an implementer (case-insensitive) or the
    review's own `implementer` / `implemented_by` / `author` / `author_agent`
    field with "no self-approval".
  - `record_evidence(..., implementers=None)` passes implementers to validation.
- `backend/app/quality.py` (new)
  - `implementer_keys(db, project_id, phase_key)` derives implementing agents
    from completed phase tasks (agent keys and names).
  - `evaluate_quality_gates(db, project, phase_number, payload=None)` returns
    six gates with real verdicts: `completion_evidence`, `independent_review`,
    `tests`, `security`, `requirements_traceability`, `deliverables`.
  - `quality_blockers(...)` lists failing gates in readable form.
  - All counts come from persisted `Requirement` / `RequirementCoverage` rows;
    no number is invented.
- `backend/app/projects/router.py`
  - `POST /{project_id}/evidence` passes the phase implementers to evidence
    validation.
  - `POST /{project_id}/phases/{n}/complete` refuses completion (409) when any
    mandatory quality gate fails.
  - `GET /{project_id}/phases/{n}/quality-gates` returns the machine-checkable
    gate list with `ok` and real coverage counts.
- `backend/tests/test_quality_engine.py` (new): self-approval rejection, failed
  security gate blocks completion and passes after resolution, requirement
  traceability gate uses real coverage counts.

## Verification

- `python -m pytest tests/test_quality_engine.py tests/test_phase_flow.py tests/test_operations_security.py`
  → 13 passed.
- Wider backend subset (15 files) → 138 passed; 3 pre-existing failures in
  `test_intake.py` / `test_ui_references.py` due to missing optional `docx`
  module in the environment (`ModuleNotFoundError: No module named 'docx'`),
  unrelated to this change.
- `python scripts/verify_migrations.py` → not affected (no schema change).

## NOT implemented in this phase (still open)

- Coding-standard / type-safety static checks as gates (requires tooling
  configuration for project repos).
- Layered test requirements beyond the `test_report` structure.
- Frontend quality-management screen (Phase 8 frontend transformation).
- Automatic defect routing back to responsible agents (partially exists via
  failure-review task creation in `orchestrator/service.py`).

## Real OpenCode integration

Not run in this session; tests use HTTP test client and in-process fakes.
