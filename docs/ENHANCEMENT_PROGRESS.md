# Enhancement progress ledger

Last updated: 2026-12-12

## Status

| Phase | State | Notes |
| --- | --- | --- |
| 0. Inspection | DONE | Baseline verified. |
| 1. Audit | DONE (with one gap) | Original 47-finding report is missing; code-derived register accepted. |
| 2. Permissions and organisation | DONE (verified) | Report: `docs/implementation/phase-2-report.md`. 192 backend tests pass, live OpenCode v2.2.0 integration verified, migration verified on a database with history. Waiting for the user's decision on Phase 3. |
| 3. Durable orchestration | NOT STARTED | |
| 4. Decision intelligence | NOT STARTED | Protected subjects and confidence shipped in Phase 2 as a foundation. |
| 5. Manual phase control | NOT STARTED | Phase 2 only closes the boundary: no agent may decide to advance a phase. |
| 6. Delivery quality engine | NOT STARTED | |
| 7. Repository-first requirements | NOT STARTED | |
| 8. Frontend transformation | NOT STARTED | |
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

- Uncommitted by request: all Phase 2 changes, plus the earlier staged F-33 fix.
- Token usage is not recorded: `session.usage.updated` carries `data.tokens.input
  / output` and `data.cost`, but `_extract_usage` looks for other key names. The
  broker decisions, claims and costs are unaffected. Phase 3 owns telemetry.

## Next action

User review of Phase 2. Do not start Phase 3 until instructed.
