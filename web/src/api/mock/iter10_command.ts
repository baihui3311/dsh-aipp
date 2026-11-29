/**
 * 迭代 10 mock 模块：命令中心 + 确认卡片（契约 §7.5/§7.12，实现归 T20；数据与 009 种子口径对齐）。
 * 覆盖路由：GET /commands、GET /commands/{id}、POST /commands/{id}/confirm、POST /commands/{id}/cancel、
 * PUT /chat/messages/{message_id}/command-receipt（§7.12 回执就地更新）。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——自解析 mock JWT payload，
 * 有效权限 = token perms ∪ iter10-command-seed.json role_grants
 * （镜像 009 ②③：r_admin 全点 / r_user 持 command:confirm / r_app_user 零新点）。
 * 矩阵实证：appuser（无 command:confirm）调 /commands 四端点 → 40301；admin/demo 过闸。
 * X-Confirm-Token 口径：头不可穿 mock 层，confirm/cancel 经 init.body 摘要 {confirm_token} 传递
 * （api/command.ts T20 裁定，real 模式走独立 fetch 真头）。
 * 状态持久化：命令/卡片注册表写路径经 localStorage（key m10_mock_iter10_commands）持久化——
 * 对话起草的卡在 F5 后仍可回放/确认/取消/回执（四态闭环演示）；node 仿真环境无 localStorage 自动降级内存态。
 * 注意：列表不得回显 draft_json（D10-17 防护口径 mock 同守）；detail 剥离 confirm_token；
 * receipt 闸=agent:chat（契约 require_perm 口径），非 command:confirm。
 */
import type {
  CommandCancelOut,
  CommandConfirmOut,
  CommandDetail,
  CommandItem,
  CommandStatus,
  ConfirmMessageContent,
  Page,
} from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-command-seed.json'

const T = seed.texts
const ROLE_GRANTS = seed.role_grants as Record<string, string[]>
const EXPIRE_HOURS = 24 // 镜像 009⑤ 管控键 command.confirm_expire_hours='24'
const STORAGE_KEY = 'm10_mock_iter10_commands'

// ---------- 进程内可变状态（写路径即时反映 + localStorage 持久化；初始行=种子两行） ----------
interface CommandRow {
  id: number
  command_id: string
  scene_code: string
  status: CommandStatus
  agent_code: string | null
  session_id: number | null
  created_by: number
  confirm_by: number | null
  confirm_at: string | null
  executed_at: string | null
  created_at: string
  expire_at: string
  params: Record<string, unknown>
  preview: unknown
  confirm_token: string
  result: Record<string, unknown> | null
}

/** 确认卡片注册表（receipt 端点事实源：messageId → 卡片与命令行归属） */
interface CardRow {
  message_id: number
  session_id: number
  user_id: number
  command_pk: number
  content: ConfirmMessageContent
}

interface StoreShape {
  commands: CommandRow[]
  cards: CardRow[]
  idSeq: number
  msgIdSeq: number
}

function freshStore(): StoreShape {
  const now = Date.now()
  return {
    commands: (seed.seed_commands as unknown as CommandRow[]).map((r) => ({
      ...r,
      confirm_at: r.confirm_at ?? null,
      executed_at: r.executed_at ?? null,
    })),
    cards: [],
    idSeq: 100,
    msgIdSeq: 900000 + Math.floor(now % 1000),
  }
}

function loadStore(): StoreShape {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      const raw = window.localStorage.getItem(STORAGE_KEY)
      if (raw) {
        const parsed = JSON.parse(raw) as StoreShape
        if (Array.isArray(parsed.commands) && Array.isArray(parsed.cards)) {
          // 旧版本存量行补默认字段（confirm_at/executed_at 后加）
          parsed.commands = parsed.commands.map((r) => ({
            ...r,
            confirm_at: r.confirm_at ?? null,
            executed_at: r.executed_at ?? null,
          }))
          return parsed
        }
      }
    }
  } catch {
    // 损坏即回落种子（mock 演示数据可弃）
  }
  return freshStore()
}

const store: StoreShape = loadStore()

function persist(): void {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store))
    }
  } catch {
    // 持久化失败不阻断 mock 流程（内存态仍闭环）
  }
}

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

// ---------- 自包含 JWT 解析（mock/index.ts 鉴权助手未导出，模块内自校验，同 iter10_skill 口径） ----------
interface MockClaims {
  sub: number
  roles?: string[]
  perms?: string[]
  exp: number
  type: string
}

function b64urlDecode(segment: string): string {
  const b64 = segment.replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(b64)
  const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0))
  return new TextDecoder().decode(bytes)
}

/** 校验 access token：通过返 claims，失败返 40102 错误信封 */
function requireAuth(init: MockInit): MockClaims | MockResult {
  if (!init.accessToken) return fail(401, 40102, T.token_missing)
  try {
    const parts = init.accessToken.split('.')
    if (parts.length !== 3) return fail(401, 40102, T.token_invalid)
    const claims = JSON.parse(b64urlDecode(parts[1])) as MockClaims
    if (claims.type !== 'access') return fail(401, 40102, T.token_invalid)
    if (claims.exp * 1000 <= Date.now()) return fail(401, 40102, T.token_expired)
    return claims
  } catch {
    return fail(401, 40102, T.token_invalid)
  }
}

function isMockResult(x: unknown): x is MockResult {
  return typeof x === 'object' && x !== null && 'status' in x && 'body' in x
}

/** 有效权限 = token perms ∪ 角色授权（009 ②③ 镜像；catalog-seed 用户本无命令新点） */
function effectivePerms(claims: MockClaims): Set<string> {
  const perms = new Set(claims.perms ?? [])
  for (const role of claims.roles ?? []) {
    for (const p of ROLE_GRANTS[role] ?? []) perms.add(p)
  }
  return perms
}

// ---------- 状态机助手（镜像 backend command_service） ----------
function isStale(row: CommandRow): boolean {
  return row.status === 'draft' && Date.parse(row.expire_at) <= Date.now()
}

/** 超时归约（D10-24：on_confirm/on_cancel/on_receipt 访问时发现超期即置 cancelled） */
function markExpired(row: CommandRow): void {
  row.status = 'cancelled'
  persist()
}

function toListItem(row: CommandRow): CommandItem {
  // D10-17：draft_json（params/preview/confirm_token）不回显于列表
  return {
    id: row.id,
    command_id: row.command_id,
    scene_code: row.scene_code,
    status: row.status,
    agent_code: row.agent_code,
    created_by: row.created_by,
    confirm_by: row.confirm_by,
    created_at: row.created_at,
    expire_at: row.expire_at,
  }
}

function checkToken(row: CommandRow, token: string | null): MockResult | null {
  if (!token || token !== row.confirm_token) return fail(400, 40001, T.confirm_token_invalid)
  return null
}

// ---------- 对话起草（mock SSE 用；契约无公开 draft API——本函数非路由，供 chat.ts mock 生成器调用） ----------
/**
 * mock 对话起草：造 draft 命令行 + 确认卡片注册，返回 SSE confirm 事件素材。
 * 闸=agent:chat（对话侧口径；权限矩阵演示面在 /commands API 与 confirm/cancel/receipt）。
 * sessionId 新会话场景为 null（命令行 session_id 回填由 done 后调用方补，演示口径从简）。
 */
export function mockDraftConfirmCard(
  accessToken: string | null,
  input: string,
): { message_id: number; content: ConfirmMessageContent } | MockResult | null {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return claims
  const perms = effectivePerms(claims)
  if (!perms.has('agent:chat')) return null // 无对话权限：零卡片（D6 零痕迹同口径）
  store.idSeq += 1
  store.msgIdSeq += 1
  const now = new Date()
  const expire = new Date(now.getTime() + EXPIRE_HOURS * 3600 * 1000)
  const workOrderNo = `MO-${now.getFullYear()}-${String(store.idSeq).padStart(4, '0')}`
  const params = { work_order_no: workOrderNo, qty: '20', remark: input.slice(0, 50) }
  // preview 与后端实测帧同构（对象 {action,table,rows}；types 封盘标注 string，组件守卫解析，偏差已上报）
  const preview = {
    action: seed.scene.action,
    table: seed.scene.table,
    rows: [{ work_order_no: workOrderNo, qty: '20', remark: input.slice(0, 50) }],
  }
  const row: CommandRow = {
    id: store.idSeq,
    command_id: `cmd-mock-${store.idSeq.toString(16)}${Date.now().toString(16)}`,
    scene_code: seed.scene.code,
    status: 'draft',
    agent_code: 'general-agent',
    session_id: null,
    created_by: claims.sub,
    confirm_by: null,
    confirm_at: null,
    executed_at: null,
    created_at: now.toISOString(),
    expire_at: expire.toISOString(),
    params,
    preview,
    confirm_token: `mock-token-${store.idSeq}-${Math.random().toString(36).slice(2, 12)}`,
    result: null,
  }
  store.commands.push(row)
  const content: ConfirmMessageContent = {
    command_id: row.id,
    scene_code: row.scene_code,
    title: seed.scene.title,
    params,
    preview: preview as unknown as string,
    expire_at: row.expire_at,
    confirm_token: row.confirm_token,
  }
  store.cards.push({
    message_id: store.msgIdSeq,
    session_id: 0, // 新会话回填由调用方 persistMockTurn 后补（演示口径）
    user_id: claims.sub,
    command_pk: row.id,
    content,
  })
  persist()
  return { message_id: store.msgIdSeq, content }
}

/** mock 回放素材：按会话导出该用户名下确认卡片（chat.ts mock 回放合并用；F5 后自 localStorage 恢复） */
export function mockConfirmCardsForReplay(
  accessToken: string | null,
  sessionId: number,
): Array<{ message_id: number; content: ConfirmMessageContent }> {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return []
  return store.cards
    .filter((c) => c.user_id === claims.sub && (c.session_id === sessionId || c.session_id === 0))
    .map((c) => ({ message_id: c.message_id, content: c.content }))
}

/** mock 卡片会话回填（新会话 done 后调用，把 session_id=0 的卡归并到真实会话） */
export function mockBindConfirmCardsToSession(accessToken: string | null, sessionId: number): void {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return
  let touched = false
  for (const c of store.cards) {
    if (c.user_id === claims.sub && c.session_id === 0) {
      c.session_id = sessionId
      touched = true
    }
  }
  if (touched) persist()
}

/** 仿真/演示辅助（dev-only，同 T18 mockMirrorUserDept 先例）：把 draft 行 expire_at 拨到过去，验证超时归约 */
export function mockDebugForceExpire(commandPk: number): boolean {
  const row = store.commands.find((r) => r.id === commandPk && r.status === 'draft')
  if (!row) return false
  row.expire_at = new Date(Date.now() - 1000).toISOString()
  persist()
  return true
}

// ---------- 路由处理器 ----------
function handleList(claims: MockClaims, query: URLSearchParams): MockResult {
  const perms = effectivePerms(claims)
  if (!perms.has('command:confirm')) return fail(403, 40301, T.forbidden)
  const status = query.get('status')
  const sceneCode = query.get('scene_code')
  const page = Math.max(1, Number(query.get('page')) || 1)
  const size = Math.min(100, Math.max(1, Number(query.get('size')) || 20))
  let pool = store.commands
  if (status) pool = pool.filter((r) => r.status === status)
  if (sceneCode) pool = pool.filter((r) => r.scene_code === sceneCode)
  const sorted = [...pool].sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : b.id - a.id))
  const out: Page<CommandItem> = {
    items: sorted.slice((page - 1) * size, page * size).map(toListItem),
    total: sorted.length,
    page,
    size,
  }
  return ok(out)
}

function handleDetail(claims: MockClaims, pk: number): MockResult {
  const perms = effectivePerms(claims)
  if (!perms.has('command:confirm')) return fail(403, 40301, T.forbidden)
  const row = store.commands.find((r) => r.id === pk)
  if (!row) return fail(404, 40401, T.not_found)
  const detail: CommandDetail = {
    ...toListItem(row),
    session_id: row.session_id,
    confirm_at: row.confirm_at,
    executed_at: row.executed_at,
    // draft.preview 与后端同构（对象；types 封盘标注 string，守卫渲染，偏差已上报）
    draft: { params: row.params, preview: row.preview as unknown as string },
    result: row.result,
    audit_trail: [],
  }
  return ok(detail)
}

function handleConfirm(claims: MockClaims, pk: number, init: MockInit): MockResult {
  const perms = effectivePerms(claims)
  if (!perms.has('command:confirm')) return fail(403, 40301, T.forbidden)
  const row = store.commands.find((r) => r.id === pk)
  if (!row) return fail(404, 40401, T.not_found)
  const token = (init.body as { confirm_token?: unknown } | null)?.confirm_token
  const tokenFail = checkToken(row, typeof token === 'string' ? token : null)
  if (tokenFail) return tokenFail
  if (row.created_by !== claims.sub) return fail(403, 40301, T.only_creator_confirm)
  // 幂等重放：已 executed/failed 直返首次结果（不重放执行，D10-24）
  if (row.status === 'executed' || row.status === 'failed') {
    const out: CommandConfirmOut = { status: row.status, result: row.result }
    return ok(out)
  }
  if (row.status === 'cancelled') return fail(409, 40901, T.already_cancelled)
  if (isStale(row)) {
    markExpired(row)
    return fail(409, 40901, T.already_cancelled)
  }
  if (row.scene_code !== seed.scene.code) return fail(400, 40001, T.scene_unknown)
  // CAS draft → confirmed → 执行（mock 单线程语义，直接置终态）
  row.status = 'executed'
  row.confirm_by = claims.sub
  row.confirm_at = new Date().toISOString()
  row.executed_at = row.confirm_at
  row.result = {
    id: row.id,
    work_order_no: row.params.work_order_no,
    qty: row.params.qty,
    remark: row.params.remark ?? null,
  }
  persist()
  const out: CommandConfirmOut = { status: 'executed', result: row.result }
  return ok(out)
}

function handleCancel(claims: MockClaims, pk: number, init: MockInit): MockResult {
  const perms = effectivePerms(claims)
  if (!perms.has('command:confirm')) return fail(403, 40301, T.forbidden)
  const row = store.commands.find((r) => r.id === pk)
  if (!row) return fail(404, 40401, T.not_found)
  const token = (init.body as { confirm_token?: unknown } | null)?.confirm_token
  const tokenFail = checkToken(row, typeof token === 'string' ? token : null)
  if (tokenFail) return tokenFail
  if (row.created_by !== claims.sub) return fail(403, 40301, T.only_creator_cancel)
  if (row.status === 'cancelled') {
    const out: CommandCancelOut = { status: 'cancelled' }
    return ok(out) // 幂等
  }
  if (row.status === 'executed' || row.status === 'failed') return fail(409, 40901, T.already_executed)
  if (isStale(row)) {
    markExpired(row)
    const out: CommandCancelOut = { status: 'cancelled' }
    return ok(out) // 超期 draft 取消=归约成功（镜像 backend on_cancel 归约口径）
  }
  row.status = 'cancelled'
  persist()
  const out: CommandCancelOut = { status: 'cancelled' }
  return ok(out)
}

/** PUT /chat/messages/{mid}/command-receipt：回执就地更新（闸=agent:chat，契约 §7.12 口径） */
function handleReceipt(claims: MockClaims, messageId: number): MockResult {
  const perms = effectivePerms(claims)
  if (!perms.has('agent:chat')) return fail(403, 40301, T.forbidden)
  const card = store.cards.find((c) => c.message_id === messageId)
  if (!card) return fail(404, 40401, T.msg_not_found)
  if (card.user_id !== claims.sub) return fail(404, 40401, T.msg_not_found)
  const row = store.commands.find((r) => r.id === card.command_pk)
  if (!row || row.created_by !== claims.sub) return fail(404, 40401, T.msg_not_found)
  if (row.status === 'draft' && isStale(row)) markExpired(row)
  if (row.status !== 'executed' && row.status !== 'failed' && row.status !== 'cancelled') {
    return fail(409, 40901, T.not_finished)
  }
  // D10-17：终态剥离票据（用后作废）+ 合并终态 status/result；幂等重 PUT 同结果
  const content: ConfirmMessageContent = { ...card.content }
  delete (content as { confirm_token?: string }).confirm_token
  content.status = row.status
  content.result = row.result
  card.content = content
  persist()
  return ok({ id: card.message_id, session_id: card.session_id, content })
}

export function handleIter10Command(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  const mReceipt = purePath.match(/^\/chat\/messages\/(\d+)\/command-receipt$/)
  if (mReceipt) {
    if (method !== 'PUT') return null
    const claims = requireAuth(init)
    if (isMockResult(claims)) return claims
    return handleReceipt(claims, Number(mReceipt[1]))
  }
  if (purePath === '/commands') {
    if (method !== 'GET') return null
    const claims = requireAuth(init)
    if (isMockResult(claims)) return claims
    return handleList(claims, query)
  }
  const mCmd = purePath.match(/^\/commands\/(\d+)(\/confirm|\/cancel)?$/)
  if (mCmd) {
    const pk = Number(mCmd[1])
    const sub = mCmd[2] ?? ''
    const claims = requireAuth(init)
    if (isMockResult(claims)) return claims
    if (method === 'GET' && sub === '') return handleDetail(claims, pk)
    if (method === 'POST' && sub === '/confirm') return handleConfirm(claims, pk, init)
    if (method === 'POST' && sub === '/cancel') return handleCancel(claims, pk, init)
    return null
  }
  return null
}
