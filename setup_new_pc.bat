@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo   Warehouse Agent - One-Click New PC Setup
echo ============================================================
echo.

REM 1. Check Python
where py >nul 2>&1
if %errorlevel%==0 (
    set "PY_BOOTSTRAP=py -3.12"
    py -3.12 --version >nul 2>&1 || set "PY_BOOTSTRAP=python"
) else (
    set "PY_BOOTSTRAP=python"
)

%PY_BOOTSTRAP% --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12+ not found on PATH. Install Python 3.12 first and re-run.
    pause
    exit /b 1
)

REM 2. Create local .venv & install dependencies
if not exist ".venv\Scripts\python.exe" (
    echo [1/6] Creating Python virtual environment in .venv ...
    %PY_BOOTSTRAP% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create .venv.
        pause
        exit /b 1
    )
) else (
    echo [1/6] .venv already exists.
)

echo [2/6] Installing Python dependencies from requirements.txt ...
".venv\Scripts\python.exe" -m pip install -q --upgrade pip
".venv\Scripts\pip.exe" install -q -r requirements.txt
if errorlevel 1 (
    echo [ERROR] pip install failed.
    pause
    exit /b 1
)

REM 3. Ensure .env exists (Qwen API key)
if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo.
        echo [3/6] Created .env from .env.example.
        echo       Paste your Qwen API key ^(ALIBABA_TOKEN_PLAN_API_KEY / DASHSCOPE_API_KEY^) in Notepad, save, and close it.
        notepad ".env"
    )
) else (
    echo [3/6] .env already exists.
)

REM 4. Run unit test sanity check
echo [4/6] Running pytest sanity check ...
".venv\Scripts\pytest.exe" -q
if errorlevel 1 (
    echo [WARN] Some tests failed - inspect output above before going live.
)

REM 5. Register Hermes warehouse-agent profile, skill, and crons
echo [5/6] Setting up Hermes warehouse-agent profile and cron jobs ...
powershell -ExecutionPolicy Bypass -File "%~dp0setup_warehouse_crons.ps1"
if errorlevel 1 (
    echo [WARN] Hermes cron setup did not complete. Make sure Hermes Agent is installed, then re-run setup_warehouse_crons.ps1.
)

REM 6. Optional: Clone & install google-research/harness2 inside WSL Ubuntu
where wsl >nul 2>&1
if %errorlevel%==0 (
    if not exist "harness2\pyproject.toml" (
        echo [6/6] WSL detected - cloning google-research/harness2 for daily offline optimization ...
        git clone https://github.com/google-research/harness2.git harness2
    )
    if exist "harness2\pyproject.toml" (
        echo [6/6] Setting up harness2 Linux .venv in WSL Ubuntu ^(requires uv + Python 3.12 in WSL^)...
        wsl -d Ubuntu --cd "%~dp0harness2" -- bash -lc "export PATH=\"$HOME/.local/bin:$PATH\"; if command -v uv >/dev/null 2>&1; then uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python --link-mode=copy -e '.[render]'; else echo '[WARN] uv not found in WSL Ubuntu. Install uv in WSL to enable Harness2.'; fi"
    )
) else (
    echo [6/6] WSL not found - skipping Harness2 WSL setup ^(core Alibaba automation still works^).
)

echo.
echo ============================================================
echo   Setup Complete! Launching dedicated Alibaba Chrome (:9225)
echo   ACTION NEEDED: Log in to your Alibaba account once in that window.
echo ============================================================
call "%~dp0run_agent.bat" launch
".venv\Scripts\python.exe" "%~dp0warehouse_jobs.py" watchdog
echo.
echo Tip: After PC reboots, double-click start_warehouse_agent.bat.
pause
