# Build a self-contained OFFLINE deployment package for M10 Publisher.
# Output is a single directory you can copy to a machine with NO network and
# NO git: deploy_offline.ps1 rebuilds everything from it (venv from local
# wheels, source from tarball, DB init, seed checks).
#
# Output layout (mirrors the field-proven package from 2026-12-09):
#   <OutDir>\m10-publisher-<version>\
#     deploy_offline.ps1        one-shot offline deployer (6 steps)
#     README.md                 package notes
#     SHA256SUMS.txt            integrity manifest (sha256 over every file)
#     source\dsh-aipp-<version>-src.tar.gz   Publisher source (git archive HEAD)
#     plugin\dsh-plugin-aipp-<version>.tgz   DSH plugin shell (npm pack)
#     wheels\                   offline pip deps (incl setuptools/wheel/packaging
#                               so the jieba sdist can build without network)
#
# Requirements on the BUILD machine: the repo .venv (pip download) and npm (plugin tgz).
param(
  [string]$OutDir = (Join-Path $env:TEMP "m10-offline-pkg"),
  [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
  [switch]$SkipNpmPack
)
# Keep ASCII-only: PS 5.1 on CJK locales reads no-BOM files as ANSI and
# Chinese strings in throw/parse positions break the script (field-tested).
$ErrorActionPreference = "Stop"
Push-Location $RepoRoot
# node is required anyway (npm pack); use it to read version (PS 5.1 ANSI
# reading of the UTF-8 package.json breaks ConvertFrom-Json on CJK locales)
$version = (node -p "require('./package.json').version").Trim()
Pop-Location
$pkg = Join-Path $OutDir ("m10-publisher-" + $version)

Write-Host "[1/5] source tarball (git archive HEAD, tracked files only)"
$srcDir = Join-Path $pkg "source"
New-Item -ItemType Directory -Force -Path $srcDir | Out-Null
$srcTgz = Join-Path $srcDir ("dsh-aipp-" + $version + "-src.tar.gz")
git -C $RepoRoot archive --format=tar.gz --prefix="dsh-aipp-main/" -o $srcTgz HEAD
if ($LASTEXITCODE -ne 0) { throw "git archive failed" }
Write-Host ("    " + $srcTgz + " (" + (Get-Item $srcTgz).Length + " B)")

Write-Host "[2/5] plugin shell tgz (npm pack)"
if ($SkipNpmPack) {
  Write-Host "    skipped (-SkipNpmPack)"
} else {
  New-Item -ItemType Directory -Force -Path (Join-Path $pkg "plugin") | Out-Null
  Push-Location $RepoRoot
  npm pack --pack-destination (Join-Path $pkg "plugin")
  $npmRc = $LASTEXITCODE
  Pop-Location
  if ($npmRc -ne 0) { throw "npm pack failed (node/npm required on the build machine)" }
}

Write-Host "[3/5] pip download offline wheels (requirements-ci + setuptools/wheel/packaging)"
$Py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw ".venv python not found: $Py (run install.ps1 on this machine first)" }
$wheels = Join-Path $pkg "wheels"
New-Item -ItemType Directory -Force -Path $wheels | Out-Null
# requirements-ci: the field-validated light set (no torch; kb vector search degrades)
& $Py -m pip download -r (Join-Path $RepoRoot "backend\requirements-ci.txt") -d $wheels -q
if ($LASTEXITCODE -ne 0) { throw "pip download (requirements-ci) failed" }
# jieba ships as sdist: its pip build needs setuptools/wheel/packaging locally
& $Py -m pip download setuptools wheel packaging -d $wheels -q
if ($LASTEXITCODE -ne 0) { throw "pip download (setuptools/wheel/packaging) failed" }
Write-Host ("    wheels: " + (Get-ChildItem $wheels -File).Count + " files")

Write-Host "[4/5] deploy_offline.ps1 + package README"
Copy-Item (Join-Path $PSScriptRoot "deploy_offline.ps1") $pkg -Force

Write-Host "[5/5] SHA256SUMS.txt"
$manifest = Join-Path $pkg "SHA256SUMS.txt"
$lines = Get-ChildItem $pkg -Recurse -File | ForEach-Object {
  $h = Get-FileHash $_.FullName -Algorithm SHA256
  ($h.Hash.ToLower() + "  " + $_.FullName.Substring($pkg.Length + 1).Replace("\", "/"))
}
$lines | Set-Content -LiteralPath $manifest -Encoding ascii
Write-Host ("    " + (Get-ChildItem $pkg -Recurse -File).Count + " files hashed -> " + $manifest)

Write-Host ""
Write-Host ("OFFLINE PACKAGE READY: " + $pkg)
Write-Host "Copy the whole directory to the target machine, then:"
Write-Host "  powershell -ExecutionPolicy Bypass -File <pkg>\deploy_offline.ps1 -TargetDir D:\M10-Publisher"
Write-Host "Everything (source/wheels/plugin/deployer) is inside - no network, no git needed."
