@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
set "PYW_EXE=%~dp0.venv\Scripts\pythonw.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] .venv not found. Run setup_new_pc.bat first.
    pause
    exit /b 1
)

set "UI_PORT=8787"
set "UI_URL=http://127.0.0.1:%UI_PORT%"

"%PY_EXE%" -c "import socket, sys; s=socket.socket(); s.settimeout(0.4); rc=s.connect_ex(('127.0.0.1', %UI_PORT%)); s.close(); sys.exit(0 if rc==0 else 1)"
if %errorlevel%==0 (
    echo [OK] Warehouse Agent Dashboard is already running at %UI_URL%
    start "" "%UI_URL%"
    exit /b 0
)

echo Starting Warehouse Agent Operations Dashboard on %UI_URL%...
if exist "%PYW_EXE%" (
    start "" "%PYW_EXE%" "%~dp0warehouse_ui.py" --host 127.0.0.1 --port %UI_PORT%
) else (
    start /B "" "%PY_EXE%" "%~dp0warehouse_ui.py" --host 127.0.0.1 --port %UI_PORT%
)

set "READY=0"
for /L %%I in (1,1,15) do (
    "%PY_EXE%" -c "import socket, sys; s=socket.socket(); s.settimeout(0.3); rc=s.connect_ex(('127.0.0.1', %UI_PORT%)); s.close(); sys.exit(0 if rc==0 else 1)"
    if not errorlevel 1 (
        set "READY=1"
        goto :open_browser
    )
    timeout /t 1 /nobreak >nul
)

:open_browser
if "%READY%"=="1" (
    echo [OK] Dashboard online at %UI_URL%
    start "" "%UI_URL%"
    exit /b 0
)

echo [ERROR] Dashboard did not start on %UI_URL%. Try running:
echo   "%PY_EXE%" "%~dp0warehouse_ui.py" --open
pause
exit /b 1
