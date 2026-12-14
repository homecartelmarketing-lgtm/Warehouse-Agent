@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo   Warehouse Agent - Chrome :9225 + Hermes Chat
echo ============================================================
echo.

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

set "PATH=%LOCALAPPDATA%\hermes\bin;%PATH%"
where hermes >nul 2>&1
if errorlevel 1 (
    echo [ERROR] hermes CLI not found in %LOCALAPPDATA%\hermes\bin.
    pause
    exit /b 1
)

echo [1/3] Launching dedicated Alibaba Chrome (:9225)...
call "%~dp0run_agent.bat" launch
powershell -NoProfile -Command "Start-Sleep -Seconds 3"

echo [2/3] Checking Alibaba login ^& pipeline status...
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
if errorlevel 1 (
    echo.
    echo [NOTE] Sign in to Alibaba inside the Chrome :9225 window that opened,
    echo        then tell Hermes to clear cooldown or run your task.
)
echo.
"%PY_EXE%" "%~dp0alibaba_agent.py" status

echo.
echo [3/3] Starting Hermes interactive chat (profile: warehouse-agent)...
echo       Type your instructions in Taglish/English. Type /exit to quit.
echo ============================================================
echo.
hermes -p warehouse-agent -s warehouse-sourcing %*
set "HERMES_RC=%errorlevel%"
if not "%HERMES_RC%"=="0" (
    echo.
    echo [ERROR] Hermes exited with code %HERMES_RC%.
    pause
)
exit /b %HERMES_RC%
