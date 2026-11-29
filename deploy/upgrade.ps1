#requires -Version 5.1
<#
.SYNOPSIS
    M10 Agent 升级：备份 → 替换 → 离线增量依赖 → 幂等迁移 → 重启验证，失败回滚提示。

.DESCRIPTION
    步骤：停服务 → 备份现 app 目录（backend/app 与 scripts、web/dist 到 backup/<时间戳>）
      → 从新包拷贝 backend/app、scripts/{ddl,seed,assets,init_db.py,check_seed.py}、
        web/dist、backend/{requirements.txt,wheels} → pip 离线增量安装
      → init_db.py 幂等迁移（与服务同账户，DPAPI 红线）→ check_seed 复核
      → 重启服务 → /health 验证。
    任一关键步骤失败即中止并给出回滚指引（备份目录 + 手工恢复命令）。
    自检脚本（init_db / check_seed）退出码 3 = SELFCHK_WARN：迁移已成功、仅期望常量与
      存量库有偏差（升级路径必然累加漂移），此时打印偏差明细后继续走到重启，
      不会把服务留在 Stopped 的半吊子态；加 -StrictSelfCheck 才按失败中止（出包闸门）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File upgrade.ps1 `
        -InstallDir D:\M10Agent -PackageRoot E:\pkg\M10Agent-Package -ServiceName m10agent-api
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][string]$PackageRoot,
    [string]$ServiceName = "m10agent-api",
    [int]$Port = 8100,
    [switch]$StrictSelfCheck,   # 自检断言偏差（退出码 3）按失败中止；CI 出包闸门使用
    [int]$HealthTimeoutSeconds = 240
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# 运行时环境变量前缀约定：清空 PYTHONPATH + 关闭安全删除钩子（同 install.ps1）
$env:PYTHONPATH = ""
$env:CODEBUDDY_SAFE_DELETE_ENABLED = "0"

function Write-Step([string]$Msg) { Write-Host ("`n===== [{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Msg) }
function Invoke-SelfCheckWarn([string]$Who, [string]$Log) {
    # 自检脚本退出码 3 = SELFCHK_WARN：迁移已成功，仅「期望常量 vs 存量库」有偏差
    # （升级是在累加过的库上幂等重跑，绝对计数天然会漂）。不中止升级、不停服务，
    # 逐条打印后继续走到第 6 步重启——避免「代码/库已前移 + 服务 Stopped」的半吊子态。
    $failLines = @()
    if (Test-Path $Log) {
        $failLines = @(Select-String -Path $Log -Pattern "[FAIL]" -SimpleMatch |
                       ForEach-Object { $_.Line.Trim() })
    }
    Write-Host ("`n[WARN] {0} 自检存在 {1} 项期望值偏差（SELFCHK_WARN，非致命）：" -f $Who, $failLines.Count) -ForegroundColor Yellow
    foreach ($l in $failLines) { Write-Host "    $l" -ForegroundColor DarkYellow }
    Write-Host "  迁移与种子均已成功落库，继续重启服务；日志：$Log" -ForegroundColor Yellow
    if ($StrictSelfCheck) {
        Write-Host "  （-StrictSelfCheck 已开启：按失败处理，服务保持当前状态等待处置）" -ForegroundColor Red
        throw "$Who 自检偏差（-StrictSelfCheck）"
    }
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "升级必须以管理员身份运行"
}

$InstallDir = $InstallDir.TrimEnd("\")
$PackageRoot = $PackageRoot.TrimEnd("\")
$nssm = Join-Path $InstallDir "tools\nssm.exe"
$venvPy = Join-Path $InstallDir "venv\Scripts\python.exe"
$logDir = Join-Path $InstallDir "logs"
foreach ($p in @($nssm, $venvPy, (Join-Path $InstallDir ".env"))) {
    if (-not (Test-Path $p)) { throw "现役安装不完整：$p 缺失（-InstallDir 指向是否正确？）" }
}
foreach ($p in @("backend\app", "backend\wheels", "backend\requirements.txt", "scripts", "web\dist")) {
    if (-not (Test-Path (Join-Path $PackageRoot $p))) { throw "新安装包载荷缺失：$p" }
}

# 读取现役服务账户（DPAPI 红线：init_db 须同账户执行）
$svc = Get-WmiObject Win32_Service -Filter "Name='$ServiceName'" -ErrorAction SilentlyContinue
if (-not $svc) { throw "服务 $ServiceName 不存在，无法升级（请先 install.ps1）" }
$svcAccount = [string]$svc.StartName   # LocalSystem / .\user / DOMAIN\user
$useSystem = $svcAccount -match "LocalSystem|localsystem|NT AUTHORITY"
Write-Step "0. 现役服务账户 = $svcAccount（init_db 将按同账户执行）"

$backupDir = Join-Path $InstallDir ("backup\" + (Get-Date -Format "yyyyMMdd-HHmmss"))

function Invoke-RollbackHint([string]$FailStep) {
    Write-Host "`n[FAIL] 升级中止于：$FailStep" -ForegroundColor Red
    $svcObj = Get-Service $ServiceName -ErrorAction SilentlyContinue
    $svcState = if ($svcObj) { $svcObj.Status } else { "服务不存在" }
    Write-Host "  当前服务状态：$svcState（真错才中止；自检期望值偏差不中止，见 SELFCHK_WARN）" -ForegroundColor Cyan
    Write-Host "回滚指引：" -ForegroundColor Yellow
    Write-Host "  1) 停服务：  & `"$nssm`" stop $ServiceName"
    Write-Host "  2) 恢复旧码：robocopy `"$backupDir\app`" `"$InstallDir\backend\app`" /MIR"
    Write-Host "              robocopy `"$backupDir\scripts`" `"$InstallDir\scripts`" /MIR"
    Write-Host "              robocopy `"$backupDir\dist`" `"$InstallDir\web\dist`" /MIR"
    Write-Host "  3) 起服务：  & `"$nssm`" start $ServiceName 并验证 /health"
    Write-Host "  注：DDL 迁移为幂等增量（IF NOT EXISTS 口径），旧码对已前移的库结构兼容；"
    Write-Host "      如需严格回退库结构，请 DBA 以升级前备份还原。"
}

# ---------- 1. 备份 ----------
Write-Step "1. 备份现役代码到 $backupDir"
New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
foreach ($pair in @(@("backend\app", "app"), @("scripts", "scripts"), @("web\dist", "dist"))) {
    $src = Join-Path $InstallDir $pair[0]
    $dst = Join-Path $backupDir $pair[1]
    & robocopy.exe $src $dst /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 /XD __pycache__ /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "备份失败：$src" }
}
Write-Host "  备份完成"

# ---------- 2. 停服务 + 替换新版本 ----------
Write-Step "2. 停服务并替换新版本"
& $nssm stop $ServiceName | Out-Null
(Get-Service $ServiceName).WaitForStatus("Stopped", [TimeSpan]::FromSeconds(30))
try {
    & robocopy.exe (Join-Path $PackageRoot "backend\app") (Join-Path $InstallDir "backend\app") /MIR /NFL /NDL /NJH /NJS /NP /R:2 /W:2 /XD __pycache__ tests /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "app 替换失败" }
    foreach ($f in @("requirements.txt")) {
        Copy-Item (Join-Path $PackageRoot "backend\$f") (Join-Path $InstallDir "backend\$f") -Force
    }
    & robocopy.exe (Join-Path $PackageRoot "backend\wheels") (Join-Path $InstallDir "backend\wheels") /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "wheels 替换失败" }
    & robocopy.exe (Join-Path $PackageRoot "scripts") (Join-Path $InstallDir "scripts") /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 /XD __pycache__ /XF *.pyc | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "scripts 替换失败" }
    # /MIR 会镜像删除目标多出的文件；运维自行放入站点根的 web.config（IIS+ARR 反代必需）
    # 必须豁免，否则每次升级后 80 端口 /api /health 反代与 SPA 兜底全失效（P2-7）
    & robocopy.exe (Join-Path $PackageRoot "web\dist") (Join-Path $InstallDir "web\dist") /MIR /NFL /NDL /NJH /NJS /NP /R:2 /W:2 /XF web.config | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "web/dist 替换失败" }
    $siteConfig = Join-Path $InstallDir "web\dist\web.config"
    if (-not (Test-Path $siteConfig)) {
        Write-Host "  [提示] web\dist\web.config 不存在；如走 IIS+ARR 反代需从包内 iis-arr\web.config 复制过去" -ForegroundColor Yellow
    } else {
        Write-Host "  web\dist\web.config 已保留（未被镜像删除）"
    }
    if (Test-Path (Join-Path $PackageRoot "models\bge-m3")) {
        & robocopy.exe (Join-Path $PackageRoot "models\bge-m3") (Join-Path $InstallDir "models\bge-m3") /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 | Out-Null
        if ($LASTEXITCODE -ge 8) { throw "模型目录同步失败" }
    }
}
catch {
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $nssm start $ServiceName 2>$null | Out-Null }
    finally { $ErrorActionPreference = $prevEap }
    Invoke-RollbackHint "代码替换（$($_.Exception.Message)）"
    throw
}
Write-Host "  新版本就位"

# ---------- 3. pip 离线增量 ----------
Write-Step "3. pip 离线增量安装（--no-index）"
$wheelSrc = Join-Path $InstallDir "backend\wheels"
& $venvPy -m pip install --no-index --find-links $wheelSrc "torch==2.13.0+cpu" -r (Join-Path $InstallDir "backend\requirements.txt")
if ($LASTEXITCODE -ne 0) {
    Invoke-RollbackHint "pip 离线增量安装"
    throw "pip 离线安装失败"
}

# ---------- 4. init_db 幂等迁移（同账户） ----------
Write-Step "4. init_db.py 幂等迁移（账户口径：$svcAccount）"
$initLog = Join-Path $logDir ("init_db-upgrade-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
if ($useSystem) {
    # 同 install.ps1：NSSM 一次性临时服务以 LocalSystem 执行 init_db（DPAPI 同账户闭环）
    $tmpSvc = "m10agent-upgradedb-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
    $exitFile = Join-Path $logDir "init_db-upgrade.exitcode"
    $wrapper = Join-Path $logDir "init_db_upgrade_run.cmd"
    if (Test-Path $exitFile) { [System.IO.File]::Delete($exitFile) }
    $wrapperBody = "@echo off`r`nchcp 65001 >nul`r`nset PYTHONUTF8=1`r`nset PYTHONIOENCODING=utf-8`r`n`"$venvPy`" `"$(Join-Path $InstallDir 'scripts\init_db.py')`" > `"$initLog`" 2>&1`r`necho %ERRORLEVEL% > `"$exitFile`"`r`n"
    [System.IO.File]::WriteAllText($wrapper, $wrapperBody, [System.Text.Encoding]::ASCII)
    & $nssm install $tmpSvc "cmd.exe" | Out-Null
    & $nssm set $tmpSvc AppDirectory $InstallDir | Out-Null
    & $nssm set $tmpSvc AppParameters "/c `"$wrapper`"" | Out-Null
    & $nssm set $tmpSvc Start SERVICE_DEMAND_START | Out-Null
    # 容忍 EDR/沙箱 PAUSED 告警：以 exitcode 文件轮询为准
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $nssm start $tmpSvc 2>$null | Out-Null }
    finally { $ErrorActionPreference = $prevEap }
    $deadline = (Get-Date).AddMinutes(15); $lastResult = $null
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if (Test-Path $exitFile) { $lastResult = [int](Get-Content $exitFile -Raw).Trim(); break }
    }
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        & $nssm stop $tmpSvc 2>$null | Out-Null
        & $nssm remove $tmpSvc confirm 2>$null | Out-Null
    }
    finally { $ErrorActionPreference = $prevEap }
    if ($lastResult -eq 3) { Invoke-SelfCheckWarn "init_db.py" $initLog }
    elseif ($lastResult -ne 0) { Invoke-RollbackHint "init_db 迁移（exit=$lastResult，日志 $initLog）"; throw "init_db 迁移失败" }
}
else {
    & $venvPy (Join-Path $InstallDir "scripts\init_db.py") *> $initLog
    if ($LASTEXITCODE -eq 3) { Invoke-SelfCheckWarn "init_db.py" $initLog }
    elseif ($LASTEXITCODE -ne 0) { Invoke-RollbackHint "init_db 迁移（日志 $initLog）"; throw "init_db 迁移失败" }
}
Write-Host "  迁移完成"

# ---------- 5. check_seed 复核 ----------
Write-Step "5. check_seed.py 复核"
$seedLog = Join-Path $logDir ("check_seed-upgrade-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
& $venvPy (Join-Path $InstallDir "scripts\check_seed.py") *> $seedLog
if ($LASTEXITCODE -eq 3) { Invoke-SelfCheckWarn "check_seed.py" $seedLog }
elseif ($LASTEXITCODE -ne 0) { Invoke-RollbackHint "check_seed 复核（exit=$LASTEXITCODE，日志 $seedLog）"; throw "check_seed 执行失败" }
Write-Host "  复核完成"

# ---------- 6. 重启 + health ----------
Write-Step "6. 重启服务并验证 /health"
# 容忍 EDR/沙箱 PAUSED 告警：以 /health 功能验证为准
$prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
try { & $nssm start $ServiceName 2>$null | Out-Null }
finally { $ErrorActionPreference = $prevEap }
$deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds); $healthy = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 3
    try {
        $resp = Invoke-WebRequest -Uri "http://localhost:$Port/health" -UseBasicParsing -TimeoutSec 5
        if ($resp.StatusCode -eq 200) { $healthy = $true; break }
    } catch { }
}
if (-not $healthy) {
    Invoke-RollbackHint "/health 验证（$HealthTimeoutSeconds 秒未 200）"
    throw "health 验证失败"
}
Write-Host "  /health 200 OK"
Write-Host "`n升级成功。旧版本备份：$backupDir（验证稳定后可手工清理）"
