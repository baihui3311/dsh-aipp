@echo off
rem M10 Publisher 后端幂等启动器（计划任务/手动两用）：8010 已监听则直接退出。
rem 报告 §6.1 固化的 5 个必需环境变量在此统一设置（NO_PROXY 必须覆写：
rem 缺省含 [::1] 会让 httpx 抛 InvalidURL——《本地部署说明》记载的雷区）。
setlocal
set "ROOT=%~dp0"
set "APP_DB_KIND=sqlite"
set "M10_ALLOW_DEV_JWT_SECRET=1"
set "APP_DB_PATH=%ROOT%data\m10agent.db"
set "NO_PROXY=localhost,.localhost,127.0.0.1,127.0.0.0/8,::1"
set "PYTHONIOENCODING=utf-8"

powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue) { exit 22 } else { exit 0 }" >nul 2>&1
if %errorlevel%==22 exit /b 0

cd /d "%ROOT%backend"
if not exist "%ROOT%backend\publisher.log" type nul > "%ROOT%backend\publisher.log"
"%ROOT%.venv\Scripts\python.exe" -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8010 >> "%ROOT%backend\publisher.log" 2>&1
