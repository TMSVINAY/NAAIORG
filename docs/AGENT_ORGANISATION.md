# Agent organisation (Phase 2)

15 active agents in 8 departments. Every agent has one owner, one write scope and one shell profile. Old keys are retired, kept in the database for history, and mapped to a current agent.

## Active agents

| Agent key | Department | Reports to | Write scope | Shell |
| --- | --- | --- | --- | --- |
| `cto` | Executive | — | `reports/**`, `shared/**` | readonly |
| `decision-manager` | Executive | cto | `reports/**`, `shared/**` | readonly |
| `chief-ai-officer` | Executive | cto | `reports/**`, `shared/**` | readonly |
| `product-manager` | Product | chief-ai-officer | `product-management/**`, `shared/**` | none |
| `solution-architect` | Architecture | chief-ai-officer | `architecture/**`, `database/schema.md`, `shared/**` | readonly |
| `ui-ux-designer` | Architecture | solution-architect | `design/**` | none |
| `engineering-manager` | Engineering | chief-ai-officer | `reports/**`, `shared/**` | readonly |
| `frontend-developer` | Engineering | engineering-manager | `frontend/**` | dev |
| `backend-developer` | Engineering | engineering-manager | `backend/**` | dev |
| `database-engineer` | Engineering | engineering-manager | `database/**`, `backend/migrations/**` | dev |
| `qa-engineer` | QA | chief-ai-officer | `testing/**`, `reports/**` | test |
| `security-engineer` | Security | chief-ai-officer | `security/**`, `reports/**` | readonly |
| `devops-engineer` | DevOps | chief-ai-officer | `devops/**`, `deployment/**`, `reports/**`, `docker-compose*`, `Dockerfile*`, `.env.example` | ops |
| `technical-writer` | Delivery | release-manager | `documentation/**` | readonly |
| `release-manager` | Delivery | chief-ai-officer | `releases/**`, `reports/**` | readonly |

## Merged responsibilities

| Retired key | Now owned by |
| --- | --- |
| `approval-manager`, `cfo`, `general-counsel` | `decision-manager` |
| `agent-monitor`, `chro`, `cmo`, `cso`, `coo`, `chief-of-staff` | `chief-ai-officer` |
| `business-analyst`, `cpo`, `head-of-customer-support` | `product-manager` |
| `api-architect`, `database-architect`, `head-of-rd`, `head-of-data-analytics`, `head-of-innovation` | `solution-architect` |
| `ui-ux-architect` | `ui-ux-designer` |
| `integration-engineer` | `backend-developer` |
| `database-developer` | `database-engineer` |
| `qa-manager`, `functional-tester`, `api-tester`, `ui-automation-tester`, `performance-tester`, `regression-tester` | `qa-engineer` |
| `security-manager`, `app-security-auditor`, `dependency-security-auditor`, `code-security-reviewer`, `ciso` | `security-engineer` |
| `devops-manager`, `infrastructure-engineer`, `ci-cd-engineer`, `docker-engineer`, `deployment-engineer`, `monitoring-engineer` | `devops-engineer` |
| `documentation-manager`, `api-documenter`, `user-documentation-writer` | `technical-writer` |

## Rules

- A retired agent never receives a new task. The dispatcher skips retired rows and work steals to an active agent of the same discipline.
- The policy module refuses every action for a retired key. Aliases are for history and display only.
- The Decision Manager resolves routine technical questions. It cannot decide security, permission, destructive-operation, scope or phase-boundary subjects. A phase boundary needs the user.
- There is no human approval centre in the delivery workflow. Approval routes stay only for compatibility with older data.

## Model and step routing

| Task type | Model tier | Default steps |
| --- | --- | --- |
| requirement, development, frontend, backend, database, documentation, testing, integration | worker | 30 |
| architecture, security, devops | architect | 45 |
| release, management | manager | 50 |

An explicit non-tier model set in Settings wins over task routing. Complexity adjusts the step budget by −10 to +20, clamped to 12–80.
