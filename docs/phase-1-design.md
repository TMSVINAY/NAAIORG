# Phase 1 — Executive Council and Department Expansion: Design Decisions

**Date:** 2026-12-03
**Status:** Design approved for implementation; follows the completed Phase 0 gate.
**Reference:** `docs/advanced-ai-enterprise-upgrade-blueprint.md` §5 and §15

## Scope boundary

Phase 1 extends organisation structure and policy. It does **not** add a new coordination engine (Phase 2), knowledge base (Phase 3), automation (Phase 4) or self-improvement engine (Phase 5).

The existing **35 delivery agents keep their prompts, tiers, models, responsibilities, write scopes and shell profiles unchanged**. All new catalog fields are additive with defaults. The existing `chief-ai-officer` is reframed as the **AI CEO** through an executive-role label only; no behavioural prompt changes.

## Executive council

Nine new executive agents are added to Executive & Operations:

| Key | Role | Reports to |
|---|---|---|
| `chief-of-staff` | Chief of Staff | `chief-ai-officer` (AI CEO) |
| `coo` | Chief Operating Officer | `chief-ai-officer` |
| `cto` | Chief Technology Officer | `chief-ai-officer` |
| `cfo` | Chief Financial Officer | Human CEO |
| `chro` | Chief Human Resources Officer | `chief-ai-officer` |
| `cmo` | Chief Marketing Officer | `chief-ai-officer` |
| `cso` | Chief Sales Officer | Human CEO |
| `ciso` | Chief Information Security Officer | Human CEO |
| `cpo` | Chief Product Officer | `chief-ai-officer` |

Five additional heads are created for departments whose heads are not one of the executives:

| Key | Department |
|---|---|
| `head-of-rd` | R&D |
| `head-of-customer-support` | Customer Support |
| `head-of-data-analytics` | Data Analytics |
| `general-counsel` | Legal & Compliance |
| `head-of-innovation` | Innovation Lab |

Total: **14 new agents, 54 overall**. Existing agents are not modified.

## Departments

Ten additive departments:

1. R&D — `head-of-rd`
2. Finance & Accounting — `cfo`
3. Human Resources — `chro`
4. Marketing & Advertising — `cmo`
5. Sales & Business Development — `cso`
6. Customer Support — `head-of-customer-support`
7. Data Analytics — `head-of-data-analytics`
8. Legal & Compliance — `general-counsel`
9. Strategy & Planning — `chief-of-staff`
10. Innovation Lab — `head-of-innovation`

Department heads are linked through the existing `manager_agent_id` field. The nine existing departments keep their current heads.

## Additive agent metadata

New optional fields on `AgentDef` and the `Agent` ORM model, all with safe defaults:

- `authority_level`
- `decision_rights` (JSON)
- `escalation_path` (JSON)
- `kpis` (JSON: name, target, measurement source)
- `knowledge_scopes` (JSON: read/write)
- `integration_scopes` (JSON)
- `cost_center`
- `max_parallel_tasks`
- `review_required_for` (JSON)
- `executive_role` (label only; used for the AI CEO reframe)

## Authority matrix

A new `AuthorityRule` table stores machine-readable policy:

- `scope`: approval kind, operational action or financial action
- `subject`: the specific kind/action
- `decision_level`: `auto`, `ai_executive`, or `human_ceo`
- `allowed_roles`, `requires_reason`, `max_amount`, `protected`, `enabled`
- audited changes via the existing audit chain

Protected defaults (never auto-approved, never downgradeable through the API to `auto`):

- `security_exception` → `human_ceo`
- `production_deploy` → `human_ceo`
- `scope_change` → `human_ceo`
- `approved_requirement_change` → `human_ceo`
- `financial_commitment` → `human_ceo`
- `destructive_operation` → `human_ceo`

Routine approvals (`milestone`, `question`, `analysis`, `architecture`, `documentation`) default to `auto` with an audit record.

The orchestrator's routine-approval handler consults this policy instead of its current hardcoded kind set. The no-op question auto-close remains a separate, non-approval cleanup path.

## Honesty rule for KPIs

Financial, sales and marketing KPIs have no external data source in this deployment. Catalogue metadata records their measurement source as `not configured`; the UI must display **“Data source not configured”** rather than any number. No fabricated business metrics will be introduced.

## API

Additive endpoints only:

- `GET /api/governance/authority` — CEO/auditor, list rules
- `PATCH /api/governance/authority/{id}` — CEO only, guarded mutation
- `GET /api/org/executives` — CEO/auditor, executive council with KPIs and escalation
- `GET /api/org/departments` — extended with head, cost centre and KPI metadata

Existing endpoint contracts remain compatible.

## UI

Organisation page gains:

1. Executive council cards (role, owns, KPIs, escalation, data-source status).
2. Department scorecards (head, agent count, cost centre, KPI status).
3. Authority matrix view (scope, subject, decision level, protected state).

No mock dashboards or fabricated numbers.

## Tests

- All 14 new agents generate valid files and appear in the API.
- All 10 new departments resolve their head agents.
- The original 35 agents retain their key, tier, model, prompt and write scope.
- Protected authority rules block auto-approval in orchestrator tests.
- Existing Phase 0 auth/RBAC/audit/backup tests continue to pass.
- Frontend build and browser smoke continue to pass.

## Rollback

New agents and departments are catalog-driven and can be disabled with a catalog flag without touching existing agents. New database tables/columns are additive and covered by an Alembic revision.
