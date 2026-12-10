# dsh-aipp — AI 工作发布台（DeepSeek Harness 插件）

本插件是 **M10 Publisher（AI 工作发布台）** 的 DSH 伴侣包：把 DSH 会话中生成的智能体、小程序、应用和数据大屏一键发布成卡片，提供发布画廊、分类管理、上架/下线/审计、数据源只读取数、本地文件夹知识库与统计大屏。

**本插件提供 17 个 MCP 工具，无独立界面，必须配合 M10 Publisher 使用**——MCP 工具实际由 Publisher 提供，未安装 Publisher 时插件可用性为零（launcher 会输出中文引导）。

## 主要特点

1. 数据保存在本机，不上传业务数据；数据源口令经 Windows DPAPI（本机当前用户）加密落库；
2. 零外部依赖，开箱即用；发布组 5 个 + 数据知识组 9 个 + API 落库组 3 个（共 17 个）MCP 工具，`dependencies` 为空（纯 Node 内置模块）；
3. 发布全生命周期闭环：DSH 会话一句话发布 → 卡片画廊（分类/类型/搜索）→ 发布管理（上架/下线/改分类/批量）→ 全程审计留痕；
4. 数据与知识双对接：SQL Server / MySQL / PostgreSQL 数据源只读取数、本地文件夹知识库全文检索；
5. 中英双语切换、Windows 风格多时区、暗色模式、Ctrl+K 命令面板；
6. 「发现」：配置一个常用网站（ERP 门户 / 看板），每次进入直接内嵌展示；
7. API 连接落库：配置服务器上的 JSON API（Bearer/Basic 鉴权），同步作业分页拉取落库到本地 SQLite 仓库（多连接共库），可一键生成数据快照。

## 前置安装（M10 Publisher，必做）

插件功能由 Publisher 提供，先在任意目录完成 Publisher 安装（不写死盘符）：

```powershell
git clone https://github.com/baihui3311/dsh-aipp.git <安装目录>
cd <安装目录>
powershell -ExecutionPolicy Bypass -File install.ps1
```

`install.ps1` 会在 `<安装目录>` 内创建 `.venv`、初始化 `data\m10agent.db`（SQLite + 种子数据）、生成 `.env`。

### 插件市场安装的用户（未 clone 仓库）

市场装到的**只是挂载器**（13 个文件，零 Python），后端须另有来源。npm 包自带一键部署器
`scripts\deploy_publisher.ps1`（clone 失败自动降级 tarball 下载 → `.venv` → init_db → 后台
启动 → 健康检查，装到 `D:\M10-Publisher`），在包目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File "<profile目录>\node_modules\dsh-plugin-aipp\scripts\deploy_publisher.ps1"
```

或本机连仓库都没有时，一条命令在线拉取执行（面板「后端不可达」卡片的
「复制一键部署后端命令」按钮即此命令）：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr https://raw.githubusercontent.com/baihui3311/dsh-aipp/main/scripts/deploy_publisher.ps1 -OutFile $env:TEMP\deploy_publisher.ps1 -UseBasicParsing; & powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\deploy_publisher.ps1"
```

包内 `install.ps1` 同样自洽：检测到后端未装时自动转入一键部署，已装则提示重启 DSH。

## 插件安装（DSH 宿主）

```text
dsh plugin --profile <name> add <安装目录>
```

（或按插件市场的安装入口直接安装；MCP 服务器自 0.1.15 起由 `cordis.patch.yml` 直连
Publisher 的 `.venv` Python 拉起，不再依赖 PATH 中的 `node`。）

> **硬性要求：安装/更新插件后，必须完全退出并重启 DSH 桌面应用。**
> 客户端模块（侧栏菜单、面板）与 MCP 挂载都在**宿主启动时**组装，运行中安装不会热加载——
> 不重启会出现「面板空白 / 后端不可达 / `mcp__m10__*` 工具 unknown」（现场报告 §7 实证）。

### 插件更新（已安装用户必读）

市场安装会把版本**一次性固化**到 profile 的 `node_modules`，**不会自动跟随最新版**
（曾有机器停在 0.1.0 首发版达 8 天，右侧空白）。更新方式任选其一：

1. 插件市场 →「AI 工作发布台」→ 点**更新**（多个 profile 需逐个更新）；
2. 命令行：`dsh plugin --profile <name> update dsh-plugin-aipp`（或卸载后重装）；
3. pnpm：`pnpm --dir <profile目录> add dsh-plugin-aipp@latest`。

更新后同样必须**完全重启 DSH**（见上方硬性要求）。当前最新版以
`npm view dsh-plugin-aipp version` 为准。

## 验证

1. 启动 Publisher 后端（二选一）：
   - 前台：`cd <安装目录>\backend && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010`；
   - **后台常驻（推荐）**：`scripts\keepalive.ps1` —— 经 WMI 脱离式拉起 `run_headless.cmd`
     （`pythonw` 无控制台句柄，免疫 CTRL_C_EVENT 误杀），幂等（已健康则跳过）并等待健康就绪；
     开机自启（免管理员）：`scripts\startup_autostart.ps1 -Action install`（写 HKCU Run 注册表键，比启动文件夹 lnk 更不易被安全软件拦截）；
2. 浏览器打开发布台 `http://127.0.0.1:8010/` 应正常；
3. 重启 DSH 宿主（或设置环境变量 `M10_PUBLISHER_HOME=<安装目录>` 后重启）；
4. 新建 DSH 会话，说「列出可发布分类」——走 `list_categories` 工具返回分类表即安装成功。

判定速查：面板报「后端不可达」但 8010 有监听且 `/health` 正常 → 是**面板/客户端未加载**，
完全重启 DSH 桌面应用即可；后端被控制台关闭波及（日志尾部裸 `^C`）→ 改用 `run_headless.cmd`。

## 技术栈

FastAPI + SQLAlchemy 2.0 + SQLite（WAL）· 无构建依赖的单文件 SPA（DSH token 设计体系）· MCP stdio（`launcher.mjs` 拉起）· Windows DPAPI。

## 免责声明

本项目为个人开发、个人维护，不是 DeepSeek 或其他公司的官方产品，与相关公司不存在隶属或授权关系。

> 0.1.1 起：知识库 4 处修复位于 Publisher 仓库（backend/），npm 包只含插件壳。
> 升级插件后请同步 git pull Publisher 最新代码，否则知识库工具仍然不可用。
