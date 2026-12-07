# Advanced AI Organisation — Upgrade Blueprint & Phased Implementation Plan

**Date:** 2026-12-03  
**Author role:** Enterprise Architect / CTO / Chief AI Officer  
**Status:** Phase 0 implemented and verified — see `docs/phase-0-implementation-report.md`  
**Scope:** Upgrade the existing AI software-development organisation into an advanced, self-managing, multi-agent enterprise **without rebuilding what already works**.

> **Honesty contract:** Everything marked **VERIFIED** below was observed in the repository. Everything marked **PROPOSED** is not built yet. This document does not claim any integration is operational unless the code proves it. No mock dashboards, fake metrics, or pretend integrations will be added.

---

## 0. Executive summary

The existing system is **a real, working AI software-development organisation**, not a demo:

- A FastAPI + SQLAlchemy/SQLite backend with a durable orchestrator.
- A React/Vite executive console.
- **9 departments and 35 agents** with responsibilities, prohibited actions, write scopes, reporting lines, model tiers, and generated OpenCode agent files.
- A **real 8-stage project lifecycle** (analysis → architecture → development → QA → security → documentation → deployment prep → release review) with dependency-aware tasks, real OpenCode sessions, live activity, approvals, questions, audit logs, deliverables, and watchdog recovery.
- Verified end-to-end with the calculator project and with automated backend tests.

It is **not yet** a full business enterprise. It is an excellent **software-delivery core** with a thin executive layer. The upgrade therefore has one central design rule:

> **Preserve and wrap the proven SDLC engine. Add enterprise capabilities as new bounded modules around it. Never destabilise the execution core.**

### What is missing (headline)

| Requested capability | Current state | Verdict |
|---|---|---|
| AI C-suite (CEO, COO, CTO, CFO, CHRO, CMO, CSO, CISO, CPO, Chief of Staff) | One AI `chief-ai-officer`; the human is CEO | **Partial** — add executive council without duplicating the human CEO |
| 14 business departments | 9 software-delivery departments | **Gap** — add Finance, HR, Marketing, Sales, Support, Data, Legal, R&D, Strategy, Innovation, QA already exists |
| Multi-agent collaboration & delegation | Tasks, dependencies, questions, approvals, activity feed | **Partial** — add agent mailbox, delegation, review threads, conflict escalation |
| Autonomous project management | Strong SDLC stage engine | **Partial** — add generic business projects, SLAs, deadline/bottleneck detection, reports |
| Organisational brain (knowledge, memory, decision history, SOPs, policies) | Only `shared/status.md` and `shared/decisions.md` in each workspace | **Gap** — add permissioned knowledge/memory store |
| Real-time BI & executive reports | Dashboard counts, activity, tasks | **Gap** — add metrics/rollups, finance data model, scheduled reports |
| Self-improvement engine | Watchdog + retries only | **Gap** — add performance analytics, experiments, change control |
| Automation engine | Orchestrator task dispatch only | **Gap** — add scheduler, document/report generation, approved integrations |
| Security & governance | Audit log, approval kinds, agent file permissions | **Partial** — add auth/RBAC, agent identity, secrets, backup, audit chain |
| Innovation lab | None | **Gap** — add a controlled lab department |
| Human-AI executive control centre | Good SDLC console | **Partial** — add CEO chat, authority matrix, pause/kill, audit centre |
| Enterprise-grade UI | Professional dark/light console | **Partial** — add executive, finance, knowledge, automation, security pages |

### What must not be rebuilt

- Do **not** replace FastAPI, SQLAlchemy, SQLite, React, or Vite.
- Do **not** rewrite the orchestrator, stage machine, task engine, approval flow, or agent catalog from scratch.
- Do **not** replace the 35 working agents. Extend the catalog.
- Do **not** make SQLite the permanent enterprise database if multi-user concurrency becomes real; plan a PostgreSQL migration path, but do not block the upgrade on it.

### Recommended path

A **7-phase, independently valuable upgrade**, starting with safety and governance (Phase 0) because every later autonomous capability increases blast radius. Each phase ships a working increment with tests, documentation, rollback, and a CEO-visible result.

---

## 1. Audit method & evidence

### 1.1 Evidence inspected

| Area | Evidence |
|---|---|
| Organisation catalog | `backend/app/org/catalog.py` — 9 departments, 35 `AgentDef` entries |
| Seeding | `backend/app/org/seed.py` — idempotent departments/agents/settings, manager mapping |
| Agent generation | `backend/app/agents/generate.py` — Markdown + YAML agent files, report contract |
| Execution | `backend/app/orchestrator/service.py` — event consumer, dispatch, watchdog, retries, auto-approval |
| Stage machine | `backend/app/orchestrator/stages.py` — 8 stages, task templates, approvals/questions |
| Task engine | `backend/app/tasks/engine.py` — DAG, claim/complete/fail, retry, duplicate-execution guard |
| Task packet | `backend/app/orchestrator/prompts.py` — token-compacted context assembly |
| OpenCode integration | `backend/app/opencode/client.py` — verified service endpoints only |
| Intake | `backend/app/intake/router.py`, `workspace.py`, `extract.py` — upload, extraction, directory validation, workspace seeding |
| API surface | `backend/app/main.py`, `org/router.py`, `projects/router.py`, `tasks/router.py`, `approvals/router.py`, `questions.py`, `activity_router.py`, `opencode/events.py` |
| Persistence | `backend/app/models.py`, `db.py` — SQLite WAL, FK on, unique running-execution index |
| Audit/activity | `backend/app/audit/service.py`, `activity.py`, `orchestrator/pubsub.py` |
| Frontend | `frontend/src/App.jsx`, `pages/*`, `ui.jsx`, `hooks.js`, `styles.css`, `api.js` |
| Docs | `docs/architecture-v2.md`, `docs/implementation-report.md`, `docs/audit-2026-11-30.md`, `docs/milestone-2-report.md` |
| Tests | `backend/tests/` — org, seed, gates, intake, task engine, orchestrator, OpenCode fake |
| Runtime | Backend on `127.0.0.1:8000`; health OK; calculator project completed with approvals/questions resolved |

### 1.2 Verified capabilities (do not rebuild)

1. **Real agent execution.** Tasks create real OpenCode sessions with a specific agent and model; completion is observed from events/messages; failures are retried; duplicate running executions are blocked by a unique index.
2. **Real stage lifecycle.** Projects advance through 8 gated stages with per-stage task templates and deliverables.
3. **Real governance primitives.** Approvals with kinds (including `security_exception`, `production_deploy`), approval events, CEO questions, audit logs, activity stream, and an auto-approval handler bounded away from critical kinds.
4. **Real recovery.** Stale executions (no heartbeat) are interrupted and requeued; transient provider errors are requeued up to 2 times.
5. **Real organisation.** Departments, agents, reporting lines, write scopes, shell profiles, model tiers, prohibited actions, and generated agent files are persisted and served by API.
6. **Real intake.** Requirement upload/extraction, directory validation, workspace skeleton, agent config copies, `AGENTS.md`, status/decisions files.
7. **Real UI.** Executive dashboard, organisation, agents, model configuration, new project, project list/detail, workflow, approvals, reports, settings; light/dark; SSE activity.

### 1.3 Verified weaknesses / risks

| # | Risk | Impact | Evidence |
|---|---|---|---|
| W1 | **No API authentication / human identity** | Anyone on the host can call offer/approve endpoints | Routers have no auth dependency |
| W2 | **No RBAC or agent identity** | Cannot prove who did what; agent permissions are filesystem-scoped only | Agent files carry permissions; API is open |
| W3 | **SQLite single-writer** | Concurrency ceiling; enterprise multi-user unsafe | `db.py` |
| W4 | **In-process pub/sub only** | SSE events lost across multiple backend processes; no durable outbox | `pubsub.py` |
| W5 | **No backup/restore/DR automation** | Data loss risk; no tested restore | No backup module |
| W6 | **Audit log is append-only but not tamper-evident** | Insider/agent could alter history | `audit/service.py` |
| W7 | **No encryption at rest** | Requirements/credentials on disk in plaintext | SQLite + workspace files |
| W8 | **Broad filesystem allowlist** | Target dirs under repo root and home; agent workspace copying | `intake/workspace.py` |
| W9 | **Agent reports can claim unverified success** | Hallucinated verification risks trust | `report.py` parses text; no independent verification gate |
| W10 | **No migrations** | Schema changes rely on `create_all` | `init_db()` |
| W11 | **No cost/usage accounting** | Can't report operational cost or profitability | No token/cost tables |
| W12 | **No scheduled reports or notifications** | BI is pull-only | No scheduler |
| W13 | **No real browser E2E** | UI regressions caught late | No Playwright config in repo tests |
| W14 | **Shared `status.md`/`decisions.md` are the only memory** | No searchable institutional knowledge | Workspace files |
| W15 | **Auto-approval logic is powerful** | Must remain strictly bounded; any bug is high impact | `service.py` approval handler |

---

## 2. Gap analysis against the 13 requested areas

Legend: **A** = already present, **P** = partial, **G** = gap.

| # | Requirement | Verdict | What exists | What to add |
|---|---|---|---|---|
| 1 | Advanced AI leadership | **P** | `chief-ai-officer`; human CEO; approval-manager; agent-monitor | Executive council (COO/CTO/CFO/CHRO/CMO/CSO/CISO/CPO/Chief of Staff) with authority matrix, KPIs, reporting, escalation |
| 2 | Autonomous departments | **P** | 9 delivery departments, 35 agents | Business departments: R&D, Finance, HR, Marketing, Sales, Customer Support, Data Analytics, Legal & Compliance, Cybersecurity (extend Security), Strategy, Innovation; department heads + agents + workflows + KPIs |
| 3 | Multi-agent collaboration | **P** | Task dependencies, questions, approvals, activity | Agent mailbox, delegation records, review requests, shared context packages, conflict escalation, decision records |
| 4 | Autonomous project management | **P** | Strong SDLC projects; priorities; progress; stage reports | Generic project types, deadlines/SLAs, bottleneck detection, auto-reassignment, project reports, lessons learned |
| 5 | Organisational intelligence | **G** | Per-project `shared/status.md`, `shared/decisions.md` | Permissioned knowledge base, long/short-term memory, department knowledge, decision history, SOPs, policies, lessons learned, search |
| 6 | Business intelligence | **P** | Agent/project/task counts, activity, deliverables | Metrics store, finance model (real inputs only), agent productivity, costs, revenue/profit, completion rates, alerts, daily/weekly/monthly reports |
| 7 | Self-improvement engine | **G** | Watchdog, retries, auto-approval | Performance analysis, workflow inefficiency detection, automation recommendations, agent scorecards, knowledge-gap detection, controlled experiments, change log, rollback |
| 8 | Advanced automation | **G** | Orchestrator dispatch | Scheduler, document/report generation, notifications, approved integration adapters (email/CRM/etc. only when configured), idempotency, retries, audit |
| 9 | Security & governance | **P** | Audit log, approval kinds, generated agent permissions | Auth, RBAC, agent identity/tokens, secrets management, encryption at rest, audit hash chain, backup/DR, emergency stop, compliance checks |
| 10 | Innovation lab | **G** | None | Lab department, opportunity pipeline, research tasks, prototype workspace, business-case scoring, executive proposals |
| 11 | Human-AI collaboration | **P** | Approvals, questions, project control, dark/light | CEO chat with AI CEO, strategic objectives, authority matrix, pause/kill agents, permission management, automation policy, full audit centre |
| 12 | Advanced UI | **P** | Professional console for SDLC | Executive command centre, finance, knowledge, automation, security/audit, innovation, self-improvement, org workflow visualisation |
| 13 | Implementation discipline | **A/P** | Tests, docs, reports | Migrations, CI, E2E, load tests, DR drills, phase gates |

### Duplicate responsibilities to resolve

- `chief-ai-officer` currently acts as coordinator, strategist, and CTO. Split technology ownership to a **CTO** agent, keep coordination with **Chief of Staff**, and keep `chief-ai-officer` as the **AI CEO’s chief operating counterpart** (or rename explicitly to avoid confusion with the human CEO).
- `security-manager` covers both security assurance and CISO-level risk governance. Split: **CISO** owns policy/risk/incident governance; `security-manager` owns delivery security reviews.
- `engineering-manager` and future **CTO** overlap on technical standards. Define RACI: CTO sets standards/architecture direction; engineering manager executes staffing and delivery.
- `approval-manager` and `agent-monitor` both touch recovery/incidents. Keep approval decisions with approval-manager; keep health/recovery with agent-monitor; require cross-notification for incidents involving approvals.

---

## 3. Target architecture

### 3.1 Design principles

1. **Modular monolith first.** Keep one deployable backend; add bounded modules. Microservices are not justified at current scale.
2. **Durable state is the source of truth.** Anything important (tasks, approvals, knowledge, metrics, automation runs) lives in the database, not in process memory.
3. **Every autonomous action is attributable, auditable, and reversible where possible.**
4. **Human authority is explicit.** A machine-readable authority matrix decides what can be auto-approved, what needs an AI executive, and what requires the human CEO.
5. **No fake data.** If finance/CRM/email is not configured, the UI says “not configured”, never shows invented numbers.
6. **Additive schema changes.** Use migrations; never break existing tables.
7. **Fail safe.** Emergency stop must halt dispatch, automation, and self-modification without corrupting state.

### 3.2 Layered architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│  Human-AI Executive Control Centre (React/Vite)                      │
│  Command · CEO Chat · Departments · Projects · Knowledge · BI ·      │
│  Automation · Innovation · Security & Audit · Self-Improvement       │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ REST + SSE (auth required)
┌───────────────────────────────▼──────────────────────────────────────┐
│  FastAPI Application (modular monolith)                              │
│                                                                      │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌─────────────┐  │
│  │ Identity &   │ │ Executive    │ │ Coordination │ │ Knowledge & │  │
│  │ Governance   │ │ Leadership   │ │ Engine       │ │ Memory      │  │
│  │ auth, RBAC,  │ │ council,     │ │ mailbox,     │ │ KB,decisions│  │
│  │ policy, audit│ │ authority,   │ │ delegation,  │ │ SOPs, search│  │
│  │ secrets, DR  │ │ KPIs         │ │ conflicts    │ │             │  │
│  └──────────────┘ └──────────────┘ └──────────────┘ └─────────────┘  │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌─────────────┐  │
│  │ Project &    │ │ BI & Metrics │ │ Automation   │ │ Innovation  │  │
│  │ Task Engine  │ │ rollups,     │ │ scheduler,   │ │ Lab         │  │
│  │ (existing +  │ │ finance,     │ │ integrations │ │ pipeline,   │  │
│  │ extensions)  │ │ reports      │ │ outbox       │ │ prototypes  │  │
│  └──────────────┘ └──────────────┘ └──────────────┘ └─────────────┘  │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────────────────────┐  │
│  │ Self-         │ │ Agent        │ │ Existing SDLC Orchestrator   │  │
│  │ Improvement   │ │ Registry &   │ │ stages, dispatch, watchdog,  │  │
│  │ experiments,  │ │ Runtime      │ │ approvals, questions, retries │  │
│  │ change control│ │ (existing +) │ │                              │  │
│  └──────────────┘ └──────────────┘ └──────────────────────────────┘  │
│                                                                      │
│  Durable event outbox · audit hash chain · scheduler · policy engine  │
└───────────────────────────────┬──────────────────────────────────────┘
                                │
        ┌───────────────────────┼─────────────────────────┐
        ▼                       ▼                         ▼
  SQLite (now)           OpenCode service           Approved external
  PostgreSQL (later)     (agent execution)          integrations (only
                                                     when configured)
```

### 3.3 Why these boundaries

- **Identity & Governance** must sit under every other module; it is not an afterthought.
- **Knowledge & Memory** must be separate from project workspaces so it survives projects and can be permissioned.
- **Coordination Engine** must be separate from the SDLC stage machine so business projects can reuse it.
- **BI & Metrics** must read from immutable events and task/execution facts, not from UI counters.
- **Automation** must use an outbox + idempotency keys so retries never duplicate side effects.
- **Self-Improvement** must never mutate production directly; it proposes changes through change control.

---

## 4. Governance, security & authority model

### 4.1 Human vs AI authority

The human CEO remains final authority. The machine-readable matrix below is proposed; it must be enforced in code, not just documented.

| Decision | AI executive may decide | AI may decide with approval-manager | Human CEO required |
|---|---|---|---|
| Routine milestone completion | ✅ | — | — |
| Minor clarification / no-op question | ✅ | — | — |
| Non-destructive internal document update | ✅ | — | — |
| Task reassignment within same department | ✅ | — | — |
| Cross-department priority change | — | ✅ | — |
| Architecture change after approval | — | — | ✅ |
| Requirement/scope change | — | — | ✅ |
| Security exception | — | — | ✅ |
| Production deployment | — | — | ✅ |
| Credential/permission grant | — | — | ✅ |
| Financial transaction / spend | — | — | ✅ |
| Agent hire/fire or model change above cost cap | — | ✅ (recommend) | ✅ (final) |
| Self-modification of orchestrator/policy code | — | — | ✅ + tests + rollback |
| Destructive/irreversible action | — | — | ✅ |

**Rule:** The approval-manager may auto-approve only categories explicitly listed as “routine” in the policy table. It must **never** auto-approve `security_exception`, `production_deploy`, `scope_change`, destructive actions, financial actions, or changes to approved requirements. This existing constraint must be preserved and tested.

### 4.2 Identity & RBAC

Proposed roles:

| Role | Scope |
|---|---|
| `ceo` | Full read; approve critical; pause/kill; manage permissions; emergency stop |
| `executive` (AI) | Read all permitted; propose/decide within authority; no critical approvals |
| `department_head` | Department read/write; assign within department |
| `agent` | Own tasks, own write scope, own mailbox; no global read |
| `auditor` | Read-only audit, security, compliance |
| `automation` | Scoped integration actions only; no approval authority |

Implementation:
- Human login with password hash (Argon2id) + server-side session cookie (HttpOnly, SameSite=Strict) or short-lived JWT.
- Agent identity: per-agent API token stored hashed; every agent-originated write records `actor_type=agent`, `actor_id`.
- Policy engine: small JSON policy table evaluated server-side for every mutating endpoint. Deny by default.
- Service-to-service (OpenCode) credentials remain in the existing service config; never in the repo.

### 4.3 Audit hardening

- Add `prev_hash` and `hash` columns to `audit_logs`; compute a SHA-256 chain over canonical JSON.
- Add a daily verification job that detects tampering and raises a critical alert.
- Log reads of confidential knowledge items (not just writes).
- Keep an append-only export to a separate file for disaster recovery.

### 4.4 Secrets, encryption, backup

- `.env` remains for local dev; add an encrypted secrets table for integration credentials (Fernet or AES-GCM with a key from OS keyring/env).
- Encrypt sensitive knowledge items and integration credentials at rest; never log secret values.
- Nightly SQLite online backup using `VACUUM INTO` or the backup API; retain 7 daily + 4 weekly; verify restore monthly.
- Document and test a restore runbook. “An untested backup is not a backup.”

### 4.5 Emergency stop

- A global `system_state` row: `running | paused | emergency_stopped`.
- Emergency stop: stop dispatching new tasks, stop automation runs, stop self-modification jobs, interrupt running sessions where safe, keep API read-only.
- Only `ceo` can clear it; every transition is audited.

---

## 5. Organisation design (target)

### 5.1 Executive council

The human CEO sits above the AI executive council. The AI council does not replace the human; it prepares decisions, executes within authority, and escalates.

| AI executive | Owns | Key KPIs | Escalates to |
|---|---|---|---|
| **AI CEO** (rename/reframe `chief-ai-officer`) | Strategy execution, cross-department priorities, CEO reporting | Objective completion, cycle time, escalation quality | Human CEO |
| **Chief of Staff** | Coordination, agendas, decision logs, cross-department follow-ups | Decision latency, follow-up closure, meeting/decision hygiene | AI CEO |
| **COO** | Daily operations, delivery throughput, SLAs | Throughput, WIP, blocked-task age, SLA adherence | AI CEO |
| **CTO** | Technology standards, architecture direction, engineering quality | Architecture conformance, defect escape rate, tech debt | AI CEO |
| **CFO** | Budget, cost per project, forecast, profitability inputs | Cost variance, burn, margin (only with real data) | Human CEO |
| **CHRO** | Agent workforce: roles, workload, performance, capacity | Utilisation, agent scorecards, capacity risk | AI CEO |
| **CMO** | Marketing strategy, brand, campaign plans | Campaign outcomes (only with real data) | AI CEO |
| **CSO (Sales)** | Pipeline, proposals, revenue growth | Pipeline, conversion (only with real data) | Human CEO |
| **CISO** | Security policy, risk register, incidents, compliance | Open critical risks, incident MTTR, compliance gaps | Human CEO |
| **CPO** | Product strategy, discovery, roadmap, innovation intake | Discovery cycle time, adoption signals, roadmap health | AI CEO |

**Important:** financial, sales, and marketing KPIs require real external data. Until integrations are configured, these executives produce **plans and frameworks**, and dashboards show **“data source not configured”** — never fabricated numbers.

### 5.2 Department map

Keep the 9 existing delivery departments and add business departments:

| Department | Head agent | Primary agents |
|---|---|---|
| Executive & Operations | AI CEO | Chief of Staff, approval-manager, agent-monitor, COO |
| Product Management | CPO / product-manager | business-analyst, feature-forge, UX researcher |
| Architecture | CTO / solution-architect | database-architect, api-architect, ui-ux-architect |
| Engineering | CTO / engineering-manager | frontend, backend, database, integration engineers |
| Quality Assurance | qa-manager | functional, API, UI automation, performance, regression testers |
| Security & Cybersecurity | CISO / security-manager | app-security-auditor, code-security-reviewer, dependency auditor |
| DevOps & Platform | CTO / devops-manager | docker, ci-cd, deployment, infrastructure, monitoring engineers |
| Documentation | documentation-manager | technical writer, user documentation writer, API documenter |
| Release & Delivery | release-manager | release, deployment verifier |
| **R&D** | Head of R&D | research analysts, prototyping engineers |
| **Finance & Accounting** | CFO | financial analyst, cost controller, budget planner |
| **Human Resources** | CHRO | workforce planner, performance analyst, recruiting coordinator |
| **Marketing & Advertising** | CMO | brand strategist, content strategist, campaign analyst |
| **Sales & Business Development** | CSO | pipeline analyst, proposal writer, partnership analyst |
| **Customer Support** | Head of Support | support triage, knowledge-base editor, escalation analyst |
| **Data Analytics** | Chief Data Officer (or COO) | data analyst, metrics engineer, reporting analyst |
| **Legal & Compliance** | General Counsel (or CISO) | compliance analyst, contract reviewer, privacy analyst |
| **Strategy & Planning** | Chief of Staff | strategy analyst, market analyst, OKR planner |
| **Innovation Lab** | Head of Innovation | opportunity scout, research scientist, prototype lead, business-model analyst |

**Total target:** ~20 departments, ~70–85 agents. Do not add all at once; phase additions by business value.

### 5.3 Agent definition extensions

Add fields to the agent catalog (additive, backward compatible):

- `authority_level` / `decision_rights`
- `kpis` (name, target, measurement source)
- `escalation_path`
- `cost_center`
- `knowledge_scopes` (read/write)
- `integration_scopes`
- `max_parallel_tasks`
- `review_required_for` (task types)
- `performance_history` (derived, not hardcoded)

---

## 6. Coordination engine (multi-agent collaboration)

### 6.1 New primitives

| Primitive | Purpose |
|---|---|
| **Agent mailbox** | Point-to-point messages with subject, body, links, priority, status, read receipts |
| **Delegation** | A formal record: delegator, delegate, task, authority, deadline, acceptance criteria, status |
| **Review request** | Request another agent/department to review a deliverable; threaded comments; verdict |
| **Handoff** | Structured context package between stages/agents (what was done, decisions, open risks, files) |
| **Conflict record** | When two agents disagree on a decision; captures positions, evidence, escalation, resolution |
| **Decision record** | Immutable decision log with rationale, alternatives, authority, affected artifacts |
| **Notification** | In-app + optional email/webhook, deduplicated |

### 6.2 Rules

- Every task has exactly one accountable owner and a deadline (or explicit “no deadline” reason).
- Delegation does not transfer accountability unless the delegator records it.
- A review request blocks completion until a verdict exists (approve / changes requested / reject).
- Conflicting decisions cannot be silently resolved by either party; they escalate to the nearest common manager, then AI CEO, then human CEO for critical categories.
- Every decision record is written to the knowledge base with permission scope.

### 6.3 Conflict escalation ladder

1. Direct discussion via mailbox (bounded time).
2. Department head mediation.
3. AI CEO / Chief of Staff decision.
4. Human CEO for critical, irreversible, financial, security, or approved-requirement changes.

---

## 7. Autonomous project management

### 7.1 Keep the SDLC engine; generalise project types

Add `project_type`:
- `software_delivery` (existing 8-stage engine)
- `business_initiative` (generic stages: discover → plan → execute → review → close)
- `research` (question → method → evidence → findings → recommendation)
- `innovation` (opportunity → prototype → evaluate → proposal → decision)
- `compliance` (assess → remediate → verify → attest)

The existing stage engine becomes one strategy behind a `ProjectStrategy` interface. No rewrite of task generation; add strategies.

### 7.2 Project management capabilities to add

- Deadlines and SLAs per task/stage/project.
- Bottleneck detection: tasks blocked beyond threshold, dependency chains, agent overload, repeated retries.
- Auto-reassignment proposal (not silent reassignment for sensitive work).
- Progress forecasting based on completed work and remaining dependencies.
- Automated project reports at stage gates and on demand.
- Lessons-learned capture on close; feed into knowledge base.
- Quality checks: definition-of-done verification, deliverable presence, independent review.
- Blocked-task escalation with reason and owner.

### 7.3 Deadline/SLA model

- `due_at`, `sla_hours`, `escalation_at`, `escalated_to`.
- A scheduler checks every few minutes; emits alerts and creates escalation records.
- Never auto-extend deadlines without an audited decision.

---

## 8. Organisational intelligence (brain)

### 8.1 Knowledge model

| Entity | Contents | Scope |
|---|---|---|
| `KnowledgeItem` | Title, body, type (policy/SOP/decision/lesson/reference), tags, version, status, owner | Department / project / org |
| `KnowledgeChunk` + embedding | Chunked text + vector (optional; keyword search first) | Inherits item scope |
| `DecisionRecord` | Decision, rationale, alternatives, authority, date, links | Org / project |
| `Policy` | Rule text, applies-to, enforcement point | Org |
| `SOP` | Steps, owner, tools, checklist | Department |
| `LessonLearned` | Context, what happened, what to change | Project / department |
| `MemoryEntry` | Short-term working memory with TTL; long-term promoted entries | Agent / project |
| `KnowledgeAccessGrant` | Subject, item/scope, permission, expiry | Explicit |

### 8.2 Permission model

- Deny by default.
- Access is granted by role, department, project membership, or explicit grant.
- Confidential items (HR, legal, finance, security incidents) require explicit grants.
- Every read of confidential content is audit-logged.
- Agents can only retrieve knowledge within their scopes; prompt assembly includes only permitted items.

### 8.3 Search

- Start with SQLite FTS5 (no new infrastructure).
- Add embeddings only if retrieval quality justifies the cost; keep a clean interface so it can be swapped.
- Always cite sources and versions in agent context.

### 8.4 Memory lifecycle

- **Short-term:** task context, recent messages, current decisions; TTL and size caps.
- **Long-term:** promoted decisions, lessons, SOPs, reusable patterns; versioned and reviewed.
- **Forgetting:** archive stale memory; never hard-delete audit-relevant decisions.

---

## 9. Business intelligence & executive reporting

### 9.1 Metrics pipeline

- **Raw facts:** tasks, executions, durations, retries, approvals, questions, activity events, automation runs, costs (when available).
- **Rollups:** hourly/daily/weekly/monthly per project, department, agent, stage.
- **Executive views:** active projects, completion rate, cycle time, blocked age, approval latency, agent utilisation, cost, risk indicators.
- **Data quality:** each metric records its source and freshness; missing data is shown as “not configured”.

### 9.2 Finance model (only with real inputs)

- `CostEntry`: model/provider cost, compute, storage, external services; source (manual/import/API).
- `Budget`: per project/department/period.
- `RevenueEntry` and `Invoice` only if a real billing source exists.
- Do **not** invent revenue. If no source, CFO reports budget/usage only and states the limitation.

### 9.3 Reports

- Daily operations brief (tasks, blockers, approvals, incidents).
- Weekly department performance (throughput, quality, SLA, risks).
- Monthly executive report (strategy progress, finance, risks, capacity, recommendations).
- Reports are generated from stored facts, stored as `Report` rows, and downloadable as Markdown/HTML/PDF (PDF only if a real renderer is added).
- Delivery: in-app always; email/webhook only when configured.

### 9.4 Alerting

- Critical: security incident, emergency stop, repeated execution failure, approval backlog, budget breach (if budget configured), stale critical task.
- Warning: SLA at risk, agent overload, dependency bottleneck, knowledge gap.
- Alerts have owner, severity, status, and audit trail.

---

## 10. Self-improvement engine

### 10.1 Capabilities

- Agent scorecards: completion quality, retries, review outcomes, cycle time, cost.
- Workflow analysis: repeated manual steps, high-retry tasks, long approval waits, orphaned tasks.
- Automation recommendations: candidate tasks with estimated effort saved and risk.
- Knowledge-gap detection: repeated questions, missing SOPs, unresolved clarifications.
- New-agent recommendations: capacity bottlenecks with evidence.
- Controlled experiments: define hypothesis, scope, success metric, guardrails, duration, rollback.
- Change log: every system/policy/agent change with version, author, rationale, tests, rollback plan.

### 10.2 Guardrails

- Self-improvement **proposes**; it does not directly modify production code, policies, or agent permissions.
- Any change to orchestrator, policy engine, agent catalog, or approval rules requires:
  1. Impact analysis.
  2. Tests (unit + integration).
  3. Versioned change record.
  4. Rollback plan.
  5. Human CEO approval for critical changes.
- Experiments run in a sandbox project/workspace; production data is never used without explicit approval.
- Automatic rollback on guardrail breach.

---

## 11. Automation engine

### 11.1 Architecture

- **Scheduler:** durable schedule rows, cron-like expressions, timezone-aware, misfire handling.
- **Job runner:** idempotency key per run, retries with backoff, dead-letter queue, audit per attempt.
- **Outbox:** transactional outbox for side effects (email, webhook, document generation) to avoid duplicate sends.
- **Adapters:** each integration is an adapter with explicit capabilities, config validation, and a health check. If not configured, it is disabled and visible as disabled.

### 11.2 Candidate automations

- Daily/weekly/monthly report generation and delivery.
- Project stage-gate notifications.
- Approval and question reminders/escalations.
- Document generation from templates (SRS, status report, release notes).
- Knowledge ingestion from completed projects.
- CRM/email adapters only when credentials and consent exist.
- Data analysis jobs on uploaded datasets.
- Scheduled backup and audit-chain verification.

### 11.3 Safety

- No automation may approve critical items, spend money, deploy to production, or change permissions.
- Every automation has an owner, scope, rate limit, and kill switch.
- Dry-run mode is mandatory before enabling side-effecting automations.

---

## 12. Innovation lab

### 12.1 Pipeline

1. **Discover:** trends, competitor signals, internal pain points, customer requests.
2. **Frame:** opportunity statement, target user, hypothesis, success metrics.
3. **Research:** evidence gathering, feasibility, build-vs-buy.
4. **Prototype:** scoped prototype in an isolated workspace.
5. **Evaluate:** technical feasibility, business model, risk, cost.
6. **Propose:** executive proposal with recommendation and decision request.
7. **Decide:** AI CEO/human CEO; approved ideas become projects.

### 12.2 Guardrails

- Lab projects are isolated; no access to production data unless explicitly granted.
- Prototypes are time-boxed and budget-capped.
- Every proposal includes assumptions, evidence, and what would falsify it.
- No claims of market validation without real data.

---

## 13. Human-AI executive control centre (UI)

### 13.1 New pages

| Page | Purpose |
|---|---|
| Executive Command | Company-wide health, objectives, critical alerts, AI CEO summary |
| CEO Chat | Direct conversation with AI CEO; assign objectives; request briefings |
| Departments | Department scorecards, heads, agents, workload, KPIs |
| Projects | Existing project views + business project types, deadlines, forecasts |
| Workflow | Live cross-department flow and bottlenecks |
| Knowledge | Search, browse, permissions, decision history, SOPs, lessons |
| BI & Finance | Metrics, cost/usage, budgets; explicit “not configured” states |
| Automation | Schedules, runs, adapters, health, kill switches |
| Innovation Lab | Opportunities, prototypes, proposals, decisions |
| Security & Audit | Risks, incidents, audit trail, compliance, emergency stop |
| Self-Improvement | Scorecards, recommendations, experiments, change log |
| Agent Management | Permissions, pause/kill, model/cost caps, performance |

### 13.2 UX rules

- Every number shows its source and freshness.
- Every autonomous action links to its audit record.
- Critical actions require explicit confirmation and show blast radius.
- Empty/disabled integrations are labelled, not hidden.
- Responsive, keyboard accessible, WCAG 2.1 AA target, light/dark.

---

## 14. Architecture Decision Records (ADRs)

### ADR-001 — Keep the modular monolith
**Decision:** Extend the existing FastAPI app with bounded modules; do not split into microservices now.  
**Rationale:** Current scale, single-team operation, SQLite, and in-process orchestrator make microservices premature.  
**Consequences:** Must enforce module boundaries in code; revisit when multi-tenant/concurrency demands it.

### ADR-002 — Preserve the SDLC orchestrator
**Decision:** Keep the existing stage machine, task engine, approvals, questions, watchdog, and retries; add strategies and coordination around them.  
**Rationale:** It is tested and working; rewriting risks regression.  
**Consequences:** New project types must implement the strategy interface rather than fork the engine.

### ADR-003 — Human CEO remains final authority
**Decision:** Encode an explicit authority matrix; machine approval only for routine categories.  
**Rationale:** Safety, accountability, and the user’s explicit requirement.  
**Consequences:** Critical actions always surface to the human; auto-approval must be policy-driven and tested.

### ADR-004 — Deny-by-default permissions
**Decision:** New knowledge, API, agent, and automation permissions are deny-by-default with explicit grants.  
**Rationale:** Prevent unauthorised access and privilege creep.  
**Consequences:** More configuration up front; clearer security posture.

### ADR-005 — Durable outbox for side effects
**Decision:** Use a transactional outbox + idempotency keys for automation and notifications.  
**Rationale:** Retries must not duplicate emails, webhooks, or document sends.  
**Consequences:** Slightly more schema and runner complexity.

### ADR-006 — SQLite now, PostgreSQL when needed
**Decision:** Keep SQLite for local single-user operation; design schema and queries to be portable; add a migration path.  
**Rationale:** Avoid destabilising the working system; defer infrastructure cost.  
**Consequences:** Concurrency limits remain; document them and monitor.

### ADR-007 — No fake data
**Decision:** Unconfigured integrations and missing metrics render as “not configured”, never as invented values.  
**Rationale:** Trust and the user’s explicit instruction.  
**Consequences:** Some dashboards will look sparse until real sources exist; that is correct.

### ADR-008 — Additive, migration-based schema changes
**Decision:** Introduce Alembic (or equivalent) migrations; stop relying solely on `create_all`.  
**Rationale:** Protect existing data and enable safe upgrades/rollbacks.  
**Consequences:** Every schema change needs a migration and test.

### ADR-009 — Knowledge search starts with FTS5
**Decision:** Use SQLite FTS5 for retrieval; keep an interface for embeddings later.  
**Rationale:** Zero new infrastructure, good enough for initial corpus.  
**Consequences:** Semantic search is deferred; citation and permissions are prioritised.

### ADR-010 — Audit hash chain
**Decision:** Add a tamper-evident hash chain to audit logs.  
**Rationale:** Enterprise governance requires integrity evidence.  
**Consequences:** Slight write overhead; daily verification job.

---

## 15. Phased implementation plan

Each phase is independently valuable, testable, and reversible. Do not start a phase until the previous phase gate passes.

### Phase 0 — Safety, identity, and baseline (1–2 weeks)

**Goal:** Make the platform safe to extend.

**Deliverables**
- Human authentication (single CEO account) + server-side sessions.
- RBAC roles and deny-by-default policy checks on all mutating endpoints.
- Agent identity tokens (hashed) and actor attribution on writes.
- Audit hash chain + verification job.
- Alembic migrations baseline; no destructive schema changes.
- Encrypted secrets table (integration credentials), key from env/OS keyring.
- Backup job + documented and tested restore.
- Emergency stop state and read-only mode.
- Test suite additions for auth, RBAC, audit integrity, backup/restore.

**Acceptance criteria**
- Unauthenticated mutating requests are rejected.
- A non-CEO role cannot approve critical items.
- Audit tampering is detected by the verification job.
- A backup can be restored into a scratch DB and passes integrity checks.
- Emergency stop halts dispatch and automation without data loss.

**Risks / rollback**
- Risk: locking out the CEO. Mitigation: local recovery CLI + documented reset.
- Rollback: feature flags for auth enforcement; keep a pre-phase DB backup.

**Dependencies:** none.

---

### Phase 1 — Executive council and department expansion (2–3 weeks)

**Goal:** Add business leadership and departments without touching the SDLC core.

**Deliverables**
- New executive agents: Chief of Staff, COO, CTO, CFO, CHRO, CMO, CSO, CISO, CPO (and reframe AI CEO).
- Authority matrix encoded as policy data; executive KPIs and escalation paths.
- New departments and heads: R&D, Finance, HR, Marketing, Sales, Customer Support, Data Analytics, Legal & Compliance, Strategy, Innovation Lab.
- Agent catalog extensions: KPIs, decision rights, knowledge scopes, cost center, max parallel tasks.
- Organisation UI updated: executive council, department scorecards, authority view.
- Seed + generation + tests for new agents; existing 35 agents unchanged in behavior.

**Acceptance criteria**
- All new agents generate valid files and appear in the API/UI.
- Reporting lines and department managers resolve correctly.
- Existing calculator/SDLC project still runs unchanged.
- Authority matrix blocks critical auto-approvals in tests.

**Risks / rollback**
- Risk: agent sprawl and token cost. Mitigation: add departments in two waves; measure usage.
- Rollback: disable new agents via catalog flag; keep existing agents untouched.

**Dependencies:** Phase 0.

---

### Phase 2 — Coordination engine (3–4 weeks)

**Goal:** Make agents collaborate, delegate, review, and escalate conflicts.

**Deliverables**
- Agent mailbox, delegation, review requests, handoffs, conflict records, decision records.
- Notification service (in-app; email/webhook only when configured).
- Task ownership/deadline enforcement; SLA timers.
- Review gates: configurable review-required task types.
- Conflict escalation ladder with authority checks.
- UI: mailbox, delegation board, review threads, decision log, conflict centre.
- Tests: delegation authority, review blocking, conflict escalation, notification dedupe.

**Acceptance criteria**
- An agent can delegate a task and the delegate sees it with full context.
- A review-required task cannot complete without a verdict.
- A simulated conflict escalates to the correct authority and is recorded.
- No duplicate notifications for the same event.

**Risks / rollback**
- Risk: coordination overhead slows delivery. Mitigation: default to minimal coordination; reviews only where configured.
- Rollback: disable coordination features per project via flag.

**Dependencies:** Phase 0; Phase 1 for department heads.

---

### Phase 3 — Knowledge, memory, and BI (3–4 weeks)

**Goal:** Give the organisation a brain and real executive reporting.

**Deliverables**
- Knowledge base: items, versions, scopes, grants, FTS5 search, citations.
- Decision records, SOPs, policies, lessons learned.
- Short-term/long-term memory with TTL and promotion.
- Permissioned retrieval injected into agent task packets (only permitted items).
- Metrics facts + hourly/daily rollups; executive dashboard.
- Finance model for costs/budgets (real inputs only); “not configured” states.
- Daily/weekly/monthly report generation stored as reports.
- UI: knowledge, BI, finance, reports.
- Tests: permission isolation, search relevance, metric correctness, report generation.

**Acceptance criteria**
- An unauthorised agent cannot retrieve confidential items (tested).
- Agent prompts include only permitted knowledge with citations.
- Metrics reconcile with raw task/execution facts.
- Reports are generated from stored facts and show data freshness.
- No fabricated financial values appear anywhere.

**Risks / rollback**
- Risk: retrieval noise or token bloat. Mitigation: strict top-k, scope filters, summarisation.
- Risk: misleading metrics. Mitigation: source/freshness on every metric + reconciliation tests.
- Rollback: disable knowledge injection; keep knowledge read-only.

**Dependencies:** Phase 0; Phase 2 for decision records.

---

### Phase 4 — Automation and innovation lab (3–4 weeks)

**Goal:** Automate recurring operations and run a controlled innovation pipeline.

**Deliverables**
- Durable scheduler, job runner, outbox, retries, dead-letter queue, kill switches.
- Built-in automations: report delivery, reminders/escalations, document generation, knowledge ingestion, backup/audit verification.
- Integration adapters with config validation and health checks (email, webhook; CRM only if real credentials/consent).
- Dry-run mode and rate limits.
- Innovation Lab: opportunity pipeline, research tasks, isolated prototype workspace, evaluation scorecard, executive proposal.
- UI: automation control panel, innovation lab.
- Tests: idempotency, retry/dead-letter, dry-run, adapter disabled state, lab isolation.

**Acceptance criteria**
- The same job run twice does not duplicate side effects.
- A failed job retries with backoff and lands in dead-letter after the limit.
- Unconfigured adapters are visibly disabled and cannot send.
- A lab prototype cannot read production data without an explicit grant.
- An innovation proposal reaches the executive decision flow.

**Risks / rollback**
- Risk: runaway automation. Mitigation: rate limits, kill switch, dry-run, approval for side effects.
- Risk: integration secrets leak. Mitigation: encrypted secrets + audit.
- Rollback: disable scheduler globally; automations remain stored but inactive.

**Dependencies:** Phase 0; Phase 3 for reports/knowledge.

---

### Phase 5 — Self-improvement and change control (2–3 weeks)

**Goal:** Let the organisation analyse itself and improve safely.

**Deliverables**
- Agent scorecards and department performance analytics.
- Workflow inefficiency detection and automation recommendations.
- Knowledge-gap and new-agent recommendations with evidence.
- Experiment framework: hypothesis, scope, metrics, guardrails, duration, rollback.
- Change log with versioning, tests, approval, rollback.
- Sandbox execution for experiments; production isolation.
- UI: self-improvement centre, experiment detail, change log.
- Tests: experiment isolation, guardrail breach rollback, change approval enforcement.

**Acceptance criteria**
- Recommendations cite evidence and affected workflows.
- An experiment cannot touch production without approval.
- A guardrail breach triggers automatic rollback and an audit record.
- No production change occurs without a change record.

**Risks / rollback**
- Risk: unsafe self-modification. Mitigation: propose-only by default; sandbox; human approval.
- Rollback: disable experiment runner; revert via change log.

**Dependencies:** Phase 0; Phase 3 (metrics); Phase 4 (automation/sandbox).

---

### Phase 6 — Executive UX, hardening, and launch (2–3 weeks)

**Goal:** Deliver a coherent enterprise control centre and prove it.

**Deliverables**
- Executive Command, CEO Chat, Workflow visualisation, Security & Audit centre, Agent Management.
- Cross-page navigation, consistent data provenance, accessibility pass.
- Playwright E2E for critical journeys; load test for API/SSE; DR restore drill.
- Documentation: admin guide, runbook, security model, authority matrix, API docs.
- Final audit report with verified vs not-configured items.

**Acceptance criteria**
- Critical journeys pass E2E: login → create project → run → approve → deliver.
- Emergency stop and restore drills pass.
- No critical/high security findings in the audit.
- Every dashboard value has a visible source/freshness or “not configured”.
- CEO can pause/kill agents and review audit history.

**Risks / rollback**
- Risk: scope creep. Mitigation: freeze scope at phase start; defer non-critical items.
- Rollback: release is a versioned deploy with DB backup; keep previous build.

**Dependencies:** Phases 0–5.

---

## 16. Prioritisation by business impact

| Priority | Capability | Why first | Phase |
|---|---|---|---|
| P0 | Auth, RBAC, audit integrity, backup/restore, emergency stop | Every later autonomy increases blast radius | 0 |
| P0 | Authority matrix enforcement | Prevents unsafe auto-approval | 0–1 |
| P1 | Executive council + department expansion | Delivers the requested enterprise shape | 1 |
| P1 | Coordination engine | Enables real multi-agent work | 2 |
| P1 | Knowledge + permissioned memory | Prevents repeated analysis and context loss | 3 |
| P1 | BI with real provenance | Gives the CEO trustworthy visibility | 3 |
| P2 | Automation engine | Removes repetitive operations | 4 |
| P2 | Innovation lab | Creates growth pipeline | 4 |
| P2 | Self-improvement | Improves efficiency over time | 5 |
| P3 | Advanced UX polish | Adoption and control | 6 |

---

## 17. Success metrics (enterprise KPIs)

Track only what can be measured from real data:

- **Delivery:** project cycle time, stage cycle time, on-time completion rate, blocked-task age.
- **Quality:** first-pass review rate, defect escape rate, retry rate, test coverage trend.
- **Coordination:** approval latency, question answer latency, delegation completion rate, conflict resolution time.
- **Workforce:** agent utilisation, workload balance, capacity risk, agent scorecard trend.
- **Knowledge:** knowledge reuse rate, unanswered-question recurrence, SOP coverage.
- **Automation:** jobs succeeded/failed, manual steps removed, time saved (estimated with stated method).
- **Governance:** audit completeness, critical approval turnaround, open critical risks, backup restore success.
- **Finance (only with real data):** cost per project, budget variance, burn rate, margin.

---

## 18. Testing & quality strategy

| Layer | Tests |
|---|---|
| Unit | Policy engine, authority matrix, knowledge permissions, metrics calculations, report generation, idempotency |
| Integration | API auth/RBAC, coordination flows, scheduler/outbox, retrieval scoping, backup/restore |
| Orchestrator | Stage transitions, auto-approval boundaries, transient retries, watchdog recovery, review gates |
| E2E | Login → project → execution → approval → delivery; emergency stop; knowledge search; automation dry-run |
| Security | Auth bypass attempts, privilege escalation, secret leakage, injection, audit tamper detection |
| Performance | Concurrent task dispatch, SSE throughput, large knowledge corpus, report generation |
| DR | Restore drill, audit-chain verification, rollback of a failed change |

**Quality gates:** lint/type checks, unit + integration green, no critical security findings, migration tested both ways, rollback documented.

---

## 19. Risks and mitigations (program-level)

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Scope explosion | High | High | Phase gates; ship increments; defer P2/P3 |
| Token/cost growth from more agents | High | Medium | Model tiers, per-agent caps, usage metrics, disable unused agents |
| Unsafe autonomy | Medium | Critical | Authority matrix, sandbox, approvals, kill switch, audit |
| Data loss during migration | Medium | High | Backups, Alembic, restore drills, staged rollout |
| Hallucinated success reports | High | High | Independent verification gates, evidence requirements, review tasks |
| Knowledge leakage | Medium | High | Deny-by-default scopes, confidential grants, read audit |
| Integration failure/duplication | Medium | Medium | Outbox, idempotency, retries, dead-letter, dry-run |
| SQLite contention | Medium | Medium | WAL, busy timeout, queueing; plan PostgreSQL migration |
| UI complexity | Medium | Medium | Progressive disclosure, role-based navigation, provenance labels |
| Regulatory/compliance gaps | Low–Medium | High | Legal/compliance agents, policy records, human approval for sensitive data |

---

## 20. Non-goals and guardrails

- **No fake integrations.** If email/CRM/billing is not configured, it is disabled.
- **No unsupervised production deployment.** Always human approval.
- **No autonomous financial transactions.**
- **No self-granted permissions.**
- **No silent requirement changes.**
- **No rewriting the working SDLC core.**
- **No microservices migration during this program.**
- **No storing secrets in the repo or logs.**

---

## 21. Immediate next step (proposed)

Approve **Phase 0** and I will implement it in this order:

1. Add auth + CEO session + RBAC policy checks with tests.
2. Add agent identity tokens and actor attribution.
3. Add audit hash chain + verification.
4. Add Alembic baseline + non-destructive migration.
5. Add encrypted secrets + backup/restore + emergency stop.
6. Update docs and run the full test suite + frontend build.

Phase 0 is deliberately unglamorous: it makes every later autonomous feature safe to ship.

---

## Appendix A — Existing 9 departments (verified)

Executive & Operations · Product Management · Architecture · Engineering · Quality Assurance · Security · DevOps · Documentation · Release & Delivery.

## Appendix B — Existing 35 agents (verified)

Executive: `chief-ai-officer`, `approval-manager`, `agent-monitor`.  
Product: `product-manager`, `business-analyst`, `feature-forge`.  
Architecture: `solution-architect`, `api-architect`, `database-architect`, `ui-ux-architect`.  
Engineering: `engineering-manager`, `frontend-developer`, `backend-developer`, `database-developer`, `integration-engineer`.  
QA: `qa-manager`, `functional-tester`, `api-tester`, `ui-automation-tester`, `performance-tester`, `regression-tester`.  
Security: `security-manager`, `app-security-auditor`, `code-security-reviewer`, `dependency-security-auditor`.  
DevOps: `devops-manager`, `docker-engineer`, `ci-cd-engineer`, `deployment-engineer`, `infrastructure-engineer`, `monitoring-engineer`.  
Documentation: `documentation-manager`, `technical-writer`, `user-documentation-writer`, `api-documenter`.  
Release: `release-manager`.

*(Counts and names taken from `backend/app/org/catalog.py`; verify exact keys before adding new agents to avoid collisions.)*

## Appendix C — Proposed new data tables (additive)

`users`, `sessions`, `roles`, `role_grants`, `agent_credentials`, `policies`, `authority_rules`, `system_state`, `mailbox_messages`, `delegations`, `review_requests`, `review_comments`, `handoffs`, `conflict_records`, `decision_records`, `knowledge_items`, `knowledge_versions`, `knowledge_chunks`, `knowledge_grants`, `memory_entries`, `metric_facts`, `metric_rollups`, `cost_entries`, `budgets`, `reports`, `alerts`, `schedules`, `automation_jobs`, `automation_runs`, `outbox_events`, `integration_configs`, `experiments`, `experiment_runs`, `change_records`, `innovation_opportunities`, `innovation_proposals`, `backup_runs`, `audit_chain_checks`.

All new tables are additive; existing tables remain compatible.

## Appendix D — Proposed API surface (additive)

- `/api/auth/*` — login, logout, session, password rotation.
- `/api/governance/*` — authority matrix, policies, emergency stop, audit verification.
- `/api/coordination/*` — mailbox, delegations, reviews, handoffs, conflicts, decisions.
- `/api/knowledge/*` — items, search, versions, grants, SOPs, lessons.
- `/api/bi/*` — metrics, rollups, finance, reports, alerts.
- `/api/automation/*` — schedules, runs, adapters, dry-run, kill switch.
- `/api/innovation/*` — opportunities, prototypes, evaluations, proposals.
- `/api/improvement/*` — scorecards, recommendations, experiments, change log.
- `/api/executive/*` — CEO chat, briefings, objectives.

Existing endpoints remain unchanged; new endpoints are versioned under the same `/api` prefix with RBAC.

---

**End of blueprint.**
