# Changelog

## 0.1.53 - 2026-12-27

- fix(api): **0.1.52 发布评审修复**（核验报告 20261227）——
  P2：folderReindex 重建后语义编译静默停用——INSERT 只写 6 列使 wiki_status
  落 NULL（非 'none'），且重建后不入编译队列（mtime/size 无变化不再触发
  folderSyncIndex 补编译）。修复：INSERT 补齐 9 列（wiki_status='none'）+
  重建后 kbEnqueueWiki 入编译队列（LLM 可用时自动编译回填）
  P3-18：folderRecompile/folderReindex 响应带 poll_hint_ms:1500；
  P3-17 编译缓存进程内（登记不修）、P3-19 符合设计无需动作
- 实测：mock LLM 下 folderReindex → 编译状态 ok（无 NULL）→ 搜别名
  「怎么入库」命中恢复

## 0.1.52 - 2026-12-27

- feat(api+spa): **知识库语义检索 v2——索引时 LLM Wiki 编译**（语义检索设计
  说明 v2 20261227，用户确认 B 方向：大模型移到索引时，查询零 LLM）——
  ① schema 065：kb_folder_fts 重建（+wiki 编译元数据列、+wiki_status/
  wiki_meta），裸正文检索全程不受损；② 新增 llm-gateway.js：Key 解析
  （sys_config llm.api_key DPAPI 加密 → 环境变量）+ Wiki 批量编译提示词 +
  JSON 容错解析 + hash 编译缓存；③ folderSyncIndex 写入优先（裸文本立即
  入索引）+ 变更文件后台编译队列（批量 8 文件、编译失败标 failed 可重试、
  无 Key 队列清空）；④ 检索相关度加别名命中×7，卡片「别名命中」徽章 +
  Wiki 摘要行（正文无原词时），编译状态徽章四态（已编译/编译中自刷/
  失败重试/未启用配置 Key 抽屉）；⑤ 新端点 POST /kb/folders/:id/recompile、
  GET /kb/llm-status、POST /kb/llm-key
- 实测：mock LLM 全链路（编译队列回填 wiki 列→搜别名命中正文无原词文档）、
  无 Key 降级、存量库迁移安全

## 0.1.51 - 2026-12-27

- fix(spa): **误报修复报告遗留项落地**（报告 20261227，核心缺陷已于 0.1.50 修复）——
  ① api 数据源卡片不再显示 database_name 占位符（orders），改显示首个同步
  作业的 code+path（多作业折叠计数）；② 卡片新增「⟳ 立即同步」按钮直达
  POST /jobs/:id/run（api_sync 真实拉取，结果 toast 行数/HTTP 状态/截断标记，
  失败如实显示原因）；jobs 列表按 datasource_id 分组，不可用时卡片静默回退
- 实测：真机浏览器 E2E——api 卡片「作业 sales_order_node /orders」替代占位符、
  立即同步按钮出现、不可达目标点击后如实提示「同步失败：网络不可达」

## 0.1.50 - 2026-12-27

- fix(api): **API 连接同步三修复上游化**（同步修复报告 20261227，桌面机热补丁转正）——
  ① bootstrap 程序化重建 datasource：旧表 CK_ds_auth 仅 sql/windows、
  CK_ds_ro 强制 readonly=1 → api 类型连接任何配置都无法入库（全新库复现
  后重建验证）；动态列去 CHECK 留 PK，重建前 VACUUM INTO 备份、索引重建；
  ② apiSync/dryRun 的 insecure 标记生效（新 apifetch.js：connInsecure 任何
  认证类型可读 + withTlsBypass 置 NODE_TLS_REJECT_UNAUTHORIZED=0 finally
  恢复）；连带修复 store_apiops fetchRows 未调 DPAPI unprotect 直接
  JSON.parse 密文的隐藏 bug（dry-run Authorization 头从未设置过）；
  ③ datasourceTestWrite 的 api 分支真实化：真实 HTTP 可达性测试（8s 超时、
  redirect follow、insecure 生效），任何 HTTP 响应=connected（reason 记
  状态码）、网络层失败=error+分类原因，结果落库——修复「测试连接停留
  untested」；本机实测 insecure 单元三态、CHECK 重建前后 api 入库对比
- 实测：旧 CHECK 复现→重建→api 入库 PASS；withTlsBypass 窗口置 0/恢复 PASS

## 0.1.49 - 2026-12-27

- fix(api): **0.1.48 发布评审修复**（核验报告 20261227）——
  P2：schema 064 知识库列对齐：kb_doc 补 is_active/deleted_at（007 建表缺失，
  全新库 MCP kb_ingest 报 no such column、kb_search 静默空结果）、kb_base 补
  is_active/deleted_at/owner_user_id/visibility_json（createBase/restoreBase/
  setBaseAccess 同类缺列盘点）；bootstrap 程序化重建 kb_doc：007 的
  CK_kb_doc_ext 仅允许 pdf/docx/xlsx，kbIngest/ingestDoc 写 md/txt 会撞
  CHECK（评审未发现的连带雷，SQLite 无法 ALTER CHECK，检测旧 SQL 幂等重建，
  新 CHECK 集=pdf/docx/xlsx/md/txt，FK 已关 drop 父表安全，拷贝含共有列+
  兜底补列）；store_kbw DOC_EXTS 补 txt（与 kbIngest/检索/CHECK 三面对齐，
  ingestDoc/reparseDoc 的 txt 按 utf8 直读不再走 parseAny）；P3-11：
  folderSyncIndex/folderReindex 的 BEGIN 加 busy 重试
- 实测：全新库 76/76 迁移 + 重建后 MCP kbIngest(md)/kbSearch 命中/
  ingestDoc(md/txt)/软删排除/setBaseAccess/delete+restoreBase 全链路通；
  存量库副本迁移 applied:1、数据行一致、is_active/deleted_at 就位、md 可写

## 0.1.48 - 2026-12-27

- feat(api+spa): **知识库检索重写**（优化报告/界面设计稿 20261227，P0+P1）——
  ① 新增 schema 063：kb_folder_fts FTS5 虚拟表（文件级索引，应用层 bigram
  预切分，写入与查询同 kb.js bigramText/ftsPhrase）+ kb_folder.exclude_json；
  ② folderSearch 重写：FTS5+BM25 主路（多词 AND、ASCII 前缀匹配 *、大小写
  归一、文件级聚合、相关度公式=路径×8+文件名×6+正文词频+类型权重、统计
  透出、噪音目录黑名单 obj/bin/node_modules 等业界通行集）、扫描降级路
  （单字 CJK 词组/无索引/FTS 异常 → engine:scan，重活进 kb-scan-worker.mjs
  Worker 线程）；③ 新增 POST /kb/folders/:id/reindex（Worker 全量收集→
  事务重灌）；④ SPA 检索区按设计稿重写：扩展名 chips/子目录/排序过滤器、
  索引徽章+重建按钮、统计条、文件分组卡片（命中数徽章+相关度构成+最佳
  命中行+展开全部命中行 5+N）、查询词全量高亮、噪音拦截明细、三种空态、
  复制路径/命中内容（索引取参防注入）；修复原逐行 includes 先到先得
  20 条无排序无聚合的全部缺陷（截图 top1–19 同一构建产物问题根治）
- 实测：临时语料 7 查询场景全对（富城/富城+WMS 多词/WMS 大小写/wms14/
  富单字→scan/项目说明短语/无命中词），噪音 0 泄漏，重建索引后检索一致

## 0.1.47 - 2026-12-27

- fix(api): **ERP 数据源连接失败四层修复上游化**（现场修复报告 2026-12-27）——
  ① dialects.js tedious 行处理兼容对象/数组两形态（useColumnNames:true 时
  row 事件给对象，按数组遍历报 TypeError: cols is not iterable）；
  ② datasourceTestWrite 对 mssql/mysql/postgresql 改为真实连库测试（SELECT 1），
  结果（connected/error、时间、原因）落 datasource 表，废除占位失败
  pending-node-dialect；③ 新增 server/dialect-worker.mjs：连库测试经
  worker_threads 隔离执行——桌面宿主 dsh-app-boot 的 CJS 加载器重定位补丁
  会污染主线程动态 npm 加载，Worker 拥有干净模块副本，25s 超时兜底 terminate；
  ④ 测试路由改异步调用
- fix(api): dialects.js mysql/postgres 路径行形状统一为对象数组（列名→值）——
  消费方（store_dsadv r[c]、store_admin_read x.name）全按对象取列，
  原值数组行是潜伏 bug；与 node:sqlite .all() 契约对齐
- fix(api): dialects.js mssql 对象行取 .value——useColumnNames:true 时 row 事件
  的键值是 {value, metadata} 列值对象，直接赋值会嵌套污染消费方
- fix(api): dialect-worker.mjs testMssql 失败必须 reject——原实现 resolve(错误对象)
  使调用方永远判定成功（连库测试假阳性）；实测修正后本机两个 ERP 数据源
  （192.168.0.111/M10CloudBH、127.0.0.1/AIS…）真实连库 connected，
  SELECT @@SERVERNAME 等真实查询返回裸值行

## 0.1.46 - 2026-12-15

- feat(spa+api): **前后端版本一致性检测**——插件市场升级后 SPA（磁盘热生效）
  与服务端（进程内存驻留，需重启）版本可能不一致：healthx 端点新增
  plugin_version 字段，SPA 启动时比对自身版本常量，失配时顶部警示条提示
  「重启 DSH」并支持一键重检（重检一致自动刷新页面）；
  回答「还会不会出现前端升级后端没升级」：机制上仍可能（Node 进程不热载），
  但现在会被立刻看见并给出处置指引

## 0.1.45 - 2026-12-15

- fix(spa+api): **0.1.42 评审修复**——发布产物 ↔ DSH 自动化任务关联（绑定）。
  新表 webapp_dsh_bind（UNIQUE entry_id+dsh_id，覆盖智能体等全类型）+ 端点
  GET/POST/DELETE /api/v1/dsh-binds；定时任务屏「DSH 自动化任务」标签页改合并
  视图：宿主任务行内下拉选择关联产物（绑定 pill + 解除），发布物详情抽屉双入口
  「＋ 新建定时任务」（本地表单，产物预锁）与「⏰ 选择定时任务」（宿主任务下拉 +
  产物预锁 → 绑定）；发布产物自动关联 watcher（60s 扫描已发布未绑定条目，
  覆盖智能体等全类型 + 条目删除对称清理）；修复 GET /api/v1/dsh-binds 双层包装
- fix(spa+api): **0.1.42 评审修复**——rtBindSelect 传参错配（3 实参 vs 4 形参）；
  createDshBind webapp_id→entry_id 解析修正（webapp 表 ID ≠ app_entry ID）；
  createDshBind webapp_id null 不再变 0；移除死函数 rtWebappProducts；
  详情抽屉「选择定时任务」改传 e.id（app_entry 主键）；
  presetTitle 查找兼容 entry_id 与 webapp_id 双键
- fix(spa+api): **0.1.43 评审修复**——ext.dshSchedules sessionId 读
  target.sessionId（宿主实际结构）而非顶层 sessionId（恒空）；rtHum 兼容
  宿主实际节奏类型（rule/rrule 分支 + scheduledAt 兜底）
- chore: 移除 listDshBinds 返回对象重复的 datasource_name 键

## 0.1.44 - 2026-12-15

- fix(spa): presetTitle 查找兼容 entry_id 与 webapp_id 双键——dsh 模式产物名
  不再显示 webapp_N 占位串（0.1.43 评审 P3）

## 0.1.43 - 2026-12-15

- fix(spa+api): **0.1.42 评审修复**——createDshBind INSERT 时 webapp_id null
  不再变 0（wid.webapp_id != null 判定）；移除死函数 rtWebappProducts；
  详情抽屉「选择定时任务」改传 e.id（app_entry 主键），rtDrawer dsh 分支
  presetWebappId 语义与参数名一致（entry_id），消除 webapp_id/entry_id 撞号陷阱

## 0.1.42 - 2026-12-15

- fix(spa+api): **绑定链路一律传 entry_id（智能体不再撞号/漏绑）**。rtProducts
  拆双字段（entry_id=app_entry 主键 / webapp_id=webapp 表主键），去重按 x.id；
  rtBind/rtBindSelect/DSH 标签页下拉/rtDrawer dsh 表单全部改传 entry_id；
  本地数据任务表单只列有 webapp_id 的产物（排除智能体）
- fix(api): 移除 listDshBinds 返回对象里重复的 datasource_name 键
- docs: CHANGELOG 0.1.40 第 2 条更正为实际实现（DSH 创建表单已移除）

## 0.1.41 - 2026-12-15

- fix(spa+api): **0.1.40 评审修复**——rtBindSelect 传参错配（onchange 传 3 实参
  但函数 4 形参取 el.value → TypeError，行内关联必崩）；孤儿清理 svc.delete
  失败仍删绑定行的宿主任务泄漏；listDshBinds 补 datasource_name 字段；移除
  boundEntries 死变量；rtProducts 包含智能体类产物

## 0.1.40 - 2026-12-15

- feat(spa+api): **发布产物 ↔ DSH 自动化任务 关联（绑定）**。新表 webapp_dsh_bind
  （UNIQUE webapp_id+dsh_id）+ 端点 GET/POST/DELETE /api/v1/dsh-binds；定时任务屏
  「DSH 自动化任务」标签页改为合并视图：宿主任务行内直接下拉选择关联产物（绑定
  pill + 解除），发布物详情抽屉双入口「＋ 新建定时任务」（本地表单，产物预锁）与
  「⏰ 选择定时任务」（宿主任务下拉 + 产物预锁 → 绑定）。0.1.41 修：绑定链路一律
  传 entry_id（不再 webapp_id 与 app_entry.id 混用致撞号）；类型选择卡片文案同步。
  真机验证：宿主造任务→行内关联→绑定落库（JOIN 标题）→解绑→UI 删除宿主任务，
  全链通过；绑定后定时任务屏与详情抽屉两侧一致可见
- fix(spa+api): **0.1.40 评审修复**——rtBindSelect 传参错配（onchange 传 3 实参
  但函数 4 形参取 el.value → TypeError，行内关联必崩）；孤儿清理 svc.delete
  失败仍删绑定行的宿主任务泄漏；listDshBinds 补 datasource_name 字段；移除
  boundEntries 死变量；rtProducts 包含智能体类产物
- fix(api): GET /api/v1/dsh-binds 双层包装修复（listDshBinds 已含 ok()，路由层
  再 ok() 一次致 data 双嵌套，前端读不到 items）
- feat(spa+api): **新建定时任务对话框重设计——双类型 + 创建/删除闭环**。新建先选
  类型卡片（本地数据任务 / DSH 自动化任务），点卡片切换同弹窗内表单；本地表单
  全面 .field 化（编辑保留原间隔值）；DSH 创建表单（任务名称/提示词/节奏
  every·daily·weekly·cron + 参数/目标会话 ID）经 POST /api/v1/dsh-schedules
  调宿主 schedule.create；DSH 标签页行内删除经 DELETE 同端点调 schedule.delete
  （创建/删除对称）。真机全链验证：类型选择无叠加、必填校验、SQL 拦截、
  编辑保留原间隔、DSH 创建→列表→删除全通过。详情抽屉内嵌原始表单移除，
  统一走新对话框（＋ 新建采集任务按钮）
- feat(spa+api): **P2 联动落地——定时任务屏「DSH 自动化任务」只读标签页**。
  标签页切换（本地数据任务 / DSH 自动化任务（宿主））；宿主侧软探测
  ctx.get('schedule')（不进 inject 声明，缺服务时静默降级），经
  ext.dshSchedules 透出 GET /api/v1/dsh-schedules（catalog() 4s 超时保护，
  异常一律降级 available:false+reason）；表格渲染任务名/目标会话/节奏
  humanize（every/daily/weekly/cron/after/at 全型）/下次触发/状态/最后投递，
  inactive 行降透明；「跳转会话」经 m10:open-session 桥（client.js 尽力调
  selectSession 等宿主接口，无接口只切回会话列），非桌面形态禁用并注明。
  只读语义：无启停/编辑控件，页首标注会话型任务请到 DSH 桌面壳管理。
  真机验证：m10-web 形态 schedule 服务真实可用（available:true，catalog
  调通）——优于可行性报告预期（原判仅桌面形态可用）；宿主空列表空态、
  mock 条目渲染（weekly/every/after humanize 与禁用态）、EN i18n 全过
- feat(spa+api): **「定时任务」屏——发布产物数据快照刷新的全局集中管理**（发布管理
  下方新增导航项）。全局列表（JOIN 产物标题/类型/数据源名，webapp_id 缺省=全局）；
  状态/类型筛选 chips + 搜索；启停 switch（PUT 即时生效于 60s 调度器）；立即运行
  （POST run，出错行淡红底+重试+last_error 悬浮）；新建/编辑居中抽屉（产物下拉仅
  webapp 类、编辑态锁定；数据源异常禁选；SQL SELECT/WITH 双层校验；间隔
  5/15/30/60/120/240；行上限）；删除带确认；空态引导；详情抽屉「定时刷新 ↗」
  入口跳转本屏并带产物过滤（可清除）。updateRefreshTask 补 row_limit。真机
  全功能验证：渲染/筛选/搜索/启停/运行/创建/编辑/删除/详情跳转/EN i18n 全过。
  P2「DSH 自动化任务」只读联动标签页按设计稿预留（可行性报告分期）

## 0.1.39 - 2026-12-14

- fix(ops): **升级脚本三处评审修复**——① preflight -Stop 停桌面壳失效：
  按名兜底段收集的是 Get-Process 对象（只有 .Id），停止循环却取 .ProcessId
  （为空）→ 参数绑定报错且 SilentlyContinue 压不住，桌面壳根本没停；改为
  ProcessId/Id 双形态自适配（PS 5.1 兼容，不用 ?? 操作符）。② 锁探测走
  resolvePublisherHome 同款定位链（env/marker/指针/稳定目录/历史候选）：
  0.1.33 数据目录解耦后市场安装形态下旧探测路径永远 FREE (absent) 的信号
  失效问题修复，输出 data home 解析结果；探测去重。③ upgrade_auto 移除
  未使用的 -Force 参数。真机验证：dev/junction 形态解析出 D:\M10-Publisher、
  db/-wal 正确 LOCKED、-Stop -Force 实停 2 进程后实例重启 health OK；
  另补市场形态本机仿真（伪造 USERPROFILE+稳定目录+指针）：解析命中
  ~\.dsh\m10-publisher、探测命中真实文件（FREE 而非 absent），「市场形态
  不再失效」成立——解析结果随部署形态动态变化，盘符无关。报告：
  报告-数据目录解析链-分形态说明与验证-20261214.html

## 0.1.38 - 2026-12-14

- feat(ops): **upgrade_auto.ps1 一条命令全自动升级**——把升级指南五步全链自动化：
  [0] 前置检查 → [1] 停插件进程（m10-web/MCP/桌面壳，记忆原命令行）→ [2] junction
  处理（市场模式自动移除且不重建并给恢复指引；tgz 模式仓库形态不碰、可选
  -GitPull）→ [3] npm install tgz（-Tgz；缺省市场模式只释放占用+移除链接）→
  [4] 按记忆命令行原样重启 m10-web → [5] 轮询 health/画廊数据/安装版本三验 +
  token 轮换提醒。真机演练通过（0.1.37 同版重装：2 进程停止→安装→重启→
  health OK/画廊 6 条完好）。参数：-VerifyOnly / -GitPull / -NoRestartM10Web /
  -M10WebCwd / -HealthPort
- feat(ops): **升级前置检查脚本 scripts/upgrade_preflight.ps1**——根治「每次版本
  升级冲突/占用」：[1/4] 列出引用插件的进程（m10-web CLI、MCP 子进程、桌面壳，
  bash 噪声过滤）；[2/4] 关键文件独占打开探测（m10agent.db/-wal 实测被运行实例
  锁定）；[3/4] junction 形态检查（desktop profile 实测为 junction → D:\M10-Publisher，
  市场安装器互斥；给出 cmd /c rmdir 只删链接不碰数据的指引）；[4/4] 结论与释放
  顺序。-Stop 可一键停止插件进程（默认只报告）。已纳入 npm files 白名单，
  站点升级前可从安装目录直接运行

## 0.1.37 - 2026-12-14

- fix(mcp): **「未部署」误报根治——MCP 与主入口共用同一份库定位链**。
  0.1.33 起新库默认落稳定目录 `~/.dsh/m10-publisher`，但 server/mcp.mjs 的
  backendHome() 自带旧候选链不认得它 → 稳定目录部署形态下全部 mcp__m10__*
  工具误报「未部署（数据目录缺失）」（现场站点实测复现）。现抽
  migrations.resolvePublisherHome 供 index.js 与 mcp.mjs 共用（env/marker/
  稳定目录指针/稳定目录/历史部署/.pnpm 兄弟抢救/新装落稳定目录全链一致），
  定位分叉从此不可能再发生。顺带修正失效文案：删除指向不存在的
  deploy_publisher.ps1 的指引，改为列出已探测路径并明确「勿盲目重新部署以免
  数据分叉，设 M10_PUBLISHER_HOME 指向实际库位置」。E2E 复刻现场场景
  （稳定目录有库+无 env/marker+全新市场目录）通过；真机 MCP stdio 冒烟
  list_categories 正常返回

## 0.1.36 - 2026-12-14

- fix(spa+webapp): **预览层三处小瑕疵**——① 全部 4 处 createObjectURL 补
  revokeObjectURL（预览层另存回退/产物页另存/产物页导出/诊断包导出，延时 4s
  兼容下载启动），每次保存不再泄漏 blob 句柄；② 另存 HTML 无标题时文件名从
  路径派生（如 webapp-21.html），不再产出「预览.html」；③ 注入函数
  m10PubSaveHtml/m10PubExportXls 返回 true/false，顶栏按返回值提示——导出
  无数据行（函数内 alert + return false）不再误报「已导出」

## 0.1.35 - 2026-12-14

- feat(spa): **预览层顶栏改版——另存 HTML / 导出 Excel 上移 + 🌐 移除**。
  两枚导出按钮上移到顶栏常驻位（最大化左侧），同源直调产物页注入的
  m10PubSaveHtml/m10PubExportXls（口径单一），iframe 未就绪时另存回退父文档
  序列化、导出如实提示无快照；🌐 外部程序打开按钮移除（外部打开语义由 ↗
  覆盖——Electron window.open 同链路 shell.openExternal；另存副本由 💾 覆盖）；
  产物页内 #m10-pub-tb 工具条保留。真机验证按钮序/点击下载/最大化常驻/
  EN 态 i18n。设计稿：设计稿-预览层工具栏-另存导出上移-20261214.html
- fix(seed): **移除三个内置演示发布物种子**（001 general-agent / 006 receive-tracking /
  008 po-tracking-agent 的 app_entry INSERT）——用户删除后，旧代码每次启动重放种子
  会把缺行补回来（画廊卡片反复重现，kind 显示 null 即种子重插特征）。0.1.34 哈希
  增量迁移落地后，本次改动文件按新哈希重跑一次，此后删了不再回来；新装库也不再
  内置这三条。agent/权限种子保留（不可见、不影响平台 assistant 能力与权限基建）。
  E2E：新装库三条 0 条；真机重启 3/74 applied、画廊 6 条、三条名检索 0 命中

## 0.1.34 - 2026-12-14

- fix(scheduler): **刷新任务调度器字段缺失修复**——SELECT 只取 id，
  last_run_at/interval_minutes 全 undefined → 过滤恒真，所有 enabled 任务每
  60 秒全跑、间隔配置形同虚设。补齐三列后按间隔判定（E2E：30 分钟前跑过+
  间隔 60 不再误触发，2 小时前/从未跑过正常到点）
- feat(db): **home.pointer 稳定目录指针——junction/dev 形态跨换目录升级找回**。
  junction/dev（库在 pkgRoot/data）此前不写 marker，市场换目录升级且旧目录不在
  .pnpm 下时 findPnpmSiblingHome 找不回 → 落空稳定库。现每次解析都把最终 home
  写入 `USERPROFILE/.dsh/m10-publisher/home.pointer`（用户级、不随插件目录替换
  消失），定位链在 marker 之后先探指针。E2E：假 USERPROFILE + dev 库 + 新市场
  目录 → 指针找回、数据完好

## 0.1.33 - 2026-12-14

- feat(db): **数据目录与插件目录解耦——升版/换装不再清库**（用户痛点：每次迭代
  升版「建好的智能体等数据被清理」）。真根因：市场升级把插件装进新目录后
  resolveHome 在新目录找不到库 → 全新空库。改造后定位链：env/marker（显式即
  权威）→ 稳定目录 `USERPROFILE/.dsh/m10-publisher`（新库默认落点）→ 历史部署
  候选（沿用即写 marker）→ **.pnpm 兄弟版本旧库抢救迁移**（data+work 整目录收编
  进稳定目录）。现网 junction/dev 形态库位置不变
- feat(db): **schema_migrations 增量迁移**——按文件内容哈希记录，未变更文件启动
  跳过（首次启动 74 文件基线化登记），此后升级只执行新补丁/内容变更文件（文件
  本身幂等）；老库首轮基线化，数据不动。healthx 新增 schema 水位
  {total,applied,skipped,baselined,home}，schema_failed 修复从未赋值失效的透出
- fix(schema): 两个自上线起每次启动静默失败的文件——002_chat_llm_ddl.sql 的
  SQL Server REPLICATE() 改 SQLite 等价字面量；058_menu_rename_tasks_seed.sql
  补 sys_i18n 存根表（Python 双轨库已有真表时空操作）
- test: scripts/test_migration_e2e.mjs 五场景 20 断言（新装/幂等重启/增量补丁/
  老库基线/兄弟抢救）全过；真机重启验证 home 沿用 D:\M10-Publisher、74/74 基线、
  发布物/分类数据完好

## 0.1.32 - 2026-12-13

- fix(spa): **顶部搜索（命令面板）桌面 webview 不可用修复**——`top:14vh`/
  `max-width:92vw` 在 webview 解析为 0 致面板宽度塌陷不可见，改百分比定位+
  专属动画；编程式 focus 不吸附 → 双段重试聚焦+面板内按下不抢焦点+焦点丢失时
  全局按键转发兜底；动作/无匹配项文案补 i18n。真机全矩阵 17 项断言通过
- fix(spa): **命令面板关闭后遮罩泄漏**——palClose 只删面板不删 mask，关一次
  面板整页点击被遮罩拦截（现场「窗口无反应」根因）；补成对回收
- fix(spa): **悬停结果重建列表致点击落空**——mouseenter 全量 palPaint 重建
  DOM 换掉光标下元素，click 不触发；改 palMark 仅切 class（键盘导航同步）
- fix(spa): **屏目跳转 id 丢失**——候选构建 map 丢 id，go(n.id) 恒 undefined
  兜底回画廊（点任何屏目从未跳转过）；补回后发布管理/统计大屏实测到达
- feat(spa): **中英/主题/时区切换防跳动**——routeTo(keepScroll) 渲染完成后
  恢复滚动位置；RERENDER 模式旧 #view 节点整体搬入新框架，10 个视图骨架屏
  守卫，旧内容原地保留到新数据就绪
- feat(spa): **时区显示优化**——顶部芯片显示 Windows 风格全称+所选时区当前
  时间（15s 走一拍），侧栏底部同显；时区菜单每行右侧显示该时区此刻时间

## 0.1.31 - 2026-12-12

- fix(data): **多方言链路三重 P0 修复**——queryDialect 缺 await unprotectMaybe
  （Promise 直入 JSON.parse，所有 mssql/mysql/pg 查询从未工作过）；dpapi unprotect
  兼容 Buffer/字符串双形态（null 字节致 spawn 参数非法）；runRefreshTask 成功后
  写 {meta,data} 快照到 webapp_file。真机验证：DPAPI 解密→tedious 连接→SQL Server
  认证全链路通（readonly_user 被拒属账号运营）
- feat(scheduler): **刷新任务自动调度器**——60s 扫描 enabled 到点任务执行
  （查询数据源→写 {meta,data} 快照），防重入集合防并发；真机 1 分钟任务自动执行
  last_run_at/ok 留痕
- feat(bridge): client.js 补 m10:open-url 桥分支（OP-9 DSH 内置浏览器标签打开，
  openTab 不可用降级系统浏览器）
- feat(spa): 系统信息页「导出诊断包」按钮（OP-17）——healthx+schema_failed+UA
  一键 JSON 下载；🌐 保存预览副本带渲染态数据；bar 引用修正

## 0.1.30 - 2026-12-12

- feat(panel): **站内预览顶栏 🌐 外部程序打开按钮**——window.open 交 Electron
  shell.openExternal / 系统默认程序（自动找本机打开程序，对齐用户截图的浏览器
  选择器体验）；顺带去除重复 max 按钮
- 预览顶栏最终布局：□ 最大化 / ❐ 还原 · 🌐 外部打开 · ↗ 新窗口 · ✕ 关闭

## 0.1.29 - 2026-12-12

- fix(ui): **分类与菜单「+ 新增分类」按钮失效修复**——onclick 属性引号未闭合致
  点击完全失效；修复后抽屉正常弹出且居中。真机四步 E2E：新增/失效/启用/删除全通过
- fix(ui): **详情/编辑抽屉改为居中弹窗**（原右侧贴边滑出）；修复该 webview 下
  vh 单位解析为 0 的塌陷——max-height 改百分比；预览层 min() 同步改百分比
- fix(routes): **发布条目删除 500 修复**——store.deleteEntry 不存在（undefined
  调用），改复用 tools.js app_delete（三写事务+日志留痕）；真机全生命周期 E2E
  新增/维护/下线/上线/删除全 200，删后 404

## 0.1.28 - 2026-12-12

- feat(spa+data): **打开方式可选（内部/外部窗口）+ 产物页 HTML 另存 / EXCEL 导出**：
  1. **站内全屏预览层**（P0-1 桌面端 Electron deny 弹窗的站内方案收进 upstream）：
     遮罩+顶栏+iframe，ESC/遮罩/✕ 三路关闭，不依赖任何弹窗能力
  2. **打开方式设置卡**（系统信息页顶部）：内部窗口（默认，桌面端推荐）/ 外部窗口
     （系统浏览器，被拦自动回落内部预览）；localStorage 持久化
  3. **产物页平台工具条**（webappPage 合成层注入，m10-pub-* 前缀隔离）：
     💾 另存 HTML（当前渲染态 outerHTML 下载）
     📊 导出 Excel（SpreadsheetML .xls，rows 形状归一化：二维数组/对象数组/单对象/标量）
  4. **右上角 □ 最大化 / ❐ 还原**：fixed 全屏方案（1920×996 铺满视口真机验证）
- fix(panel): main slot 注册对齐 mold/erp 形态 + down 卡同源指引（桌面端 Electron
  deny 弹窗下面板打不开的根因修复）
- 真机验证：预览层五组件齐、最大化 1920×996 铺满、系统信息设置卡两选项、产物页
  数据渲染与导出全通

## 0.1.27 - 2026-12-12

- fix(release): **GitHub 与 npm 一次对齐 + install.ps1 零 Python 前置分支**（决策报告
  2026-12-12 方案 B/§4.4 合并发版）：
  1. 回写 npm `0.1.26` 的历史（0.1.26 为 npm 侧补发版本：0.1.25 丢失
     `scripts/deploy_publisher.ps1` 致包内 install.ps1 死链，npm 侧补回 files 恢复可走通）
  2. **install.ps1 零 Python 前置分支**（方案 B，只插入不删代码）：Mode B 开头检测
     包内 `server/mcp.mjs` + `server/schema/` 同时存在 → 提示「zero-Python build
     detected / no backend deployment needed」→ exit 0——新用户不再被引导安装
     ~300MB 用不上的 Python（0.1.23 起零 Python 化后的死代码路径拦截）
  3. `deploy_publisher.ps1` 维持移出 files（install.ps1 原探测/部署分支保留为
     Python 共存部署的后备路径，前置分支已拦截）
- 验证：`check-version.mjs` 三处版本一致；package.json 无重复键；npm pack
  --dry-run 与 files 白名单一致

## 0.1.26 - 2026-12-12

- fix(release): **0.1.25 丢失 `scripts/deploy_publisher.ps1` 致包内 install.ps1 死链**——
  v0.1.25 去 merge 残留时把该脚本一并移出 files 白名单（意图是摘「零 Python 残留」，
  方向正确），但 install.ps1 未同步修改，仍有 4 处依赖它，其中「未装后端 → 一键部署」
  分支在 `Test-Path` 判空后直接 throw，新用户照 README 第 24 行安装必失败。
  本轮补回 files（包文件数 105 → 106），把「完全卡死」恢复为「可走通」。（npm 侧补发）
- known: install.ps1 的 Python 探测/部署路径在 0.1.23 零 Python 化后已成死代码，
  正确修法是在 npm 包模式直接提示「无需部署，重启 DSH」，由 0.1.27 处理。

## 0.1.25 - 2026-12-12

- fix(release): **package.json 去 merge 残留重复键**（version×2 / files 内
  store_write.js×2 / deploy_publisher.ps1 残留）——市场安装器的严格 JSON 解析器
  遇重复键直接拒装，致 v0.1.24 市场更新失败回退 0.1.23。同时摘除零 Python 残留
  （deploy_publisher.ps1 出 files 清单）。离线安装实测 36s 通过。

## 0.1.24 - 2026-12-12

- fix(tools): **当日第二份报告 11 项修复**（2×P1/6×P2/3×P3）：
  1. **P1-1 api_tables/api_sync 自助刷新闭环**——api_tables 补 job_code/last_status/
     columns/conn_name，conn_code 过滤生效（此前互相指路死循环，交付数据滞后 27h）
  2. **P1-2 同名智能体重复发布** → 409 含条目号（原生 UNIQUE 约束错误直出）
  3. **P2-1 验收残留治理**——#25 下架、#24 描述去「重测」、retest.mjs 头注说明
  4. **P2-2 data_path 剥 UTF-8 BOM**（PowerShell 5 Set-Content 默认带 BOM）
  5. **P2-3 agent + html/data 静默丢弃 → 400**（publish 入口 + update html 分支）
  6. **P2-4 改分类同步 agent.category_code**（双真相源对齐）
  7. **P2-5 MCP app_list 标题回退 agent 名**（P1-7 双实现漂移补齐）+ 按 agent 名搜索
  8. **P2-6 MCP instructions/工具描述补快照形状** {meta,data} 与 D.data.rows 取法
  9. **P3-1 守闸 40904 文案明确 retry_with**（语义不变）
  10. **P3-2 分类 code 拼错 → 400 + 近似候选**（不再静默落未分类）
  11. **P3-3 发布回执带产物自检**（page_bytes/data_bytes/inject_ok）
- fix(data): **/api-connections/data 的 rows 对齐 Python 契约二维数组**——SPA 按
  r[列索引] 解析，此前对象数组全解析成 undefined（「10 行但数据不显示」根因）
- fix(data): 落库行数口径统一——Node apiSync 补写 last_rows；connOut 对历史 NULL
  行回退 warehouse 实际 COUNT（真机：API 连接页「落库 10 行」与真值一致）
- ui(spa): **API 数据表右侧数据窗口底部贴齐视口**——外层 flex stretch +
  min-height calc(100vh-90px)，tblcard 弹性撑满（去 520px 写死）
- fix(panel): main slot 注册对齐 mold/erp 形态——渲染函数直接 iframe（新宿主内核
  下 hooks/generator 形态不再被调用，渲染空被 slot 边界吞掉）+ down 卡同源指引
- 真机验证：API 连接/API 数据表两页真数据（1 连接/1 表/10 行/8.0KB）全渲染一致；
  全套冒烟 110 断言全过

## 0.1.23 - 2026-12-11

- feat(arch): **阶段 8 切流完成——零依赖独立部署包，Python 整体摘除**（对齐
  dsh-erp/dsh-mold「装完即用」同级形态）：
  1. **152 端点全量 Node 化**（管理写层九域 + kb 全生命周期 + dry-run/snapshot/
     warehouse + 管理读层 52 端点）；契约收敛 **DIFF 0 / PASS 53**（超 52 基线）；
     probe-all 152/152 零缺口；五套冒烟 119 断言全绿
  2. **面板基址切流**：client.js PUBLISHER_URL 默认 `m10/`（宿主同源面，iframe/
     探活/信标全落宿主 origin，零 CORS）；SPA api() 基址自适应（/m10 → /m10/api/v1，
     8010 直开兼容保留）
  3. **Python 摘除**：autopilot pythonw/deploy_publisher 链整体删除 → Node
     bootstrap（apply 即初始化：包内 schema/ 73 个 DDL 建库，erp/mold 同款）；
     cordis.patch 摘除 M10_MCP_ENTRY=python 回退与 Python env；launcher.mjs 退役
  4. **零依赖包**：9 个运行时依赖 bundleDependencies 打进 tgz（node_modules
     15548 文件随包，55MB）；pnpm --offline 离线安装实测 10.5s 零网络
  5. **真机四层故障修复**（诊断日志逐层定位）：profile patch 的 aipp insert 行
     被卸载重装清掉（本地 tgz 安装不自动合并 patch）→ 条目不进 boot graph；
     preset 裸调未就绪服务；ctx.get('webServer') 形态错配；backendHome 笔误。
     restart_web.ps1 新增幂等 patch 合并；插件关键路径全链日志
- 真机验收（m10-web profile）：apply→preset→route 全链日志；宿主 3080 同源面
  17 端点全 200；DSH 菜单/面板 iframe/画廊 7 发布物/数据源 3 卡片全渲染

## 0.1.22 - 2026-12-11

- feat(arch): **架构改造**——对齐 dsh-erp/dsh-mold 的 node:sqlite 同源架构（六阶段，
  详见可行性报告）：①发布域同源面（webServer /m10/* 只读+产物页+SPA 兜底）
  ②Node 版 MCP server（server/mcp.mjs，17 工具全功能、零 Python：发布域写路径
  过守闸、warehouse 落库、记忆/知识库关键词面、多方言取数 tedious/mysql2/
  postgres 纯 JS、report_export 四格式 exceljs/docx/pptxgenjs、doc_read 全格式
  pdf-parse/mammoth/xlsx——依赖全部纯 JS 随包分发）③api_sync 真实现（分页/
  截断/landing 对齐/_m10_ 三列）④DPAPI 桥（Node↔Python 密文互通）⑤知识库
  （1024/128 分块 + bi-gram 降级检索）⑥cordis.patch 切 Node MCP 入口
  （DSH_DESKTOP_NODE_EXECUTABLE env 回注 + M10_MCP_ENTRY=python 回退开关）。
  「市场装完即用」体验拉平 erp/mold（有 Python 机器差异收敛为数据面 autopilot
  自动部署；无 Python 机器 MCP 直接可用）。冒烟：stage-1 16、stage-2 22、
  patch 自检 10——全绿；Python 后端双轨保留（8010 链路不变）。
- chore: 发布物零数据隔离审计（HEAD 树/历史/npm 包三面 0 数据文件）+
  .gitignore 运行时产物补全
- fix(deploy): 部署下载瘦身——默认 Light 安装（~300MB），torch 全量改 -Full
  opt-in（现场 1GB+ 下载根因）；clone --depth 1 + 90s 超时兜底
- fix(P0): 12-11 数据面八项修复（warehouse 路由/缺省源/PUT 部分更新/同步空跑/
  html_path/守闸前移/slug 化/2MB 校验）与探活五态+数据保护（详见当日报告）

## 0.1.21 - 2026-12-10

- fix(release): 版本回声对齐 + 发布前一致性断言——server/index.js 回声未随 0.1.20 升版
  跟进（第 4 次漂移）；新增 scripts/check-version.mjs（package.json / server 回声 /
  CHANGELOG 顶部三处校验，不一致非零退出），package.json 挂 prepublishOnly 自动拦截。
- feat(plugin): 市场装完一键拉后端，修「右侧没有部署成功」——根因是包内 install.ps1
  引用不随包分发的 scripts\local_install.ps1（市场用户死路）。现 install.ps1 双模式
  （repo 场景原链路；npm 包场景探测既有后端，未装自动调包内 deploy_publisher.ps1
  一键部署：clone 失败降级 tarball → venv → init_db → 后台启动 → 健康检查）；
  files 白名单补 scripts/deploy_publisher.ps1（实包 13→14 文件）；面板 down 态新增
  「复制一键部署后端命令」按钮；README 新增市场用户部署节。

## 0.1.20 - 2026-12-10

- fix(P0): CORS 放行任意本机回环来源（main.py `allow_origin_regex`）——DSH 桌面宿主
  Web 端口每次启动随机分配（实测 6525/2978/38858/9716），静态白名单仅 Vite 5173，
  宿主 iframe + fetch 跨源被浏览器判无效 CORS，面板长期显示「后端不可达」而
  /health 实际 200；命令行不带 Origin 头测不出（OPTIONS 预检 400→200 为判据）。
  外部来源（evil.com/内网 IP）实测仍拒绝，安全边界不变。
- fix(P0): db_bridge2 行值投影归一化——`INSERT…SELECT (a,b,c) WHERE …` 行值元组在
  SQLite 与 T-SQL 下均非法（row value misused）；translate_sql() 出口拍平外层行值
  括号，三重防误伤（子查询/VALUES 包装、标量括号、非 WHERE 后缀均不动）。
  覆盖 seed 008 十三处写法 + 守卫合并运行时形态；附 6 项单元用例。
  （干净机器实测：init_db 26/26、check_seed 252/252。）
- feat(ops): 离线包三件套——`make_offline_package.ps1`（一条命令产出离线包：源码
  tarball + npm 插件 tgz + pip wheels + SHA256 清单）、`download_offline_package.ps1`
  （无现成离线包的机器一键下载组装，免 git/免凭证）、`deploy_offline.ps1`（6 步断网
  部署：探 Python→解包→venv→离线装依赖→随机 JWT .env→init_db）。三脚本 ASCII-only。

## 0.1.19 - 2026-12-09

- chore(release): 版本号与 npm 已发布的 0.1.19 对齐（维护者在有凭证环境直接发布）。
  含 0.1.12 以来全部修复：Invalid effect 回调式、MCP 去 node 化、面板自愈+探活双通道、
  免管理员自启、种子 008 NULL 安全、部署下载兜底、EOL 规范化。

## 0.1.18 - 2026-12-09

- chore: .gitattributes EOL 规范化（`* text=auto eol=lf` + 二进制标记 + .bat/.cmd/.ps1
  固定 CRLF）——根治 REST API 上传（LF）与 Windows checkout（CRLF）反复分叉导致的
  推送 422/溯源缺口
- docs: README「插件安装」节新增「插件更新（已安装用户必读）」——市场安装一次性固化
  版本、不跟随 latest（曾有机器停在 0.1.0 达 8 天），三种更新方式 + 更新后必须重启 DSH
- scripts/startup_autostart.ps1（免管理员开机自启）与 deploy_publisher.ps1 下载兜底
  （详见 0.1.17 未发布节记录）

## 0.1.17 - 2026-12-09

- feat(P1): 发布台面板自愈——down 态每 5 秒自动重试探活，「DSH 先启动、后端后起来」
  （开机自启时序）时面板自动恢复，无需人工点重试（现场报告 §8 风险 5）。
- feat(P1): 探活双通道——no-cors fetch 受限的渲染进程环境，加隐藏 script 标记信标
  （任一通道确认可达即渲染 iframe）。

## 0.1.16 - 2026-12-08

- docs: 工具数量口径统一 14 → 17（README / launcher.mjs / locale zh+en 市场描述）；
  市场与 README 描述补齐新功能：「发现」自定义网站入口、API 连接落库（服务器 JSON →
  本地 SQLite 仓库，多连接共库）。

## 0.1.15 - 2026-12-08

- fix(P1): MCP 挂载去 node 化——cordis.patch.yml 直连 Publisher .venv Python
  （!!js 探测链定位 Publisher 根：M10_PUBLISHER_HOME → 本包 m10-publisher.home →
  常见盘符；零机器绝对路径），无 node 的机器 17 个工具不再全灭；launcher.mjs 保留备用。
  （env 固化 APP_DB_KIND/M10_ALLOW_DEV_JWT_SECRET/PYTHONIOENCODING/NO_PROXY；
  APP_DB 路径由 config.py REPO_ROOT 锚定，M10_EXPORTS_DIR 相对 cwd=backend。）
- fix(P2): 脚本兼容性三修（zhang 机器实测）——start_backend.cmd 纯 ASCII（cmd OEM 936
  解析 UTF-8 中文注释炸成命令）；local_service.ps1 $action/$Action 同名冲突改 $taskAction、
  RunLevel 枚举 LeastPrivilege→Limited（PS 5.1）；探活重定向 nul→日志文件（部分环境
  >/dev/null 解析失败污染退出码）。
- feat(P3): local_install.ps1 Python 3.12 探测扩展——候选逐一实测版本（PATH python/
  py -3.12/py -0p（含 uv/Astral 托管）/uv python find/常见目录 glob）；新增 -Light
  开关装 requirements-ci.txt 轻量清单（~300MB，向量检索降级关键词）。

## 0.1.14 - 2026-12-07

- fix(P0): 预设注册 effect 改回调式——0.1.13 的同步生成器 yield 了 async register 的
  Promise，cordis 4.1.0 只接受函数作为 disposer → TypeError: Invalid effect → 条目激活
  失败被插件管理器撤销（profile 清单中包消失）。改回「effect 函数返回异步 disposer」形态，
  与方案一报告 §2.1 一致；已装 0.1.13 的机器请直接升级/重装 0.1.14 即可恢复登记。

## 0.1.13 - 2026-12-07

- fix(P0): 干净机器安装修复——恢复 init_db.py/check_seed.py 依赖的 scripts/precheck_009_skill.py
  与 scripts/selfcheck_spec.py（瘦身 bee6068 误删，ModuleNotFoundError）；实测冷启动
  （空库 init_db 0 退出 + check_seed 252/252）。
- fix(P0): 新增 kb_folder 建表 DDL——scripts/ddl/076（init_db 自动执行）+ scripts/ddl_sqlite/061
  镜像；修复发布台「知识库」页 no such table: kb_folder 500；EXPECTED_TABLES 自动纳入。
- feat(P1): client.js 发布台面板三态——探活中/已连接内嵌/后端不可达失败卡（原因+重试+排查提示），
  不再白屏。
- feat(P2): 后端自启产品化——start_backend.cmd 幂等启动器（5 环境变量固化 + 8010 探测）+
  scripts/local_service.ps1（计划任务 install/uninstall/status）+ install.ps1 安装末尾自动注册。
- fix(P3): 演示文档源文件改 ASCII 名 kb_demo.docx（Windows tar 解包中文文件名 GBK 乱码），
  落库展示名不变（平台使用说明.docx）。

## 0.1.12 - 2026-12-07

- fix: 智能体预设 aipp-dsh-inventoryagent 从声明式 bundle patch 迁移到 server/index.js
  编程注册（inject ['agentPresets'] + ctx.effect 生命周期），消除与官方 dsh-web-app 层的
  @deepseek-ai/dsh-agent-preset 跨层重名（dshmarket 诊断页「同名插件」提示）。
  预设 id/order/plugins 不变，功能无损；presets/ 目录与声明式 patch 一并移除，
  谨防与编程注册并存触发 Duplicate agent preset。

## 0.1.11 - 2026-12-05

- **真实数据全量回归**：pytest 65 例 + 三轮 78 项全绿；修复 POST 取数、审核 500、分类兜底、sqlite 数据源、状态口径等问题。
- **i18n 与时区对齐**：文案词典缺口补齐，时间显示与宿主时区口径一致。

## 0.1.10 - 2026-12-05

- **新增「API 连接与数据落库」**（数据与配置组新增两屏）：配置服务器上的 API 地址与凭证（Bearer/Basic/无认证，DPAPI 加密）→ 按同步作业拉 JSON → 落库到**同一个本地 SQLite**（`data/m10warehouse.db`，多连接共库、表名 `api_<conn>_<job>` 命名空间）。
  - 连接复用 `datasource(type='api')`，不新建凭证体系；连接级附加项（默认请求头 / TLS 校验 / 表前缀 / 默认写入模式 / 空结果保护）合并进 conn JSON 密文。
  - 新增 `api_sync_job` + `api_sync_run` 两表（服务层 `ensure_ddl` 幂等建表）：端点路径、查询参数、行集路径、分页（none/offset/page/cursor）、目标表、列映射、写入模式（replace/append/upsert/incremental）、主键、增量水位、间隔、运行留痕（滚动 200 行）。
  - JSON→SQLite 类型推断（INTEGER/REAL/TEXT + datetime/json/bool/mixed/all_null 标注，整小并存不算冲突）、保留列 `_m10_synced_at/_m10_run_id/_m10_hash`、schema 漂移只 `ADD COLUMN` 不改型不删列。
  - **失败语义**：拉取/解析/映射任一失败只记错误行，绝不清空目标表、绝不推进水位；空结果保护默认开；认证连续 3 次失败自动停用作业；同一作业在飞互斥（重复触发即回 `inflight`）。
- **落库数据接回既有消费链路**：warehouse 注册为 `type='sqlite'` 数据源（新增枚举 + engine 分支 + 探活），于是视图、定时采集任务、小程序/大屏数据快照、MCP `ds_query` 全部零改动可用；作业详情「生成快照」可一键把表写入 `webapp_file[data]` 并推进版本水位。
- **MCP 工具 14 → 17**：新增 `api_tables` / `api_sync` / `api_query`（后者直读 warehouse，不依赖数据源行）；`ds_query` 支持 `datasource` 按 code 取源并在误指 API 连接时给出改道提示；`SERVER_INSTRUCTIONS` 数据更新由两条路改为三条路（ERP 定时采集 / API 落库 / 会话 `app_update`）。
- **存量库约束迁移**：`datasource.CK_ds_type` 枚举不含 `sqlite` 时，服务层做幂等表重建（搬数据 + 重建索引 + `foreign_key_check` 校验，失败即退化不阻断），DDL 源文件同步扩枚举。
- 已实测：pytest **54/54**（新增 `tests/test_api_sync.py` 20 例）；真实 HTTP E2E（本地 mock MES：Bearer 401/200、offset 三页 136 行、upsert 不翻倍、增量水位推进、1 分钟间隔由后台线程自动执行、错凭证三连败自动停用、warehouse 聚合 → 大屏快照 → `/webapp/{id}` 注入与轮询）；MCP stdio 探针 `api_tables/api_query/api_sync/ds_query(warehouse)` 全通；浏览器实测新屏（卡片流、606px 抽屉、试运行弹窗建表、数据浏览器）。

## 0.1.9 - 2026-12-05

- **详情抽屉排版修复**：抽屉宽度 404px → 606px（1.5 倍），数据快照与采集任务列表不再挤压；「自动刷新（自动化任务）」整块（标题、任务表、数据源/间隔控件行、SQL 文本框）原先误写在正文容器 `.db` 闭合标签之外，脱离 `padding:16px 20px` 导致贴住抽屉左右边缘，已移回正文内并与元数据表同宽（实测内容左右各 20px，底部按钮仍固定）。
- **发布方法说明与 v0.1.8 实际行为对齐**：系统信息页「数据动态更新」改为发布台打开 `/webapp/{id}` 时自动注入数据脚本 + 30s `/latest` 版本轮询的真实口径，更新数据两条路写明（详情抽屉定时采集 / DSH 会话 `ds_query` → `app_update(entry_id, data=…)`）；小程序与数据大屏类别卡去掉「页面自建轮询/自举脚本」的过期表述；MCP `INSTRUCTIONS` 的数据刷新约定同步。
- **仓库行尾归一**：v0.1.8 期间 GitHub 直连被阻断，部分提交经 REST API 通道按工作区 CRLF 原文补推，与仓库 `core.autocrlf=true` 的 LF 规范不一致；本次以内容等价的本地树合并归一，无内容变化。
- 已实测：pytest 全绿；浏览器断言抽屉 606px、自动刷新区边距与正文同宽、数据源下拉回填正常（ERP 主库 / K3 业务账套）、采集任务行操作列不外溢；系统信息页新文案命中且两处过期句清零。

## 0.1.8 - 2026-12-04

- **新增产物页数据自动刷新（自动化任务）**：`webapp_refresh_task` 表（幂等直灌）+ 采集服务（SELECT-only 校验、≤500 行、错误落 `last_status/last_error` 不中断调度）+ main.py 后台采集线程（30s 扫描到点任务，独立 Session）；端点 CRUD + `POST /{id}/run` 立即采集；SPA 详情抽屉「自动刷新（自动化任务）」区（列表/添加/启停/立即采集/删除，仅页面类显示）。
- **新增 `/webapp/{id}` 真实路由（018 契约落地）**：此前产物页 URL 全部落 SPA 兜底（打开=画廊）；现直出产物 HTML，并服务端合成动态层——注入 `files/data` 数据脚本 + `/latest` 30s 轮询水位自动刷新。
- **数据快照形状统一为 `{meta, data:<载荷>}`**：`app_publish(data)` 与定时采集两写入方共用 `render_adhoc_data_file`；修复采集覆写后动态页读 `s.data` 落空卡「加载中…」。
- **画廊「打开」与详情抽屉按钮按类别分流**：小程序/应用/数据大屏一律 `window.open` 直接开产物网页；智能体保留 DSH 联动（切会话+预填启动提示词）。
- 系统信息页「发布方法」与数据快照能力对齐（按四类详解 + 数据动态更新约定）。
- 已实测：pytest 34/34（新增采集 4 例）；真实 ERP（K3 T_BD_Inventory 297 笔 + 仓位维表 join）逐类重建画廊并三页浏览器联测；定时采集 10 分钟自动刷新链路验证。

## 0.1.7 - 2026-12-04

- **新增数据快照支柱（页面不动、数据动）**：`app_publish/app_update`（MCP）与 `POST/PUT /publish-entries`（HTTP）新增可选 `data` 参数（JSON ≤1MB）——写 `webapp_file[data]`（与采集任务同管道：JSONP 赋值形态 + touch 版本水位），HTML 完全不动；`kind=agent` 传 data 拒绝（40001）、超限/不可序列化拒绝（40001）。
- **在线刷新协议（沿用 018 三方约定）**：页面 fetch `/webapp/{id}/latest` 轮询版本水位，有变注入 `/webapp/{id}/files/data` 读 `M10_DATA_FILES['data']` 渲染；DSH 会话只做提数更新：`ds_query` 取数 → `app_update(entry_id, data=新JSON)`。
- 条目出参新增 `data_files`（name/updated_at），SPA 详情抽屉显示数据快照版本与消费方式；系统信息页补「数据动态更新」约定说明。
- 已实测：pytest 30/30（新增 6 例：发布写快照/更新刷水位且 HTML 不变/JSONP 往返/agent 拒绝/超限拒绝/不可序列化拒绝）；HTTP+MCP E2E 全过（发布带 data→/latest 水位→/files/data 注入文本→app_update 水位前跳+内容更新+HTML 未动→agent 40001）。

## 0.1.6 - 2026-12-04

- **新增发布台 ↔ DSH 宿主联动桥**：嵌入 DSH 时（iframe），发布台「去 DSH 发布」与画廊「打开 / 在 DSH 打开」经 postMessage 驱动宿主——自动切回左侧会话列、打开新会话并预填启动提示词（优先 welcome_prompt，其次 preset_prompts[0]，兜底「打开发布物…」句）。宿主侧 client.js 监听严格校验 `source=m10-publisher`；`layout.selectPanel(null)` + `uiWorkspace.startSession(undefined, {prompt, clearPreviousDraft})` 均软探测，缺服务仅降级不崩。独立访问发布台保持原行为（提示语 / 预览跳转）。
- **编辑发布物支持改类别**：编辑弹窗新增「类别」下拉（智能体/小程序/应用/数据大屏 + 四类差异说明）；`PUT /publish-entries/{id}` 支持 kind（非法值 40001），只改分类口径、不动 agent_code/webapp_id 产物关联；变更写 publish_log 审计留痕。
- 系统信息页新增「发布台是什么 / 四个类别的区别 / 发布方法（按类别详解）」指南（中英双语）。
- 已实测：DSH 面板 iframe 嵌入 Publisher（8010）、桥两动作（切面板+新会话+composer 预填）、负向（无 source 忽略）、SPA 三按钮真实点击消息、类别改/回滚/非法值/审计日志；pytest 24/24。

## 0.1.5 - 2026-12-03

- **修复版本回声滞后**：`server/index.js` 的 `version` 常量自 0.1.3 起未随发版同步（0.1.4 只改了 client.js 端口），包内 `describe()` 诊断输出仍报 0.1.3。现改为与 `package.json` 一致的 0.1.5，后续发版随六步流程同步维护。
- 无功能性变更：0.1.4 的全部行为（Publisher 默认端口 8010、client.js 运行时覆盖 `window.__M10_PUBLISHER_URL__`、MCP 14 工具挂载）保持不变。

## 0.1.4 - 2026-12-03

- **修复面板打开后显示金蝶「创建/注册 管理中心」而非发布台**：0.1.3 的 client.js 把 Publisher 地址硬编码为 `http://127.0.0.1:8000/`，而 8000 正是金蝶 K3Cloud `ManageSite` 站点的默认端口（`C:\Program Files (x86)\Kingdee\K3Cloud\ManageSite`，绑定 `*:8000` / `*:8443`）。装过 K3Cloud 的机器上，左侧菜单点开就是一个金蝶安装向导。
- Publisher 默认端口改为 **8010**，全链同步：`scripts/local_run.ps1`、`scripts/local_install.ps1`、`install.ps1`、`README.md`、`本地部署说明.md`、`docs/PROGRESS.md`、`backend/app/mcp_stdio/__main__.py`（gallery_url）、`glue/index.js`（API BASE）。
- `client.js` 支持运行时覆盖：注入 `window.__M10_PUBLISHER_URL__ = "http://127.0.0.1:8090/"` 即可指向任意实例，默认 8010。
- `glue/` 支持环境变量覆盖：`M10_PUBLISHER_URL`（不含 `/api/v1`）。
- 已实测（本机 8000 被金蝶 ManageSite 占用的环境）：Publisher 起在 8010，面板 iframe 正常渲染发布台；MCP 14 工具注册不受影响。

## 0.1.3 - 2026-12-03

- **修复 0.1.2 在本宿主「菜单缺失 / 14 工具全部消失」（0.1.1/0.1.2 请升级）**：本宿主并不存在 `mcpManager` 服务，0.1.1 引入的 `ctx.mcpManager.register` 自注册方案使入口永久 `pending (waiting for service: mcpManager)`——连锁后果：client 半区不进 boot graph（左侧「M10 工作发布台」菜单消失）+ MCP 不挂载（14 工具不可用）。
- 回归官方挂载形态（宿主 cordis-plugin-development 技能 templates/mcp 同款）：cordis.patch.yml 插入 `@deepseek-ai/dsh-mcp-client`（id: aipp-mcp，serverName: m10，stdio）；launcher.mjs 路径由 `!!js` 表达式激活时求值（`profileContext.dir` + realpath，兼容 marketplace/link 安装；求值失败回退相对路径，不拖垮宿主）。
- server/index.js 改为纯 loader 条目（`inject: []`，apply 为空）：仅承担 client 半区进 boot graph 与预设生效；`describe()` 保留诊断输出。
- 修复 client.js 图标崩溃（slot entry crashed: `jsx is not a function`）：本宿主 client 模块表的 `react/jsx-runtime` 导出形态不可直接调用，改用 `react.createElement`（与官方 dsh-connect-workbuddy 同款）。
- 菜单图标换黑底（#0A0A0A 圆角 + 白色 M），与发布台左上角黑底 logo 统一。
- 已实测：宿主启动无 "entry did not activate" 告警；boot graph 含 dsh-plugin-aipp 与 aipp-mcp；首会话拉起 `node launcher.mjs → python -X utf8 -m app.mcp_stdio`，14 工具注册；左侧菜单「M10 工作发布台」可见，点击即 iframe 嵌入 Publisher（http://127.0.0.1:8000/），界面完整渲染。

## 0.1.2 - 2026-12-02

> 注：本版沿用的 mcpManager 自注册在部分宿主上会让入口 pending（该服务并非所有宿主版本都提供），0.1.3 已回归官方 patch 挂载。

- **修复致命缺陷（0.1.1 不可用，请升级）**：删除 server/index.js 末尾的 `export default { ... }`。cordis 会把默认导出当作插件定义，而该对象不含 `inject`，导致 `ctx.mcpManager` 访问被拒（`cannot get property "mcpManager" without inject`），apply 抛错后 MCP 服务器静默未挂载——表现为市场显示「已安装 / 启用中」，但 14 个工具全部不可用，进程树里没有 `node <插件包>/launcher.mjs`。
- 具名导出（name / inject / apply / describe）是本宿主识别的唯一插件形态，与 dsh-plugin-m10-device-personal 保持一致。
- 已实测：删除后宿主启动即拉起 `node launcher.mjs` → `python -X utf8 -m app.mcp_stdio`，14 工具全部注册成功。
- 新增 DSH 左侧菜单「M10 工作发布台」：client.js 侧边栏条目 + 主面板 iframe 嵌入 Publisher（http://127.0.0.1:8000/）。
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
