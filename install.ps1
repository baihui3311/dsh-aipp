param(
  [switch]$Light   # 透传给 scripts\local_install.ps1（轻量清单，无 torch/嵌入）
)
# dsh-aipp：前置安装 M10 Publisher（AI 工作发布台）。
# 在本仓库根目录执行；安装到当前目录（不写死任何盘符）。
# 说明：本插件是 M10 Publisher 的 DSH 伴侣包——MCP 工具由 Publisher 提供，
#       需要先完成 Publisher 前置安装（.venv + data/m10agent.db）。
$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot

Write-Host "[dsh-aipp] 前置安装 M10 Publisher 到：$Root"
& powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\local_install.ps1") $(if ($Light) { "-Light" })
if ($LASTEXITCODE -ne 0) { throw "[dsh-aipp] M10 Publisher 前置安装失败（见上方日志）。" }

Write-Host ""
Write-Host "[dsh-aipp] Publisher 前置安装完成（.venv + data\m10agent.db 已就绪）。"
Write-Host "[dsh-aipp] 启动 Publisher 后端："
Write-Host "[dsh-aipp]   cd $Root\backend"
Write-Host "[dsh-aipp]   .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010"
Write-Host "[dsh-aipp] 发布台界面：http://127.0.0.1:8010/"
Write-Host ""
Write-Host "[dsh-aipp] 让本插件可用（任选其一）："
Write-Host "[dsh-aipp]   1. 重启 DSH 宿主——launcher 按默认路径探测到本目录；"
Write-Host "[dsh-aipp]   2. 或设置环境变量 M10_PUBLISHER_HOME=$Root 后重启 DSH。"
Write-Host "[dsh-aipp] 验证：新建 DSH 会话，说「列出可发布分类」（走 list_categories 工具）。"
Write-Host "[dsh-aipp] 注册后端开机自启（Windows 计划任务，失败自动重试；失败不影响安装）："
& powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\local_service.ps1") -Action install
if ($LASTEXITCODE -ne 0) { Write-Host "[dsh-aipp] 自启注册失败（可手动：scripts\local_service.ps1 -Action install）" }
