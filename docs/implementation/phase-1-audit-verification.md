# Phase 1 — Audit verification

Date: 2026-12-12
Scope: code-verified review of the previously reported findings, against commit `f98084c` (branch `dev`).

## Important gap

`docs/AI_ORGANISATION_CURRENT_STATE_AUDIT.md` does **not exist** in the working tree, in Git history, or in any branch (`git log --all` has no entry for it). The 47-finding register it described is therefore not available.

Consequence:
- Findings that were named explicitly (F-33, F-03, F-21/F-22 and a few others remembered from the report) are verified below.
- The remaining IDs cannot be classified one by one until the report is restored.

To finish Phase 1, either restore that file, or accept the code-derived register below as the new baseline. Reply with which one you want.

## Verified findings

Status values: FIXED / PARTIAL / CONFIRMED / OBSOLETE / UNVERIFIED.

| ID | Finding (as reported) | Status | Evidence |
| --- | --- | --- | --- |
| F-02 / F-34 | `ProjectDetail` imports a missing `phasePanel` component, so the build fails | FIXED | `frontend/src/pages/ProjectDetail.tsx` imports `../components/postDeployment` and `../components/uiReferences`, both present. `tsc` and `vite build` pass. |
| F-03 | Frontend calls API endpoints that do not exist | FIXED | Automated comparison of every `/api/...` literal in `frontend/src/lib/api.ts` with `app.openapi()["paths"]` (114 routes) found no missing endpoint. The named dead paths (`phase/start`, `phase/validate`, `provider-quota`, `metrics/delivery`, `metrics/execution`) exist in neither side. |
| F-08 | `submit_additional_prompt` needs `completed` status and creates a `PR-nnn` task with no agent | OBSOLETE | No `additional_prompt` code remains in `backend/app` or `frontend/src`. |
| F-13 | Questions are resolved with a fixed template, not real reasoning | PARTIAL | `decisions/service.py::auto_resolve_question` now first reuses an accepted prior decision, then searches workspace context. The last resort is still a fixed sentence ("Proceed using the approved requirements…"). No model call. |
| F-15 | Task packet context is unbounded | PARTIAL | `orchestrator/prompts.py` caps refs at 25, requirements at 20, decisions at 20, UI references at 40. There is no token budget or file-size cap, and documents are not ranked by relevance. |
| F-19 | `create_all` plus ad-hoc ALTERs compete with Alembic | FIXED | `db.py::init_db` runs `alembic upgrade head`. All seven `_ensure_*` shims and every `create_all` call are gone. A fresh migration-built database matches the models exactly (tables, columns, indexes). |
| F-20 | Repo is cloned into `repo/` but the task packet never says so | CONFIRMED | `github/service.py::ensure_repo_checkout` uses `<workspace>/repo`. `orchestrator/prompts.py` never mentions `repo/`; agents are told to work in the workspace root. |
| F-21 | Agents may `edit *` (wide write scope) | CONFIRMED | `org/catalog.py` defines `write_scope` per agent, but the only consumers are prompt text (`agents/generate.py`, `orchestrator/prompts.py`). No code path blocks a write outside the scope. `opencode.jsonc` has no path rule. |
| F-22 | Shell access is broad | CONFIRMED | `SHELL_ALLOWLISTS` / `SHELL_DENYLIST` in `org/catalog.py` are rendered into agent prompts only. `opencode.jsonc` denies just `external_directory *` and `shell git push *`. `rm`, `Remove-Item`, `curl` and similar are not blocked at runtime. |
| F-33 | Two project completion paths | FIXED (this session) | `orchestrator/service.py::_complete_project` is the only writer of `project.status = "completed"` and runs `_completion_blockers` inside itself. `_advance_stage` refuses any key that is not a live stage. |

## New findings (code-derived)

| ID | Finding | Severity | Evidence |
| --- | --- | --- | --- |
| N-01 | Phases advance automatically; there is no user-started phase gate | P0 (product) | `orchestrator/service.py::_stage_driver` → `_advance_project` advances on task completion. No "start phase" endpoint exists. |
| N-02 | Running-session state is process-local | P0 (reliability) | `_sessions`, `_waiters`, `_agent_runs`, `_scheduled_tasks` globals in `orchestrator/service.py`. A restart loses session tracking; tasks stay `in_progress`. |
| N-03 | No task checkpoint/resume | P1 | Recovery re-queues stalled work (`_recover_stalled_projects`) instead of resuming a persisted checkpoint. |
| N-04 | Permission rules are advisory, not enforced | P0 (security) | See F-21/F-22. Enforcement must move to the tool/permission boundary. |
| N-05 | Requirement intake is upload-first, not repository-first | P1 | `intake/router.py` upload endpoint is the only requirement source; `github/service.py` only verifies and clones. |
| N-06 | 114 backend routes, few used by the UI | P2 | Governance, secrets, backups, approvals, agent credentials, metrics have no UI. |
| N-07 | Discussion, decision and documentation centre screens still exist | P2 | `App.tsx` routes `/discussion`, `/decisions`, `/documentation`. |
| N-08 | No token or cost budget is enforced | P1 | `metrics/` records usage; nothing limits it per project, phase, task or agent. |
| N-09 | Data cleanup SQL runs inside `init_db` | P2 | `db.py::_normalise_autonomous_state` mutates rows at start-up. This belongs in a migration or a one-off script. |

## Not verifiable in Phase 1

- Live end-to-end delivery run (needs OpenCode service and model quota).
- Agent behaviour under real model load.
- Query performance at scale (no production data set).

## Recommended order (dependency-based)

1. Permission enforcement at the boundary (N-04, F-21, F-22) — everything else builds on it.
2. Durable execution state and resume (N-02, N-03).
3. Manual phase control (N-01) — changes the stage driver.
4. Decision intelligence upgrade (F-13).
5. Repository-first requirements (N-05, F-20).
6. Context and token budget (F-15, N-08).
7. Organisation compaction (49 agents → about 11–15).
8. Frontend transformation (N-06, N-07).
9. Security and reliability hardening.
10. End-to-end validation.
