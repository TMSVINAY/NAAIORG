# Post-deployment review & feedback ticketing

Permanent module for reviewing completed projects and processing user feedback
without reopening the original delivery workflow.

## Lifecycle

```text
Organisation -> Project -> Project overview -> Post-deployment review
  -> Raise ticket -> Existing tickets -> Ticket history -> Deploy / verify
```

A project keeps `status = completed` forever. Maintenance is tracked separately
through three independent indicators:

| Indicator | Values |
| --- | --- |
| Deployment status | `unknown`, `deployed`, `not_deployed`, `staged`, `failed`, `rolled_back` |
| Post-deployment review | `pending`, `in_progress`, `reviewed` |
| Maintenance status | `clear`, `issues_open`, `changes_in_progress` |

## Ticket vocabulary

- Categories: `bug`, `ui_ux`, `new_feature`, `feature_change`, `performance`,
  `security`, `deployment`, `documentation`, `other`.
- Priorities: `low`, `medium`, `high`, `critical`.
- Environments: `development`, `staging`, `production`.
- Statuses: `open`, `analysing`, `assigned`, `in_progress`, `under_testing`,
  `ready_for_review`, `resolved`, `closed`, `reopened`, `rejected`.
- Rejection always requires a documented justification.
- `resolved` requires `ready_for_review` **and** recorded passing verification.

## Incremental AI workflow

Raising a ticket creates only the affected workflow, as normal `Task` rows with
`phase = post_deployment` and keys prefixed by the ticket key:

```text
POST-101-analysis -> POST-101-dev -> POST-101-test -> POST-101-review -> POST-101-verify
```

Major changes (new feature at high/critical priority, or explicitly flagged) add
`POST-101-architecture` and broader regression coverage. Reopening adds `-r1`,
`-r2`, … iterations instead of overwriting history. The orchestrator dispatches
these tasks for completed projects while the ticket is active; the project stage
driver is unchanged.

## Git isolation

- One branch per ticket, e.g. `bugfix/POST-101-checkout-total-ignores-discount`
  or `feature/POST-102-csv-export`.
- Base branch and base commit are recorded on the ticket.
- Commits must reference the ticket key (enforced in the task instructions).
- Deployments never overwrite the original delivery record.
- Rollback creates a `rollback/<ticket>-<timestamp>` branch at the recorded base
  commit and appends a `rolled_back` deployment record.
- Deployment history lives in `ticket_deployments`.

## Learning loop

Each ticket can record a root cause: `missed_requirement`,
`implementation_defect`, `design_problem`, `testing_gap`, or `unknown`.

Recorded causes are written to `<workspace>/post-deployment/learning/<ticket>.md`,
linked as project documentation, and regression-test tasks are created for
implementation defects and testing gaps. Global agent instructions are never
changed automatically from a single unverified complaint; only recurring
patterns (3+ occurrences) are surfaced for organisation review.

## Data model

- `organisations` — explicit scope; existing projects are back-filled to the
  seeded `AI Software Development Organisation` on startup.
- `post_deployment_reviews` — one review per project.
- `tickets`, `ticket_events`, `ticket_deployments` — ticket state, append-only
  history and per-ticket deployment records.
- `projects.organisation_id` — additive nullable link.

Schema creation uses `Base.metadata.create_all` plus
`_ensure_post_deployment_columns()`. Alembic revision `c6e8f0a2b4d7` merges the
two previous heads.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/organisations` | Organisation scope and counts |
| GET | `/api/post-deployment/overview` | Dashboard rows, counts, deployments, latest changes |
| GET | `/api/projects/{id}/post-deployment` | Review, deployment, tickets, history |
| POST | `/api/projects/{id}/review` | Update review status/notes |
| GET/POST | `/api/projects/{id}/tickets` | List / raise tickets |
| GET | `/api/tickets` | Filter by organisation, project, status, category, priority, environment, dates |
| GET | `/api/tickets/meta` | Categories, priorities, environments |
| GET | `/api/tickets/{key}` | Full ticket detail, workflow tasks, history, deployments |
| POST | `/api/tickets/{key}/status` | Transition status |
| POST | `/api/tickets/{key}/verify` | Record test results (gates resolution) |
| POST | `/api/tickets/{key}/resolve` | Resolve a verified ticket |
| POST | `/api/tickets/{key}/close` | Close a resolved ticket |
| POST | `/api/tickets/{key}/reopen` | Reopen with a reason and start a new iteration |
| POST | `/api/tickets/{key}/reject` | Reject with a documented reason |
| POST | `/api/tickets/{key}/workflow` | Start / restart the incremental workflow |
| POST | `/api/tickets/{key}/root-cause` | Record learning |
| POST | `/api/tickets/{key}/deploy` | Deploy through the existing Docker Compose package |
| POST | `/api/tickets/{key}/deployments` | Record a deployment/rollback manually |
| POST | `/api/tickets/{key}/rollback` | Create a rollback record |
| POST/GET | `/api/tickets/{key}/attachments[/{stored}]` | Upload/download screenshots and logs |

## UI

- **Post-deployment centre** (`/post-deployment`): organisation filter, review
  and maintenance indicators, deployment URL/version/date, ticket counts,
  latest modifications, deployment history, and a dedicated ticket management
  view with status/category/priority/date filters.
- **Project detail**: `Post-deployment` tab plus a `Review project` action on
  completed projects. Includes deployment record, mark-reviewed controls,
  raise-ticket form, ticket table, deployment history and change history.

## Tests

`backend/tests/test_post_deployment.py` covers review updates, the full ticket
lifecycle (verification gate, resolve, close, reopen, reject), branch isolation,
deployment history/rollback, filters, learning/regression tasks, attachments,
and an end-to-end acceptance flow that proves the project remains `completed`.
