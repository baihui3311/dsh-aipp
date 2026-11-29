/**
 * 迭代 10 mock 模块：API 密钥（契约 §7.8，实现归 T22；数据与 009 种子口径对齐）。
 * 覆盖路由：GET /api-keys、POST /api-keys、POST /api-keys/{id}/revoke。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——自解析 mock JWT payload，
 * 有效权限 = token perms ∪ iter10-apikey-seed.json role_grants（同 iter10_skill/iter10_command 先例）。
 * D10-19 红线：明文仅签发响应一次返回（api_key 字段）；模块内不落 key_hash、任何列表/吊销
 * 输出行零 api_key/key_hash 字段（T22 验收断言点：自检脚本断言 list 载荷无明文且无该两键）。
 */
import type { ApiKeyCreatedOut, ApiKeyItem, ApiKeyStatus } from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-apikey-seed.json'

const T = seed.texts
const ROLE_GRANTS = seed.role_grants as Record<string, string[]>
const KNOWN_PERMISSIONS = new Set<string>(seed.known_permissions)

interface ApiKeyRow {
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

const rows: ApiKeyRow[] = (seed.seed_keys as ApiKeyRow[]).map((r) => ({ ...r, scope: [...r.scope] }))
let idSeq = 100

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

/** 有效权限 = token perms ∪ 角色授权（009 ②③ 镜像：r_admin 持 apikey:manage） */
function effectivePerms(claims: MockClaims): Set<string> {
  const perms = new Set(claims.perms ?? [])
  for (const role of claims.roles ?? []) {
    for (const p of ROLE_GRANTS[role] ?? []) perms.add(p)
  }
  return perms
}

function toItem(row: ApiKeyRow): ApiKeyItem {
  // 契约 §7.8 字段全集；哈希/明文零回显（本函数是模块内唯一出行点，字段枚举即防线）
  return {
    id: row.id,
    name: row.name,
    key_prefix: row.key_prefix,
    scope: [...row.scope],
    expire_at: row.expire_at,
    status: row.status,
    last_used_at: row.last_used_at,
    call_count: row.call_count,
    created_at: row.created_at,
  }
}

/** 明文生成（m10ak_ + 43 字符 urlsafe，镜像 backend apikey_service KEY_PREFIX+token_urlsafe(32)；仅签发响应出现一次） */
function genPlaintext(): string {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
  let s = ''
  for (let i = 0; i < 43; i += 1) s += alphabet[Math.floor(Math.random() * alphabet.length)]
  return `m10ak_${s}`
}

export function handleIter10Apikey(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  if (purePath !== '/api-keys' && !purePath.startsWith('/api-keys/')) return null
  const claims = requireAuth(init)
  if (isMockResult(claims)) return claims
  const perms = effectivePerms(claims)
  if (!perms.has('apikey:manage')) return fail(403, 40301, T.forbidden)

  // GET /api-keys：列表（本租户全量，契约无分页）
  if (method === 'GET' && purePath === '/api-keys') {
    return ok(rows.map(toItem))
  }

  // POST /api-keys：签发（scope 双闸：存在性 + ⊆创建人实时权限；重名 40901）
  if (method === 'POST' && purePath === '/api-keys') {
    const p = (init.body ?? {}) as Record<string, unknown>
    const name = typeof p.name === 'string' ? p.name.trim() : ''
    const scope = Array.isArray(p.scope) ? (p.scope as unknown[]).filter((x): x is string => typeof x === 'string') : []
    if (name.length < 1 || name.length > 100) return fail(400, 40001, T.bad_request)
    const dedupScope = [...new Set(scope)]
    const unknown = dedupScope.filter((c) => !KNOWN_PERMISSIONS.has(c))
    if (unknown.length > 0) return fail(400, 40001, `${T.scope_unknown_prefix}${unknown.join(', ')}`)
    const overgrant = dedupScope.filter((c) => !perms.has(c))
    if (overgrant.length > 0) return fail(400, 40001, `${T.scope_overgrant_prefix}${overgrant.join(', ')}`)
    if (rows.some((r) => r.name === name)) return fail(409, 40901, T.name_taken)
    const expireAt = typeof p.expire_at === 'string' && p.expire_at !== '' ? p.expire_at : null
    const plaintext = genPlaintext()
    idSeq += 1
    const row: ApiKeyRow = {
      id: idSeq,
      name,
      key_prefix: plaintext.slice(0, 12),
      scope: dedupScope,
      expire_at: expireAt,
      status: 'active',
      last_used_at: null,
      call_count: 0,
      created_at: new Date().toISOString(),
    }
    rows.push(row)
    // 明文随响应返回唯一一次，模块内零持久化（row 仅留 prefix）
    const out: ApiKeyCreatedOut = { id: row.id, api_key: plaintext }
    return ok(out)
  }

  // POST /api-keys/{id}/revoke：吊销（幂等——已吊销直返现态；40401 不暴露存在性）
  const mRevoke = purePath.match(/^\/api-keys\/(\d+)\/revoke$/)
  if (method === 'POST' && mRevoke) {
    const row = rows.find((r) => r.id === Number(mRevoke[1]))
    if (!row) return fail(404, 40401, T.not_found)
    row.status = 'revoked'
    return ok(toItem(row))
  }

  return null
}
