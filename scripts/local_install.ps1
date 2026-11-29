# M10Agent one-click local installer (SQLite edition).
# Creates .venv, installs dependencies, initializes data/m10agent.db, runs self-checks.
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\local_install.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$VenvDir = Join-Path $Root ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "[1/5] Creating virtual environment (.venv) ..."
    & python -m venv $VenvDir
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
Write-Host "Default login: admin / Admin@123 (change it after first login)."
