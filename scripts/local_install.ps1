# M10Agent one-click local installer (SQLite edition).
# Creates .venv, installs dependencies, initializes data/m10agent.db, runs self-checks.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\local_install.ps1

param(
  [switch]$Light   # use requirements-ci.txt (no torch/embedding; ~300MB; kb vector search degrades to keyword)
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$VenvDir = Join-Path $Root ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[1/5] Creating virtual environment (.venv) ..."
    # Python 探测（候选逐一验证 3.12）：PATH python（须实测 3.12，Store shim 可能是 3.14）
    #   → py -3.12 → py -0p 列表（含 uv/Astral 托管）→ uv python find → 常见目录（Python312/uv cpython-3.12*）
    $PyExe = $null
    $probe312 = {
        param($exe)
        try { & $exe -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) } catch { return $false }
    }
    $resolvers = @(
        { try { if (& $probe312 "python") { return "python" } } catch {}; return $null },
        { try { if (& $probe312 "py") { return "py" } } catch {}; return $null },
        { try {
            if (& $probe312 "py") { return "py" }
            $line = (& py -0p 2>$null | Select-String -Pattern "3\.12" | Select-Object -First 1)
            if ($line) {
                $p = ($line.Line.Trim() -split "\s+")[-1]
                if ($p -and (Test-Path $p) -and (& $probe312 $p)) { return $p }
            }
        } catch {}; return $null },
        { try {
            $p = (& uv python find 3.12 2>$null)
            if ($p -and ($p = $p.Trim()) -and (Test-Path $p) -and (& $probe312 $p)) { return $p }
        } catch {}; return $null },
        { try {
            $uvDir = Join-Path $env:LOCALAPPDATA "uv\python"
            if (Test-Path $uvDir) {
                $hit = Get-ChildItem $uvDir -Directory -Filter "cpython-3.12*" | Select-Object -First 1
                if ($hit) {
                    $p = Join-Path $hit.FullName "python.exe"
                    if ((Test-Path $p) -and (& $probe312 $p)) { return $p }
                }
            }
        } catch {}; return $null },
        { try {
            $pf = ${env:ProgramFiles}; $pf86 = ${env:ProgramFiles(x86)}
            if (-not $pf) { $pf = "Program Files" }
            if (-not $pf86) { $pf86 = "Program Files (x86)" }
            $dirs = @(
                (Join-Path $env:LOCALAPPDATA "Programs\Python\Python312"),
                (Join-Path $pf "Python312"), (Join-Path $pf86 "Python312")
            )
            foreach ($d in $dirs) {
                $p = Join-Path $d "python.exe"
                if ((Test-Path $p) -and (& $probe312 $p)) { return $p }
            }
        } catch {}; return $null }
    )
    foreach ($r in $resolvers) {
        $p = & $r
        if ($p) { $PyExe = $p; break }
    }
    if (-not $PyExe) { throw "Python 3.12 not found. Install Python 3.12 (python.org / py install 3.12 / uv python install 3.12) or add it to PATH." }
    Write-Host "    Using Python: $PyExe"
    & $PyExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "python -m venv failed. Python 3.12 is required." }
} else {
    Write-Host "[1/5] .venv already exists, skip creation."
}

$Py = Join-Path $VenvDir "Scripts\python.exe"
Write-Host "[2/5] Upgrading pip and installing backend dependencies ..."
& $Py -m pip install --upgrade pip -q
$ReqFile = if ($Light) { "backend\requirements-ci.txt" } else { "backend\requirements.txt" }
Write-Host "    Requirements: $ReqFile"
& $Py -m pip install -r $ReqFile -q
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

Write-Host "[3/5] Preparing .env (APP_DB_KIND=sqlite defaults; edit .env to customize) ..."
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) {
    @"
APP_DB_KIND=sqlite
APP_DB_PATH=data/m10agent.db
ERP_SERVER=localhost,1433
ERP_DATABASE=M10CloudBH
ERP_USER=readonly_user
ERP_PASSWORD=ChangeMe#123
"@ | Out-File -FilePath $EnvFile -Encoding utf8
    Write-Host "    .env created with SQLite defaults + ERP placeholders."
    Write-Host "    NOTE: Edit .env to set real ERP credentials for seed 008 datasource registration."
} else {
    Write-Host "    .env exists, left untouched."
}

Write-Host "[4/5] Initializing SQLite database (DDL + SEED + self-check) ..."
$env:APP_DB_KIND = "sqlite"
$env:M10_ALLOW_DEV_JWT_SECRET = "1"
& $Py scripts\init_db.py
if ($LASTEXITCODE -ne 0) { throw "init_db failed." }

Write-Host "[5/5] Verifying seed data (check_seed) ..."
& $Py scripts\check_seed.py
if ($LASTEXITCODE -ne 0) { Write-Warning "check_seed reported issues; see log above. The app can still start." }

Write-Host ""
Write-Host "Install complete. Start the app with:  powershell -ExecutionPolicy Bypass -File scripts\local_run.ps1"
Write-Host "Single-user edition: no login required. Open http://127.0.0.1:8010/ after starting the backend."
