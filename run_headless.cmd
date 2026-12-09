@echo off
rem M10 Publisher headless backend launcher (no console handle).
rem Why: a backend started inside a console window dies when the owning
rem tool process is recycled (Windows broadcasts CTRL_C_EVENT to the whole
rem console process group - field report M10-PUB-FIX-20261209 section 3).
rem pythonw.exe runs under the GUI subsystem and has no console handle at
rem all, so CTRL_C_EVENT cannot reach it.
rem Pair with scripts\keepalive.ps1 (WMI detached start + health wait).
setlocal
set "ROOT=%~dp0"
set "APP_DB_KIND=sqlite"
set "M10_ALLOW_DEV_JWT_SECRET=1"
set "PYTHONIOENCODING=utf-8"
set "NO_PROXY=localhost,.localhost,127.0.0.1,127.0.0.0/8,::1"
set "M10_EXPORTS_DIR=%ROOT%work\exports"

set "PY=%ROOT%.venv\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" exit /b 2
if not exist "%ROOT%backend\app\main.py" exit /b 2
cd /d "%ROOT%backend"

if not exist "%ROOT%backend\publisher.log" break > "%ROOT%backend\publisher.log"
start "" /b "%PY%" -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8010 >> "%ROOT%backend\publisher.log" 2>&1
exit /b 0
