# Operations and recovery

This document describes the production-improvement features added to NAAIORG.

## Shell permission model

The shell policy is deny-by-default. Broad arbitrary-code shell entries such as
`python *`, `python3 *`, `node *`, `npm *`, and `npx *` are not allowed. The
policy continues to deny command substitution, privilege escalation, redirection
outside the workspace, compound-command bypasses, destructive commands, `git
push`, and arbitrary executables. `pytest -q` remains available to the QA profile.

## Audit anchoring

Audit entries are signed with a separate HMAC-SHA256 key stored outside the
database. The anchor export and status are available through governance routes.
Tampering with an exported anchor is detected; later valid appends do not invalidate
the anchored prefix.

## Secret rotation

`POST /api/governance/secrets/rotate-key` re-encrypts every stored secret and Git
credential with a newly generated key. The previous key is backed up to the key
backup directory. Rotation is blocked when `ORCH_SECRET_KEY_B64` is set.

## Backups and restore

Scheduled backups are controlled by `ORCH_BACKUP_INTERVAL_S`. The restore drill
endpoint creates a disposable SQLite database and restores the selected backup
into it. Recovery time and recovery point targets are limited by the configured
backup interval and the size of the database.

## Evidence gate

A phase or project cannot be marked completed without a valid
`CompletionEvidence` payload. The evidence model records requirement coverage,
architecture consistency, API/schema consistency, test report, security findings,
independent review verdict, documentation completeness, deployment verification,
Docker/Compose verification, and residual known limitations.

## Observability

Every HTTP request receives `X-Request-ID` and `X-Trace-ID` headers. Structured
JSON logs include request, trace, task, execution, session, project, and agent
correlation fields. Model, token, duration, retry, and cost fields are logged for
completed executions. Budget scopes are configured in `Setting("budgets")`.

## CI procedures

CI runs backend pytest, frontend unit tests, TypeScript typecheck, frontend
production build, Playwright critical journeys, Alembic upgrade/downgrade checks,
dependency vulnerability scanning, secret scanning, and `git diff --check`.

## Browser test setup

Playwright tests are located in `frontend/tests/e2e`. Install browsers with
`cd frontend && npx playwright install --with-deps chromium`. Run them with
`cd frontend && npm run test:e2e`.

## Known limitations

- Real OpenCode execution is not exercised by the automated suite; tests use
  fakes or skip when `integration_real` markers are not enabled.
- CI security scanning depends on network access for vulnerability databases.
- The accessibility check currently covers login and dashboard critical and
  serious violations.
