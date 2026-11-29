# M10Agent local launcher (SQLite edition).
# Starts the FastAPI backend on http://127.0.0.1:8000 (UI served from web/dist if present).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\local_run.ps1 [-Port 8000]

param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $Root "backend")

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { $Py = Join-Path $Root "m10agent-venv\Scripts\python.exe" }
if (-not (Test-Path $Py)) { throw "No venv found. Run scripts\local_install.ps1 first." }

$env:APP_DB_KIND = "sqlite"
$env:M10_ALLOW_DEV_JWT_SECRET = "1"
# NO_PROXY 含 [::1] 会让 httpx 抛 InvalidURL（本地部署说明已知雷区）——覆写为裸 ::1
$env:NO_PROXY = "localhost,.localhost,127.0.0.1,127.0.0.0/8,::1"

Write-Host "Starting M10Agent on http://127.0.0.1:$Port  (Ctrl+C to stop)"
Write-Host "Health check: http://127.0.0.1:$Port/health"
& $Py -m uvicorn app.main:app --host 127.0.0.1 --port $Port
