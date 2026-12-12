param(
  [switch]$Light,  # kept for compatibility; Light is now the DEFAULT
  [switch]$Full    # opt-in FULL requirements (torch/embedding ~2GB pip download).
                   # DEFAULT is Light: requirements-ci.txt (~300MB), kb vector search
                   # degrades to keyword search. Field report 2026-12-11: default full
                   # installs pulled 1GB+ of torch packages most machines never use.
)
# dsh-aipp prerequisite installer - two modes, chosen by what shipped next to this file:
#
# A) repo checkout (scripts\local_install.ps1 present): installs .venv + data\m10agent.db
#    into THIS tree (the backend lives here).
#
# B) npm package (the npm files whitelist ships scripts/deploy_publisher.ps1 but NOT
#    scripts\local_install.ps1): the package is a DSH mounter only - backend source must
#    come from the repo. Detect an existing backend install first; if none, run
#    deploy_publisher.ps1 (self-contained: clone -> codeload tarball fallback -> venv ->
#    init_db -> detached start -> health check) into the default install dir.
#
#    This closes the field gap "market install shows the sidebar but the panel reports
#    the backend missing": the package itself can now pull the backend in one command.
#
# ASCII-only on purpose: Windows PowerShell 5.1 reads no-BOM UTF-8 scripts as ANSI/GBK
# on CJK system locales and Chinese strings broke parsing
# (field report M10-PUB-FIX-20261209).
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot

# Register the m10deploy:// custom protocol (HKCU, no admin) so the DSH panel's
# "local redeploy" button can launch the deployer directly from the browser side:
# the renderer cannot start processes, but a protocol handler can. The command is
# pinned to a fixed script path with no argument interpolation (no injection surface).
# Idempotent: deploy_publisher.ps1 skips clone/start when already present/running.
function Register-DeployProtocol($deployScript) {
  try {
    $proto = "HKCU:\Software\Classes\M10Deploy"
    New-Item -Path $proto -Force | Out-Null
    Set-ItemProperty -Path $proto -Name "(Default)" -Value "URL:M10 Publisher Local Deploy"
    Set-ItemProperty -Path $proto -Name "URL Protocol" -Value ""
    New-Item -Path (Join-Path $proto "shell\open\command") -Force | Out-Null
    Set-ItemProperty -Path (Join-Path $proto "shell\open\command") -Name "(Default)" -Value `
      ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + $deployScript + '"')
    Write-Host "[dsh-aipp] registered m10deploy:// protocol (panel 'local redeploy' button) -> $deployScript"
  } catch {
    Write-Host "[dsh-aipp] protocol registration failed (non-fatal; panel falls back to copy-command): $($_.Exception.Message)"
  }
}

if (Test-Path (Join-Path $Root "scripts\local_install.ps1")) {
  # ----- Mode A: repo checkout (original behavior) -----
  Write-Host "[dsh-aipp] repo checkout detected - installing M10 Publisher into: $Root"
  & powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\local_install.ps1") $(if (-not $Full) { "-Light" })
  if ($LASTEXITCODE -ne 0) { throw "[dsh-aipp] M10 Publisher prerequisite install failed (see log above)." }

  Write-Host ""
  Write-Host "[dsh-aipp] prerequisite install done (.venv + data\m10agent.db)."
  Write-Host "[dsh-aipp] start backend:"
  Write-Host "[dsh-aipp]   cd $Root\backend"
  Write-Host "[dsh-aipp]   .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010"
  Write-Host "[dsh-aipp] publisher UI: http://127.0.0.1:8010/"
  Write-Host ""
  Write-Host "[dsh-aipp] make the plugin usable (either):"
  Write-Host "[dsh-aipp]   1. restart the DSH desktop app - launcher detects $Root;"
  Write-Host "[dsh-aipp]   2. or set env M10_PUBLISHER_HOME=$Root and restart DSH."
  Write-Host "[dsh-aipp] verify: new DSH session, say 'list categories' (list_categories tool)."
  Write-Host "[dsh-aipp] registering backend autostart (scheduled task; failure is non-fatal):"
  & powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\local_service.ps1") -Action install
  if ($LASTEXITCODE -ne 0) { Write-Host "[dsh-aipp] autostart registration failed (manual: scripts\local_service.ps1 -Action install)" }
  Register-DeployProtocol (Join-Path $Root "scripts\deploy_publisher.ps1")
  exit 0
}

# ----- Mode B: npm package (mounter only) -----
Write-Host "[dsh-aipp] npm package mode (this package mounts DSH to a locally installed backend)."

# 0.1.27 零 Python 前置分支（决策报告 2026-12-12 方案 B）：包内自带 Node 引擎与
# schema，无需外部后端部署。判定依据：server/mcp.mjs（MCP stdio 入口）与
# server/schema/（建库脚本）同时存在。老用户（已有 Python 后端 + marker）同样
# 命中此分支——数据目录仍会由 backendHomeCandidates 找到并复用，只是无需再部署。
$nodeEngine = Join-Path $Root "server\mcp.mjs"
$schemaDir  = Join-Path $Root "server\schema"
if ((Test-Path $nodeEngine) -and (Test-Path $schemaDir)) {
  Write-Host "[dsh-aipp] zero-Python build detected (bundled Node engine + schema)."
  Write-Host "[dsh-aipp] no backend deployment needed - nothing to install."
  Write-Host "[dsh-aipp] next: fully restart the DSH desktop app."
  Write-Host "[dsh-aipp]       the panel mounts itself; the database is created on first use."
  Write-Host "[dsh-aipp] verify: new DSH session, say 'list categories' (list_categories tool)."
  exit 0
}

# Probe chain mirrors cordis.patch.yml: M10_PUBLISHER_HOME -> marker file -> common dirs.
# Backend-ready = backend\app\main.py AND .venv\Scripts\python.exe both exist.
$candidates = @()
if ($env:M10_PUBLISHER_HOME) { $candidates += $env:M10_PUBLISHER_HOME }
$marker = Join-Path $Root "m10-publisher.home"
if (Test-Path $marker) { $candidates += (Get-Content $marker -Raw).Trim() }
$candidates += @(
  (Join-Path $Root "M10-Publisher"),
  "D:\M10-Publisher",
  (Join-Path $env:USERPROFILE "M10-Publisher"),
  "C:\M10-Publisher",
  "E:\M10-Publisher"
)

$backendHome = $null
foreach ($c in $candidates) {
  if ($c -and (Test-Path (Join-Path $c "backend\app\main.py")) -and (Test-Path (Join-Path $c ".venv\Scripts\python.exe"))) {
    $backendHome = $c; break
  }
}

if ($backendHome) {
  Write-Host "[dsh-aipp] backend already installed at: $backendHome"
  Write-Host "[dsh-aipp] nothing to install - fully restart the DSH desktop app and the"
  Write-Host "[dsh-aipp] panel will mount it (17 MCP tools + publisher UI at http://127.0.0.1:8010/)."
  Write-Host "[dsh-aipp] backend not auto-starting? run:"
  Write-Host "[dsh-aipp]   powershell -ExecutionPolicy Bypass -File $backendHome\scripts\keepalive.ps1"
  Register-DeployProtocol (Join-Path $Root "scripts\deploy_publisher.ps1")
  exit 0
}

# No backend anywhere - pull it in. deploy_publisher.ps1 ships inside this package.
$deploy = Join-Path $Root "scripts\deploy_publisher.ps1"
if (-not (Test-Path $deploy)) { throw "deploy_publisher.ps1 not found in package: $deploy" }
Write-Host "[dsh-aipp] no backend install found - deploying M10 Publisher backend now"
Write-Host "[dsh-aipp]   (default dir D:\M10-Publisher; clone with codeload tarball fallback;"
Write-Host "[dsh-aipp]    then .venv + init_db + detached start + health check)"
& powershell -ExecutionPolicy Bypass -File $deploy $(if (-not $Full) { "-Light" })
if ($LASTEXITCODE -ne 0) { throw "[dsh-aipp] backend deployment failed (see log above). Manual: download scripts\deploy_publisher.ps1 from github.com/baihui3311/dsh-aipp and run it." }
Register-DeployProtocol (Join-Path $Root "scripts\deploy_publisher.ps1")
Write-Host ""
Write-Host "[dsh-aipp] backend deployed and running - fully restart the DSH desktop app."
Write-Host "[dsh-aipp] verify: panel 'M10 Publisher' shows the UI; in a new session say 'list categories'."
