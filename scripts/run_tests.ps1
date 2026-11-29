# 全量回归封装：自动停/启 8100（NSSM m10agent-api）。
# 背景（iter10 验收拍板）：pytest 与在线 kb 管道共享开发库存在竞态，全量回归须在
# 「8100 停止窗口」内执行；本脚本把该纪律脚本化——停服务 → 跑 pytest → 必然重启并验 /health。
# 用法（仓库根）：
#   powershell -ExecutionPolicy Bypass -File scripts\run_tests.ps1                 # 全量（backend\pytest.ini）
#   powershell -ExecutionPolicy Bypass -File scripts\run_tests.ps1 tests\test_auth.py
# 退出码：0=测试通过；1=测试失败；2=服务恢复异常（测试结果已先输出，不受影响）。
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$service = 'm10agent-api'
$python = Join-Path $repoRoot 'backend\m10agent-venv\Scripts\python.exe'
$healthUrl = 'http://127.0.0.1:8100/health'

# nssm 优先级：仓库 tools\ → 本机 C:\Tools\nssm\ → PATH
$nssm = Join-Path $repoRoot 'tools\nssm.exe'
if (-not (Test-Path $nssm)) { $nssm = 'C:\Tools\nssm\nssm.exe' }
if (-not (Test-Path $nssm)) { $nssm = 'nssm' }

function Get-ServiceState {
    # nssm status 管道输出带字符间空白（编码问题），去全部空白后与常量比对
    $raw = (& $nssm status $service 2>&1 | Out-String)
    return ($raw -replace '\s', '')
}

function Wait-Healthy {
    param([int]$Seconds = 60)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 3
            if ($resp.StatusCode -eq 200) { return $true }
        } catch {
            Start-Sleep -Milliseconds 800
        }
    }
    return $false
}

if (-not (Test-Path $python)) { throw "未找到 venv python：$python" }
$state = Get-ServiceState
$wasRunning = $state -eq 'SERVICE_RUNNING'

if ($wasRunning) {
    Write-Host "[run_tests] 停止 $service （回归停窗口：避免 kb 管道认领与 pytest 竞态）..."
    & $nssm stop $service | Out-Null
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and (Get-ServiceState) -ne 'SERVICE_STOPPED') {
        Start-Sleep -Milliseconds 500
    }
} else {
    Write-Host "[run_tests] $service 当前未运行（状态：$state），不停服直接跑。"
}

$testFailed = $false
try {
    Push-Location (Join-Path $repoRoot 'backend')
    & $python -m pytest @PytestArgs
    $testFailed = ($LASTEXITCODE -ne 0)
} finally {
    Pop-Location
    if ($wasRunning) {
        Write-Host "[run_tests] 重启 $service ..."
        & $nssm start $service | Out-Null
        if (Wait-Healthy) {
            Write-Host '[run_tests] 8100 已恢复健康（/health 200）。'
        } else {
            Write-Warning '[run_tests] 8100 重启后 60s 内未报 /health 200，请查 NSSM 服务状态与日志。'
            exit 2
        }
    }
}

if ($testFailed) { exit 1 }
Write-Host '[run_tests] 完成。'
