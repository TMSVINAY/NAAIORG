# Milestone 1 — Security & Permission Model

## 1. Trust boundaries

| Boundary | Control |
| --- | --- |
| Dashboard → Orchestrator | localhost bind by default; optional `DASHBOARD_TOKEN` bearer header; no secrets ever returned |
| Orchestrator → OpenCode | Basic auth from `~/.config/opencode/service.json`, read server-side only; redacted in logs |
| Agents → filesystem | OpenCode `permissions` (deny by default + explicit allows) and orchestrator path sandbox |
| Agents → network | `webfetch`/`websearch` denied by default for all org agents; `external_directory` denied |
| Agents → shell | allowlist per role; `git push *`, `rm -rf *`, `Invoke-WebRequest *`, `curl *` denied for everyone |
| Agents → other agents' sessions | `subagent` denied (the orchestrator is the only dispatcher) |
| Production deploy | hard gate: requires an `approvals` row of kind `production_deploy` with `status='approved'` |

## 2. OpenCode permission strategy (per agent)

Ordered rules, **broad deny first, then narrow allows** (last match wins):

```jsonc
[
  { "action": "*",              "resource": "*",                      "effect": "deny"  },
  { "action": "read",           "resource": "*",                      "effect": "allow" },
  { "action": "glob",           "resource": "*",                      "effect": "allow" },
  { "action": "grep",           "resource": "*",                      "effect": "allow" },
  { "action": "edit",           "resource": "<dept-scope>/**",        "effect": "allow" },
  { "action": "edit",           "resource": "shared/**",             "effect": "allow" },
  { "action": "edit",           "resource": "AGENTS.md",             "effect": "allow" },
  { "action": "shell",          "resource": "<role shell allowlist>", "effect": "allow" },
  { "action": "external_directory", "resource": "*",                  "effect": "deny"  },
  { "action": "webfetch",       "resource": "*",                      "effect": "deny"  },
  { "action": "websearch",      "resource": "*",                      "effect": "deny"  },
  { "action": "subagent",       "resource": "*",                      "effect": "deny"  },
  { "action": "question",       "resource": "*",                      "effect": "deny"  }
]
```

- Read-only roles (QA testers pre-execution, security auditors, release manager) get **no** `edit`
  allow at all — they write their reports through a narrow `reports/<dept>/**` allowance only where required.
- Managers get `edit` only for their department folder + `reports/**`.
- The orchestrator also injects **session-level `permissions`** on session creation (verified supported
  field) so a single run can be tightened further without changing global agent config.
- `ask` is used only where the CEO must decide: `shell` commands outside the allowlist of a
  **DevOps/Engineering** agent, and any `production_deploy`-related action. Those surface in the
  Approval Center through `permission.asked` and are answered with
  `POST /api/session/{id}/permission/{requestID}/reply` (`once` / `reject`).

## 3. Orchestrator path sandbox

Every filesystem path accepted from the API (requirement doc path, document path, workspace path) is:

1. Normalized (`os.path.realpath`, `~` expansion).
2. Checked to be inside `WORKSPACE_ROOT` (for reads/writes it manages) **or** explicitly allowed
   read-only roots for requirement intake (`REQUIREMENT_READ_ROOTS`, default: user Documents/Desktop/Downloads).
3. Rejects `..`, UNC traversal, symlink escapes, and any path outside allowed roots → `400` + audit row.

The requirement document is **copied** into `workspace/projects/<slug>/requirements/` and hashed; the
original is never modified or deleted.

## 4. Governance rules implemented as code (not prompts)

| Rule | Enforcement |
| --- | --- |
| Never delete project data without approval | no delete endpoints for projects/documents; filesystem deletes rejected by sandbox; workspace removal only via explicit CEO action with typed confirmation |
| Never expose credentials | response filter strips `password`, `token`, `secret`, `api_key`, `authorization` recursively; settings show `configured` booleans |
| Never commit secrets | shell deny rules for `git push *` (agents) + `.env` read `ask` inherited from OpenCode base policy |
| Never run unknown scripts without inspection | shell allowlist; `deny` on `*.ps1`/`*.bat`/`*.sh` execution except through approved tools |
| Never overwrite user-owned work | writes limited to project workspace; pre-write snapshot via OpenCode `GET /api/session/{id}/diff`; user files outside workspace untouched |
| Never deploy to production without approval | lifecycle gate + `production_deploy` approval row |
| Never silently change approved requirements | approved `project_documents` get `status='approved'`; superseding requires a new approval event, old version retained |
| Never mark untested features tested | `task.status='completed'` for development tasks requires a linked QA execution with results; QA tasks can only be completed by QA agents |
| Never fabricate activity | activity rows only from real OpenCode events or orchestrator state transitions, each carrying `session_id`/`task_id`; UI shows raw event type |
| Maintain git history | workspace repos initialized with meaningful commits per phase by the orchestrator (agents may not `git push`) |

## 5. Approval classes

| Class | Raised by | Approver | Blocks |
| --- | --- | --- | --- |
| Requirement analysis | Chief AI Officer | CEO | architecture phase |
| Architecture | Solution Architect | CEO | development phase |
| Scope change | any manager via Chief AI Officer | CEO | resumption of affected work |
| Security exception (critical/high) | Security Manager | CEO | release |
| Milestone/dimension | Engineering Manager | CEO | next phase (if configured) |
| Production deploy | DevOps Manager | CEO | deploy execution |
| Permission `ask` | OpenCode runtime | CEO (or auto-policy) | the pending agent step |

## 6. Audit & logging

- `audit_log` for every state change (actor, entity, before/after, request id).
- Application logs at `LOG_LEVEL` to `logs/orchestrator.log` with secret redaction filter.
- OpenCode session logs preserved by session id (`GET /api/experimental/session/{id}/log`) and referenced
  from `task_executions.log_path`.
- Retention: nothing auto-deleted; cleanup only via explicit CEO-approved action.
