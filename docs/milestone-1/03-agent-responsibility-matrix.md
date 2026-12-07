# Milestone 1 — Agent Responsibility Matrix

Each row maps to one OpenCode agent file (`.opencode/agents/<id>.md`) and one `agents` row in the
orchestrator database. Agent IDs are stable and used as the OpenCode `agent` field when sessions are created.

Legend — **Write scope**: folders the agent may edit. **Model tier**: `manager` (strongest free model),
`architect`, `worker` (fast free model).

## Level 2

| ID | Name | Dept | Reports to | Write scope | Model tier | Primary responsibilities |
| --- | --- | --- | --- | --- | --- | --- |
| `chief-ai-officer` | Chief AI Officer | Executive | CEO (human) | `reports/**`, `shared/**` | manager | Turn CEO requirements into a development strategy; assign work to managers; track dependencies; surface blockers/escalations; consolidate status to CEO |

## A. Product Management

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `product-manager` | Product Manager | chief-ai-officer | `product-management/**` | manager | Analyze requirements, functional/non-functional split, user stories, acceptance criteria, backlog, missing-info questions |
| `business-analyst` | Business Analyst | product-manager | `product-management/**` | worker | Workflows, edge cases, functional specs, business rules, assumptions/dependencies |

## B. Architecture

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `solution-architect` | Solution Architect | chief-ai-officer | `architecture/**` | manager | System architecture, technology selection, modules, service communication, scalability, technical design |
| `ui-ux-architect` | UI/UX Architect | solution-architect | `design/**` | architect | Navigation, user journeys, screen specs, UI components |
| `database-architect` | Database Architect | solution-architect | `architecture/**`, `database/**` | architect | Schemas, relationships, migration strategy, data integrity |
| `api-architect` | API Architect | solution-architect | `architecture/**`, `backend/**` | architect | API standards, endpoints, contracts, authn/authz requirements |

## C. Engineering

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `engineering-manager` | Engineering Manager | chief-ai-officer | `reports/**`, `shared/**` | manager | Distribute dev tasks, monitor implementation, enforce coding standards, coordinate FE/BE |
| `frontend-developer` | Frontend Developer | engineering-manager | `frontend/**` | worker | Screens/components, API integration, responsive layouts, client validation |
| `backend-developer` | Backend Developer | engineering-manager | `backend/**` | worker | Business logic, APIs, authentication, authorization, integrations |
| `database-developer` | Database Developer | engineering-manager | `database/**` | worker | Schemas, migrations, query optimization, data integrity |
| `integration-engineer` | Integration Engineer | engineering-manager | `backend/**`, `integrations/**` | worker | External services, third-party integration, service communication verification |

## D. Quality Assurance

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `qa-manager` | QA Manager | chief-ai-officer | `testing/**`, `reports/**` | manager | Test strategy, test plans, assignment, defect tracking, acceptance-criteria verification, quality reports |
| `functional-tester` | Functional Tester | qa-manager | `testing/**` | worker | Workflow execution, bug identification, reproducible defect records |
| `api-tester` | API Tester | qa-manager | `testing/**` | worker | Endpoint contract/status/auth/response verification |
| `ui-automation-tester` | UI Automation Tester | qa-manager | `testing/**` | worker | User-journey automation scripts and results |
| `performance-tester` | Performance Tester | qa-manager | `testing/**` | worker | Load/response evaluation where applicable |
| `regression-tester` | Regression Tester | qa-manager | `testing/**` | worker | Existing-behaviour verification after changes |

## E. Security

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `security-manager` | Security Manager | chief-ai-officer | `security/**`, `reports/**` | manager | Consolidate findings, severity ranking, escalate criticals before release |
| `app-security-auditor` | Application Security Auditor | security-manager | `security/**` | architect | Authn/authz review, sensitive-data exposure, API security |
| `dependency-security-auditor` | Dependency Security Auditor | security-manager | `security/**` | worker | Dependency/vulnerability review |
| `code-security-reviewer` | Code Security Reviewer | security-manager | `security/**` | worker | Insecure coding patterns, secret leakage, injection risks |

## F. DevOps

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `devops-manager` | DevOps Manager | chief-ai-officer | `devops/**`, `reports/**` | manager | Infrastructure requirements, deployment readiness, environment variables, validation |
| `infrastructure-engineer` | Infrastructure Engineer | devops-manager | `devops/**` | worker | Development environment, resources, provisioning docs |
| `ci-cd-engineer` | CI/CD Engineer | devops-manager | `devops/**` | worker | Pipeline configuration |
| `docker-engineer` | Docker Engineer | devops-manager | `devops/**`, project root `Dockerfile`/`docker-compose*` | worker | Docker configuration, health checks |
| `deployment-engineer` | Deployment Engineer | devops-manager | `devops/**` | worker | Deployment/rollback procedures, deployment validation runs |
| `monitoring-engineer` | Monitoring Engineer | devops-manager | `devops/**` | worker | Logging, monitoring, health endpoints |

## G. Documentation

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `documentation-manager` | Documentation Manager | chief-ai-officer | `documentation/**`, `reports/**` | manager | Documentation plan, completeness review, release notes ownership |
| `technical-writer` | Technical Writer | documentation-manager | `documentation/**` | worker | README, installation, configuration, development, troubleshooting guides |
| `api-documenter` | API Documenter | documentation-manager | `documentation/**`, `backend/docs/**` | worker | API documentation |
| `user-documentation-writer` | User Documentation Writer | documentation-manager | `documentation/**` | worker | User manual, release notes |

## H. Release & Delivery

| ID | Name | Reports to | Write scope | Model tier | Responsibilities |
| --- | --- | --- | --- | --- | --- |
| `release-manager` | Release Manager | chief-ai-officer | `releases/**`, `reports/**` | manager | Verify mandatory deliverables, collect QA/security/docs reports, prepare release notes and final delivery report, enforce release gates |

## Per-agent record (persisted in DB and rendered in the dashboard)

`agent_id, name, department, designation, role_description, responsibilities[], assigned_tools[],
permission_rules[], reporting_manager, status, current_task_id, completed_task_count, deliverables[],
model_tier, steps_limit`

## Required knowledge each system prompt carries

1. What work I am responsible for. 
2. What I must **not** do (other departments' work). 
3. Who assigns my work.
4. Who receives my deliverables. 
5. Dependencies that must complete first. 
6. Definition of done for my task.
7. Where my files live and which folders are off-limits. 8. Report format on completion
(task description, files changed, implementation summary, tests executed, test results, known limitations).
