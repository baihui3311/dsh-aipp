/**
 * 迭代 10 mock 模块：插件（契约 §7.9，实现归 T22；数据与 009 种子口径对齐）。
 * 覆盖路由：GET /plugins、POST /plugins/upload、POST /plugins/{id}/enable、
 * POST /plugins/{id}/disable、DELETE /plugins/{id}。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——自解析 mock JWT payload，
 * 有效权限 = token perms ∪ iter10-plugin-seed.json role_grants（同 iter10_skill 先例）。
 * 生命周期镜像 backend plugin_service：upload=注册内含技能包（status=installed）；
 * enable/disable 幂等同态直返、uninstalled 不可启停 40001；uninstall 留痕不删行。
 * 对抗文件名（upload 仅收文件摘要，同 iter10_skill 先例）：notzip/badmanifest/oversize。
 */
import type { PluginItem, PluginManifest, PluginStatus, PluginUploadOut } from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-plugin-seed.json'

const T = seed.texts
const ROLE_GRANTS = seed.role_grants as Record<string, string[]>
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024 // 镜像技能上传上限口径（20MB）

interface PluginRow {
  id: number
  code: string
  name: string
  version: string
  status: PluginStatus
  contains: { skills: string[] }
  created_at: string
}

const rows: PluginRow[] = (seed.seed_plugins as PluginRow[]).map((r) => ({
  ...r,
  contains: { skills: [...r.contains.skills] },
}))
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

/** 有效权限 = token perms ∪ 角色授权（009 ②③ 镜像：r_admin 持 plugin:manage） */
function effectivePerms(claims: MockClaims): Set<string> {
  const perms = new Set(claims.perms ?? [])
  for (const role of claims.roles ?? []) {
    for (const p of ROLE_GRANTS[role] ?? []) perms.add(p)
  }
  return perms
}

function toItem(row: PluginRow): PluginItem {
  return {
    id: row.id,
    code: row.code,
    name: row.name,
    version: row.version,
    status: row.status,
    contains: { skills: [...row.contains.skills] },
    created_at: row.created_at,
  }
}

function handleUpload(body: unknown): MockResult {
  const p = (body ?? {}) as { file_name?: unknown; file_size_bytes?: unknown }
  const fileName = typeof p.file_name === 'string' ? p.file_name : ''
  const fileSize = typeof p.file_size_bytes === 'number' ? p.file_size_bytes : 0
  // 对抗文件名三态（同 iter10_skill 先例）：扩展名 / 超量 / manifest 缺项
  if (!fileName.toLowerCase().endsWith('.zip')) return fail(400, 40001, T.not_zip)
  if (fileSize > UPLOAD_MAX_BYTES || fileName.includes('oversize')) return fail(400, 40001, T.too_large)
  if (fileName.includes('badmanifest')) return fail(400, 40001, T.manifest_invalid)
  const base = fileName.replace(/\.zip$/i, '')
  const code = base.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '') || 'demo-plugin'
  const version = seed.demo_upload.version
  // 同 code+version 重复安装 40901（已卸载行允许重装，镜像 backend）
  const existing = rows.find((r) => r.code === code && r.version === version)
  if (existing && existing.status !== 'uninstalled') {
    return fail(409, 40901, `${T.duplicate_prefix}${code} ${version}`)
  }
  const manifest: PluginManifest = {
    name: seed.demo_upload.name,
    version,
    contains: { skills: [...seed.demo_upload.skills] },
  }
  if (existing) {
    // 重装已卸载插件：行复用，状态回 installed（内含技能重新注册口径）
    existing.status = 'installed'
    existing.name = manifest.name
    existing.contains = { skills: [...manifest.contains.skills] }
    const out: PluginUploadOut = { id: existing.id, manifest, skills_registered: [...manifest.contains.skills] }
    return ok(out)
  }
  idSeq += 1
  const row: PluginRow = {
    id: idSeq,
    code,
    name: manifest.name,
    version,
    status: 'installed',
    contains: { skills: [...manifest.contains.skills] },
    created_at: new Date().toISOString(),
  }
  rows.push(row)
  const out: PluginUploadOut = { id: row.id, manifest, skills_registered: [...manifest.contains.skills] }
  return ok(out)
}

export function handleIter10Plugin(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  void query
  if (purePath !== '/plugins' && !purePath.startsWith('/plugins/')) return null
  const claims = requireAuth(init)
  if (isMockResult(claims)) return claims
  const perms = effectivePerms(claims)
  if (!perms.has('plugin:manage')) return fail(403, 40301, T.forbidden)

  // GET /plugins：列表（manifest 摘要）
  if (method === 'GET' && purePath === '/plugins') {
    return ok(rows.map(toItem))
  }

  // POST /plugins/upload（mock 通道收文件摘要，同 uploadSkill/uploadKbDoc 先例）
  if (method === 'POST' && purePath === '/plugins/upload') {
    return handleUpload(init.body)
  }

  // POST /plugins/{id}/enable|disable（幂等同态直返；uninstalled → 40001）
  const mToggle = purePath.match(/^\/plugins\/(\d+)\/(enable|disable)$/)
  if (method === 'POST' && mToggle) {
    const row = rows.find((r) => r.id === Number(mToggle[1]))
    if (!row) return fail(404, 40401, T.not_found)
    if (row.status === 'uninstalled') return fail(400, 40001, T.uninstalled)
    row.status = mToggle[2] === 'enable' ? 'enabled' : 'disabled'
    return ok(toItem(row))
  }

  // DELETE /plugins/{id}：卸载（留痕不删行；幂等——已卸载直返）
  const mDelete = purePath.match(/^\/plugins\/(\d+)$/)
  if (method === 'DELETE' && mDelete) {
    const row = rows.find((r) => r.id === Number(mDelete[1]))
    if (!row) return fail(404, 40401, T.not_found)
    row.status = 'uninstalled'
    return ok({ deleted: true })
  }

  return null
}
