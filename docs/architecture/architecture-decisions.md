# TMS Architecture Decisions (CEO Binding)

| Field | Value |
|---|---|
| Project | Next-Generation Enterprise Ticket Management System (TMS) |
| Status | **BINDING — Source of Truth** |
| Date | 2026-12-03 |
| Authorized by | CEO (binding decisions provided in conversation) |
| Applies to | All agents, all phases, all artifacts (ANL/architecture/design/DB/API/implementation) |

## Authorization

> All architecture clarification questions OQ-001 through OQ-010 are answered. Use the following decisions as the project's source of truth.  
> **AUTHORIZATION:** Proceed with Phase 1 architecture lock, technical design and implementation planning. Do not block Phase 1 on already answered questions.  
> Before Phase 5, implement the confirmed SLA rules without requesting the same clarification again.  
> Do not silently change these decisions.

## Decision log

| ID | Status | Decision summary | Affected areas | Re-ask? |
|---|---|---|---|---|
| OQ-001 | **ANSWERED** | Shared PostgreSQL DB, shared schema, `tenant_id`; Tenant = SaaS customer/account; Organization = sub-unit within tenant; tenant can have multiple organizations; orgs can have departments/teams/agents/requesters; enforce isolation at API/DB/background jobs/file storage; PostgreSQL RLS where appropriate; Super Admin global, Org Admin authorized orgs only; extensible for future schema-per-tenant or DB-per-tenant. | Data model, authz, queries, migrations, jobs, storage, reporting | **No** |
| OQ-002 | **ANSWERED** | MVP Auth.js credentials. Email/password; Argon2id or bcrypt hashing; secure sessions; password reset + email verification; RBAC + account lockout; login rate limiting + audit logs; optional TOTP MFA. Keep OIDC/OAuth2/Entra/Google/Okta/SAML 2.0 extensible. Enterprise SSO/SAML not mandatory for MVP. | Auth, security, UX, tests | **No** |
| OQ-003 | **ANSWERED (compliance-ready scope)** | No formal certification required for MVP. Follow GDPR-aligned privacy/security practices; encryption in transit/at rest; audit logs, PII masking, configurable retention; secure file storage/access control; data export/deletion; backup/DR. Design for future SOC2/ISO 27001 readiness. HIPAA/PCI not MVP unless scope changes. Do not claim certification without audit. | Security, legal, ops, data lifecycle | **No** |
| OQ-004 | **ANSWERED** | Canonical statuses: NEW, OPEN, IN_PROGRESS, PENDING, ON_HOLD, RESOLVED, CLOSED, CANCELLED. SLA runs NEW/OPEN/IN_PROGRESS; PENDING pauses by default; ON_HOLD pauses based on configured pause reason; RESOLVED/CLOSED/CANCELLED stop active SLA timers; reopening follows configurable SLA resume policy. First Response SLA starts at ticket creation, stops at first qualifying public agent response; internal notes do not count. Business hours/weekends/holidays/org time zones/configurable calendars; default Mon–Fri 09:00–18:00; default deployment TZ Asia/Kolkata. Priority-based SLA policies, escalations, warnings, breach notifications. All SLA calculations respect business calendars. | Ticket lifecycle, SLA engine, notifications, reporting | **No** |
| OQ-005 | **ANSWERED** | Inbound + outbound email. New inbound emails create tickets; org/department mailbox mapping; requester identity mapping; threading via Message-ID/In-Reply-To/References; attachments, spam filtering, duplicate detection. Send confirmations/assignments/status updates/public replies. SMTP outbound; provider webhooks/mailbox integration inbound. Configurable providers: SES, M365, Gmail, compatible. Processing logs and retry mechanisms. | Integrations, jobs, data model, security | **No** |
| OQ-006 | **ANSWERED** | AI optional/configurable per tenant. **No third-party LLM processing of ticket content or PII by default.** Explicit tenant admin approval before external AI processing. PII redaction/sensitive-field exclusion. Tenant isolation for AI operations. Configurable prompt/response logging and retention. Self-hosted LLM possible. AI consequential actions require human approval. AI must never bypass RBAC/authorization. | AI, security, privacy, ops, UX | **No** |
| OQ-007 | **ANSWERED (provisional targets)** | 100 tenants; 10,000 registered users; 1,000 concurrent active users; 2,000 support agents; 50,000 tickets/day; 25 MB/file attachment; standard API p95 < 500 ms; ticket listing/search p95 < 2 s; dashboard initial data p95 < 3 s; availability 99.9%; RPO 15 min; RTO 4 h. Provisional, not contractual; validate by load/stress/recovery testing. | Architecture, infra, perf tests, SLOs | **No** |
| OQ-008 | **ANSWERED (previous CEO no-op)** | Soft-delete/archive only for tickets in MVP; no hard delete; audit retained. Any hard-delete/retention regime is scope change requiring CEO approval. | Data model, compliance, API | **No** |
| OQ-009 | **ANSWERED** | Tenant-level sequential numbering. Default `TMS-10001`. Orgs in same tenant share sequence. Configurable prefix and starting number. Future configurable patterns incl. `TMS-{YEAR}-{NUMBER}`. Backend-generated. Atomic DB sequence generation. Unique constraint on `(tenant_id, ticket_number)`. Immutable. Deleted/archived numbers never reused. Preserve original ticket numbers during migration. | Ticket identity, DB, API, migration | **No** |
| OQ-010 | **ANSWERED** | English MVP. Translation-ready architecture. UI translations in resource files. User-level and org-level language preferences. UTC timestamp storage, timezone-aware display. Locale-aware date/number/currency formatting. Prepare for Hindi and other Indian languages. Keep RTL extensible for future. No mandatory RTL in MVP. | UI, i18n, data formatting | **No** |

## Gap/ambiguity resolutions

| Gap | Resolution | Source |
|---|---|---|
| G-003 Multi-tenant model | Resolved by OQ-001: shared PostgreSQL DB, shared schema, `tenant_id`; RLS where appropriate; extensible to schema-per-tenant/DB-per-tenant. | OQ-001 |
| G-009 SLA pause/resume conditions | Resolved by OQ-004: NEW/OPEN/IN_PROGRESS run; PENDING pauses by default; ON_HOLD pauses by configured pause reason; RESOLVED/CLOSED/CANCELLED stop; reopening follows configurable resume policy; business calendars/timezones apply. | OQ-004 |
| G-016 Tenant vs Organization model | Resolved by OQ-001: Tenant is SaaS customer/account; Organization is sub-unit within tenant; tenant has many orgs; org has departments/teams/agents/requesters. | OQ-001 |
| G-001 Ticket numbering | Resolved by OQ-009. | OQ-009 |
| G-002 Delete/archive | Resolved by OQ-008 baseline. | OQ-008 |
| G-004 Auth mode | Resolved by OQ-002. | OQ-002 |
| G-005 Compliance | Resolved by OQ-003 (compliance-ready, no certification claim). | OQ-003 |
| G-006 AI provider/data handling | Resolved by OQ-006. | OQ-006 |
| G-007 Email-to-ticket | Resolved by OQ-005. | OQ-005 |
| G-011 Multi-language | Resolved by OQ-010. | OQ-010 |
| G-012 Performance targets | Resolved provisionally by OQ-007 (validate by testing). | OQ-007 |

## Non-blocking/open design items (not CEO-blocked)

These remain normal architecture/design work, not re-opened CEO questions:

| Item | Status | Default/owner |
|---|---|---|
| G-008 Consequential AI actions enumeration | Baseline acceptable; confirm in design | Architecture/Security/Product; includes auto-assign, priority/status change, routing/escalation, external communications, any state-changing AI action |
| G-010 Notification preference granularity | Design decision | P1/P6 UX design |
| G-013 Approved webhook policy | Design decision before P4 webhook action enabled | Security/Architecture: allowlist, signed secrets, retry, audit |
| G-014 Asset selector / CMDB depth | Baseline | Basic CMDB + asset selector backed by asset records |
| G-015 Reporting export/scheduling details | Design decision | P6 |
| G-017 Mobile scope | Baseline | Responsive web only; no native app |

## Change control

Any deviation from these decisions requires explicit CEO approval and an ADR update. Agents must not silently change these decisions. If a genuinely new business or technical conflict is discovered, report it separately with business impact and recommended default.