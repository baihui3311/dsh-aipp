#requires -Version 5.1
<#
.SYNOPSIS
    M10 Agent 离线安装包组装脚本（方案 B：ARR 离线部署包）。

.DESCRIPTION
    把第一期平台能力组装为「客户现场可交付」的离线安装包：
      deploy/output/M10Agent-Package/
        backend/app/            后端 FastAPI 源码（不含 __pycache__/tests）
        backend/requirements.txt
        backend/wheels/         离线 pip 安装源（--no-index --find-links）
        models/bge-m3/          嵌入模型（sentence-transformers 本地加载）
        web/dist/               前端构建产物（IIS 静态托管 / 后端 CS 直连托管）
        client/                 桌面客户端安装包（CS 架构，Electron 自含运行时）
        scripts/ddl/ scripts/seed/ scripts/assets/kb_demo/
        scripts/init_db.py scripts/check_seed.py
        tools/nssm.exe          服务托管器
        config/env.template     环境配置模板
        iis-arr/                IIS ARR 反代模板与说明
        docs/部署手册.md
        docs/新建对话三栏与消息流布局说明.md
        install.ps1 / uninstall.ps1 / upgrade.ps1
        MANIFEST.txt            文件清单（文件数 + 总大小）

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy/build_package.ps1
#>
[CmdletBinding()]
param(
    [string]$RepoRoot = "",
    [string]$OutputDir = "",
    [string]$NssmSource = "C:\Tools\nssm\nssm.exe",
    [string]$PackageName = "M10Agent-Package"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# PS 5.1 怪癖：#requires + 注释帮助组合下 $PSScriptRoot 在 param 默认值里可能为空，改在脚本体解析
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
if (-not $RepoRoot)  { $RepoRoot  = Split-Path -Parent $ScriptDir }
if (-not $OutputDir) { $OutputDir = Join-Path $ScriptDir "output" }

function Write-Step([string]$Message) {
    Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Message)
}

# robocopy 退出码 0~7 均为成功（>=8 才是失败），封装为幂等拷贝
function Invoke-Robocopy {
    param(
        [string]$Source,
        [string]$Dest,
        [string[]]$Files,
        [string[]]$ExcludeDirs,
        [string[]]$ExcludeFiles
    )
    $args = @($Source, $Dest, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/R:2", "/W:2")
    if ($Files)        { $args = @($Source, $Dest) + $Files + @("/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/R:2", "/W:2") }
    if ($ExcludeDirs)  { $args += @("/XD") + $ExcludeDirs }
    if ($ExcludeFiles) { $args += @("/XF") + $ExcludeFiles }
    & robocopy.exe @args | Out-Null
    if ($LASTEXITCODE -ge 8) {
        throw "robocopy 失败（exit=$LASTEXITCODE）：$Source -> $Dest"
    }
}

# ---------- 0. 源物料核查 ----------
Write-Step "核查源物料…"
$required = @(
    (Join-Path $RepoRoot "backend\app\main.py"),
    (Join-Path $RepoRoot "backend\requirements.txt"),
    (Join-Path $RepoRoot "backend\wheels"),
    (Join-Path $RepoRoot "models\bge-m3"),
    (Join-Path $RepoRoot "web\dist\index.html"),
    (Join-Path $RepoRoot "scripts\ddl\001_core_ddl.sql"),
    (Join-Path $RepoRoot "scripts\ddl\007_kb_ddl.sql"),
    (Join-Path $RepoRoot "scripts\ddl\009_iter10_ddl.sql"),
    (Join-Path $RepoRoot "scripts\seed\001_core_seed.sql"),
    (Join-Path $RepoRoot "scripts\seed\007_kb_seed.sql"),
    (Join-Path $RepoRoot "scripts\seed\009_iter10_seed.sql"),
    (Join-Path $RepoRoot "scripts\assets\kb_demo\平台使用说明.docx"),
    (Join-Path $RepoRoot "scripts\assets\skills\iter10-demo-skill\SKILL.md"),
    (Join-Path $RepoRoot "scripts\init_db.py"),
    (Join-Path $RepoRoot "scripts\check_seed.py"),
    (Join-Path $RepoRoot "scripts\selfcheck_spec.py"),
    (Join-Path $RepoRoot "scripts\precheck_009_skill.py"),
    $NssmSource,
    (Join-Path $RepoRoot "deploy\config\env.template"),
    (Join-Path $RepoRoot "deploy\install.ps1"),
    (Join-Path $RepoRoot "deploy\uninstall.ps1"),
    (Join-Path $RepoRoot "deploy\upgrade.ps1"),
    (Join-Path $RepoRoot "deploy\iis-arr\web.config"),
    (Join-Path $RepoRoot "deploy\iis-arr\README.md"),
    (Join-Path $RepoRoot "docs\部署手册.md")
)
foreach ($p in $required) {
    if (-not (Test-Path $p)) { throw "源物料缺失：$p" }
}

# 桌面客户端（CS）：desktop/ 下先 npm run dist 产出安装包，再组离线包
$clientRelease = Join-Path $RepoRoot "desktop\release"
$clientSetup = Get-ChildItem $clientRelease -Filter "M10Agent-Client-Setup-*.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$clientPortable = Get-ChildItem $clientRelease -Filter "M10Agent-Client-Portable-*.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $clientSetup) {
    throw "桌面客户端未构建：desktop\release 下缺少 M10Agent-Client-Setup-*.exe（先在 desktop/ 下执行 npm install 与 npm run dist）"
}

# 离线安装源完整性核查：wheels 必须能覆盖 requirements.txt 全部直选包
$wheelDir = Join-Path $RepoRoot "backend\wheels"
$wheelNames = Get-ChildItem $wheelDir -Filter *.whl | ForEach-Object Name
$mustHave = @("fastapi", "uvicorn", "sqlalchemy", "pyodbc", "pydantic", "pydantic_settings",
              "PyJWT", "passlib", "bcrypt", "redis", "httpx", "apscheduler",
              "torch", "sentence_transformers", "transformers", "tokenizers", "safetensors",
              "numpy", "huggingface_hub", "scikit_learn", "scipy", "modelscope",
              "pypdf", "python_docx", "openpyxl", "jieba", "python_multipart",
              "faster_whisper", "av", "ctranslate2", "onnxruntime")
$missing = @()
foreach ($pkg in $mustHave) {
    $hit = $wheelNames | Where-Object { $_ -match "^$([regex]::Escape($pkg))[-_0-9]" }
    if (-not $hit) { $missing += $pkg }
}
if ($missing) {
    throw "wheels/ 离线安装源不完整，缺少：$($missing -join ', ')。请先按部署手册「物料补齐」节补齐。"
}
Write-Step "wheels 核查通过（$($wheelNames.Count) 个 .whl）"

# ---------- 1. 重建输出目录 ----------
$pkg = Join-Path $OutputDir $PackageName
if (Test-Path $pkg) {
    Write-Step "清理旧包：$pkg"
    [System.IO.Directory]::Delete($pkg, $true)
}
New-Item -ItemType Directory -Path $pkg -Force | Out-Null

$xdCommon = @("__pycache__", "tests", "logs", ".git", ".pytest_cache", "node_modules", ".mypy_cache")
$xfCommon = @("*.pyc", "*.pyo", ".DS_Store", "Thumbs.db")

# ---------- 2. 拷贝各组成部分 ----------
Write-Step "拷贝 backend/app 源码…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "backend\app") -Dest (Join-Path $pkg "backend\app") `
    -ExcludeDirs $xdCommon -ExcludeFiles $xfCommon

Write-Step "拷贝 requirements.txt 与 wheels…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "backend") -Dest (Join-Path $pkg "backend") `
    -Files @("requirements.txt")
Invoke-Robocopy -Source (Join-Path $RepoRoot "backend\wheels") -Dest (Join-Path $pkg "backend\wheels")

Write-Step "拷贝嵌入模型 models/bge-m3（约 4.3GB，耗时较长）…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "models\bge-m3") -Dest (Join-Path $pkg "models\bge-m3") `
    -ExcludeDirs $xdCommon

Write-Step "拷贝前端产物 web/dist…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "web\dist") -Dest (Join-Path $pkg "web\dist")

Write-Step "拷贝桌面客户端安装包（CS，直连后端免 IIS）…"
New-Item -ItemType Directory -Path (Join-Path $pkg "client") -Force | Out-Null
Copy-Item $clientSetup.FullName -Destination (Join-Path $pkg "client")
if ($clientPortable) { Copy-Item $clientPortable.FullName -Destination (Join-Path $pkg "client") }

Write-Step "拷贝数据库脚本（ddl/seed/init_db/check_seed/演示文档）…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "scripts\ddl") -Dest (Join-Path $pkg "scripts\ddl")
Invoke-Robocopy -Source (Join-Path $RepoRoot "scripts\seed") -Dest (Join-Path $pkg "scripts\seed")
Invoke-Robocopy -Source (Join-Path $RepoRoot "scripts\assets\kb_demo") -Dest (Join-Path $pkg "scripts\assets\kb_demo")
Invoke-Robocopy -Source (Join-Path $RepoRoot "scripts\assets\skills") -Dest (Join-Path $pkg "scripts\assets\skills")
Invoke-Robocopy -Source (Join-Path $RepoRoot "scripts") -Dest (Join-Path $pkg "scripts") `
    -Files @("init_db.py", "check_seed.py", "selfcheck_spec.py", "precheck_009_skill.py")

Write-Step "拷贝 NSSM…"
Invoke-Robocopy -Source (Split-Path -Parent $NssmSource) -Dest (Join-Path $pkg "tools") `
    -Files @((Split-Path -Leaf $NssmSource))

Write-Step "拷贝配置模板 / 安装脚本 / IIS ARR 模板 / 部署手册…"
Invoke-Robocopy -Source (Join-Path $RepoRoot "deploy\config") -Dest (Join-Path $pkg "config")
Invoke-Robocopy -Source (Join-Path $RepoRoot "deploy") -Dest $pkg `
    -Files @("install.ps1", "uninstall.ps1", "upgrade.ps1")
Invoke-Robocopy -Source (Join-Path $RepoRoot "deploy\iis-arr") -Dest (Join-Path $pkg "iis-arr")
Invoke-Robocopy -Source (Join-Path $RepoRoot "docs") -Dest (Join-Path $pkg "docs") `
    -Files @("部署手册.md", "新建对话三栏与消息流布局说明.md")

# ---------- 3. 生成 MANIFEST.txt ----------
Write-Step "生成 MANIFEST.txt…"
$files = Get-ChildItem $pkg -Recurse -File
$totalBytes = ($files | Measure-Object Length -Sum).Sum
$totalMB = [math]::Round($totalBytes / 1MB, 1)
$totalGB = [math]::Round($totalBytes / 1GB, 2)

$lines = @()
$lines += "M10 Agent 离线安装包清单（MANIFEST）"
$lines += "生成时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
$lines += "文件总数：$($files.Count)"
$lines += "总大小：$totalBytes 字节（$totalMB MB / $totalGB GB）"
$lines += ""
$lines += "== 分目录统计 =="
$groups = $files | Group-Object { ($_.FullName.Substring($pkg.Length + 1) -split "\\")[0] } | Sort-Object Name
foreach ($g in $groups) {
    $sumMB = [math]::Round((($g.Group | Measure-Object Length -Sum).Sum) / 1MB, 1)
    $lines += ("{0,-12} {1,6} 个文件  {2,10} MB" -f $g.Name, $g.Count, $sumMB)
}
$lines += ""
$lines += "== 关键物料核验 =="
$lines += ("backend/wheels 离线包：{0} 个" -f ($files | Where-Object { $_.FullName -like "*\backend\wheels\*.whl" }).Count)
$lines += ("models/bge-m3 文件数：{0}" -f ($files | Where-Object { $_.FullName -like "*\models\bge-m3\*" }).Count)
$lines += ("scripts/ddl 脚本数：{0}" -f ($files | Where-Object { $_.FullName -like "*\scripts\ddl\*.sql" }).Count)
$lines += ("scripts/seed 脚本数：{0}" -f ($files | Where-Object { $_.FullName -like "*\scripts\seed\*.sql" }).Count)
$lines += ("client 桌面客户端安装包：{0} 个" -f ($files | Where-Object { $_.FullName -like "*\client\M10Agent-Client-*.exe" }).Count)
$manifestPath = Join-Path $pkg "MANIFEST.txt"
$lines | Out-File -FilePath $manifestPath -Encoding utf8

Write-Step "完成：$pkg（$($files.Count) 个文件，$totalMB MB）"
Write-Host ""
Write-Host "下一步（客户现场）："
Write-Host "  1) 将整个 $PackageName 目录拷贝到目标服务器"
Write-Host "  2) 以管理员身份执行： powershell -ExecutionPolicy Bypass -File install.ps1 -InstallDir D:\M10Agent -DbServer <host,1433> -DbName M10AIAgent -DbUser sa -DbPassword <pwd> -Port 8100 -DeepSeekKey <sk-...>"
Write-Host "  3) 用户机安装桌面客户端（CS）：把 client\ 下的 M10Agent-Client-Setup-*.exe 发给用户安装，首启填服务器地址 http://<服务器IP>:8100"
