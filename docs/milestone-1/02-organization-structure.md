# Milestone 1 — Proposed Organization Structure

## Reporting hierarchy

```
CEO / Product Owner  (human, Level 1)
        │
Chief AI Officer / Organization Orchestrator  (Level 2)
        │
        ├── Product Management Department ──── Product Manager ──── Business Analyst
        ├── Architecture Department ────────── Solution Architect ─ UI/UX Architect
        │                                                       ├─ Database Architect
        │                                                       └─ API Architect
        ├── Engineering Department ─────────── Engineering Manager ─ Frontend Developer
        │                                                       ├─ Backend Developer
        │                                                       ├─ Database Developer
        │                                                       └─ Integration Engineer
        ├── Quality Assurance Department ───── QA Manager ──────── Functional Tester
        │                                                       ├─ API Tester
        │                                                       ├─ UI Automation Tester
        │                                                       ├─ Performance Tester
        │                                                       └─ Regression Tester
        ├── Security Department ────────────── Security Manager ── App Security Auditor
        │                                                       ├─ Dependency Security Auditor
        │                                                       └─ Code Security Reviewer
        ├── DevOps Department ───────────────── DevOps Manager ──── Infrastructure Engineer
        │                                                       ├─ CI/CD Engineer
        │                                                       ├─ Docker Engineer
        │                                                       ├─ Deployment Engineer
        │                                                       └─ Monitoring Engineer
        ├── Documentation Department ───────── Documentation Manager ─ Technical Writer
        │                                                       ├─ API Documenter
        │                                                       └─ User Documentation Writer
        └── Release & Delivery Department ───── Release Manager
```

8 departments, 33 OpenCode agents (1 Chief AI Officer + 8 managers + 24 specialists) plus the human CEO.

## Department charter summary

| Dept | Manager | Specialists | Owns deliverables |
| --- | --- | --- | --- |
| Product Management | Product Manager | Business Analyst | PRD, FRD, user stories, acceptance criteria, backlog |
| Architecture | Solution Architect | UI/UX, Database, API Architects | System architecture, DB design, API specs, UI/UX specs, technical plan |
| Engineering | Engineering Manager | Frontend, Backend, Database devs, Integration Engineer | Working software in the approved workspace |
| Quality Assurance | QA Manager | Functional, API, UI automation, Performance, Regression testers | Test strategy, test cases, defect records, quality report |
| Security | Security Manager | AppSec, Dependency, Code reviewers | Security report, risk register, exception records |
| DevOps | DevOps Manager | Infra, CI/CD, Docker, Deployment, Monitoring engineers | Docker, env config, pipelines, deploy/rollback docs, health checks |
| Documentation | Documentation Manager | Technical Writer, API Documenter, User Documentation Writer | README, install/config/dev/API/user/deploy/troubleshooting docs |
| Release & Delivery | Release Manager | — (verification role) | Release notes, final delivery report, release gate decisions |

## Role separation rules (enforced, not advisory)

1. Every agent has exactly one **department** and one **reporting manager**.
2. An agent may only receive tasks from its reporting manager (the Chief AI Officer may assign
   directly to a manager, never skip a level for routine work).
3. Agents produce deliverables only inside their department's workspace folders
   (`frontend/`, `backend/`, `testing/`, …). Cross-department file writes are denied by OpenCode
   `edit` permission rules — see `07-security-and-permissions.md`.
4. Cross-department coordination happens through **tasks with dependencies** and **recorded messages**,
   not by one agent editing another department's output.
5. QA verifies independently: a developer's claim is never recorded as a passed test.
6. The Release Manager cannot close a project while mandatory deliverables or open critical defects exist —
   this is a hard gate in backend code, not a prompt instruction.
7. Production deployment requires an explicit CEO approval record.

## Communication flow

- **Command:** CEO → Chief AI Officer → Department Manager → Specialist.
- **Report:** Specialist → Department Manager → Chief AI Officer → CEO.
- **Cross-team (dependency-driven):** recorded as a `communication` row linking task → from-agent → to-agent,
  surfaced in the dashboard activity feed and the agent detail panel.

## Status vocabulary (used identically by DB, backend, and UI)

- **Agent:** `idle` | `working` | `blocked` | `error` | `offline`
- **Task:** `backlog` | `assigned` | `in_progress` | `under_review` | `testing` | `blocked` |
  `completed` | `failed` | `cancelled`
- **Project:** `draft` | `awaiting_requirements` | `analysis` | `awaiting_analysis_approval` |
  `architecture` | `awaiting_architecture_approval` | `development` | `qa` | `security` |
  `deployment_prep` | `documentation` | `release_review` | `completed` | `paused` | `failed`
- **Approval:** `pending` | `approved` | `rejected` | `escalated`
