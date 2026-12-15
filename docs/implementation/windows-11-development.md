# Windows 11 Development Setup

This guide sets up and runs NAAIORG directly on Windows 11 with PowerShell.
WSL2 and Ubuntu are not required for development.

Production runs separately on Ubuntu 24.04. The backend keeps portable,
cross-platform code so it runs on both systems. Production setup (Nginx,
systemd, backups, deployment and rollback) is not part of this guide.

## 1. Prerequisites

- Windows 11 with PowerShell.
- Python 3.12 or newer with the Python launcher (`py`).
- Node.js 22 LTS or newer (minimum 20.19) and npm.
- Git for Windows.
- OpenCode CLI (optional until agent tasks are used).

SQLite is included with Python. No separate SQLite installation is needed.

Check the versions:

```powershell
py -3 --version
node --version
npm --version
git --version
opencode --version
```

## 2. Setup

From the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
```

The script:

- Finds Python 3.12 or newer.
- Creates `backend\.venv` when it does not exist.
- Installs backend dependencies from `backend\requirements.txt`.
- Checks that Node.js meets the Vite 7 requirement.
- Installs frontend dependencies. On a fresh checkout it uses `npm ci` when
  `frontend\package-lock.json` exists. When `node_modules` already exists it
  uses `npm install` so a running Vite dev server does not lock native files.
- Creates `data`, `data\checkpoints`, `data\backups` and `workspace` when
  missing.
- Creates `.env` from `.env.example` when `.env` does not exist.
- Reports the OpenCode CLI and service configuration status.

The script does not overwrite `.env`, secrets, databases, workspaces, or an
existing `backend\.venv`.

Options:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -Python C:\Python312\python.exe
powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1 -SkipOpenCodeCheck
```

## 3. Start the application

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1
```

The script starts:

- FastAPI on `http://127.0.0.1:8000`
- Vite on `http://127.0.0.1:5173`

It waits for both services, checks `/health`, and prints the process IDs.

Open the application:

```text
http://127.0.0.1:5173
```

Options:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1 -BackendOnly
powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1 -FrontendOnly
powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1 -BackendPort 8010 -FrontendPort 5180
```

Stop the processes with the printed PIDs:

```powershell
taskkill /PID <pid> /T /F
```

The existing `install.bat` and `start.bat` files remain available. The
PowerShell scripts are the recommended path.

## 4. Manual commands

Backend:

```powershell
cd backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend:

```powershell
cd frontend
npm run dev
```

Health check:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

The backend reads configuration from process environment variables. Set them in
PowerShell before startup when needed:

```powershell
$env:ORCH_DB_PATH = "data/orchestrator.db"
$env:WORKSPACE_ROOT = "workspace"
$env:ORCH_COOKIE_SECURE = "0"
```

The `.env` file is a reference template. It is not loaded automatically.

## 5. Database and migrations

The database is created and upgraded automatically when the backend starts.
To run Alembic manually:

```powershell
cd backend
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
```

Check SQLite:

```powershell
.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('data/orchestrator.db'); print(c.execute('PRAGMA integrity_check').fetchone()[0]); c.close()"
```

## 6. Tests and build

Backend tests:

```powershell
cd backend
.venv\Scripts\python.exe -m pytest
```

Frontend type check and production build:

```powershell
cd frontend
npm run typecheck
npm run build
```

Frontend tests:

```powershell
cd frontend
npm test
```

## 7. OpenCode integration

The backend expects the OpenCode service at `http://127.0.0.1:28894`. The
default service configuration file is:

```text
%USERPROFILE%\.config\opencode\service.json
```

That file must contain a `password` field. Do not commit it.

Check the service:

```powershell
opencode service status
```

Start it when needed:

```powershell
opencode service start
```

If the service configuration is in another location, set `OC_SERVICE_CONFIG`
before starting the backend.

## 8. Filesystem notes

- Use Windows paths everywhere. No WSL paths or `/mnt/c` paths are needed.
- Windows does not enforce POSIX file modes. The backend still calls `chmod`
  where supported; this is harmless on Windows.
- Keep one Uvicorn worker. The orchestrator keeps scheduling state in memory.
- Do not put databases or workspaces on network shares.
