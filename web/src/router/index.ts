/**
 * 路由表 + 守卫（契约 7.4，R2-10/D2-11）：
 * - 登录守卫：无登录态跳 /login；启动时用 GET /auth/me 恢复登录态
 * - must_change_pwd 守卫（在登录守卫之后追加）：flag=true 唯一可达 /change-password，
 *   其余受保护路由一律强制重定向；flag=false 访问改密页回首页
 * - /dev/history 静态路由注册在 dev/:module 动态路由之前，仅登录校验不查 menu:dev
 *   （demo 经「历史」按钮可达，会话接口本身按 user_id 隔离）
 * - P1：全部视图路由懒加载（() => import(...)）——首屏仅含壳与入口，26 个视图按需分块，
 *   登录后各页首跳并行解析父子 chunk（vue-router 语义），生产 index 包不再捆绑全量视图
 */
import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { useAuthStore } from '../stores/auth'
import { useChatStore } from '../stores/chat'
import { useCatalogStore } from '../stores/catalog'

const routes: RouteRecordRaw[] = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue'), meta: { public: true } },
  // 强制改密页（顶级、无侧栏无跳出；仅 must_change_pwd=true 可停留，见守卫）
  { path: '/change-password', name: 'change-password', component: () => import('../views/ChangePasswordView.vue') },
  // 迭代 11 网页小程序全屏页（顶级无侧栏外壳；非公开路由走登录守卫——详情接口闸=agent:chat）
  { path: '/webapp/:id', name: 'webapp-full', component: () => import('../views/WebAppFullView.vue') },
  {
    path: '/',
    component: () => import('../views/MainView.vue'),
    children: [
      { path: '', redirect: '/chat' },
      // 智能对话主页（消息流 / 输入卡片 / 快捷操作 / 智能体徽标）
      { path: 'chat', name: 'chat', component: () => import('../components/chat/ChatHome.vue') },
      // 历史会话列表页（D2-11：静态路由注册在 dev/:module 之前，仅登录校验不查 menu:dev）
      { path: 'dev/history', name: 'dev-history', component: () => import('../views/HistoryView.vue') },
      // 历史会话整页只读回放（流水页目录改版 2026-10-16）：点卡片先看，「继续对话」才切会话态
      { path: 'dev/history/:id', name: 'dev-history-detail', component: () => import('../views/HistoryDetailView.vue') },
      // DS 管理页（迭代 3，契约 7.5：同 D2-11 先例仅登录校验；菜单可见性由服务端 catalog 过滤，
      // demo 目录天然不含该菜单零特判；越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/datasources', name: 'dev-datasources', component: () => import('../views/DatasourcesView.vue') },
      // 数据源整页详情（同改版：吸收现网行内展开的视图/数据表/SQL 模板/使用授权四个面板）
      { path: 'dev/datasources/:id', name: 'dev-datasource-detail', component: () => import('../views/DatasourceDetailView.vue') },
      // 迭代 5 管理后台六页（同 dev-datasources 先例：静态路由注册在 dev/:module 与 sys/:module 之前，
      // 仅登录校验；菜单可见性由服务端 catalog 过滤（demo 天然不含），越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/logs', name: 'dev-logs', component: () => import('../views/UsageStatsView.vue') },
      { path: 'dev/audit', name: 'dev-audit', component: () => import('../views/AuditLogsView.vue') },
      { path: 'dev/monitor', name: 'dev-monitor', component: () => import('../views/SystemStatusView.vue') },
      { path: 'sys/security', name: 'sys-security', component: () => import('../views/SecurityPolicyView.vue') },
      { path: 'sys/users', name: 'sys-users', component: () => import('../views/UsersView.vue') },
      { path: 'sys/roles', name: 'sys-roles', component: () => import('../views/RolesView.vue') },
      // 迭代 6 三页（同 dev-datasources 先例：静态路由注册在 dev/:module 之前，仅登录校验；
      // 菜单可见性由服务端 catalog 按 agent:manage/task:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/agents', name: 'dev-agents', component: () => import('../views/AgentManageView.vue') },
      { path: 'dev/agents/:id', name: 'dev-agent-detail', component: () => import('../views/AgentDetailView.vue') },
      { path: 'dev/cron', name: 'dev-cron', component: () => import('../views/TaskManageView.vue') },
      { path: 'dev/cron/:id/runs', name: 'dev-cron-runs', component: () => import('../views/TaskRunsView.vue') },
      // 定时任务整页详情（能力目录改版 2026-10-16）：注册在 :id/runs 之后、dev/:module 之前
      { path: 'dev/cron/:id', name: 'dev-cron-detail', component: () => import('../views/CronDetailView.vue') },
      // 任务运行记录中心（同 dev-cron 先例：静态路由仅登录校验，菜单可见性由服务端 catalog
      // 按 task:manage 过滤；顶栏「任务中心」Tab 同页承载，跨任务视角本人范围 GET /tasks/runs）
      { path: 'dev/tasks', name: 'dev-tasks', component: () => import('../views/TaskCenterView.vue') },
      // 单条运行详情（同改版）：路径带 runs 前缀，避免与 dev/cron/:id 系路由混淆
      { path: 'dev/tasks/runs/:id', name: 'dev-task-run-detail', component: () => import('../views/TaskRunDetailView.vue') },
      // 2.1.74 工作项与准入（同 dev-cron 先例：静态路由仅登录校验，菜单可见性由服务端
      // catalog 按 task:manage 过滤；越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/workitems', name: 'dev-workitems', component: () => import('../views/WorkItemsView.vue') },
      // 迭代 7 知识库两页（同 dev-datasources 先例：静态路由注册在 dev/:module 之前，仅登录校验；
      // 菜单可见性由服务端 catalog 按 kb:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/kb', name: 'dev-kb', component: () => import('../views/KbListView.vue') },
      { path: 'dev/kb/:id', name: 'dev-kb-detail', component: () => import('../views/KbDetailView.vue') },
      // 054 业务用户只读检索面（菜单 app-kb 挂 kb:read，企业面板「资源」区可见）：
      // 复用列表/详情组件，管理控件由 my_perm 渲染收口（read-only 用户无新建/上传/删除）
      { path: 'app/kb', name: 'app-kb', component: () => import('../views/KbListView.vue') },
      { path: 'app/kb/:id', name: 'app-kb-detail', component: () => import('../views/KbDetailView.vue') },
      // 迭代 10 九页（同 dev-datasources 先例：静态路由注册在 dev/:module 与 sys/:module 之前，仅登录校验；
      // 菜单可见性由服务端 catalog 按 §7 各契约 require_perm 过滤（org:manage/skill:manage/command:confirm/
      // config:manage/mcp:manage/apikey:manage/plugin:manage/expert:manage/model:manage，demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截；路由路径以 app_menu 元数据 route 字段为唯一权威来源）
      { path: 'sys/orgs', name: 'sys-orgs', component: () => import('../views/OrgManageView.vue') },
      { path: 'dev/skills', name: 'dev-skills', component: () => import('../views/SkillManageView.vue') },
      // 技能整页详情按 code 寻址（@code 是技能的对话标识，比自增 id 更可读；同 021cd6a 时间口径闭环）
      { path: 'dev/skills/:code', name: 'dev-skill-detail', component: () => import('../views/SkillDetailView.vue') },
      // 迭代 11 网页小程序管理页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 webapp:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/webapps', name: 'dev-webapps', component: () => import('../views/WebAppView.vue') },
      { path: 'dev/webapps/:id', name: 'dev-webapp-detail', component: () => import('../views/WebAppDetailView.vue') },
      // 迭代 13 API 管理页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 api:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/apis', name: 'dev-apis', component: () => import('../views/ApisView.vue') },
      // 该详情一路由承载两类对象（接入程序 / 接口定义，两者 id 会重号），由 ?type=endpoint 分流
      { path: 'dev/apis/:id', name: 'dev-api-detail', component: () => import('../views/ApiDetailView.vue') },
      // 028 API 数据记录页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 api:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/api-records', name: 'dev-api-records', component: () => import('../views/ApiDataRecordsView.vue') },
      // 单条调用留痕详情（同改版）：四段长 JSON 从行内展开区搬进整页页签
      { path: 'dev/api-records/:id', name: 'dev-api-record-detail', component: () => import('../views/ApiRecordDetailView.vue') },
      // 036 业务预警单据页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 bizalert:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/bizalerts', name: 'dev-bizalerts', component: () => import('../views/BizAlertView.vue') },
      // 024 批次5③ 会话审计查看页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 session:read 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'dev/sessions', name: 'dev-sessions', component: () => import('../views/AdminSessionsView.vue') },
      { path: 'dev/commands', name: 'dev-commands', component: () => import('../views/CommandCenterView.vue') },
      // 命令整页详情（能力目录改版 2026-10-16，只读：确认票据只在对话确认卡内下发）
      { path: 'dev/commands/:id', name: 'dev-command-detail', component: () => import('../views/CommandDetailView.vue') },
      { path: 'sys/config', name: 'sys-config', component: () => import('../views/SysConfigView.vue') },
      // 039 分类管理页（同 dev-datasources 先例：静态路由仅登录校验；
      // 菜单可见性由服务端 catalog 按 catalog:manage 过滤（demo 天然不含），
      // 越权直达由首接口 40301 统一错误面板拦截）
      { path: 'sys/categories', name: 'sys-categories', component: () => import('../views/CategoryManageView.vue') },
      { path: 'sys/i18n', name: 'sys-i18n', component: () => import('../views/I18nManageView.vue') },
      { path: 'dev/mcp', name: 'dev-mcp', component: () => import('../views/McpServerView.vue') },
      { path: 'dev/mcp/:id', name: 'dev-mcp-detail', component: () => import('../views/McpDetailView.vue') },
      { path: 'dev/sync/users', name: 'dev-sync-users', component: () => import('../views/SyncUserView.vue') },
      { path: 'dev/sync/users/:id', name: 'dev-sync-scheme-detail', component: () => import('../views/SyncSchemeDetailView.vue') },
      { path: 'dev/sync/dataperm', name: 'dev-sync-dataperm', component: () => import('../views/SyncDataPermView.vue') },
      { path: 'dev/sync/dataperm/:id', name: 'dev-sync-dataperm-detail', component: () => import('../views/SyncDataPermDetailView.vue') },
      { path: 'dev/api-keys', name: 'dev-api-keys', component: () => import('../views/ApiKeyManageView.vue') },
      { path: 'dev/data-apis', name: 'dev-data-apis', component: () => import('../views/DataApiView.vue') },
      { path: 'dev/mcp-connections', name: 'dev-mcp-connections', component: () => import('../views/McpConnView.vue') },
      // MCP 连接整页详情（同改版）：概览/作用域/调用三页签，密钥只给状态布尔
      { path: 'dev/mcp-connections/:id', name: 'dev-mcp-conn-detail', component: () => import('../views/McpConnDetailView.vue') },
      { path: 'dev/plugins', name: 'dev-plugins', component: () => import('../views/PluginManageView.vue') },
      // 能力目录改版（2026-10-16）：整页详情一律注册在列表路由之后、dev/:module 占位之前；
      // 权限闸与列表同口径（服务端 catalog 过滤菜单，越权直达由首接口 40301 错误面板兜）
      { path: 'dev/plugins/:id', name: 'dev-plugin-detail', component: () => import('../views/PluginDetailView.vue') },
      { path: 'dev/experts', name: 'dev-experts', component: () => import('../views/ExpertCenterView.vue') },
      { path: 'dev/experts/:id', name: 'dev-expert-detail', component: () => import('../views/ExpertDetailView.vue') },
      { path: 'dev/models', name: 'dev-models', component: () => import('../views/ModelChannelView.vue') },
      { path: 'dev/models/:id', name: 'dev-model-detail', component: () => import('../views/ModelDetailView.vue') },
      // 个人设置（侧栏底部「设置」齿轮入口；仅登录校验，改密接口服务端自校验本人）
      { path: 'settings', name: 'settings', component: () => import('../views/SettingsView.vue') },
      // 侧栏 dev / sys 目录菜单仍无独立页的路由走占位（路径来自元数据 route 字段）
      // 例外：目录菜单「新建对话」（catalog code=dev-new-chat）入口 chat/new——2026-09-04 拍板
      // 移除侧栏独立「＋新建对话」大按钮，原 startNew 行为由本重定向承载（历史会话仍可回溯）
      {
        path: 'chat/new',
        name: 'chat-new',
        redirect: () => {
          // 对话执行中不重置（2026-09-07）：busy 时跳过 startNew（其内部 discardActive 会中断
          // 在途流并清空消息），仅回 /chat 保留当前执行界面；空闲时照常新建
          if (useChatStore().busy) return { path: '/chat' }
          // 开发「新建对话」= 独立通用对话：不带企业应用条目上下文，绑定平台种子通用智能体
          // （001_core_seed D-6 general-agent）作为发送目标——后端契约新建会话 agent_code 必填
          // （40001），清空会导致发送钮恒禁用；entryId=0 徽标不触发应用态净化（三栏/Tab 保留）
          useChatStore().startNew()
          const catalog = useCatalogStore()
          catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
          // 迭代 11：对话框针对性刷新——清掉上次会话的草稿/技能预填，不留遗留内容
          catalog.fillInput('')
          return { path: '/chat' }
        },
      },
      // 原顶栏 Tab 占位路由改为跳真实页：任务中心→/dev/tasks（运行记录中心）、
      // 知识库→/dev/kb（KB 管理）；旧路径重定向保底，避免旧链接落占位页
      { path: 'tasks', name: 'tasks', redirect: '/dev/tasks' },
      { path: 'knowledge', name: 'knowledge', redirect: '/dev/kb' },
      { path: 'dev/:module', name: 'dev-module', component: () => import('../views/PlaceholderView.vue') },
      { path: 'sys/:module', name: 'sys-module', component: () => import('../views/PlaceholderView.vue') },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
})

/** 仅首个导航为真（页面加载/刷新）：功能页刷新改道 /chat 只认初始导航，
 *  正常点击菜单导航不受影响 */
let isInitialNavigation = true

router.beforeEach(async (to) => {
  const initial = isInitialNavigation
  isInitialNavigation = false
  // 刷新=回到登录落地态（2026-09-09 拍板，统一语义）：页面加载/直链一律改道 /chat
  // 品牌默认欢迎页（URL 连同 query 一起丢弃，侧栏与面板模式由 catalog 上下文恢复）；
  // 例外仅流程页与独立全屏页：登录、强制改密、网页小程序看板。放在登录守卫之前：
  // 未登录直链功能页登录后同样落欢迎页而非原目标。SPA 内部导航（initial=false）零影响
  if (initial) {
    const keepPath =
      (to.path === '/chat' && Object.keys(to.query).length === 0) ||
      to.meta.public === true ||
      to.path === '/change-password' ||
      to.path.startsWith('/webapp/')
    if (!keepPath) return { path: '/chat' }
  }

  const auth = useAuthStore()

  // 公开页：已登录访问登录页则回首页
  if (to.meta.public === true) {
    if (auth.isAuthenticated) return { path: '/' }
    return true
  }

  // 启动后首次进入受保护路由：恢复登录态（/auth/me；http 层自动 refresh 重放）
  if (!auth.restored) {
    try {
      await auth.restore()
    } catch (e) {
      // 凭证确已失效（40102 经 http 层 refresh 失败并广播过期）→ 按未登录跳登录；
      // 瞬时错误（限流 42901/网络断开/5xx）不伪造成"未登录"：放行进入应用，
      // 页面级错误面板与重试兜底，下次导航自动重试恢复（R10-fix：连续刷新触发
      // /auth/me 认证桶限流时整站弹登录的连锁，实测 2026-09-04）
      if (
        e instanceof ApiError &&
        (e.code === BIZ.RATE_LIMITED || e.httpStatus === 0 || e.httpStatus >= 500)
      ) {
        return true
      }
    }
  }

  if (!auth.isAuthenticated) {
    return {
      path: '/login',
      query: to.fullPath === '/' ? {} : { redirect: to.fullPath },
    }
  }

  // must_change_pwd 守卫（契约 7.4，登录守卫之后追加）：flag=true 唯一可达改密页
  if (auth.user?.must_change_pwd === true) {
    return to.path === '/change-password' ? true : { path: '/change-password' }
  }
  // flag=false 不应停留改密页
  if (to.path === '/change-password') return { path: '/' }
  return true
})
