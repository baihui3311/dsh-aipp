# Download + assemble the OFFLINE deployment package for M10 Publisher on a
# machine that has NO ready-made package (no git needed on the target).
# Downloads: codeload source tarball (github raw channel, field-proven) +
# npm public plugin tgz (no auth) + pip wheels for the local Python 3.12.
# Assembles the same layout make_offline_package.ps1 produces, then can
# deploy immediately (-Deploy).
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts\download_offline_package.ps1 `
#     [-OutDir <pkg dir>] [-Deploy] [-TargetDir D:\M10-Publisher] [-Port 8010] `
#     [-PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple]
#
# Network notes (2026-12-09/10 field-tested):
#   - github.com git transport is flaky here; the codeload raw channel worked
#   - downloads retry x3; each artifact is size-checked after download
#   - China networks: add -PipIndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
param(
  [string]$OutDir = (Join-Path $env:TEMP "m10-offline-pkg"),
  [string]$RepoSlug = "baihui3311/dsh-aipp",
  [string]$PluginName = "dsh-plugin-aipp",
  [string]$PluginVersion = "",          # empty = follow npm dist-tags.latest
  [string]$PipIndexUrl = "",
  [switch]$Deploy,
  [string]$TargetDir = "D:\M10-Publisher",
  [int]$Port = 8010
)
# ASCII-only on purpose: PS 5.1 on CJK locales reads no-BOM files as ANSI and
# Chinese strings in parse positions break the script (field-tested).
$oldEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # downloads/stderr must not abort; judge artifacts explicitly
$TarExe = Join-Path $env:SystemRoot "System32\tar.exe"
if (-not (Test-Path $TarExe)) { $TarExe = "tar" }

function Fetch-File {
  param([string]$Url, [string]$Out, [int]$Attempts = 3)
  for ($i = 1; $i -le $Attempts; $i++) {
    try {
      Invoke-WebRequest $Url -OutFile $Out -UseBasicParsing -TimeoutSec 300
      if ((Test-Path $Out) -and ((Get-Item $Out).Length -gt 1000)) { return $true }
    } catch { Write-Host ("    attempt " + $i + " failed: " + $_.Exception.Message) }
    Start-Sleep -Seconds 3
  }
  return $false
}

Write-Host "[1/6] locating Python 3.12 (for pip download; wheels must match target platform)"
$Py = $null
try {
  & python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null | Out-Null
  if ($LASTEXITCODE -eq 0) { $Py = "python" }
} catch {}
if (-not $Py) {
  try { & py -3.12 --version 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $Py = "py" } } catch {}
}
if (-not $Py) {
  try {
    $line = (& py -0p 2>$null | Select-String -Pattern "3\.12" | Select-Object -First 1)
    if ($line) { $p = ($line.Line.Trim() -split "\s+")[-1]; if ($p -and (Test-Path $p)) { $Py = $p } }
  } catch {}
}
if (-not $Py) {
  try { $p = (& uv python find 3.12 2>$null); if ($p -and ($p = $p.Trim()) -and (Test-Path $p)) { $Py = $p } } catch {}
}
if (-not $Py) {
  $uvDir = Join-Path $env:LOCALAPPDATA "uv\python"
  if (Test-Path $uvDir) {
    $hit = Get-ChildItem $uvDir -Directory -Filter "cpython-3.12*" | Select-Object -First 1
    if ($hit) { $p = Join-Path $hit.FullName "python.exe"; if (Test-Path $p) { $Py = $p } }
  }
}
if (-not $Py) { throw "Python 3.12 not found (python.org / py install 3.12 / uv python install 3.12)" }
Write-Host ("  python: " + $Py)

if (-not $PluginVersion) {
  $meta = Invoke-RestMethod "https://registry.npmjs.org/$PluginName" -TimeoutSec 60
  $PluginVersion = $meta."dist-tags".latest
}
$pkg = Join-Path $OutDir ("m10-publisher-" + $PluginVersion)
Write-Host ("[2/6] package dir: " + $pkg)
$wheels = Join-Path $pkg "wheels"
New-Item -ItemType Directory -Force -Path (Join-Path $pkg "source"), $wheels, (Join-Path $pkg "plugin") | Out-Null

Write-Host "[3/6] downloading codeload source tarball (github raw channel)"
$srcTgz = Join-Path $pkg "source" ("dsh-aipp-" + $PluginVersion + "-src.tar.gz")
$srcOk = $false
if ((Test-Path $srcTgz) -and ((Get-Item $srcTgz).Length -gt 100000)) { $srcOk = $true; Write-Host "  already downloaded - skip" }
if (-not $srcOk) {
  $srcOk = Fetch-File "https://codeload.github.com/$RepoSlug/tar.gz/refs/heads/main" $srcTgz
}
if (-not $srcOk) { throw "source tarball download failed after retries" }

Write-Host "[4/6] downloading plugin shell tgz from npm registry (public, no auth)"
$plgVer = $PluginVersion
$pluginTgz = Join-Path $pkg "plugin" ("$PluginName-$plgVer.tgz")
$plgOk = $false
if ((Test-Path $pluginTgz) -and ((Get-Item $pluginTgz).Length -gt 5000)) {
  $plgOk = $true; Write-Host "  already downloaded - skip"
} else {
  for ($i = 1; $i -le 3 -and -not $plgOk; $i++) {
    try {
      Invoke-WebRequest "https://registry.npmjs.org/$PluginName/-/$PluginName-$plgVer.tgz" `
        -OutFile $pluginTgz -UseBasicParsing -TimeoutSec 300
      $plgOk = (Test-Path $pluginTgz) -and ((Get-Item $pluginTgz).Length -gt 5000)
    } catch { Write-Host ("    attempt " + $i + " failed: " + $_.Exception.Message); Start-Sleep -Seconds 3 }
  }
}
if (-not $plgOk) { throw "plugin tgz download failed after retries" }
Write-Host ("  plugin: " + (Get-Item $pluginTgz).Length + " B")

Write-Host "[5/6] pip download offline wheels (target-platform, offline-installable set)"
$reqDir = Join-Path $pkg "wheels"
$reqFile = Join-Path (Join-Path $reqDir "dsh-aipp-main") "backend\requirements-ci.txt"
$TarExe = Join-Path $env:SystemRoot "System32\tar.exe"
if (-not (Test-Path $TarExe)) { $TarExe = "tar" }
& $TarExe -xzf $srcTgz -C $reqDir "dsh-aipp-main/backend/requirements-ci.txt"
if (-not (Test-Path -LiteralPath $reqFile)) { throw "requirements-ci.txt not found inside source tarball" }
if ($PipIndexUrl) {
  & $Py -m pip download -r $reqFile -d $wheels -i $PipIndexUrl -q
} else {
  & $Py -m pip download -r $reqFile -d $wheels -q
}
if ($LASTEXITCODE -ne 0) { throw "pip download failed" }
# jieba ships as sdist: its pip build needs setuptools/wheel/packaging locally
& $Py -m pip download setuptools wheel packaging -d $wheels -q
if ($LASTEXITCODE -ne 0) { throw "build-tools download failed" }
Remove-Item $reqFile -Force
$wheelCount = (Get-ChildItem $wheels -Filter *.whl | Measure-Object).Count
Write-Host ("  wheels: " + $wheelCount + " whl + sdists")

Write-Host "[6/6] deploy_offline.ps1 (from the source tarball) + SHA256SUMS.txt"
& $TarExe -xzf $srcTgz -C $pkg "dsh-aipp-main/scripts/deploy_offline.ps1" 2>$null
$deployer = Join-Path $pkg "dsh-aipp-main" "scripts" "deploy_offline.ps1"
if (-not (Test-Path -LiteralPath $deployer)) { throw "deploy_offline.ps1 not found inside source tarball" }
Move-Item -LiteralPath $deployer (Join-Path $pkg "deploy_offline.ps1") -Force
Remove-Item (Join-Path $pkg "dsh-aipp-main") -Recurse -Force
$lines = Get-ChildItem $pkg -Recurse -File | ForEach-Object {
  $h = Get-FileHash $_.FullName -Algorithm SHA256
  ($h.Hash.ToLower() + "  " + $_.FullName.Substring($pkg.Length + 1).Replace("\", "/"))
}
$lines | Set-Content -LiteralPath (Join-Path $pkg "SHA256SUMS.txt") -Encoding ascii
Write-Host ("  hashed: " + (Get-ChildItem $pkg -Recurse -File).Count + " files")

$ErrorActionPreference = $oldEap
Write-Host ""
Write-Host ("OFFLINE PACKAGE READY: " + $pkg)
Write-Host ("Deploy now:  powershell -ExecutionPolicy Bypass -File " + (Join-Path $pkg "deploy_offline.ps1") + " -TargetDir $TargetDir")
if ($Deploy) {
  & (Join-Path $pkg "deploy_offline.ps1") -TargetDir $TargetDir -Port $Port -StartBackend
}
