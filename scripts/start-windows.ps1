# Start the NAAIORG backend and frontend on Windows 11.
#
# Run from the repository root:
#   powershell -ExecutionPolicy Bypass -File scripts\start-windows.ps1
#
# Optional flags:
#   -BackendPort 8000    Port for FastAPI (default: 8000)
#   -FrontendPort 5173   Port for Vite (default: 5173)
#   -BackendOnly         Start the backend only.
#   -FrontendOnly        Start the frontend only.
#   -TimeoutSeconds 60   Readiness timeout in seconds.

[CmdletBinding()]
param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [switch]$BackendOnly,
    [switch]$FrontendOnly,
    [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$VenvPython = Join-Path $BackendDir ".venv\Scripts\python.exe"

function Fail([string]$Message) {
    throw [System.Exception]::new($Message)
}

function Test-PortOpen([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(300) -and $client.Connected) {
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Wait-ForHttp([string]$Url, [int]$Seconds, $Process) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process -and $Process.HasExited) {
            return $false
        }
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -ge 200) {
                return $true
            }
        } catch {
        }
        Start-Sleep -Milliseconds 500
    }
    return $false
}

function Stop-ProcessTree([int]$ProcessId) {
    & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
}

$backend = $null
$frontend = $null

try {
    if ($env:OS -ne "Windows_NT") {
        Fail "This script supports Windows only."
    }
    if ($BackendOnly -and $FrontendOnly) {
        Fail "Use -BackendOnly or -FrontendOnly, not both."
    }

    if (-not $FrontendOnly) {
        if (-not (Test-Path $VenvPython)) {
            Fail "backend\.venv\Scripts\python.exe not found. Run scripts\setup-windows.ps1 first."
        }
        if (Test-PortOpen $BackendPort) {
            Fail "Port $BackendPort is already in use. Stop that process or pass -BackendPort <port>."
        }
        Write-Host "Starting backend on http://127.0.0.1:$BackendPort ..."
        $backend = Start-Process -FilePath $VenvPython `
            -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort", "--timeout-graceful-shutdown", "5") `
            -WorkingDirectory $BackendDir -PassThru
        if (-not (Wait-ForHttp "http://127.0.0.1:$BackendPort/health" $TimeoutSeconds $backend)) {
            Fail "Backend did not become healthy on port $BackendPort within $TimeoutSeconds seconds."
        }
        Write-Host "Backend is healthy."
    }

    if (-not $BackendOnly) {
        if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
            Fail "frontend\node_modules is missing. Run scripts\setup-windows.ps1 first."
        }
        $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
        if (-not $npm) {
            $npm = Get-Command npm -ErrorAction SilentlyContinue
        }
        if (-not $npm) {
            Fail "npm was not found. Install Node.js and npm first."
        }
        if (Test-PortOpen $FrontendPort) {
            Fail "Port $FrontendPort is already in use. Stop that process or pass -FrontendPort <port>."
        }
        Write-Host "Starting frontend on http://127.0.0.1:$FrontendPort ..."
        $frontend = Start-Process -FilePath $npm.Source `
            -ArgumentList @("run", "dev", "--", "--host", "127.0.0.1", "--port", "$FrontendPort", "--strictPort") `
            -WorkingDirectory $FrontendDir -PassThru
        if (-not (Wait-ForHttp "http://127.0.0.1:$FrontendPort/" $TimeoutSeconds $null)) {
            Fail "Frontend did not respond on port $FrontendPort within $TimeoutSeconds seconds."
        }
        Write-Host "Frontend is ready."
    }

    if (($backend -and $backend.HasExited) -or ($frontend -and $frontend.HasExited)) {
        Fail "A started process exited. Check the output above."
    }

    Write-Host ""
    Write-Host "NAAIORG started."
    if ($backend) {
        Write-Host "  Backend:  http://127.0.0.1:$BackendPort/health (PID $($backend.Id))"
    }
    if ($frontend) {
        Write-Host "  Frontend: http://127.0.0.1:$FrontendPort (PID $($frontend.Id))"
    }
    Write-Host "  Stop:     taskkill /PID <pid> /T /F"
} catch {
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    if ($frontend -and -not $frontend.HasExited) { Stop-ProcessTree $frontend.Id }
    if ($backend -and -not $backend.HasExited) { Stop-ProcessTree $backend.Id }
    exit 1
}
