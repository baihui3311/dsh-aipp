# m10-web DSH web instance deterministic restart (bypasses the intermittent
# webServer-inject race on cached plugins: a pnpm install pass forces the host
# to re-discover the plugin, then we restart the CLI instance and print the
# token URL).
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\restart_web.ps1
#        [-HarnessDir D:\deepseek-harness] [-Profile m10-web] [-NodeExe "C:\Program Files\nodejs\node.exe"]
param(
  [string]$HarnessDir = "D:\deepseek-harness",
  [string]$Profile = "m10-web",
  [string]$NodeExe = "C:\Program Files\nodejs\node.exe"
)
$ErrorActionPreference = "Continue"
$profileDir = Join-Path $env:USERPROFILE (".dsh\profiles\" + $Profile)
$urlLog = Join-Path $HarnessDir ".dsh-web-url.log"

Write-Host "[0/4] merging plugin patch layer into profile cordis.patch.yml"
# Local tgz/pnpm installs do NOT auto-merge the plugin's cordis.patch.yml insert
# section; an uninstall+reinstall wipes previously merged lines and the plugin
# entry silently never boots (no apply, no route, no MCP). Idempotent merge:
$pluginPatch = Join-Path $profileDir "node_modules\dsh-plugin-aipp\cordis.patch.yml"
$profilePatch = Join-Path $profileDir "cordis.patch.yml"
if ((Test-Path $pluginPatch) -and (Test-Path $profilePatch)) {
  $profText = Get-Content $profilePatch -Raw
  if ($profText -notmatch "name: 'dsh-plugin-aipp'") {
    $insText = (Get-Content $pluginPatch -Raw)
    $idx = $insText.IndexOf("- insert:")
    if ($idx -ge 0) {
      Add-Content -Path $profilePatch -Value ("`n" + $insText.Substring($idx))
      Write-Host "      aipp insert section appended to profile patch (was missing)"
    }
  } else { Write-Host "      aipp already present in profile patch" }
}

Write-Host "[1/4] pnpm install (force host plugin re-discovery)"
& pnpm --dir $profileDir install --silent
if ($LASTEXITCODE -ne 0) { Write-Host "      pnpm install rc=$LASTEXITCODE (continuing)" }

Write-Host "[2/4] stopping previous instance"
Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like ("*" + "--profile " + $Profile + "*") } | ForEach-Object {
  Stop-Process -Id $_.ProcessId -Force
  Write-Host ("      stopped pid " + $_.ProcessId)
}
Start-Sleep -Seconds 2

Write-Host "[3/4] starting instance (browser auto-opens with fresh token)"
Remove-Item $urlLog -ErrorAction SilentlyContinue
Start-Process -FilePath $NodeExe -ArgumentList "apps/cli/lib/bin.js", "--profile", $Profile `
  -WorkingDirectory $HarnessDir -WindowStyle Hidden `
  -RedirectStandardOutput $urlLog -RedirectStandardError (Join-Path $HarnessDir ".dsh-web-err.log")

Write-Host "[4/4] waiting for webServer + same-origin registration"
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 2
  if (Test-Path $urlLog) {
    $log = Get-Content $urlLog -Raw -ErrorAction SilentlyContinue
    if ($log -match "route registered") { $ok = $true; break }
    if ($log -match "token=") { Write-Host "      ...booting (token printed, route pending)" }
  }
}
$url = $null
if (Test-Path $urlLog) {
  $m = Select-String -Path $urlLog -Pattern "http://127\.0\.0\.1:\d+/\?token=\S+"
  if ($m) { $url = $m.Matches[0].Value }
}
if ($url) { Write-Host ("WEB URL: " + $url) }
if ($ok) { Write-Host "same-origin /m10/* registered: YES" } else { Write-Host "same-origin /m10/* registered: NOT YET (retry restart_web.ps1 or check host logs)" }
if ($url) { Write-Host "opening browser"; Start-Process $url }
exit $(if ($ok) { 0 } else { 1 })
