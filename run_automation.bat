@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

set "PATH=%LOCALAPPDATA%\hermes\bin;%PATH%"

if not "%~1"=="" goto :dispatch_arg

:menu
cls
echo ============================================================
echo   Warehouse Agent - Automation Control Panel
echo ============================================================
echo.
"%PY_EXE%" "%~dp0alibaba_agent.py" status
echo.
if exist "%~dp0data\PAUSE_AUTOMATION" (
    echo [STATUS] Kill Switch: PAUSED ^(data\PAUSE_AUTOMATION exists^)
) else (
    echo [STATUS] Kill Switch: ACTIVE ^(live sends allowed when logged in^)
)
"%PY_EXE%" -c "import warehouse_state; st = warehouse_state.load_state(); cd, why = warehouse_state.is_cooldown_active(st); print('[STATUS] Cooldown: ' + why + ' (choose [8] after signing in)' if cd else '[STATUS] Cooldown: none')"
echo.
echo   1. Launch Chrome :9225 ^& Check Status / Alibaba Login
echo   2. Run Autopilot LIVE Now ^(search top-up + send up to 2 RFQs, 5/day^)
echo   3. Run Autopilot DRY-RUN ^(fill 1 RFQ + drawing, NO send^)
echo   4. Check ^& Reply to Alibaba Inbox Now ^(LIVE^)
echo   5. Check Alibaba Inbox Only ^(Dry-Run, NO send^)
echo   6. Watch Live Background Cron Log ^(Ctrl+C to stop^)
echo   7. Pause / Resume Live Sends ^(toggle PAUSE_AUTOMATION^)
echo   8. Clear Login / CAPTCHA Cooldown ^(after solving in Chrome^)
echo   9. Open Interactive Hermes Agent ^(hermes -p warehouse-agent^)
echo   D. Open Local Operations Dashboard ^(http://127.0.0.1:8787^)
echo   0. Exit
echo.
set /p "CHOICE=Choose an option [0-9, D]: "

if "%CHOICE%"=="1" (call :do_start & pause & goto :menu)
if "%CHOICE%"=="2" (call :do_drive & pause & goto :menu)
if "%CHOICE%"=="3" (call :do_dry & pause & goto :menu)
if "%CHOICE%"=="4" (call :do_inbox & pause & goto :menu)
if "%CHOICE%"=="5" (call :do_inbox_dry & pause & goto :menu)
if "%CHOICE%"=="6" (call :do_logs & goto :menu)
if "%CHOICE%"=="7" (call :do_toggle_pause & pause & goto :menu)
if "%CHOICE%"=="8" (call :do_clear_cooldown & pause & goto :menu)
if "%CHOICE%"=="9" (call :do_hermes & goto :menu)
if /I "%CHOICE%"=="D" (call :do_dashboard & goto :menu)
if "%CHOICE%"=="0" exit /b 0
goto :menu

:dispatch_arg
set "CMD=%~1"
if /I "%CMD%"=="start" (
    call :do_start
    goto :eof
)
if /I "%CMD%"=="drive" (
    call :do_drive
    goto :eof
)
if /I "%CMD%"=="dry" (
    call :do_dry
    goto :eof
)
if /I "%CMD%"=="inbox" (
    call :do_inbox
    goto :eof
)
if /I "%CMD%"=="inbox-dry" (
    call :do_inbox_dry
    goto :eof
)
if /I "%CMD%"=="status" (
    call :do_status
    goto :eof
)
if /I "%CMD%"=="logs" (
    call :do_logs
    goto :eof
)
if /I "%CMD%"=="pause" (
    call :do_pause
    goto :eof
)
if /I "%CMD%"=="resume" (
    call :do_resume
    goto :eof
)
if /I "%CMD%"=="clear-cooldown" (
    call :do_clear_cooldown "%~2"
    goto :eof
)
if /I "%CMD%"=="hermes" (
    call :do_hermes
    goto :eof
)
if /I "%CMD%"=="dashboard" (
    call :do_dashboard
    goto :eof
)
echo Unknown command: %CMD%
echo Usage: run_automation.bat [start^|drive^|dry^|inbox^|inbox-dry^|status^|logs^|pause^|resume^|clear-cooldown [--force]^|hermes^|dashboard]
exit /b 1

:do_start
call "%~dp0run_agent.bat" launch
timeout /t 3 /nobreak >nul
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
"%PY_EXE%" "%~dp0warehouse_jobs.py" watchdog
call "%~dp0run_agent.bat" status
where hermes >nul 2>&1 && hermes -p warehouse-agent status
exit /b 0

:do_status
"%PY_EXE%" "%~dp0warehouse_jobs.py" watchdog
call "%~dp0run_agent.bat" status
where hermes >nul 2>&1 && hermes -p warehouse-agent status
exit /b 0

:do_drive
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0warehouse_jobs.py" drive --send
exit /b %errorlevel%

:do_dry
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0warehouse_jobs.py" drive
exit /b %errorlevel%

:do_inbox
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
"%PY_EXE%" "%~dp0warehouse_jobs.py" watch --limit 15 --max-replies 6 --backend qwen --send
exit /b %errorlevel%

:do_inbox_dry
"%PY_EXE%" "%~dp0alibaba_agent.py" check-login
if errorlevel 1 exit /b %errorlevel%
call "%~dp0run_agent.bat" inbox --limit 15
exit /b %errorlevel%

:do_logs
powershell -NoProfile -Command "if (Test-Path '.\data\warehouse_live.log') { Get-Content '.\data\warehouse_live.log' -Tail 40 -Wait } else { Write-Host 'No log file yet.' }"
exit /b 0

:do_toggle_pause
if exist "%~dp0data\PAUSE_AUTOMATION" (
    call :do_resume
) else (
    call :do_pause
)
exit /b 0

:do_pause
if not exist "%~dp0data" mkdir "%~dp0data"
echo paused> "%~dp0data\PAUSE_AUTOMATION"
echo [PAUSED] Created data\PAUSE_AUTOMATION - live outbound sends are blocked.
exit /b 0

:do_resume
if exist "%~dp0data\PAUSE_AUTOMATION" del /f /q "%~dp0data\PAUSE_AUTOMATION"
call :do_clear_cooldown
if errorlevel 2 (
    echo [RESUMED] Removed PAUSE_AUTOMATION, but account restriction cooldown remains active.
    exit /b 2
)
echo [RESUMED] Live outbound sends are enabled.
exit /b 0

:do_clear_cooldown
set "FORCE_FLAG=False"
if /I "%~1"=="--force" set "FORCE_FLAG=True"
"%PY_EXE%" -c "import sys, warehouse_state; s = warehouse_state.load_state(); ok, msg = warehouse_state.clear_cooldown_safe(s, force=%FORCE_FLAG%); warehouse_state.save_state(s) if ok else None; print(('[OK] ' if ok else '[LOCKED] ') + msg); sys.exit(0 if ok else 2)"
exit /b %errorlevel%

:do_hermes
where hermes >nul 2>&1
if errorlevel 1 (
    echo [ERROR] hermes CLI not found in %LOCALAPPDATA%\hermes\bin.
    pause
    exit /b 1
)
hermes -p warehouse-agent
exit /b %errorlevel%

:do_dashboard
call "%~dp0open_dashboard.bat"
exit /b %errorlevel%
