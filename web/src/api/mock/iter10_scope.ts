/**
 * 迭代 10 mock 模块：行级数据范围（契约 §7.3，T18 实装；数据与 009 种子 ⑧⑨ 口径对齐）。
 * 覆盖路由：GET /users/{id}/data-scopes、PUT /users/{id}/data-scopes、
 * DELETE /users/{id}/data-scopes/{scope_id}、GET /datasources/{id}/scope-options?type=stock|dept。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 *
 * 口径：覆盖式绑定（同 user+ds+type 唯一，UQ_user_scope）；空数组=解绑等价 DELETE（返 {"deleted":true}）；
 * stock 值集 ⊆ 候选（009 ⑨ 实测 7 值）；dept 值集 ⊆ active 组织树（单一事实源=iter10_org 模块状态）。
 * mock 库内唯一 DS=datasource-seed erp-main(id=1)，其余 ds_id 一律 40401。
 */
import type { MockInit, MockResult } from './index'
import type { DataScopeBinding, ScopeOption, ScopeType, ScopeValue } from '../../types'
import { iter10RequirePerm, mockActiveDeptOptions, mockDeptActiveExists } from './iter10_org'
import scopeSeed from './data/iter10-scope-seed.json'
import adminSeed from './data/admin-seed.json'
import dsSeed from './data/datasource-seed.json'

const t = scopeSeed.texts
const MOCK_DS_ID: number = dsSeed.datasource.id
const MOCK_DS_CODE: string = dsSeed.datasource.code

// ---------- 信封助手 ----------
function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(httpStatus: number, code: number, message: string, data: unknown = null): MockResult {
  return { status: httpStatus, body: { code, message, data } }
}

// ---------- 模块状态 ----------
interface MockScopeRow {
  id: number
  user_id: number
  datasource_id: number
  scope_type: ScopeType
  scope_values: ScopeValue[]
  updated_at: string
}

const mockScopes: MockScopeRow[] = scopeSeed.seed_bindings.map((b) => ({
  id: b.id,
  user_id: b.user_id,
  datasource_id: b.datasource_id,
  scope_type: b.scope_type as ScopeType,
  scope_values: [...b.scope_values],
  updated_at: '2026-09-02T02:00:00.000Z',
}))
let mockScopeIdSeq = 100

function userExists(userId: number): boolean {
  return adminSeed.users.some((u) => u.id === userId)
}

function toBinding(row: MockScopeRow): DataScopeBinding {
  return {
    id: row.id,
    datasource_id: row.datasource_id,
    datasource_code: MOCK_DS_CODE,
    scope_type: row.scope_type,
    scope_values: [...row.scope_values],
    updated_at: row.updated_at,
  }
}

// ---------- 处理器 ----------
function handleList(init: MockInit, userId: number): MockResult {
  const denied = iter10RequirePerm(init, 'scope:manage', t)
  if (denied) return denied
  if (!userExists(userId)) return fail(404, 40401, t.user_not_found)
  return ok(mockScopes.filter((s) => s.user_id === userId).map(toBinding))
}

/** 值集校验（契约 §7.3：stock ⊆ 候选；dept ⊆ active 组织树）；合法返回 null */
function validateValues(scopeType: ScopeType, values: ScopeValue[]): MockResult | null {
  if (scopeType === 'stock') {
    const candidates = new Set<string>(scopeSeed.stock_candidates)
    for (const v of values) {
      if (typeof v !== 'string' || !candidates.has(v)) {
        return fail(400, 40001, `${t.bad_stock_prefix}${String(v)}`)
      }
    }
    return null
  }
  for (const v of values) {
    if (typeof v !== 'number' || !mockDeptActiveExists(v)) {
      return fail(400, 40001, `${t.bad_dept_prefix}${String(v)}`)
    }
  }
  return null
}

function handleBind(init: MockInit, userId: number): MockResult {
  const denied = iter10RequirePerm(init, 'scope:manage', t)
  if (denied) return denied
  if (!userExists(userId)) return fail(404, 40401, t.user_not_found)
  const p = (init.body ?? {}) as Record<string, unknown>
  const dsId = typeof p.datasource_id === 'number' ? p.datasource_id : null
  const scopeType = p.scope_type
  const values = Array.isArray(p.scope_values) ? (p.scope_values as ScopeValue[]) : null
  if (dsId === null || values === null || (scopeType !== 'stock' && scopeType !== 'dept')) {
    return fail(400, 40001, t.bad_type)
  }
  if (dsId !== MOCK_DS_ID) return fail(404, 40401, t.ds_not_found)
  const bad = validateValues(scopeType, values)
  if (bad) return bad
  const existing = mockScopes.find(
    (s) => s.user_id === userId && s.datasource_id === dsId && s.scope_type === scopeType,
  )
  // 空数组=解绑等价 DELETE（契约 §7.3）
  if (values.length === 0) {
    if (existing) mockScopes.splice(mockScopes.indexOf(existing), 1)
    return ok({ deleted: true })
  }
  if (existing) {
    existing.scope_values = [...values]
    existing.updated_at = new Date().toISOString()
    return ok(toBinding(existing))
  }
  mockScopeIdSeq += 1
  const row: MockScopeRow = {
    id: mockScopeIdSeq,
    user_id: userId,
    datasource_id: dsId,
    scope_type: scopeType,
    scope_values: [...values],
    updated_at: new Date().toISOString(),
  }
  mockScopes.push(row)
  return ok(toBinding(row))
}

function handleUnbind(init: MockInit, userId: number, scopeId: number): MockResult {
  const denied = iter10RequirePerm(init, 'scope:manage', t)
  if (denied) return denied
  if (!userExists(userId)) return fail(404, 40401, t.user_not_found)
  const row = mockScopes.find((s) => s.id === scopeId && s.user_id === userId)
  if (!row) return fail(404, 40401, t.binding_not_found)
  mockScopes.splice(mockScopes.indexOf(row), 1)
  return ok({ deleted: true })
}

function handleScopeOptions(init: MockInit, dsId: number, query: URLSearchParams): MockResult {
  const denied = iter10RequirePerm(init, 'scope:manage', t)
  if (denied) return denied
  if (dsId !== MOCK_DS_ID) return fail(404, 40401, t.ds_not_found)
  const type = query.get('type')
  if (type === 'stock') {
    const values: ScopeOption[] = scopeSeed.stock_candidates.map((v) => ({ value: v, label: v }))
    return ok({ values })
  }
  if (type === 'dept') {
    const values: ScopeOption[] = mockActiveDeptOptions().map((d) => ({ value: d.id, label: d.name }))
    return ok({ values })
  }
  return fail(400, 40001, t.bad_type)
}

// ---------- 分发入口 ----------
export function handleIter10Scope(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  const mScopes = purePath.match(/^\/users\/(\d+)\/data-scopes(?:\/(\d+))?$/)
  if (mScopes) {
    const userId = Number(mScopes[1])
    const scopeId = mScopes[2] !== undefined ? Number(mScopes[2]) : null
    if (method === 'GET' && scopeId === null) return handleList(init, userId)
    if (method === 'PUT' && scopeId === null) return handleBind(init, userId)
    if (method === 'DELETE' && scopeId !== null) return handleUnbind(init, userId, scopeId)
    return null
  }
  const mOptions = purePath.match(/^\/datasources\/(\d+)\/scope-options$/)
  if (mOptions && method === 'GET') return handleScopeOptions(init, Number(mOptions[1]), query)
  return null
}
