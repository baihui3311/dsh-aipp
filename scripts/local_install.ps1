# M10Agent one-click local installer (SQLite edition).
# Creates .venv, installs dependencies, initializes data/m10agent.db, runs self-checks.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\local_install.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$VenvDir = Join-Path $Root ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[1/5] Creating virtual environment (.venv) ..."
    # Python 探测：PATH python → py -3.12 → 常见安装路径（覆盖 Store shim / 未入 PATH 的场景）
    $PyExe = $null
    try { & python -m venv --help 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $PyExe = "python" } } catch {}
    if (-not $PyExe) { try { & py -3.12 --version 2>$null | Out-Null; if ($LASTEXITCODE -eq 0) { $PyExe = "py" } } catch {} }
    if (-not $PyExe) {
        $pf = ${env:ProgramFiles}
        $pf86 = ${env:ProgramFiles(x86)}
        if (-not $pf) { $pf = "Program Files" }
        if (-not $pf86) { $pf86 = "Program Files (x86)" }
        $candidates = @(
            (Join-Path $env:LOCALAPPDATA ("Programs\Python\Python312\python.exe")),
            (Join-Path $pf ("Python312\python.exe")),
            (Join-Path $pf86 ("Python312\python.exe"))
        )
        foreach ($c in $candidates) { if (Test-Path $c) { $PyExe = $c; break } }
    }
    if (-not $PyExe) { throw "Python 3.12 not found. Install Python 3.12 (python.org) or add it to PATH." }
    Write-Host "    Using Python: $PyExe"
    & $PyExe -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "python -m venv failed. Python 3.12 is required." }
} else {
    Write-Host "[1/5] .venv already exists, skip creation."
}

$Py = Join-Path $VenvDir "Scripts\python.exe"
Write-Host "[2/5] Upgrading pip and installing backend dependencies ..."
& $Py -m pip install --upgrade pip -q
& $Py -m pip install -r backend\requirements.txt -q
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
Write-Host "Single-user edition: no login required. Open http://127.0.0.1:8000/ after starting the backend."
