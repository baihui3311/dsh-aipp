# M10 Publisher backend autostart helper (NO admin required).
# Creates/removes/checks a shortcut in the current user's Startup folder that
# runs scripts\keepalive.ps1 at logon (WMI detached start, idempotent, health
# wait - the backend survives console/tool process recycling via pythonw).
#
# Why not scripts\local_service.ps1 (scheduled task)? Register-ScheduledTask
# requires admin rights - "Access is denied" for standard users (field-proven
# on the desktop profile machine); the Startup folder does not.
#
# Usage:
#   scripts\startup_autostart.ps1 -Action install    # create the Startup shortcut
#   scripts\startup_autostart.ps1 -Action uninstall  # remove it
#   scripts\startup_autostart.ps1 -Action status     # report
param(
  [ValidateSet("install", "uninstall", "status")]
  [string]$Action = "status",
  [string]$Root = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = "Stop"
$lnkPath = Join-Path ([Environment]::GetFolderPath("Startup")) "M10 Publisher Backend.lnk"
$keepalive = Join-Path $Root "scripts\keepalive.ps1"

if ($Action -eq "status") {
  if (Test-Path $lnkPath) {
    $ws = New-Object -ComObject WScript.Shell
    $sc = $ws.CreateShortcut($lnkPath)
    Write-Host "Installed: $lnkPath"
    Write-Host "  target: $($sc.TargetPath) $($sc.Arguments)"
  } else { Write-Host "Not installed (no Startup shortcut)."; exit 1 }
  exit 0
}

if (-not (Test-Path $keepalive)) { throw "keepalive.ps1 not found: $keepalive (run from the repo root layout)" }
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) { throw "Prerequisite install missing (no .venv); run install.ps1 first" }

if ($Action -eq "uninstall") {
  if (Test-Path $lnkPath) { Remove-Item $lnkPath -Force }
  Write-Host "Removed Startup shortcut: $lnkPath"
  exit 0
}

$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($lnkPath)
$sc.TargetPath = "powershell.exe"
$sc.Arguments = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$keepalive`" -Root `"$Root`""
$sc.WorkingDirectory = $Root
$sc.WindowStyle = 7   # minimized
$sc.Description = "M10 Publisher backend autostart (idempotent, detached, health-waiting)"
$sc.Save()
Write-Host "Installed Startup shortcut: $lnkPath"
Write-Host "The backend now starts at logon (idempotent - no duplicate if already healthy)."
