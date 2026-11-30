# Changelog

## 0.1.0 - 2026-11-30

- 首版发布。
- MCP stdio 挂载 M10 Publisher 14 工具（发布组 5 + 数据知识组 9），stdio 由 `launcher.mjs` 拉起。
- launcher 探测顺序：环境变量 `M10_PUBLISHER_HOME` > 相对路径 > `m10-publisher.home` > 常见默认路径；找不到时输出中文引导并优雅退出。
- 发布组工具：app_publish / app_list / app_update / app_unpublish / list_categories（三写事务 + 审计留痕）。
- 数据知识组：ds_query（数据源只读 SQL）、guard_check、kb_search / kb_doc_read、memory_save / memory_recall 等。
- 附 glue 插件：`/m10` 命令 + `tools/pre-execute` 写操作确认守卫。
- 已知限制：本插件为 M10 Publisher 的伴侣包，需先安装 Publisher（根目录 `install.ps1`）才有可用工具；嵌入模型未就绪时知识库检索自动降级为关键词匹配；Publisher 当前为单用户本机口径（服务绑定 127.0.0.1）。
