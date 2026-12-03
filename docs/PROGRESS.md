# dsh-aipp 开发进度（PROGRESS）

## 已完成

- 0.1.0 首版：插件包上移仓库根（package.json / cordis.patch.yml / glue / presets / launcher.mjs）。
- launcher.mjs：M10 Publisher 探测（环境变量 > 相对路径 > m10-publisher.home > 默认列表）+ stdio 直通拉起 app.mcp_stdio（14 工具）。
- cordis.patch.yml / presets：command 改为 `node launcher.mjs`，仓库内零机器绝对路径。
- install.ps1：Publisher 前置安装（.venv + data\m10agent.db + 种子数据），$PSScriptRoot 基，不写死盘符。
- locale/zh.json + en.json、icon.svg、CHANGELOG.md、根 README 重写（伴侣包口径：前置安装 → 插件安装 → 验证）。
- 验证：launcher 模拟测试 A（有 Publisher 环境：MCP server 拉起 + 14 工具可调用）与 B（无环境：中文引导优雅退出）；M10 Publisher 侧 pytest 全绿。

## 模拟测试记录（0.1.0）

- 测试 A：`M10_PUBLISHER_HOME` 指向已安装 Publisher → `node launcher.mjs` → initialize 返回 instructions，tools/list 返回 14 工具，tools/call list_categories 返回分类数据。
- 测试 B：`M10_PUBLISHER_HOME` 指向不存在目录（且默认路径均无 Publisher）→ stderr 输出中文引导（含仓库地址与探测位置清单）→ exit 1，宿主不崩。

## 已知限制

- 本插件是 M10 Publisher 的伴侣包：未安装 Publisher 时插件可用性为零（launcher 输出引导），这是设计口径而非缺陷。
- Publisher 当前为单用户本机口径：后端绑定 127.0.0.1，数据源口令经 Windows DPAPI（CurrentUser）加密——换 Windows 账户需重录数据源口令。
- 嵌入模型（bge-m3）未就绪时，Publisher 侧知识库检索自动降级为关键词匹配（不阻塞其他功能）。
- 本插件无独立 UI 面板：界面由 M10 Publisher 提供（http://127.0.0.1:8010/）。

## 后续计划

- glue（/m10 命令与写操作确认守卫）随包交付的安装引导细化。
- 市场索引 PR：仓龄满 1 天（2026-12-01 10:26 UTC 后）提交。
