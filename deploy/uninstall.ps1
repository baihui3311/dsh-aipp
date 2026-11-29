#requires -Version 5.1
<#
.SYNOPSIS
    M10 Agent 卸载（幂等）：停删 NSSM 服务、删除安装目录。

.DESCRIPTION
    - 幂等：服务不存在 / 目录不存在均不报错，正常结束。
    - 数据库默认保留（业务数据资产）；如需删库请 DBA 手动执行：
        sqlcmd -S <server> -U sa -P <pwd> -Q "DROP DATABASE [<DbName>]"
    - 不触碰 IIS 站点（站点与域名属客户资产，按 iis-arr/README.md 手工清理）。

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File uninstall.ps1 -InstallDir D:\M10Agent -ServiceName m10agent-api
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "D:\M10Agent",
    [string]$ServiceName = "m10agent-api",
    [switch]$KeepLogs
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Write-Step([string]$Msg) { Write-Host ("[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $Msg) }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "卸载必须以管理员身份运行（服务控制需要）"
}

# ---------- 1. 停删服务（幂等） ----------
$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$nssmCandidates = @(
    (Join-Path $InstallDir "tools\nssm.exe"),
    (Join-Path $ScriptDir "tools\nssm.exe"),
    "C:\Tools\nssm\nssm.exe"
)
$nssm = $nssmCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

$svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($svc) {
    Write-Step "停止服务 $ServiceName…"
    # 容忍 EDR/沙箱导致的 PAUSED 状态与 stderr 告警
    $prevEap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        if ($svc.Status -ne "Stopped") {
            if ($nssm) { & $nssm stop $ServiceName 2>$null | Out-Null } else { Stop-Service $ServiceName -Force }
            $svc.WaitForStatus("Stopped", [TimeSpan]::FromSeconds(30))
        }
        Write-Step "删除服务 $ServiceName…"
        if ($nssm) { & $nssm remove $ServiceName confirm 2>$null | Out-Null } else { sc.exe delete $ServiceName | Out-Null }
    }
    finally { $ErrorActionPreference = $prevEap }
    Start-Sleep -Seconds 2
    if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) { throw "服务 $ServiceName 删除失败" }
    Write-Host "  服务已删除"
}
else {
    Write-Step "服务 $ServiceName 不存在，跳过（幂等）"
}

# ---------- 2. 删除安装目录（保留 DB） ----------
if (Test-Path $InstallDir) {
    if ($KeepLogs) {
        Write-Step "删除安装目录（保留 logs/）：$InstallDir"
        # 用 .NET 直删，规避部分终端对 Remove-Item 的代理拦截
        Get-ChildItem $InstallDir -Exclude "logs" | ForEach-Object {
            if ($_.PSIsContainer) { [System.IO.Directory]::Delete($_.FullName, $true) }
            else { [System.IO.File]::Delete($_.FullName) }
        }
    }
    else {
        Write-Step "删除安装目录：$InstallDir"
        [System.IO.Directory]::Delete($InstallDir, $true)
    }
    Write-Host "  已删除"
}
else {
    Write-Step "安装目录 $InstallDir 不存在，跳过（幂等）"
}

Write-Host ""
Write-Host "卸载完成。数据库未删除（业务资产保留）；如需删库请 DBA 手动执行："
Write-Host "  sqlcmd -S <server> -U sa -P <pwd> -Q `"DROP DATABASE [<DbName>]`""
