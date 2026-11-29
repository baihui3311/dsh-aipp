/**
 * 契约类型定义（任务分解-迭代1.md 第 7 章）。
 * 前端全部业务数据结构与接口信封保持一致；组件内禁止硬编码业务文案（A2）。
 */

/** 统一响应信封：成功 code=0；失败 code 为业务码（7.1 表） */
export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

/** 角色简表（login / me 的 user.roles 元素） */
export interface RoleBrief {
  code: string
  name: string
}

/** 登录用户档案（7.2 login.data.user / GET /auth/me 的 data） */
export interface UserProfile {
  id: number
  username: string
  name: string
  roles: RoleBrief[]
  permissions: string[]
  must_change_pwd: boolean
}

/** POST /auth/login 成功载荷 */
export interface LoginData {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
  refresh_expires_in: number
  user: UserProfile
}

/** POST /auth/refresh 成功载荷（旋转签发新双 token，D-8） */
export interface RefreshData {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
}

/** 目录头部用户块（7.3 data.user） */
export interface CatalogUser {
  id: number
  name: string
  role_label: string
  avatar_text: string
  /** 用户维度对话框显示闸（迭代 15 037 additive；false=企业应用态隐藏输入卡） */
  chat_input_enabled: boolean
}

/** 条目智能体绑定的技能摘要（迭代 11 additive；仅 enabled，供应用入口默认预填「@code+说明」） */
export interface CatalogEntrySkill {
  code: string
  name: string
  description: string | null
}

/** 条目智能体绑定的网页小程序（绑定序首个；供应用欢迎态渲染看板缩略图） */
export interface CatalogEntryWebapp {
  id: number
  title: string
}

/**
 * 分类下已上架智能体条目（7.3 entries 元素）。
 * 迭代 6 增量（D6-13，additive）：icon_svg / preset_prompts / tools_enabled；
 * name/welcome_prompt 取值改走应用覆盖（服务端 COALESCE，渲染口径不变，存量条目零漂移）。
 * 迭代 11 增量：skills / webapp 智能体运行期绑定（无绑定 = 空数组/null，存量条目零漂移）。
 */
export interface CatalogEntry {
  entry_id: number
  agent_code: string
  name: string
  /** 服务端 COALESCE 应用覆盖后仍可为 null（智能体未配置欢迎语，如 proc-dash-agent） */
  welcome_prompt: string | null
  sort: number
  /** 应用图标（null=前端回落分类图标；'<' 开头按 SVG 渲染，否则按 emoji 文本渲染） */
  icon_svg: string | null
  /** 预置提示词 chips（点击=直接发送非回填，≤4 条；空数组=无 chips 态） */
  preset_prompts: string[]
  /** 数据查询工具闸口（D6-12）：false=纯对话应用，该入口会话不下发工具 */
  tools_enabled: boolean
  /** 应用条目维度对话框显示闸（迭代 15 037 additive；false=该条目企业应用态隐藏输入卡，通用智能体恒显示） */
  chat_input_enabled: boolean
  /** 智能体绑定的技能（应用入口默认预填技能+说明） */
  skills: CatalogEntrySkill[]
  /** 智能体绑定的网页小程序（应用欢迎态看板缩略图；null=无绑定） */
  webapp: CatalogEntryWebapp | null
}

/** 一级分类（手风琴）；group_code=null 业务分类默认组，'ai-brain'=AI大脑组（组序 AI大脑在上） */
export interface CatalogCategory {
  code: string
  name: string
  icon_svg: string
  sort: number
  group_code: string | null
  entries: CatalogEntry[]
}

/** 菜单项（dev / sys 面板；badge 为 null 时前端隐藏角标） */
export interface CatalogMenu {
  code: string
  name: string
  icon_svg: string | null
  route: string | null
  badge: number | null
}

/** dev 面板分组（section 变化时渲染分隔线） */
export interface CatalogSection {
  section: number
  menus: CatalogMenu[]
}

/** 快捷操作行为载荷（本期唯一形态 fill_input，契约 7.3） */
export interface QuickActionPayload {
  type: string
  text?: string
}

/** 快捷操作 */
export interface QuickAction {
  code: string
  name: string
  icon_svg: string | null
  action: QuickActionPayload
}

/** 角标统计（未注册的来源返回 null，严禁回填假数字） */
export interface CatalogStats {
  agents: number
  skills: number | null
}

/** GET /app-catalog 成功载荷 —— 前端唯一业务数据来源 */
export interface AppCatalog {
  user: CatalogUser
  app_panel: { categories: CatalogCategory[] }
  dev_panel: { sections: CatalogSection[] }
  sys_panel: { menus: CatalogMenu[] }
  quick_actions: QuickAction[]
  stats: CatalogStats
}

/** 分页信封（7.4 用户分页等场景） */
export interface Page<T> {
  items: T[]
  total: number
  page: number
  size: number
}

/** 用户管理列表元素（7.4，占位页与验收备用） */
export interface AdminUserOut {
  id: number
  username: string
  name: string
  dept_id: number | null
  /** 042 多组织冗余列（由部门推导；名称由列表端点批量补齐） */
  group_id?: number | null
  company_id?: number | null
  group_name?: string | null
  company_name?: string | null
  dept_name?: string | null
  status: string
  roles: Array<RoleBrief & { id: number }>
  last_login_at: string | null
  created_at: string
  web_search_enabled: boolean
  chat_input_enabled: boolean
}

/** 角色（7.5） */
export interface RoleOut {
  id: number
  code: string
  name: string
  description: string | null
  builtin: boolean
  /** 042 组织限定（NULL=不限定=全集团；超级用户 builtin 不受约束） */
  group_id?: number | null
  company_id?: number | null
  group_name?: string | null
  company_name?: string | null
  user_count: number
  permission_ids: number[]
}

/** 权限点（7.5，本期平铺） */
export interface PermissionOut {
  id: number
  code: string
  name: string
  type: string
  parent_id: number | null
  children?: PermissionOut[]
}

// ===== 迭代 2：对话闭环（任务分解-迭代2.md 契约 7.2/7.3） =====

/** 会话摘要（7.3 GET /chat/sessions items 元素；agent_name 实时 join 禁快照）。
 *  迭代 6 增量（P1 R6-14）：source='task' 的会话在历史列表带来源徽标。 */
export interface ChatSessionSummary {
  id: number
  agent_code: string
  agent_name: string
  title: string
  is_pinned: boolean
  last_message_preview: string
  message_count: number
  updated_at: string
  created_at: string
  /** 会话来源（user=用户对话 / task=任务系统会话，迭代 6 §7.5） */
  source: string
}

/** 会话详情（7.3 GET /chat/sessions/{id}；agent_status 供"已下线仅供回看"横幅） */
export interface ChatSessionDetail {
  id: number
  agent_code: string
  agent_name: string
  agent_status: string
  title: string
  is_pinned: boolean
  /** 迭代 10（T26⑤ D10-33③）：绑定专家回显（additive 对齐后端 SessionOut；未绑定/专家已删除回显 null） */
  expert_id?: number | null
  expert_code?: string | null
  expert_name?: string | null
  /** 2026-09-12（027）：会话级通道绑定回显（additive；通道已删除时 channel_name=null） */
  channel_code?: string | null
  channel_name?: string | null
  /** 2.1.48（三档权限）：会话权限档位回显（additive；readonly/auto/full，缺省=auto） */
  permission_mode?: string | null
  created_at: string
  updated_at: string
  /** 会话来源（user=用户对话 / task=任务系统会话）；后端 SessionOut.source 已回显 */
  source?: string
  /** 详情页 hero 的「N 条消息」（2026-10-16 流水页目录改版 additive） */
  message_count?: number | null
}

/** 消息正文（content_json 解析后对象；text 形态） */
export interface ChatMessageContent {
  text: string
}

/**
 * 工具结构化错误（迭代 4 §7.3 tool_end.error / D4-7 content_json.error；禁堆栈透出）。
 * message/target/statement 均由服务端组装并已脱敏，前端只做展示不再拼文案。
 */
export interface ToolCallError {
  code: number
  message: string
  retryable?: boolean
  /** 失败对象（数据源 · 表/视图/模板名），服务端 data.target */
  target?: string | null
  /** 失败的实际执行语句（单行、已截断），服务端 data.statement */
  statement?: string | null
}

/** tool 行消息正文（迭代 4 D4-7：role='tool', msg_type='tool_call' 的 content_json） */
export interface ToolCallContent {
  tool: string
  display: string
  args: Record<string, unknown>
  status: 'ok' | 'error'
  row_count: number
  latency_ms: number
  truncated: boolean
  error: ToolCallError | null
  artifact_id: number | null
}

/** artifact 列元数据（迭代 4 §7.6；artifact.meta_json.columns 元素） */
export interface ArtifactColumn {
  name: string
  data_type: string
}

/**
 * artifact 全量（迭代 4 §7.6 GET /chat/artifacts/{id} 响应 data；
 * 与回放内嵌 artifacts 元素同一序列化函数，D4-8 双路径同口径）。
 */
export interface ArtifactOut {
  id: number
  kind: string
  title: string
  columns: ArtifactColumn[]
  rows: DsPreviewRow[]
  /** kind='report' 时的完整单文件 HTML（2026-09-08 save_report 链；data_table 行恒 null） */
  html?: string | null
  /** kind='report' format=md 时的 Markdown 全文（2026-09-14；HTML 报告/data_table 行恒 null） */
  md?: string | null
  row_count: number
  truncated: boolean
  created_at?: string
}

/**
 * 消息行（7.3 GET /chat/sessions/{id}/messages items 元素；tokens/latency/model 仅 assistant 行有值）。
 * 迭代 4 增量（D4-7/D4-8）：role 扩 'tool'（content 为 ToolCallContent）；
 * assistant 行新增 artifacts 内嵌数组（无产物为空数组，缺省不破坏旧前端）。
 */
export interface ChatMessageOut {
  id: number
  seq: number
  role: 'user' | 'assistant' | 'tool'
  msg_type: string
  // 迭代 10 增量（§7.12）：msg_type='confirm' 时 content 为 ConfirmMessageContent
  content: ChatMessageContent | ToolCallContent | ConfirmMessageContent
  truncated: boolean
  model: string | null
  tokens_in: number | null
  tokens_out: number | null
  latency_ms: number | null
  created_at: string
  /** assistant 行内嵌产物（回放原子性口径，D4-8；live 路径走 GET /chat/artifacts/{id}） */
  artifacts?: ArtifactOut[]
}

/** 会话级 token 用量汇总（批次 N+1；仅消息分页首屏返回，无 ok 调用为 null） */
export interface ChatMessagesUsage {
  last_tokens_in: number | null
  last_tokens_out: number | null
  total_tokens: number
  estimated: boolean
}

/** 消息分页回放载荷（7.3；响应正序，has_more 指示还有更早消息） */
export interface ChatMessagePage {
  items: ChatMessageOut[]
  has_more: boolean
  usage?: ChatMessagesUsage | null
}

// ===== 024 批次5③：管理面会话审计查看器（session:read，2026-09-11） =====

/** 管理面会话列表元素（GET /chat/admin/sessions items；跨用户，含已删除会话） */
export interface AdminSessionSummary {
  id: number
  title: string
  agent_code: string
  status: string
  source: string
  user_id: number
  username: string
  user_name: string
  message_count: number
  created_at: string
  updated_at: string
}

export type AdminSessionListOut = Page<AdminSessionSummary>

/** 管理面会话信息块（GET /chat/admin/sessions/{id} session 字段） */
export interface AdminSessionInfo {
  id: number
  title: string
  agent_code: string
  agent_name: string
  agent_status: string
  status: string
  source: string
  user_id: number
  username: string | null
  user_name: string | null
  is_pinned: boolean
  summary_seq: number | null
  summary: string | null
  initial_state: Record<string, unknown> | null
  expert_id: number | null
  created_at: string
  updated_at: string
}

/** 管理面原始消息行（含撤回墓碑行与 meta_json 全量原样，不脱敏） */
export interface AdminMessageOut {
  id: number
  seq: number
  role: string
  msg_type: string
  content: Record<string, unknown>
  meta: Record<string, unknown> | null
  hidden: boolean
  truncated: boolean
  model: string | null
  tokens_in: number | null
  tokens_out: number | null
  latency_ms: number | null
  created_at: string
}

/** 管理面会话原始详情载荷 */
export interface AdminSessionDetailOut {
  session: AdminSessionInfo
  messages: AdminMessageOut[]
}

/** 会话列表载荷（7.3，复用分页信封） */
/**
 * 流水页页签计数（2026-10-16 目录改版 B1/B2/B3）：列表是分页的（后端 le=100），
 * 前端拿首页数出来的不是全局数，故计数由后端在同一 WHERE 下 GROUP BY 随响应回。
 * 可选：旧 mock 响应不含此字段时按「不显数字」降级（外壳 tabCounts 缺省即不渲染）。
 */
export interface SessionCountMap {
  pinned: number
  user: number
  task: number
}
export type ChatSessionListOut = Page<ChatSessionSummary> & { counts?: SessionCountMap }

/** SSE delta 事件 data（7.2） */
export interface SseDeltaData {
  content: string
}

/** SSE done 事件 data（7.2，唯一终态成功事件；session_id 新建场景回填） */
export interface SseDoneData {
  session_id: number
  message_id: number
  tokens_in: number
  tokens_out: number
  latency_ms: number
  model: string
  context_truncated: boolean
  estimated: boolean
}

/** SSE error 事件 data（7.2；code 仅 50301/50000，文案前端按 code 分支） */
export interface SseErrorData {
  code: number
  message: string
}

/** SSE tool_start 事件 data（迭代 4 §7.3；args 已脱敏：值 ≤50 字符，无凭据无行内容） */
export interface SseToolStartData {
  tool_call_id: string
  tool: string
  display: string
  args: Record<string, unknown>
}

/** SSE tool_end 事件 data（迭代 4 §7.3；与 tool_start 按 tool_call_id 配对） */
export interface SseToolEndData {
  tool_call_id: string
  tool: string
  status: 'ok' | 'error'
  row_count: number
  latency_ms: number
  truncated: boolean
  error: ToolCallError | null
}

/** SSE artifact 事件 data（迭代 4 §7.3；轻量摘要，全量经 GET /chat/artifacts/{id} 拉取，D4-8） */
export interface SseArtifactData {
  artifact_id: number
  kind: string
  title: string
  row_count: number
  truncated: boolean
}

/** SSE round 事件 data（工具轮间隙提示，2026-09-07）：round=即将开始的 LLM 轮次（≥2） */
export interface SseRoundData {
  round: number
}

/** SSE usage 事件 data（C-2 SSE 帧 v2，codex 对照 docs）：每轮真实 LLM 用量（累计值随轮递增） */
export interface SseUsageData {
  round: number
  tokens_in: number
  tokens_out: number
  tokens_in_total: number
  tokens_out_total: number
  estimated: boolean
}

/** POST /chat/completions 请求体（7.2；session_id 为 null 时新建会话）。
 *  迭代 6 增量（D6-12）：entry_id 可选——应用入口 tools_enabled 闸口，未传/null 回落 agent 级默认。
 *  迭代 10 增量（任务分解-迭代10 §7.12，D10-22）：expert_id 可选——会话级专家绑定（chat_session.expert_id 持久化） */
export interface ChatSendIn {
  session_id: number | null
  agent_code: string | null
  input: string
  /** 应用入口 id（app_entry.id；仅新建会话时消费，续聊以会话为准） */
  entry_id?: number | null
  /** 专家 id（expert.id；缺省/null=不绑定专家） */
  expert_id?: number | null
}

/** PUT /chat/sessions/{id} 重命名请求体（trim 1~200 字） */
export interface SessionRenameIn {
  title: string
}

/** PUT /chat/sessions/{id}/pin 请求体 */
export interface SessionPinIn {
  is_pinned: boolean
}

/** POST /auth/change-password 请求体（7.2，R2-10） */
export interface ChangePasswordIn {
  old_password: string
  new_password: string
}

// ===== 迭代 3：DS 连接器（任务分解-迭代3.md 契约 7.2/7.3） =====

/** DS 状态（懒心跳缓存列；仅 test 接口回写，列表/详情纯读，D3-11） */
export type DatasourceStatus = 'untested' | 'connected' | 'error' | 'disabled'

/** 连接测试三分类原因码（D3-4；失败响应体携带，成功回写 ok） */
export type DsTestReason = 'ok' | 'unreachable' | 'auth_failed' | 'db_denied'

/**
 * DS 列表/详情元素（7.2；view_count=active 视图数）。
 * 响应永不含 password 与 conn_json_encrypted 字段（序列化白名单，A1④）。
 */
export interface DatasourceItem {
  id: number
  name: string
  code: string
  type: string
  host: string
  port: number
  database: string
  auth_type: string
  username: string | null
  readonly: boolean
  status: DatasourceStatus
  last_test_at: string | null
  last_test_reason: DsTestReason | null
  remark: string | null
  view_count: number
  grant_count: number
  created_at: string
  updated_at: string
}

/** 用户-数据源授权行（GET /datasources/{id}/grants 列表项，迭代 13） */
export interface DatasourceGrantItem {
  id: number
  user_id: number
  username: string
  datasource_id: number
  datasource_name: string
  created_at: string
}

/** 授权候选用户（GET /datasources/grant-users 列表项） */
export interface GrantUserItem {
  id: number
  username: string
  display_name: string | null
}

/** GET /datasources 成功载荷 */
export interface DatasourceListOut {
  items: DatasourceItem[]
}

/** GET /datasources/options 候选项（018 采集任务绑定面；仅列 active 视图；挂 datasource:read） */
export interface DatasourceViewOption {
  id: number
  name: string
}

export interface DatasourceOption {
  id: number
  name: string
  views: DatasourceViewOption[]
}

export interface DatasourceOptionsOut {
  items: DatasourceOption[]
}

/** POST /datasources 请求体（分解字段，D1；password 必填 1~128 字，录入即加密不回显） */
export interface DatasourceCreateIn {
  name: string
  code: string
  type: string
  host: string
  port: number
  database: string
  auth_type: string
  username: string
  password: string
  remark?: string
}

/** PUT /datasources/{id} 请求体（无 code 字段不可改；password 缺省/空串=保持不变，非空=整体重置，D5） */
export interface DatasourceUpdateIn {
  name?: string
  type?: string
  host?: string
  port?: number
  database?: string
  auth_type?: string
  username?: string
  password?: string
  remark?: string
}

/** POST /datasources/{id}/test 成功载荷（不走错误码：200 + reason_code 三分类） */
export interface DsTestOut {
  success: boolean
  latency_ms: number
  reason_code: DsTestReason | null
}

/** 视图列元数据（注册快照 / 实时读 / 预览列头共用；ordinal 仅实时读携带） */
export interface DsViewColumn {
  name: string
  data_type: string
  is_nullable?: boolean
  ordinal?: number
}

/** 已注册视图元素（7.3；columns 为注册时快照，解析失败置 null） */
export interface DsViewItem {
  id: number
  view_name: string
  display_name: string
  description: string | null
  columns: DsViewColumn[] | null
  status: 'active' | 'unregistered'
  registered_at: string
}

/** GET /datasources/{id}/views 成功载荷 */
export interface DsViewListOut {
  items: DsViewItem[]
}

/** POST /datasources/{id}/views 注册请求体（view_name 两段式正则校验） */
export interface DsViewRegisterIn {
  view_name: string
  display_name: string
  description?: string
}

/** GET /datasources/{id}/views/{vid}/columns 成功载荷（实时读，R3-06） */
export interface DsViewColumnsOut {
  columns: DsViewColumn[]
}

/** 预览数据行（二维数组，列序与 columns 对齐；datetime=ISO 8601 UTC，NULL 原样） */
export type DsPreviewRow = Array<string | number | boolean | null>

/** POST /datasources/{id}/views/{vid}/preview 成功载荷（R3-07；truncated=请求 limit>100 被裁到 100） */
export interface DsPreviewOut {
  columns: DsViewColumn[]
  rows: DsPreviewRow[]
  row_count: number
  truncated: boolean
  latency_ms: number
}

/** GET /datasources/{id}/scan-views 成功载荷（R3-15；扫描失败 scan_error=true 不阻塞手工录入） */
export interface DsScanViewsOut {
  view_names: string[]
  scan_error?: boolean
}

// ===== 2026-09-10 表直查（免注册视图直读表；挂 datasource:manage） =====

/** 数据源基础表元素（sys.tables + 行数估计） */
export interface DsTableItem {
  name: string
  table_type: string
  /** 行数估计；dm 不可用回退纯表名清单时为 null（显示 -） */
  row_count: number | null
}

/** GET /datasources/{id}/tables 成功载荷 */
export interface DsTableListOut {
  tables: DsTableItem[]
  table_count: number
  latency_ms: number
}

/** POST /datasources/{id}/tables/preview 成功载荷（列类型 unknown，其余同视图预览） */
export interface DsTablePreviewOut extends DsPreviewOut {
  table: string
}

/** GET /datasources/{id}/table-regs 行项（2026-09-10 数据表局部注册） */
export interface DsTableRegItem {
  id: number
  table_name: string
  created_at: string | null
}

// ===== 迭代 4：SQL 模板（任务分解-迭代4.md 契约 7.5；挂 datasource:manage） =====

/** 模板参数类型枚举（D4-9④；与服务端 params_json schema 同口径） */
export type TemplateParamType = 'string' | 'int' | 'decimal' | 'date' | 'datetime'

/** 模板参数声明（params_json 元素；pattern 仅 string 类型可配，须为合法正则） */
export interface TemplateParamDecl {
  name: string
  type: TemplateParamType
  required: boolean
  pattern: string | null
  example: string | null
}

/** SQL 模板元素（GET /datasources/{id}/templates items 元素；含全状态供启停管理） */
export interface SqlTemplate {
  id: number
  code: string
  name: string
  description: string | null
  sql_text: string
  params: TemplateParamDecl[]
  status: 'active' | 'disabled'
  created_at: string
  updated_at: string
}

/** GET /datasources/{id}/templates 成功载荷 */
export interface TemplateListOut {
  items: SqlTemplate[]
}

/** POST /datasources/{id}/templates 注册请求体（code ^[a-z0-9-]{2,64}$ 保存后不可改） */
export interface TemplateCreateIn {
  code: string
  name: string
  description?: string
  sql_text: string
  params: TemplateParamDecl[]
}

/** PUT /datasources/{id}/templates/{tid} 请求体（无 code 字段不可改；status 可选启停） */
export interface TemplateUpdateIn {
  name?: string
  description?: string
  sql_text?: string
  params?: TemplateParamDecl[]
  status?: 'active' | 'disabled'
}

/** POST /datasources/{id}/templates/{tid}/test 请求体（键为声明的参数名） */
export interface TemplateTestIn {
  params: Record<string, unknown>
}

/** POST /datasources/{id}/templates/{tid}/test 成功载荷（口径同 preview；≤100 行护栏） */
export interface TemplateTestOut {
  columns: DsViewColumn[]
  rows: DsPreviewRow[]
  row_count: number
  truncated: boolean
  latency_ms: number
}

// ===== 迭代 5：管理后台（任务分解-迭代5.md 契约 7.2~7.5） =====

/** 用量统计维度枚举（契约 7.2；P0=day/user，P1=model/agent）。
 *  迭代 10 增量（任务分解-迭代10 §7.11 既有扩展）：+channel（stats_service DIMS 五元组，T09；
 *  dim=channel key=channel_code，悬挂归 unknown 同 agent 口径） */
export type UsageDim = 'day' | 'user' | 'model' | 'agent' | 'channel'

/** 用量聚合公共字段（summary 与行共用；est_ratio/fail_rate 保留 3 位小数，D5-5） */
export interface UsageMetrics {
  calls: number
  tokens_in_real: number
  tokens_in_est: number
  tokens_out_real: number
  tokens_out_est: number
  est_ratio: number
  error_count: number
  fail_rate: number
}

/**
 * 用量聚合行（契约 7.2）：dim=day key=YYYY-MM-DD；dim=user key=user_id、label=姓名（用户名）
 * （删用户兜底「用户#id」）；dim=model key=model；dim=agent key=agent_code（悬挂归 unknown）。
 * tool_calls 仅 dim=day 时行内追加（P1，tool.invoke 同范围按日计数并入）。
 */
export interface UsageRow extends UsageMetrics {
  key: string | number
  label: string | null
  tool_calls?: number
}

/** GET /stats/usage 成功载荷 */
export interface UsageOut {
  dim: UsageDim
  from: string
  to: string
  summary: UsageMetrics
  rows: UsageRow[]
}

/** 审计日志行（契约 7.3；detail_json 全量原文不截断，摘要 80 字为前端展示层行为，PRD D3） */
export interface AuditLogItem {
  id: number
  user_id: number | null
  username: string | null
  name: string | null
  action: string
  target: string
  ip: string | null
  /** 真实库可空（如部分 auth.* 行无 detail）；摘要/展开按空值守卫，T05 联调实证 */
  detail_json: string | null
  created_at: string
}

/** GET /audit/logs 成功载荷（复用分页信封） */
export type AuditLogPage = Page<AuditLogItem>

/** GET /audit/operators 元素（D5-15 操作者下拉） */
export interface AuditOperator {
  user_id: number
  username: string
  name: string
}

/** 策略可写字段（PUT /security/policy 全字段替换；范围与 CHECK 同域） */
export interface SecurityPolicyIn {
  pwd_min_length: number
  pwd_require_upper: boolean
  pwd_require_lower: boolean
  pwd_require_digit: boolean
  pwd_history_count: number
  pwd_expire_days: number
  login_fail_threshold: number
  login_lock_seconds: number
  session_retention_days: number
}

/** GET /security/policy 成功载荷（purge_last_run_at/updated_* 只读，PUT 不接受写入） */
export interface SecurityPolicyOut extends SecurityPolicyIn {
  purge_last_run_at: string | null
  updated_at: string
  updated_by: number | null
}

/** POST /sessions/purge 成功载荷（dry_run=true 预告计数；false 实际删除数） */
export interface PurgeResult {
  dry_run: boolean
  retention_days: number
  sessions: number
  messages: number
  artifacts: number
  executed_at: string
}

/** GET /system/status 成功载荷（D5-10；db/redis down 时 latency_ms=null 接口仍 200） */
export interface SystemStatusOut {
  version: string
  uptime_seconds: number
  db: { status: string; latency_ms: number | null }
  redis: { status: string; latency_ms: number | null }
  tables: Record<string, number>
  generated_at: string
  /** 迭代 7（契约 §7.6）：「知识库与嵌入」区块；嵌入模型三态/平台分块总量/各库明细/管道队列 */
  knowledge?: KbSystemKnowledge
}

/** 单用户详情（GET /users/{id}，额外含 role_ids，契约 7.4） */
export interface AdminUserDetail extends AdminUserOut {
  role_ids: number[]
}

/** POST /users 请求体（D5-15 缺口封装；密码按策略表校验 40001） */
export interface UserCreatePayload {
  username: string
  name: string
  password: string
  role_ids: number[]
  /** 042：所属部门（集团/公司由服务端按部门推导冗余） */
  dept_id?: number | null
}

/** PUT /users/{id} 请求体（部分更新；自停 40001）。
 *  迭代 10 增量（任务分解-迭代10 §7.2 既有扩展）：+dept_id（dept 须存在且 active，40001）；
 *  迭代 11 增量：+web_search_enabled（每用户联网搜索开关） */
export interface UserUpdatePayload {
  name?: string
  status?: 'active' | 'disabled'
  dept_id?: number | null
  /** 042：部门变更时服务端同步重算集团/公司冗余列 */
  web_search_enabled?: boolean
  chat_input_enabled?: boolean
}

/** POST /roles 请求体（code 保存后不可改；重名 40901） */
export interface RoleCreatePayload {
  code: string
  name: string
  description?: string
  /** 042 组织限定（NULL=不限定=全集团） */
  group_id?: number | null
  company_id?: number | null
}

/** PUT /roles/{id} 请求体（extra='forbid'，R5-13/D5-12：name/description+042 组织限定） */
export interface RoleUpdatePayload {
  name?: string
  description?: string
  group_id?: number | null
  company_id?: number | null
}

// ===== 迭代 6：应用发布 + 调度任务（任务分解-迭代6.md 契约 §7.2~7.5） =====

/** 智能体状态（draft=草稿 / published=已发布 / offline=已下线） */
export type AgentStatus = 'draft' | 'published' | 'offline'

/** 智能体列表元素（§7.2 GET /agents items；entry_count=关联 app_entry 数） */
export interface AgentItem {
  id: number
  code: string
  name: string
  category_code: string | null
  model: string | null
  status: AgentStatus
  version: number
  updated_at: string
  entry_count: number
  channel_code?: string | null // D10-30：绑定模型通道；null/缺省=平台默认通道
  report_enabled?: boolean // 迭代 12：save_report 报告产物工具授权开关（智能体维度，默认 true）
  kb_write_enabled?: boolean // 迭代 14：save_kb_doc 知识库写入工具授权开关（智能体维度，默认 false）
  user_pref_enabled?: boolean // ADK 对照批次：save_user_pref 用户偏好工具授权开关（智能体维度，默认 false）
  memory_enabled?: boolean // ADK 对照批次：save_memory 对话记忆工具授权开关（智能体维度，默认 false）
  api_write_enabled?: boolean // 043：save_data_api 数据 API 生成授权开关（默认 false）
  mcp_write_enabled?: boolean // 043：save_mcp_connection 连接生成授权开关（默认 false）
  skill_write_enabled?: boolean // 031：save_skill 技能生成工具授权开关（智能体维度，默认 false）
  skill_install_enabled?: boolean // 048：install_skill 对话安装技能包授权开关（智能体维度，默认 false）
  alert_write_enabled?: boolean // 036：save_alert 业务预警生成工具授权开关（智能体维度，默认 false）
  task_write_enabled?: boolean // 060：save_task 对话创建定时任务授权开关（智能体维度，默认 false）
  skills?: AgentSkillRef[] // 预绑定技能（运行期并入技能集，D10-21②）
  webapps?: AgentWebAppRef[] // 绑定网页小程序（012，对称技能绑定）
  /** 一行可读摘要（欢迎语优先、回落提示词首行）；能力目录卡片描述槽用，2026-10-16 补 */
  description?: string | null
  /** 护栏声明（max_steps/timeout_sec/readonly…）解析后对象；缺省=未声明 */
  guardrails?: Record<string, unknown> | null
}

/** 智能体已绑定技能引用（AgentItem.skills 元素） */
export interface AgentSkillRef {
  id: number
  code: string
  name: string
}

/** 智能体已绑定网页小程序引用（AgentItem.webapps 元素） */
export interface AgentWebAppRef {
  id: number
  title: string
}

/** 智能体内容字段（definition_json 快照口径：内容字段全量、不含 status/version，共享约定 46） */
export interface AgentDefinition {
  code: string
  name: string
  category_code: string | null
  model: string | null
  system_prompt: string
  welcome_prompt: string | null
  guardrails_json: string | null
  /** 真实后端快照键（agent_service._definition_json 存解析后对象）；guardrails_json 为 mock/表单口径 */
  guardrails?: Record<string, unknown> | null
  channel_code?: string | null // D10-30
}

/** POST /agents 请求体（code ^[a-z0-9][a-z0-9-]{1,63}$，创建后锁定；标记段由服务端自动注入） */
export interface AgentCreateIn {
  code: string
  name: string
  category_code?: string | null
  model?: string | null
  system_prompt: string
  welcome_prompt?: string | null
  guardrails_json?: string | null
  change_note?: string | null
  skill_ids?: number[] | null // 预绑定技能（服务端存在性校验 40001）
  webapp_ids?: number[] | null // 预绑定网页小程序（服务端存在性校验 40001）
  // 2.1.68：能力授权创建态可配（缺省=后端默认：report 开、其余关）
  report_enabled?: boolean
  kb_write_enabled?: boolean
  user_pref_enabled?: boolean
  memory_enabled?: boolean
  skill_write_enabled?: boolean
  skill_install_enabled?: boolean
  alert_write_enabled?: boolean
  task_write_enabled?: boolean
  api_write_enabled?: boolean
  mcp_write_enabled?: boolean
}

/** PUT /agents/{id} 请求体（code 创建后不可改；保存即 version+1 写快照） */
export interface AgentUpdateIn {
  name: string
  category_code?: string | null
  model?: string | null
  system_prompt: string
  welcome_prompt?: string | null
  guardrails_json?: string | null
  change_note?: string | null
  channel_code?: string | null // D10-30：NULL/缺省=平台默认通道
  report_enabled?: boolean // 迭代 12：save_report 授权开关（智能体维度，运行期配置不升版本）
  kb_write_enabled?: boolean // 迭代 14：save_kb_doc 授权开关（智能体维度，运行期配置不升版本）
  user_pref_enabled?: boolean // ADK 对照批次：save_user_pref 授权开关（智能体维度，运行期配置不升版本）
  memory_enabled?: boolean // ADK 对照批次：save_memory 授权开关（智能体维度，运行期配置不升版本）
  skill_write_enabled?: boolean // 031：save_skill 技能生成授权开关（智能体维度，运行期配置不升版本）
  skill_install_enabled?: boolean // 048：install_skill 对话安装技能包授权开关（运行期配置不升版本）
  alert_write_enabled?: boolean // 036：save_alert 业务预警生成授权开关（智能体维度，运行期配置不升版本）
  task_write_enabled?: boolean // 060：save_task 对话创建定时任务授权开关（第二闸 task:manage，不升版本）
  api_write_enabled?: boolean // 043：save_data_api 数据 API 生成授权开关（默认 false）
  mcp_write_enabled?: boolean // 043：save_mcp_connection 连接生成授权开关（默认 false）
  skill_ids?: number[] | null // 缺省=不调整绑定；传列表=全量替换（[] =清空）
  webapp_ids?: number[] | null // 缺省=不调整绑定；传列表=全量替换（[] =清空）
}

/** 智能体版本快照（§7.2 GET /agents/{id}/versions items 元素，倒序） */
export interface AgentVersionItem {
  version: number
  change_note: string | null
  created_by: string | null
  created_at: string
  definition_json: AgentDefinition
}

/** 应用可见性（API 入参 role_ids，服务端翻译为 role_codes 存 visibility_json，D6-13） */
export interface AppVisibility {
  mode: 'all' | 'roles'
  role_ids: number[]
}

/** 应用发布状态（draft=草稿 / published=已上架 / offline=已下线；不做物理删除） */
export type AppPublishStatus = 'draft' | 'published' | 'offline'

/** 应用条目（§7.3 GET /apps items 元素） */
export interface AppItem {
  id: number
  agent_code: string
  agent_name: string
  category_id: number
  category_name: string
  display_name: string | null
  icon_svg: string | null
  welcome_prompt: string | null
  preset_prompts: string[]
  tools_enabled: boolean
  chat_input_enabled: boolean
  visibility: AppVisibility
  publish_status: AppPublishStatus
  published_at: string | null
  sort: number
  updated_at: string
}

/** POST /apps 请求体（PUT /apps/{id} 同形全量替换；preset_prompts ≤4 条且每条 ≤50 字） */
export interface AppUpsertIn {
  agent_code: string
  category_id: number
  display_name: string | null
  icon_svg: string | null
  welcome_prompt: string | null
  preset_prompts: string[]
  tools_enabled: boolean
  chat_input_enabled: boolean
  visibility: AppVisibility
  sort?: number
}

/** 应用分类选项（发布向导「上架分类」下拉；id 与库内 app_category 对齐） */
export interface AppCategoryOption {
  id: number
  code: string
  name: string
}

/** 调度模式（D6-14 简化三模式，不暴露 cron；服务端翻译为 APScheduler 触发器） */
export type ScheduleType = 'interval_hours' | 'daily' | 'weekly'

/** 调度参数（schedule_json：{hours:1..168} / {time:"HH:mm"} / {time:"HH:mm",weekday:1..7}） */
export interface TaskSchedule {
  hours?: number
  time?: string
  weekday?: number
}

/** 运行状态（missed=实例停机错过不补跑，P1 R6-13） */
export type TaskRunStatus = 'running' | 'success' | 'error' | 'timeout' | 'missed'

/** 任务最近运行摘要（§7.4 GET /tasks items.last_run） */
export interface TaskLastRun {
  status: TaskRunStatus
  started_at: string
  finished_at: string | null
}

/** 调度任务（§7.4 GET /tasks items / GET /tasks/{id}；数据范围=本人） */
export interface TaskItem {
  id: number
  name: string
  kind: 'chat' | 'collect'
  agent_code: string | null
  app_entry_id: number | null
  app_display_name: string | null
  input_text: string | null
  webapp_id: number | null
  view_id: number | null
  datasource_id: number | null
  collect_file: string | null
  schedule_type: ScheduleType
  schedule_json: TaskSchedule
  enabled: boolean
  disabled_reason: string | null
  next_run_at: string | null
  last_run_at: string | null
  last_run: TaskLastRun | null
  created_at: string
  updated_at: string
}

/** GET /tasks 成功载荷（enabled_count 供「启用中 N/20」说明行） */
export interface TaskListOut {
  enabled_count: number
  max_enabled: number
  items: TaskItem[]
}

/** POST/PUT /tasks 请求体（PUT 同形全量替换；kind 建后不可改；
 * chat=app_entry_id+input_text 必填，collect=webapp_id 必填+view_id/datasource_id
 * 选填二选一（选视图定点采集/选数据源按数据权限采全部启用视图/都不选=仅刷新
 * 版本水位），交叉混入 40001） */
export interface TaskUpsertIn {
  name: string
  kind?: 'chat' | 'collect'
  app_entry_id?: number | null
  input_text?: string | null
  webapp_id?: number | null
  view_id?: number | null
  datasource_id?: number | null
  collect_file?: string | null
  schedule_type: ScheduleType
  schedule_json: TaskSchedule
  enabled: boolean
}

/** POST /tasks/{id}/run 成功载荷（fire-and-forget；前端行内轮询 runs 首行至终态） */
export interface TaskRunStart {
  run_id: number
  status: string
}

/** 运行历史行（§7.4 GET /tasks/{id}/runs items 元素；missed 行 session/tokens/产物=NULL） */
export interface TaskRunItem {
  id: number
  trigger: 'schedule' | 'manual'
  status: TaskRunStatus
  started_at: string
  finished_at: string | null
  latency_ms: number | null
  tokens_in: number | null
  tokens_out: number | null
  artifact_count: number | null
  error_summary: string | null
  session_id: number | null
}

/** GET /tasks/{id}/runs 成功载荷（复用分页信封；started_at DESC + id DESC 稳定分页） */
export type TaskRunPage = Page<TaskRunItem>

/** 运行记录中心行（GET /tasks/runs；join job_task 附任务名，本人范围） */
export interface TaskRunGlobalItem extends TaskRunItem {
  task_id: number
  task_name: string
  /** 仅 GET /tasks/runs/{id}（B4 单读）回；列表元素不含 */
  task_enabled?: boolean
}

export interface RunCountMap {
  running: number
  success: number
  error: number
  timeout: number
  missed: number
}
/** GET /tasks/runs 成功载荷（started_at DESC + id DESC 稳定分页；counts=B2 页签计数） */
export type TaskRunGlobalPage = Page<TaskRunGlobalItem> & { counts?: RunCountMap }

// ============================== 迭代 7：RAG 知识库（契约 §7.2~§7.6 逐字段对齐） ==============================

/** 知识库状态（disabled：检索与注入跳过、绑定保留、文档操作禁止 40001） */
export type KbBaseStatus = 'active' | 'disabled'

/** 知识库（§7.2 GET/POST /kb/bases items 元素；doc_count/chunk_count 为服务端实时 COUNT；
 *  052 增 owner/visibility/my_perm 权限字段） */
export interface KbBase {
  id: number
  name: string
  description: string | null
  embedding_model: string
  status: KbBaseStatus
  doc_count: number
  chunk_count: number
  created_by: number | null
  owner_user_id?: number
  visibility_json?: string | null
  my_perm?: 'read' | 'write' | 'manage' | null
  created_at: string
  updated_at: string
}

/** POST /kb/bases 请求体（name 1..100 同租户唯一 40901；description ≤500） */
export interface KbBaseCreateIn {
  name: string
  description?: string
}

/** PUT /kb/bases/{id} 请求体（全量替换；disabled 库可改基本信息） */
export interface KbBaseUpdateIn {
  name: string
  description?: string
}

/** POST /kb/bases/{id}/toggle 请求体 */
export interface KbBaseToggleIn {
  status: KbBaseStatus
}

/** 文档解析状态（blocked_model=模型未就绪排队等待，不计 failed，PRD §7.2 徽标「等待模型」） */
export type KbDocParseStatus = 'pending' | 'parsing' | 'done' | 'failed' | 'blocked_model'

/** 文档（§7.3 GET /kb/bases/{id}/docs items 元素；054 增可见性与权限字段） */
export interface KbDoc {
  id: number
  base_id?: number
  visibility_json?: string | null
  my_perm?: 'read' | 'write' | null
  file_name: string
  file_ext: string
  file_size_bytes: number
  parse_status: KbDocParseStatus
  error_summary: string | null
  chunk_count: number
  sha256: string
  created_at: string
  updated_at: string
}

/** POST /kb/bases/{id}/docs 成功载荷（multipart 单文件字段 file；同名文件=替换 replaced:true） */
export interface KbDocUploadOut {
  id: number
  file_name: string
  parse_status: 'pending'
  replaced: boolean
}

/** chunk 来源定位（D7-11：pdf={"page":n} / docx={"para_start":n} / xlsx={"sheet":"…","row_start":n}） */
export interface KbChunkMeta {
  page?: number
  para_start?: number
  sheet?: string
  row_start?: number
}

/** 分块（§7.3 GET /kb/docs/{doc_id}/chunks items 元素；按 seq 正序；meta NULL→null） */
export interface KbChunk {
  id: number
  seq: number
  content: string
  token_count: number
  meta: KbChunkMeta | null
}

/** 检索命中项（§7.4；三项得分均为 [0,1] 归一值，degraded 时 vector_score 全 0、fused=keyword_score） */
export interface KbSearchResult {
  chunk_id: number
  doc_id: number
  doc_name: string
  seq: number
  content: string
  token_count: number
  meta: KbChunkMeta | null
  vector_score: number
  keyword_score: number
  fused_score: number
}

/** POST /kb/search 请求体（base_ids 非空且全 active；query trim 1..500；top_k 1..20 默认 6） */
export interface KbSearchIn {
  base_ids: number[]
  query: string
  top_k?: number
}

/** POST /kb/search 成功载荷（degraded=true=关键词单路降级；零结果=200 空 items 非错误） */
export interface KbSearchOut {
  degraded: boolean
  took_ms: number
  engine: string
  items: KbSearchResult[]
}

/** 绑定行（§7.5 GET /kb/bases/{id}/bindings items 元素） */
export interface KbBinding {
  agent_id: number
  agent_code: string
  agent_name: string
  agent_status: string
  created_at: string
}

/** POST /kb/bases/{id}/bindings 成功载荷（UQ 幂等：重复绑定 200 且 bound:false 表示已存在） */
export interface KbBindOut {
  bound: boolean
}

/** 绑定候选（§7.5 GET /kb/agent-options；status IN draft/published，含 general-agent，按 name 排序） */
export interface KbAgentOption {
  code: string
  name: string
  status: string
}

/** 智能体视角只读绑定库（§7.5 GET /agents/{code}/knowledge-bases items 元素） */
export interface KbAgentBaseItem {
  base_id: number
  name: string
  status: KbBaseStatus
  doc_count: number
  chunk_count: number
}

/** 嵌入模型就绪三态（D7-17②；error=加载失败摘要，其余为 null） */
export interface KbEmbeddingModelStatus {
  status: 'ready' | 'not_downloaded' | 'load_failed'
  model: string
  dims: number
  error: string | null
}

/** GET /system/status knowledge 区块（§7.6；PRD §7.4 监控页「知识库与嵌入」卡片的数据来源） */
export interface KbSystemKnowledge {
  embedding_model: KbEmbeddingModelStatus
  total_chunks: number
  chunk_strategy: { chunk_tokens: number; overlap: number }
  queue: { pending: number; parsing: number }
  bases: Array<{ id: number; name: string; doc_count: number; chunk_count: number }>
}

// ============================== 迭代 10：平台能力补齐（任务分解-迭代10 §7 契约派生，T17 一次落盘） ==============================
// 枚举域与 009 DDL CHECK 约束同源（scripts/ddl/009_iter10_ddl.sql）；错误码段位零新增（§7.1）。

// ---------- §7.2 组织架构（/orgs，全挂 org:manage；/orgs/options 闸=user:manage） ----------

/** 部门状态（CK_sys_dept_status 同域；停用仅灰显不删数据） */
export type OrgStatus = 'active' | 'disabled'

/** 组织树节点（GET /orgs/tree 元素；全树一次返回不分页，children 递归） */
export interface OrgNode {
  id: number
  parent_id: number | null
  code: string
  name: string
  sort: number
  /** 042 三级组织：1=集团 2=公司 3=部门 */
  level: number
  status: OrgStatus
  leader_user_id: number | null
  user_count: number
  children: OrgNode[]
}

/** POST /orgs 请求体（code 同租户唯一 40901；parent 不存在 40401） */
export interface OrgCreateIn {
  parent_id?: number | null
  code: string
  name: string
  sort?: number
  leader_user_id?: number | null
}

/** PUT /orgs/{id} 请求体（部分更新；审计 org.update） */
export interface OrgUpdateIn {
  name?: string
  sort?: number
  leader_user_id?: number | null
  code?: string
}

/** PUT /orgs/{id}/move 请求体（成环检测 40001；审计 org.move） */
export interface OrgMoveIn {
  new_parent_id: number | null
}

/** PUT /orgs/{id}/status 请求体（审计 org.disable） */
export interface OrgStatusIn {
  status: OrgStatus
}

/** GET /orgs/{id}/users 元素（选中部门用户列） */
export interface OrgUserItem {
  id: number
  username: string
  name: string
  status: string
}

/** GET /orgs/options 元素（用户编辑页部门下拉素材；闸=user:manage） */
export interface OrgOption {
  id: number
  name: string
  parent_id: number | null
  /** 042 三级组织（1=集团 2=公司 3=部门；用户表单三级联动用） */
  level: number
}

// ---------- §7.3 数据范围（/users/{id}/data-scopes，挂 scope:manage；覆盖式绑定 UQ_user_scope） ----------

/** 范围类型（CK_uds_type 同域：stock=仓库 / dept=部门，dept 含子树展开） */
export type ScopeType = 'stock' | 'dept'

/** 范围值（stock=仓库内码 string；dept=部门 id number） */
export type ScopeValue = string | number

/** GET /users/{id}/data-scopes 元素（用户编辑页「数据范围」Tab 数据源） */
export interface DataScopeBinding {
  id: number
  datasource_id: number
  datasource_code: string
  scope_type: ScopeType
  scope_values: ScopeValue[]
  updated_at: string
}

/** PUT /users/{id}/data-scopes 请求体（覆盖式；空数组=解绑；审计 scope.bind 新旧值集） */
export interface DataScopeBindIn {
  datasource_id: number
  scope_type: ScopeType
  scope_values: ScopeValue[]
}

/** GET /datasources/{id}/scope-options?type=stock|dept 元素（值候选，≤500 截断） */
export interface ScopeOption {
  value: ScopeValue
  label: string
}

/** scope-options 成功载荷 */
export interface ScopeOptionsOut {
  values: ScopeOption[]
}

// ---------- §7.4 技能（/skills，管理挂 skill:manage；candidates 闸=agent:chat） ----------

/** 技能来源（CK_skill_source 同域；market 为 P2 预留；suite=专家套件联动技能） */
export type SkillSource = 'upload' | 'dialog' | 'market' | 'suite'

/** 审核状态（CK_skill_review 同域；has_scripts=1 未 approved 禁 enable，拍板⑧） */
export type SkillReviewStatus = 'pending' | 'approved' | 'rejected'

/** 启用状态（CK_skill_status 同域；停用即 @候选不可见） */
export type SkillStatus = 'enabled' | 'disabled'

/** GET /skills 分页列表元素 */
export interface SkillItem {
  id: number
  code: string
  name: string
  version: string
  source: SkillSource
  review_status: SkillReviewStatus
  status: SkillStatus
  has_scripts: boolean
  triggers: string[]
  created_at: string
  /** 最新维护时间（启用/停用/审核/版本更新时刷新） */
  updated_at?: string
  /** 绑定智能体数（2026-10-16 能力目录改版补的只读透出；缺字段=旧服务端，卡片槽留空） */
  bound_agents?: number
  /** 技能描述（SKILL.md 声明）；能力目录卡片描述槽用，2026-10-16 随列表一并透出 */
  description?: string | null
}

/** GET /skills 查询参数（?status=&source=&keyword=） */
export interface SkillListQuery {
  status?: SkillStatus
  source?: SkillSource
  keyword?: string
  page?: number
  size?: number
}

/** SKILL.md frontmatter（自约束 YAML 子集：name/description/triggers/version 必填，缺项 40001 字段级） */
export interface SkillFrontmatter {
  name: string
  description: string
  triggers: string[]
  version: string
}

/** POST /skills/upload 成功载荷（解析→扫描→落库一步完成；status=disabled/review_status=pending） */
export interface SkillUploadOut {
  id: number
  parse: {
    frontmatter: SkillFrontmatter
    files: string[]
  }
  /** 静态扫描报告（结构随扫描器版本演进，前端按字段守卫渲染） */
  scan_report: Record<string, unknown> | null
  need_review: boolean
}

/** 技能绑定的智能体（GET /skills/{id} bindings 元素） */
export interface SkillAgentBinding {
  agent_id: number
  agent_code: string
  agent_name: string
}

/** 技能授权的角色（GET /skills/{id} grants 元素） */
export interface SkillRoleGrant {
  role_id: number
  role_code: string
  role_name: string
}

/** GET /skills/{id} 详情（SKILL.md 渲染素材+扫描报告+绑定/授权清单） */
export interface SkillDetail extends SkillItem {
  description: string | null
  skill_md: string
  scan_report: Record<string, unknown> | null
  bindings: SkillAgentBinding[]
  grants: SkillRoleGrant[]
}

/** POST /skills/{id}/review 请求体 */
export interface SkillReviewIn {
  action: 'approve' | 'reject'
  comment?: string
}

/** GET /skills/candidates 元素（@唤起候选：持 skill:{code}:use 且 enabled 且 approved；id 供智能体绑定表单） */
export interface SkillCandidate {
  id: number
  code: string
  name: string
  description: string | null
  triggers: string[]
}

/** POST /skills/draft-from-message 请求体（P1 R10-18，闸=skill:manage） */
export interface SkillDraftIn {
  message_id: number
  name?: string
  description?: string
}

/** POST /skills/draft-from-message 成功载荷（frontmatter 预填草稿，另存后走 upload 流） */
export interface SkillDraftOut {
  draft_skill_md: string
}

// ---------- §7.5 命令（/commands，挂 command:confirm；confirm/cancel 头 X-Confirm-Token，D10-17） ----------

/** 命令状态机（CK_wc_status 同域；超时 draft/confirmed→cancelled，D10-24） */
export type CommandStatus = 'draft' | 'confirmed' | 'executed' | 'failed' | 'cancelled'

/** GET /commands 分页列表元素（draft_json 不回显于列表——confirm_token 防护） */
export interface CommandItem {
  id: number
  command_id: string
  scene_code: string
  status: CommandStatus
  agent_code: string | null
  created_by: number
  confirm_by: number | null
  created_at: string
  expire_at: string | null
}

/** GET /commands 查询参数（?status=&scene_code=&page=） */
export interface CommandListQuery {
  status?: CommandStatus
  scene_code?: string
  page?: number
  size?: number
}

/** 命令草稿（detail.draft；confirm_token 字段服务端剥离后返回） */
export interface CommandDraft {
  params: Record<string, unknown>
  preview: string
}

/** GET /commands/{id} 详情（审计链结构随 audit_log 行，前端按字段守卫渲染；字段与后端 get_command_detail 同构） */
export interface CommandDetail extends CommandItem {
  session_id: number | null
  confirm_at: string | null
  executed_at: string | null
  draft: CommandDraft
  result: Record<string, unknown> | null
  audit_trail: Array<Record<string, unknown>>
}

/** POST /commands/{id}/confirm 成功载荷（幂等：已处理直返首次结果不重放；remembered=本次是否新落批准固化规则） */
export interface CommandConfirmOut {
  status: 'executed' | 'failed'
  result: Record<string, unknown> | null
  remembered?: boolean
}

/** POST /commands/{id}/cancel 成功载荷（仅发起人可取消） */
export interface CommandCancelOut {
  status: 'cancelled'
}

/** 确认策略规则（codex 对照 C-3；scope session 行绑定会话，'*' 通配） */
export interface CommandPolicyRule {
  id: number
  scope: 'global' | 'session'
  session_id: number | null
  scene_code: string
  action: string
  table_name: string
  decision: 'allow' | 'prompt' | 'forbidden'
  source: 'seed' | 'approved' | 'manual'
  created_by: number | null
  created_at: string
}

/** GET /commands/policy-rules 查询参数 */
export interface PolicyRuleListQuery {
  scene_code?: string
  scope?: 'global' | 'session'
  page?: number
  size?: number
}

// ---------- §7.6 系统设置（/configs，全挂 config:manage；写后即失效缓存热生效，D10-18） ----------

/** 配置值类型（CK_sys_config_vt 同域；int/bool/json 解析失败 40001 误值不进库） */
export type ConfigValueType = 'string' | 'int' | 'bool' | 'json'

/** GET /configs items 元素（分组展示行） */
export interface ConfigItem {
  cfg_key: string
  cfg_value: string
  value_type: ConfigValueType
  description: string | null
  updated_by: number | null
  updated_at: string
}

/** GET /configs 元素（按 group_code 分组） */
export interface ConfigGroup {
  group_code: string
  items: ConfigItem[]
}

/** PUT /configs/{group}/{key} 请求体（审计 config.update 含旧值→新值） */
export interface ConfigUpdateIn {
  cfg_value: string
}

/** POST /configs 请求体（新键创建；UQ 冲突 40901；审计 config.create） */
export interface ConfigCreateIn {
  group_code: string
  cfg_key: string
  cfg_value: string
  value_type: ConfigValueType
  description?: string
}

// ---------- §7.7 MCP 服务器（/mcp-servers，全挂 mcp:manage；凭证零回显仅 has_auth 布尔） ----------

/** MCP 状态（CK_mcp_status 同域） */
export type McpServerStatus = 'unconfigured' | 'connected' | 'error'

/** GET /mcp-servers 元素 */
export interface McpServerItem {
  id: number
  code: string
  name: string
  endpoint: string
  status: McpServerStatus
  last_test_at: string | null
  last_error: string | null
  has_auth: boolean
  /** 缓存工具数（读 tools_json，不触发探测）；缺省/null=从未拉过清单，卡片槽留空不得显示 0 */
  tool_count?: number | null
  /** P1 定向下发（046）：null=全量；{user_ids:[...]}=仅名单内用户 */
  visibility: { user_ids?: number[] } | null
}

/** POST /mcp-servers 请求体（auth JSON→DPAPI 信封落库；UQ code 40901） */
export interface McpServerCreateIn {
  code: string
  name: string
  endpoint: string
  auth?: Record<string, unknown>
  visibility?: { user_ids?: number[] } | null
}

/** PUT /mcp-servers/{id} 请求体（auth 缺省=不变） */
export interface McpServerUpdateIn {
  name?: string
  endpoint?: string
  auth?: Record<string, unknown>
  visibility?: { user_ids?: number[] } | null
}

/** POST /mcp-servers/{id}/test 成功载荷（协议级 initialize 探测，5s 超时；回写 status/last_*） */
export interface McpTestOut {
  ok: boolean
  reason?: string
}

/** GET /mcp-servers/{id}/tools tools 元素（P1 R10-19 tools/list 缓存；写类工具不注册） */
export interface McpToolItem {
  name: string
  description: string | null
  readonly: boolean
}

/** GET /mcp-servers/{id}/tools 成功载荷 */
export interface McpToolsOut {
  tools: McpToolItem[]
}

// ---------- §7.8 API 密钥（/api-keys，全挂 apikey:manage；明文仅签发响应一次，哈希零回显） ----------

/** API 密钥状态（CK_api_key_status 同域；吊销即 40102） */
export type ApiKeyStatus = 'active' | 'revoked'

/** GET /api-keys 元素 */
export interface ApiKeyItem {
  id: number
  name: string
  key_prefix: string
  scope: string[]
  expire_at: string | null
  status: ApiKeyStatus
  last_used_at: string | null
  call_count: number
  created_at: string
}

/** POST /api-keys 请求体（scope 元素⊆创建人实时权限且须为存在权限点，越权 40001） */
export interface ApiKeyCreateIn {
  name: string
  scope: string[]
  expire_at?: string | null
}

/** POST /api-keys 成功载荷（api_key 明文全平台唯一一次返回） */
export interface ApiKeyCreatedOut {
  id: number
  api_key: string
}

// ---------- §7.9 插件（/plugins，全挂 plugin:manage；安装即解包注册内含技能包） ----------

/** 插件状态（CK_plugin_status 同域；停用联动内含技能停用） */
export type PluginStatus = 'installed' | 'enabled' | 'disabled' | 'uninstalled'

/** plugin.json manifest（name/version/contains.skills[] 必填 40001） */
export interface PluginManifest {
  name: string
  version: string
  contains: {
    skills: string[]
    connectors?: string[]
  }
  lifecycle?: Record<string, unknown>
}

/** GET /plugins 元素（manifest 摘要；description/icon 为能力目录改版补的只读透出，可缺） */
export interface PluginItem {
  id: number
  code: string
  name: string
  version: string
  status: PluginStatus
  description?: string | null
  icon?: string | null
  contains: { skills: string[]; connectors?: string[] }
  created_at: string
}

/** POST /plugins/upload 成功载荷（multipart zip 含 plugin.json） */
export interface PluginUploadOut {
  id: number
  manifest: PluginManifest
  skills_registered: string[]
}

// ---------- §7.10 专家（/experts，管理挂 expert:manage；/experts/options 闸=agent:chat） ----------

/** 专家状态（CK_expert_status 同域） */
export type ExpertStatus = 'active' | 'disabled'

/** SOUL 卡 persona 三段（persona_json；三段必填 40001） */
export interface ExpertPersona {
  role: string
  tone: string
  boundary: string
}

/** GET /experts 元素（skills=技能 code 数组） */
export interface ExpertItem {
  id: number
  code: string
  name: string
  status: ExpertStatus
  skills: string[]
  kb_base_id: number | null
  model_name: string | null
  /** 2026-10-16 能力目录改版：列表即出全量只读字段（契约 §7.10 本就不分页），
   *  卡片描述槽与整页详情直接读人设，不再需要前端自造缓存 */
  persona?: ExpertPersona
  system_prompt?: string
  model_params?: Record<string, unknown> | null
  created_by?: number | null
  created_at?: string
  updated_at?: string
}

/** POST /experts 请求体（skill_ids 存在性校验 40001；审计 expert.create） */
export interface ExpertCreateIn {
  code: string
  name: string
  persona: ExpertPersona
  system_prompt: string
  skill_ids: number[]
  kb_base_id?: number | null
  model_name?: string | null
  model_params?: Record<string, unknown> | null
}

/** PUT /experts/{id} 请求体（同上可选；审计 expert.update） */
export interface ExpertUpdateIn {
  name?: string
  persona?: ExpertPersona
  system_prompt?: string
  skill_ids?: number[]
  kb_base_id?: number | null
  model_name?: string | null
  model_params?: Record<string, unknown> | null
}

/** GET /experts/options 元素（对话专家选择器） */
export interface ExpertOption {
  id: number
  code: string
  name: string
}

/** GET /agents/options 元素（对话智能体选择器；仅 published，闸 agent:chat） */
export interface AgentOption {
  id: number
  code: string
  name: string
}

/** GET /model-channels/options 元素（2026-09-12 会话级通道选择器；仅 active，闸 agent:chat；
 *  最小白名单零 base_url/零密钥材料——后端序列化白名单保证） */
export interface ModelChannelOption {
  id: number
  code: string
  name: string
  provider: string
  model_name: string
  is_default: boolean
}

/** POST /experts/suite/install 响应（op=create|update；套件联动技能一步装齐） */
export interface ExpertSuiteInstallOut {
  op: 'create' | 'update'
  expert: { id: number; code: string; name: string; status: string }
  skills_installed: { code: string; name: string; version: string }[]
}

// ---------- §7.11 模型通道（/model-channels，全挂 model:manage；密钥零回显仅 has_key 布尔，D10-20） ----------

/** 通道状态（CK_mc_status 同域；故障 50301 不静默换路，N11） */
export type ModelChannelStatus = 'active' | 'disabled' | 'error'

/** GET /model-channels 元素 */
export interface ModelChannelItem {
  id: number
  code: string
  name: string
  provider: string
  base_url: string
  model_name: string
  is_default: boolean
  status: ModelChannelStatus
  /** R-codex-fix B-2：流式读空闲超时（ms）；null=平台口径（网关回退 settings） */
  stream_idle_timeout_ms: number | null
  /** R-codex-fix B-2：同模型重试档位 0..4；null=1（现行 [主,主,回退] 链） */
  request_max_retries: number | null
  last_test_at: string | null
  last_error: string | null
  has_key: boolean
  /** 显式绑定到该通道的智能体数（按 agent.channel_code 聚合）；缺省=旧服务端未透出 */
  used_by_agents?: number
}

/** POST /model-channels 请求体（api_key→DPAPI 信封；UQ code 40901） */
export interface ModelChannelCreateIn {
  code: string
  name: string
  provider: string
  base_url: string
  model_name: string
  api_key: string
  stream_idle_timeout_ms?: number | null
  request_max_retries?: number | null
}

/** PUT /model-channels/{id} 请求体（api_key 缺省=不变；调优参数显式 null=重置平台口径） */
export interface ModelChannelUpdateIn {
  name?: string
  base_url?: string
  model_name?: string
  api_key?: string
  status?: 'active' | 'disabled'
  stream_idle_timeout_ms?: number | null
  request_max_retries?: number | null
}

/** POST /model-channels/{id}/test 成功载荷（轻量连通 10s 护栏；回写 status/last_*） */
export interface ModelChannelTestOut {
  ok: boolean
  latency_ms?: number
  reason?: string
}

// ---------- §7.12 对话/SSE 扩展（chat 链路；确认卡片 R10-08 + meta_json 扩充 D8-9④ 同列合并） ----------

/** meta_json 技能命中项（D10-21；仅技能触发轮出现） */
export interface SkillHit {
  code: string
  name: string
}

/**
 * 对话终态 meta_json 扩充（各字段仅在对应机制触发轮出现，空轮零开销）：
 * skill_hits（D10-21）/ scope_filtered+scope_views（D10-14）/ channel_code（D10-20，llm_call_log 同源）。
 * 消费点归 T19/T20/T23（stores/chat.ts 本期零改动，T17 仅落类型）。
 */
export interface ChatTurnMeta {
  skill_hits?: SkillHit[]
  scope_filtered?: boolean
  scope_views?: string[]
  channel_code?: string
}

/**
 * 确认卡片消息正文（assistant 行 msg_type='confirm' 的 content_json，R10-08）：
 * confirm_token 仅下发会话发起人；确认/取消后服务端 PUT 就地更新为回执终态（status/result）。
 * command_id 与 write_command.command_id（UQ 编码）同源；确认调用路径参数为行 id，以服务端下发为准。
 */
export interface ConfirmMessageContent {
  command_id: number | string
  /** 写命令整数主键（E2E 实证补增：confirm/cancel 路由参数；旧回放消息缺省） */
  command_pk?: number
  scene_code: string
  title: string
  params: Record<string, unknown>
  /** 预览载荷（后端 command_executor preview 为 Dict[str, Any]，实测亦兼容字符串；T26⑤ D10-33② 放宽） */
  preview: Record<string, unknown> | string
  expire_at: string | null
  confirm_token: string
  /** 回执终态（确认/取消/超时后就地更新；起草态缺省） */
  status?: CommandStatus
  result?: Record<string, unknown> | null
}

/**
 * SSE confirm 卡片事件 data（§7.12：起草落库后下发；前端按 message_id 就地更新卡片）。
 * 后端实帧平铺（T10 实测：chat_service sse_frame("confirm", {tool_call_id, message_id, **card})——
 * 无 session_id、无嵌套 content；T26⑤ D10-33① 以后端为权威平铺化）；
 * store pushConfirmCard 嵌套守卫保留作防御。
 */
export type SseConfirmData = {
  tool_call_id: string
  message_id: number
} & ConfirmMessageContent

// ---------- §7.13 网页小程序（/webapps，迭代 11：发布/管理挂 webapp:manage，详情挂 agent:chat） ----------

/** GET /webapps 分页列表元素（列表不回显 html——详情接口 GET /webapps/{id} 按需拉取） */
export interface WebAppItem {
  id: number
  title: string
  description: string | null
  source_agent_code: string | null
  source_artifact_id: number | null
  created_at: string
  updated_at: string
  /** 数据文件数（服务端整页 GROUP BY，2026-10-16 能力目录改版补）；缺省=旧服务端 */
  data_file_count?: number
}

/** GET /webapps 查询参数（?keyword=&agent_code=&page=&size=） */
export interface WebAppListQuery {
  keyword?: string
  agent_code?: string
  page?: number
  size?: number
}

/** POST /webapps 请求体（来源=artifact kind='report' 的 html 快照；发布即快照，产物更新需重新发布） */
export interface WebAppPublishIn {
  artifact_id: number
  title?: string
  description?: string
}

/** PUT /webapps/{id} 请求体（title 缺省=不改；description null=不改、空串=清空） */
export interface WebAppUpdateIn {
  title?: string
  description?: string | null
}

/** GET /webapps/{id} 详情（含 html 全文 + 数据文件摘要；闸=agent:chat，登录即可看） */
export interface WebAppDetail extends WebAppItem {
  html: string
  files: WebAppFileBrief[]
}

/** 数据文件摘要行（018：name/kind/updated_at，不含 content） */
export interface WebAppFileBrief {
  name: string
  kind: string
  updated_at: string
}

/** GET /webapps/{id}/latest 轻量版本载荷（全屏页 30s 轮询；updated_at 或任一文件时间戳变化 → 重取详情重组 srcdoc） */
export interface WebAppLatest {
  id: number
  updated_at: string
  files: Record<string, string>
}

/** GET /webapps/options 候选项（采集任务绑定面；仅本人发布 webapp，created_by 收窄） */
export interface WebAppOption {
  id: number
  title: string
}

// ---------- API 管理（迭代 13，/apis；管理面挂 api:manage，执行挂 api:invoke） ----------

/** GET /apis/connectors 行：接入程序（password 永不回显，仅 has_password） */
export interface ApiConnectorItem {
  id: number
  name: string
  code: string
  base_url: string
  auth_mode: 'k3cloud' | 'm10cloud'
  acct_id: string | null
  username: string | null
  has_password: boolean
  description: string | null
  enabled: boolean
  endpoint_count: number
  created_at: string | null
  updated_at: string | null
}

/** POST/PUT /apis/connectors 请求体（password 留空=保持不变） */
export interface ApiConnectorSaveIn {
  name: string
  code?: string
  base_url: string
  auth_mode?: 'k3cloud' | 'm10cloud'
  acct_id?: string | null
  username?: string | null
  password?: string | null
  description?: string | null
  enabled?: boolean
}

/** POST /apis/connectors/{id}/test 响应：连接测试（按 auth_mode 真实登录探针） */
export interface ApiConnectorTestOut {
  ok: boolean
  message: string
}

/** GET /apis/endpoints 行：接口调用定义 */
export interface ApiEndpointItem {
  id: number
  connector_id: number
  connector_name: string | null
  name: string
  path: string
  params_json: string | null
  description: string | null
  enabled: boolean
  grant_count: number
  created_at: string | null
  updated_at: string | null
}

/** POST/PUT /apis/endpoints 请求体 */
export interface ApiEndpointSaveIn {
  connector_id?: number
  name: string
  path: string
  params_json?: string | null
  description?: string | null
  enabled?: boolean
}

/** GET /apis/endpoints/{id}/grants 行：用户-接口授权 */
export interface ApiGrantItem {
  id: number
  user_id: number
  username: string | null
  endpoint_id: number
  endpoint_name: string | null
  created_at: string | null
}

/** GET /apis/grant-users 行：授权候选用户 */
export interface ApiGrantUser {
  id: number
  username: string
  display_name: string | null
}

/** GET /apis/connectors、/apis/endpoints 列表响应 */
export interface ApiListOut<T> {
  items: T[]
}

/** POST /apis/endpoints/{id}/execute 响应（028 起 record_id=对方系统回写的表序号 ID） */
export interface ApiExecuteOut {
  success: boolean
  latency_ms: number
  message: string | null
  record_id: string | null
  data: unknown
}

/** GET /apis/data-records 单行（028：API 执行数据日志） */
export interface ApiDataRecordItem {
  id: number
  endpoint_id: number | null
  endpoint_name: string
  connector_name: string
  username: string
  parameters: string | null
  status: 'ok' | 'error'
  http_status: number | null
  latency_ms: number | null
  record_id: string | null
  business_data: string | null
  response_excerpt: string | null
  error_message: string | null
  created_at: string
}

/** GET /apis/data-records 分页响应（counts=B3 页签计数，与列表同 WHERE 不含 status） */
export interface ApiRecordCountMap {
  ok: number
  error: number
}
export type ApiDataRecordListOut = Page<ApiDataRecordItem> & { counts?: ApiRecordCountMap }

/** GET /sync/k3/users 单行（029：星空同步名单，source=k3cloud 的平台用户） */
export interface SyncK3UserItem {
  id: number
  username: string
  name: string
  status: 'active' | 'disabled'
  ext_id: number | null
  updated_at: string | null
}

/** GET /sync/k3/users 响应 */
export interface SyncK3UserListOut {
  items: SyncK3UserItem[]
  total: number
}

/** POST /sync/k3/users 单行动作明细 */
export interface SyncK3RunItem {
  username: string
  name: string
  status: string | null
  action: 'created' | 'updated' | 'unchanged' | 'skipped'
  ext_id: number | null
}

/** POST /sync/k3/users 响应（同步执行结果摘要） */
export interface SyncK3RunOut {
  total: number
  created: number
  updated: number
  skipped: number
  items: SyncK3RunItem[]
}

/* ==================== 同步方案（迭代 15 改版 / 030） ==================== */

/** GET /sync/schemes 行项（k3cloud=内置星空方案；m10cloud=内置本地 M10 CLOUD 方案；datasource=数据源方案） */
export interface SyncSchemeItem {
  id: number
  code: string
  name: string
  description: string | null
  source_type: 'k3cloud' | 'm10cloud' | 'datasource'
  datasource_id: number | null
  ds_name: string | null
  object_name: string | null
  column_map: Record<string, string> | null
  enabled: boolean
  built_in: boolean
  synced_count: number
  created_at: string | null
  updated_at: string | null
}

/** GET /sync/schemes 响应 */
export interface SyncSchemeListOut {
  items: SyncSchemeItem[]
}

/** POST /sync/schemes 入参（数据源方案必填 datasource_id/object_name/column_map.username） */
export interface SyncSchemeCreateIn {
  name: string
  code: string
  description?: string | null
  source_type: 'k3cloud' | 'datasource'
  datasource_id?: number | null
  object_name?: string | null
  column_map?: Record<string, string> | null
  enabled?: boolean
}

/** PUT /sync/schemes/{id} 入参（code 不可改，仅用于校验拒绝） */
export interface SyncSchemeUpdateIn {
  name?: string
  description?: string | null
  datasource_id?: number | null
  object_name?: string | null
  column_map?: Record<string, string> | null
  enabled?: boolean
}

/** GET /sync/schemes/{id}/preview 行项（exists=平台已有同名；skip=内设/空账号，不可勾选） */
export interface SyncSchemePreviewItem {
  username: string
  name: string
  status: 'active' | 'disabled'
  ext_id: string | number | null
  exists: boolean
  skip: boolean
}

/** GET /sync/schemes/{id}/preview 响应（第一步取数） */
export interface SyncSchemePreviewOut {
  scheme: SyncSchemeItem
  total: number
  items: SyncSchemePreviewItem[]
}

/* ==================== 数据权限同步（迭代 15 / dataperm） ==================== */

/** 授权派生：星空角色 */
export interface DataPermRole {
  id: number
  name: string | null
}

/** 授权派生：功能授权表单（FormId + 物理表 + 授权项） */
export interface DataPermForm {
  form_id: string
  form_name: string | null
  tables: string[]
  items: { name: string; status: string | null }[]
}

/** 授权派生：字段授权行 */
export interface DataPermField {
  form_id: string | null
  entity: string | null
  field: string
  view: boolean
  edit: boolean
}

/** 授权派生：数据规则行 */
export interface DataPermRule {
  form_id: string | null
  name: string | null
  filter: string | null
}

/** GET /sync/dataperm 行项（星空同步用户 × 授权派生汇总与明细） */
export interface DataPermUserItem {
  username: string
  name: string
  ext_id: number | null
  status: string | null
  roles: DataPermRole[]
  forms: DataPermForm[]
  fields: DataPermField[]
  rules: DataPermRule[]
  role_count: number
  form_count: number
  tables: string[]
  table_count: number
  field_count: number
  rule_count: number
  datasource: { id: number; code: string; name: string; status: string } | null
}

/** GET /sync/dataperm 响应 */
export interface DataPermOut {
  account: { datasource_id: number; name: string; database: string } | null
  items: DataPermUserItem[]
}

/** POST /sync/dataperm/{username}/generate 响应 */
export interface DataPermGenerateOut {
  action: 'created' | 'regenerated'
  datasource: { id: number; code: string; name: string; status: string; remark?: string | null }
}

/** GET /sync/dataperm/schemes 行项（032 数据权限同步方案；m10cloud=内置 M10 CLOUD 方案） */
export interface DataPermSchemeItem {
  id: number
  code: string
  name: string
  description: string | null
  source_type: 'k3cloud' | 'm10cloud' | 'datasource'
  datasource_id: number | null
  ds_name: string | null
  enabled: boolean
  built_in: boolean
  user_count: number
  generated_count: number
  created_at: string | null
  updated_at: string | null
}

/** GET /sync/dataperm/schemes 响应 */
export interface DataPermSchemeListOut {
  items: DataPermSchemeItem[]
}

/** POST /sync/dataperm/schemes 入参（datasource 型须先有同编码用户同步方案） */
export interface DataPermSchemeCreateIn {
  name: string
  code: string
  description: string | null
  source_type: 'k3cloud' | 'm10cloud' | 'datasource'
  datasource_id: number | null
  enabled?: boolean
}

/** GET /sync/dataperm/schemes/{id}/preview 响应（按方案派生授权明细） */
export interface DataPermPreviewOut {
  scheme: DataPermSchemeItem
  account: { datasource_id: number; name: string; database: string } | null
  derive_available: boolean
  message: string | null
  items: DataPermUserItem[]
}

// ==================== 业务预警（036） ====================

/** 业务预警表体明细行（GET /bizalerts/{id} items 元素） */
export interface BizAlertItemRow {
  seq: number
  content: string
  detail: string | null
}

/** 业务预警单据（表头；列表 items 元素与详情共用，详情多 items 数组） */
export interface BizAlertItem {
  id: number
  code: string // 单号 YJ+yyyyMMdd+N2
  title: string
  summary: string | null
  source_type: 'chat' | 'manual'
  source_session_id: number | null
  alert_date: string
  audit_status: 'unaudited' | 'audited'
  close_status: 'open' | 'closed'
  audit_at: string | null
  audit_remark: string | null
  close_at: string | null
  close_remark: string | null
  remark: string | null
  created_by: number | null
  created_at: string
  item_count: number
  items?: BizAlertItemRow[]
}

/** GET /bizalerts 响应（分页列表） */
export interface BizAlertListOut {
  items: BizAlertItem[]
  total: number
  page: number
  size: number
}

/** POST /bizalerts 入参（手工新建；items 1~100 行） */
export interface BizAlertCreateIn {
  title: string
  summary?: string | null
  items: { content: string; detail?: string | null }[]
  remark?: string | null
}

/** POST /bizalerts/{id}/audit|close 入参 */
export interface BizAlertRemarkIn {
  remark?: string | null
}

/** 知识库点状授权行（052 GET /kb/bases/{id}/access grants 元素） */
export interface KbGrantItem {
  id: number
  subject_type: 'user' | 'role' | 'org'
  subject_id: number
  subject_label: string
  perm: 'read' | 'write' | 'manage'
  granted_by: number
  granted_at: string
  expire_at: string | null
}

/** 知识库权限配置（052 GET/PUT /kb/bases/{id}/access） */
export interface KbAccess {
  base_id: number
  owner_user_id: number
  visibility_json: string | null
  grants: KbGrantItem[]
}
