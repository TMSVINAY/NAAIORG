# Phase 0 — Safety, Identity and Baseline: Implementation Report

**Date:** 2026-12-03
**Scope:** Phase 0 of the Advanced AI Enterprise upgrade
**Status:** Implemented and verified locally. Phase 0 does not add new autonomous capabilities; it hardens the existing SDLC engine so later phases can safely add them.

> **Honesty contract:** This report distinguishes what was executed and observed from what was not tested. No integration is described as operational unless it was exercised. The browser UI was built and compiles, but was not driven by browser automation in this phase (see [Verified limitations](#verified-limitations)).

---

## 1. Outcome

Phase 0 delivers the minimum trustworthy control plane for the existing 9 departments / 35 agents:

| Capability | Result |
|---|---|
| Authentication | Password login with hashed credentials and HTTP-only sessions |
| Authorisation | Deny-by-default API gate with CEO / auditor / agent roles |
| Agent identity | Per-agent bearer tokens, issue / rotate / revoke |
| Audit integrity | Append-only SHA-256 hash chain, back-filled, verifiable and tamper-detecting |
| Schema control | Alembic baseline migration, real DB stamped and drift-checked |
| Secrets | AES-256-GCM encryption with a key stored outside the database |
| Backup / restore | Online SQLite backup, checksum + integrity verification, guarded restore |
| Emergency stop | Durable switch enforced by the orchestrator, re-applied after a live restore |
| Console | Login screen, session guard, logout, session-expiry handling, theme support |
| Tests | 80 backend tests pass; frontend production build passes |

Nothing in the existing SDLC workflow was rebuilt. The orchestrator, departments, agents, approvals and projects remain the same system; Phase 0 wraps them in identity, authorization and governance.

---

## 2. Security model

### 2.1 Roles

| Principal | Auth method | Read `/api/*` | Mutate `/api/*` | Governance |
|---|---|---|---|---|
| `ceo` (human) | Session cookie (or bearer session token) | Yes | Yes | Full |
| `auditor` (human) | Session cookie (or bearer session token) | Yes | No (403) | Read-only |
| `agent` (synthetic) | `agt_…` bearer token | Yes | No (403) | No |
| Anonymous | — | No (401) except public paths | No | No |

Agents are intentionally read-only over HTTP. They act through the orchestrator service, which holds its own trusted execution path. This prevents a compromised agent token from mutating projects, approvals or governance state directly.

### 2.2 Deny-by-default HTTP gate

`backend/app/auth/middleware.py` wraps every `/api/*` request:

- Public paths only: `/health`, `/api/health`, `/api/meta`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/me`.
- Every other API request requires a valid session cookie or bearer token.
- Non-`GET/HEAD/OPTIONS` requests require the `ceo` role, except `/api/auth/change-password` (self-service).
- Cookie-authenticated mutations are rejected when a browser `Origin` header is present and not in `ORCH_ALLOWED_ORIGINS` (CSRF defence in depth alongside `SameSite=Lax`).
- Authentication failures fail closed: resolution errors return unauthenticated rather than crashing the API.

Route-level checks (`require_ceo`, `require_ceo_or_auditor`) provide defence in depth for governance and user administration.

### 2.3 Credentials and sessions

- Passwords are hashed with scrypt (`backend/app/auth/security.py`), never stored in plaintext.
- Session tokens are random, stored only as SHA-256 hashes, and expire after `ORCH_SESSION_TTL_S` (default 12 hours).
- Cookies are `HttpOnly`, `SameSite` configurable (default `lax`), `Secure` configurable, path `/`.
- Logout revokes the session server-side, not just the cookie.
- Password change revokes all other sessions for that user.
- Unknown-account logins perform a dummy scrypt verification to reduce user-enumeration timing signals.
- Login throttling: 5 failures per email in a 5-minute window, in memory (single-node only).

### 2.4 Agent identity tokens

- Tokens are prefixed `agt_`, shown once at issue time, and stored only as hashes.
- One active credential per agent; re-issuing replaces the previous token.
- Revocation is immediate and audited.
- Tokens resolve to an `agent` principal carrying the agent's key and display name, so audit records identify the actual agent.

### 2.5 Critical approvals

Critical approval kinds remain human-only and are never auto-approved by the orchestrator:

- `security_exception`
- `production_deploy`
- `scope_change`

Destructive or irreversible operations and changes to approved requirements also require the CEO. The approval decision path records the authenticated principal identity rather than trusting a client-supplied display name.

`approval-manager` may auto-handle routine approvals and no-op questions, but it cannot approve the critical kinds above.

---

## 3. API surface added

### 3.1 Authentication — `/api/auth`

| Method | Path | Access | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/login` | Public | Authenticate and set session cookie |
| `POST` | `/api/auth/logout` | Public | Revoke session and clear cookie |
| `GET` | `/api/auth/me` | Authenticated | Current principal and capabilities |
| `POST` | `/api/auth/change-password` | Authenticated user | Rotate own password |
| `GET` | `/api/auth/users` | CEO | List users |
| `POST` | `/api/auth/users` | CEO | Create CEO/auditor user |
| `GET` | `/api/auth/agents/credentials` | CEO | List agent credentials (hashes never exposed) |
| `POST` | `/api/auth/agents/{agent_key}/token` | CEO | Issue/rotate an agent token |
| `DELETE` | `/api/auth/agents/{agent_key}/token` | CEO | Revoke an agent token |

### 3.2 Governance — `/api/governance`

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/governance/state` | CEO / auditor | Stop state, audit count, key fingerprint |
| `POST` | `/api/governance/emergency-stop` | CEO | Activate/clear the stop switch |
| `GET` | `/api/governance/audit` | CEO / auditor | Read audit records (filterable) |
| `GET` | `/api/governance/audit/verify` | CEO / auditor | Verify the hash chain |
| `GET` | `/api/governance/secrets` | CEO / auditor | Secret metadata only |
| `POST` | `/api/governance/secrets` | CEO | Create/rotate an encrypted secret |
| `POST` | `/api/governance/secrets/{name}/reveal` | CEO | Decrypt and return a value (audited) |
| `DELETE` | `/api/governance/secrets/{name}` | CEO | Delete a secret |
| `GET` | `/api/governance/backups` | CEO / auditor | List backups with live verification |
| `POST` | `/api/governance/backups` | CEO | Create a verified online backup |
| `GET` | `/api/governance/backups/{id}/verify` | CEO / auditor | Verify checksum, integrity, tables |
| `POST` | `/api/governance/backups/{id}/restore` | CEO | Guarded restore (requires stop) |

The governance API is intentionally not yet exposed as a rich UI. The Settings page explains the governance model; operational actions are performed through the API or CLI-level tooling described below. No fake governance dashboard was added.

---

## 4. Data model

New Phase 0 tables (`backend/app/models.py`):

- `users` — email, display name, scrypt hash, role, active flag, last login.
- `auth_sessions` — hashed token, expiry, revocation, IP/user-agent.
- `agent_credentials` — one hashed token per agent, label, rotation/revocation metadata.
- `system_state` — durable key/value state, including the emergency stop.
- `secrets` — name, AES-256-GCM ciphertext, algorithm, key version, description.
- `backup_runs` — filename, path, checksum, status, manifest.

Extended:

- `audit_log` — added `seq`, `prev_hash`, `hash`, `ts` chain columns and indexes.

All changes are additive. Existing rows are preserved.

---

## 5. Alembic baseline

| Item | Value |
|---|---|
| Config | `backend/alembic.ini` |
| Environment | `backend/alembic/env.py` (uses application settings / `ORCH_DB_PATH`) |
| Baseline revision | `9cb250367ffb_phase_0_baseline.py` |
| Real database | `data/orchestrator.db` stamped at `9cb250367ffb` |
| Drift check | `alembic check` reports “No new upgrade operations detected.” |

Verified on a temporary database: `upgrade head`, `check`, and `downgrade base` all succeed. The real database was stamped at the baseline after its schema already matched the models, avoiding a destructive re-creation.

Operational rule: future schema changes must be Alembic revisions. The application still performs an additive SQLite safety upgrade at startup for older local databases, but Alembic is the source of truth.

---

## 6. Tamper-evident audit

`backend/app/audit/service.py` now maintains an append-only hash chain:

- Each row has a monotonically increasing `seq`, the previous row's `hash`, and its own SHA-256 `hash` over its canonical content.
- Startup back-fills pre-Phase-0 rows exactly once (`hash is None`). Existing hashes are never rewritten.
- `verify_audit_chain` walks the chain and reports the first mismatch: record-hash mismatch, broken link, or sequence gap.
- Tampering a record causes verification to fail; restoring the original content makes it pass again (covered by tests).
- Security events audited include login success/failure, logout, password change, user creation, agent token issue/revocation, secret write/reveal/delete, backup create/restore, and emergency stop changes.

The real database had 245 pre-Phase-0 audit rows; all were back-filled and verified `ok=True`.

Limitation: the chain detects tampering but does not prevent an attacker with full database write access from recomputing the entire chain. Anchoring the head hash outside the database (or periodic signed exports) is a later-phase hardening step.

---

## 7. Secrets

- AES-256-GCM with a 32-byte key loaded from `ORCH_SECRET_KEY_PATH` (default `data/secrets.key`).
- The key is created on first use with restrictive permissions where supported and is **not** stored in the database or backups.
- Ciphertext is versioned (`v1:…`); metadata exposes name, algorithm and timestamps, never the value.
- Reveal is CEO-only and audited.
- Rotating the key requires re-encrypting existing secrets; this is a documented operational step, not yet automated.

**Critical operational note:** losing `data/secrets.key` makes all encrypted secrets unrecoverable. Back it up separately from the database, in a different secure location.

---

## 8. Backup and restore

### 8.1 Backup

- Uses SQLite's online backup API, so it is safe while the application is running.
- Writes a `.db` file plus a JSON manifest (ID, filename, checksum, size, creator, label).
- Records the run in `backup_runs`.
- Verification checks:
  1. file exists,
  2. SHA-256 checksum matches,
  3. `PRAGMA integrity_check` returns `ok`,
  4. required tables are present (`users`, `auth_sessions`, `audit_log`, `system_state`, `projects`, `tasks`).

### 8.2 Restore

Two modes:

- **Scratch restore** (`target_path` supplied): copies the verified backup to a separate file. Safe while live operations continue. Used for inspection and tests.
- **Live restore** (no target): destructive, therefore:
  1. a pre-restore safety snapshot is always taken first,
  2. emergency stop must already be active,
  3. the database is replaced,
  4. the emergency stop is re-asserted on the restored snapshot (in case the snapshot predates it),
  5. a `governance.backup_restored` audit record is appended,
  6. `restart_required: true` is returned.

### 8.3 Runbook

**Create a backup**

```powershell
# CEO session cookie required
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/governance/backups `
  -WebSession $web -ContentType 'application/json' -Body '{"label":"manual"}'
```

**Verify a backup**

```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/governance/backups/<id>/verify -WebSession $web
```

**Restore the live database**

1. Activate emergency stop: `POST /api/governance/emergency-stop` with `{"active": true, "reason": "restore drill"}`.
2. Verify the target backup.
3. `POST /api/governance/backups/<id>/restore` with `{"confirm": "RESTORE"}`.
4. Restart the backend process (a restart is required after a live restore).
5. Confirm audit verification and health.
6. Clear the stop switch only after validation.

**Pre-Phase-0 safety copy**

`data/backups/pre-phase0-20261203T071136Z.db` was created before the upgrade and remains the rollback point.

---

## 9. Emergency stop

- Stored durably in `system_state`, so it survives restarts and snapshots.
- Enforced in the orchestrator at tick, dispatch, execute and session-interruption points.
- Activating it halts scheduling and interrupts in-flight agent sessions where a running loop permits.
- Clearing it is a separate explicit CEO action.
- A live restore re-applies the stop so the system cannot silently resume.

---

## 10. Frontend

- Login screen (`frontend/src/pages/Login.jsx`) with email/password, accessible labels, error messaging and theme toggle.
- Session bootstrap on load (`GET /api/auth/me`); unauthenticated users see the login screen.
- Global `401` handling dispatches `orch:unauthorized`, returning the console to login on expiry/revocation.
- Sign-out button and sidebar identity block (display name + role).
- Cookie-aware API client (`credentials: "same-origin"`).
- Light/dark theme remains system-default with manual toggle and `localStorage`.
- Responsive rules remain `<640 / 640–1024 / >1024`.

The production build passes. Browser-level DOM behaviour was not automated in this phase.

---

## 11. Bootstrap and credentials

- On first startup with no CEO account, `seed_ceo` creates the CEO configured by `ORCH_CEO_EMAIL` (default `ceo@local`).
- If `ORCH_CEO_PASSWORD` is not set, a random password is generated once and written to `ORCH_BOOTSTRAP_PASSWORD_FILE` (default `data/bootstrap-ceo-password.txt`), chmod `600` where supported.
- The real instance has a bootstrapped CEO (`ceo@local`). The initial password is in that file.
- **Action required:** sign in, change the password, then delete `data/bootstrap-ceo-password.txt`.
- Never commit `.env`, `data/secrets.key`, bootstrap password files, or database backups.

Test credentials (test environment only): `ceo@test.local` / `test-ceo-password-123`.

### 11.1 Password recovery

If the CEO password is lost, run this on the machine that holds the database:

```powershell
cd backend
..\.venv\Scripts\python.exe -m app.cli reset-password --email ceo@local
```

- Omit `--password` to generate a strong random password, printed once.
- The command revokes all active sessions for that account and appends an `auth.password_reset_local` audit record.
- It opens the configured SQLite database directly; it is a local operator tool, not an HTTP endpoint.
- If login throttling is active for the account, wait 5 minutes or restart the backend before signing in.

The generated password is shown once. Sign in and change it immediately.

---

## 12. Verification evidence

Executed on this machine:

| Check | Result |
|---|---|
| `pytest -q` (full backend suite) | **80 passed** |
| `npm run build` (frontend) | Passed (50 modules, production bundle) |
| `alembic upgrade head` / `check` / `downgrade base` (temp DB) | Passed; no drift |
| `alembic check` (real DB) | No new upgrade operations detected |
| Real-DB preflight on a copy | 245 audit rows back-filled; chain `ok=True`; 35 agents updated |
| Live smoke test (port 8000, dispatch disabled) | Health, login, `/me`, audit verify, governance state, anonymous 401, logout and post-logout 401 all passed |
| Headless browser smoke (system Chrome via Playwright, temporary DB) | **33/33 checks passed** — login, bad login, theme toggle/persistence, responsive nav, organisation, sample download, model modal, settings, session expiry, create/delete project, logout |
| Backend and frontend dependencies | `cryptography 51.0.0`, `alembic 1.20.1` installed in both virtualenvs |

The browser run used a disposable database and a temporary workspace. It exercised the real React app through the Vite dev proxy, including a full project create → delete cycle and an expired-session redirect. It recorded zero uncaught page errors and zero unexpected console errors. See `docs/phase-0-browser-smoke.md`.

Phase 0 integration tests (`backend/tests/test_phase0.py`) cover:

- anonymous denial and public endpoints,
- login / me / logout and cookie flags,
- bad credentials and no session issuance,
- auditor read-only enforcement,
- local password recovery: reset, session revocation, old password rejected,
- agent token identity and revocation,
- critical approvals never auto-approved and CEO attribution,
- audit tamper detection and recovery,
- encrypted secret round-trip with no plaintext at rest,
- backup creation / verification / offline restore,
- emergency stop activation and clearing.

---

## 13. Verified limitations

These are explicitly **not** claimed as complete:

1. **Browser smoke is targeted, not a full regression suite.** It ran against a disposable database with system Chrome. It did not exercise Model Configuration save/bulk apply (the modal and the disabled-state guard were verified, but no model change was committed) and did not run against the production instance. Repeat it after future UI changes.
2. **Login throttling is in-memory.** It resets on restart and does not coordinate across processes. A single-node local console is the current deployment assumption.
3. **Password recovery is local-only.** `python -m app.cli reset-password` requires filesystem access to the database and does not clear the in-memory login throttle; wait 5 minutes or restart after recovery if the account was locked.
4. **No governance UI.** Emergency stop, secrets and backups are API-driven. This is deliberate: no mock controls were added.
5. **Audit chain is not externally anchored.** Full database write access could recompute the chain. External anchoring/signed exports are future work.
6. **Secret-key rotation is manual.** Existing secrets are not automatically re-encrypted on key change.
7. **Live restore requires a process restart.** The system reports `restart_required: true`; it does not hot-reload every component.
8. **The application still contains a startup additive-upgrade path for legacy local DBs.** Alembic is authoritative; the safety path exists to avoid breaking older copies.

---

## 14. Rollback

If Phase 0 must be rolled back:

1. Stop the backend.
2. Preserve the current database and `data/secrets.key` for investigation.
3. Restore `data/backups/pre-phase0-20261203T071136Z.db` to `data/orchestrator.db`.
4. Revert code changes (or run `alembic downgrade base` only on a disposable copy; the baseline downgrade drops all tables).
5. Restart and verify health.

Because Phase 0 is additive, a code-only rollback with the Phase 0 schema present is also generally safe, but the pre-Phase-0 snapshot is the cleanest rollback.

---

## 15. Recommended immediate follow-ups

1. Repeat the browser smoke after future UI changes; extend it to cover Model Configuration save/bulk apply when those flows are exercised against a disposable database.
2. Change the bootstrapped CEO password and delete the bootstrap file.
3. Back up `data/secrets.key` separately and securely.
4. Expose read-only audit/stop status in the console, and add explicit CEO controls only when they can be tested end to end.
5. Add audit-head anchoring before enabling higher-risk autonomous phases.
