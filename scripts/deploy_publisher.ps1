# dsh-aipp：在一台新机器上部署 M10 Publisher（报告 §8.4 的一键化封装）。
# 用法（在任意目录执行，不要放在仓库目录内）：
#   powershell -ExecutionPolicy Bypass -File scripts\deploy_publisher.ps1 [-InstallDir D:\M10-Publisher]
# 行为：clone 仓库 → install.ps1（.venv + data\m10agent.db + .env）→ 后台启动后端 → 健康自检 →
#       打印 DSH 重启提示。重复执行安全：目录已存在则跳过 clone，后端已监听则跳过启动。
param(
  [string]$InstallDir = "D:\M10-Publisher",
  [int]$Port = 8010
)
$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/baihui3311/dsh-aipp.git"

# 1. 取代码
if (Test-Path (Join-Path $InstallDir ".git")) {
  Write-Host "[1/5] $InstallDir 已是仓库，跳过 clone（git -C $InstallDir pull 自行决定是否更新）"
} else {
  Write-Host "[1/5] clone $RepoUrl -> $InstallDir"
  git clone $RepoUrl $InstallDir
  if ($LASTEXITCODE -ne 0) { throw "clone 失败：检查网络或换镜像地址后重试" }
}

# 2. 前置安装（.venv + data\m10agent.db + .env）
Write-Host "[2/5] 前置安装（.venv + SQLite 初始化 + .env）"
& powershell -ExecutionPolicy Bypass -File (Join-Path $InstallDir "install.ps1")
if ($LASTEXITCODE -ne 0) { throw "前置安装失败（见上方日志）。" }

# 3. 后台启动后端（已监听则跳过）
$Listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($Listening) {
  Write-Host "[3/5] 端口 $Port 已有监听，跳过启动（如需重启先停止该进程）"
} else {
  Write-Host "[3/5] 后台启动后端（日志：$InstallDir\backend\publisher.log）"
  Start-Process -FilePath (Join-Path $InstallDir ".venv\Scripts\python.exe") `
    -ArgumentList "-X","utf8","-m","uvicorn","app.main:app","--host","127.0.0.1","--port","$Port" `
    -WorkingDirectory (Join-Path $InstallDir "backend") -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $InstallDir "backend\publisher.out.log") `
    -RedirectStandardError  (Join-Path $InstallDir "backend\publisher.log")
  Start-Sleep -Seconds 8
}

# 4. 健康自检
Write-Host "[4/5] 健康自检 http://127.0.0.1:$Port/health"
$ok = $false
for ($i = 0; $i -lt 5; $i++) {
  try {
    $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 5
    if ($h.status -eq "ok") { $ok = $true; break }
  } catch { Start-Sleep -Seconds 3 }
}
if (-not $ok) { throw "健康检查未通过：查看 $InstallDir\backend\publisher.log" }
Write-Host "    后端就绪：发布台 http://127.0.0.1:$Port/"

# 5. DSH 侧收尾提示
Write-Host "[5/5] 让 DSH 侧栏与 17 个 MCP 工具生效（任选其一）："
Write-Host "    a. 重启 DeepSeek Harness——launcher 探测到 $InstallDir 即挂载；"
Write-Host "    b. 或设系统环境变量 M10_PUBLISHER_HOME=$InstallDir 后重启 DSH。"
Write-Host "验证：浏览器开 http://127.0.0.1:$Port/ 应见发布台；DSH 新会话说「列出可发布分类」。"
