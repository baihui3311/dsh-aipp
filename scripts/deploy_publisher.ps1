# dsh-aipp: one-shot deployment of M10 Publisher on a fresh machine
# (wraps field report section 8.4: clone -> install.ps1 -> detached backend start -> health check).
# Usage (from any directory; do NOT run inside the repo working copy):
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_publisher.ps1 `
#     [-InstallDir D:\M10-Publisher] [-Port 8010] [-Light]
# Idempotent: skips clone when the dir is already a repository, skips start
# when the port is already listening.
# NOTE: kept ASCII-only on purpose - Windows PowerShell 5.1 reads no-BOM
# UTF-8 scripts as ANSI/GBK on CJK system locales and Chinese strings in
# throw messages broke parsing (field report M10-PUB-FIX-20261209).
param(
  [string]$InstallDir = "D:\M10-Publisher",
  [int]$Port = 8010,
  [switch]$Full    # opt-in FULL requirements (torch/embedding ~2GB download). DEFAULT is
                   # -Light (requirements-ci.txt ~300MB, kb vector search degrades to
                   # keyword) - field report 2026-12-11: a default full install pulled 1GB+
                   # of torch packages the machine never uses.
)
$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/baihui3311/dsh-aipp.git"

# 1. source - git clone first; if the git transport fails (github.com reset is
#    common on some networks), fall back to the codeload tarball download
#    (tar.exe ships with Windows 10+; no git needed on the target machine).
$oldEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"   # native stderr must not abort (PS 5.1 trap, field report 4.8)
if (Test-Path (Join-Path $InstallDir ".git")) {
  Write-Host "[1/5] $InstallDir is already a repository - skip clone (git -C $InstallDir pull to update)"
} else {
  Write-Host "[1/5] shallow clone $RepoUrl -> $InstallDir"
  # 90s timeout: on networks where github.com:443 is reset, git hangs forever and
  # the codeload fallback below is never reached (field-tested on a broken-net machine).
  $cloneJob = Start-Job -ScriptBlock { param($u, $d) git clone --depth 1 $u $d } -ArgumentList $RepoUrl, $InstallDir
  if (Wait-Job $cloneJob -Timeout 90) { Receive-Job $cloneJob } else {
    Stop-Job $cloneJob; Remove-Job $cloneJob -Force
    Write-Host "      git clone timed out (90s) - will use codeload tarball fallback"
  }
}
if (-not (Test-Path (Join-Path $InstallDir "install.ps1"))) {
  Write-Host "      git clone unavailable - downloading codeload tarball instead"
  $tmp = Join-Path $env:TEMP ("m10-src-" + [guid]::NewGuid().ToString("N"))
  New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  $tgzFile = Join-Path $tmp "src.tar.gz"
  Invoke-WebRequest "https://codeload.github.com/baihui3311/dsh-aipp/tar.gz/refs/heads/main" `
    -OutFile $tgzFile -UseBasicParsing -TimeoutSec 300
  # Pin Windows built-in bsdtar: a PATH "tar" may resolve to an MSYS/unix tar
  # that fails on Windows-style paths (field-tested failure on this machine).
  $TarExe = Join-Path $env:SystemRoot "System32\tar.exe"
  if (-not (Test-Path $TarExe)) { $TarExe = "tar" }
  & $TarExe -xzf $tgzFile -C $tmp
  $extracted = Join-Path $tmp "dsh-aipp-main"
  if (-not (Test-Path (Join-Path $extracted "install.ps1"))) { throw "tarball extraction failed" }
  # DATA PROTECTION (field incident 2026-12-11): the old "delete-then-move" wiped
  # D:\M10-Publisher including data\m10agent.db (published entries + landed rows
  # lost). Back up an existing data directory before any destructive step.
  if (Test-Path $InstallDir) {
    if (Test-Path (Join-Path $InstallDir "data\m10agent.db")) {
      $bak = Join-Path $InstallDir ("data.bak-" + (Get-Date -Format "yyyyMMddHHmmss"))
      Copy-Item (Join-Path $InstallDir "data") $bak -Recurse -Force
      Write-Host "      existing data backed up to $bak"
    }
    Remove-Item $InstallDir -Recurse -Force
  }
  Move-Item $extracted $InstallDir
  Remove-Item $tmp -Recurse -Force
  Write-Host "      source extracted to $InstallDir"
}
$ErrorActionPreference = $oldEap
if (-not (Test-Path (Join-Path $InstallDir "install.ps1"))) {
  throw "source not available at $InstallDir (clone and tarball download both failed)"
}

# 2. prerequisite install (.venv + data\m10agent.db + .env)
Write-Host "[2/5] prerequisite install (.venv + SQLite init + .env)"
& powershell -ExecutionPolicy Bypass -File (Join-Path $InstallDir "install.ps1") $(if (-not $Full) { "-Light" })
if ($LASTEXITCODE -ne 0) { throw "prerequisite install failed (see log above)." }

# 3. detached backend start (skip if port already listening)
$Listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($Listening) {
  Write-Host "[3/5] port $Port already listening - skip start (stop that process to restart)"
} else {
  Write-Host "[3/5] starting backend in background (log: $InstallDir\backend\publisher.log)"
  Start-Process -FilePath (Join-Path $InstallDir ".venv\Scripts\python.exe") `
    -ArgumentList "-X","utf8","-m","uvicorn","app.main:app","--host","127.0.0.1","--port","$Port" `
    -WorkingDirectory (Join-Path $InstallDir "backend") -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $InstallDir "backend\publisher.out.log") `
    -RedirectStandardError  (Join-Path $InstallDir "backend\publisher.log")
  Start-Sleep -Seconds 8
}

# 4. health check
Write-Host "[4/5] health check http://127.0.0.1:$Port/health"
$ok = $false
for ($i = 0; $i -lt 5; $i++) {
  try {
    $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5
    if ($h.status -eq "ok") { $ok = $true; break }
  } catch { Start-Sleep -Seconds 3 }
}
if (-not $ok) { throw "health check failed: see $InstallDir\backend\publisher.log" }
Write-Host "    backend ready: publisher UI http://127.0.0.1:$Port/"

# 5. DSH side
Write-Host "[5/5] enable the DSH sidebar + 17 MCP tools (either):"
Write-Host "    a. restart the DeepSeek Harness desktop app - launcher detects $InstallDir;"
Write-Host "    b. or set system env M10_PUBLISHER_HOME=$InstallDir and restart DSH."
Write-Host "Verify: open http://127.0.0.1:$Port/ ; in a new DSH session say list_categories."
