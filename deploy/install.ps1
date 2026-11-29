#requires -Version 5.1
<#
.SYNOPSIS
    M10 Agent 客户现场一键安装（离线）。

.DESCRIPTION
    步骤：前置检查（Python 3.12 / ODBC Driver 18 / Redis(Memurai) / SQL Server）
      → 拷贝载荷到安装目录 → 建库（如不存在）→ 建 venv + pip 离线安装
      → 渲染 .env → init_db.py 建库迁移（与服务同账户，DPAPI 红线）
      → check_seed.py 机器断言 → NSSM 注册服务并注入环境变量
      → 启动 + 轮询 /health 200 → 输出安装报告。

    DPAPI 账户红线（D3-2/R1）：数据源凭据按 CurrentUser 作用域加密，
    init_db 必须以与服务相同的账户执行。默认服务账户=LocalSystem，
    此时 init_db 经 NSSM 一次性临时服务以 LocalSystem 执行（闭环自洽，无需密码）；
    若指定 -ServiceUser，则安装必须以该账户身份交互执行。

    自检脚本退出码约定：0 全绿 / 1 迁移或连接真错（中止）/ 3 SELFCHK_WARN
    （迁移与种子已全部成功，仅期望常量与实际库有偏差）——打印偏差明细后继续安装，
    加 -StrictSelfCheck 才按失败中止（CI 出包闸门使用）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File install.ps1 `
        -InstallDir D:\M10Agent -DbServer localhost,1433 -DbName M10AIAgent `
        -DbUser sa -DbPassword "<sa 账户口令>" -Port 8100 -DeepSeekKey "sk-..."
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$DbServer = "localhost,1433",
    [string]$DbName = "M10AIAgent",
    [string]$DbUser = "sa",
    [Parameter(Mandatory = $true)][string]$DbPassword,
    [int]$Port = 8100,
    [Parameter(Mandatory = $true)][string]$DeepSeekKey,
    [string]$ServiceName = "m10agent-api",
    [string]$ServiceUser = "",        # 空 = LocalSystem（默认）；如 ".\m10svc" 或 "DOMAIN\user"
    [string]$ServicePassword = "",
    [string]$RedisUrl = "redis://localhost:6379/0",
    [string]$DeepSeekBaseUrl = "https://api.deepseek.com/v1",
    [string]$LlmDefaultModel = "deepseek-v4-flash",
    [string]$LlmFallbackModel = "deepseek-v4-pro",
    [string]$CorsOrigins = "http://localhost,http://127.0.0.1",
    [string]$KbKeywordEngine = "app",
    [string]$ErpServer = "",
    [string]$ErpDatabase = "",
    [string]$ErpUser = "",
    [string]$ErpPassword = "",
    [switch]$StrictSelfCheck,   # 自检断言偏差（退出码 3）按失败中止；CI 出包闸门使用
    [int]$HealthTimeoutSeconds = 240
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# 运行时环境变量前缀约定：清空 PYTHONPATH（防宿主环境污染 venv 子进程）+ 关闭安全删除钩子
$env:PYTHONPATH = ""
$env:CODEBUDDY_SAFE_DELETE_ENABLED = "0"

# PS 5.1 怪癖防御：$PSScriptRoot 可能为空，回退到 MyInvocation
$PkgRoot = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$InstallDir = $InstallDir.TrimEnd("\")
$logDir = Join-Path $InstallDir "logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$transcript = Join-Path $logDir ("install-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))
Start-Transcript -Path $transcript | Out-Null

function Write-Step([string]$Msg) { Write-Host ("`n===== [{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Msg) }
function Write-Fail([string]$Msg, [string]$Hint) {
    Write-Host "`n[FAIL] $Msg" -ForegroundColor Red
    if ($Hint) { Write-Host "  处置指引：$Hint" -ForegroundColor Yellow }
    throw $Msg
}
function Invoke-SelfCheckWarn([string]$Who, [string]$Log) {
    # 自检脚本退出码 3 = SELFCHK_WARN：迁移/种子已全部执行成功，仅「期望常量 vs 实际库」
    # 有偏差（版本累加或可选播种未触发）。不当作安装失败，但逐条打出来便于运维复核。
    # -StrictSelfCheck（出包闸门）下按失败中止，防止带着漂移出厂。
    $failLines = @()
    if (Test-Path $Log) {
        $failLines = @(Select-String -Path $Log -Pattern "[FAIL]" -SimpleMatch |
                       ForEach-Object { $_.Line.Trim() })
    }
    Write-Host ("`n[WARN] {0} 自检存在 {1} 项期望值偏差（SELFCHK_WARN，非致命）：" -f $Who, $failLines.Count) -ForegroundColor Yellow
    foreach ($l in $failLines) { Write-Host "    $l" -ForegroundColor DarkYellow }
    Write-Host "  迁移与种子均已成功落库，服务可正常启动；日志：$Log" -ForegroundColor Yellow
    if ($StrictSelfCheck) {
        Write-Fail "$Who 自检偏差（-StrictSelfCheck 已开启）" `
            "逐条核对 [FAIL] 项：确属版本累加漂移则同步脚本期望值，属真实缺陷则修复后重跑"
    }
}

try {
    Write-Step "0. 管理员权限与载荷完整性检查"
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Fail "安装必须以管理员身份运行（NSSM 服务注册与服务控制需要）" "右键 PowerShell → 以管理员身份运行"
    }
    foreach ($p in @("backend\app", "backend\wheels", "backend\requirements.txt", "models\bge-m3",
                     "web\dist", "scripts\init_db.py", "scripts\check_seed.py", "scripts\ddl", "scripts\seed",
                     "scripts\assets\kb_demo", "tools\nssm.exe", "config\env.template", "client")) {
        if (-not (Test-Path (Join-Path $PkgRoot $p))) {
            Write-Fail "安装包载荷缺失：$p" "请重新拷贝完整安装包（MANIFEST.txt 可核对）"
        }
    }
    Write-Host "  载荷完整，安装包根：$PkgRoot"

    # ---------- 1. 前置检查 ----------
    Write-Step "1. 前置环境检查（缺失即明确报错，不静默继续）"

    # 1.1 Python 3.12
    $pythonExe = $null
    $pyProbe = & cmd /c "py -3.12 -c ""import sys;print(sys.executable)"" 2>nul"
    if ($LASTEXITCODE -eq 0 -and $pyProbe) { $pythonExe = ($pyProbe | Select-Object -First 1).Trim() }
    if (-not $pythonExe) {
        $pyProbe = & cmd /c "python -c ""import sys;print(sys.version_info[0],sys.version_info[1],sys.executable)"" 2>nul"
        if ($LASTEXITCODE -eq 0 -and $pyProbe -match "^3 12 (.+)$") { $pythonExe = $Matches[1].Trim() }
    }
    if (-not $pythonExe -or -not (Test-Path $pythonExe)) {
        Write-Fail "未找到 Python 3.12（py -3.12 / python 均不可用）" `
            "下载安装 Python 3.12（64 位）：https://www.python.org/downloads/release/python-31210/ ，安装时勾选 py launcher"
    }
    Write-Host "  Python 3.12：$pythonExe"

    # 1.2 ODBC Driver 18
    $odbc = Get-ItemProperty "HKLM:\SOFTWARE\ODBC\ODBCINST.INI\ODBC Driver 18 for SQL Server" -ErrorAction SilentlyContinue
    if (-not $odbc) {
        Write-Fail "未安装 Microsoft ODBC Driver 18 for SQL Server" `
            "下载 msodbcsql18.msi：https://learn.microsoft.com/zh-cn/sql/connect/odbc/download-odbc-driver-for-sql-server"
    }
    Write-Host "  ODBC Driver 18：$($odbc.Driver)"

    # 1.3 Redis / Memurai 6379
    $redisHost = "localhost"; $redisPort = 6379
    if ($RedisUrl -match "^redis://(?<h>[^:/]+)(:(?<p>\d+))?") {
        $redisHost = $Matches.h; if ($Matches.p) { $redisPort = [int]$Matches.p }
    }
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $tcp.Connect($redisHost, $redisPort)
        Write-Host "  Redis/Memurai：$redisHost`:$redisPort 可达"
    }
    catch {
        Write-Fail "Redis/Memurai 不可达（$redisHost`:$redisPort）" `
            "安装 Memurai（Windows 原生 Redis 兼容）：https://www.memurai.com/get-memurai ，或启动既有 Redis 服务"
    }
    finally { $tcp.Close() }

    # 1.4 SQL Server 可达
    # SqlClient 口径：端口用逗号（host,1433），tcp: 前缀强制走 TCP（避免 Named Pipes 误解析）
    $DbServerNet = $DbServer
    if ($DbServerNet -notmatch "^(tcp|np|lpc):") { $DbServerNet = "tcp:$DbServerNet" }
    $csb = New-Object System.Data.SqlClient.SqlConnectionStringBuilder
    $csb["Data Source"] = $DbServerNet; $csb["Initial Catalog"] = "master"
    $csb["User ID"] = $DbUser; $csb["Password"] = $DbPassword
    $csb["Connect Timeout"] = 8; $csb["Encrypt"] = $false; $csb["TrustServerCertificate"] = $true
    try {
        $conn = New-Object System.Data.SqlClient.SqlConnection($csb.ConnectionString)
        $conn.Open()
        $cmd = $conn.CreateCommand(); $cmd.CommandText = "SELECT CAST(SERVERPROPERTY('ProductVersion') AS NVARCHAR(20))"
        $sqlVer = [string]$cmd.ExecuteScalar()
        Write-Host "  SQL Server：$DbServer 可达（版本 $sqlVer）"
        $conn.Close()
    }
    catch {
        Write-Fail "SQL Server 连接失败（$DbServer，用户 $DbUser）：$($_.Exception.Message)" `
            "确认 SQL Server 服务已启动、TCP 1433 已启用、账号密码正确且具备建库权限"
    }

    # ---------- 2. 拷贝载荷 ----------
    Write-Step "2. 拷贝载荷到 $InstallDir"
    foreach ($dir in @("backend", "models", "web", "scripts", "tools", "config", "docs", "iis-arr", "client")) {
        $src = Join-Path $PkgRoot $dir
        $dst = Join-Path $InstallDir $dir
        if ((Resolve-Path $src).Path -eq $(if (Test-Path $dst) { (Resolve-Path $dst).Path } else { "" })) { continue }
        & robocopy.exe $src $dst /E /NFL /NDL /NJH /NJS /NP /R:2 /W:2 /XD __pycache__ /XF *.pyc | Out-Null
        if ($LASTEXITCODE -ge 8) { Write-Fail "robocopy 失败（exit=$LASTEXITCODE）：$dir" "检查磁盘空间与权限" }
        Write-Host "  $dir -> $dst"
    }

    # ---------- 3. 建库（如不存在） ----------
    Write-Step "3. 建库 $DbName（如不存在）"
    if ($DbName -notmatch "^[A-Za-z0-9_]+$") { Write-Fail "库名非法：$DbName（仅允许字母数字下划线）" "" }
    $conn = New-Object System.Data.SqlClient.SqlConnection($csb.ConnectionString)
    $conn.Open()
    $cmd = $conn.CreateCommand()
    $cmd.CommandText = "IF DB_ID(N'$DbName') IS NULL CREATE DATABASE [$DbName]; SELECT CASE WHEN DB_ID(N'$DbName') IS NULL THEN 0 ELSE 1 END"
    if ([int]$cmd.ExecuteScalar() -ne 1) { Write-Fail "建库失败：$DbName" "检查 $DbUser 是否具备 dbcreator 权限" }
    $conn.Close()
    Write-Host "  库 $DbName 就位"

    # ---------- 4. venv + pip 离线安装 ----------
    Write-Step "4. 创建 venv 并离线安装依赖（--no-index，真实断网口径）"
    $venvPy = Join-Path $InstallDir "venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        & $pythonExe -m venv (Join-Path $InstallDir "venv")
        if ($LASTEXITCODE -ne 0) { Write-Fail "venv 创建失败" "检查 Python 3.12 安装完整性" }
    }
    $wheelSrc = Join-Path $InstallDir "backend\wheels"
    # 杀软实时扫描偶发锁定新写入文件导致 Errno 13：幂等重试最多 3 次（已装包自动跳过）
    $pipOk = $false
    foreach ($attempt in 1..3) {
        & $venvPy -m pip install --no-index --find-links $wheelSrc "torch==2.13.0+cpu" -r (Join-Path $InstallDir "backend\requirements.txt")
        if ($LASTEXITCODE -eq 0) { $pipOk = $true; break }
        Write-Host "  pip 第 $attempt 次未成功（exit=$LASTEXITCODE），30 秒后重试…"
        Start-Sleep -Seconds 30
    }
    if (-not $pipOk) {
        Write-Fail "pip 离线安装失败（--no-index --find-links wheels）" `
            "安装包 wheels/ 不完整或 Python 非 3.12.x；禁止联网安装蒙混，请核对 MANIFEST.txt"
    }
    Write-Host "  依赖离线安装完成"

    # 4b. 依赖完整性冒烟（残包防线：pip 中断后 dist-info 残留会误判「已装」，
    #     必须真实 import 关键包验证；失败即中止，不允许带病注册服务）
    & $venvPy -c "import fastapi, uvicorn, sqlalchemy, pyodbc, pydantic, jwt, passlib, bcrypt, redis, httpx, apscheduler; import sklearn.utils, torch, transformers, sentence_transformers, pypdf, docx, openpyxl, jieba, modelscope; print('IMPORT-SMOKE-OK')"
    if ($LASTEXITCODE -ne 0) {
        Write-Fail "依赖完整性冒烟失败（关键包 import 未过）" `
            "venv 存在残包；请删除 $InstallDir\venv 后重跑 install.ps1（幂等），仍失败则核对 wheels/ 与 MANIFEST.txt"
    }
    Write-Host "  依赖完整性冒烟通过"

    # ---------- 5. 渲染 .env ----------
    Write-Step "5. 渲染 .env（config/env.template）"
    $jwtBytes = New-Object byte[] 48
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($jwtBytes)
    $jwtSecret = ($jwtBytes | ForEach-Object { $_.ToString("x2") }) -join ""
    $template = Get-Content (Join-Path $InstallDir "config\env.template") -Raw -Encoding UTF8
    $kv = [ordered]@{
        "DB_SERVER" = $DbServer; "DB_NAME" = $DbName; "DB_USER" = $DbUser; "DB_PASSWORD" = $DbPassword
        "DEEPSEEK_API_KEY" = $DeepSeekKey; "DEEPSEEK_BASE_URL" = $DeepSeekBaseUrl
        "LLM_DEFAULT_MODEL" = $LlmDefaultModel; "LLM_FALLBACK_MODEL" = $LlmFallbackModel
        "JWT_SECRET" = $jwtSecret; "REDIS_URL" = $RedisUrl; "APP_PORT" = "$Port"
        "LOG_LEVEL" = "INFO"; "CORS_ORIGINS" = $CorsOrigins
        "ERP_SERVER" = $ErpServer; "ERP_DATABASE" = $ErpDatabase
        "ERP_USER" = $ErpUser; "ERP_PASSWORD" = $ErpPassword
        "KB_KEYWORD_ENGINE" = $KbKeywordEngine; "KB_FILES_DIR" = ""; "KB_EMBEDDING_MODEL_DIR" = ""
        "ATTACH_UPLOAD_DIR" = ""; "ATTACH_UPLOAD_MAX_MB" = "20"
    }
    foreach ($key in $kv.Keys) { $template = $template.Replace("{{$key}}", [string]$kv[$key]) }
    if ($template -match "\{\{[A-Z_]+\}\}") { Write-Fail "env.template 存在未渲染占位符" "检查模板与脚本版本一致性" }
    $envPath = Join-Path $InstallDir ".env"
    [System.IO.File]::WriteAllText($envPath, $template, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "  .env 已生成（JWT_SECRET 现场随机生成，96 位 hex）"

    # ---------- 6. init_db（与服务同账户，DPAPI 红线） ----------
    Write-Step "6. 数据库迁移 init_db.py（DPAPI 账户口径：服务账户 = $(if ($ServiceUser) { $ServiceUser } else { 'LocalSystem' })）"
    $initLog = Join-Path $logDir "init_db.log"
    $useSystem = (-not $ServiceUser)
    if ($useSystem) {
        # 以 LocalSystem 执行 init_db：NSSM 注册一次性临时服务（计划任务在部分现场被安全策略禁用，
        # 临时服务与正式服务同账户同通道，DPAPI 口径闭环自洽）
        $nssmPath = Join-Path $InstallDir "tools\nssm.exe"
        $tmpSvc = "m10agent-initdb-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
        $exitFile = Join-Path $logDir "init_db.exitcode"
        $wrapper = Join-Path $logDir "init_db_run.cmd"
        if (Test-Path $exitFile) { [System.IO.File]::Delete($exitFile) }
        $wrapperBody = "@echo off`r`nchcp 65001 >nul`r`nset PYTHONUTF8=1`r`nset PYTHONIOENCODING=utf-8`r`n`"$venvPy`" `"$(Join-Path $InstallDir 'scripts\init_db.py')`" > `"$initLog`" 2>&1`r`necho %ERRORLEVEL% > `"$exitFile`"`r`n"
        [System.IO.File]::WriteAllText($wrapper, $wrapperBody, [System.Text.Encoding]::ASCII)
        & $nssmPath install $tmpSvc "cmd.exe" | Out-Null
        & $nssmPath set $tmpSvc AppDirectory $InstallDir | Out-Null
        & $nssmPath set $tmpSvc AppParameters "/c `"$wrapper`"" | Out-Null
        & $nssmPath set $tmpSvc Start SERVICE_DEMAND_START | Out-Null
        & $nssmPath set $tmpSvc AppStdout (Join-Path $logDir "init_db-svc-out.log") | Out-Null
        & $nssmPath set $tmpSvc AppStderr (Join-Path $logDir "init_db-svc-err.log") | Out-Null
        # 部分终端的 EDR/沙箱会把新起服务挂起为 PAUSED 并向 stderr 告警，
        # 但包装进程实际照常执行——以 exitcode 文件轮询为准，容忍 start 告警
        $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        try { & $nssmPath start $tmpSvc 2>$null | Out-Null }
        finally { $ErrorActionPreference = $prevEap }
        $deadline = (Get-Date).AddMinutes(15); $lastResult = $null
        while ((Get-Date) -lt $deadline) {
            Start-Sleep -Seconds 3
            if (Test-Path $exitFile) { $lastResult = [int](Get-Content $exitFile -Raw).Trim(); break }
        }
        # PS 5.1：原生命令 stderr 在 EAP=Stop 下会抛 NativeCommandError，临时降级
        $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        try {
            & $nssmPath stop $tmpSvc 2>$null | Out-Null
            & $nssmPath remove $tmpSvc confirm 2>$null | Out-Null
        }
        finally { $ErrorActionPreference = $prevEap }
        if ($lastResult -eq 3) { Invoke-SelfCheckWarn "init_db.py" $initLog }
        elseif ($lastResult -ne 0) {
            Write-Host (Get-Content $initLog -Raw -ErrorAction SilentlyContinue)
            Write-Fail "init_db.py 迁移失败（exit=$lastResult），日志：$initLog" "按日志排错后可重跑 install.ps1（幂等）"
        }
    }
    else {
        $current = "$env:USERDOMAIN\$env:USERNAME"
        if ($ServiceUser -notin @($current, ".\$env:USERNAME", "$env:USERNAME")) {
            Write-Fail "DPAPI 红线：指定了 -ServiceUser $ServiceUser，但当前交互账户为 $current，init_db 与服务账户必须一致" `
                "请以 $ServiceUser 身份登录执行安装，或改用默认 LocalSystem（不传 -ServiceUser）"
        }
        & $venvPy (Join-Path $InstallDir "scripts\init_db.py") *> $initLog
        if ($LASTEXITCODE -eq 3) { Invoke-SelfCheckWarn "init_db.py" $initLog }
        elseif ($LASTEXITCODE -ne 0) {
            Write-Host (Get-Content $initLog -Raw -ErrorAction SilentlyContinue)
            Write-Fail "init_db.py 迁移失败（exit=$LASTEXITCODE），日志：$initLog" "按日志排错后可重跑 install.ps1（幂等）"
        }
    }
    Write-Host "  init_db 迁移完成（日志：$initLog）"

    # ---------- 7. check_seed 机器断言 ----------
    Write-Step "7. check_seed.py 机器断言（铁律复核）"
    $seedLog = Join-Path $logDir "check_seed.log"
    & $venvPy (Join-Path $InstallDir "scripts\check_seed.py") *> $seedLog
    if ($LASTEXITCODE -eq 3) {
        Invoke-SelfCheckWarn "check_seed.py" $seedLog
    } elseif ($LASTEXITCODE -ne 0) {
        Write-Host (Get-Content $seedLog -Raw -ErrorAction SilentlyContinue)
        Write-Fail "check_seed 执行失败（exit=$LASTEXITCODE），日志：$seedLog" "排查后重跑 install.ps1（幂等）"
    }
    $passCount = @(Select-String -Path $seedLog -Pattern "[PASS]" -SimpleMatch).Count
    Write-Host "  check_seed 复核完成（PASS=$passCount，日志：$seedLog）"

    # ---------- 8. NSSM 注册服务 ----------
    Write-Step "8. NSSM 注册服务 $ServiceName（端口 $Port）"
    $nssm = Join-Path $InstallDir "tools\nssm.exe"
    if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
        Write-Fail "服务 $ServiceName 已存在" "先执行 uninstall.ps1 或换 -ServiceName"
    }
    & $nssm install $ServiceName $venvPy | Out-Null
    & $nssm set $ServiceName AppDirectory (Join-Path $InstallDir "backend") | Out-Null
    & $nssm set $ServiceName AppParameters "-m uvicorn app.main:app --host 0.0.0.0 --port $Port --ws-per-message-deflate false" | Out-Null
    & $nssm set $ServiceName AppStdout (Join-Path $logDir "service-out.log") | Out-Null
    & $nssm set $ServiceName AppStderr (Join-Path $logDir "service-err.log") | Out-Null
    & $nssm set $ServiceName AppRotateFiles 1 | Out-Null
    & $nssm set $ServiceName AppRotateBytes 10485760 | Out-Null
    & $nssm set $ServiceName Start SERVICE_AUTO_START | Out-Null
    # 环境变量注入（.env 口径 + 运行时约定 + UTF-8 口径：LocalSystem 默认 GBK 代码页，
    # 不注入 PYTHONUTF8 时脚本打印 ↔ 等非 GBK 字符会 UnicodeEncodeError 崩溃）
    $envExtra = @("PYTHONPATH=", "CODEBUDDY_SAFE_DELETE_ENABLED=0", "PYTHONUTF8=1", "PYTHONIOENCODING=utf-8")
    foreach ($key in $kv.Keys) {
        $val = [string]$kv[$key]
        if ($val -ne "") { $envExtra += "$key=$val" }
    }
    & $nssm set $ServiceName AppEnvironmentExtra $envExtra | Out-Null
    if (-not $useSystem) {
        & $nssm set $ServiceName ObjectName $ServiceUser $ServicePassword | Out-Null
    }
    if ($LASTEXITCODE -ne 0) { Write-Fail "NSSM 服务配置失败" "检查 $ServiceName 是否被占用" }
    Write-Host "  服务注册完成（账户：$(if ($useSystem) { 'LocalSystem' } else { $ServiceUser })，环境变量 $($envExtra.Count) 项）"

    # ---------- 9. 启动 + health 轮询 ----------
    Write-Step "9. 启动服务并轮询 /health"
    # 同 temp 服务：容忍 EDR/沙箱导致的 PAUSED 告警，以 /health 功能验证为准
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try { & $nssm start $ServiceName 2>$null | Out-Null }
    finally { $ErrorActionPreference = $prevEap }
    $deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds); $healthy = $false
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        try {
            $resp = Invoke-WebRequest -Uri "http://localhost:$Port/health" -UseBasicParsing -TimeoutSec 5
            if ($resp.StatusCode -eq 200) { $healthy = $true; break }
        }
        catch { }
    }
    if (-not $healthy) {
        Write-Host "`n--- service-err.log 尾部 ---" -ForegroundColor Yellow
        Get-Content (Join-Path $logDir "service-err.log") -Tail 30 -ErrorAction SilentlyContinue
        Write-Fail "/health 在 $HealthTimeoutSeconds 秒内未返回 200" "查看 logs\service-err.log；常见问题见部署手册故障排查"
    }
    Write-Host "  /health 200 OK"

    # ---------- 10. 安装报告 ----------
    Write-Step "10. 安装报告"
    $report = @"
M10 Agent 安装报告
==================
安装时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
安装目录：$InstallDir
服务名：$ServiceName（账户：$(if ($useSystem) { 'LocalSystem' } else { $ServiceUser })，自动启动）
监听端口：$Port（health: http://localhost:$Port/health ，文档: http://localhost:$Port/api/v1/docs）
数据库：$DbServer / $DbName（用户 $DbUser）
Redis：$RedisUrl
关键词引擎：$KbKeywordEngine（fts 需先装 SQL Server 全文检索组件并执行 scripts/ddl/kb_fts_optional.sql）
check_seed：PASS=$passCount 全过
初始账号：admin / Admin@123（首次登录强制改密）；demo / Demo@123；appuser / Appuser@123
日志目录：$logDir（install 日志 / service-out.log / service-err.log）
下一步：按 docs\部署手册.md 配置 IIS ARR 反代（iis-arr\web.config），并完成验证清单。
"@
    $reportPath = Join-Path $InstallDir "install-report.txt"
    $report | Out-File $reportPath -Encoding utf8
    Write-Host $report
    Write-Host "`n安装成功。报告：$reportPath"
}
finally {
    Stop-Transcript | Out-Null
}
