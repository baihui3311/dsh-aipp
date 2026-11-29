/**
 * 迭代 10 mock 模块：组织树（契约 §7.2，T18 实装；数据与 009 种子 ⑦ 口径对齐）。
 * 覆盖路由：GET /orgs/tree、POST /orgs、PUT /orgs/{id}、PUT /orgs/{id}/move、
 * PUT /orgs/{id}/status、DELETE /orgs/{id}、GET /orgs/{id}/users、GET /orgs/options。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 *
 * 自包含说明（封盘资产零改动铁律下的边界设计）：
 * - token 自解析（mock JWT 无签名 b64url JSON，与 index.ts signToken 同构）；
 * - 权限校验=持有目标权限点 或 角色含 r_admin（009 种子 ②「r_admin 固定持有全部权限点，
 *   新点自动覆盖」的 mock 镜像——封盘 catalog-seed.json 未含迭代 10 新点，角色兜底保真）；
 * - 用户花名册只读引用 admin-seed.json；挂接关系（user→dept）由本模块 Map 维护
 *   （封盘 index.ts 用户接口不持久 dept_id，api/org.ts assignUserDept 经 mockMirrorUserDept 镜像写入）。
 */
import type { MockInit, MockResult } from './index'
import type { OrgNode, OrgOption, OrgStatus, OrgUserItem } from '../../types'
import orgSeed from './data/iter10-org-seed.json'
import adminSeed from './data/admin-seed.json'

// ---------- 信封助手（与 index.ts 同构；封盘文件不可复用其私有函数） ----------
function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(httpStatus: number, code: number, message: string, data: unknown = null): MockResult {
  return { status: httpStatus, body: { code, message, data } }
}

// ---------- token 自解析与权限闸 ----------
interface MockClaims {
  sub: number
  roles?: string[]
  perms?: string[]
}

function parseClaims(token: string | null | undefined): MockClaims | null {
  if (!token) return null
  try {
    const parts = token.split('.')
    if (parts.length !== 3) return null
    const b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/')
    const bin = atob(b64)
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0))
    return JSON.parse(new TextDecoder().decode(bytes)) as MockClaims
  } catch {
    return null
  }
}

/** 权限闸：通过返回 null；否则返回 40102/40301。模块名文案由调用方种子提供。 */
export function iter10RequirePerm(
  init: MockInit,
  perm: string,
  texts: { forbidden_prefix: string; forbidden_suffix: string; module_name: string },
): MockResult | null {
  const claims = parseClaims(init.accessToken)
  if (!claims) return fail(401, 40102, '令牌无效或已过期')
  const perms = claims.perms ?? []
  const roles = claims.roles ?? []
  if (perms.includes(perm) || roles.includes('r_admin')) return null
  return fail(403, 40301, `${texts.forbidden_prefix}${texts.module_name}${texts.forbidden_suffix}`)
}

// ---------- 模块状态 ----------
interface MockDept {
  id: number
  parent_id: number | null
  code: string
  name: string
  sort: number
  leader_user_id: number | null
  status: OrgStatus
  /** 042 三级组织（1=集团 2=公司 3=部门；存量 mock 树由深度推导） */
  level?: number
}

interface RosterUser {
  id: number
  username: string
  name: string
  status: string
}

const t = orgSeed.texts
const mockDepts: MockDept[] = orgSeed.depts.map((d) => ({ ...d, status: d.status as OrgStatus }))
let mockDeptIdSeq = 100
/** 挂接关系（009 ⑦ 初始零挂接）；值=deptId */
const mockUserDept = new Map<number, number>()
const roster: RosterUser[] = adminSeed.users.map((u) => ({
  id: u.id,
  username: u.username,
  name: u.name,
  status: u.status,
}))

function findDept(id: number): MockDept | MockResult {
  const d = mockDepts.find((x) => x.id === id)
  if (!d) return fail(404, 40401, t.not_found)
  return d
}

function isMockResult(x: unknown): x is MockResult {
  return typeof x === 'object' && x !== null && 'status' in x && 'body' in x
}

function userCountOf(deptId: number): number {
  // 与后端 _user_counts 同口径：仅计 active 用户
  let n = 0
  mockUserDept.forEach((deptIdOfUser, userId) => {
    if (deptIdOfUser !== deptId) return
    const u = roster.find((x) => x.id === userId)
    if (u && u.status === 'active') n += 1
  })
  return n
}

function depthOf(d: MockDept): number {
  let depth = 1
  let cursor: number | null = d.parent_id
  const byId = new Map(mockDepts.map((x) => [x.id, x]))
  while (cursor !== null && byId.has(cursor)) {
    depth += 1
    cursor = byId.get(cursor)!.parent_id
  }
  return depth
}

function toNode(d: MockDept): OrgNode {
  return {
    id: d.id,
    parent_id: d.parent_id,
    code: d.code,
    name: d.name,
    sort: d.sort,
    status: d.status,
    leader_user_id: d.leader_user_id,
    level: d.level ?? Math.min(depthOf(d), 3),
    user_count: userCountOf(d.id),
    children: [],
  }
}

function buildTree(): OrgNode[] {
  const nodes = new Map<number, OrgNode>()
  const sorted = [...mockDepts].sort((a, b) => a.sort - b.sort || a.id - b.id)
  for (const d of sorted) nodes.set(d.id, toNode(d))
  const roots: OrgNode[] = []
  for (const d of sorted) {
    const node = nodes.get(d.id)!
    if (d.parent_id !== null && nodes.has(d.parent_id)) {
      nodes.get(d.parent_id)!.children.push(node)
    } else {
      roots.push(node)
    }
  }
  return roots
}

// ---------- 跨模块导出（iter10_scope  dept 候选/校验；api/org.ts 挂接镜像） ----------

/** dept 类型范围候选与校验素材：仅 active 部门（与后端 list_options/scope-options 同口径） */
export function mockActiveDeptOptions(): OrgOption[] {
  return mockDepts
    .filter((d) => d.status === 'active')
    .sort((a, b) => a.sort - b.sort || a.id - b.id)
    .map((d) => ({ id: d.id, name: d.name, parent_id: d.parent_id, level: d.level ?? Math.min(depthOf(d), 3) }))
}

export function mockDeptActiveExists(id: number): boolean {
  return mockDepts.some((d) => d.id === id && d.status === 'active')
}

/** 用户→部门覆盖表（mock 侧挂接真源；UsersView 部门列与候选计算消费） */
export function mockDeptOverlay(): Record<number, number | null> {
  const out: Record<number, number | null> = {}
  for (const u of roster) out[u.id] = mockUserDept.get(u.id) ?? null
  return out
}

/**
 * 挂接镜像写入（api/org.ts assignUserDept 在 mock 模式调用；deptId=null=移出）。
 * 校验与后端 user_service 同口径：dept 须存在且 active；失败返回错误描述（不抛，避免 mock 环依赖）。
 */
export function mockMirrorUserDept(
  userId: number,
  deptId: number | null,
): { code: number; message: string; status: number } | null {
  if (!roster.some((u) => u.id === userId)) {
    return { code: 40401, message: t.not_found, status: 404 }
  }
  if (deptId === null) {
    mockUserDept.delete(userId)
    return null
  }
  if (!mockDeptActiveExists(deptId)) {
    return { code: 40001, message: t.dept_invalid, status: 400 }
  }
  mockUserDept.set(userId, deptId)
  return null
}

// ---------- 路由处理器 ----------
function handleTree(init: MockInit): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  return ok(buildTree())
}

function handleOptions(init: MockInit): MockResult {
  const denied = iter10RequirePerm(init, 'user:manage', t)
  if (denied) return denied
  return ok(mockActiveDeptOptions())
}

function handleCreate(init: MockInit): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const p = (init.body ?? {}) as Record<string, unknown>
  const code = typeof p.code === 'string' ? p.code.trim() : ''
  const name = typeof p.name === 'string' ? p.name.trim() : ''
  const sort = typeof p.sort === 'number' && Number.isInteger(p.sort) && p.sort >= 0 ? p.sort : 0
  const parentId = typeof p.parent_id === 'number' ? p.parent_id : null
  const leaderId = typeof p.leader_user_id === 'number' ? p.leader_user_id : null
  if (code.length < 1 || code.length > 50 || name.length < 1 || name.length > 100) {
    return fail(400, 40001, t.bad_request)
  }
  if (parentId !== null && !mockDepts.some((d) => d.id === parentId)) {
    return fail(404, 40401, t.not_found)
  }
  if (mockDepts.some((d) => d.code === code)) {
    return fail(409, 40901, t.code_taken)
  }
  mockDeptIdSeq += 1
  const dept: MockDept = {
    id: mockDeptIdSeq,
    parent_id: parentId,
    code,
    name,
    sort,
    leader_user_id: leaderId,
    status: 'active',
  }
  mockDepts.push(dept)
  return ok(toNode(dept))
}

function handleUpdate(init: MockInit, id: number): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const dept = findDept(id)
  if (isMockResult(dept)) return dept
  const p = (init.body ?? {}) as Record<string, unknown>
  const nextCode = typeof p.code === 'string' ? p.code.trim() : ''
  if (nextCode !== '' && nextCode !== dept.code) {
    if (mockDepts.some((d) => d.id !== id && d.code === nextCode)) {
      return fail(409, 40901, t.code_taken)
    }
    dept.code = nextCode
  }
  if (typeof p.name === 'string' && p.name.trim() !== '') dept.name = p.name.trim()
  if (typeof p.sort === 'number' && Number.isInteger(p.sort) && p.sort >= 0) dept.sort = p.sort
  if (p.leader_user_id === null || typeof p.leader_user_id === 'number') {
    dept.leader_user_id = p.leader_user_id as number | null
  }
  return ok(toNode(dept))
}

function handleMove(init: MockInit, id: number): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const dept = findDept(id)
  if (isMockResult(dept)) return dept
  const p = (init.body ?? {}) as Record<string, unknown>
  const newParentId = typeof p.new_parent_id === 'number' ? p.new_parent_id : null
  if (newParentId !== null && !mockDepts.some((d) => d.id === newParentId)) {
    return fail(404, 40401, t.not_found)
  }
  // 成环检测：沿 new_parent 祖先链上溯，命中自身 → 40001；visited 防脏数据死循环
  const visited = new Set<number>()
  let cursor = newParentId
  while (cursor !== null) {
    if (cursor === id) return fail(400, 40001, t.move_cycle)
    if (visited.has(cursor)) break
    visited.add(cursor)
    cursor = mockDepts.find((d) => d.id === cursor)?.parent_id ?? null
  }
  dept.parent_id = newParentId
  return ok(toNode(dept))
}

function handleStatus(init: MockInit, id: number): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const dept = findDept(id)
  if (isMockResult(dept)) return dept
  const p = (init.body ?? {}) as Record<string, unknown>
  if (p.status !== 'active' && p.status !== 'disabled') {
    return fail(400, 40001, t.bad_request)
  }
  dept.status = p.status
  return ok(toNode(dept))
}

function handleDelete(init: MockInit, id: number): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const dept = findDept(id)
  if (isMockResult(dept)) return dept
  const childrenCount = mockDepts.filter((d) => d.parent_id === id).length
  if (childrenCount > 0) {
    return fail(
      400,
      40001,
      `${t.delete_has_children_prefix}${childrenCount}${t.delete_has_children_suffix}`,
      { children_count: childrenCount },
    )
  }
  const userCount = userCountOf(id)
  if (userCount > 0) {
    return fail(400, 40001, `${t.delete_has_users_prefix}${userCount}${t.delete_has_users_suffix}`, {
      user_count: userCount,
    })
  }
  mockDepts.splice(mockDepts.indexOf(dept), 1)
  mockUserDept.forEach((deptIdOfUser, userId) => {
    if (deptIdOfUser === id) mockUserDept.delete(userId)
  })
  return ok({ deleted: true })
}

function handleDeptUsers(init: MockInit, id: number): MockResult {
  const denied = iter10RequirePerm(init, 'org:manage', t)
  if (denied) return denied
  const dept = findDept(id)
  if (isMockResult(dept)) return dept
  const items: OrgUserItem[] = roster
    .filter((u) => mockUserDept.get(u.id) === id)
    .sort((a, b) => a.id - b.id)
    .map((u) => ({ id: u.id, username: u.username, name: u.name, status: u.status }))
  return ok(items)
}

// ---------- 分发入口 ----------
export function handleIter10Org(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  if (method === 'GET' && purePath === '/orgs/tree') return handleTree(init)
  if (method === 'GET' && purePath === '/orgs/options') return handleOptions(init)
  if (method === 'POST' && purePath === '/orgs') return handleCreate(init)
  const m = purePath.match(/^\/orgs\/(\d+)(\/move|\/status|\/users)?$/)
  if (!m) return null
  const id = Number(m[1])
  const sub = m[2] ?? ''
  if (method === 'PUT' && sub === '') return handleUpdate(init, id)
  if (method === 'PUT' && sub === '/move') return handleMove(init, id)
  if (method === 'PUT' && sub === '/status') return handleStatus(init, id)
  if (method === 'DELETE' && sub === '') return handleDelete(init, id)
  if (method === 'GET' && sub === '/users') return handleDeptUsers(init, id)
  return null
}
