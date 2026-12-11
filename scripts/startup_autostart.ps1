# M10 Publisher backend autostart helper (NO admin required).
# Uses the HKCU Run registry key (classic per-user autostart): no admin rights,
# no .lnk files (startup-folder lnk writes were blocked by local AV after
# repeated create/delete churn - field machine 2026-12-09), survives reboots.
# The registered command is scripts\keepalive.ps1 (WMI detached start,
# idempotent, health wait - backend survives console recycling via pythonw).
#
# Usage:
#   scripts\startup_autostart.ps1 -Action install    # register the Run entry
#   scripts\startup_autostart.ps1 -Action uninstall  # remove it
#   scripts\startup_autostart.ps1 -Action status     # report
param(
  [ValidateSet("install", "uninstall", "status")]
  [string]$Action = "status",
  [string]$Root = (Split-Path -Parent $PSScriptRoot)
)
$ErrorActionPreference = "Stop"
$RunPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$ValueName = "M10 Publisher Backend"
$keepalive = Join-Path $Root "scripts\keepalive.ps1"
# 5-second delay at logon (field report 2026-12-11 section 6.7): lets disk/AV
# settle before the backend import (~3.5s cold start), so the DSH panel probe
# no longer races the boot and shows a false "unreachable" card.
$cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command `"Start-Sleep -Seconds 5; & '$keepalive' -Root '$Root'`""

if ($Action -eq "status") {
  $cur = (Get-ItemProperty -LiteralPath $RunPath -ErrorAction SilentlyContinue).$ValueName
  if ($cur) {
    Write-Host "Registered: HKCU Run '$ValueName'"
    Write-Host "  command: $cur"
  } else { Write-Host "Not registered (no HKCU Run entry '$ValueName')."; exit 1 }
  exit 0
}

if (-not (Test-Path $keepalive)) { throw "keepalive.ps1 not found: $keepalive (run from the repo root layout)" }
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) { throw "Prerequisite install missing (no .venv); run install.ps1 first" }

if ($Action -eq "uninstall") {
  $props = Get-ItemProperty -LiteralPath $RunPath -ErrorAction SilentlyContinue
  $names = @($props.PSObject.Properties.Name)
  if ($names -contains $ValueName) {
    Remove-ItemProperty -LiteralPath $RunPath -Name $ValueName
    Write-Host "Removed HKCU Run entry: $ValueName"
  } else { Write-Host "Nothing to remove." }
  exit 0
}

# install
if (-not (Get-ItemProperty -LiteralPath $RunPath -ErrorAction SilentlyContinue)) {
  New-Item -Path $RunPath -Force | Out-Null
}
Set-ItemProperty -LiteralPath $RunPath -Name $ValueName -Value $cmd
Write-Host "Registered HKCU Run autostart: $ValueName"
Write-Host "  command: $cmd"
Write-Host "Runs at logon; keepalive.ps1 is idempotent (skips when the backend is already healthy)."
