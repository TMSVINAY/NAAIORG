
@echo off

echo Checking port 8000...

:: Find and stop process using port 8000
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000" ^| findstr "LISTENING"') do (
    echo Stopping process PID %%a on port 8000...
    taskkill /F /PID %%a >nul 2>&1
)

echo.
echo Checking port 5173...

:: Find and stop process using port 5173
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":5173" ^| findstr "LISTENING"') do (
    echo Stopping process PID %%a on port 5173...
    taskkill /F /PID %%a >nul 2>&1
)

:: Wait for ports to be released
timeout /t 2 /nobreak >nul

echo.
echo Starting Backend...

start "Backend" cmd /k "cd /d %~dp0backend && .venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --timeout-graceful-shutdown 5"

echo.
echo Starting Frontend...

start "Frontend" cmd /k "cd /d %~dp0frontend && npm run dev -- --host 127.0.0.1 --port 5173 --strictPort"

echo.
echo Backend and Frontend started!
echo.
echo Backend:  http://127.0.0.1:8000
echo Frontend: http://127.0.0.1:5173

pause
