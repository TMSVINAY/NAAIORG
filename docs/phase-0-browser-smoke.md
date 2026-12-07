# Phase 0 Browser Smoke Results

**Date:** 2026-12-03
**Environment:** Windows, system Google Chrome driven by Playwright (headless)
**Target:** Vite dev server at `http://127.0.0.1:5173` proxying to FastAPI at `http://127.0.0.1:8000`
**Database:** disposable SQLite database in the temp directory, seeded with a known CEO account
**Dispatch:** disabled (`ORCH_DISPATCH_ENABLED=0`)

The real `data/orchestrator.db` was not used or modified by this run.

## Result

**33 / 33 checks passed. Zero uncaught page errors. Zero unexpected console errors.**

The only HTTP 401s were the intentional ones from the bad-password and session-expiry checks.

## Checks

| Area | Checks | Result |
|---|---|---|
| Login screen | Renders “Sign in”; email and password fields visible | Pass |
| Bad credentials | Error message shown; remains on login screen | Pass |
| Valid login | Enters console; sidebar identity “Chief Executive Officer”; role “CEO”; dashboard heading | Pass |
| Theme | Toggle changes `data-theme`; choice survives reload | Pass (light → dark, persisted) |
| Responsive nav | Toggle visible at 480px; sidebar off-canvas then opens on toggle; toggle hidden at 1280px | Pass |
| Organisation | Page renders | Pass |
| New project / download | Page renders; sample requirement downloads (2,210 bytes) | Pass |
| Model configuration | 35 agent rows; bulk Apply disabled while empty; Edit modal opens with the current model prefilled; Cancel works | Pass |
| Settings | Governance copy and theme controls present | Pass |
| Session expiry | Clearing the session cookie and triggering a poll returns the app to login | Pass |
| Project lifecycle | Create via API → workspace created → delete through UI → row removed → workspace removed → API confirms deletion | Pass |
| Logout | Sign-out returns to login; deep link while logged out shows login | Pass |
| Console health | No uncaught exceptions; no unexpected console errors | Pass |

## What this run did not cover

- Model Configuration **save** and **bulk apply** were not committed; only the modal, prefilled value and disabled-state guard were verified.
- Workflow execution, approvals, reports and OpenCode session integration were not exercised (dispatch was disabled).
- The run used a disposable database, not the real CEO instance.
- No screenshot or trace is stored in the repository; the run was a one-off local verification.

Repeat this smoke after future UI changes. Extend it to cover Model save/bulk apply against a disposable database before relying on those flows.
