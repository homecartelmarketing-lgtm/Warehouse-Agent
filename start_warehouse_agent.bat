@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo   Warehouse Agent - Startup & Health Check
echo ============================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

REM 1. Ensure dedicated Alibaba Chrome (:9225) is running
call "%~dp0run_agent.bat" launch

REM 2. Run watchdog snapshot
".venv\Scripts\python.exe" "%~dp0warehouse_jobs.py" watchdog

REM 3. Show shortlist status
call "%~dp0run_agent.bat" status

REM 4. Check Hermes gateway & cron schedule
set "PATH=%LOCALAPPDATA%\hermes\bin;%PATH%"
where hermes >nul 2>&1
if %errorlevel%==0 (
    echo.
    echo --- Hermes warehouse-agent Status ---
    hermes -p warehouse-agent status
) else (
    echo [WARN] hermes CLI not found on PATH.
)

echo.
echo To watch live background activity:
echo   powershell -Command "Get-Content '.\data\warehouse_live.log' -Wait"
echo To open the interactive control panel:
echo   run_automation.bat
echo To pause all live sends:
echo   echo stop ^> data\PAUSE_AUTOMATION
echo.
pause
