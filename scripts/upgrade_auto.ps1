# upgrade_auto.ps1 - One-command automated plugin upgrade (Windows).
# Automates all 5 steps of the upgrade guide:
#   [0] pre-flight check        [1] stop plugin processes
#   [2] handle junctions        [3] install tgz (skip in market mode)
#   [4] rebuild junctions + restart m10-web   [5] verify health/version/data
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\upgrade_auto.ps1 -Tgz "C:\path\dsh-plugin-aipp-0.1.37.tgz"
#   # market mode (no -Tgz): releases locks + removes junctions, then you click
#   # "update" in the DSH market UI, then run again with -VerifyOnly to verify.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\upgrade_auto.ps1 -VerifyOnly
#
# Notes:
#   - junction form = "repo is the source": the upgrade there is a git pull in the
#     target repo (use -GitPull), NOT an npm install. Default: junction is kept as-is.
#   - data dir is decoupled from the plugin dir (stable home / home.pointer);
#     this script never touches data.

param(
  [string]$Tgz = '',
  [switch]$VerifyOnly,
  [switch]$GitPull,
  [switch]$NoRestartM10Web,
  [string]$M10WebCwd = 'D:\deepseek-harness',
  [int]$HealthPort = 3080,
  [switch]$Force
)

$ErrorActionPreference = 'SilentlyContinue'
$selfPid = $PID
$summary = @()

function Stop-PluginProcesses {
  $procs = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $selfPid -and $_.CommandLine -and $_.Name -ne 'bash.exe' -and $_.Name -ne 'powershell.exe' -and
    ($_.CommandLine -match 'dsh-plugin-aipp' -or $_.CommandLine -match 'profile m10-web')
  }
  $m10web = $procs | Where-Object { $_.CommandLine -match 'profile m10-web' } | Select-Object -First 1
  $state = @{ m10webCmd = $null; stopped = @() }
  if ($m10web) {
    $state.m10webCmd = $m10web.CommandLine
    $exe = $m10web.ExecutablePath; if (-not $exe) { $exe = 'node.exe' }
    $state.m10webExe = $exe
  }
  foreach ($p in $procs) {
    Write-Host ("  [1] stopping PID {0} ({1})" -f $p.ProcessId, $p.Name)
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    $state.stopped += $p.ProcessId
  }
  # desktop shell by name (electron may not carry plugin paths in cmdline)
  Get-Process | Where-Object { $_.Name -match '^(dsh)' -and $_.ProcessId -ne $selfPid } | ForEach-Object {
    Write-Host ("  [1] stopping PID {0} ({1})" -f $_.Id, $_.Name)
    Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    $state.stopped += $_.Id
  }
  Start-Sleep -Seconds 2
  return $state
}

function Get-PluginDirs {
  $roots = @(
    (Join-Path $env:USERPROFILE '.dsh\profiles'),
    (Join-Path $env:APPDATA '@deepseek-ai\dsh-m10-desktop\m10-desktop')
  )
  $dirs = @()
  foreach ($r in $roots) {
    if (-not (Test-Path $r)) { continue }
    Get-ChildItem -Path $r -Recurse -Depth 4 -Directory -Filter 'dsh-plugin-aipp' -ErrorAction SilentlyContinue | ForEach-Object { $dirs += $_ }
  }
  return $dirs
}

if (-not $VerifyOnly) {
  Write-Host '== [0/5] Pre-flight check =='
  & (Join-Path $PSScriptRoot 'upgrade_preflight.ps1') | Out-Host

  Write-Host ''
  Write-Host '== [1/5] Stop plugin processes =='
  $st = Stop-PluginProcesses

  Write-Host ''
  Write-Host '== [2/5] Handle junctions =='
  # 市场模式（无 -Tgz）：市场安装器与 junction 互斥 → 自动移除链接（数据不受影响，
  # 事后要恢复仓库形态请手动 mklink /J）。tgz 模式：junction 槽位=仓库形态，不碰
  # （其升级走 -GitPull 或在仓库手动 git pull）。
  $removedJ = 0
  foreach ($d in (Get-PluginDirs)) {
    if ($d.LinkType) {
      $tgt = ($d.Target | Select-Object -First 1)
      if (-not $Tgz) {
        if ($GitPull -and (Test-Path (Join-Path $tgt '.git'))) {
          Write-Host ("  [2] junction kept (repo form), git pull in {0}" -f $tgt)
          & git -C $tgt pull --ff-only 2>&1 | Out-Host
        } else {
          Write-Host ("  [2] market mode: removing junction {0} (link only, data untouched)" -f $d.FullName)
          cmd /c rmdir "$($d.FullName)" | Out-Null
          if (Test-Path $d.FullName) { Write-Host '  [2] WARN: junction remove failed' } else { $removedJ++ }
        }
      } else {
        Write-Host ("  [2] junction kept (repo form, target {0}) - its upgrade = git pull in the repo" -f $tgt)
        if ($GitPull -and (Test-Path (Join-Path $tgt '.git'))) {
          & git -C $tgt pull --ff-only 2>&1 | Out-Host
        }
      }
    }
  }

  Write-Host ''
  Write-Host '== [3/5] Install =='
  if ($Tgz) {
    if (-not (Test-Path $Tgz)) { Write-Host ("  Tgz not found: {0}" -f $Tgz); exit 1 }
    foreach ($d in (Get-PluginDirs)) {
      if ($d.LinkType) { continue }
      $prefix = Split-Path -Parent (Split-Path -Parent $d.FullName)
      Write-Host ("  [3] npm install into {0}" -f $prefix)
      & npm install $Tgz --prefix $prefix --no-audit --no-fund 2>&1 | Select-Object -Last 2 | Out-Host
    }
  } else {
    Write-Host '  market mode: no -Tgz given. Locks are released and junctions are handled.'
    Write-Host '  NOW open DSH -> plugin market -> dsh-plugin-aipp -> update,'
    Write-Host '  then run this script again with -VerifyOnly.'
    if ($removedJ -gt 0) {
      Write-Host ("  NOTE: {0} junction(s) removed. To restore the repo form afterwards:" -f $removedJ)
      Write-Host '    cmd /c mklink /J "<plugin dir>" "D:\M10-Publisher"'
    }
  }

  Write-Host ''
  Write-Host '== [4/5] Restart m10-web =='
  if ($NoRestartM10Web) {
    Write-Host '  [4] m10-web restart skipped (-NoRestartM10Web)'
  } elseif ($st.m10webCmd) {
    $cwd = $M10WebCwd
    Write-Host ("  [4] restarting m10-web (cwd {0})" -f $cwd)
    $argsLine = $st.m10webCmd
    if ($argsLine.StartsWith('"')) {
      $endIdx = $argsLine.IndexOf('"', 1)
      $argsLine = $argsLine.Substring($endIdx + 1).Trim()
    } else {
      $parts = $argsLine.Split(' ', 2)
      $argsLine = if ($parts.Length -gt 1) { $parts[1] } else { '' }
    }
    $exe = if ($st.m10webExe) { $st.m10webExe } else { 'node.exe' }
    Start-Process -FilePath $exe -ArgumentList $argsLine -WorkingDirectory $cwd -WindowStyle Hidden
    Write-Host ("  [4] launched: {0} {1}" -f $exe, $argsLine)
  } else {
    Write-Host '  [4] m10-web was not running before - not restarting.'
  }
}

Write-Host ''
Write-Host '== [5/5] Verify =='
$ok = $false
for ($i = 0; $i -lt 20; $i++) {
  try {
    $h = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/m10/health" -f $HealthPort) -TimeoutSec 3
    if ($h.status -eq 'ok') { $ok = $true; break }
  } catch { }
  Start-Sleep -Seconds 2
}
if ($ok) {
  Write-Host ("  health OK after {0} try(s): db={1} pid={2}" -f ($i + 1), $h.db, $h.pid)
  try {
    $g = Invoke-RestMethod -Uri ("http://127.0.0.1:{0}/m10/api/v1/gallery?category=all&kind=all&q=" -f $HealthPort) -TimeoutSec 5
    Write-Host ("  gallery items: {0} (data intact)" -f $g.data.total)
  } catch { Write-Host '  gallery check skipped' }
} else {
  Write-Host '  health NOT ok within 40s - check logs (~\.dsh\logs\).'
  exit 1
}
foreach ($d in (Get-PluginDirs)) {
  if ($d.LinkType) { continue }
  $pj = Join-Path $d.FullName 'package.json'
  if (Test-Path $pj) {
    try { $v = (Get-Content $pj -Raw | ConvertFrom-Json).version; Write-Host ("  installed version @ {0}: {1}" -f $d.FullName, $v) } catch { }
  }
}
Write-Host ''
Write-Host 'REMINDER: DSH/m10-web tokens rotate on restart - old links return 401.'
Write-Host 'New token is in the newest line "dsh web: http://...?token=..." under ~\.dsh\logs\.'
