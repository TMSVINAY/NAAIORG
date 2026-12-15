# Setup NAAIORG for development on Windows 11.
#
# Run from the repository root:
#   powershell -ExecutionPolicy Bypass -File scripts\setup-windows.ps1
#
# The script is idempotent. It does not overwrite .env, secrets, databases,
# workspaces, or an existing backend\.venv.

[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$SkipOpenCodeCheck
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

function Fail([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    exit 1
}

if ($env:OS -ne "Windows_NT") {
    Fail "This script supports Windows only."
}

if (-not (Test-Path (Join-Path $RepoRoot "backend\requirements.txt"))) {
    Fail "Run this script from the NAAIORG repository."
}

Write-Host "NAAIORG Windows setup"
Write-Host "Repository: $RepoRoot"

# --- Python 3.12+ ----------------------------------------------------------
$PythonExe = $null
if ($Python) {
    if (Test-Path $Python) {
        $PythonExe = (Resolve-Path $Python).Path
    } elseif (Get-Command $Python -ErrorAction SilentlyContinue) {
        $PythonExe = (Get-Command $Python).Source
    } else {
        Fail "Python interpreter not found: $Python"
    }
} else {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        $candidate = (& py -3 -c "import sys; print(sys.executable)" 2>$null | Select-Object -First 1)
        if ($LASTEXITCODE -eq 0 -and $candidate) {
            $candidate = $candidate.Trim()
            & $candidate -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                $PythonExe = $candidate
            }
        }
    }
    if (-not $PythonExe -and (Get-Command python -ErrorAction SilentlyContinue)) {
        $candidate = (Get-Command python).Source
        & $candidate -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $PythonExe = $candidate
        }
    }
}

if (-not $PythonExe) {
    Fail "Python 3.12 or newer was not found. Install Python 3.12+ with the 'py' launcher, or pass -Python <path>."
}
$PythonVersion = (& $PythonExe --version 2>&1 | Out-String).Trim()
Write-Host "Python: $PythonVersion ($PythonExe)"

# --- Backend virtual environment -------------------------------------------
$BackendDir = Join-Path $RepoRoot "backend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"

if (Test-Path $VenvPython) {
    & $VenvPython -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Fail "Existing backend\.venv uses Python older than 3.12. Remove it manually and rerun this script."
    }
    Write-Host "Python virtual environment exists: $((& $VenvPython --version 2>&1 | Out-String).Trim())"
} elseif (Test-Path $VenvDir) {
    Fail "backend\.venv exists but has no Scripts\python.exe. Remove it manually and rerun this script."
} else {
    Write-Host "Creating Python virtual environment..."
    & $PythonExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        Fail "Could not create backend\.venv."
    }
}

# --- Backend dependencies --------------------------------------------------
Write-Host "Installing backend dependencies..."
& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $BackendDir "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Fail "Backend dependency installation failed."
}

# --- Node.js / npm ---------------------------------------------------------
$NodeCommand = Get-Command node -ErrorAction SilentlyContinue
$NpmCommand = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $NpmCommand) {
    $NpmCommand = Get-Command npm -ErrorAction SilentlyContinue
}
if (-not $NodeCommand -or -not $NpmCommand) {
    Fail "Node.js and npm are required. Install Node.js 22 LTS or newer and rerun this script."
}

$NodeVersionText = (& node --version | Out-String).Trim()
$NodeParts = $NodeVersionText.TrimStart("v").Split(".") | ForEach-Object { [int]($_ -replace "[^0-9].*$", "") }
$NodeOk = ($NodeParts[0] -gt 22) -or
    ($NodeParts[0] -eq 22 -and $NodeParts[1] -ge 12) -or
    ($NodeParts[0] -eq 20 -and $NodeParts[1] -ge 19)
if (-not $NodeOk) {
    Fail "Node.js $NodeVersionText does not meet the Vite 7 requirement. Install Node.js 22 LTS or newer."
}
$NpmVersionText = (& $NpmCommand.Source --version | Out-String).Trim()
Write-Host "Node.js: $NodeVersionText"
Write-Host "npm: $NpmVersionText"

# --- Frontend dependencies -------------------------------------------------
Write-Host "Installing frontend dependencies..."
$FrontendDir = Join-Path $RepoRoot "frontend"
Push-Location $FrontendDir
try {
    if (Test-Path "node_modules") {
        # npm ci deletes node_modules first. On Windows that fails when a running
        # Vite dev server holds native files, so update in place when installed.
        & $NpmCommand.Source install --no-audit --no-fund
    } elseif (Test-Path "package-lock.json") {
        & $NpmCommand.Source ci
    } else {
        & $NpmCommand.Source install --no-audit --no-fund
    }
    if ($LASTEXITCODE -ne 0) {
        Fail "Frontend dependency installation failed."
    }
} finally {
    Pop-Location
}

# --- Runtime directories ---------------------------------------------------
foreach ($relative in @("data", "data\checkpoints", "data\backups", "workspace")) {
    $path = Join-Path $RepoRoot $relative
    if (-not (Test-Path $path)) {
        New-Item -ItemType Directory -Path $path | Out-Null
        Write-Host "Created $relative"
    }
}

# --- Environment file ------------------------------------------------------
$envPath = Join-Path $RepoRoot ".env"
if (-not (Test-Path $envPath)) {
    Copy-Item (Join-Path $RepoRoot ".env.example") $envPath
    Write-Host "Created .env from .env.example. Review it before starting."
} else {
    Write-Host ".env already exists; left unchanged."
}

# --- OpenCode (optional) ---------------------------------------------------
if (-not $SkipOpenCodeCheck) {
    $OpenCodeCommand = Get-Command opencode -ErrorAction SilentlyContinue
    if ($OpenCodeCommand) {
        $OpenCodeVersion = (& opencode --version 2>$null | Out-String).Trim()
        Write-Host "OpenCode command found: $OpenCodeVersion"
    } else {
        Write-Host "OpenCode command not found. OpenCode is optional for setup."
    }
    $OpenCodeConfig = Join-Path $HOME ".config\opencode\service.json"
    if (Test-Path $OpenCodeConfig) {
        Write-Host "OpenCode service config found: $OpenCodeConfig"
    } else {
        Write-Host "OpenCode service config not found at $OpenCodeConfig (optional until agent tasks are used)."
    }
}

Write-Host ""
Write-Host "Setup complete."
Write-Host ""
Write-Host "Next steps:"
Write-Host "  1. Start the app:  powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1"
Write-Host "  2. Open:           http://127.0.0.1:5173"
Write-Host "  3. Run tests:      cd backend; .venv\Scripts\python.exe -m pytest"
Write-Host "  4. Build frontend: cd frontend; npm run build"
