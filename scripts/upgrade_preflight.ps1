# upgrade_preflight.ps1 - Pre-flight check (and optional release) before upgrading
# the dsh-plugin-aipp plugin on Windows.
#
# Problem: every plugin upgrade can fail with file-in-use / dir-not-empty conflicts,
# because running DSH processes keep handles open on plugin files and the SQLite
# database (m10agent.db / -wal / -shm), and a junction-form install collides with
# the market installer replacing the plugin directory.
#
# Usage:
#   powershell -NoProfile -File scripts\upgrade_preflight.ps1          # report only (safe)
#   powershell -NoProfile -File scripts\upgrade_preflight.ps1 -Stop    # also stop plugin processes
#
# Recommended upgrade order (after this script):
#   1. Quit the DSH desktop app (or -Stop here).
#   2. Stop the m10-web CLI instance (or -Stop here).
#   3. If a profile plugin dir is a junction: remove the junction ONLY with
#      cmd /c rmdir "<dir>"   (rmdir on a junction does NOT touch the target),
#      then upgrade, then optionally re-create the junction:
#      cmd /c mklink /J "<dir>" "<target>"
#   4. Run the market upgrade / npm install.
#   5. Restart DSH / m10-web.

param(
  [switch]$Stop,
  [switch]$Force
)

$ErrorActionPreference = 'SilentlyContinue'
$selfPid = $PID

Write-Host '== [1/4] Processes referencing the plugin (electron/node by cmdline, DSH by name) =='
$procs = Get-CimInstance Win32_Process | Where-Object {
  $_.ProcessId -ne $selfPid -and $_.CommandLine -and $_.Name -notin @('bash.exe', 'powershell.exe', 'pwsh.exe', 'cmd.exe') -and
  ($_.CommandLine -match 'dsh-plugin-aipp' -or $_.CommandLine -match 'M10-Publisher' -or $_.CommandLine -match 'profile m10-web')
}
$targets = @()
foreach ($p in $procs) {
  $cmd = $p.CommandLine
  if ($cmd.Length -gt 140) { $cmd = $cmd.Substring(0, 140) }
  Write-Host ("  PID {0,-7} {1,-10} {2}" -f $p.ProcessId, $p.Name, $cmd)
  $targets += $p
}
# desktop shell may not carry plugin paths in its command line - catch it by process name
Get-Process | Where-Object { $_.ProcessId -ne $selfPid -and $_.Name -match '^(dsh|.*m10.*)$' } | ForEach-Object {
  Write-Host ("  PID {0,-7} {1,-10} (matched by process name)" -f $_.Id, $_.Name)
  $targets += $_
}
if (-not $targets) { Write-Host '  (none)' }

Write-Host ''
Write-Host '== [2/4] Key files lock probe (exclusive open) =='
# resolve the data home the same way the plugin does (server/migrations.js chain):
# env -> marker(pkgRoot) -> pointer(~\.dsh\m10-publisher\home.pointer) -> stable dir
# -> legacy candidates -> pkgRoot. 0.1.33+ decoupled the data dir from the package,
# so probing only <pkgRoot>\data would always report FREE (absent) on market installs.
$repoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$homeCandidates = @()
if ($env:M10_PUBLISHER_HOME) { $homeCandidates += $env:M10_PUBLISHER_HOME }
$markerFile = Join-Path $repoRoot 'm10-publisher.home'
if (Test-Path $markerFile) { $homeCandidates += ((Get-Content $markerFile -Raw) -replace '\s+$', '') }
$stableDir = Join-Path $env:USERPROFILE '.dsh\m10-publisher'
$pointerFile = Join-Path $stableDir 'home.pointer'
if (Test-Path $pointerFile) { $homeCandidates += ((Get-Content $pointerFile -Raw) -replace '\s+$', '') }
$homeCandidates += $stableDir
$homeCandidates += (Join-Path $repoRoot 'M10-Publisher'), 'D:\M10-Publisher', (Join-Path $env:USERPROFILE 'M10-Publisher'), 'C:\M10-Publisher', 'E:\M10-Publisher', $repoRoot
$dataHome = $homeCandidates | Where-Object { $_ -and (Test-Path (Join-Path $_ 'data\m10agent.db')) } | Select-Object -First 1
if ($dataHome) { Write-Host ("  data home (resolved): {0}" -f $dataHome) } else { Write-Host '  data home: NOT FOUND via chain' }
$probeFiles = @()
if ($dataHome) {
  $probeFiles += (Join-Path $dataHome 'data\m10agent.db'), (Join-Path $dataHome 'data\m10agent.db-wal'), (Join-Path $dataHome 'data\m10warehouse.db')
}
$probeFiles += (Join-Path $repoRoot 'data\m10agent.db'), (Join-Path $repoRoot '.mcp-node.log'), (Join-Path $repoRoot 'server\index.js')
$seen = @{}
$probeFiles = $probeFiles | ForEach-Object { $fp = [IO.Path]::GetFullPath($_); if (-not $seen.ContainsKey($fp.ToLower())) { $seen[$fp.ToLower()] = 1; $fp } }
$locked = 0
foreach ($f in $probeFiles) {
  $fp = $f
  if (-not (Test-Path $fp)) { Write-Host ("  FREE   (absent) {0}" -f $fp); continue }
  try {
    $fs = [IO.File]::Open($fp, 'Open', 'Read', 'None')
    $fs.Close()
    Write-Host ("  FREE            {0}" -f $fp)
  } catch {
    $locked++
    Write-Host ("  LOCKED          {0}" -f $fp)
  }
}

Write-Host ''
Write-Host '== [3/4] Junction / symlink form check (market upgrade is exclusive with junction) =='
$roots = @(
  (Join-Path $env:USERPROFILE '.dsh\profiles'),
  (Join-Path $env:APPDATA '@deepseek-ai\dsh-m10-desktop\m10-desktop')
)
$juncFound = 0
foreach ($r in $roots) {
  if (-not (Test-Path $r)) { continue }
  Get-ChildItem -Path $r -Recurse -Depth 4 -Directory -Filter 'dsh-plugin-aipp' -ErrorAction SilentlyContinue | ForEach-Object {
    $lt = $_.LinkType
    if ($lt) {
      $juncFound++
      $tgt = ($_.Target | Select-Object -First 1)
      Write-Host ("  JUNCTION  {0}  ->  {1}" -f $_.FullName, $tgt)
      Write-Host ('    NOTE: remove the junction before market upgrade:  cmd /c rmdir "' + $_.FullName + '"')
    } else {
      Write-Host ("  REAL DIR  {0}" -f $_.FullName)
    }
  }
}
if (-not $juncFound) { Write-Host '  (no junction-form plugin dir found)' }

Write-Host ''
Write-Host '== [4/4] Verdict =='
if ($targets -or $locked) {
  Write-Host ("  UPGRADE WILL LIKELY CONFLICT: {0} plugin process(es), {1} locked file(s)." -f $targets.Count, $locked)
  Write-Host '  Release order: quit DSH desktop / stop m10-web / stop MCP subprocess (-Stop here),'
  Write-Host '  handle junction per step [3/4], then run the upgrade.'
} else {
  Write-Host '  CLEAR: no plugin process, no locked key file. Safe to upgrade now.'
}

if ($Stop) {
  if (-not $targets) { Write-Host ''; Write-Host '-Stop: nothing to stop.'; exit 0 }
  if (-not $Force) {
    $ans = Read-Host 'Stop the listed plugin processes now? (y/N)'
    if ($ans -notin @('y', 'Y')) { Write-Host '-Stop: aborted by user.'; exit 0 }
  }
  foreach ($p in $targets) {
    # CimInstance objects carry .ProcessId; Get-Process objects carry .Id (desktop-shell
    # name-match targets) - binding Stop-Process -Id $null cannot be silenced, so pick first
    $pidVal = if ($p.ProcessId) { $p.ProcessId } else { $p.Id }
    Write-Host ("  stopping PID {0} ({1})" -f $pidVal, $p.Name)
    Stop-Process -Id $pidVal -Force -ErrorAction SilentlyContinue
  }
  Start-Sleep -Seconds 2
  Write-Host '  done. Re-run this script without -Stop to re-check.'
}
