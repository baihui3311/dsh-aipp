# M10 Publisher backend Windows scheduled-task helper (install / uninstall / status).
# Usage:
#   scripts\local_service.ps1 -Action install
#   scripts\local_service.ps1 -Action uninstall
#   scripts\local_service.ps1 -Action status
# Task: logon trigger + restart-on-failure every 1 min (999 retries) + IgnoreNew.
# Action = start_backend.cmd (idempotent launcher; env vars pinned inside).
# Lifecycle note: Publisher is a standalone Python service (not an in-DSH plugin),
# so it can only be kept alive by an external mechanism (scheduled task / service).
param(
  [ValidateSet("install", "uninstall", "status")]
  [string]$Action = "status",
  [string]$Root = (Split-Path $PSScriptRoot -Parent)
)
$ErrorActionPreference = "Stop"
$TaskName = "M10 Publisher Backend"
$Launcher = Join-Path $Root "start_backend.cmd"

if ($Action -eq "status") {
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if ($null -eq $t) { Write-Host "Not registered: $TaskName"; exit 1 }
  $info = $t | Get-ScheduledTaskInfo
  Write-Host "Registered: $TaskName (State=$($t.State), LastRunTime=$($info.LastRunTime), LastTaskResult=$($info.LastTaskResult))"
  Write-Host "Action: $($t.Actions[0].Execute) $($t.Actions[0].Arguments)"
  exit 0
}

if ($Action -eq "uninstall") {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "Unregistered scheduled task: $TaskName"
  exit 0
}

# install
if (-not (Test-Path $Launcher)) { throw "Launcher not found: $Launcher (run from the repo root)" }
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) { throw "Prerequisite install missing (no .venv); run install.ps1 first" }

$trigger = New-ScheduledTaskTrigger -AtLogOn
# NOTE (PS 5.1): use $taskAction, never $action - PowerShell variable names are
# case-insensitive and would collide with the [ValidateSet] $Action parameter
# (MSFT_TaskExecAction object fails ValidateSet validation, field report Bug 2).
$taskAction = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$Launcher`""
$settings = New-ScheduledTaskSettingsSet `
  -MultipleInstances IgnoreNew `
  -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -StartWhenAvailable
# NOTE (PS 5.1): RunLevel enum is { Limited, Highest } - "LeastPrivilege" only
# exists in PowerShell 7+ (field report Bug 3).
Register-ScheduledTask -TaskName $TaskName -Trigger $trigger -Action $taskAction `
  -Settings $settings -RunLevel Limited -Force | Out-Null
Write-Host "Registered scheduled task: $TaskName (logon autostart + 1-min failure retry + IgnoreNew)"
Write-Host "Verify now: Start-ScheduledTask -TaskName '$TaskName', then open http://127.0.0.1:8010/health"
