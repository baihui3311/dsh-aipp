# M10 Publisher OFFLINE deployer: rebuilds a working Publisher from the
# offline package (source tarball + local wheels) with NO network and NO git.
# Pairs with scripts\make_offline_package.ps1 which builds the package.
#
# Usage (copy the whole package directory to the target machine first):
#   powershell -ExecutionPolicy Bypass -File <pkg>\deploy_offline.ps1 `
#     [-TargetDir D:\M10-Publisher] [-Port 8010] [-StartBackend]
#
# Field-proven traps baked in (report M10-PUB-FIX-20261209 section 4.8):
#   1. jieba ships as sdist -> wheels\ also carries setuptools/wheel/packaging
#      so its pip build works with --no-index
#   2. .env is generated BEFORE init_db (config/JWT must exist first)
#   3. native stderr must not abort under PS 5.1 Stop: EAP set to Continue
#      around native calls, success judged via $LASTEXITCODE only
#   4. tar is pinned to System32\tar.exe (PATH tar may be an MSYS unix tar
#      that fails on Windows-style paths)
param(
  [string]$TargetDir = "D:\M10-Publisher",
  [int]$Port = 8010,
  [switch]$StartBackend
)
$oldEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # native stderr must not abort; judge via $LASTEXITCODE
$pkgRoot = Split-Path -Parent $PSScriptRoot

Write-Host "[0/6] package check"
$srcTgz = (Get-ChildItem (Join-Path $pkgRoot "source") -Filter "dsh-aipp-*-src.tar.gz" | Select-Object -First 1).FullName
if (-not $srcTgz) { throw "source tarball missing under " + (Join-Path $pkgRoot "source") }
$wheels = Join-Path $pkgRoot "wheels"
$wheelCount = (Get-ChildItem $wheels -Filter *.whl | Measure-Object).Count
$hasPluginTgz = (Get-ChildItem (Join-Path $pkgRoot "plugin") -Filter *.tgz | Measure-Object).Count -ge 1
Write-Host ("  source: " + (Get-Item $srcTgz).Length + " B | wheels: " + $wheelCount + " | plugin tgz: " + $hasPluginTgz)
if ($wheelCount -lt 30) { throw "wheels incomplete (" + $wheelCount + " files) - package broken" }

Write-Host "[1/6] locating Python 3.12 (PATH verified / py -3.12 / py -0p / uv find / dirs)"
$Py = $null
# 1a. PATH python, must BE 3.12 (Store shim may be 3.14)
try {
  & python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null | Out-Null
  if ($LASTEXITCODE -eq 0) { $Py = "python" }
} catch {}
# 1b. py -3.12 alias
if (-not $Py) {
  try { & py -3.12 --version 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $Py = "py" } } catch {}
}
# 1c. py -0p list (covers uv/Astral-managed 3.12)
if (-not $Py) {
  try {
    $line = (& py -0p 2>$null | Select-String -Pattern "3\.12" | Select-Object -First 1)
    if ($line) {
      $p = ($line.Line.Trim() -split "\s+")[-1]
      if ($p -and (Test-Path $p)) { $Py = $p }
    }
  } catch {}
}
# 1d. uv python find
if (-not $Py) {
  try { $p = (& uv python find 3.12 2>$null); if ($p -and ($p = $p.Trim()) -and (Test-Path $p)) { $Py = $p } } catch {}
}
# 1e. uv dir glob + Python312 dirs
if (-not $Py) {
  try {
    $uvDir = Join-Path $env:LOCALAPPDATA "uv\python"
    if (Test-Path $uvDir) {
      $hit = Get-ChildItem $uvDir -Directory -Filter "cpython-3.12*" | Select-Object -First 1
      if ($hit) { $p = Join-Path $hit.FullName "python.exe"; if (Test-Path $p) { $Py = $p } }
    }
  } catch {}
  $pf = ${env:ProgramFiles}; if (-not $pf) { $pf = "Program Files" }
  foreach ($p in @(
    (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"),
    (Join-Path $pf "Python312\python.exe"))) {
    if (Test-Path $p) { $Py = $p; break }
  }
}
if (-not $Py) { throw "Python 3.12 not found (python.org / py install 3.12 / uv python install 3.12)" }
$verOk = $false
try { & $Py -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null | Out-Null; $verOk = ($LASTEXITCODE -eq 0) } catch {}
if (-not $verOk) { throw "located interpreter is not 3.12: $Py" }
Write-Host ("  python: " + $Py)

Write-Host "[2/6] extracting source -> $TargetDir"
$parent = Split-Path -Parent $TargetDir
if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
if (Test-Path $TargetDir) { throw "target dir already exists: $TargetDir (choose another or remove it)" }
$TarExe = Join-Path $env:SystemRoot "System32\tar.exe"
if (-not (Test-Path $TarExe)) { $TarExe = "tar" }
& $TarExe -xzf $srcTgz -C $parent
$extracted = Join-Path $parent "dsh-aipp-main"
if (-not (Test-Path (Join-Path $extracted "backend\app\main.py"))) { throw "extraction failed - backend\app\main.py missing" }
Move-Item $extracted $TargetDir
Write-Host ("  source ready: " + $TargetDir)

Write-Host "[3/6] creating virtual environment (.venv)"
& $Py -m venv (Join-Path $TargetDir ".venv")
if ($LASTEXITCODE -ne 0) { throw "python -m venv failed" }
$venvPy = Join-Path $TargetDir ".venv\Scripts\python.exe"

Write-Host "[4/6] installing dependencies OFFLINE from wheels (no network)"
& $venvPy -m pip install --no-index --find-links $wheels setuptools wheel packaging -q
if ($LASTEXITCODE -ne 0) { throw "setuptools/wheel install failed" }
& $venvPy -m pip install --no-index --find-links $wheels -r (Join-Path $TargetDir "backend\requirements-ci.txt") -q
if ($LASTEXITCODE -ne 0) { throw "offline dependency install failed" }
$pkgCount = (& $venvPy -m pip list --format=freeze | Measure-Object -Line).Lines
Write-Host ("  installed: " + $pkgCount + " packages")

Write-Host "[5/6] generating .env (JWT randomized; ERP placeholders for datasource seeding)"
$envFile = Join-Path $TargetDir ".env"
if (-not (Test-Path $envFile)) {
  $rng = [System.Random]::new()
  $chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
  $jwt = (-join (1..48 | ForEach-Object { $chars[$rng.Next($chars.Length)] }))
  @(
    "APP_DB_KIND=sqlite",
    "JWT_SECRET=$jwt",
    "PYTHONIOENCODING=utf-8",
    "NO_PROXY=localhost,.localhost,127.0.0.1,127.0.0.0/8,::1",
    "# ERP placeholders: fill with real read-only credentials to enable datasource seeding",
    "ERP_SERVER=",
    "ERP_DATABASE=",
    "ERP_USER=",
    "ERP_PASSWORD="
  ) | Set-Content -LiteralPath $envFile -Encoding ascii
  Write-Host ("  .env created (JWT_SECRET randomized)")
}

Write-Host "[6/6] initializing SQLite database (DDL + SEED + self-check)"
Push-Location $TargetDir
& $venvPy -X utf8 scripts\init_db.py
$rc = $LASTEXITCODE
Pop-Location
if ($rc -ne 0) { throw "init_db failed (see log above)" }

Write-Host ""
Write-Host "=== OFFLINE DEPLOYMENT COMPLETE ==="
Write-Host ("  target:  " + $TargetDir)
Write-Host ("  venv:    " + (Join-Path $TargetDir ".venv\Scripts\python.exe"))
Write-Host "  start:   run_headless.cmd  (pythonw, no console, survives tool recycling)"
Write-Host "  autostart: powershell -ExecutionPolicy Bypass -File scripts\startup_autostart.ps1 -Action install"
Write-Host ("  verify:  http://127.0.0.1:" + $Port + "/health and http://127.0.0.1:" + $Port + "/")
if ($StartBackend) {
  & (Join-Path $TargetDir "run_headless.cmd")
  Start-Sleep -Seconds 6
  try {
    $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5
    Write-Host ("  backend: " + $h.status + " (" + $h.version + ")")
  } catch { Write-Host "  backend start: FAILED - see backend\publisher.log" }
}
