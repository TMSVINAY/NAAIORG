# Organisation-wide Docker Deployment Standard

**Policy (CTO):** no project is complete without a verified Docker Compose
deployment and a project access guide (`login.txt`).

## Required project artefacts

| Artefact | Location |
|---|---|
| Docker Compose entry point | `docker-compose.yml` (optional dev/prod overrides) |
| Dockerfile(s) | one per service (`backend/Dockerfile`, `frontend/Dockerfile`, ...) |
| Environment template | `.env.example` (safe placeholders, all variables documented) |
| Project access guide | `login.txt` (no real credentials) |
| Readme | `README.md` |
| Deployment assets | `deployment/` (nginx, scripts, configs, healthchecks, documentation) |
| Documentation | `docs/` (architecture, installation, troubleshooting) |

`.env` must be gitignored. Real credentials never enter Git or images.

## Compose requirements
- Service-name networking (`db`, `backend`, `frontend`), never `localhost`.
- Named persistent volumes for data.
- Health checks and readiness-based `depends_on`.
- Restart policies and container logging.
- Database migration/initialisation step.
- No hardcoded production credentials; use a secret manager in production.

## Security
Pinned base images, non-root containers, no privileged containers, no Docker
socket mounts, minimal exposed ports, image scanning, resource limits, TLS in
production, backup/restore and rollback documented.

## Completion gate
The orchestrator's release stage blocks completion until the deployment
checklist passes (compose, Dockerfiles, `.env.example`, `login.txt`, docs,
gitignored `.env`, recorded verification). QA validates deployment acceptance;
Security validates secret handling and container security; DevOps owns the
implementation.

## Workspace
Project → **Deployment & Docker** shows the Compose services, URLs, files,
checklist, container health and real start/stop/restart/rebuild/logs actions.
