/**
 * Mock 适配层（T04 并行期：后端 T02/T03 未就绪时替代真实接口，T05 统一切真实联调）。
 * 数据来自 ./data/catalog-seed.json（由数据库种子导出，与契约 7.3 结构一致）。
 * 切换方式见 http.ts 的 resolveApiMode（VITE_API_MODE / localStorage「m10_api_mode」）。
 * 本文件只引用业务 code（英文标识）与契约字段，业务文案全部存于 JSON 数据内（A2 铁律）。
 */
import type {
  AdminUserOut,
  AgentCreateIn,
  AgentDefinition,
  AgentItem,
  AgentUpdateIn,
  AgentVersionItem,
  ApiEnvelope,
  AppCatalog,
  AppItem,
  AppUpsertIn,
  ArtifactOut,
  AuditLogItem,
  CatalogMenu,
  CatalogSection,
  ChatMessageOut,
  ChatSessionDetail,
  ChatSessionSummary,
  DatasourceItem,
  DsPreviewRow,
  DsViewColumn,
  DsViewItem,
  LoginData,
  PermissionOut,
  RefreshData,
  RoleOut,
  ScheduleType,
  SecurityPolicyOut,
  SqlTemplate,
  SystemStatusOut,
  TaskItem,
  TaskListOut,
  TaskRunItem,
  TaskSchedule,
  TemplateParamDecl,
  TemplateParamType,
  TemplateTestOut,
  ToolCallContent,
  UsageOut,
  UsageRow,
  UserProfile,
} from '../../types'
import { computeNextRun } from '../../components/task/taskShared'
import seed from './data/catalog-seed.json'
import dsSeed from './data/datasource-seed.json'
import chatReplies from './data/chat-replies.json'
import adminSeed from './data/admin-seed.json'
import { handleIter10Org } from './iter10_org'
import { handleIter10Scope } from './iter10_scope'
import { handleIter10Skill, mockSkillIdsByCodes, mockSkillRefs, mockValidateSkillIds } from './iter10_skill'
import { handleIter10Command } from './iter10_command'
import { handleIter10Sysconfig } from './iter10_sysconfig'
import { handleIter10Mcp } from './iter10_mcp'
import { handleIter10Apikey } from './iter10_apikey'
import { handleIter10Plugin } from './iter10_plugin'
import { handleIter10Expert } from './iter10_expert'
import { handleIter10Channel } from './iter10_channel'
import { handleIter11Webapp, mockValidateWebappIds, mockWebappRefs } from './iter11_webapp'
import { handleIter16Category, mockCategoryGrantFilter } from './iter16_category'

/** mock 传输层返回：HTTP 状态 + 统一信封 */
export interface MockResult {
  status: number
  body: ApiEnvelope<unknown>
}

/** mock 传输层入参 */
export interface MockInit {
  method?: string
  body?: unknown
  accessToken?: string | null
  /** 迭代 3：预览「取消」语义（abort 时处理器抛 AbortError） */
  signal?: AbortSignal
}

function ok<T>(data: T): ApiEnvelope<T> {
  return { code: 0, message: 'ok', data }
}

function fail(code: number, message: string, data: unknown = null): ApiEnvelope<unknown> {
  return { code, message, data }
}

// ---------- base64url（JWT 形态的仿真 token，仅 mock 使用，无真实签名） ----------
function b64url(input: string): string {
  const bytes = new TextEncoder().encode(input)
  let bin = ''
  bytes.forEach((b) => {
    bin += String.fromCharCode(b)
  })
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function b64urlDecode(segment: string): string {
  const b64 = segment.replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(b64)
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0))
  return new TextDecoder().decode(bytes)
}

interface TokenClaims {
  sub: number
  username?: string
  tid?: number
  roles?: string[]
  perms?: string[]
  tv: number
  type: 'access' | 'refresh'
  iat: number
  exp: number
  jti: string
}

function signToken(claims: TokenClaims): string {
  const header = b64url(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))
  const payload = b64url(JSON.stringify(claims))
  return `${header}.${payload}.${b64url('mock-signature')}`
}

function parseToken(token: string): TokenClaims | null {
  try {
    const parts = token.split('.')
    if (parts.length !== 3) return null
    return JSON.parse(b64urlDecode(parts[1])) as TokenClaims
  } catch {
    return null
  }
}

// ---------- 有效期（与契约一致：access 2h / refresh 7d） ----------
// 调试：localStorage「m10_mock_access_ttl」可改小 access 有效期（秒），用于演示过期自动续期。
const ACCESS_TTL_DEFAULT = 7200
const REFRESH_TTL = 604800

function accessTtl(): number {
  const raw = window.localStorage.getItem('m10_mock_access_ttl')
  const n = raw === null ? NaN : Number(raw)
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : ACCESS_TTL_DEFAULT
}

// ---------- mock 运行时状态（内存态，刷新页面重置） ----------
/** 已吊销 jti（logout 与 refresh 旋转后旧 token 作废） */
const revokedJti = new Set<string>()
/** 连续失败计数（按用户名） */
const failCount = new Map<string, number>()
/** 锁定截止时刻（按用户名，毫秒时间戳） */
const lockedUntil = new Map<string, number>()
/** 登录限流滑动窗口（毫秒时间戳，5 次/分） */
const loginHits: number[] = []

const RATE_LIMIT = 5
const RATE_WINDOW_MS = 60 * 1000

let jtiSeq = 0
function nextJti(prefix: string): string {
  jtiSeq += 1
  return `${prefix}-${Date.now().toString(36)}-${jtiSeq}`
}

type SeedUser = (typeof seed.users)[number]
type SeedMenu = (typeof seed.menus)[number]
type SeedVisibility = { mode: string; role_codes?: string[]; exclude_role_codes?: string[] }

function profileOf(user: SeedUser): UserProfile {
  return {
    id: user.id,
    username: user.username,
    name: user.name,
    roles: user.roles.map((r) => ({ code: r.code, name: r.name })),
    permissions: [...user.permissions],
    must_change_pwd: user.must_change_pwd,
  }
}

function issuePair(user: SeedUser): { accessToken: string; refreshToken: string; expiresIn: number } {
  const now = Math.floor(Date.now() / 1000)
  const ttl = accessTtl()
  const accessToken = signToken({
    sub: user.id,
    username: user.username,
    tid: 1,
    roles: user.roles.map((r) => r.code),
    perms: [...user.permissions],
    tv: user.token_version,
    type: 'access',
    iat: now,
    exp: now + ttl,
    jti: nextJti('acc'),
  })
  const refreshToken = signToken({
    sub: user.id,
    tv: user.token_version,
    type: 'refresh',
    iat: now,
    exp: now + REFRESH_TTL,
    jti: nextJti('ref'),
  })
  return { accessToken, refreshToken, expiresIn: ttl }
}

// ---------- 登录限流（5 次/分，滑动窗口） ----------
function rateLimited(): boolean {
  const now = Date.now()
  while (loginHits.length > 0 && now - loginHits[0] > RATE_WINDOW_MS) loginHits.shift()
  if (loginHits.length >= RATE_LIMIT) return true
  loginHits.push(now)
  return false
}

// ---------- access token 校验（通过则返回用户，否则返回错误信封） ----------
function validateAccess(token: string | null | undefined): { user: SeedUser } | MockResult {
  if (!token) return { status: 401, body: fail(40102, '未携带访问令牌') }
  const claims = parseToken(token)
  if (!claims || claims.type !== 'access') return { status: 401, body: fail(40102, '令牌无效') }
  if (revokedJti.has(claims.jti)) return { status: 401, body: fail(40102, '令牌已吊销') }
  if (claims.exp * 1000 <= Date.now()) return { status: 401, body: fail(40102, '令牌已过期') }
  const user = seed.users.find((u) => u.id === claims.sub)
  if (!user) return { status: 401, body: fail(40102, '令牌无效') }
  if (user.token_version !== claims.tv) return { status: 401, body: fail(40102, '令牌已失效') }
  if (user.status !== 'active') return { status: 403, body: fail(40302, '账号已停用，请联系管理员') }
  return { user }
}

function isMockResult(x: unknown): x is MockResult {
  return typeof x === 'object' && x !== null && 'status' in x && 'body' in x
}

// ---------- POST /auth/login ----------
function handleLogin(body: unknown): MockResult {
  if (rateLimited()) {
    return { status: 429, body: fail(42901, '登录尝试过于频繁，请 1 分钟后再试') }
  }
  const { username, password } = (body ?? {}) as { username?: string; password?: string }
  if (!username || !password) {
    return { status: 400, body: fail(40001, '用户名与密码不能为空') }
  }
  const user = seed.users.find((u) => u.username === username)

  // 锁定检查（命中锁定直接 40103，附解锁剩余秒数）
  if (user) {
    const until = lockedUntil.get(user.username)
    if (until && Date.now() < until) {
      return {
        status: 401,
        body: fail(40103, '账号已锁定，请稍后再试', {
          unlock_after_sec: Math.ceil((until - Date.now()) / 1000),
        }),
      }
    }
  }

  if (!user || user.password !== password) {
    // 锁定阈值/时长读策略表（D5-3 镜像：策略保存即生效；40103 文案分钟数动态拼）
    const maxFails = mockPolicy.login_fail_threshold
    const lockMs = mockPolicy.login_lock_seconds * 1000
    if (user) {
      const n = (failCount.get(user.username) ?? 0) + 1
      failCount.set(user.username, n)
      if (n >= maxFails) {
        lockedUntil.set(user.username, Date.now() + lockMs)
        failCount.set(user.username, 0)
        return {
          status: 401,
          body: fail(40103, `连续失败次数过多，账号已锁定 ${Math.ceil(lockMs / 60000)} 分钟`, {
            unlock_after_sec: lockMs / 1000,
          }),
        }
      }
      return {
        status: 401,
        body: fail(40101, '用户名或密码错误', { remaining_attempts: maxFails - n }),
      }
    }
    return { status: 401, body: fail(40101, '用户名或密码错误', { remaining_attempts: maxFails }) }
  }

  if ((user.status as string) === 'pending') {
    return { status: 403, body: fail(40305, '账号待管理员审核通过后才能登录') }
  }
  if (user.status !== 'active') {
    return { status: 403, body: fail(40302, '账号已停用，请联系管理员') }
  }

  failCount.delete(user.username)
  lockedUntil.delete(user.username)
  const pair = issuePair(user)
  const data: LoginData = {
    access_token: pair.accessToken,
    refresh_token: pair.refreshToken,
    token_type: 'bearer',
    expires_in: pair.expiresIn,
    refresh_expires_in: REFRESH_TTL,
    user: profileOf(user),
  }
  return { status: 200, body: ok(data) }
}

// ---------- POST /auth/register（自注册：建待审核账号） ----------
function handleRegister(body: unknown): MockResult {
  if (rateLimited()) {
    return { status: 429, body: fail(42901, '注册尝试过于频繁，请 1 分钟后再试') }
  }
  const { username, name, password } = (body ?? {}) as {
    username?: string
    name?: string
    password?: string
  }
  if (!username || !name || !password) {
    return { status: 400, body: fail(40001, '用户名、姓名与密码不能为空') }
  }
  if (!USERNAME_RE.test(username)) {
    return { status: 400, body: fail(40001, '用户名仅允许 2~64 位的中文、字母、数字、点、下划线、连字符') }
  }
  if (mockAdminUsers.some((u) => u.username === username)) {
    return { status: 409, body: fail(40901, '用户名已存在') }
  }
  const pwdError = validateMockPassword(password)
  if (pwdError !== null) return { status: 400, body: fail(40001, pwdError) }
  mockAdminUserIdSeq += 1
  const created: MockAdminUser = {
    id: mockAdminUserIdSeq,
    username,
    name,
    status: 'pending',
    role_ids: [],
    last_login_at: null,
    created_at: new Date().toISOString(),
  }
  mockAdminUsers.push(created)
  return { status: 200, body: ok({ id: created.id, username, status: 'pending' }) }
}

// ---------- POST /auth/refresh（旋转签发：旧 refresh 立即作废） ----------
function handleRefresh(body: unknown): MockResult {
  const token = (body as { refresh_token?: string } | null)?.refresh_token
  const claims = token ? parseToken(token) : null
  if (!claims || claims.type !== 'refresh') {
    return { status: 401, body: fail(40102, '刷新令牌无效') }
  }
  if (revokedJti.has(claims.jti)) {
    return { status: 401, body: fail(40102, '刷新令牌已吊销') }
  }
  if (claims.exp * 1000 <= Date.now()) {
    return { status: 401, body: fail(40102, '刷新令牌已过期') }
  }
  const user = seed.users.find((u) => u.id === claims.sub)
  if (!user || user.token_version !== claims.tv) {
    return { status: 401, body: fail(40102, '刷新令牌已失效') }
  }
  revokedJti.add(claims.jti)
  const pair = issuePair(user)
  const data: RefreshData = {
    access_token: pair.accessToken,
    refresh_token: pair.refreshToken,
    token_type: 'bearer',
    expires_in: pair.expiresIn,
  }
  return { status: 200, body: ok(data) }
}

// ---------- POST /auth/logout（吊销当前 access jti + refresh jti） ----------
function handleLogout(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const accessClaims = accessToken ? parseToken(accessToken) : null
  if (accessClaims) revokedJti.add(accessClaims.jti)
  const refreshToken = (body as { refresh_token?: string } | null)?.refresh_token
  if (refreshToken) {
    const refreshClaims = parseToken(refreshToken)
    if (refreshClaims) revokedJti.add(refreshClaims.jti)
  }
  return { status: 200, body: ok(null) }
}

// ---------- GET /auth/me ----------
function handleMe(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  return { status: 200, body: ok(profileOf(v.user)) }
}

// ---------- GET /app-catalog（按当前用户角色实时组装，7.3） ----------
function handleCatalog(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const perms = new Set(v.user.permissions)
  const roleCodes = new Set(v.user.roles.map((r) => r.code))

  // 条目过滤：published + visibility 三模式（all / roles / all_except）
  // 迭代 6（D6-13）：条目源=运行时应用条目（mockAppEntries），覆盖语义=COALESCE(entry.x, agent.x)，
  // 前端零分支；增量字段 icon_svg/preset_prompts/tools_enabled 随条目下发。
  const visibleEntries = mockAppEntries.filter((e) => {
    if (e.publish_status !== 'published') return false
    const vis = e.visibility as SeedVisibility
    if (vis.mode === 'all') return true
    if (vis.mode === 'roles') return (vis.role_codes ?? []).some((rc) => roleCodes.has(rc))
    if (vis.mode === 'all_except') return !(vis.exclude_role_codes ?? []).some((rc) => roleCodes.has(rc))
    return false
  })

  const categories = [...seed.categories]
    .sort((a, b) => a.sort - b.sort)
    .map((c) => ({
      code: c.code,
      name: c.name,
      icon_svg: c.icon_svg,
      sort: c.sort,
      group_code: c.group_code,
      entries: visibleEntries
        .filter((e) => e.category_code === c.code)
        .sort((a, b) => a.sort - b.sort)
        .map((e) => {
          const agent = mockAgents.find((a) => a.code === e.agent_code)
          return {
            entry_id: e.entry_id,
            agent_code: e.agent_code,
            name: e.display_name ?? agent?.name ?? e.agent_code,
            welcome_prompt: e.welcome_prompt ?? agent?.welcome_prompt ?? '',
            sort: e.sort,
            icon_svg: e.icon_svg,
            preset_prompts: [...e.preset_prompts],
            tools_enabled: e.tools_enabled,
            chat_input_enabled: e.chat_input_enabled,
            // 迭代 11 绑定呈现（skills/webapp）仅真实后端下发；mock 目录恒空默认
            skills: [],
            webapp: null,
          }
        }),
    }))
    // 039 用户分类授权（allow-list）：授权行存在且非 catalog:manage 持有者 → 仅见名单内分类
    .filter((c) => {
      const allowed = mockCategoryGrantFilter(v.user.id, perms.has('catalog:manage'))
      return allowed === null || allowed.has(c.code)
    })

  // 菜单过滤：permission_code 为 null 或用户持有该权限点
  const menuVisible = (m: SeedMenu): boolean => m.permission_code === null || perms.has(m.permission_code)

  // 角标解析：已注册的来源给计数；未注册返回 null（前端隐藏，严禁回填假数字）
  // 迭代 6（P1 R6-14）：count:task_failed_recent=本人 24h 失败+超时任务数（0→null）
  // 迭代 7（P1 R7-14）：count:kb_doc_failed_recent=全部库 failed 文档计数（0→null）
  const badgeOf = (source: string | null): number | null => {
    if (source === 'count:agents') return mockAgents.filter((a) => a.status === 'published').length
    if (source === 'count:task_failed_recent') {
      const since = Date.now() - 24 * 3600 * 1000
      const myTaskIds = new Set(mockTasks.filter((tk) => tk.owner_user_id === v.user.id).map((tk) => tk.id))
      const n = mockTaskRuns.filter(
        (r) =>
          myTaskIds.has(r.job_task_id) &&
          (r.status === 'error' || r.status === 'timeout') &&
          Date.parse(r.started_at) >= since,
      ).length
      return n === 0 ? null : n
    }
    if (source === 'count:kb_doc_failed_recent') {
      const n = mockKbDocs.filter((d) => d.parse_status === 'failed').length
      return n === 0 ? null : n
    }
    return null
  }

  const toMenu = (m: SeedMenu): CatalogMenu => ({
    code: m.code,
    name: m.name,
    icon_svg: m.icon_svg,
    route: m.route,
    badge: badgeOf(m.badge_source),
  })

  const devMenus = seed.menus
    .filter((m) => m.panel === 'dev' && menuVisible(m))
    .sort((a, b) => a.section - b.section || a.sort - b.sort)
  const sections: CatalogSection[] = []
  for (const m of devMenus) {
    let sec = sections.find((s) => s.section === m.section)
    if (!sec) {
      sec = { section: m.section, menus: [] }
      sections.push(sec)
    }
    sec.menus.push(toMenu(m))
  }

  const sysMenus = seed.menus
    .filter((m) => m.panel === 'sys' && menuVisible(m))
    .sort((a, b) => a.sort - b.sort)
    .map(toMenu)

  const data: AppCatalog = {
    user: {
      id: v.user.id,
      name: v.user.name,
      role_label: v.user.roles[0]?.name ?? '',
      avatar_text: v.user.name.slice(0, 1),
      chat_input_enabled: true,
    },
    app_panel: { categories },
    dev_panel: { sections },
    sys_panel: { menus: sysMenus },
    quick_actions: [...seed.quick_actions]
      .sort((a, b) => a.sort - b.sort)
      .map((q) => ({ code: q.code, name: q.name, icon_svg: q.icon_svg, action: q.action })),
    stats: { agents: badgeOf('count:agents') ?? 0, skills: null },
  }
  return { status: 200, body: ok(data) }
}

// ---------- POST /auth/change-password（契约 7.2，R2-10；token_version+1 使旧 token 全失效） ----------
// 迭代 5（D5-2 镜像）：策略校验改由 validateMockPassword 读 mockPolicy（动态文案，三接入点统一）
function handleChangePassword(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const { old_password, new_password } = (body ?? {}) as {
    old_password?: string
    new_password?: string
  }
  if (!old_password || !new_password) {
    return { status: 400, body: fail(40001, '旧密码与新密码不能为空') }
  }
  if (v.user.password !== old_password) {
    return { status: 401, body: fail(40101, '旧密码不正确') }
  }
  const pwdError = validateMockPassword(new_password)
  if (pwdError !== null) {
    return { status: 400, body: fail(40001, pwdError) }
  }
  v.user.password = new_password
  v.user.must_change_pwd = false
  v.user.token_version += 1 // 旧 access/refresh 即刻全部 40102（前端清双 token 重登）
  return { status: 200, body: ok(null) }
}

// ---------- 迭代 2：会话/消息 mock 数据（内存态，刷新重置；按 user_id 隔离，仅本人可见） ----------
// 迭代 4 增量（D4-7/D4-8）：msg_type='tool_call' 工具行（content=ToolCallContent）+
// assistant 行 artifact_ids 关联（回放时内嵌装配全量 artifact）。
interface MockChatMessage {
  id: number
  seq: number
  role: 'user' | 'assistant' | 'tool'
  msg_type: 'text' | 'tool_call'
  text: string
  /** role='tool' 时的工具调用记录（D4-7 content_json 口径） */
  tool?: ToolCallContent
  /** assistant 行关联的 artifact id 列表（回放内嵌装配来源） */
  artifact_ids?: number[]
  truncated: boolean
  model: string | null
  tokens_in: number | null
  tokens_out: number | null
  latency_ms: number | null
  created_at: string
}

interface MockChatSession {
  id: number
  user_id: number
  agent_code: string
  title: string
  is_pinned: boolean
  status: 'active' | 'deleted'
  /** 迭代 6（R6-09）：user=用户对话 / task=任务系统会话（历史列表来源徽标，P1 R6-14） */
  source: 'user' | 'task'
  created_at: string
  updated_at: string
  messages: MockChatMessage[]
}

function isoMinutesAgo(minutes: number): string {
  return new Date(Date.now() - minutes * 60 * 1000).toISOString()
}

let mockMsgIdSeq = 1000
function mockMsg(
  seq: number,
  role: 'user' | 'assistant',
  text: string,
  minutesAgo: number,
  truncated = false,
): MockChatMessage {
  mockMsgIdSeq += 1
  const assistant = role === 'assistant'
  return {
    id: mockMsgIdSeq,
    seq,
    role,
    msg_type: 'text',
    text,
    truncated,
    model: assistant ? 'deepseek-v4-flash' : null,
    tokens_in: assistant ? Math.ceil(text.length / 2) + 120 : null,
    tokens_out: assistant ? Math.ceil(text.length / 2) : null,
    latency_ms: assistant ? 1800 + seq * 137 : null,
    created_at: isoMinutesAgo(minutesAgo),
  }
}

// 演示种子会话：demo（id=2）两条、admin（id=1）一条，验证"仅本人会话"隔离口径
const mockSessions: MockChatSession[] = [
  {
    id: 101,
    user_id: 2,
    agent_code: 'general-agent',
    title: '帮我起草一份周报',
    is_pinned: true,
    status: 'active',
    source: 'user',
    created_at: isoMinutesAgo(60 * 26),
    updated_at: isoMinutesAgo(60 * 26),
    messages: [
      mockMsg(1, 'user', '帮我起草一份周报', 60 * 26 + 4),
      mockMsg(
        2,
        'assistant',
        '好的，以下是一份周报骨架，您可以按实际情况填充：\n\n## 本周完成\n\n- 事项一：……\n- 事项二：……\n\n## 下周计划\n\n1. 计划一\n2. 计划二\n\n## 风险与求助\n\n暂无。',
        60 * 26 + 3,
      ),
      mockMsg(3, 'user', '再帮我压缩到 100 字以内', 60 * 26 + 2),
      mockMsg(
        4,
        'assistant',
        '好的，压缩版如下：\n\n本周完成事项一、事项二；下周推进计划一与计划二，暂无风险。需要我按这个口径再润色一版正式表述吗？',
        60 * 26 + 1,
      ),
    ],
  },
  {
    id: 102,
    user_id: 2,
    agent_code: 'general-agent',
    title: '解释一下什么是安全库存',
    is_pinned: false,
    status: 'active',
    source: 'user',
    created_at: isoMinutesAgo(60 * 5),
    updated_at: isoMinutesAgo(32),
    messages: [
      mockMsg(1, 'user', '解释一下什么是安全库存', 60 * 5),
      mockMsg(
        2,
        'assistant',
        '**安全库存**是为应对需求波动与供应不确定性而额外持有的库存量。\n\n常见估算方式：\n\n- 按天数：日均需求 × 安全天数\n- 按波动：服务水平系数 × 需求标准差 × √补货周期\n\n需要我按你们的实际数据算一版吗？',
        60 * 5 - 1,
      ),
      mockMsg(3, 'user', '写太长了，一句话就行', 35),
      mockMsg(4, 'assistant', '好的，后续我尽量精简。', 32, true),
    ],
  },
  {
    id: 103,
    user_id: 1,
    agent_code: 'general-agent',
    title: '梳理季度盘点流程',
    is_pinned: false,
    status: 'active',
    source: 'user',
    created_at: isoMinutesAgo(60 * 8),
    updated_at: isoMinutesAgo(60 * 8),
    messages: [
      mockMsg(1, 'user', '梳理一下季度盘点流程', 60 * 8),
      mockMsg(
        2,
        'assistant',
        '季度盘点通常分四步：\n\n1. **准备**：冻结库存、导出账面数\n2. **初盘**：按库区逐位清点\n3. **复盘**：差异项二次确认\n4. **调整**：审批后过账并归档\n\n需要展开哪一步？',
        60 * 8 - 1,
      ),
    ],
  },
]
let mockSessionIdSeq = 200

function agentNameOf(code: string): string {
  // 迭代 6：智能体运行时注册表（mockAgents，含新建智能体；迭代 1-5 会话名解析同口径）
  return mockAgents.find((a) => a.code === code)?.name ?? code
}

/** 调试开关：localStorage「m10_mock_agent_offline」=1 时会话详情返回 offline、发送返 40304（R2-11 演示） */
function agentStatusOf(): string {
  return window.localStorage.getItem('m10_mock_agent_offline') === '1' ? 'offline' : 'published'
}

function requireChatPerm(user: SeedUser): MockResult | null {
  if (user.permissions.includes('agent:chat')) return null
  return { status: 403, body: fail(40301, '当前账号未开通对话权限') }
}

/** 归属校验：非本人/已删除/不存在一律 40401（不暴露存在性） */
function findOwnSession(user: SeedUser, id: number): MockChatSession | MockResult {
  const s = mockSessions.find((x) => x.id === id && x.user_id === user.id && x.status === 'active')
  if (!s) return { status: 404, body: fail(40401, '会话不存在或已被删除') }
  return s
}

function toSummary(s: MockChatSession): ChatSessionSummary {
  const last = s.messages[s.messages.length - 1]
  return {
    id: s.id,
    agent_code: s.agent_code,
    agent_name: agentNameOf(s.agent_code),
    title: s.title,
    is_pinned: s.is_pinned,
    last_message_preview: last ? last.text.slice(0, 50) : '',
    message_count: s.messages.length,
    updated_at: s.updated_at,
    created_at: s.created_at,
    source: s.source, // 迭代 6 P1 R6-14：历史列表任务来源徽标
  }
}

function toDetail(s: MockChatSession): ChatSessionDetail {
  return {
    id: s.id,
    agent_code: s.agent_code,
    agent_name: agentNameOf(s.agent_code),
    agent_status: agentStatusOf(),
    title: s.title,
    is_pinned: s.is_pinned,
    created_at: s.created_at,
    updated_at: s.updated_at,
  }
}

function toMessageOut(m: MockChatMessage): ChatMessageOut {
  const isTool = m.msg_type === 'tool_call'
  return {
    id: m.id,
    seq: m.seq,
    role: m.role,
    msg_type: m.msg_type,
    content: isTool && m.tool ? m.tool : { text: m.text },
    truncated: m.truncated,
    model: m.model,
    tokens_in: m.tokens_in,
    tokens_out: m.tokens_out,
    latency_ms: m.latency_ms,
    created_at: m.created_at,
    // 迭代 4 D4-8：assistant 行内嵌 artifacts 全量（回放原子性；无产物为空数组）
    ...(m.role === 'assistant'
      ? { artifacts: (m.artifact_ids ?? []).map(toArtifactOut).filter((a): a is ArtifactOut => a !== null) }
      : {}),
  }
}

/** store 内 mock SSE 生成器落库入口（dev-only）：一轮对话写入 mock 会话库，供历史列表/回放消费 */
export interface MockTurnInput {
  sessionId: number | null
  agentCode: string | null
  input: string
  reply: string
  truncated: boolean
  model: string
  tokensIn: number
  tokensOut: number
  latencyMs: number
  /** 迭代 4：本回合工具调用序列（D4-7 落 tool 行；user 之后、assistant 之前） */
  toolCalls?: MockToolCallSpec[]
}

export function mockRecordTurn(
  accessToken: string | null,
  turn: MockTurnInput,
): { sessionId: number; messageId: number } | null {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return null
  let s =
    turn.sessionId !== null
      ? mockSessions.find(
          (x) => x.id === turn.sessionId && x.user_id === v.user.id && x.status === 'active',
        )
      : undefined
  const now = new Date().toISOString()
  if (!s) {
    mockSessionIdSeq += 1
    s = {
      id: mockSessionIdSeq,
      user_id: v.user.id,
      agent_code: turn.agentCode ?? 'general-agent',
      title: turn.input.slice(0, 20), // 标题=首条用户消息前 20 字（契约 7.2）
      is_pinned: false,
      status: 'active',
      source: 'user',
      created_at: now,
      updated_at: now,
      messages: [],
    }
    mockSessions.push(s)
  }
  const nextSeq = (): number => (s.messages.length > 0 ? s.messages[s.messages.length - 1].seq + 1 : 1)
  mockMsgIdSeq += 1
  s.messages.push({
    id: mockMsgIdSeq,
    seq: nextSeq(),
    role: 'user',
    msg_type: 'text',
    text: turn.input,
    truncated: false,
    model: null,
    tokens_in: null,
    tokens_out: null,
    latency_ms: null,
    created_at: now,
  })
  // 迭代 4 D4-7：tool 行紧随 user 消息之后、assistant 终态消息之前；artifact 归属会话回填
  const artifactIds: number[] = []
  for (const spec of turn.toolCalls ?? []) {
    if (spec.artifactId !== null) {
      artifactIds.push(spec.artifactId)
      const artifact = mockArtifacts.get(spec.artifactId)
      if (artifact) artifact.session_id = s.id
    }
    mockMsgIdSeq += 1
    s.messages.push({
      id: mockMsgIdSeq,
      seq: nextSeq(),
      role: 'tool',
      msg_type: 'tool_call',
      text: '',
      tool: {
        tool: spec.tool,
        display: spec.display,
        args: spec.args,
        status: spec.status,
        row_count: spec.rowCount,
        latency_ms: spec.latencyMs,
        truncated: spec.truncated,
        error: spec.error,
        artifact_id: spec.artifactId,
      },
      truncated: false,
      model: null,
      tokens_in: null,
      tokens_out: null,
      latency_ms: null,
      created_at: now,
    })
  }
  let assistantId = 0
  if (turn.reply.length > 0) {
    mockMsgIdSeq += 1
    assistantId = mockMsgIdSeq
    s.messages.push({
      id: assistantId,
      seq: nextSeq(),
      role: 'assistant',
      msg_type: 'text',
      text: turn.reply,
      artifact_ids: artifactIds,
      truncated: turn.truncated,
      model: turn.model,
      tokens_in: turn.tokensIn,
      tokens_out: turn.tokensOut,
      latency_ms: turn.latencyMs,
      created_at: now,
    })
  }
  s.updated_at = now
  return { sessionId: s.id, messageId: assistantId }
}

// ---------- 会话管理组 mock 处理器（契约 7.3） ----------
function handleSessionList(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const page = Math.max(1, Number(query.get('page')) || 1)
  const size = Math.max(1, Number(query.get('size')) || 20)
  const mine = mockSessions
    .filter((s) => s.user_id === v.user.id && s.status === 'active')
    .sort((a, b) => Number(b.is_pinned) - Number(a.is_pinned) || b.updated_at.localeCompare(a.updated_at))
  const items = mine.slice((page - 1) * size, page * size).map(toSummary)
  return { status: 200, body: ok({ items, total: mine.length, page, size }) }
}

function handleSessionDetail(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const s = findOwnSession(v.user, id)
  if (isMockResult(s)) return s
  return { status: 200, body: ok(toDetail(s)) }
}

function handleSessionMessages(
  accessToken: string | null | undefined,
  id: number,
  query: URLSearchParams,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const s = findOwnSession(v.user, id)
  if (isMockResult(s)) return s
  const size = Math.max(1, Number(query.get('size')) || 20)
  const beforeRaw = query.get('before_seq')
  const sorted = [...s.messages].sort((a, b) => a.seq - b.seq)
  const pool = beforeRaw !== null ? sorted.filter((m) => m.seq < Number(beforeRaw)) : sorted
  const slice = pool.slice(-size)
  const firstSeq = slice.length > 0 ? slice[0].seq : null
  const hasMore = firstSeq !== null && sorted.some((m) => m.seq < firstSeq)
  return { status: 200, body: ok({ items: slice.map(toMessageOut), has_more: hasMore }) }
}

function handleSessionRename(
  accessToken: string | null | undefined,
  id: number,
  body: unknown,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const s = findOwnSession(v.user, id)
  if (isMockResult(s)) return s
  const title = typeof (body as { title?: unknown } | null)?.title === 'string'
    ? ((body as { title: string }).title ?? '').trim()
    : ''
  if (title.length < 1 || title.length > 200) {
    return { status: 400, body: fail(40001, '标题长度须为 1~200 字') }
  }
  s.title = title
  s.updated_at = new Date().toISOString()
  return { status: 200, body: ok(toDetail(s)) }
}

function handleSessionDelete(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const s = findOwnSession(v.user, id)
  if (isMockResult(s)) return s
  s.status = 'deleted' // 软删：消息行物理保留，此后该 id 全接口 40401
  return { status: 200, body: ok(null) }
}

function handleSessionPin(
  accessToken: string | null | undefined,
  id: number,
  body: unknown,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireChatPerm(v.user)
  if (denied) return denied
  const s = findOwnSession(v.user, id)
  if (isMockResult(s)) return s
  s.is_pinned = (body as { is_pinned?: unknown } | null)?.is_pinned === true
  return { status: 200, body: ok(toDetail(s)) }
}

// ---------- 迭代 3：DS 模块 mock 处理器（T04 并行期全场景演示；T05 切真实联调后本段不再命中） ----------
// 场景开关（localStorage，与 chat 场景开关同先例）：
//   m10_mock_ds_test    = ok(默认) | unreachable | auth_failed | db_denied —— 连接测试三分类（D3-4）
//   m10_mock_ds_preview = ok(默认) | timeout(50401 熔断) | rate(42901 限流) | truncated(强制截断演示)
//   m10_mock_ds_scan    = ok(默认) | fail（扫描失败 scan_error=true，不阻塞手工录入，R3-15）

type MockDsStatus = 'untested' | 'connected' | 'error' | 'disabled'
type MockDsReason = 'ok' | 'unreachable' | 'auth_failed' | 'db_denied'

interface MockDs {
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
  status: MockDsStatus
  last_test_at: string | null
  last_test_reason: MockDsReason | null
  remark: string | null
  created_at: string
  updated_at: string
}

interface MockDsView {
  id: number
  datasource_id: number
  view_name: string
  display_name: string
  description: string | null
  columns: DsViewColumn[] | null
  status: 'active' | 'unregistered'
  registered_at: string
  unregistered_at: string | null
}

/** 预置 DS（镜像 003 种子 ensure_erp_datasource；status 起步 untested，懒心跳由前端进页触发） */
const mockDatasources: MockDs[] = [
  {
    id: dsSeed.datasource.id,
    name: dsSeed.datasource.name,
    code: dsSeed.datasource.code,
    type: dsSeed.datasource.type,
    host: dsSeed.datasource.host,
    port: dsSeed.datasource.port,
    database: dsSeed.datasource.database,
    auth_type: dsSeed.datasource.auth_type,
    username: dsSeed.datasource.username,
    readonly: dsSeed.datasource.readonly,
    status: 'untested',
    last_test_at: null,
    last_test_reason: null,
    remark: dsSeed.datasource.remark,
    created_at: dsSeed.datasource.created_at,
    updated_at: dsSeed.datasource.updated_at,
  },
]
let mockDsIdSeq = 100

/** 预注册视图（v_agent_smoke 12 列 137 行，截断演示数据集） */
const mockDsViews: MockDsView[] = [
  {
    id: dsSeed.preregistered_view.id,
    datasource_id: dsSeed.datasource.id,
    view_name: dsSeed.preregistered_view.view_name,
    display_name: dsSeed.preregistered_view.display_name,
    description: dsSeed.preregistered_view.description,
    columns: dsSeed.smoke_columns.map((c) => ({ ...c })),
    status: 'active',
    registered_at: '2026-08-30T02:05:00.000Z',
    unregistered_at: null,
  },
]
let mockDsViewIdSeq = 100

const DS_CODE_RE = /^[a-z0-9-]{2,64}$/
/** 两段式视图名（D3-5①：杜绝 bracket/空格/分号注入） */
const DS_VIEW_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,127}(\.[A-Za-z_][A-Za-z0-9_]{0,127})?$/

function requireDsPerm(user: SeedUser): MockResult | null {
  if (user.permissions.includes('datasource:manage')) return null
  return { status: 403, body: fail(40301, dsSeed.texts.forbidden) }
}

function findMockDs(id: number): MockDs | MockResult {
  const ds = mockDatasources.find((d) => d.id === id)
  if (!ds) return { status: 404, body: fail(40401, 'datasource not found (mock)') }
  return ds
}

function findActiveView(dsId: number, vid: number): MockDsView | MockResult {
  const view = mockDsViews.find((x) => x.id === vid && x.datasource_id === dsId && x.status === 'active')
  if (!view) return { status: 404, body: fail(40401, 'view not found (mock)') }
  return view
}

function toDsItem(ds: MockDs): DatasourceItem {
  return {
    id: ds.id,
    name: ds.name,
    code: ds.code,
    type: ds.type,
    host: ds.host,
    port: ds.port,
    database: ds.database,
    auth_type: ds.auth_type,
    username: ds.username,
    readonly: ds.readonly,
    status: ds.status,
    last_test_at: ds.last_test_at,
    last_test_reason: ds.last_test_reason,
    remark: ds.remark,
    view_count: mockDsViews.filter((v) => v.datasource_id === ds.id && v.status === 'active').length,
    grant_count: 0,
    created_at: ds.created_at,
    updated_at: ds.updated_at,
  }
}

function toViewItem(v: MockDsView): DsViewItem {
  return {
    id: v.id,
    view_name: v.view_name,
    display_name: v.display_name,
    description: v.description,
    columns: v.columns,
    status: v.status,
    registered_at: v.registered_at,
  }
}

/** 可中止延时（预览「取消」：abort 时抛 AbortError，与真实 fetch 中止语义一致） */
function abortableDelay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException('The operation was aborted', 'AbortError'))
      return
    }
    const onAbort = (): void => {
      window.clearTimeout(timer)
      reject(new DOMException('The operation was aborted', 'AbortError'))
    }
    const timer = window.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    signal?.addEventListener('abort', onAbort)
  })
}

/** v_agent_smoke 12 列 137 行确定性数据集（截断演示；值按行号派生，刷新页面结果一致） */
function smokeRow(i: number): DsPreviewRow {
  const pools = dsSeed.pools
  const item = pools.items[i % pools.items.length]
  const qty = ((i * 7) % 50) + 1
  const unitPrice = Math.round(((i * 137) % 900) + 100) / 10
  return [
    `SO2026${String(829001 + i)}`,
    new Date(Date.UTC(2026, 7, 29, 9, 30, 0) - i * 7 * 3600 * 1000).toISOString(),
    pools.customers[i % pools.customers.length],
    item[0],
    item[1],
    qty,
    unitPrice,
    Math.round(qty * unitPrice * 100) / 100,
    pools.warehouses[i % pools.warehouses.length],
    pools.statuses[i % pools.statuses.length],
    i % 3 === 0,
    i % 5 === 0 ? null : `批次${(i % 9) + 1}`,
  ]
}

/** 非预置视图的通用演示行（按 generic_columns 四列） */
function genericRow(i: number): DsPreviewRow {
  const names = dsSeed.pools.generic_names
  return [
    i + 1,
    `${names[i % names.length]}-${String(i + 1).padStart(3, '0')}`,
    new Date(Date.UTC(2026, 7, 1, 0, 0, 0) + i * 86400 * 1000).toISOString(),
    i % 4 === 0 ? null : `口径批次 ${(i % 6) + 1}`,
  ]
}

function previewRowsFor(view: MockDsView, count: number): DsPreviewRow[] {
  const isSmoke = view.view_name === dsSeed.preregistered_view.view_name
  const total = isSmoke ? dsSeed.smoke_row_total : 96
  const gen = isSmoke ? smokeRow : genericRow
  const n = Math.min(count, total)
  const rows: DsPreviewRow[] = []
  for (let i = 0; i < n; i += 1) rows.push(gen(i))
  return rows
}

function previewColumnsFor(view: MockDsView): DsViewColumn[] {
  if (view.columns && view.columns.length > 0) {
    return view.columns.map((c) => ({ name: c.name, data_type: c.data_type }))
  }
  return dsSeed.generic_columns.map((c) => ({ name: c.name, data_type: c.data_type }))
}

function handleDsList(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  return { status: 200, body: ok({ items: mockDatasources.map(toDsItem) }) }
}

function handleDsDetail(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  return { status: 200, body: ok(toDsItem(found)) }
}

function handleDsCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const p = (body ?? {}) as Record<string, unknown>
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const host = typeof p.host === 'string' ? p.host.trim() : ''
  const port = Number(p.port)
  const database = typeof p.database === 'string' ? p.database.trim() : ''
  const authType = typeof p.auth_type === 'string' ? p.auth_type : 'sql'
  const username = typeof p.username === 'string' ? p.username.trim() : ''
  const password = typeof p.password === 'string' ? p.password : ''
  const remark = typeof p.remark === 'string' && p.remark.trim() !== '' ? p.remark.trim() : null
  if (name.length < 1 || name.length > 64 || !DS_CODE_RE.test(code)) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  if (mockDatasources.some((d) => d.code === code)) {
    return { status: 400, body: fail(40001, dsSeed.texts.code_taken) }
  }
  if (authType === 'windows') {
    return { status: 400, body: fail(40001, dsSeed.texts.windows_auth) }
  }
  if (host.length < 1 || database.length < 1 || !Number.isInteger(port) || port < 1 || port > 65535) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  if (password.length < 1 || password.length > 128) {
    return { status: 400, body: fail(40001, dsSeed.texts.password_required) }
  }
  mockDsIdSeq += 1
  const now = new Date().toISOString()
  const ds: MockDs = {
    id: mockDsIdSeq,
    name,
    code,
    type: 'mssql',
    host,
    port,
    database,
    auth_type: 'sql',
    username,
    readonly: true,
    status: 'untested',
    last_test_at: null,
    last_test_reason: null,
    remark,
    created_at: now,
    updated_at: now,
  }
  mockDatasources.push(ds)
  return { status: 200, body: ok(toDsItem(ds)) }
}

function handleDsUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as Record<string, unknown>
  if (typeof p.name === 'string' && p.name.trim() !== '') found.name = p.name.trim()
  if (typeof p.host === 'string' && p.host.trim() !== '') found.host = p.host.trim()
  if (typeof p.port === 'number' && Number.isInteger(p.port) && p.port >= 1 && p.port <= 65535) {
    found.port = p.port
  }
  if (typeof p.database === 'string' && p.database.trim() !== '') found.database = p.database.trim()
  if (typeof p.username === 'string') found.username = p.username.trim()
  if (typeof p.remark === 'string') found.remark = p.remark.trim() === '' ? null : p.remark.trim()
  // password 缺省/空串=保持不变，非空=整体重置（D5；mock 不存凭据，语义生效即可）
  // 任何配置变更 → status 复位 untested + 懒心跳列清空 + engine 失效（D3-3/D3-11）
  found.status = 'untested'
  found.last_test_at = null
  found.last_test_reason = null
  found.updated_at = new Date().toISOString()
  return { status: 200, body: ok(toDsItem(found)) }
}

function handleDsDelete(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  // D3-8：同事务物理删除其下全部视图注册行
  for (let i = mockDsViews.length - 1; i >= 0; i -= 1) {
    if (mockDsViews[i].datasource_id === id) mockDsViews.splice(i, 1)
  }
  mockDatasources.splice(mockDatasources.indexOf(found), 1)
  return { status: 200, body: ok(null) }
}

async function handleDsTest(accessToken: string | null | undefined, id: number): Promise<MockResult> {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  const scenario = window.localStorage.getItem('m10_mock_ds_test') ?? 'ok'
  await abortableDelay(scenario === 'unreachable' ? 800 : 260)
  const now = new Date().toISOString()
  found.last_test_at = now
  if (scenario === 'ok') {
    found.status = 'connected'
    found.last_test_reason = 'ok'
    const data = { success: true, latency_ms: 92 + Math.floor(Math.random() * 160), reason_code: null }
    return { status: 200, body: ok(data) }
  }
  const reason: MockDsReason =
    scenario === 'auth_failed' || scenario === 'db_denied' ? scenario : 'unreachable'
  found.status = 'error'
  found.last_test_reason = reason
  const latency = reason === 'unreachable' ? 5012 : 280 + Math.floor(Math.random() * 60)
  return { status: 200, body: ok({ success: false, latency_ms: latency, reason_code: reason }) }
}

function handleDsViewList(
  accessToken: string | null | undefined,
  id: number,
  query: URLSearchParams,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  const includeHistory = query.get('include_unregistered') === '1'
  const items = mockDsViews
    .filter((x) => x.datasource_id === id && (includeHistory || x.status === 'active'))
    .sort((a, b) => b.registered_at.localeCompare(a.registered_at))
    .map(toViewItem)
  return { status: 200, body: ok({ items }) }
}

function handleDsViewRegister(
  accessToken: string | null | undefined,
  id: number,
  body: unknown,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as Record<string, unknown>
  const viewName = typeof p.view_name === 'string' ? p.view_name.trim() : ''
  const displayName = typeof p.display_name === 'string' ? p.display_name.trim() : ''
  const description =
    typeof p.description === 'string' && p.description.trim() !== '' ? p.description.trim() : null
  // 校验链（契约 7.3）：两段式正则 → 同库同名 active 重名 → 库内 IsView 核验（mock=库内视图目录）
  if (!DS_VIEW_NAME_RE.test(viewName) || displayName.length < 1 || displayName.length > 128) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  if (mockDsViews.some((x) => x.datasource_id === id && x.view_name === viewName && x.status === 'active')) {
    return { status: 400, body: fail(40001, dsSeed.texts.view_registered) }
  }
  if (!dsSeed.library_views.includes(viewName)) {
    return { status: 400, body: fail(40001, dsSeed.texts.view_not_found) }
  }
  mockDsViewIdSeq += 1
  const isSmoke = viewName === dsSeed.preregistered_view.view_name
  const view: MockDsView = {
    id: mockDsViewIdSeq,
    datasource_id: id,
    view_name: viewName,
    display_name: displayName,
    description,
    columns: (isSmoke ? dsSeed.smoke_columns : dsSeed.generic_columns).map((c) => ({ ...c })),
    status: 'active',
    registered_at: new Date().toISOString(),
    unregistered_at: null,
  }
  mockDsViews.push(view)
  return { status: 200, body: ok(toViewItem(view)) }
}

function handleDsViewUnregister(
  accessToken: string | null | undefined,
  dsId: number,
  vid: number,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const view = findActiveView(dsId, vid)
  if (isMockResult(view)) return view
  view.status = 'unregistered' // 软删（D3-8）；此后预览/列接口 40401，可重注册
  view.unregistered_at = new Date().toISOString()
  return { status: 200, body: ok(null) }
}

function handleDsViewColumns(
  accessToken: string | null | undefined,
  dsId: number,
  vid: number,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const view = findActiveView(dsId, vid)
  if (isMockResult(view)) return view
  const columns = (view.columns ?? dsSeed.generic_columns).map((c) => ({ ...c }))
  return { status: 200, body: ok({ columns }) }
}

async function handleDsPreview(
  accessToken: string | null | undefined,
  dsId: number,
  vid: number,
  body: unknown,
  signal?: AbortSignal,
): Promise<MockResult> {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const view = findActiveView(dsId, vid)
  if (isMockResult(view)) return view
  const rawLimit = (body as { limit?: unknown } | null)?.limit
  const limit = rawLimit === undefined || rawLimit === null ? 20 : Number(rawLimit)
  if (!Number.isInteger(limit) || limit < 1) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  const scenario = window.localStorage.getItem('m10_mock_ds_preview') ?? 'ok'
  if (scenario === 'rate') {
    return { status: 429, body: fail(42901, 'preview rate limited (mock)') }
  }
  if (scenario === 'timeout') {
    // 熔断演示：延迟后返回 50401（真实 15s 熔断由后端 pyodbc timeout 执行，mock 不空等）
    await abortableDelay(1600, signal)
    return { status: 504, body: fail(50401, 'preview timeout (mock)') }
  }
  const started = Date.now()
  await abortableDelay(140 + Math.floor(Math.random() * 120), signal)
  // 行数强制（D3-5③）：n=min(limit,100)，limit>100 按 100 执行且 truncated=true（非报错）
  const effective = scenario === 'truncated' ? 100 : Math.min(limit, 100)
  const truncated = scenario === 'truncated' ? true : limit > 100
  const rows = previewRowsFor(view, effective)
  const data = {
    columns: previewColumnsFor(view),
    rows,
    row_count: rows.length,
    truncated,
    latency_ms: Date.now() - started,
  }
  return { status: 200, body: ok(data) }
}

function handleDsScan(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(id)
  if (isMockResult(found)) return found
  // 扫描失败（库不可达）→ 200 + scan_error=true，不阻塞手工录入（R3-15）
  if (window.localStorage.getItem('m10_mock_ds_scan') === 'fail') {
    return { status: 200, body: ok({ view_names: [], scan_error: true }) }
  }
  return { status: 200, body: ok({ view_names: [...dsSeed.library_views] }) }
}

// ==================== 迭代 4：工具链 mock（T04 并行期；契约 §7.3/§7.5/§7.6） ====================
// 场景开关（localStorage）：
//   m10_mock_tpl_test = ok(默认) | rate(42901 限流) | timeout(50401 熔断) | truncated(100 行截断演示)
// 对话工具场景由 mockPlanToolScenario 按输入关键词驱动（关键词清单见 chat-replies.json tool_replies.triggers，
// 待 T02 第 1 天 DeepSeek tool_calls 分帧 spike 结论到达后按实录校准事件序列）。
const iter4 = dsSeed.iter4
const toolTexts = chatReplies.tool_replies

// ---------- artifact 存储（拍板②：行数据内嵌 meta_json，≤100 行） ----------
interface MockArtifact {
  id: number
  user_id: number
  session_id: number | null
  kind: string
  title: string
  columns: DsViewColumn[]
  rows: DsPreviewRow[]
  truncated: boolean
  created_at: string
}

const mockArtifacts = new Map<number, MockArtifact>()
let mockArtifactIdSeq = 100

function createMockArtifact(
  userId: number,
  title: string,
  columns: DsViewColumn[],
  rows: DsPreviewRow[],
  truncated: boolean,
): MockArtifact {
  mockArtifactIdSeq += 1
  const artifact: MockArtifact = {
    id: mockArtifactIdSeq,
    user_id: userId,
    session_id: null, // mockRecordTurn 回填（D4-6④ 口径：工具成功先产、终态回填归属）
    kind: 'data_table', // D4-14 执行口径
    title,
    columns,
    rows,
    truncated,
    created_at: new Date().toISOString(),
  }
  mockArtifacts.set(artifact.id, artifact)
  return artifact
}

function toArtifactOut(a: MockArtifact): ArtifactOut
function toArtifactOut(id: number): ArtifactOut | null
function toArtifactOut(x: MockArtifact | number): ArtifactOut | null {
  const a = typeof x === 'number' ? mockArtifacts.get(x) : x
  if (!a) return null
  return {
    id: a.id,
    kind: a.kind,
    title: a.title,
    columns: a.columns.map((c) => ({ name: c.name, data_type: c.data_type })),
    rows: a.rows,
    row_count: a.rows.length,
    truncated: a.truncated,
    created_at: a.created_at,
  }
}

// ---------- 工具演示数据生成器（确定性，刷新结果一致） ----------
function receiveColumns(): DsViewColumn[] {
  return iter4.receive_view.columns.map((c) => ({ ...c }))
}

/** 收料跟踪演示行（附录 C.1 口径 10 列；库位/收货日期含 null 演示 NULL 灰字） */
function receiveRow(i: number): DsPreviewRow {
  const pools = iter4.receive_pools
  const item = dsSeed.pools.items[i % dsSeed.pools.items.length]
  const baseTs = Date.UTC(2026, 7, 29, 10, 0, 0) - i * 26 * 3600 * 1000
  return [
    `RC2026${String(829011 - i)}`,
    pools.doc_statuses[i % pools.doc_statuses.length],
    pools.suppliers[i % pools.suppliers.length],
    item[0],
    item[1],
    dsSeed.pools.warehouses[i % dsSeed.pools.warehouses.length],
    pools.storage_locs[i % pools.storage_locs.length],
    i % 5 === 0 ? null : new Date(baseTs + 3600 * 1000).toISOString(),
    pools.receivers[i % pools.receivers.length],
    new Date(baseTs).toISOString(),
  ]
}

function receiveRows(count: number): DsPreviewRow[] {
  const n = Math.min(count, iter4.receive_view.row_total)
  const rows: DsPreviewRow[] = []
  for (let i = 0; i < n; i += 1) rows.push(receiveRow(i))
  return rows
}

/** 大结果集演示行（任务记录视图，generic 4 列 × 100 行截断护栏演示） */
function bigRows(count: number): DsPreviewRow[] {
  const rows: DsPreviewRow[] = []
  for (let i = 0; i < count; i += 1) rows.push(genericRow(i))
  return rows
}

// ---------- 工具场景规划（mock SSE 生成器的蓝本；spike 结论到达后按实录校准） ----------
export interface MockToolCallSpec {
  toolCallId: string
  tool: string
  display: string
  args: Record<string, unknown>
  status: 'ok' | 'error'
  rowCount: number
  latencyMs: number
  truncated: boolean
  error: { code: number; message: string } | null
  artifactId: number | null
  /** artifact 事件摘要所需（§7.3：{artifact_id, kind, title, row_count, truncated}） */
  artifactTitle: string | null
}

export interface MockToolScenario {
  steps: MockToolCallSpec[]
  reply: string
  /**
   * delta 前言（spike 形态①：真实模型要工具轮会先发 17~85 帧 content 前言再发 tool_calls）——
   * 事件序列 delta(前言)→tool_start→tool_end→[artifact]→delta(正文)→done。
   */
  preface?: string
  /**
   * 连续 4 轮强制收尾（spike 形态②：第 4 轮 round>max_rounds 无 tool_start、无流式碎片，
   * DSML 已被后端清洗，表现为缓冲后的一段单帧 delta 直接出现）。
   */
  forcedFinal?: boolean
}

let mockToolCallSeq = 0
function nextToolCallId(): string {
  mockToolCallSeq += 1
  return `call_${mockToolCallSeq}_${Math.random().toString(36).slice(2, 6)}`
}

function okSpec(
  tool: string,
  display: string,
  args: Record<string, unknown>,
  rowCount: number,
  latencyMs: number,
  truncated: boolean,
  artifact: MockArtifact | null,
): MockToolCallSpec {
  return {
    toolCallId: nextToolCallId(),
    tool,
    display,
    args,
    status: 'ok',
    rowCount,
    latencyMs,
    truncated,
    error: null,
    artifactId: artifact?.id ?? null,
    artifactTitle: artifact?.title ?? null,
  }
}

/**
 * 按输入关键词规划工具场景（迭代 4 §7.3 事件序列蓝本）：
 * - 无 datasource:read → 零工具痕迹 + 引导语回复（D6/US-6；工具清单按权限动态组装的服务端行为在 mock 层的镜像）
 * - 命中关键词 → 工具调用步骤序列（tool_start→tool_end→[artifact]）+ 助手回复
 * - 未命中 → null（走既有纯文本 mock 回复）
 */
export function mockPlanToolScenario(input: string, accessToken: string | null): MockToolScenario | null {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return null
  const triggers = toolTexts.triggers as Record<string, string[]>
  const hit = (key: string): boolean => (triggers[key] ?? []).some((kw) => input.includes(kw))
  let kind: string | null = null
  for (const key of ['loop', 'rate', 'big', 'template', 'multi', 'single']) {
    if (hit(key)) {
      kind = key
      break
    }
  }
  if (kind === null) return null
  // D6：无权限用户零工具痕迹，得引导语（前端不渲染任何工具事件）
  if (!v.user.permissions.includes('datasource:read')) {
    return { steps: [], reply: toolTexts.no_perm }
  }
  const d = iter4.display
  const receiveTitle = iter4.receive_view.display_name
  const userId = v.user.id
  switch (kind) {
    case 'loop': {
      // spike 形态②：连续 3 轮工具（达 max_rounds=3）→ 第 4 轮无 tool_start，文字缓冲后单帧出现
      const artifact = createMockArtifact(userId, receiveTitle, receiveColumns(), receiveRows(11), false)
      return {
        steps: [
          okSpec(
            'query_view',
            `${d.query_prefix}${receiveTitle}${d.suffix}`,
            { view_id: iter4.receive_view.id, limit: 20 },
            11,
            171,
            false,
            artifact,
          ),
          okSpec(
            'query_view',
            `${d.query_prefix}${receiveTitle}${d.suffix}`,
            { view_id: iter4.receive_view.id, limit: 50 },
            11,
            189,
            false,
            null,
          ),
          okSpec(
            'query_view',
            `${d.query_prefix}${receiveTitle}${d.suffix}`,
            { view_id: iter4.receive_view.id, limit: 100 },
            11,
            205,
            false,
            null,
          ),
        ],
        reply: toolTexts.forced_final,
        forcedFinal: true,
      }
    }
    case 'rate': {
      const spec: MockToolCallSpec = {
        toolCallId: nextToolCallId(),
        tool: 'query_view',
        display: `${d.query_prefix}${receiveTitle}${d.suffix}`,
        args: { view_id: iter4.receive_view.id, limit: 20 },
        status: 'error',
        rowCount: 0,
        latencyMs: 46,
        truncated: false,
        error: { code: 42901, message: dsSeed.texts.rate_limited },
        artifactId: null,
        artifactTitle: null,
      }
      return { steps: [spec], reply: toolTexts.rate_limited }
    }
    case 'big': {
      const artifact = createMockArtifact(
        userId,
        iter4.big_view.display_name,
        dsSeed.generic_columns.map((c) => ({ ...c })),
        bigRows(100),
        true,
      )
      return {
        steps: [
          okSpec(
            'query_view',
            `${d.query_prefix}${iter4.big_view.display_name}${d.suffix}`,
            { view_id: iter4.big_view.id, limit: 100 },
            100,
            620,
            true,
            artifact,
          ),
        ],
        reply: toolTexts.big,
      }
    }
    case 'template': {
      const tpl = mockTemplates[0]
      const artifact = createMockArtifact(userId, tpl.name, receiveColumns(), receiveRows(11), false)
      return {
        steps: [
          okSpec(
            'run_template',
            `${d.template_prefix}${tpl.name}${d.suffix}`,
            { template_code: tpl.code, params: { date_from: '2026-08-01', date_to: '2026-08-31' } },
            11,
            214,
            false,
            artifact,
          ),
        ],
        reply: toolTexts.template,
      }
    }
    case 'multi': {
      const artifact = createMockArtifact(userId, receiveTitle, receiveColumns(), receiveRows(11), false)
      return {
        steps: [
          okSpec('list_views', d.list_text, {}, 2, 14, false, null),
          okSpec(
            'get_view_schema',
            `${d.schema_prefix}${receiveTitle}${d.schema_suffix}`,
            { view_id: iter4.receive_view.id },
            10,
            9,
            false,
            null,
          ),
          okSpec(
            'query_view',
            `${d.query_prefix}${receiveTitle}${d.suffix}`,
            { view_id: iter4.receive_view.id, limit: 20 },
            11,
            183,
            false,
            artifact,
          ),
        ],
        reply: toolTexts.multi,
        // spike 形态①：前言 content 帧先于 tool_start 流出
        preface: toolTexts.multi_preface,
      }
    }
    default: {
      const artifact = createMockArtifact(userId, receiveTitle, receiveColumns(), receiveRows(11), false)
      return {
        steps: [
          okSpec(
            'query_view',
            `${d.query_prefix}${receiveTitle}${d.suffix}`,
            { view_id: iter4.receive_view.id, limit: 20 },
            11,
            183,
            false,
            artifact,
          ),
        ],
        reply: toolTexts.single,
      }
    }
  }
}

// ---------- GET /chat/artifacts/{id}（契约 7.6：40301 无点 + 40401 归属不暴露存在性） ----------
function handleArtifactGet(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  if (!v.user.permissions.includes('datasource:read')) {
    return { status: 403, body: fail(40301, dsSeed.texts.read_forbidden) }
  }
  const artifact = mockArtifacts.get(id)
  if (!artifact || artifact.user_id !== v.user.id) {
    return { status: 404, body: fail(40401, dsSeed.texts.artifact_not_found) }
  }
  return { status: 200, body: ok(toArtifactOut(artifact)) }
}

// ---------- SQL 模板 mock（契约 7.5，挂 datasource:manage；注册五道关的 mock 镜像，D4-9） ----------
interface MockTemplate {
  id: number
  datasource_id: number
  code: string
  name: string
  description: string | null
  sql_text: string
  params: TemplateParamDecl[]
  status: 'active' | 'disabled'
  created_at: string
  updated_at: string
}

/** 预置示例模板（附录 C.3 模板一口径；业务数据见 datasource-seed.json iter4.seed_template） */
const mockTemplates: MockTemplate[] = [
  {
    id: 21,
    datasource_id: dsSeed.datasource.id,
    code: iter4.seed_template.code,
    name: iter4.seed_template.name,
    description: iter4.seed_template.description,
    sql_text: iter4.seed_template.sql_text,
    params: iter4.seed_template.params.map((p) => ({ ...p, type: p.type as TemplateParamType })),
    status: 'active',
    created_at: '2026-08-30T03:00:00.000Z',
    updated_at: '2026-08-30T03:00:00.000Z',
  },
]
let mockTemplateIdSeq = 100

function toTemplateOut(t: MockTemplate): SqlTemplate {
  return {
    id: t.id,
    code: t.code,
    name: t.name,
    description: t.description,
    sql_text: t.sql_text,
    params: t.params.map((p) => ({ ...p })),
    status: t.status,
    created_at: t.created_at,
    updated_at: t.updated_at,
  }
}

function findMockTemplate(dsId: number, tid: number): MockTemplate | MockResult {
  const tpl = mockTemplates.find((x) => x.id === tid && x.datasource_id === dsId)
  if (!tpl) return { status: 404, body: fail(40401, dsSeed.texts.template_not_found) }
  return tpl
}

/** 字面量感知剥离：跳过 '...' 字符串字面量（含 '' 转义），供标识符/占位符提取（D4-9 tokenizer 的 mock 镜像） */
function stripSqlLiterals(sql: string): string {
  let out = ''
  let i = 0
  while (i < sql.length) {
    const ch = sql[i]
    if (ch === "'") {
      out += ' '
      i += 1
      while (i < sql.length) {
        if (sql[i] === "'" && sql[i + 1] === "'") {
          i += 2
        } else if (sql[i] === "'") {
          i += 1
          break
        } else {
          i += 1
        }
      }
    } else {
      out += ch
      i += 1
    }
  }
  return out
}

const TPL_PARAM_TYPES: readonly TemplateParamType[] = ['string', 'int', 'decimal', 'date', 'datetime']
const TPL_PARAM_NAME_RE = /^[A-Za-z_]\w{0,63}$/
const TPL_FORBIDDEN_RE =
  /\b(insert|update|delete|drop|alter|create|truncate|merge|exec|execute|grant|revoke|deny|backup|restore|openrowset|opendatasource|bulk|into|xp_\w*|sp_\w*)\b/i
const TPL_IDENT_RE = /(?:\bfrom|\bjoin)\s+(\[?[^\s,()\]]+\]?)/gi

/**
 * 注册校验 mock 镜像（D4-9 五道关之前四关；第⑤关 SET PARSEONLY 库内预检无法在 mock 层复现，省略）：
 * 返回首条错误明细（40001 message），通过返回 null。
 */
function validateTemplateRegistration(dsId: number, sqlText: string, params: TemplateParamDecl[]): string | null {
  // ① 文本关：禁注释 / 单语句 / SELECT·WITH 起始 / 禁词表
  let text = sqlText.trim()
  if (text.includes('--') || text.includes('/*')) return dsSeed.texts.tpl_comment
  if (text.endsWith(';')) text = text.slice(0, -1)
  if (text.includes(';')) return dsSeed.texts.tpl_stacked
  if (!/^(select|with)\b/i.test(text)) return dsSeed.texts.tpl_not_select
  if (TPL_FORBIDDEN_RE.test(text)) return dsSeed.texts.tpl_forbidden
  // ② 标识符白名单反查：FROM/JOIN 后标识符逐个比对 active 注册视图（末段名，大小写不敏感）
  const stripped = stripSqlLiterals(text)
  const whitelist = new Set(
    mockDsViews
      .filter((x) => x.datasource_id === dsId && x.status === 'active')
      .map((x) => x.view_name.split('.').pop()!.toLowerCase()),
  )
  TPL_IDENT_RE.lastIndex = 0
  let m = TPL_IDENT_RE.exec(stripped)
  while (m !== null) {
    const raw = m[1].replace(/[[\]]/g, '')
    const lastPart = raw.split('.').pop()!.toLowerCase()
    if (!whitelist.has(lastPart)) {
      return `${dsSeed.texts.tpl_unknown_view_prefix}${raw}`
    }
    m = TPL_IDENT_RE.exec(stripped)
  }
  // ③ 占位符双向核验：@name（拒 @@ 系统变量）⊆ 声明 且 声明 ⊆ 占位符
  if (/@@[A-Za-z_]/.test(stripped)) return dsSeed.texts.tpl_forbidden
  const placeholders = new Set<string>()
  const phRe = /@([A-Za-z_]\w*)/g
  let pm = phRe.exec(stripped)
  while (pm !== null) {
    placeholders.add(pm[1])
    pm = phRe.exec(stripped)
  }
  const declared = new Set(params.map((p) => p.name))
  for (const name of placeholders) {
    if (!declared.has(name)) return `${dsSeed.texts.tpl_param_undeclared_prefix}${name}`
  }
  for (const name of declared) {
    if (!placeholders.has(name)) return `${dsSeed.texts.tpl_param_unused_prefix}${name}`
  }
  // ④ params schema 关：名称正则 / 类型枚举 / pattern 仅 string 且为合法正则
  for (const p of params) {
    if (!TPL_PARAM_NAME_RE.test(p.name) || !TPL_PARAM_TYPES.includes(p.type)) {
      return dsSeed.texts.tpl_param_schema
    }
    if (p.pattern !== null && p.pattern !== '') {
      if (p.type !== 'string') return dsSeed.texts.tpl_param_schema
      try {
        new RegExp(p.pattern)
      } catch {
        return dsSeed.texts.tpl_param_schema
      }
    }
  }
  return null
}

function handleTemplateList(accessToken: string | null | undefined, dsId: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const items = mockTemplates
    .filter((x) => x.datasource_id === dsId)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))
    .map(toTemplateOut)
  return { status: 200, body: ok({ items }) }
}

function handleTemplateCreate(accessToken: string | null | undefined, dsId: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as Record<string, unknown>
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const description =
    typeof p.description === 'string' && p.description.trim() !== '' ? p.description.trim() : null
  const sqlText = typeof p.sql_text === 'string' ? p.sql_text : ''
  const params = Array.isArray(p.params) ? (p.params as TemplateParamDecl[]) : []
  if (!DS_CODE_RE.test(code) || name.length < 1 || name.length > 128 || sqlText.trim().length === 0) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  if (description !== null && description.length > 200) {
    return { status: 400, body: fail(40001, dsSeed.texts.bad_request) }
  }
  if (mockTemplates.some((x) => x.datasource_id === dsId && x.code === code)) {
    return { status: 400, body: fail(40001, dsSeed.texts.tpl_code_taken) }
  }
  const regError = validateTemplateRegistration(dsId, sqlText, params)
  if (regError !== null) return { status: 400, body: fail(40001, regError) }
  mockTemplateIdSeq += 1
  const now = new Date().toISOString()
  const tpl: MockTemplate = {
    id: mockTemplateIdSeq,
    datasource_id: dsId,
    code,
    name,
    description,
    sql_text: sqlText.trim(),
    params: params.map((x) => ({ ...x })),
    status: 'active',
    created_at: now,
    updated_at: now,
  }
  mockTemplates.push(tpl)
  return { status: 200, body: ok(toTemplateOut(tpl)) }
}

function handleTemplateUpdate(
  accessToken: string | null | undefined,
  dsId: number,
  tid: number,
  body: unknown,
): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const tpl = findMockTemplate(dsId, tid)
  if (isMockResult(tpl)) return tpl
  const p = (body ?? {}) as Record<string, unknown>
  const nextSql = typeof p.sql_text === 'string' ? p.sql_text : tpl.sql_text
  const nextParams = Array.isArray(p.params) ? (p.params as TemplateParamDecl[]) : tpl.params
  // sql_text/params 变更重跑注册五道关（契约 7.5）
  if (p.sql_text !== undefined || p.params !== undefined) {
    const regError = validateTemplateRegistration(dsId, nextSql, nextParams)
    if (regError !== null) return { status: 400, body: fail(40001, regError) }
  }
  if (typeof p.name === 'string' && p.name.trim() !== '') tpl.name = p.name.trim()
  if (typeof p.description === 'string') {
    tpl.description = p.description.trim() === '' ? null : p.description.trim()
  }
  tpl.sql_text = nextSql.trim()
  tpl.params = nextParams.map((x) => ({ ...x }))
  if (p.status === 'active' || p.status === 'disabled') tpl.status = p.status
  tpl.updated_at = new Date().toISOString()
  return { status: 200, body: ok(toTemplateOut(tpl)) }
}

function handleTemplateDelete(accessToken: string | null | undefined, dsId: number, tid: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const tpl = findMockTemplate(dsId, tid)
  if (isMockResult(tpl)) return tpl
  mockTemplates.splice(mockTemplates.indexOf(tpl), 1)
  return { status: 200, body: ok(null) }
}

/** 参数值按声明类型强校验（D4-10② 的 mock 镜像：int 拒 bool/数字串、date/datetime ISO 严格、string 长度+pattern） */
function validateTemplateParams(
  decls: TemplateParamDecl[],
  raw: Record<string, unknown>,
): string | null {
  for (const decl of decls) {
    const value = raw[decl.name]
    if (value === undefined || value === null || value === '') {
      if (decl.required) return `${dsSeed.texts.tpl_param_required_prefix}${decl.name}`
      continue
    }
    let valid = true
    switch (decl.type) {
      case 'int':
        valid = typeof value === 'number' && Number.isInteger(value)
        break
      case 'decimal':
        valid =
          (typeof value === 'number' && Number.isFinite(value)) ||
          (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))
        break
      case 'date':
        valid = typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(new Date(value).getTime())
        break
      case 'datetime':
        valid = typeof value === 'string' && !Number.isNaN(new Date(value).getTime())
        break
      case 'string': {
        valid = typeof value === 'string' && value.length <= 4000
        if (valid && decl.pattern) {
          try {
            valid = new RegExp(`^(?:${decl.pattern})$`).test(value as string)
          } catch {
            valid = false
          }
        }
        break
      }
    }
    if (!valid) return `${dsSeed.texts.tpl_param_type_prefix}${decl.name}`
  }
  return null
}

async function handleTemplateTest(
  accessToken: string | null | undefined,
  dsId: number,
  tid: number,
  body: unknown,
): Promise<MockResult> {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireDsPerm(v.user)
  if (denied) return denied
  const found = findMockDs(dsId)
  if (isMockResult(found)) return found
  const tpl = findMockTemplate(dsId, tid)
  if (isMockResult(tpl)) return tpl
  const rawParams = ((body as { params?: unknown } | null)?.params ?? {}) as Record<string, unknown>
  const paramError = validateTemplateParams(tpl.params, rawParams)
  if (paramError !== null) return { status: 400, body: fail(40001, paramError) }
  const scenario = window.localStorage.getItem('m10_mock_tpl_test') ?? 'ok'
  if (scenario === 'rate') {
    return { status: 429, body: fail(42901, dsSeed.texts.rate_limited) }
  }
  if (scenario === 'timeout') {
    await abortableDelay(1500)
    return { status: 504, body: fail(50401, 'template test timeout (mock)') }
  }
  const started = Date.now()
  await abortableDelay(180 + Math.floor(Math.random() * 120))
  // 同一管线护栏口径：fetchmany(101) → ≤100 行 + truncated（D4-10③）
  const truncated = scenario === 'truncated'
  const isReceive = tpl.sql_text.toLowerCase().includes('v_agent_receive_tracking')
  const rows = isReceive ? receiveRows(truncated ? 100 : 11) : bigRows(truncated ? 100 : 8)
  const columns = isReceive
    ? receiveColumns()
    : dsSeed.generic_columns.map((c) => ({ name: c.name, data_type: c.data_type }))
  const data: TemplateTestOut = {
    columns,
    rows,
    row_count: rows.length,
    truncated,
    latency_ms: Date.now() - started,
  }
  return { status: 200, body: ok(data) }
}

// ---------- 迭代 4 种子装配（收料视图注册行 + admin 工具会话 104，历史回放演示） ----------
mockDsViews.push({
  id: iter4.receive_view.id,
  datasource_id: dsSeed.datasource.id,
  view_name: iter4.receive_view.view_name,
  display_name: iter4.receive_view.display_name,
  description: iter4.receive_view.description,
  columns: receiveColumns(),
  status: 'active',
  registered_at: '2026-08-30T02:40:00.000Z',
  unregistered_at: null,
})

{
  // admin（id=1）历史会话：user → tool 行 → assistant（内嵌 artifact），回放折叠块+表格卡同构重现（US-4/A1②）
  const seedArtifact = createMockArtifact(
    1,
    iter4.receive_view.display_name,
    receiveColumns(),
    receiveRows(11),
    false,
  )
  seedArtifact.session_id = 104
  const d = iter4.display
  const mk = (seq: number, base: Omit<MockChatMessage, 'id' | 'seq'>): MockChatMessage => {
    mockMsgIdSeq += 1
    return { id: mockMsgIdSeq, seq, ...base }
  }
  const at = isoMinutesAgo(60 * 3)
  const toolDisplay = `${d.query_prefix}${iter4.receive_view.display_name}${d.suffix}`
  mockSessions.push({
    id: 104,
    user_id: 1,
    agent_code: 'general-agent',
    title: '查一下最近的收料记录',
    is_pinned: false,
    status: 'active',
    source: 'user',
    created_at: at,
    updated_at: at,
    messages: [
      mk(1, {
        role: 'user',
        msg_type: 'text',
        text: '查一下最近的收料记录',
        truncated: false,
        model: null,
        tokens_in: null,
        tokens_out: null,
        latency_ms: null,
        created_at: at,
      }),
      mk(2, {
        role: 'tool',
        msg_type: 'tool_call',
        text: '',
        tool: {
          tool: 'query_view',
          display: toolDisplay,
          args: { view_id: iter4.receive_view.id, limit: 20 },
          status: 'ok',
          row_count: 11,
          latency_ms: 183,
          truncated: false,
          error: null,
          artifact_id: seedArtifact.id,
        },
        truncated: false,
        model: null,
        tokens_in: null,
        tokens_out: null,
        latency_ms: null,
        created_at: at,
      }),
      mk(3, {
        role: 'assistant',
        msg_type: 'text',
        text: toolTexts.single,
        artifact_ids: [seedArtifact.id],
        truncated: false,
        model: 'deepseek-v4-flash',
        tokens_in: 860,
        tokens_out: 132,
        latency_ms: 3420,
        created_at: at,
      }),
    ],
  })
}

// ==================== 迭代 5：管理后台 mock（T04 并行期；契约 §7.2~7.5 + D5-x 口径镜像） ====================
// 场景开关（localStorage，与既有开关同先例）：
//   m10_mock_system        = ok(默认) | db-down | redis-down —— 监控页故障徽标演示（D5-10 接口仍 200）
//   m10_mock_purge_conflict = 1 时清理执行返 40903（purge:lock 持锁失败，D5-8）
// 密码校验/登录锁定读 mockPolicy（D5-2/D5-3 镜像：策略保存即生效，无需刷新页面之外的任何动作）。

/** 策略单行（默认与 005 种子一致：8/✓/✓/✓/0/0/5/600/30，D5-1） */
const mockPolicy: SecurityPolicyOut = {
  pwd_min_length: 8,
  pwd_require_upper: true,
  pwd_require_lower: true,
  pwd_require_digit: true,
  pwd_history_count: 0,
  pwd_expire_days: 0,
  login_fail_threshold: 5,
  login_lock_seconds: 600,
  session_retention_days: 30,
  purge_last_run_at: '2026-08-30T00:12:33.000Z',
  updated_at: '2026-08-30T00:12:33.000Z',
  updated_by: 1,
}

/**
 * 密码策略校验（D5-2 镜像）：唯一入口，建用户/改密/admin 重置三处统一；
 * 返回 null=通过，否则返回动态拼句文案（含当前策略描述，如「密码至少 10 位且需包含…」）。
 */
function validateMockPassword(password: string): string | null {
  if (password.length < mockPolicy.pwd_min_length || password.length > 128) {
    return `密码至少 ${mockPolicy.pwd_min_length} 位`
  }
  const parts: string[] = []
  if (mockPolicy.pwd_require_upper && !/[A-Z]/.test(password)) parts.push('大写字母')
  if (mockPolicy.pwd_require_lower && !/[a-z]/.test(password)) parts.push('小写字母')
  if (mockPolicy.pwd_require_digit && !/\d/.test(password)) parts.push('数字')
  if (parts.length > 0) {
    return `密码至少 ${mockPolicy.pwd_min_length} 位且需包含${parts.join('、')}`
  }
  return null
}

function requireMockPerm(user: SeedUser, perm: string): MockResult | null {
  if (user.permissions.includes(perm)) return null
  return { status: 403, body: fail(40301, '当前账号无此管理权限，请联系管理员') }
}

// ---------- 用量统计（D5-5 口径镜像：estimated 分列、UTC 日界、行数=调用次数、ROUND(x,3)） ----------
interface MockLlmRow {
  day: string // UTC 日历日（CONVERT(date, created_at) 同口径）
  user_id: number
  model: string
  agent: string | null // null=会话悬挂/无归属，dim=agent 归「未知」桶
  channel_code: string | null // D10-30：dim=channel 分组键，null=悬挂归 unknown 同 agent 口径
  estimated: 0 | 1
  tokens_in: number
  tokens_out: number
  status: 'ok' | 'error'
}

/** 近 60 天确定性调用记录（哈希造数，刷新结果一致；user_id=99 演示删用户兜底「用户#id」） */
const mockLlmRows: MockLlmRow[] = (() => {
  const rows: MockLlmRow[] = []
  const users = [1, 2, 3, 4, 99]
  for (let d = 0; d < 60; d += 1) {
    const day = new Date(Date.now() - d * 86400 * 1000).toISOString().slice(0, 10)
    for (const u of users) {
      const calls = (d * 731 + u * 97) % 4
      for (let c = 0; c < calls; c += 1) {
        const h = d * 731 + u * 97 + c * 13
        rows.push({
          day,
          user_id: u,
          model: h % 3 === 0 ? 'deepseek-v4-pro' : 'deepseek-v4-flash',
          agent: u === 99 || h % 7 === 0 ? null : 'general-agent',
          channel_code: h % 5 === 0 ? null : 'deepseek-main', // D10-30：约 1/5 悬挂演示 unknown 桶
          estimated: h % 4 === 0 ? 1 : 0,
          tokens_in: 120 + (h % 880),
          tokens_out: 60 + ((h >> 3) % 440),
          status: h % 29 === 0 ? 'error' : 'ok',
        })
      }
    }
  }
  return rows
})()

interface UsageAggregate {
  calls: number
  tokens_in_real: number
  tokens_in_est: number
  tokens_out_real: number
  tokens_out_est: number
  error_count: number
}

function emptyAgg(): UsageAggregate {
  return { calls: 0, tokens_in_real: 0, tokens_in_est: 0, tokens_out_real: 0, tokens_out_est: 0, error_count: 0 }
}

function accumulate(agg: UsageAggregate, r: MockLlmRow): void {
  agg.calls += 1
  if (r.estimated === 1) {
    agg.tokens_in_est += r.tokens_in
    agg.tokens_out_est += r.tokens_out
  } else {
    agg.tokens_in_real += r.tokens_in
    agg.tokens_out_real += r.tokens_out
  }
  if (r.status === 'error') agg.error_count += 1
}

/** est_ratio/fail_rate（ROUND(x,3)；分母 0 → 0，D5-5③④） */
function ratios(agg: UsageAggregate): { est_ratio: number; fail_rate: number } {
  const totalTokens = agg.tokens_in_real + agg.tokens_out_real + agg.tokens_in_est + agg.tokens_out_est
  const est = totalTokens === 0 ? 0 : (agg.tokens_in_est + agg.tokens_out_est) / totalTokens
  const fail = agg.calls === 0 ? 0 : agg.error_count / agg.calls
  return { est_ratio: Math.round(est * 1000) / 1000, fail_rate: Math.round(fail * 1000) / 1000 }
}

function finalizeAgg(key: string | number, label: string | null, agg: UsageAggregate): UsageRow {
  return { key, label, ...agg, ...ratios(agg) }
}

const USAGE_DIMS = ['day', 'user', 'model', 'agent', 'channel'] as const // D10-30：+channel
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/

function handleUsageStats(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'stats:read')
  if (denied) return denied
  const dim = query.get('dim') ?? 'day'
  if (!USAGE_DIMS.includes(dim as (typeof USAGE_DIMS)[number])) {
    return { status: 400, body: fail(40001, 'dim 须为 day|user|model|agent|channel') }
  }
  // 时间范围：缺省近 7 天闭区间；跨度 >90 天或起止倒置 → 40001（契约 7.2）
  const today = new Date().toISOString().slice(0, 10)
  const defFrom = new Date(Date.now() - 6 * 86400 * 1000).toISOString().slice(0, 10)
  const from = query.get('from') ?? defFrom
  const to = query.get('to') ?? today
  if (!DATE_RE.test(from) || !DATE_RE.test(to) || from > to) {
    return { status: 400, body: fail(40001, '时间范围不合法') }
  }
  const spanDays = (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86400000
  if (spanDays > 90) {
    return { status: 400, body: fail(40001, '时间跨度不能超过 90 天') }
  }
  const ranged = mockLlmRows.filter((r) => r.day >= from && r.day <= to)
  const groups = new Map<string | number, { label: string | null; agg: UsageAggregate }>()
  const groupOf = (key: string | number, label: string | null): UsageAggregate => {
    let g = groups.get(key)
    if (!g) {
      g = { label, agg: emptyAgg() }
      groups.set(key, g)
    }
    return g.agg
  }
  for (const r of ranged) {
    if (dim === 'day') accumulate(groupOf(r.day, null), r)
    else if (dim === 'user') {
      const u = mockAdminUsers.find((x) => x.id === r.user_id)
      // label=姓名（用户名）；删用户兜底「用户#id」（D5-5⑥）
      accumulate(groupOf(r.user_id, u ? `${u.name}（${u.username}）` : `用户#${r.user_id}`), r)
    } else if (dim === 'model') accumulate(groupOf(r.model, null), r)
    else if (dim === 'channel') {
      const key = r.channel_code ?? 'unknown'
      accumulate(groupOf(key, r.channel_code), r)
    } else {
      const key = r.agent ?? 'unknown'
      accumulate(groupOf(key, r.agent === null ? '未知' : agentNameOf(r.agent)), r)
    }
  }
  let rows = [...groups.entries()].map(([key, g]) => finalizeAgg(key, g.label, g.agg))
  // 排序口径：day 按 key 升序；user/model/agent 按 calls 降序（契约 7.2）
  if (dim === 'day') {
    rows = rows.sort((a, b) => String(a.key).localeCompare(String(b.key)))
  } else {
    rows = rows.sort((a, b) => b.calls - a.calls)
  }
  // tool_calls（P1）：dim=day 时 audit_log action='tool.invoke' 同范围按日计数并入（D5-5）
  if (dim === 'day') {
    const toolByDay = new Map<string, number>()
    for (const a of mockAuditRows) {
      if (a.action !== 'tool.invoke') continue
      const day = a.created_at.slice(0, 10)
      if (day < from || day > to) continue
      toolByDay.set(day, (toolByDay.get(day) ?? 0) + 1)
    }
    for (const row of rows) row.tool_calls = toolByDay.get(String(row.key)) ?? 0
  }
  const summary = emptyAgg()
  for (const r of ranged) accumulate(summary, r)
  const data: UsageOut = {
    dim: dim as UsageOut['dim'],
    from,
    to,
    summary: { ...summary, ...ratios(summary) },
    rows,
  }
  return { status: 200, body: ok(data) }
}

// ---------- 系统状态（D5-10 镜像：任一 down 接口仍 200；行数=即时快照） ----------
const mockModuleStartedAt = Date.now()

function handleSystemStatus(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'stats:read')
  if (denied) return denied
  const scenario = window.localStorage.getItem('m10_mock_system') ?? 'ok'
  const dbDown = scenario === 'db-down'
  const redisDown = scenario === 'redis-down'
  const messageCount = mockSessions.reduce((n, s) => n + s.messages.length, 0)
  // 迭代 7（契约 §7.6）：knowledge 区块——嵌入模型三态（m10_mock_kb_model 场景开关）/
  // 平台分块总量/各库明细/管道队列计数（blocked_model 不计入队列，D7/A3① 口径）
  advanceKbDocs()
  const kbModel = kbModelScenario()
  const data: SystemStatusOut = {
    version: '2.1.76',
    uptime_seconds: Math.floor((Date.now() - mockModuleStartedAt) / 1000) + 73211,
    db: { status: dbDown ? 'down' : 'up', latency_ms: dbDown ? null : 3 },
    redis: { status: redisDown ? 'down' : 'up', latency_ms: redisDown ? null : 1 },
    tables: {
      sys_user: mockAdminUsers.length,
      chat_session: mockSessions.length,
      chat_message: messageCount,
      llm_call_log: mockLlmRows.length,
      audit_log: mockAuditRows.length,
      artifact: mockArtifacts.size,
      sql_template: mockTemplates.length,
      security_policy: 1,
    },
    generated_at: new Date().toISOString(),
    knowledge: {
      chunk_strategy: { chunk_tokens: 512, overlap: 64 },
      embedding_model: {
        status: kbModel,
        model: 'bge-m3',
        dims: 1024,
        error:
          kbModel === 'load_failed'
            ? 'SentenceTransformer 加载失败：模型权重文件损坏或版本不兼容，请重新下载模型后重启服务。'
            : null,
      },
      total_chunks: mockKbChunks.length,
      queue: {
        pending: mockKbDocs.filter((d) => d.parse_status === 'pending').length,
        parsing: mockKbDocs.filter((d) => d.parse_status === 'parsing').length,
      },
      bases: mockKbBases.map((b) => ({ id: b.id, name: b.name, ...kbBaseCounts(b.id) })),
    },
  }
  return { status: 200, body: ok(data) }
}

// ---------- 审计查看（契约 7.3 镜像：四维筛选/稳定分页/operators/CSV 导出 D5-14） ----------
interface MockAuditRow {
  id: number
  user_id: number | null
  action: string
  target: string
  ip: string | null
  detail_json: string
  created_at: string
}

/** 2900 行确定性审计数据（PRD R5-03「1000+ 行分页稳定」演示；约 54 天跨度） */
const mockAuditRows: MockAuditRow[] = (() => {
  const rows: MockAuditRow[] = []
  const users = [
    { id: 1, username: 'admin' },
    { id: 2, username: 'demo' },
    { id: 3, username: 'zhang.wei' },
    { id: 4, username: 'li.na' },
  ]
  const receiveTitle = iter4.receive_view.display_name
  const base = Date.now()
  for (let i = 0; i < 2900; i += 1) {
    const h = i * 37 + 11
    const u = users[h % users.length]
    const createdAt = new Date(base - i * 27 * 60 * 1000).toISOString()
    const ip = h % 5 === 0 ? `10.10.8.${(h % 200) + 10}` : '127.0.0.1'
    const pick = h % 100
    if (pick < 26) {
      // 登录成功/失败/注销（登录日志 Tab 数据来源，R5-10）
      if (h % 9 === 0) {
        const locked = h % 27 === 0
        rows.push({
          id: 0,
          user_id: locked ? u.id : null, // 未知用户失败 user_id IS NULL（契约 7.3）
          action: 'auth.login_failed',
          target: 'auth:login',
          ip,
          detail_json: JSON.stringify({ reason: locked ? 'locked' : 'bad_password' }),
          created_at: createdAt,
        })
      } else if (h % 7 === 0) {
        rows.push({ id: 0, user_id: u.id, action: 'auth.logout', target: 'auth:logout', ip, detail_json: '{}', created_at: createdAt })
      } else {
        rows.push({ id: 0, user_id: u.id, action: 'auth.login', target: 'auth:login', ip, detail_json: JSON.stringify({ result: 'ok' }), created_at: createdAt })
      }
    } else if (pick < 46) {
      // 工具调用（六要素：操作者/工具/参数/行数/耗时/结果，PRD R5-04 展开核验）
      rows.push({
        id: 0,
        user_id: u.id,
        action: 'tool.invoke',
        target: 'datasource:1/view:11',
        ip,
        detail_json: JSON.stringify({
          tool: 'query_view',
          display: `正在查询 ${receiveTitle}…`,
          args: { view_id: iter4.receive_view.id, limit: 20 },
          row_count: 11,
          latency_ms: 120 + (h % 300),
          status: 'ok',
        }),
        created_at: createdAt,
      })
    } else if (pick < 56) {
      const actions = ['user.create', 'user.update', 'user.assign_roles', 'user.reset_pwd']
      rows.push({
        id: 0,
        user_id: 1,
        action: actions[h % actions.length],
        target: `user:${(h % 5) + 2}`,
        ip,
        detail_json: JSON.stringify({ operator: 'admin' }),
        created_at: createdAt,
      })
    } else if (pick < 63) {
      const actions = ['role.create', 'role.update', 'role.assign_perms', 'role.delete']
      rows.push({
        id: 0,
        user_id: 1,
        action: actions[h % actions.length],
        target: `role:${(h % 3) + 1}`,
        ip,
        detail_json: JSON.stringify({ operator: 'admin' }),
        created_at: createdAt,
      })
    } else if (pick < 72) {
      const actions = ['datasource.create', 'datasource.update', 'datasource.test', 'template.register', 'template.update']
      rows.push({
        id: 0,
        user_id: 1,
        action: actions[h % actions.length],
        target: `datasource:${(h % 3) + 1}`,
        ip,
        detail_json: JSON.stringify({ result: h % 6 === 0 ? 'error' : 'ok' }),
        created_at: createdAt,
      })
    } else if (pick < 76) {
      rows.push({
        id: 0,
        user_id: 1,
        action: 'session.purge',
        target: 'sessions:purge',
        ip,
        detail_json: JSON.stringify({
          trigger: h % 2 === 0 ? 'manual' : 'startup',
          dry_run: h % 4 === 0,
          retention_days: 30,
          sessions: 2,
          messages: 41,
          artifacts: 5,
          operator: h % 2 === 0 ? 'admin' : 'system',
        }),
        created_at: createdAt,
      })
    } else if (pick < 80) {
      rows.push({
        id: 0,
        user_id: 1,
        action: 'policy.update',
        target: 'security_policy:1',
        ip,
        detail_json: JSON.stringify({ changes: { pwd_min_length: { before: 8, after: 10 } } }),
        created_at: createdAt,
      })
    } else if (pick < 83) {
      rows.push({
        id: 0,
        user_id: 1,
        action: 'audit.export',
        target: 'audit_log:export',
        ip,
        detail_json: JSON.stringify({ filters: {}, row_count: 500 + (h % 400) }),
        created_at: createdAt,
      })
    } else if (pick < 92) {
      rows.push({
        id: 0,
        user_id: u.id,
        action: 'session.delete',
        target: `session:${100 + (h % 80)}`,
        ip,
        detail_json: '{}',
        created_at: createdAt,
      })
    } else {
      const actions = ['catalog.entry_publish', 'agent.chat', 'auth.change_password']
      rows.push({
        id: 0,
        user_id: u.id,
        action: actions[h % actions.length],
        target: `agent:${(h % 4) + 1}`,
        ip,
        detail_json: '{}',
        created_at: createdAt,
      })
    }
  }
  // id 按时间倒序编号（新行 id 大），与 created_at DESC + id DESC 稳定序一致（契约 7.3）
  rows.forEach((r, idx) => {
    r.id = rows.length - idx
  })
  return rows
})()
let mockAuditIdSeq = 3000

function auditUserOf(userId: number | null): { username: string | null; name: string | null } {
  if (userId === null) return { username: null, name: null }
  const u = mockAdminUsers.find((x) => x.id === userId)
  return u ? { username: u.username, name: u.name } : { username: null, name: null }
}

function filterAuditRows(query: URLSearchParams): MockAuditRow[] {
  const userIdRaw = query.get('user_id')
  const userId = userIdRaw !== null && userIdRaw !== '' ? Number(userIdRaw) : null
  const action = query.get('action') ?? ''
  const from = query.get('from') ?? ''
  const to = query.get('to') ?? ''
  const keyword = (query.get('keyword') ?? '').slice(0, 64)
  return mockAuditRows.filter((r) => {
    if (userId !== null && r.user_id !== userId) return false
    if (action !== '') {
      // action 精确或前缀组（auth.* → LIKE 'auth.%'，契约 7.3）
      if (action.endsWith('.*')) {
        if (!r.action.startsWith(action.slice(0, -1))) return false
      } else if (r.action !== action) return false
    }
    const day = r.created_at.slice(0, 10)
    if (from !== '' && day < from) return false
    if (to !== '' && day > to) return false
    if (keyword !== '' && !r.target.includes(keyword)) return false
    return true
  })
}

function toAuditItem(r: MockAuditRow): AuditLogItem {
  const u = auditUserOf(r.user_id)
  return {
    id: r.id,
    user_id: r.user_id,
    username: u.username,
    name: u.name,
    action: r.action,
    target: r.target,
    ip: r.ip,
    detail_json: r.detail_json,
    created_at: r.created_at,
  }
}

function handleAuditLogs(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'audit:read')
  if (denied) return denied
  const size = Number(query.get('size') ?? '20')
  if (size !== 20 && size !== 50) {
    return { status: 400, body: fail(40001, 'size 须为 20 或 50') }
  }
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const filtered = filterAuditRows(query) // 生成序即 created_at DESC + id DESC 稳定序
  const items = filtered.slice((page - 1) * size, page * size).map(toAuditItem)
  return { status: 200, body: ok({ total: filtered.length, page, size, items }) }
}

function handleAuditOperators(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'audit:read')
  if (denied) return denied
  const ids = [...new Set(mockAuditRows.map((r) => r.user_id).filter((x): x is number => x !== null))]
  const items = ids
    .map((id) => mockAdminUsers.find((u) => u.id === id))
    .filter((u): u is (typeof mockAdminUsers)[number] => u !== undefined)
    .map((u) => ({ user_id: u.id, username: u.username, name: u.name }))
  return { status: 200, body: ok({ items }) }
}

/** CSV 单元格转义（D5-14：detail_json 原样入单元格，双引号翻倍） */
function csvCell(value: string | number | null): string {
  const s = value === null ? '' : String(value)
  return `"${s.replace(/"/g, '""')}"`
}

function handleAuditExport(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'audit:read')
  if (denied) return denied
  const filtered = filterAuditRows(query)
  if (filtered.length > 10000) {
    return { status: 400, body: fail(40001, '结果过多，请先收窄筛选') }
  }
  const header = 'id,created_at,user_id,username,action,target,ip,detail_json'
  const lines = filtered.map((r) => {
    const u = auditUserOf(r.user_id)
    return [r.id, r.created_at, r.user_id, u.username, r.action, r.target, r.ip, r.detail_json]
      .map(csvCell)
      .join(',')
  })
  // UTF-8 BOM 保证 Excel 中文不乱码（D5-14）
  const csv = `\ufeff${header}\n${lines.join('\n')}`
  const now = new Date()
  const pad = (n: number): string => String(n).padStart(2, '0')
  const filename = `audit_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}.csv`
  // 落审计 audit.export（D5-14 镜像）
  mockAuditIdSeq += 1
  mockAuditRows.unshift({
    id: mockAuditIdSeq,
    user_id: v.user.id,
    action: 'audit.export',
    target: 'audit_log:export',
    ip: '127.0.0.1',
    detail_json: JSON.stringify({ filters: {}, row_count: filtered.length }),
    created_at: new Date().toISOString(),
  })
  return { status: 200, body: ok({ csv, filename }) }
}

// ---------- 策略与会话清理（契约 7.4 镜像；D5-1 保存即生效 / D5-7/D5-8 清理口径） ----------
const POLICY_RANGES: Array<{ key: keyof SecurityPolicyOut; min: number; max: number }> = [
  { key: 'pwd_min_length', min: 8, max: 64 },
  { key: 'pwd_history_count', min: 0, max: 24 },
  { key: 'pwd_expire_days', min: 0, max: 365 },
  { key: 'login_fail_threshold', min: 3, max: 10 },
  { key: 'login_lock_seconds', min: 60, max: 3600 },
  { key: 'session_retention_days', min: 7, max: 365 },
]
const POLICY_BOOL_KEYS = ['pwd_require_upper', 'pwd_require_lower', 'pwd_require_digit'] as const
const POLICY_READONLY_KEYS = ['purge_last_run_at', 'updated_at', 'updated_by']

function handlePolicyGet(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'policy:manage')
  if (denied) return denied
  return { status: 200, body: ok({ ...mockPolicy }) }
}

function handlePolicyPut(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'policy:manage')
  if (denied) return denied
  const p = (body ?? {}) as Record<string, unknown>
  // 只读字段不接受写入（extra='forbid' 镜像，契约 7.4）
  for (const key of POLICY_READONLY_KEYS) {
    if (key in p) return { status: 400, body: fail(40001, `字段 ${key} 不接受写入`) }
  }
  // 全字段必填 + 范围校验（与 CHECK 同域，越界 40001 行内明细）
  for (const { key, min, max } of POLICY_RANGES) {
    const value = Number(p[key])
    if (!Number.isInteger(value) || value < min || value > max) {
      return { status: 400, body: fail(40001, `${key} 须为 ${min}-${max} 的整数`) }
    }
  }
  for (const key of POLICY_BOOL_KEYS) {
    if (typeof p[key] !== 'boolean') {
      return { status: 400, body: fail(40001, `${key} 须为布尔值`) }
    }
  }
  // 写库 + 本进程缓存即刻刷新（mock 单对象天然一致）+ policy.update 审计（仅实际变更字段，D5-16）
  const changes: Record<string, { before: unknown; after: unknown }> = {}
  const writable = mockPolicy as unknown as Record<string, unknown>
  for (const { key } of POLICY_RANGES) {
    if (mockPolicy[key] !== Number(p[key])) {
      changes[key] = { before: mockPolicy[key], after: Number(p[key]) }
    }
    writable[key] = Number(p[key])
  }
  for (const key of POLICY_BOOL_KEYS) {
    if (mockPolicy[key] !== p[key]) changes[key] = { before: mockPolicy[key], after: p[key] }
    writable[key] = p[key]
  }
  mockPolicy.updated_at = new Date().toISOString()
  mockPolicy.updated_by = v.user.id
  mockAuditIdSeq += 1
  mockAuditRows.unshift({
    id: mockAuditIdSeq,
    user_id: v.user.id,
    action: 'policy.update',
    target: 'security_policy:1',
    ip: '127.0.0.1',
    detail_json: JSON.stringify({ changes }),
    created_at: new Date().toISOString(),
  })
  return { status: 200, body: ok({ ...mockPolicy }) }
}

/** 清理目标集状态（dry-run 与执行共用同一份计数，结构上保证预告数=实际删除数，D5-7） */
const mockPurgeTargets = { sessions: 2, messages: 41, artifacts: 5 }

function handlePurge(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'session:purge')
  if (denied) return denied
  const dryRun = (body as { dry_run?: unknown } | null)?.dry_run !== false // 缺省 true 安全默认
  if (!dryRun && window.localStorage.getItem('m10_mock_purge_conflict') === '1') {
    // purge:lock 持锁失败（D5-8 镜像）
    return { status: 409, body: fail(40903, '清理任务正在执行中') }
  }
  const result = {
    dry_run: dryRun,
    retention_days: mockPolicy.session_retention_days,
    sessions: mockPurgeTargets.sessions,
    messages: mockPurgeTargets.messages,
    artifacts: mockPurgeTargets.artifacts,
    executed_at: new Date().toISOString(),
  }
  if (!dryRun) {
    mockPurgeTargets.sessions = 0
    mockPurgeTargets.messages = 0
    mockPurgeTargets.artifacts = 0
    mockPolicy.purge_last_run_at = result.executed_at // 仅执行成功回写（D5-8②）
  }
  // dry-run 与执行均落 session.purge 审计（trigger=manual，D5-8③）
  mockAuditIdSeq += 1
  mockAuditRows.unshift({
    id: mockAuditIdSeq,
    user_id: v.user.id,
    action: 'session.purge',
    target: 'sessions:purge',
    ip: '127.0.0.1',
    detail_json: JSON.stringify({
      trigger: 'manual',
      dry_run: dryRun,
      retention_days: result.retention_days,
      sessions: result.sessions,
      messages: result.messages,
      artifacts: result.artifacts,
      operator: v.user.username,
    }),
    created_at: result.executed_at,
  })
  return { status: 200, body: ok(result) }
}

// ---------- 用户/角色 CRUD（D5-15 镜像：后端接口迭代 1 已验收，mock 补页面化演示） ----------
interface MockAdminUser {
  id: number
  username: string
  name: string
  status: 'active' | 'disabled' | 'pending'
  role_ids: number[]
  last_login_at: string | null
  created_at: string
}

interface MockRole {
  id: number
  code: string
  name: string
  description: string | null
  builtin: boolean
  permission_ids: number[]
}

const mockAdminUsers: MockAdminUser[] = adminSeed.users.map((u) => ({
  id: u.id,
  username: u.username,
  name: u.name,
  status: u.status as 'active' | 'disabled',
  role_ids: [...u.role_ids],
  last_login_at: u.last_login_at,
  created_at: u.created_at,
}))
let mockAdminUserIdSeq = 100

const mockRoles: MockRole[] = adminSeed.roles.map((r) => ({
  id: r.id,
  code: r.code,
  name: r.name,
  description: r.description,
  builtin: r.builtin,
  permission_ids: [...r.permission_ids],
}))
let mockRoleIdSeq = 100

const mockPermissions: PermissionOut[] = adminSeed.permissions.map((p) => ({
  id: p.id,
  code: p.code,
  name: p.name,
  type: p.type,
  parent_id: null,
}))

function roleBriefOf(roleId: number): { id: number; code: string; name: string } | null {
  const r = mockRoles.find((x) => x.id === roleId)
  return r ? { id: r.id, code: r.code, name: r.name } : null
}

function toAdminUserOut(u: MockAdminUser): AdminUserOut {
  return {
    id: u.id,
    username: u.username,
    name: u.name,
    dept_id: null,
    status: u.status,
    roles: u.role_ids.map(roleBriefOf).filter((r): r is { id: number; code: string; name: string } => r !== null),
    web_search_enabled: u.id === 1,
    chat_input_enabled: true,
    last_login_at: u.last_login_at,
    created_at: u.created_at,
  }
}

function toRoleOut(r: MockRole): RoleOut {
  return {
    id: r.id,
    code: r.code,
    name: r.name,
    description: r.description,
    builtin: r.builtin,
    user_count: mockAdminUsers.filter((u) => u.role_ids.includes(r.id)).length,
    permission_ids: [...r.permission_ids],
  }
}

const USERNAME_RE = /^[A-Za-z0-9._-]{2,64}$/

function handleUserList(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.min(100, Math.max(1, Number(query.get('size') ?? '20') || 20))
  const keyword = (query.get('keyword') ?? '').toLowerCase()
  const status = query.get('status') ?? ''
  const filtered = mockAdminUsers.filter((u) => {
    if (status !== '' && u.status !== status) return false
    if (keyword !== '' && !u.username.toLowerCase().includes(keyword) && !u.name.toLowerCase().includes(keyword)) {
      return false
    }
    return true
  })
  const items = filtered.slice((page - 1) * size, page * size).map(toAdminUserOut)
  return { status: 200, body: ok({ items, total: filtered.length, page, size }) }
}

function handleUserDetail(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  return { status: 200, body: ok({ ...toAdminUserOut(u), role_ids: [...u.role_ids] }) }
}

function handleUserCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const p = (body ?? {}) as Record<string, unknown>
  const username = typeof p.username === 'string' ? p.username : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const password = typeof p.password === 'string' ? p.password : ''
  const roleIds = Array.isArray(p.role_ids) ? (p.role_ids as number[]) : []
  if (!USERNAME_RE.test(username) || name.length < 1 || name.length > 64) {
    return { status: 400, body: fail(40001, '用户名或姓名不合法') }
  }
  if (mockAdminUsers.some((u) => u.username === username)) {
    return { status: 409, body: fail(40901, '用户名已存在') }
  }
  // 密码按策略表校验（D5-2 镜像：service 层动态文案）
  const pwdError = validateMockPassword(password)
  if (pwdError !== null) return { status: 400, body: fail(40001, pwdError) }
  mockAdminUserIdSeq += 1
  const user: MockAdminUser = {
    id: mockAdminUserIdSeq,
    username,
    name,
    status: 'active',
    role_ids: roleIds.filter((id) => mockRoles.some((r) => r.id === id)),
    last_login_at: null,
    created_at: new Date().toISOString(),
  }
  mockAdminUsers.push(user)
  return { status: 200, body: ok(toAdminUserOut(user)) }
}

function handleUserApprove(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  if (u.status !== 'pending') return { status: 400, body: fail(40001, '仅待审核账号可执行审核通过') }
  u.status = 'active'
  return { status: 200, body: ok({ id, status: 'active' }) }
}

function handleUserReject(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  if (u.status !== 'pending') return { status: 400, body: fail(40001, '仅待审核账号可执行拒绝') }
  mockAdminUsers.splice(mockAdminUsers.indexOf(u), 1)
  return { status: 200, body: ok({ id, status: 'rejected' }) }
}

function handleUserUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  const p = (body ?? {}) as Record<string, unknown>
  if (p.status !== undefined && p.status !== 'active' && p.status !== 'disabled') {
    return { status: 400, body: fail(40001, 'status 不合法') }
  }
  // 自停保护（D5-15 镜像）
  if (p.status === 'disabled' && u.id === v.user.id) {
    return { status: 400, body: fail(40001, '不能停用当前登录账号') }
  }
  if (typeof p.name === 'string' && p.name.trim() !== '') u.name = p.name.trim()
  if (p.status === 'active' || p.status === 'disabled') u.status = p.status
  return { status: 200, body: ok(toAdminUserOut(u)) }
}

function handleUserAssignRoles(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  const roleIds = (body as { role_ids?: unknown } | null)?.role_ids
  u.role_ids = Array.isArray(roleIds) ? roleIds.filter((rid) => mockRoles.some((r) => r.id === rid)) : []
  return { status: 200, body: ok(toAdminUserOut(u)) }
}

function handleUserResetPwd(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'user:manage')
  if (denied) return denied
  const u = mockAdminUsers.find((x) => x.id === id)
  if (!u) return { status: 404, body: fail(40401, '用户不存在') }
  const newPassword = (body as { new_password?: unknown } | null)?.new_password
  // 密码按策略表校验（D5-2 镜像；must_change_pwd=1 + token_version+1 语义为后端行为，mock 省略）
  const pwdError = validateMockPassword(typeof newPassword === 'string' ? newPassword : '')
  if (pwdError !== null) return { status: 400, body: fail(40001, pwdError) }
  return { status: 200, body: ok(null) }
}

function handleRoleList(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  return { status: 200, body: ok({ items: mockRoles.map(toRoleOut) }) }
}

function handleRoleDetail(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  const r = mockRoles.find((x) => x.id === id)
  if (!r) return { status: 404, body: fail(40401, '角色不存在') }
  return { status: 200, body: ok(toRoleOut(r)) }
}

function handleRoleCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  const p = (body ?? {}) as Record<string, unknown>
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const description = typeof p.description === 'string' && p.description.trim() !== '' ? p.description.trim() : null
  if (code.length < 2 || code.length > 64 || name.length < 1 || name.length > 64) {
    return { status: 400, body: fail(40001, '编码或角色名不合法') }
  }
  if (mockRoles.some((r) => r.code === code)) {
    return { status: 409, body: fail(40901, '角色编码已存在') }
  }
  mockRoleIdSeq += 1
  const role: MockRole = { id: mockRoleIdSeq, code, name, description, builtin: false, permission_ids: [] }
  mockRoles.push(role)
  return { status: 200, body: ok(toRoleOut(role)) }
}

function handleRoleUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  const r = mockRoles.find((x) => x.id === id)
  if (!r) return { status: 404, body: fail(40401, '角色不存在') }
  const p = (body ?? {}) as Record<string, unknown>
  // R5-13/D5-12 镜像：extra='forbid'，仅接受 name/description（permission_ids 等 → 40001）
  for (const key of Object.keys(p)) {
    if (key !== 'name' && key !== 'description') {
      return { status: 400, body: fail(40001, `字段 ${key} 不允许在此接口提交`) }
    }
  }
  // 内置角色仅可改描述（D5-15 镜像）
  if (r.builtin && typeof p.name === 'string' && p.name !== r.name) {
    return { status: 403, body: fail(40303, '内置角色仅可修改描述') }
  }
  if (!r.builtin && typeof p.name === 'string' && p.name.trim() !== '') r.name = p.name.trim()
  if (typeof p.description === 'string') r.description = p.description.trim() === '' ? null : p.description.trim()
  return { status: 200, body: ok(toRoleOut(r)) }
}

function handleRoleDelete(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  const r = mockRoles.find((x) => x.id === id)
  if (!r) return { status: 404, body: fail(40401, '角色不存在') }
  if (r.builtin) return { status: 403, body: fail(40303, '内置角色不可删除') }
  const userCount = mockAdminUsers.filter((u) => u.role_ids.includes(id)).length
  if (userCount > 0) return { status: 409, body: fail(40902, '该角色下仍有用户，无法删除') }
  mockRoles.splice(mockRoles.indexOf(r), 1)
  return { status: 200, body: ok(null) }
}

function handleRoleAssignPerms(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  const r = mockRoles.find((x) => x.id === id)
  if (!r) return { status: 404, body: fail(40401, '角色不存在') }
  // r_admin 权限装配保护（D5-15 镜像）
  if (r.code === 'r_admin') return { status: 403, body: fail(40303, '内置管理员角色的权限不可修改') }
  const permIds = (body as { permission_ids?: unknown } | null)?.permission_ids
  r.permission_ids = Array.isArray(permIds)
    ? permIds.filter((pid) => mockPermissions.some((p) => p.id === pid))
    : []
  return { status: 200, body: ok(toRoleOut(r)) }
}

function handlePermissionList(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'role:manage')
  if (denied) return denied
  return { status: 200, body: ok({ items: mockPermissions.map((p) => ({ ...p })) }) }
}

// ==================== 迭代 6：智能体管理 + 应用发布 + 调度任务 mock（T04 并行期；契约 §7.2~7.5） ====================
// 场景开关（localStorage，与既有开关同先例）：
//   m10_mock_task_run    = ok(默认) | error | timeout —— 立即运行终态（行内轮询演示）
//   m10_mock_agent_offline = 1 —— 应用/智能体下线场景：chat 发送 40304（既有），任务立即运行终态=error「智能体已下线」
// 业务数据文案全部存于 catalog-seed.json / chat-replies.json（A2 铁律顺延）。

// ---------- 智能体运行时注册表（含新建；general-agent 内置保护 40303） ----------
interface MockAgent {
  id: number
  code: string
  name: string
  category_code: string | null
  model: string | null
  system_prompt: string
  welcome_prompt: string | null
  guardrails_json: string | null
  status: 'draft' | 'published' | 'offline'
  version: number
  updated_at: string
  channel_code: string | null // D10-30
  skill_ids: number[] // 预绑定技能（D10-21②；AgentItem.skills 经 mockSkillRefs 翻译）
  webapp_ids: number[] // 绑定网页小程序（012；AgentItem.webapps 经 mockWebappRefs 翻译）
}

interface MockAgentVersion {
  agent_id: number
  version: number
  change_note: string | null
  created_by: string
  created_at: string
  definition_json: AgentDefinition
}

const mockAgents: MockAgent[] = seed.agents.map((a, idx) => ({
  id: idx + 1,
  code: a.code,
  name: a.name,
  category_code: a.category_code,
  model: a.model,
  system_prompt: a.system_prompt,
  welcome_prompt: a.welcome_prompt,
  guardrails_json: a.guardrails_json,
  status: a.status as MockAgent['status'],
  version: a.version,
  updated_at: a.updated_at,
  channel_code: null, // D10-30：种子默认走平台默认通道，运行期可经 PUT 绑定
  skill_ids: [],
  webapp_ids: [],
}))
let mockAgentIdSeq = 100

/** v1 初始快照（共享约定 46：内容字段全量、不含 status/version） */
const mockAgentVersions: MockAgentVersion[] = mockAgents.map((a) => ({
  agent_id: a.id,
  version: 1,
  change_note: null,
  created_by: 'admin',
  created_at: a.updated_at,
  definition_json: {
    code: a.code,
    name: a.name,
    category_code: a.category_code,
    model: a.model,
    system_prompt: a.system_prompt,
    welcome_prompt: a.welcome_prompt,
    guardrails_json: a.guardrails_json,
  },
}))

const BUILTIN_AGENT_CODE = 'general-agent'
const AGENT_CODE_RE = /^[a-z0-9][a-z0-9-]{1,63}$/

/** 标记段自动注入（R6-02，与 004 种子同文；任一标记已存在 → 原样透传幂等） */
const DS_TOOLS_SEGMENT =
  '<!--DS_TOOLS:BEGIN-->\n【数据查询能力】你可以调用数据查询工具回答数据类问题：先用 list_views 发现可用视图，必要时用 get_view_schema 查看列结构，再用 query_view 查询；用户问题与某个 SQL 模板用途匹配时，优先用 run_template 并按要求传参。查询结果会以表格卡片形式完整呈现给用户，你只需基于返回的摘要进行解读和回答。严禁编造任何数据；工具返回错误时，用自然语言向用户解释原因并给出建议。\n<!--DS_TOOLS:END-->'
const NO_DS_PERM_SEGMENT =
  '<!--NO_DS_PERM:BEGIN-->\n【数据查询权限说明】当前账号未开通数据查询权限。当用户提出查数、取数、统计、报表等数据类请求时，明确告知「当前账号未开通数据查询权限，请联系管理员开通」，并可说明管理员在角色管理中勾选 datasource:read 即可授权。严禁编造、估算或推测任何业务数据；除此之外的其他类型问题正常回答。\n<!--NO_DS_PERM:END-->'

function injectMarkerSegments(prompt: string): string {
  if (prompt.includes('<!--DS_TOOLS:BEGIN-->') || prompt.includes('<!--NO_DS_PERM:BEGIN-->')) return prompt
  return `${prompt}\n\n${DS_TOOLS_SEGMENT}\n${NO_DS_PERM_SEGMENT}`
}

function snapshotOf(agent: MockAgent, changeNote: string | null, operator: string): MockAgentVersion {
  return {
    agent_id: agent.id,
    version: agent.version,
    change_note: changeNote,
    created_by: operator,
    created_at: new Date().toISOString(),
    definition_json: {
      code: agent.code,
      name: agent.name,
      category_code: agent.category_code,
      model: agent.model,
      system_prompt: agent.system_prompt,
      welcome_prompt: agent.welcome_prompt,
      guardrails_json: agent.guardrails_json,
    },
  }
}

function findMockAgent(id: number): MockAgent | MockResult {
  const agent = mockAgents.find((a) => a.id === id)
  if (!agent) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  return agent
}

function toAgentItem(agent: MockAgent): AgentItem {
  return {
    id: agent.id,
    code: agent.code,
    name: agent.name,
    category_code: agent.category_code,
    model: agent.model,
    status: agent.status,
    version: agent.version,
    updated_at: agent.updated_at,
    entry_count: mockAppEntries.filter((e) => e.agent_code === agent.code).length,
    channel_code: agent.channel_code, // D10-30 透传
    skills: mockSkillRefs(agent.skill_ids), // 预绑定技能透传
    webapps: mockWebappRefs(agent.webapp_ids), // 绑定网页小程序透传（012）
  }
}

function pushIter6Audit(user: SeedUser, action: string, target: string, detail: Record<string, unknown>): void {
  mockAuditIdSeq += 1
  mockAuditRows.unshift({
    id: mockAuditIdSeq,
    user_id: user.id,
    action,
    target,
    ip: '127.0.0.1',
    detail_json: JSON.stringify(detail),
    created_at: new Date().toISOString(),
  })
}

// ---------- 智能体 handlers（§7.2，挂 agent:manage） ----------
function handleAgentList(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const keyword = (query.get('keyword') ?? '').toLowerCase()
  const status = query.get('status') ?? ''
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const filtered = mockAgents.filter((a) => {
    if (status !== '' && a.status !== status) return false
    if (keyword !== '' && !a.name.toLowerCase().includes(keyword) && !a.code.toLowerCase().includes(keyword)) {
      return false
    }
    return true
  })
  const items = filtered.slice((page - 1) * size, page * size).map(toAgentItem)
  return { status: 200, body: ok({ items, total: filtered.length, page, size }) }
}

/** GET /agents/options：对话智能体选择器（闸=agent:chat 非管理点，仅 published 出候选；
 * 同 /experts/options 口径，供输入区「选择智能体」浮层 */
function handleAgentOptions(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:chat')
  if (denied) return denied
  const items = mockAgents
    .filter((a) => a.status === 'published')
    .map((a) => ({ id: a.id, code: a.code, name: a.name }))
  return { status: 200, body: ok(items) }
}

/** POST /agents/import：定义包导入（ADK 对照 #129）。校验信封后委托 handleAgentCreate/
 * handleAgentUpdate 原语义装配（版本快照/审计/零变更不升版本全同款）；
 * channel_code 透传现值（导入不触碰通道绑定，同真实后端）。 */
function handleAgentImport(accessToken: string | null | undefined, body: unknown): MockResult {
  const p = (body ?? {}) as {
    kind?: unknown
    manifest_version?: unknown
    agent?: Record<string, unknown>
  }
  if (p.kind !== 'm10.agent' || p.manifest_version !== 1 || typeof p.agent !== 'object' || p.agent === null) {
    return { status: 400, body: fail(40001, '不是合法的 M10 智能体定义包') }
  }
  const a = p.agent
  const guardrailsJson =
    a.guardrails === undefined || a.guardrails === null ? null : JSON.stringify(a.guardrails)
  const skillIds = mockSkillIdsByCodes(a.skill_codes ?? [])
  if (skillIds === null) {
    return { status: 400, body: fail(40001, '定义包引用的技能不存在') }
  }
  const code = typeof a.code === 'string' ? a.code.trim() : ''
  const existing = mockAgents.find((ag) => ag.code === code)
  const converted: Record<string, unknown> = {
    code,
    name: a.name,
    category_code: a.category_code ?? null,
    model: a.model ?? null,
    system_prompt: a.system_prompt,
    welcome_prompt: a.welcome_prompt ?? null,
    guardrails_json: guardrailsJson,
    skill_ids: skillIds,
    change_note: '定义包导入',
  }
  if (existing) converted.channel_code = existing.channel_code // 缺省会被 track 置 null，显式透传现值
  const result = existing
    ? handleAgentUpdate(accessToken, existing.id, converted)
    : handleAgentCreate(accessToken, converted)
  if (result.status !== 200) return result
  const data = (result.body as { data: unknown }).data
  return { status: 200, body: ok({ mode: existing ? 'update' : 'create', agent: data }) }
}

function handleAgentCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const p = (body ?? {}) as Partial<AgentCreateIn>
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const systemPrompt = typeof p.system_prompt === 'string' ? p.system_prompt : ''
  if (!AGENT_CODE_RE.test(code)) {
    return { status: 400, body: fail(40001, 'code 须为 2~64 位小写字母、数字或中划线，且以字母或数字开头') }
  }
  if (mockAgents.some((a) => a.code === code)) {
    return { status: 409, body: fail(40901, '该标识已被占用，请更换') }
  }
  if (name.length < 1 || name.length > 100 || systemPrompt.trim().length === 0) {
    return { status: 400, body: fail(40001, '名称或系统提示词不合法') }
  }
  if (p.guardrails_json !== undefined && p.guardrails_json !== null) {
    try {
      JSON.parse(p.guardrails_json)
    } catch {
      return { status: 400, body: fail(40001, '护栏 JSON 格式不合法') }
    }
  }
  // 预绑定技能：存在性校验（与真实后端 40001 同码），去重保序
  let skillIds: number[] = []
  if (p.skill_ids !== undefined && p.skill_ids !== null) {
    const validated = mockValidateSkillIds(p.skill_ids)
    if (validated === null) {
      return { status: 400, body: fail(40001, '绑定技能不存在') }
    }
    skillIds = validated
  }
  // 预绑定网页小程序（012）：存在性校验同码，去重保序
  let webappIds: number[] = []
  if (p.webapp_ids !== undefined && p.webapp_ids !== null) {
    const validated = mockValidateWebappIds(p.webapp_ids)
    if (validated === null) {
      return { status: 400, body: fail(40001, '网页小程序不存在') }
    }
    webappIds = validated
  }
  mockAgentIdSeq += 1
  const now = new Date().toISOString()
  const agent: MockAgent = {
    id: mockAgentIdSeq,
    code,
    name,
    category_code: p.category_code ?? null,
    model: p.model ?? null,
    system_prompt: injectMarkerSegments(systemPrompt), // R6-02：标记段自动注入（004 同文）
    welcome_prompt: p.welcome_prompt ?? null,
    guardrails_json: p.guardrails_json ?? null,
    status: 'draft',
    version: 1,
    updated_at: now,
    channel_code: null, // D10-30
    skill_ids: skillIds,
    webapp_ids: webappIds,
  }
  mockAgents.push(agent)
  mockAgentVersions.push(snapshotOf(agent, p.change_note ?? null, v.user.username))
  pushIter6Audit(v.user, 'agent.create', `agent:${agent.id}`, { code, skill_ids: skillIds, webapp_ids: webappIds })
  return { status: 200, body: ok(toAgentItem(agent)) }
}

function handleAgentUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAgent(id)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as Partial<AgentUpdateIn> & { code?: string }
  if (p.code !== undefined && p.code !== found.code) {
    return { status: 400, body: fail(40001, 'code 创建后不可修改') }
  }
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const systemPrompt = typeof p.system_prompt === 'string' ? p.system_prompt : ''
  if (name.length < 1 || name.length > 100 || systemPrompt.trim().length === 0) {
    return { status: 400, body: fail(40001, '名称或系统提示词不合法') }
  }
  if (p.guardrails_json !== undefined && p.guardrails_json !== null) {
    try {
      JSON.parse(p.guardrails_json)
    } catch {
      return { status: 400, body: fail(40001, '护栏 JSON 格式不合法') }
    }
  }
  const changes: Record<string, { before: unknown; after: unknown }> = {}
  const track = (key: 'name' | 'category_code' | 'model' | 'system_prompt' | 'welcome_prompt' | 'guardrails_json' | 'channel_code', after: string | null): void => {
    if (found[key] !== after) changes[key] = { before: found[key], after }
    found[key] = after as never
  }
  track('name', name)
  track('category_code', p.category_code ?? null)
  track('model', p.model ?? null)
  track('system_prompt', injectMarkerSegments(systemPrompt))
  track('welcome_prompt', p.welcome_prompt ?? null)
  track('guardrails_json', p.guardrails_json ?? null)
  track('channel_code', p.channel_code ?? null) // D10-30 透传：NULL/缺省=平台默认通道
  // 预绑定技能：缺省=不调整；传列表=全量替换（[] =清空）；不升版本（同 channel_code 口径）
  if (p.skill_ids !== undefined && p.skill_ids !== null) {
    const validated = mockValidateSkillIds(p.skill_ids)
    if (validated === null) {
      return { status: 400, body: fail(40001, '绑定技能不存在') }
    }
    if (validated.join(',') !== found.skill_ids.join(',')) {
      changes.skill_ids = { before: [...found.skill_ids], after: [...validated] }
      found.skill_ids = validated
    }
  }
  // 绑定网页小程序（012）：缺省=不调整；传列表=全量替换（[] =清空）；不升版本
  if (p.webapp_ids !== undefined && p.webapp_ids !== null) {
    const validated = mockValidateWebappIds(p.webapp_ids)
    if (validated === null) {
      return { status: 400, body: fail(40001, '网页小程序不存在') }
    }
    if (validated.join(',') !== found.webapp_ids.join(',')) {
      changes.webapp_ids = { before: [...found.webapp_ids], after: [...validated] }
      found.webapp_ids = validated
    }
  }
  // 共享约定 46：内容字段任何变更 → version+1 写新快照（状态流转不产快照）
  found.version += 1
  found.updated_at = new Date().toISOString()
  mockAgentVersions.push(snapshotOf(found, p.change_note ?? null, v.user.username))
  pushIter6Audit(v.user, 'agent.update', `agent:${found.id}`, { changes })
  return { status: 200, body: ok(toAgentItem(found)) }
}

function handleAgentPublish(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAgent(id)
  if (isMockResult(found)) return found
  found.status = 'published' // 幂等；状态流转不产快照（共享约定 46）
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'agent.publish', `agent:${found.id}`, {})
  return { status: 200, body: ok(null) }
}

function handleAgentOffline(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAgent(id)
  if (isMockResult(found)) return found
  if (found.code === BUILTIN_AGENT_CODE) {
    return { status: 403, body: fail(40303, '内置条目受保护，不可执行此操作') }
  }
  found.status = 'offline'
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'agent.offline', `agent:${found.id}`, {})
  return { status: 200, body: ok(null) }
}

function handleAgentVersions(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAgent(id)
  if (isMockResult(found)) return found
  const items: AgentVersionItem[] = mockAgentVersions
    .filter((x) => x.agent_id === found.id)
    .sort((a, b) => b.version - a.version)
    .map((x) => ({
      version: x.version,
      change_note: x.change_note,
      created_by: x.created_by,
      created_at: x.created_at,
      definition_json: x.definition_json,
    }))
  return { status: 200, body: ok({ items }) }
}

// ---------- 应用条目运行时注册表（app_entry 应用化扩列口径，D6-13） ----------
interface MockAppEntry {
  entry_id: number
  agent_code: string
  category_code: string
  display_name: string | null
  icon_svg: string | null
  welcome_prompt: string | null
  preset_prompts: string[]
  tools_enabled: boolean
  chat_input_enabled: boolean
  visibility: { mode: string; role_codes?: string[] }
  publish_status: 'draft' | 'published' | 'offline'
  published_at: string | null
  sort: number
  updated_at: string
}

const mockAppEntries: MockAppEntry[] = seed.entries.map((e) => ({
  entry_id: e.entry_id,
  agent_code: e.agent_code,
  category_code: e.category_code,
  display_name: e.display_name,
  icon_svg: e.icon_svg,
  welcome_prompt: e.welcome_prompt,
  preset_prompts: [...e.preset_prompts],
  tools_enabled: e.tools_enabled,
  chat_input_enabled: e.chat_input_enabled,
  visibility: { ...e.visibility },
  publish_status: e.publish_status as MockAppEntry['publish_status'],
  published_at: e.published_at,
  sort: e.sort,
  updated_at: e.published_at,
}))
let mockAppEntryIdSeq = 100

/** 分类 id ↔ code 映射（001 种子 7 类；id=sort 稳定映射，发布向导下拉与创建入参） */
function categoryIdOf(code: string): number | null {
  const cat = seed.categories.find((c) => c.code === code)
  return cat ? cat.sort : null
}

function categoryCodeOf(id: number): string | null {
  const cat = seed.categories.find((c) => c.sort === id)
  return cat ? cat.code : null
}

function categoryNameOf(code: string): string {
  return seed.categories.find((c) => c.code === code)?.name ?? code
}

function findMockAppEntry(id: number): MockAppEntry | MockResult {
  const entry = mockAppEntries.find((e) => e.entry_id === id)
  if (!entry) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  return entry
}

function toAppItem(entry: MockAppEntry): AppItem {
  const roleIds = (entry.visibility.role_codes ?? [])
    .map((rc) => mockRoles.find((r) => r.code === rc)?.id)
    .filter((x): x is number => x !== undefined)
  return {
    id: entry.entry_id,
    agent_code: entry.agent_code,
    agent_name: agentNameOf(entry.agent_code),
    category_id: categoryIdOf(entry.category_code) ?? 0,
    category_name: categoryNameOf(entry.category_code),
    display_name: entry.display_name,
    icon_svg: entry.icon_svg,
    welcome_prompt: entry.welcome_prompt,
    preset_prompts: [...entry.preset_prompts],
    tools_enabled: entry.tools_enabled,
    chat_input_enabled: entry.chat_input_enabled,
    visibility: { mode: entry.visibility.mode === 'roles' ? 'roles' : 'all', role_ids: roleIds },
    publish_status: entry.publish_status,
    published_at: entry.published_at,
    sort: entry.sort,
    updated_at: entry.updated_at,
  }
}

/** 应用入参校验链（§7.3）：分类存在 → 预置 ≤4 条且每条 ≤50 字 → role_ids 存在性 */
function validateAppPayload(p: Partial<AppUpsertIn>): MockResult | null {
  const categoryCode = typeof p.category_id === 'number' ? categoryCodeOf(p.category_id) : null
  if (categoryCode === null) return { status: 400, body: fail(40001, '上架分类不存在') }
  const presets = Array.isArray(p.preset_prompts) ? p.preset_prompts : []
  if (presets.length > 4 || presets.some((x) => typeof x !== 'string' || x.length > 50)) {
    return { status: 400, body: fail(40001, '预置提示词最多 4 条，每条 50 字以内') }
  }
  if (p.visibility?.mode === 'roles') {
    const roleIds = Array.isArray(p.visibility.role_ids) ? p.visibility.role_ids : []
    if (roleIds.some((rid) => !mockRoles.some((r) => r.id === rid))) {
      return { status: 400, body: fail(40001, '存在无效的角色') }
    }
  }
  return null
}

// ---------- 应用 handlers（§7.3，挂 agent:manage） ----------
function handleAppCategories(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const items = [...seed.categories]
    .sort((a, b) => a.sort - b.sort)
    .map((c) => ({ id: c.sort, code: c.code, name: c.name }))
  return { status: 200, body: ok({ items }) }
}

function handleAppList(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const agentCode = query.get('agent_code') ?? ''
  const publishStatus = query.get('publish_status') ?? ''
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const filtered = mockAppEntries.filter((e) => {
    if (agentCode !== '' && e.agent_code !== agentCode) return false
    if (publishStatus !== '' && e.publish_status !== publishStatus) return false
    return true
  })
  const items = filtered.slice((page - 1) * size, page * size).map(toAppItem)
  return { status: 200, body: ok({ items, total: filtered.length, page, size }) }
}

function handleAppCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const p = (body ?? {}) as Partial<AppUpsertIn>
  const agent = mockAgents.find((a) => a.code === p.agent_code)
  if (!agent) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  const invalid = validateAppPayload(p)
  if (invalid) return invalid
  const categoryCode = categoryCodeOf(p.category_id as number) as string
  const roleCodes =
    p.visibility?.mode === 'roles'
      ? (p.visibility.role_ids ?? [])
          .map((rid) => mockRoles.find((r) => r.id === rid)?.code)
          .filter((x): x is string => x !== undefined)
      : undefined
  mockAppEntryIdSeq += 1
  const now = new Date().toISOString()
  const maxSort = Math.max(0, ...mockAppEntries.filter((e) => e.category_code === categoryCode).map((e) => e.sort))
  const entry: MockAppEntry = {
    entry_id: mockAppEntryIdSeq,
    agent_code: agent.code,
    category_code: categoryCode,
    display_name: p.display_name ?? null,
    icon_svg: p.icon_svg ?? null,
    welcome_prompt: p.welcome_prompt ?? null,
    preset_prompts: (p.preset_prompts ?? []).map((x) => x.trim()).filter((x) => x !== ''),
    tools_enabled: p.tools_enabled !== false,
    chat_input_enabled: p.chat_input_enabled !== false,
    visibility: p.visibility?.mode === 'roles' ? { mode: 'roles', role_codes: roleCodes } : { mode: 'all' },
    publish_status: 'draft',
    published_at: null,
    sort: typeof p.sort === 'number' ? p.sort : maxSort + 1,
    updated_at: now,
  }
  mockAppEntries.push(entry)
  pushIter6Audit(v.user, 'app.create', `app_entry:${entry.entry_id}`, { agent_code: agent.code })
  return { status: 200, body: ok(toAppItem(entry)) }
}

function handleAppUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAppEntry(id)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as Partial<AppUpsertIn>
  const invalid = validateAppPayload(p)
  if (invalid) return invalid
  const categoryCode = categoryCodeOf(p.category_id as number) as string
  const roleCodes =
    p.visibility?.mode === 'roles'
      ? (p.visibility.role_ids ?? [])
          .map((rid) => mockRoles.find((r) => r.id === rid)?.code)
          .filter((x): x is string => x !== undefined)
      : undefined
  found.category_code = categoryCode
  found.display_name = p.display_name ?? null
  found.icon_svg = p.icon_svg ?? null
  found.welcome_prompt = p.welcome_prompt ?? null
  found.preset_prompts = (p.preset_prompts ?? []).map((x) => x.trim()).filter((x) => x !== '')
  found.tools_enabled = p.tools_enabled !== false
  found.chat_input_enabled = p.chat_input_enabled !== false
  found.visibility = p.visibility?.mode === 'roles' ? { mode: 'roles', role_codes: roleCodes } : { mode: 'all' }
  if (typeof p.sort === 'number') found.sort = p.sort
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'app.update', `app_entry:${found.entry_id}`, {})
  return { status: 200, body: ok(toAppItem(found)) }
}

function handleAppPublish(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAppEntry(id)
  if (isMockResult(found)) return found
  const agent = mockAgents.find((a) => a.code === found.agent_code)
  if (!agent || agent.status !== 'published') {
    return { status: 400, body: fail(40001, '智能体未发布，请先发布智能体') }
  }
  found.publish_status = 'published'
  found.published_at = new Date().toISOString()
  found.updated_at = found.published_at
  pushIter6Audit(v.user, 'app.publish', `app_entry:${found.entry_id}`, {})
  return { status: 200, body: ok(null) }
}

function handleAppOffline(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'agent:manage')
  if (denied) return denied
  const found = findMockAppEntry(id)
  if (isMockResult(found)) return found
  found.publish_status = 'offline' // 目录卡片即时消失（handleCatalog published 过滤），R2-11 口径顺延
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'app.offline', `app_entry:${found.entry_id}`, {})
  return { status: 200, body: ok(null) }
}

// ---------- 调度任务运行时（§7.4，挂 task:manage，数据范围=本人） ----------
interface MockTask {
  id: number
  name: string
  agent_code: string
  app_entry_id: number | null
  input_text: string
  schedule_type: ScheduleType
  schedule_json: TaskSchedule
  enabled: boolean
  owner_user_id: number
  disabled_reason: string | null
  last_run_at: string | null
  next_run_at: string | null
  created_at: string
  updated_at: string
}

interface MockTaskRun {
  id: number
  job_task_id: number
  session_id: number | null
  status: 'running' | 'success' | 'error' | 'timeout' | 'missed'
  error_summary: string | null
  tokens_in: number | null
  tokens_out: number | null
  latency_ms: number | null
  artifact_count: number | null
  trigger: 'schedule' | 'manual'
  started_at: string
  finished_at: string | null
  /** mock 专用：running 行到达该时刻后由 finalizeDueRuns 落终态（行内轮询演示） */
  finalize_at: number | null
}

const TASK_MAX_ENABLED = 20

const mockTasks: MockTask[] = [
  {
    id: 1,
    name: '每日收料日报',
    agent_code: 'receive-tracking',
    app_entry_id: 2,
    input_text: '生成 {{today}} 的收料日报，按供应商汇总到货情况',
    schedule_type: 'daily',
    schedule_json: { time: '08:00' },
    enabled: true,
    owner_user_id: 1,
    disabled_reason: null,
    last_run_at: isoMinutesAgo(60 * 5),
    next_run_at: null, // 模块初始化后由 computeNextRun 回写（调度器回写口径镜像）
    created_at: '2026-09-01T00:00:00.000Z',
    updated_at: '2026-09-01T00:00:00.000Z',
  },
  {
    id: 2,
    name: '整点库存巡检',
    agent_code: 'general-agent',
    app_entry_id: 1,
    input_text: '检查当前库存异常项并给出处理建议',
    schedule_type: 'interval_hours',
    schedule_json: { hours: 4 },
    enabled: false,
    owner_user_id: 1,
    disabled_reason: null,
    last_run_at: null,
    next_run_at: null,
    created_at: '2026-09-01T01:00:00.000Z',
    updated_at: '2026-09-01T01:00:00.000Z',
  },
]
let mockTaskIdSeq = 10

let mockTaskRunIdSeq = 100
function nextTaskRunId(): number {
  mockTaskRunIdSeq += 1
  return mockTaskRunIdSeq
}

const mockTaskRuns: MockTaskRun[] = [
  {
    id: 96,
    job_task_id: 1,
    session_id: 105,
    status: 'success',
    error_summary: null,
    tokens_in: 1480,
    tokens_out: 326,
    latency_ms: 8420,
    artifact_count: 1,
    trigger: 'schedule',
    started_at: isoMinutesAgo(60 * 5),
    finished_at: isoMinutesAgo(60 * 5 - 1),
    finalize_at: null,
  },
  {
    id: 95,
    job_task_id: 1,
    session_id: 106,
    status: 'error',
    error_summary:
      '查询连接失败：无法连接 ERP 库（10.10.8.21,1433），请检查连接配置后重试。该错误为演示长文案，超过八十字时会折叠展示并支持展开查看完整内容。',
    tokens_in: 620,
    tokens_out: 88,
    latency_ms: 5012,
    artifact_count: 0,
    trigger: 'schedule',
    started_at: isoMinutesAgo(60 * 20),
    finished_at: isoMinutesAgo(60 * 20 - 1),
    finalize_at: null,
  },
  {
    id: 94,
    job_task_id: 1,
    session_id: 107,
    status: 'timeout',
    error_summary: '执行超过 300 秒上限，已自动中止',
    tokens_in: 980,
    tokens_out: 152,
    latency_ms: 300000,
    artifact_count: 0,
    trigger: 'manual',
    started_at: isoMinutesAgo(60 * 50),
    finished_at: isoMinutesAgo(60 * 45),
    finalize_at: null,
  },
  {
    id: 93,
    job_task_id: 1,
    session_id: null,
    status: 'missed',
    error_summary: null,
    tokens_in: null,
    tokens_out: null,
    latency_ms: null,
    artifact_count: null,
    trigger: 'schedule',
    started_at: isoMinutesAgo(60 * 75),
    finished_at: null,
    finalize_at: null,
  },
]

// 任务下次执行时间初始化（调度器回写口径镜像：enabled=1 才有 next_run_at）
for (const task of mockTasks) {
  if (task.enabled) {
    const next = computeNextRun(task.schedule_type, task.schedule_json)
    task.next_run_at = next ? next.toISOString() : null
  }
}

/** 任务系统会话造数（source='task'；user→tool 行→assistant+artifact 完整回放，PRD 5.5） */
function createTaskSession(ownerId: number, task: MockTask, startedAt: string, truncated: boolean): number {
  const artifact = createMockArtifact(
    ownerId,
    iter4.receive_view.display_name,
    receiveColumns(),
    receiveRows(11),
    false,
  )
  mockSessionIdSeq += 1
  const sessionId = mockSessionIdSeq
  artifact.session_id = sessionId
  const d = iter4.display
  const mk = (seq: number, base: Omit<MockChatMessage, 'id' | 'seq'>): MockChatMessage => {
    mockMsgIdSeq += 1
    return { id: mockMsgIdSeq, seq, ...base }
  }
  mockSessions.push({
    id: sessionId,
    user_id: ownerId,
    agent_code: task.agent_code,
    title: `${task.name} · ${startedAt.slice(5, 16).replace('T', ' ')}`,
    is_pinned: false,
    status: 'active',
    source: 'task',
    created_at: startedAt,
    updated_at: startedAt,
    messages: [
      mk(1, {
        role: 'user',
        msg_type: 'text',
        text: task.input_text,
        truncated: false,
        model: null,
        tokens_in: null,
        tokens_out: null,
        latency_ms: null,
        created_at: startedAt,
      }),
      mk(2, {
        role: 'tool',
        msg_type: 'tool_call',
        text: '',
        tool: {
          tool: 'query_view',
          display: `${d.query_prefix}${iter4.receive_view.display_name}${d.suffix}`,
          args: { view_id: iter4.receive_view.id, limit: 20 },
          status: 'ok',
          row_count: 11,
          latency_ms: 183,
          truncated: false,
          error: null,
          artifact_id: artifact.id,
        },
        truncated: false,
        model: null,
        tokens_in: null,
        tokens_out: null,
        latency_ms: null,
        created_at: startedAt,
      }),
      mk(3, {
        role: 'assistant',
        msg_type: 'text',
        text: toolTexts.single,
        artifact_ids: [artifact.id],
        truncated,
        model: 'deepseek-v4-flash',
        tokens_in: 1480,
        tokens_out: 326,
        latency_ms: 8420,
        created_at: startedAt,
      }),
    ],
  })
  return sessionId
}

// 历史运行行对应的系统会话（105 成功含产物 / 106 失败 / 107 超时截断；锚定 id 区间后顺序生成）
mockSessionIdSeq = 104
createTaskSession(1, mockTasks[0], isoMinutesAgo(60 * 5), false)
createTaskSession(1, mockTasks[0], isoMinutesAgo(60 * 20), false)
createTaskSession(1, mockTasks[0], isoMinutesAgo(60 * 50), true)
mockSessionIdSeq = 200 // 回到既有自增区间，避免与运行造数冲突

function findOwnTask(user: SeedUser, id: number): MockTask | MockResult {
  const task = mockTasks.find((x) => x.id === id && x.owner_user_id === user.id)
  if (!task) return { status: 404, body: fail(40401, '资源不存在或已被删除') } // 他人任务不暴露存在性（§7.4）
  return task
}

/** running 行到点落终态（轮询驱动的 mock 执行器；场景开关 m10_mock_task_run / m10_mock_agent_offline） */
function finalizeDueRuns(): void {
  const now = Date.now()
  for (const run of mockTaskRuns) {
    if (run.status !== 'running' || run.finalize_at === null || run.finalize_at > now) continue
    const task = mockTasks.find((x) => x.id === run.job_task_id)
    if (!task) continue
    const startedAt = run.started_at
    if (window.localStorage.getItem('m10_mock_agent_offline') === '1') {
      // 40304 场景（R2-11 顺延）：智能体已下线 → error，不产生会话
      run.status = 'error'
      run.error_summary = '智能体已下线'
      run.tokens_in = null
      run.tokens_out = null
      run.latency_ms = now - run.finalize_at + 2500
      run.artifact_count = 0
    } else {
      const scenario = window.localStorage.getItem('m10_mock_task_run') ?? 'ok'
      if (scenario === 'error') {
        run.status = 'error'
        run.error_summary = 'LLM 服务暂不可用（重试回退链耗尽）'
        run.tokens_in = 540
        run.tokens_out = 72
        run.latency_ms = 6200
        run.artifact_count = 0
      } else if (scenario === 'timeout') {
        run.status = 'timeout'
        run.error_summary = '执行超过 300 秒上限，已自动中止'
        run.tokens_in = 980
        run.tokens_out = 152
        run.latency_ms = 300000
        run.artifact_count = 0
        run.session_id = createTaskSession(task.owner_user_id, task, startedAt, true)
      } else {
        run.status = 'success'
        run.error_summary = null
        run.tokens_in = 1480
        run.tokens_out = 326
        run.latency_ms = 8000 + Math.floor(Math.random() * 1200)
        run.artifact_count = 1
        run.session_id = createTaskSession(task.owner_user_id, task, startedAt, false)
      }
    }
    run.finished_at = new Date().toISOString()
    run.finalize_at = null
    task.last_run_at = run.started_at
  }
}

function toTaskItem(task: MockTask): TaskItem {
  finalizeDueRuns()
  const entry = task.app_entry_id !== null ? mockAppEntries.find((e) => e.entry_id === task.app_entry_id) : undefined
  const runs = mockTaskRuns
    .filter((r) => r.job_task_id === task.id)
    .sort((a, b) => b.started_at.localeCompare(a.started_at) || b.id - a.id)
  const last = runs[0]
  return {
    id: task.id,
    name: task.name,
    kind: 'chat',
    agent_code: task.agent_code,
    app_entry_id: task.app_entry_id,
    app_display_name: entry ? (entry.display_name ?? agentNameOf(entry.agent_code)) : null,
    input_text: task.input_text,
    webapp_id: null,
    view_id: null,
    datasource_id: null,
    collect_file: null,
    schedule_type: task.schedule_type,
    schedule_json: { ...task.schedule_json },
    enabled: task.enabled,
    disabled_reason: task.disabled_reason,
    next_run_at: task.next_run_at,
    last_run_at: task.last_run_at,
    last_run: last
      ? { status: last.status, started_at: last.started_at, finished_at: last.finished_at }
      : null,
    created_at: task.created_at,
    updated_at: task.updated_at,
  }
}

function toTaskRunItem(run: MockTaskRun): TaskRunItem {
  return {
    id: run.id,
    trigger: run.trigger,
    status: run.status,
    started_at: run.started_at,
    finished_at: run.finished_at,
    latency_ms: run.latency_ms,
    tokens_in: run.tokens_in,
    tokens_out: run.tokens_out,
    artifact_count: run.artifact_count,
    error_summary: run.error_summary,
    session_id: run.session_id,
  }
}

/** 调度参数校验（§7.4：hours 1..168 整数 / time HH:mm / weekday 1..7） */
function validateSchedule(type: string, schedule: TaskSchedule | undefined): MockResult | null {
  const s = schedule ?? {}
  if (type === 'interval_hours') {
    if (!Number.isInteger(s.hours) || (s.hours as number) < 1 || (s.hours as number) > 168) {
      return { status: 400, body: fail(40001, '小时数须为 1~168 的整数') }
    }
    return null
  }
  if (type === 'daily') {
    if (typeof s.time !== 'string' || !/^([01]\d|2[0-3]):([0-5]\d)$/.test(s.time)) {
      return { status: 400, body: fail(40001, '执行时间不合法') }
    }
    return null
  }
  if (type === 'weekly') {
    if (
      typeof s.time !== 'string' ||
      !/^([01]\d|2[0-3]):([0-5]\d)$/.test(s.time) ||
      !Number.isInteger(s.weekday) ||
      (s.weekday as number) < 1 ||
      (s.weekday as number) > 7
    ) {
      return { status: 400, body: fail(40001, '执行时间或星期不合法') }
    }
    return null
  }
  return { status: 400, body: fail(40001, '调度方式不合法') }
}

// ---------- 任务 handlers（§7.4） ----------
function handleTaskList(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  finalizeDueRuns()
  const mine = mockTasks.filter((x) => x.owner_user_id === v.user.id)
  const data: TaskListOut = {
    enabled_count: mine.filter((x) => x.enabled).length,
    max_enabled: TASK_MAX_ENABLED,
    items: mine.map(toTaskItem),
  }
  return { status: 200, body: ok(data) }
}

function handleTaskCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const p = (body ?? {}) as {
    name?: string
    app_entry_id?: number
    input_text?: string
    schedule_type?: string
    schedule_json?: TaskSchedule
    enabled?: boolean
  }
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const inputText = typeof p.input_text === 'string' ? p.input_text.trim() : ''
  if (name.length < 1 || name.length > 100 || inputText.length < 1 || inputText.length > 4000) {
    return { status: 400, body: fail(40001, '任务名称或执行提示词不合法') }
  }
  const entry = mockAppEntries.find((e) => e.entry_id === p.app_entry_id)
  if (!entry || entry.publish_status !== 'published') {
    return { status: 400, body: fail(40001, '应用已下线，不可创建任务') }
  }
  const agent = mockAgents.find((a) => a.code === entry.agent_code)
  if (!agent || agent.status !== 'published') {
    return { status: 400, body: fail(40001, '应用已下线，不可创建任务') }
  }
  const invalid = validateSchedule(String(p.schedule_type ?? ''), p.schedule_json)
  if (invalid) return invalid
  const enabled = p.enabled !== false
  if (enabled && mockTasks.filter((x) => x.owner_user_id === v.user.id && x.enabled).length >= TASK_MAX_ENABLED) {
    return { status: 400, body: fail(40001, '启用中的任务已达上限 20 个，请先停用部分任务') }
  }
  mockTaskIdSeq += 1
  const now = new Date().toISOString()
  const next = enabled ? computeNextRun(p.schedule_type as ScheduleType, p.schedule_json ?? {}) : null
  const task: MockTask = {
    id: mockTaskIdSeq,
    name,
    agent_code: entry.agent_code,
    app_entry_id: entry.entry_id,
    input_text: inputText,
    schedule_type: p.schedule_type as ScheduleType,
    schedule_json: { ...(p.schedule_json ?? {}) },
    enabled,
    owner_user_id: v.user.id,
    disabled_reason: null,
    last_run_at: null,
    next_run_at: next ? next.toISOString() : null,
    created_at: now,
    updated_at: now,
  }
  mockTasks.push(task)
  pushIter6Audit(v.user, 'task.create', `job_task:${task.id}`, { name })
  return { status: 200, body: ok(toTaskItem(task)) }
}

function handleTaskDetail(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  return { status: 200, body: ok(toTaskItem(found)) }
}

function handleTaskUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  const p = (body ?? {}) as {
    name?: string
    app_entry_id?: number
    input_text?: string
    schedule_type?: string
    schedule_json?: TaskSchedule
    enabled?: boolean
  }
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const inputText = typeof p.input_text === 'string' ? p.input_text.trim() : ''
  if (name.length < 1 || name.length > 100 || inputText.length < 1 || inputText.length > 4000) {
    return { status: 400, body: fail(40001, '任务名称或执行提示词不合法') }
  }
  const entry = mockAppEntries.find((e) => e.entry_id === p.app_entry_id)
  if (!entry || entry.publish_status !== 'published') {
    return { status: 400, body: fail(40001, '应用已下线，不可创建任务') }
  }
  const invalid = validateSchedule(String(p.schedule_type ?? ''), p.schedule_json)
  if (invalid) return invalid
  const enabled = p.enabled === true
  if (
    enabled &&
    !found.enabled &&
    mockTasks.filter((x) => x.owner_user_id === v.user.id && x.enabled).length >= TASK_MAX_ENABLED
  ) {
    return { status: 400, body: fail(40001, '启用中的任务已达上限 20 个，请先停用部分任务') }
  }
  found.name = name
  found.app_entry_id = entry.entry_id
  found.agent_code = entry.agent_code
  found.input_text = inputText
  found.schedule_type = p.schedule_type as ScheduleType
  found.schedule_json = { ...(p.schedule_json ?? {}) }
  if (enabled !== found.enabled) {
    found.enabled = enabled
    found.disabled_reason = null
  }
  const next = found.enabled ? computeNextRun(found.schedule_type, found.schedule_json) : null
  found.next_run_at = next ? next.toISOString() : null
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'task.update', `job_task:${found.id}`, {})
  return { status: 200, body: ok(toTaskItem(found)) }
}

function handleTaskToggle(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  const enabled = (body as { enabled?: unknown } | null)?.enabled === true
  if (
    enabled &&
    !found.enabled &&
    mockTasks.filter((x) => x.owner_user_id === v.user.id && x.enabled).length >= TASK_MAX_ENABLED
  ) {
    return { status: 400, body: fail(40001, '启用中的任务已达上限 20 个，请先停用部分任务') }
  }
  found.enabled = enabled
  found.disabled_reason = null // 手动启停均清原因（owner_disabled 仅系统联动写入，D6-8）
  const next = enabled ? computeNextRun(found.schedule_type, found.schedule_json) : null
  found.next_run_at = next ? next.toISOString() : null
  found.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'task.toggle', `job_task:${found.id}`, { enabled })
  return { status: 200, body: ok(null) }
}

function handleTaskDelete(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  mockTasks.splice(mockTasks.indexOf(found), 1) // task_run 保留（D6-16 历史资产解耦）
  pushIter6Audit(v.user, 'task.delete', `job_task:${id}`, {})
  return { status: 200, body: ok(null) }
}

function handleTaskRun(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  finalizeDueRuns()
  // D6-7 防重双闸（mock 镜像：DB running 行检查）
  if (mockTaskRuns.some((r) => r.job_task_id === found.id && r.status === 'running')) {
    return { status: 409, body: fail(40903, '任务正在执行中，请稍候') }
  }
  const now = new Date().toISOString()
  const run: MockTaskRun = {
    id: nextTaskRunId(),
    job_task_id: found.id,
    session_id: null,
    status: 'running',
    error_summary: null,
    tokens_in: null,
    tokens_out: null,
    latency_ms: null,
    artifact_count: null,
    trigger: 'manual',
    started_at: now,
    finished_at: null,
    finalize_at: Date.now() + 2500, // 行内轮询 2.5s 后落终态（fire-and-forget 演示）
  }
  mockTaskRuns.unshift(run)
  found.last_run_at = now
  pushIter6Audit(v.user, 'task.run', `job_task:${found.id}`, { run_id: run.id })
  return { status: 200, body: ok({ run_id: run.id, status: 'running' }) }
}

function handleTaskRuns(accessToken: string | null | undefined, id: number, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  const found = findOwnTask(v.user, id)
  if (isMockResult(found)) return found
  finalizeDueRuns()
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const sorted = mockTaskRuns
    .filter((r) => r.job_task_id === found.id)
    .sort((a, b) => b.started_at.localeCompare(a.started_at) || b.id - a.id) // started_at DESC + id DESC 稳定分页
  const items = sorted.slice((page - 1) * size, page * size).map(toTaskRunItem)
  return { status: 200, body: ok({ items, total: sorted.length, page, size }) }
}

/** 运行记录中心（GET /tasks/runs）：本人全部任务 run 跨任务分页（附任务名，后端 join owner 同口径） */
function handleTaskAllRuns(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'task:manage')
  if (denied) return denied
  finalizeDueRuns()
  const status = query.get('status')
  const trigger = query.get('trigger')
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const ownTaskIds = new Set(mockTasks.filter((x) => x.owner_user_id === v.user.id).map((x) => x.id))
  const sorted = mockTaskRuns
    .filter((r) => ownTaskIds.has(r.job_task_id))
    .filter((r) => (status ? r.status === status : true))
    .filter((r) => (trigger ? r.trigger === trigger : true))
    .sort((a, b) => b.started_at.localeCompare(a.started_at) || b.id - a.id) // started_at DESC + id DESC 稳定分页
  const items = sorted.slice((page - 1) * size, page * size).map((r) => {
    const task = mockTasks.find((x) => x.id === r.job_task_id)
    return { ...toTaskRunItem(r), task_id: r.job_task_id, task_name: task?.name ?? '' }
  })
  return { status: 200, body: ok({ items, total: sorted.length, page, size }) }
}

// ============================== 迭代 7：RAG 知识库 mock（契约 §7.2~§7.6 全场景） ==============================
// 场景开关（localStorage，顺延 m10_mock_system 先例）：
//   m10_mock_kb_model  = ready(默认) | not_downloaded | load_failed —— 嵌入模型三态：
//                        列表页琥珀横幅 / 上传转 blocked_model / 测试台 degraded / 监控区块三态徽标
//   m10_mock_kb_upload = ok(默认) | failed —— 上传文档解析失败注入（failed + error_summary 演示）
// 状态流转：上传/重解析置 pending →（>2s）parsing →（>6s）done（生成 chunk）；
//   模型未就绪 → blocked_model（不计 failed，模型恢复后重解析重跑）；failed 注入 → failed + error_summary。
// 业务数据文案（演示库名/文档名/chunk 内容/错误摘要）为 mock 数据非 UI 文案（A2 口径顺延）。

type MockKbDocStatus = 'pending' | 'parsing' | 'done' | 'failed' | 'blocked_model'

interface MockKbBase {
  id: number
  name: string
  description: string | null
  embedding_model: string
  status: 'active' | 'disabled'
  created_at: string
  updated_at: string
}

interface MockKbDoc {
  id: number
  base_id: number
  file_name: string
  file_ext: string
  file_size_bytes: number
  parse_status: MockKbDocStatus
  error_summary: string | null
  sha256: string
  created_at: string
  updated_at: string
  /** 状态流转锚点（进入 pending 的毫秒时间戳；advanceKbDocs 按经过时长推进） */
  status_anchor: number
}

interface MockKbChunkRow {
  id: number
  doc_id: number
  base_id: number
  seq: number
  content: string
  token_count: number
  meta: { page?: number; para_start?: number; sheet?: string; row_start?: number } | null
}

interface MockKbBindingRow {
  base_id: number
  agent_code: string
  created_at: string
}

/** 演示库文档 12 块（§6 种子镜像：演示库「平台使用说明」+ 演示 docx；meta 为 docx 段落定位）。
 *  注意：本文件属 *.ts 硬编码扫描范围，演示正文须避开目录/菜单业务词（扫描模式见 smoke_test.py）。 */
const KB_DEMO_CHUNKS: Array<{ content: string; para_start: number }> = [
  { para_start: 1, content: '平台使用说明 · 第一章 概述。本平台是企业级 AI 智能体平台，提供智能对话、数据查询、知识库问答、计划调度等能力。管理员在开发者面板完成智能体、数据连接与知识库配置后，业务用户即可在应用面板直接使用。' },
  { para_start: 3, content: '第二章 登录与账号。首次登录请使用管理员发放的初始密码，登录后系统会引导修改密码。密码至少 8 位，建议包含大小写字母与数字。连续输错密码达到上限后账号将临时锁定，请稍后再试或联系管理员解锁。' },
  { para_start: 5, content: '第三章 智能对话。在对话页选择智能体后即可提问。对话支持多轮上下文，平台会自动携带最近的聊天记录。发起全新对话不会保留上一轮话题，适合开启全新问题。' },
  { para_start: 7, content: '第三章补充：对话中的数据类问题，智能体会自动调用数据查询工具，查询结果以表格卡片完整呈现。若当前账号未开通数据查询权限，智能体会明确提示联系管理员开通。' },
  { para_start: 9, content: '第四章 历史会话。左侧会话栏可查看全部历史会话，支持按标题搜索、置顶常用会话、重命名与删除。删除会话后不可恢复，请谨慎操作。' },
  { para_start: 11, content: '第五章 知识库。管理员可上传企业文件（pdf/docx/xlsx/md，单个不超过 20MB）构建知识库，绑定智能体后，对话时自动引用库中内容回答。文档上传后由后台管道自动解析分块，解析完成后即可被检索。' },
  { para_start: 13, content: '第五章补充：知识库文档解析失败时可查看失败原因并重新解析；嵌入模型未就绪期间文档会排队等待，向量检索自动降级为关键词检索，平台其余功能不受影响。' },
  { para_start: 15, content: '第六章 数据连接与 SQL 模板。连接登记页维护业务库连接信息，注册视图后智能体即可查询。SQL 模板用于固化常用查询，测试通过后方可被智能体调用。' },
  { para_start: 17, content: '第七章 计划调度。调度页可创建按计划执行的智能体任务，支持间隔、每日、每周三种方式。任务执行记录保留运行状态、耗时与 token 用量，失败任务会在菜单角标提示。' },
  { para_start: 19, content: '第八章 权限与角色。平台按角色装配权限点，业务用户默认仅可使用应用面板。知识库管理、连接管理、智能体管理等权限由管理员在角色管理页勾选分配，即时生效。' },
  { para_start: 21, content: '第九章 审计与监控。审计页记录全部敏感操作，支持按操作者、动作、时间与关键字筛选并导出。监控页展示服务健康状态、核心表行数与知识库嵌入模型状态。' },
  { para_start: 23, content: '第十章 常见问题。问：忘记密码怎么办？答：联系管理员在账号管理页重置密码，重置后首次登录须修改密码。问：智能体回答引用的资料来自哪里？答：来自管理员绑定的企业知识库，可在知识库详情页查看文档与分块。' },
]

const mockKbBases: MockKbBase[] = [
  {
    id: 1,
    name: '平台使用说明',
    description: '平台功能与操作说明演示知识库',
    embedding_model: 'bge-m3',
    status: 'active',
    created_at: '2026-08-31T02:00:00.000Z',
    updated_at: '2026-08-31T02:00:00.000Z',
  },
]
let mockKbBaseIdSeq = 1

const mockKbDocs: MockKbDoc[] = [
  {
    id: 1,
    base_id: 1,
    file_name: '平台使用说明.docx',
    file_ext: 'docx',
    file_size_bytes: 48260,
    parse_status: 'done',
    error_summary: null,
    sha256: 'a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90',
    created_at: '2026-08-31T02:00:00.000Z',
    updated_at: '2026-08-31T02:00:00.000Z',
    status_anchor: 0,
  },
]
let mockKbDocIdSeq = 1

const mockKbChunks: MockKbChunkRow[] = KB_DEMO_CHUNKS.map((c, idx) => ({
  id: idx + 1,
  doc_id: 1,
  base_id: 1,
  seq: idx,
  content: c.content,
  token_count: Math.ceil(c.content.length / 2), // est_tokens 口径（ceil(chars/2)，D7-11）
  meta: { para_start: c.para_start },
}))
let mockKbChunkIdSeq = mockKbChunks.length

const mockKbBindings: MockKbBindingRow[] = [
  { base_id: 1, agent_code: 'general-agent', created_at: '2026-08-31T02:00:00.000Z' },
]

/** 嵌入模型场景（ready 默认；not_downloaded/load_failed 触发降级矩阵全链演示） */
function kbModelScenario(): 'ready' | 'not_downloaded' | 'load_failed' {
  const raw = window.localStorage.getItem('m10_mock_kb_model')
  return raw === 'not_downloaded' || raw === 'load_failed' ? raw : 'ready'
}

function kbUploadScenario(): 'ok' | 'failed' {
  return window.localStorage.getItem('m10_mock_kb_upload') === 'failed' ? 'failed' : 'ok'
}

function fakeSha256(seedText: string): string {
  let h = 0x811c9dc5
  let out = ''
  for (let i = 0; i < 64; i += 1) {
    h ^= seedText.charCodeAt(i % seedText.length) + i
    h = Math.imul(h, 0x01000193)
    out += (h >>> 28).toString(16)
  }
  return out
}

/** 文档上传后确定性 chunk 生成（按扩展名给来源定位；内容围绕文件名与平台主题，供测试台命中） */
function generateKbChunks(doc: MockKbDoc): void {
  const baseName = doc.file_name.replace(/\.[^.]+$/, '')
  const topics = [
    `${baseName} · 第一部分 概述。本文件由知识库管道自动解析分块，用于演示检索测试台与对话引用。平台支持 pdf、docx、xlsx 三类文件，单个文件不超过 20MB。`,
    `${baseName} · 第二部分 使用说明。文档上传后进入待处理队列，后台管道依次完成解析、分块与嵌入，状态从待处理转为解析中，最终完成。解析完成后即可在检索测试台命中。`,
    `${baseName} · 第三部分 权限说明。知识库管理需要 kb:manage 权限点，由管理员在角色管理页分配。无权限账号访问知识库接口将收到无权限提示。`,
    `${baseName} · 第四部分 检索说明。检索测试台对所选知识库执行向量加关键词混合检索，返回每条命中的向量分、关键词分与融合分，得分均在 0 到 1 之间。`,
    `${baseName} · 第五部分 绑定说明。知识库可绑定一个或多个智能体，绑定后新会话提问自动引用库中内容；解绑后新会话不再引用，重新绑定即可恢复。`,
    `${baseName} · 第六部分 异常处理。文档解析失败会标记失败状态并展示失败原因，可点击重新解析重试；嵌入模型未就绪时文档进入等待模型状态，模型就绪后重跑即可。`,
  ]
  const rows = topics.map((content, idx) => {
    mockKbChunkIdSeq += 1
    const meta =
      doc.file_ext === 'pdf'
        ? { page: idx + 1 }
        : doc.file_ext === 'xlsx'
          ? { sheet: 'Sheet1', row_start: idx * 12 + 1 }
          : { para_start: idx * 2 + 1 }
    return {
      id: mockKbChunkIdSeq,
      doc_id: doc.id,
      base_id: doc.base_id,
      seq: idx,
      content,
      token_count: Math.ceil(content.length / 2),
      meta,
    }
  })
  mockKbChunks.push(...rows)
}

/** 状态流转推进（每个 kb 读路径调用；pending>2s→parsing>6s→done/failed/blocked_model） */
function advanceKbDocs(): void {
  const now = Date.now()
  const modelReady = kbModelScenario() === 'ready'
  for (const doc of mockKbDocs) {
    if (doc.parse_status !== 'pending' && doc.parse_status !== 'parsing') continue
    const elapsed = now - doc.status_anchor
    if (!modelReady) {
      // 模型未就绪：管道前置判定置 blocked_model（不计 failed，A3① 降级语义）
      if (elapsed > 2000) {
        doc.parse_status = 'blocked_model'
        doc.updated_at = new Date().toISOString()
      }
      continue
    }
    if (doc.parse_status === 'pending' && elapsed > 2000) {
      doc.parse_status = 'parsing'
      doc.updated_at = new Date().toISOString()
      continue
    }
    if (doc.parse_status === 'parsing' && elapsed > 6000) {
      if (kbUploadScenario() === 'failed') {
        doc.parse_status = 'failed'
        doc.error_summary = '解析失败：文件无文本层或内容损坏，请检查源文件后重新上传（失败注入演示）。'
      } else {
        // 重跑幂等：旧 chunk 全删重建（D7-13② 口径镜像）
        for (let i = mockKbChunks.length - 1; i >= 0; i -= 1) {
          if (mockKbChunks[i].doc_id === doc.id) mockKbChunks.splice(i, 1)
        }
        generateKbChunks(doc)
        doc.parse_status = 'done'
        doc.error_summary = null
      }
      doc.updated_at = new Date().toISOString()
    }
  }
}

function kbDocChunkCount(docId: number): number {
  return mockKbChunks.filter((c) => c.doc_id === docId).length
}

function kbBaseCounts(baseId: number): { doc_count: number; chunk_count: number } {
  return {
    doc_count: mockKbDocs.filter((d) => d.base_id === baseId).length,
    chunk_count: mockKbChunks.filter((c) => c.base_id === baseId).length,
  }
}

function toKbBase(base: MockKbBase): Record<string, unknown> {
  return {
    id: base.id,
    name: base.name,
    description: base.description,
    embedding_model: base.embedding_model,
    status: base.status,
    ...kbBaseCounts(base.id),
    created_by: (base as MockKbBase & { created_by?: number | null }).created_by ?? null,
    created_at: base.created_at,
    updated_at: base.updated_at,
  }
}

function toKbDoc(doc: MockKbDoc): Record<string, unknown> {
  return {
    id: doc.id,
    file_name: doc.file_name,
    file_ext: doc.file_ext,
    file_size_bytes: doc.file_size_bytes,
    parse_status: doc.parse_status,
    error_summary: doc.error_summary,
    chunk_count: kbDocChunkCount(doc.id),
    sha256: doc.sha256,
    created_at: doc.created_at,
    updated_at: doc.updated_at,
  }
}

function findKbBase(id: number): MockKbBase | MockResult {
  const base = mockKbBases.find((b) => b.id === id)
  if (!base) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  return base
}

function findKbDoc(id: number): MockKbDoc | MockResult {
  const doc = mockKbDocs.find((d) => d.id === id)
  if (!doc) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  return doc
}

// ---------- 库管理 handlers（§7.2，挂 kb:manage） ----------

function handleKbBaseList(accessToken: string | null | undefined, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  advanceKbDocs()
  const keyword = (query.get('keyword') ?? '').trim().toLowerCase()
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const filtered = keyword
    ? mockKbBases.filter((b) => b.name.toLowerCase().includes(keyword))
    : [...mockKbBases]
  filtered.sort((a, b) => a.id - b.id)
  const items = filtered.slice((page - 1) * size, page * size).map(toKbBase)
  return { status: 200, body: ok({ items, total: filtered.length, page, size }) }
}

function handleKbBaseCreate(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const { name, description } = (body ?? {}) as { name?: string; description?: string }
  const trimmed = (name ?? '').trim()
  if (trimmed.length < 1 || trimmed.length > 100) {
    return { status: 400, body: fail(40001, '名称须为 1~100 字') }
  }
  if (description !== undefined && description.length > 500) {
    return { status: 400, body: fail(40001, '描述不能超过 500 字') }
  }
  if (mockKbBases.some((b) => b.name === trimmed)) {
    return { status: 409, body: fail(40901, '该名称已被占用，请更换') }
  }
  mockKbBaseIdSeq += 1
  const now = new Date().toISOString()
  const base: MockKbBase = {
    id: mockKbBaseIdSeq,
    name: trimmed,
    description: description ?? null,
    embedding_model: 'bge-m3',
    status: 'active',
    created_at: now,
    updated_at: now,
  }
  mockKbBases.push(base)
  pushIter6Audit(v.user, 'kb.create', `kb_base:${base.id}`, { name: base.name })
  return { status: 200, body: ok(toKbBase(base)) }
}

function handleKbBaseUpdate(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(id)
  if (isMockResult(base)) return base
  const { name, description } = (body ?? {}) as { name?: string; description?: string }
  const trimmed = (name ?? '').trim()
  if (trimmed.length < 1 || trimmed.length > 100) {
    return { status: 400, body: fail(40001, '名称须为 1~100 字') }
  }
  if (description !== undefined && description.length > 500) {
    return { status: 400, body: fail(40001, '描述不能超过 500 字') }
  }
  if (mockKbBases.some((b) => b.id !== id && b.name === trimmed)) {
    return { status: 409, body: fail(40901, '该名称已被占用，请更换') }
  }
  base.name = trimmed
  base.description = description ?? null
  base.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'kb.update', `kb_base:${base.id}`, { name: base.name })
  return { status: 200, body: ok(toKbBase(base)) }
}

function handleKbBaseToggle(accessToken: string | null | undefined, id: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(id)
  if (isMockResult(base)) return base
  const { status } = (body ?? {}) as { status?: string }
  if (status !== 'active' && status !== 'disabled') {
    return { status: 400, body: fail(40001, 'status 须为 active 或 disabled') }
  }
  base.status = status
  base.updated_at = new Date().toISOString()
  pushIter6Audit(v.user, 'kb.toggle', `kb_base:${base.id}`, { status })
  return { status: 200, body: ok(toKbBase(base)) }
}

function handleKbBaseDelete(accessToken: string | null | undefined, id: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const idx = mockKbBases.findIndex((b) => b.id === id)
  if (idx < 0) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  const boundCount = mockKbBindings.filter((b) => b.base_id === id).length
  if (boundCount > 0) {
    return {
      status: 409,
      body: fail(40902, `该知识库已绑定 ${boundCount} 个智能体，请先解绑`, { bound_count: boundCount }),
    }
  }
  const base = mockKbBases[idx]
  const snapshot = { name: base.name, ...kbBaseCounts(id) }
  // 级联：chunk（经 doc）+ doc 行删除（磁盘目录删除为后端职责，mock 无对应物）
  for (let i = mockKbChunks.length - 1; i >= 0; i -= 1) {
    if (mockKbChunks[i].base_id === id) mockKbChunks.splice(i, 1)
  }
  for (let i = mockKbDocs.length - 1; i >= 0; i -= 1) {
    if (mockKbDocs[i].base_id === id) mockKbDocs.splice(i, 1)
  }
  mockKbBases.splice(idx, 1)
  pushIter6Audit(v.user, 'kb.base_delete', `kb_base:${id}`, snapshot)
  return { status: 200, body: ok(null) }
}

// ---------- 文档与分块 handlers（§7.3） ----------

const KB_UPLOAD_EXTS = ['pdf', 'docx', 'xlsx', 'md']
const KB_MAX_FILE_BYTES = 20 * 1024 * 1024
const KB_MAX_DOCS_PER_BASE = 200

function handleKbDocList(accessToken: string | null | undefined, baseId: number, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(baseId)
  if (isMockResult(base)) return base
  advanceKbDocs()
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.max(1, Number(query.get('size') ?? '20') || 20)
  const docs = mockKbDocs
    .filter((d) => d.base_id === baseId)
    .sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id)
  const items = docs.slice((page - 1) * size, page * size).map(toKbDoc)
  return { status: 200, body: ok({ items, total: docs.length, page, size }) }
}

/** 上传（mock 收文件摘要 {file_name, file_size_bytes}；校验链顺序同 §7.3；同名=替换 replaced:true） */
function handleKbDocUpload(accessToken: string | null | undefined, baseId: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(baseId)
  if (isMockResult(base)) return base
  if (base.status !== 'active') {
    return { status: 400, body: fail(40001, '知识库已停用，请先启用') }
  }
  const { file_name, file_size_bytes } = (body ?? {}) as { file_name?: string; file_size_bytes?: number }
  const fileName = (file_name ?? '').trim()
  const ext = fileName.includes('.') ? fileName.split('.').pop()!.toLowerCase() : ''
  if (!KB_UPLOAD_EXTS.includes(ext)) {
    return { status: 400, body: fail(40001, '仅支持 pdf/docx/xlsx/md 文件') }
  }
  const size = Number(file_size_bytes ?? 0)
  if (size <= 0 || size > KB_MAX_FILE_BYTES) {
    return { status: 400, body: fail(40001, '文件超过 20MB 上限，请拆分后上传') }
  }
  const existing = mockKbDocs.find((d) => d.base_id === baseId && d.file_name === fileName)
  if (!existing && mockKbDocs.filter((d) => d.base_id === baseId).length >= KB_MAX_DOCS_PER_BASE) {
    return { status: 400, body: fail(40001, '单库文档数已达上限 200') }
  }
  const now = new Date().toISOString()
  if (existing) {
    // 同名文件=替换（R7-13）：旧 chunk 全删 + 行保留 + sha256/file_size/updated_at 刷新 + pending
    for (let i = mockKbChunks.length - 1; i >= 0; i -= 1) {
      if (mockKbChunks[i].doc_id === existing.id) mockKbChunks.splice(i, 1)
    }
    existing.file_ext = ext
    existing.file_size_bytes = size
    existing.sha256 = fakeSha256(`${fileName}:${size}:${now}`)
    existing.parse_status = 'pending'
    existing.error_summary = null
    existing.updated_at = now
    existing.status_anchor = Date.now()
    pushIter6Audit(v.user, 'kb.doc_upload', `kb_doc:${existing.id}`, { file_name: fileName, size, replaced: true })
    return {
      status: 200,
      body: ok({ id: existing.id, file_name: existing.file_name, parse_status: 'pending', replaced: true }),
    }
  }
  mockKbDocIdSeq += 1
  const doc: MockKbDoc = {
    id: mockKbDocIdSeq,
    base_id: baseId,
    file_name: fileName,
    file_ext: ext,
    file_size_bytes: size,
    parse_status: 'pending',
    error_summary: null,
    sha256: fakeSha256(`${fileName}:${size}:${now}`),
    created_at: now,
    updated_at: now,
    status_anchor: Date.now(),
  }
  mockKbDocs.push(doc)
  pushIter6Audit(v.user, 'kb.doc_upload', `kb_doc:${doc.id}`, { file_name: fileName, size, replaced: false })
  return { status: 200, body: ok({ id: doc.id, file_name: doc.file_name, parse_status: 'pending', replaced: false }) }
}

function handleKbDocReparse(accessToken: string | null | undefined, docId: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const doc = findKbDoc(docId)
  if (isMockResult(doc)) return doc
  advanceKbDocs()
  if (doc.parse_status === 'parsing') {
    return { status: 409, body: fail(40903, '该文档正在处理中，请稍候') }
  }
  const base = mockKbBases.find((b) => b.id === doc.base_id)
  if (!base || base.status !== 'active') {
    return { status: 400, body: fail(40001, '知识库已停用，请先启用') }
  }
  // 旧 chunk 全删 + pending + error_summary=NULL（§7.3）
  for (let i = mockKbChunks.length - 1; i >= 0; i -= 1) {
    if (mockKbChunks[i].doc_id === doc.id) mockKbChunks.splice(i, 1)
  }
  doc.parse_status = 'pending'
  doc.error_summary = null
  doc.updated_at = new Date().toISOString()
  doc.status_anchor = Date.now()
  pushIter6Audit(v.user, 'kb.reparse', `kb_doc:${doc.id}`, { file_name: doc.file_name })
  return { status: 200, body: ok(toKbDoc(doc)) }
}

function handleKbDocDelete(accessToken: string | null | undefined, docId: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const idx = mockKbDocs.findIndex((d) => d.id === docId)
  if (idx < 0) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  const doc = mockKbDocs[idx]
  const base = mockKbBases.find((b) => b.id === doc.base_id)
  if (!base || base.status !== 'active') {
    return { status: 400, body: fail(40001, '知识库已停用，请先启用') }
  }
  for (let i = mockKbChunks.length - 1; i >= 0; i -= 1) {
    if (mockKbChunks[i].doc_id === docId) mockKbChunks.splice(i, 1)
  }
  mockKbDocs.splice(idx, 1)
  pushIter6Audit(v.user, 'kb.doc_delete', `kb_doc:${docId}`, { file_name: doc.file_name })
  return { status: 200, body: ok(null) }
}

function handleKbChunkList(accessToken: string | null | undefined, docId: number, query: URLSearchParams): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const doc = findKbDoc(docId)
  if (isMockResult(doc)) return doc
  advanceKbDocs()
  const page = Math.max(1, Number(query.get('page') ?? '1') || 1)
  const size = Math.min(200, Math.max(1, Number(query.get('size') ?? '50') || 50))
  const chunks = mockKbChunks.filter((c) => c.doc_id === docId).sort((a, b) => a.seq - b.seq)
  const items = chunks.slice((page - 1) * size, page * size).map((c) => ({
    id: c.id,
    seq: c.seq,
    content: c.content,
    token_count: c.token_count,
    meta: c.meta,
  }))
  return { status: 200, body: ok({ items, total: chunks.length, page, size }) }
}

// ---------- 检索测试台 handler（§7.4；查询类不落审计） ----------

/** 查询词项抽取：连续 2 字子串（长度 1 时取单字），去空白（jieba 词项的 mock 替身） */
function kbQueryTerms(query: string): string[] {
  const q = query.trim()
  if (q === '') return []
  if (q.length === 1) return [q]
  const terms = new Set<string>()
  for (let i = 0; i < q.length - 1; i += 1) {
    const gram = q.slice(i, i + 2)
    if (!/^\s+$/.test(gram)) terms.add(gram)
  }
  return [...terms]
}

function countOccurrences(haystack: string, needle: string): number {
  if (needle === '') return 0
  let n = 0
  let idx = haystack.indexOf(needle)
  while (idx >= 0) {
    n += 1
    idx = haystack.indexOf(needle, idx + needle.length)
  }
  return n
}

function handleKbSearch(accessToken: string | null | undefined, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  advanceKbDocs()
  const { base_ids, query, top_k } = (body ?? {}) as {
    base_ids?: number[]
    query?: string
    top_k?: number
  }
  if (!Array.isArray(base_ids) || base_ids.length === 0) {
    return { status: 400, body: fail(40001, 'base_ids 不能为空') }
  }
  for (const id of base_ids) {
    const base = mockKbBases.find((b) => b.id === id)
    if (!base) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
    if (base.status !== 'active') {
      return { status: 400, body: fail(40001, '知识库已停用，请先启用') }
    }
  }
  const q = (query ?? '').trim()
  if (q.length < 1 || q.length > 500) {
    return { status: 400, body: fail(40001, 'query 须为 1~500 字') }
  }
  const topK = top_k ?? 6
  if (!Number.isInteger(topK) || topK < 1 || topK > 20) {
    return { status: 400, body: fail(40001, 'top_k 须为 1~20 的整数') }
  }
  // 预过滤（D7-21① 镜像）：所选库 ∩ done 文档的 chunk
  const doneDocIds = new Set(
    mockKbDocs.filter((d) => base_ids.includes(d.base_id) && d.parse_status === 'done').map((d) => d.id),
  )
  const candidates = mockKbChunks.filter((c) => doneDocIds.has(c.doc_id))
  const degraded = kbModelScenario() !== 'ready'
  const terms = kbQueryTerms(q)
  const startedAt = Date.now()

  interface Scored { row: MockKbChunkRow; kwRaw: number; vRaw: number }
  const scoredAll: Scored[] = candidates.map((row) => {
    let kwRaw = 0
    for (const term of terms) kwRaw += Math.log(1 + countOccurrences(row.content, term))
    // 向量分替身（无真实嵌入）：查询字符在内容中的覆盖率 + chunk id 抖动，确定性可复现
    let hit = 0
    for (const ch of new Set(q.replace(/\s/g, ''))) {
      if (row.content.includes(ch)) hit += 1
    }
    const coverage = q.replace(/\s/g, '').length === 0 ? 0 : hit / new Set(q.replace(/\s/g, '')).size
    const jitter = ((row.id * 37) % 11) / 100 // 0~0.10 确定性抖动
    return { row, kwRaw, vRaw: degraded ? 0 : Math.min(1, coverage * 0.85 + jitter) }
  })
  // 相关性门（mock 口径）：至少命中一个查询词项的候选才进入归一——零命中查询返回空 items（200 非错误）
  const scored = scoredAll.filter((s) => s.kwRaw > 0)

  /** min-max 归一（D7-15③④ 镜像；退化规则 max=min → 全体 0） */
  function normalize(values: number[]): number[] {
    const min = Math.min(...values)
    const max = Math.max(...values)
    if (max === min) return values.map(() => 0)
    return values.map((x) => (x - min) / (max - min))
  }

  let items: Array<Record<string, unknown>> = []
  if (scored.length > 0) {
    const kwNorm = normalize(scored.map((s) => s.kwRaw))
    const vNorm = degraded ? scored.map(() => 0) : normalize(scored.map((s) => s.vRaw))
    const docNameOf = (docId: number): string =>
      mockKbDocs.find((d) => d.id === docId)?.file_name ?? ''
    items = scored
      .map((s, i) => {
        const keyword = Math.round(kwNorm[i] * 100) / 100
        const vector = Math.round(vNorm[i] * 100) / 100
        const fusedRaw = degraded ? kwNorm[i] : 0.7 * vNorm[i] + 0.3 * kwNorm[i]
        return {
          chunk_id: s.row.id,
          doc_id: s.row.doc_id,
          doc_name: docNameOf(s.row.doc_id),
          seq: s.row.seq,
          content: s.row.content,
          token_count: s.row.token_count,
          meta: s.row.meta,
          vector_score: vector,
          keyword_score: keyword,
          fused_score: Math.round(fusedRaw * 100) / 100,
        }
      })
      .filter((it) => (it.fused_score as number) > 0)
      .sort((a, b) => (b.fused_score as number) - (a.fused_score as number))
      .slice(0, topK)
  }
  const tookMs = Math.max(1, Date.now() - startedAt) + 40 + ((q.length * 13) % 90) // 确定性演示耗时
  return { status: 200, body: ok({ degraded, took_ms: tookMs, engine: 'app', items }) }
}

// ---------- 智能体绑定 handlers（§7.5） ----------

function handleKbBindingList(accessToken: string | null | undefined, baseId: number): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(baseId)
  if (isMockResult(base)) return base
  const items = mockKbBindings
    .filter((b) => b.base_id === baseId)
    .map((b) => {
      const agent = mockAgents.find((a) => a.code === b.agent_code)
      return {
        agent_id: agent?.id ?? 0,
        agent_code: b.agent_code,
        agent_name: agent?.name ?? b.agent_code,
        agent_status: agent?.status ?? 'offline',
        created_at: b.created_at,
      }
    })
  return { status: 200, body: ok({ items }) }
}

function handleKbBind(accessToken: string | null | undefined, baseId: number, body: unknown): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(baseId)
  if (isMockResult(base)) return base
  const { agent_code } = (body ?? {}) as { agent_code?: string }
  const code = (agent_code ?? '').trim()
  const agent = mockAgents.find((a) => a.code === code)
  if (!agent) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  if (agent.status === 'offline') {
    return { status: 400, body: fail(40001, '智能体已下线，不可绑定') }
  }
  if (mockKbBindings.some((b) => b.base_id === baseId && b.agent_code === code)) {
    // UQ 幂等：重复绑定 200 不报错（bound:false 表示已存在）
    return { status: 200, body: ok({ bound: false }) }
  }
  mockKbBindings.push({ base_id: baseId, agent_code: code, created_at: new Date().toISOString() })
  pushIter6Audit(v.user, 'kb.bind', `kb_base:${baseId}`, { agent_code: code })
  return { status: 200, body: ok({ bound: true }) }
}

function handleKbUnbind(accessToken: string | null | undefined, baseId: number, agentCode: string): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const base = findKbBase(baseId)
  if (isMockResult(base)) return base
  const idx = mockKbBindings.findIndex((b) => b.base_id === baseId && b.agent_code === agentCode)
  if (idx >= 0) {
    mockKbBindings.splice(idx, 1)
    pushIter6Audit(v.user, 'kb.unbind', `kb_base:${baseId}`, { agent_code: agentCode })
  }
  // 不存在按幂等成功
  return { status: 200, body: ok(null) }
}

function handleKbAgentOptions(accessToken: string | null | undefined): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  const items = mockAgents
    .filter((a) => a.status === 'draft' || a.status === 'published')
    .map((a) => ({ code: a.code, name: a.name, status: a.status }))
    .sort((a, b) => a.name.localeCompare(b.name, 'zh-Hans-CN'))
  return { status: 200, body: ok({ items }) }
}

function handleAgentKnowledgeBases(accessToken: string | null | undefined, agentCode: string): MockResult {
  const v = validateAccess(accessToken)
  if (isMockResult(v)) return v
  const denied = requireMockPerm(v.user, 'kb:manage')
  if (denied) return denied
  advanceKbDocs()
  const agent = mockAgents.find((a) => a.code === agentCode)
  if (!agent) return { status: 404, body: fail(40401, '资源不存在或已被删除') }
  const items = mockKbBindings
    .filter((b) => b.agent_code === agentCode)
    .map((b) => {
      const base = mockKbBases.find((x) => x.id === b.base_id)
      if (!base) return null
      return { base_id: base.id, name: base.name, status: base.status, ...kbBaseCounts(base.id) }
    })
    .filter((x): x is NonNullable<typeof x> => x !== null)
  return { status: 200, body: ok({ items }) }
}


/**
 * mock 传输层：与真实接口同 path / 方法 / 信封，供 http.ts 按开关路由。
 * 未覆盖的 path 返回 40401（提示补实现，保持前后端契约一致）。
 */
// ---------- 迭代 10：mock 模块注册表（T17 一次落盘，D10-25⑧；顺序=分发优先级，路径互不重叠） ----------
type Iter10Handler = (
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
) => MockResult | null | Promise<MockResult | null>

const iter10Handlers: Iter10Handler[] = [
  handleIter10Org,
  handleIter10Scope,
  handleIter10Skill,
  handleIter10Command,
  handleIter10Sysconfig,
  handleIter10Mcp,
  handleIter10Apikey,
  handleIter10Plugin,
  handleIter10Expert,
  handleIter10Channel,
  handleIter11Webapp,
  handleIter16Category,
]

export async function mockTransport(path: string, init: MockInit): Promise<MockResult> {
  // 模拟网络耗时，便于观察加载态
  await new Promise((resolve) => {
    window.setTimeout(resolve, 80)
  })
  const method = (init.method ?? 'GET').toUpperCase()
  const qIdx = path.indexOf('?')
  const purePath = qIdx >= 0 ? path.slice(0, qIdx) : path
  const query = new URLSearchParams(qIdx >= 0 ? path.slice(qIdx + 1) : '')
  if (method === 'POST' && purePath === '/auth/login') return handleLogin(init.body)
  if (method === 'POST' && purePath === '/auth/register') return handleRegister(init.body)
  if (method === 'POST' && purePath === '/auth/refresh') return handleRefresh(init.body)
  if (method === 'POST' && purePath === '/auth/logout') return handleLogout(init.accessToken, init.body)
  if (method === 'POST' && purePath === '/auth/change-password') {
    return handleChangePassword(init.accessToken, init.body)
  }
  if (method === 'GET' && purePath === '/auth/me') return handleMe(init.accessToken)
  if (method === 'GET' && purePath === '/app-catalog') return handleCatalog(init.accessToken)
  // ----- 迭代 6：智能体 / 应用发布 / 调度任务组路由（契约 §7.2~7.5；/apps/categories 精确匹配先行） -----
  // GET /agents/options 精确匹配先行（对话选择器，闸=agent:chat；避免被 /{id} 动态路由吞并）
  if (method === 'GET' && purePath === '/agents/options') return handleAgentOptions(init.accessToken)
  // POST /agents/import 精确匹配先行（定义包导入，闸=agent:manage）
  if (method === 'POST' && purePath === '/agents/import') return handleAgentImport(init.accessToken, init.body)
  if (purePath === '/agents') {
    if (method === 'GET') return handleAgentList(init.accessToken, query)
    if (method === 'POST') return handleAgentCreate(init.accessToken, init.body)
  }
  const mAgent6 = purePath.match(/^\/agents\/(\d+)(\/publish|\/offline|\/versions)?$/)
  if (mAgent6) {
    const agentId = Number(mAgent6[1])
    const sub = mAgent6[2] ?? ''
    if (method === 'PUT' && sub === '') return handleAgentUpdate(init.accessToken, agentId, init.body)
    if (method === 'POST' && sub === '/publish') return handleAgentPublish(init.accessToken, agentId)
    if (method === 'POST' && sub === '/offline') return handleAgentOffline(init.accessToken, agentId)
    if (method === 'GET' && sub === '/versions') return handleAgentVersions(init.accessToken, agentId)
  }
  if (method === 'GET' && purePath === '/apps/categories') return handleAppCategories(init.accessToken)
  if (purePath === '/apps') {
    if (method === 'GET') return handleAppList(init.accessToken, query)
    if (method === 'POST') return handleAppCreate(init.accessToken, init.body)
  }
  const mApp6 = purePath.match(/^\/apps\/(\d+)(\/publish|\/offline)?$/)
  if (mApp6) {
    const appId = Number(mApp6[1])
    const sub = mApp6[2] ?? ''
    if (method === 'PUT' && sub === '') return handleAppUpdate(init.accessToken, appId, init.body)
    if (method === 'POST' && sub === '/publish') return handleAppPublish(init.accessToken, appId)
    if (method === 'POST' && sub === '/offline') return handleAppOffline(init.accessToken, appId)
  }
  if (purePath === '/tasks') {
    if (method === 'GET') return handleTaskList(init.accessToken)
    if (method === 'POST') return handleTaskCreate(init.accessToken, init.body)
  }
  if (method === 'GET' && purePath === '/tasks/runs') return handleTaskAllRuns(init.accessToken, query)
  const mTask6 = purePath.match(/^\/tasks\/(\d+)(\/toggle|\/run|\/runs)?$/)
  if (mTask6) {
    const taskId = Number(mTask6[1])
    const sub = mTask6[2] ?? ''
    if (method === 'GET' && sub === '') return handleTaskDetail(init.accessToken, taskId)
    if (method === 'PUT' && sub === '') return handleTaskUpdate(init.accessToken, taskId, init.body)
    if (method === 'DELETE' && sub === '') return handleTaskDelete(init.accessToken, taskId)
    if (method === 'POST' && sub === '/toggle') return handleTaskToggle(init.accessToken, taskId, init.body)
    if (method === 'POST' && sub === '/run') return handleTaskRun(init.accessToken, taskId)
    if (method === 'GET' && sub === '/runs') return handleTaskRuns(init.accessToken, taskId, query)
  }
  // ----- 迭代 7：知识库组路由（契约 §7.2~§7.5；/kb/search 与 /kb/agent-options 精确匹配先行，
  //       /kb/docs/{id} 文档级先于 /kb/bases/{id} 库级，bindings/{agent_code} 子路径最深先匹配） -----
  if (method === 'POST' && purePath === '/kb/search') return handleKbSearch(init.accessToken, init.body)
  if (method === 'GET' && purePath === '/kb/agent-options') return handleKbAgentOptions(init.accessToken)
  const mAgentKb = purePath.match(/^\/agents\/([a-z0-9][a-z0-9-]{0,63})\/knowledge-bases$/)
  if (mAgentKb && method === 'GET') return handleAgentKnowledgeBases(init.accessToken, mAgentKb[1])
  const mKbDoc = purePath.match(/^\/kb\/docs\/(\d+)(\/reparse|\/chunks)?$/)
  if (mKbDoc) {
    const docId = Number(mKbDoc[1])
    const sub = mKbDoc[2] ?? ''
    if (method === 'DELETE' && sub === '') return handleKbDocDelete(init.accessToken, docId)
    if (method === 'POST' && sub === '/reparse') return handleKbDocReparse(init.accessToken, docId)
    if (method === 'GET' && sub === '/chunks') return handleKbChunkList(init.accessToken, docId, query)
  }
  const mKbUnbind = purePath.match(/^\/kb\/bases\/(\d+)\/bindings\/([a-z0-9][a-z0-9-]{0,63})$/)
  if (mKbUnbind && method === 'DELETE') {
    return handleKbUnbind(init.accessToken, Number(mKbUnbind[1]), mKbUnbind[2])
  }
  if (purePath === '/kb/bases') {
    if (method === 'GET') return handleKbBaseList(init.accessToken, query)
    if (method === 'POST') return handleKbBaseCreate(init.accessToken, init.body)
  }
  const mKbBase = purePath.match(/^\/kb\/bases\/(\d+)(\/toggle|\/docs|\/bindings)?$/)
  if (mKbBase) {
    const baseId = Number(mKbBase[1])
    const sub = mKbBase[2] ?? ''
    if (method === 'PUT' && sub === '') return handleKbBaseUpdate(init.accessToken, baseId, init.body)
    if (method === 'DELETE' && sub === '') return handleKbBaseDelete(init.accessToken, baseId)
    if (method === 'POST' && sub === '/toggle') return handleKbBaseToggle(init.accessToken, baseId, init.body)
    if (method === 'GET' && sub === '/docs') return handleKbDocList(init.accessToken, baseId, query)
    if (method === 'POST' && sub === '/docs') return handleKbDocUpload(init.accessToken, baseId, init.body)
    if (method === 'GET' && sub === '/bindings') return handleKbBindingList(init.accessToken, baseId)
    if (method === 'POST' && sub === '/bindings') return handleKbBind(init.accessToken, baseId, init.body)
  }
  // ----- 迭代 5：管理后台组路由（契约 7.2~7.5；/audit/logs/export 与 /audit/logs 均为精确匹配） -----
  if (method === 'GET' && purePath === '/stats/usage') return handleUsageStats(init.accessToken, query)
  if (method === 'GET' && purePath === '/system/status') return handleSystemStatus(init.accessToken)
  if (method === 'GET' && purePath === '/audit/logs') return handleAuditLogs(init.accessToken, query)
  if (method === 'GET' && purePath === '/audit/logs/export') return handleAuditExport(init.accessToken, query)
  if (method === 'GET' && purePath === '/audit/operators') return handleAuditOperators(init.accessToken)
  if (purePath === '/security/policy') {
    if (method === 'GET') return handlePolicyGet(init.accessToken)
    if (method === 'PUT') return handlePolicyPut(init.accessToken, init.body)
  }
  if (method === 'POST' && purePath === '/sessions/purge') return handlePurge(init.accessToken, init.body)
  if (purePath === '/users') {
    if (method === 'GET') return handleUserList(init.accessToken, query)
    if (method === 'POST') return handleUserCreate(init.accessToken, init.body)
  }
  const mAdminUser = purePath.match(/^\/users\/(\d+)(\/roles|\/password|\/approve)?$/)
  if (mAdminUser) {
    const uid = Number(mAdminUser[1])
    const sub = mAdminUser[2] ?? ''
    if (method === 'GET' && sub === '') return handleUserDetail(init.accessToken, uid)
    if (method === 'PUT' && sub === '') return handleUserUpdate(init.accessToken, uid, init.body)
    if (method === 'PUT' && sub === '/roles') return handleUserAssignRoles(init.accessToken, uid, init.body)
    if (method === 'PUT' && sub === '/password') return handleUserResetPwd(init.accessToken, uid, init.body)
    if (method === 'POST' && sub === '/approve') return handleUserApprove(init.accessToken, uid)
    if (method === 'DELETE' && sub === '') return handleUserReject(init.accessToken, uid)
  }
  if (purePath === '/roles') {
    if (method === 'GET') return handleRoleList(init.accessToken)
    if (method === 'POST') return handleRoleCreate(init.accessToken, init.body)
  }
  const mRole = purePath.match(/^\/roles\/(\d+)(\/permissions)?$/)
  if (mRole) {
    const rid = Number(mRole[1])
    const sub = mRole[2] ?? ''
    if (method === 'GET' && sub === '') return handleRoleDetail(init.accessToken, rid)
    if (method === 'PUT' && sub === '') return handleRoleUpdate(init.accessToken, rid, init.body)
    if (method === 'DELETE' && sub === '') return handleRoleDelete(init.accessToken, rid)
    if (method === 'PUT' && sub === '/permissions') return handleRoleAssignPerms(init.accessToken, rid, init.body)
  }
  if (method === 'GET' && purePath === '/permissions') return handlePermissionList(init.accessToken)
  // ----- 迭代 3：DS 组路由（视图子路径先于 DS 主路径匹配） -----
  if (purePath === '/datasources') {
    if (method === 'GET') return handleDsList(init.accessToken)
    if (method === 'POST') return handleDsCreate(init.accessToken, init.body)
  }
  const mDsView = purePath.match(/^\/datasources\/(\d+)\/views\/(\d+)(\/columns|\/preview)?$/)
  if (mDsView) {
    const dsId = Number(mDsView[1])
    const vid = Number(mDsView[2])
    const sub = mDsView[3] ?? ''
    if (method === 'DELETE' && sub === '') return handleDsViewUnregister(init.accessToken, dsId, vid)
    if (method === 'GET' && sub === '/columns') return handleDsViewColumns(init.accessToken, dsId, vid)
    if (method === 'POST' && sub === '/preview') {
      return handleDsPreview(init.accessToken, dsId, vid, init.body, init.signal)
    }
  }
  // ----- 迭代 4：SQL 模板组路由（/templates 子路径，先于 DS 主路径匹配） -----
  const mTpl = purePath.match(/^\/datasources\/(\d+)\/templates(?:\/(\d+)(\/test)?)?$/)
  if (mTpl) {
    const dsId = Number(mTpl[1])
    const tid = mTpl[2] !== undefined ? Number(mTpl[2]) : null
    const sub = mTpl[3] ?? ''
    if (method === 'GET' && tid === null) return handleTemplateList(init.accessToken, dsId)
    if (method === 'POST' && tid === null) return handleTemplateCreate(init.accessToken, dsId, init.body)
    if (tid !== null && method === 'PUT' && sub === '') {
      return handleTemplateUpdate(init.accessToken, dsId, tid, init.body)
    }
    if (tid !== null && method === 'DELETE' && sub === '') {
      return handleTemplateDelete(init.accessToken, dsId, tid)
    }
    if (tid !== null && method === 'POST' && sub === '/test') {
      return handleTemplateTest(init.accessToken, dsId, tid, init.body)
    }
  }
  const mDs = purePath.match(/^\/datasources\/(\d+)(\/test|\/views|\/scan-views)?$/)
  if (mDs) {
    const dsId = Number(mDs[1])
    const sub = mDs[2] ?? ''
    if (method === 'GET' && sub === '') return handleDsDetail(init.accessToken, dsId)
    if (method === 'PUT' && sub === '') return handleDsUpdate(init.accessToken, dsId, init.body)
    if (method === 'DELETE' && sub === '') return handleDsDelete(init.accessToken, dsId)
    if (method === 'POST' && sub === '/test') return handleDsTest(init.accessToken, dsId)
    if (method === 'GET' && sub === '/views') return handleDsViewList(init.accessToken, dsId, query)
    if (method === 'POST' && sub === '/views') return handleDsViewRegister(init.accessToken, dsId, init.body)
    if (method === 'GET' && sub === '/scan-views') return handleDsScan(init.accessToken, dsId)
  }
  // ----- 迭代 4：artifact 全量拉取（live 路径；40301 无点 + 40401 归属） -----
  const mArtifact = purePath.match(/^\/chat\/artifacts\/(\d+)$/)
  if (mArtifact && method === 'GET') return handleArtifactGet(init.accessToken, Number(mArtifact[1]))
  if (method === 'GET' && purePath === '/chat/sessions') {
    return handleSessionList(init.accessToken, query)
  }
  const mSession = purePath.match(/^\/chat\/sessions\/(\d+)(\/messages|\/pin)?$/)
  if (mSession) {
    const id = Number(mSession[1])
    const sub = mSession[2] ?? ''
    if (method === 'GET' && sub === '') return handleSessionDetail(init.accessToken, id)
    if (method === 'GET' && sub === '/messages') {
      return handleSessionMessages(init.accessToken, id, query)
    }
    if (method === 'PUT' && sub === '') return handleSessionRename(init.accessToken, id, init.body)
    if (method === 'PUT' && sub === '/pin') return handleSessionPin(init.accessToken, id, init.body)
    if (method === 'DELETE' && sub === '') return handleSessionDelete(init.accessToken, id)
  }
  // ----- 迭代 10：平台能力补齐组路由（T17 空壳注册点，D10-25⑧；实现归 T18~T23 各任务独占模块） -----
  // 置于既有全部路由之后、最终 404 之前：既有路径命中先行返回，零回归；各模块未命中返 null 交下一模块。
  for (const iter10Handler of iter10Handlers) {
    const iter10Result = await iter10Handler(method, purePath, query, init)
    if (iter10Result !== null) return iter10Result
  }
  return { status: 404, body: fail(40401, `mock 未实现该接口：${method} ${path}`) }
}
