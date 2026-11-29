/**
 * 迭代 10 mock 模块：专家（契约 §7.10/§7.12，T22 对话半+管理半；数据与 009 种子口径对齐）。
 * 覆盖路由：GET /experts/options（对话专家选择器，闸=agent:chat，仅 active 出候选）、
 * GET /experts、POST /experts、PUT /experts/{id}、DELETE /experts/{id}（管理挂 expert:manage）。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——自解析 mock JWT payload，
 * 有效权限 = token perms ∪ iter10-expert-seed.json role_grants（同 iter10_skill/iter10_command 先例）。
 * 绑定注册表（镜像 backend chat_service 3.55/4b，D10-22）：
 * - payload 显式传 > 会话持久值（session_id=0 占位=新会话待回填，done 后归并，T20 卡片同口径）
 * - 不存在/已停用 → 40001（流前闸，与 backend _load_active_expert 同文案）；显式传异值=切换；
 *   契约无解绑语义（payload null=继承非解绑）——绑定一经落库只能切换不能清除
 * - localStorage 持久化（key m10_mock_iter10_experts）：F5 后绑定可回放；node 仿真降级内存态
 * 管理半（本棒追加）：列表 keyword 模糊 code/name；POST/PUT 返回 detail（persona 等编辑字段回显，
 * 镜像 backend _expert_detail_out）；code 创建后锁定（PUT 传异值 40001，同值幂等容忍）；
 * skill_ids 存在性按 seed skills_registry 校验（40001）；删除物理移除行。
 */
import type { MockInit, MockResult } from './index'
import type { ExpertItem, ExpertOption, ExpertPersona, ExpertStatus } from '../../types'
import seed from './data/iter10-expert-seed.json'

const T = seed.texts
const LS_KEY = 'm10_mock_iter10_experts'
const CODE_RE = /^[a-z0-9][a-z0-9-]{1,49}$/

interface SkillRegEntry {
  id: number
  code: string
  name: string
}

interface ExpertRow {
  id: number
  code: string
  name: string
  status: ExpertStatus
  persona: ExpertPersona
  system_prompt: string
  skill_ids: number[]
  kb_base_id: number | null
  model_name: string | null
  model_params: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

/** 会话专家绑定行（session_id=0=新会话待回填；user_id 隔离他人会话） */
interface BindRow {
  session_id: number
  user_id: number
  expert_id: number
}

interface StoreShape {
  sessions: BindRow[]
}

const store: StoreShape = load()

function load(): StoreShape {
  if (typeof window === 'undefined') return { sessions: [] }
  try {
    const raw = window.localStorage.getItem(LS_KEY)
    if (raw === null) return { sessions: [] }
    const parsed = JSON.parse(raw) as StoreShape
    if (!Array.isArray(parsed.sessions)) return { sessions: [] }
    return parsed
  } catch {
    // 损坏即回落空注册表（mock 演示数据可弃）
    return { sessions: [] }
  }
}

function persist(): void {
  if (typeof window === 'undefined') return
  try {
    window.localStorage.setItem(LS_KEY, JSON.stringify(store))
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

// ---------- 自包含 JWT 解析（mock/index.ts 鉴权助手未导出，模块内自校验，同 iter10_command 口径） ----------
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

/** 有效权限 = token perms ∪ 角色授权（009 ②③ 镜像：r_admin 持 expert:manage） */
function effectivePerms(claims: MockClaims): Set<string> {
  const perms = new Set(claims.perms ?? [])
  const grants = seed.role_grants as Record<string, string[]>
  for (const role of claims.roles ?? []) {
    for (const p of grants[role] ?? []) perms.add(p)
  }
  return perms
}

const SKILL_REGISTRY = seed.skills_registry as SkillRegEntry[]
const EXPERTS: ExpertRow[] = (seed.experts as ExpertRow[]).map((r) => ({
  ...r,
  persona: { ...r.persona },
  skill_ids: [...r.skill_ids],
  model_params: r.model_params === null ? null : { ...r.model_params },
}))
let idSeq = 100

function activeExpertById(id: number): ExpertRow | MockResult {
  const row = EXPERTS.find((e) => e.id === id)
  if (!row) return fail(400, 40001, T.expert_not_found)
  if (row.status !== 'active') return fail(400, 40001, T.expert_disabled)
  return row
}

// ---------- 对话绑定（mock SSE 用；契约无公开绑定 API——本组函数非路由，供 chat.ts 调用） ----------
/**
 * mock 专家绑定解析（镜像 backend 3.55+4b）：闸=agent:chat；payload 显式传 > 会话持久值。
 * 返回生效专家（本轮 chip/在场提示素材）；未绑定且无显式传 → null；校验失败 → MockResult（40001/40102/40301）。
 * 显式传且与持久值不同 → 更新注册表（切换）；null → 继承不动（契约无解绑语义）。
 */
export function mockResolveExpertBind(
  accessToken: string | null,
  sessionId: number,
  expertId: number | null | undefined,
): ExpertOption | MockResult | null {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return claims
  const perms = effectivePerms(claims)
  if (!perms.has('agent:chat')) return fail(403, 40301, T.forbidden)
  // session_id 精确匹配：新会话调用方传 0 命中待回填占位行；既有会话不吸入他处遗留 0 行
  const persisted = store.sessions.find(
    (s) => s.user_id === claims.sub && s.session_id === sessionId,
  )
  const effective = expertId ?? persisted?.expert_id ?? null
  if (effective === null) return null
  const row = activeExpertById(effective)
  if (isMockResult(row)) return row
  if (expertId != null && persisted?.expert_id !== expertId) {
    // 显式传异值=绑定/切换（首绑审计 expert.bind 为后端语义，mock 无审计面，不镜像）
    if (persisted) {
      persisted.expert_id = expertId
    } else {
      store.sessions.push({ session_id: sessionId, user_id: claims.sub, expert_id: expertId })
    }
    persist()
  }
  return { id: row.id, code: row.code, name: row.name }
}

/** mock 回放素材：该用户名下会话的绑定专家（chat.ts openSession 合并用；F5 后自 localStorage 恢复） */
export function mockExpertForReplay(accessToken: string | null, sessionId: number): ExpertOption | null {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return null
  const row = store.sessions.find((s) => s.user_id === claims.sub && s.session_id === sessionId)
  if (!row) return null
  const expert = EXPERTS.find((e) => e.id === row.expert_id)
  if (!expert) return null
  return { id: expert.id, code: expert.code, name: expert.name }
}

/** mock 绑定会话回填（新会话 done 后调用，把 session_id=0 的绑定归并到真实会话；T20 卡片回填同口径） */
export function mockBindExpertToSession(accessToken: string | null, sessionId: number): void {
  const claims = requireAuth({ accessToken })
  if (isMockResult(claims)) return
  let touched = false
  for (const s of store.sessions) {
    if (s.user_id === claims.sub && s.session_id === 0) {
      s.session_id = sessionId
      touched = true
    }
  }
  if (touched) persist()
}

// ---------- 管理半：出行与校验（镜像 backend expert_service） ----------
function skillsOf(row: ExpertRow): Array<{ id: number; code: string; name: string }> {
  return row.skill_ids
    .map((id) => SKILL_REGISTRY.find((s) => s.id === id))
    .filter((s): s is SkillRegEntry => s !== undefined)
    .map((s) => ({ id: s.id, code: s.code, name: s.name }))
}

/** 列表元素（契约 §7.10 items 结构：摘要字段，无 persona/system_prompt/model_params） */
function toItem(row: ExpertRow): ExpertItem {
  return {
    id: row.id,
    code: row.code,
    name: row.name,
    status: row.status,
    skills: skillsOf(row) as unknown as string[],
    kb_base_id: row.kb_base_id,
    model_name: row.model_name,
  }
}

/** POST/PUT 出参（镜像 backend _expert_detail_out：列表字段 + 可编辑字段回显） */
function toDetail(row: ExpertRow): Record<string, unknown> {
  return {
    ...toItem(row),
    persona: { ...row.persona },
    system_prompt: row.system_prompt,
    model_params: row.model_params === null ? null : { ...row.model_params },
    created_at: row.created_at,
    updated_at: row.updated_at,
  }
}

/** persona 三段必填校验（40001；镜像 backend schema 层 ExpertPersonaIn） */
function validPersona(p: unknown): p is ExpertPersona {
  if (typeof p !== 'object' || p === null) return false
  const x = p as Record<string, unknown>
  return (
    typeof x.role === 'string' && x.role.trim() !== '' &&
    typeof x.tone === 'string' && x.tone.trim() !== '' &&
    typeof x.boundary === 'string' && x.boundary.trim() !== ''
  )
}

/** skill_ids 存在性校验（按 seed skills_registry；未知 id 列表或 null=通过） */
function unknownSkillIds(ids: unknown[]): number[] {
  return ids.filter((x): x is number => typeof x === 'number' && !SKILL_REGISTRY.some((s) => s.id === x))
}

function parseManage(init: MockInit): { claims: MockClaims } | MockResult {
  const claims = requireAuth(init)
  if (isMockResult(claims)) return claims
  const perms = effectivePerms(claims)
  if (!perms.has('expert:manage')) return fail(403, 40301, T.forbidden_manage)
  return { claims }
}

function handleList(query: URLSearchParams): MockResult {
  const keyword = (query.get('keyword') ?? '').trim().toLowerCase()
  const rows = keyword === ''
    ? EXPERTS
    : EXPERTS.filter(
        (e) => e.code.toLowerCase().includes(keyword) || e.name.toLowerCase().includes(keyword),
      )
  return ok(rows.map(toItem))
}

function handleCreate(body: unknown): MockResult {
  const p = (body ?? {}) as Record<string, unknown>
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  if (!CODE_RE.test(code) || name.length < 1 || name.length > 100) {
    return fail(400, 40001, T.bad_request)
  }
  if (!validPersona(p.persona)) return fail(400, 40001, T.persona_required)
  const systemPrompt = typeof p.system_prompt === 'string' ? p.system_prompt : ''
  if (systemPrompt.trim() === '') return fail(400, 40001, T.bad_request)
  const skillIds = Array.isArray(p.skill_ids) ? p.skill_ids : []
  const unknown = unknownSkillIds(skillIds)
  if (unknown.length > 0) return fail(400, 40001, `${T.skill_unknown_prefix}${unknown.join(', ')}`)
  if (EXPERTS.some((e) => e.code === code)) return fail(409, 40901, T.code_taken)
  idSeq += 1
  const now = new Date().toISOString()
  const row: ExpertRow = {
    id: idSeq,
    code,
    name,
    status: 'active',
    persona: { ...(p.persona as ExpertPersona) },
    system_prompt: systemPrompt,
    skill_ids: skillIds.filter((x): x is number => typeof x === 'number'),
    kb_base_id: typeof p.kb_base_id === 'number' ? p.kb_base_id : null,
    model_name: typeof p.model_name === 'string' && p.model_name !== '' ? p.model_name : null,
    model_params:
      typeof p.model_params === 'object' && p.model_params !== null
        ? { ...(p.model_params as Record<string, unknown>) }
        : null,
    created_at: now,
    updated_at: now,
  }
  EXPERTS.push(row)
  return ok(toDetail(row))
}

function handleUpdate(id: number, body: unknown): MockResult {
  const row = EXPERTS.find((e) => e.id === id)
  if (!row) return fail(404, 40401, T.not_found)
  const p = (body ?? {}) as Record<string, unknown>
  // code 创建后锁定：传异值 → 40001；同值视为无操作字段（幂等全量表单容忍，镜像 backend）
  if (typeof p.code === 'string' && p.code !== row.code) {
    return fail(400, 40001, T.code_locked)
  }
  if (typeof p.name === 'string') {
    if (p.name.trim() === '') return fail(400, 40001, T.bad_request)
    row.name = p.name.trim()
  }
  if (p.persona !== undefined && p.persona !== null) {
    if (!validPersona(p.persona)) return fail(400, 40001, T.persona_required)
    row.persona = { ...(p.persona as ExpertPersona) }
  }
  if (typeof p.system_prompt === 'string') {
    if (p.system_prompt.trim() === '') return fail(400, 40001, T.bad_request)
    row.system_prompt = p.system_prompt
  }
  if (Array.isArray(p.skill_ids)) {
    const unknown = unknownSkillIds(p.skill_ids)
    if (unknown.length > 0) return fail(400, 40001, `${T.skill_unknown_prefix}${unknown.join(', ')}`)
    row.skill_ids = p.skill_ids.filter((x): x is number => typeof x === 'number')
  }
  if (p.kb_base_id !== undefined) {
    row.kb_base_id = typeof p.kb_base_id === 'number' ? p.kb_base_id : null
  }
  if (p.model_name !== undefined) {
    row.model_name = typeof p.model_name === 'string' && p.model_name !== '' ? p.model_name : null
  }
  if (p.model_params !== undefined) {
    row.model_params =
      typeof p.model_params === 'object' && p.model_params !== null
        ? { ...(p.model_params as Record<string, unknown>) }
        : null
  }
  if (p.status === 'active' || p.status === 'disabled') row.status = p.status
  row.updated_at = new Date().toISOString()
  return ok(toDetail(row))
}

function handleDelete(id: number): MockResult {
  const idx = EXPERTS.findIndex((e) => e.id === id)
  if (idx < 0) return fail(404, 40401, T.not_found)
  EXPERTS.splice(idx, 1)
  return ok({ deleted: true })
}

// ---------- 路由处理器 ----------
export function handleIter10Expert(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  // GET /experts/options：对话专家选择器（闸=agent:chat；仅 active 出候选，附录 B 第 5 条全量可见）
  if (method === 'GET' && purePath === '/experts/options') {
    const claims = requireAuth(init)
    if (isMockResult(claims)) return claims
    const perms = effectivePerms(claims)
    if (!perms.has('agent:chat')) return fail(403, 40301, T.forbidden)
    const out: ExpertOption[] = EXPERTS.filter((e) => e.status === 'active').map((e) => ({
      id: e.id,
      code: e.code,
      name: e.name,
    }))
    return ok(out)
  }

  // 管理端点（全挂 expert:manage）
  if (purePath === '/experts' || purePath.startsWith('/experts/')) {
    const parsed = parseManage(init)
    if (isMockResult(parsed)) return parsed
    if (method === 'GET' && purePath === '/experts') return handleList(query)
    if (method === 'POST' && purePath === '/experts') return handleCreate(init.body)
    const mRow = purePath.match(/^\/experts\/(\d+)$/)
    if (mRow) {
      const id = Number(mRow[1])
      if (method === 'PUT') return handleUpdate(id, init.body)
      if (method === 'DELETE') return handleDelete(id)
    }
  }
  return null
}
