# M10 Agent 一键启动后端（开发期）
# 用法： powershell -File scripts/dev_run_backend.ps1
# 动作： 激活仓库根 m10agent-venv → 切到 backend/ → uvicorn 8100 热重载启动
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$VenvActivate = Join-Path $RepoRoot "m10agent-venv\Scripts\Activate.ps1"

if (-not (Test-Path $VenvActivate)) {
    Write-Error "未找到虚拟环境：$VenvActivate`n请先在仓库根执行： python -m venv m10agent-venv"
    exit 1
}

. $VenvActivate
Set-Location (Join-Path $RepoRoot "backend")
Write-Host "启动 M10 Agent API： http://localhost:8100 （文档： http://localhost:8100/api/v1/docs）"
uvicorn app.main:app --host 0.0.0.0 --port 8100 --reload
