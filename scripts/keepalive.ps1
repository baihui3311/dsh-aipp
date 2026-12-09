# M10 Publisher backend keepalive (field-proven, portable edition).
# Detached start via WMI (Win32_Process.Create) so the backend's ancestor
# chain is WmiPrvSE.exe - not any console/tool process that may broadcast
# CTRL_C_EVENT when recycled (field report M10-PUB-FIX-20261209 section 3).
# Idempotent: skips when port is listening AND /health reports ok.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\keepalive.ps1
#       [-Root <publisher root>] [-Port 8010] [-WaitSeconds 20]
param(
  [string]$Root = (Split-Path -Parent $PSScriptRoot),
  [int]$Port = 8010,
  [int]$WaitSeconds = 20
)
$ErrorActionPreference = "Stop"
$runner = Join-Path $Root "run_headless.cmd"
if (-not (Test-Path $runner)) { throw "runner not found: $runner (run from the repo root layout)" }

function Test-Healthy {
  try {
    $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3
    return ($h.status -eq "ok")
  } catch { return $false }
}

$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening -and (Test-Healthy)) {
  Write-Host "Publisher backend already healthy on $Port - nothing to do."
  exit 0
}

# Detached start: parent becomes WmiPrvSE.exe (system service), so the
# backend survives the current console/tool process being recycled.
$result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine      = 'cmd.exe /c "' + $runner + '"'
  CurrentDirectory = $Root
}
if ($result.ReturnValue -ne 0) { throw "WMI process create failed: $($result.ReturnValue)" }
Write-Host "started (pid $($result.ProcessId)); waiting for /health (max $WaitSeconds s) ..."

$deadline = (Get-Date).AddSeconds($WaitSeconds)
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 2
  if (Test-Healthy) {
    Write-Host "healthy: http://127.0.0.1:$Port/ (pid $((Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)[0].OwningProcess))"
    exit 0
  }
}
throw "backend did not become healthy within $WaitSeconds s - see backend\publisher.log"
