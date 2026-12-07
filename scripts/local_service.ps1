# M10 Publisher 后端 Windows 计划任务三合一（报告 §6.3）：
#   scripts\local_service.ps1 -Action install    注册「登录自启 + 失败每分钟重试(999) + 已跑跳过」
#   scripts\local_service.ps1 -Action uninstall  注销任务
#   scripts\local_service.ps1 -Action status     查询状态
# 任务动作 = start_backend.cmd（幂等启动器：8010 已监听直接退出；环境变量统一固化）。
# 生命周期说明：Publisher 是独立 Python 服务（非 DSH 进程内插件），只能靠外部机制保活（报告 §6.2）。
param(
  [ValidateSet("install", "uninstall", "status")]
  [string]$Action = "status",
  [string]$Root = (Split-Path $PSScriptRoot -Parent)
)
$ErrorActionPreference = "Stop"
$TaskName = "M10 Publisher Backend"
$Launcher = Join-Path $Root "start_backend.cmd"

if ($Action -eq "status") {
  $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
  if ($null -eq $t) { Write-Host "未注册：$TaskName"; exit 1 }
  $info = $t | Get-ScheduledTaskInfo
  Write-Host "已注册：$TaskName（State=$($t.State), LastRunTime=$($info.LastRunTime), LastTaskResult=$($info.LastTaskResult)）"
  Write-Host "动作：$($t.Actions[0].Execute) $($t.Actions[0].Arguments)"
  exit 0
}

if ($Action -eq "uninstall") {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "已注销计划任务：$TaskName"
  exit 0
}

# install
if (-not (Test-Path $Launcher)) { throw "启动器不存在：$Launcher（请在本仓库根目录运行）" }
if (-not (Test-Path (Join-Path $Root ".venv\Scripts\python.exe"))) { throw "未完成前置安装（缺 .venv），先运行 install.ps1" }

$trigger = New-ScheduledTaskTrigger -AtLogOn
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$Launcher`""
$settings = New-ScheduledTaskSettingsSet `
  -MultipleInstances IgnoreNew `
  -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
  -ExecutionTimeLimit ([TimeSpan]::Zero) `
  -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Trigger $trigger -Action $action `
  -Settings $settings -RunLevel LeastPrivilege -Force | Out-Null
Write-Host "已注册计划任务：$TaskName（登录自启 + 失败每分钟重试 + 已跑跳过）"
Write-Host "立即验证：Start-ScheduledTask -TaskName '$TaskName'，随后访问 http://127.0.0.1:8010/health"
