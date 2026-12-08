@echo off
rem M10 Publisher backend idempotent launcher (scheduled task / manual).
rem If port 8010 is already listening, exit 0 (safe to re-trigger).
rem Required env vars are pinned here. NO_PROXY must override the machine
rem default: the stock value contains "[::1]" which makes httpx raise
rem InvalidURL (documented pitfall in the local deployment guide).
setlocal
set "ROOT=%~dp0"
set "APP_DB_KIND=sqlite"
set "M10_ALLOW_DEV_JWT_SECRET=1"
set "APP_DB_PATH=%ROOT%data\m10agent.db"
set "NO_PROXY=localhost,.localhost,127.0.0.1,127.0.0.0/8,::1"
set "PYTHONIOENCODING=utf-8"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue) { exit 22 } else { exit 0 }" >> "%ROOT%backend\publisher.log" 2>&1
if %errorlevel%==22 exit /b 0

cd /d "%ROOT%backend"
if not exist "%ROOT%backend\publisher.log" break > "%ROOT%backend\publisher.log"
"%ROOT%.venv\Scripts\python.exe" -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8010 >> "%ROOT%backend\publisher.log" 2>&1
