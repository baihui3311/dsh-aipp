# Changelog

## 0.1.2 - 2026-12-02

- **修复致命缺陷（0.1.1 不可用，请升级）**：删除 server/index.js 末尾的 `export default { ... }`。cordis 会把默认导出当作插件定义，而该对象不含 `inject`，导致 `ctx.mcpManager` 访问被拒（`cannot get property "mcpManager" without inject`），apply 抛错后 MCP 服务器静默未挂载——表现为市场显示「已安装 / 启用中」，但 14 个工具全部不可用，进程树里没有 `node <插件包>/launcher.mjs`。
- 具名导出（name / inject / apply / describe）是本宿主识别的唯一插件形态，与 dsh-plugin-m10-device-personal 保持一致。
- 已实测：删除后宿主启动即拉起 `node launcher.mjs` → `python -X utf8 -m app.mcp_stdio`，14 工具全部注册成功。
- 新增 DSH 左侧菜单「M10 工作发布台」：client.js 侧边栏条目 + 主面板 iframe 嵌入 Publisher（http://127.0.0.1:8000/）。
## 0.1.1 - 2026-12-02
## 0.1.1 - 2026-12-02

- 修复插件包层：MCP 服务器注册改为 server/index.js 官方自注册（ctx.mcpManager.register，路径由 import.meta.url 自身定位，零机器绝对路径）；cordis.patch.yml 与 preset 不再直接/重复 insert dsh-mcp-client（重名会抛错、双进程）。
- 修复 Publisher KB 链路 4 处：kb_search 返回 dataclass 序列化（asdict）；kb_ingest 先 commit 再解析（原恒 pending）；kb.py 按 id 精确认领（原键名错恒不成立）；kb_pipeline 无嵌入模型时按 KB_EMBEDDING_ENABLED=false 显式降级为无向量入库；kb_search 过滤零分候选。
- launcher.mjs：空库自检（data/m10agent.db 缺失或 0 表时 stderr 中文引导，不阻断宿主）。
- 兼容性：patch 与 preset 必须同时去 m10 声明（本次已同步）；出参只增字段不删改。

## 0.1.0 - 2026-11-30
 - 2026-11-30

- 首版发布。
- MCP stdio 挂载 M10 Publisher 14 工具（发布组 5 + 数据知识组 9），stdio 由 `launcher.mjs` 拉起。
- launcher 探测顺序：环境变量 `M10_PUBLISHER_HOME` > 相对路径 > `m10-publisher.home` > 常见默认路径；找不到时输出中文引导并优雅退出。
- 发布组工具：app_publish / app_list / app_update / app_unpublish / list_categories（三写事务 + 审计留痕）。
- 数据知识组：ds_query（数据源只读 SQL）、guard_check、kb_search / kb_doc_read、memory_save / memory_recall 等。
- 附 glue 插件：`/m10` 命令 + `tools/pre-execute` 写操作确认守卫。
- 已知限制：本插件为 M10 Publisher 的伴侣包，需先安装 Publisher（根目录 `install.ps1`）才有可用工具；嵌入模型未就绪时知识库检索自动降级为关键词匹配；Publisher 当前为单用户本机口径（服务绑定 127.0.0.1）。
