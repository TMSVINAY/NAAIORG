# NAAIORG

AI software delivery orchestrator. A FastAPI backend runs the organisation,
tasks, decisions and agent sessions. A React/Vite frontend provides the
operations console.

## Requirements

- Python 3.12 or newer
- Node.js 22 or newer
- Git
- OpenCode service (needed for agent execution)

## Setup (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
```

The setup script creates the backend virtual environment, installs dependencies
and copies `.env.example` to `.env` if `.env` does not exist. Review `.env`
before starting. Never commit real secrets.

## Run

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1
```

Or run `start.bat`. The app runs at `http://127.0.0.1:5173` and the API runs
at `http://127.0.0.1:8000`.

On first start, the CEO account is created from `ORCH_CEO_EMAIL` and
`ORCH_CEO_PASSWORD`. If no password is set, a random password is written once
to `data/bootstrap-ceo-password.txt`.

## Checks

Backend:

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
```

Migration check:

```powershell
python scripts/verify_migrations.py
```

Frontend:

```powershell
cd frontend
npm test
npm run typecheck
npm run build
```

## Structure

- `backend/app` - FastAPI app, orchestrator, agents, governance and tickets
- `backend/alembic` - database migrations
- `backend/tests` - backend test suite
- `frontend/src` - console pages, components and API client
- `frontend/tests` - frontend unit tests
- `scripts` - Windows setup and start scripts
- `docs` - architecture and implementation documents

Runtime data (`data/`, `workspace/`), `.env` and secrets are ignored by Git.
