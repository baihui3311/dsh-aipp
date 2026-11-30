# dsh-aipp — M10 工作发布台（DeepSeek Harness 插件）

大家好，这是一个个人开发的 DeepSeek Harness 插件：**dsh-aipp**（AI Publish Platform，工作发布台）。

这是一个本地化的 AI 产出发布管理插件：把 DSH 会话中生成的智能体、小程序、应用和数据大屏一键发布成卡片，覆盖发布画廊、分类管理、上架/下线/改分类、发布审计、数据源对接、本地知识库检索和统计大屏等业务流程。插件使用本地 SQLite（WAL）保存数据，无需外部数据库，数据源口令经 Windows DPAPI 加密，支持离线使用。

## 主要特点

1. 数据保存在本机，不上传业务数据；数据源口令经 Windows DPAPI（本机当前用户）加密落库，导出与备份不含明文；
2. 零外部依赖，开箱即用；本地 SQLite 单文件库，安装脚本一键部署，单用户免登录；
3. 发布全生命周期闭环：DSH 会话一句话发布（MCP stdio 14 个工具）→ 卡片画廊（分类 / 类型 / 搜索）→ 发布管理（上架 / 下线 / 改分类 / 批量操作）→ 全程 publish_log 与 tool_call_log 审计留痕；
4. 数据与知识双对接：可挂 SQL Server / MySQL / PostgreSQL 数据源做只读取数（已实测对接金蝶 K3 Cloud ERP，1700+ 表），知识库支持本地文件夹链接与全文检索；
5. 提供 DSH 插件标准入口和安装说明：bundle + glue 插件 + MCP stdio 14 工具 + `/m10` 命令与启动预设；界面支持中英双语切换、Windows 风格多时区、暗色模式与 Ctrl+K 命令面板。

## 功能模块

| 模块 | 说明 |
|---|---|
| 发布画廊 | DSH 会话生成的发布物以卡片呈现；分类轨 + 类型筛选（智能体/小程序/应用/数据大屏）+ 搜索 + 命令面板 |
| 发布管理 | 上架 / 下线 / 改分类 / 批量操作；三写事务（内容 + 目录条目 + 审计） |
| 分类与菜单 | 新增 / 编辑（抽屉） / 失效 / 删除；code 自动生成；有条目时删除被 40902 阻断 |
| 数据源 | SQL Server / MySQL / PostgreSQL；连接测试；口令 DPAPI 加密；只读取数 |
| 知识库 | 本地电脑文件夹链接；目录浏览 + .md/.txt/.csv/.json/.log 全文检索 |
| 统计大屏 | 发布趋势 / 分类分布 / 工具调用 TOP / 最近发布流（淡色科技风，可全屏投影） |
| 日志 | 发布日志 + 工具调用日志双留痕 |
| 系统信息 | 应用库 / 版本 / 嵌入模型 / DSH 挂载 / 数据源 / DPAPI 六宫格 |

## 安装（Windows 本机）

```powershell
# 1. 克隆本仓库（默认约定目录 D:\M10-Publisher，如用其他目录需同步修改 bundle/cordis.patch.yml 中的绝对路径）
git clone https://github.com/baihui3311/aipp.git D:\M10-Publisher
cd D:\M10-Publisher

# 2. 一键本地安装：创建 venv、安装依赖、初始化 SQLite 库与种子数据、渲染 .env
powershell -ExecutionPolicy Bypass -File scripts\local_install.ps1

# 3. 启动后端（前端 SPA 由后端同源托管）
cd backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 4. 打开发布台
# http://127.0.0.1:8000/
```

## DSH 集成入口

1. **bundle 挂载**：在 DSH profile 的 `package.json` 依赖中加入 `"dsh-plugin-m10": "link:D:/M10-Publisher/bundle"`，并在 `dsh.profile.bundles` 数组加入 `"dsh-plugin-m10"`；
2. **glue 插件**：`dsh plugin --profile <name> add D:\M10-Publisher\bundle\glue`（提供 `/m10` 命令与 `tools/pre-execute` 写操作确认守卫）；
3. **MCP 工具面**（14 个）：发布组 `app_publish / app_list / app_update / app_unpublish / list_categories`，数据知识组 `ds_query / guard_check / kb_search / kb_doc_read / memory_save / memory_recall` 等——在 DSH 会话中说「把……发布到某分类」即可发布。

## 技术栈

FastAPI + SQLAlchemy 2.0 + SQLite（WAL）· 无构建依赖的单文件 SPA（DSH token 设计体系）· MCP stdio · Windows DPAPI。

## 免责声明

本项目为个人开发、个人维护，不是 DeepSeek 或其他公司的官方产品，与相关公司不存在隶属或授权关系。
