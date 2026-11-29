/**
 * 迭代 10 mock 模块：技能（契约 §7.4，实现归 T19；数据与 009 种子口径对齐，含 iter10-demo-skill 素材包）。
 * 覆盖路由：GET /skills、POST /skills/upload、GET /skills/{id}、POST /skills/{id}/review、
 * POST /skills/{id}/enable、POST /skills/{id}/disable、DELETE /skills/{id}、
 * GET /skills/candidates、POST /skills/draft-from-message。
 * 约定：命中返回 MockResult；未命中返回 null 交下一模块（注册点见 ./index 迭代 10 分发循环）。
 * 权限矩阵注意：candidates 仅对持 skill:{code}:use 的 mock 用户出候选（A2 验收点）。
 * 鉴权口径：mock/index.ts 封盘且鉴权助手未导出，本模块自包含——自解析 mock JWT payload
 * （claims 含 perms/roles），有效权限 = token perms ∪ iter10-skill-seed.json role_grants
 * （镜像 009 ②③：r_admin 全点 / r_user 持 skill:iter10-demo-skill:use / r_app_user 零新点）。
 * 矩阵实证：candidates → admin/demo 见 iter10-demo-skill、appuser 空；管理面 → 仅 admin 过闸。
 * 对抗文件名（upload 仅收文件摘要）：traversal=路径穿越 / badfront=frontmatter 缺项 /
 * scanfail=扫描未通过 / scripts=含脚本包（has_scripts=true 强制人工确认），默认=纯净包。
 */
import type {
  Page,
  SkillCandidate,
  SkillDetail,
  SkillItem,
  SkillReviewStatus,
  SkillStatus,
  SkillUploadOut,
} from '../../types'
import type { MockInit, MockResult } from './index'
import seed from './data/iter10-skill-seed.json'

const T = seed.texts
const ROLE_GRANTS = seed.role_grants as Record<string, string[]>
const UPLOAD_MAX_BYTES = 20 * 1024 * 1024 // 镜像 009⑤ skill.upload_max_mb='20'
const DRAFT_CODE_RE = /^[a-z0-9][a-z0-9-]{0,49}$/

// ---------- 进程内可变状态（写路径即时反映；初始行=009 种子唯一技能行） ----------
interface SkillRow {
  id: number
  code: string
  name: string
  version: string
  source: 'upload' | 'dialog' | 'market'
  review_status: SkillReviewStatus
  status: SkillStatus
  has_scripts: boolean
  triggers: string[]
  created_at: string
  description: string | null
  skill_md: string
  scan_report: Record<string, unknown> | null
}

const rows: SkillRow[] = [
  {
    id: seed.demo_skill.id,
    code: seed.demo_skill.code,
    name: seed.demo_skill.name,
    version: seed.demo_skill.version,
    source: 'upload',
    review_status: 'approved',
    status: 'enabled',
    has_scripts: false,
    triggers: [...seed.demo_skill.triggers],
    created_at: seed.demo_skill.created_at,
    description: seed.demo_skill.description,
    skill_md: seed.demo_skill.skill_md,
    scan_report: seed.demo_skill.scan_report as Record<string, unknown>,
  },
]
let idSeq = 100

function ok<T>(data: T): MockResult {
  return { status: 200, body: { code: 0, message: 'ok', data } }
}

function fail(status: number, code: number, message: string): MockResult {
  return { status, body: { code, message, data: null } }
}

// ---------- 自包含 JWT 解析（mock/index.ts 鉴权助手未导出，模块内自校验） ----------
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

/** 有效权限 = token perms ∪ 角色授权（009 ②③ 镜像；catalog-seed 用户本无技能新点） */
function effectivePerms(claims: MockClaims): Set<string> {
  const perms = new Set(claims.perms ?? [])
  for (const role of claims.roles ?? []) {
    for (const p of ROLE_GRANTS[role] ?? []) perms.add(p)
  }
  return perms
}

function toItem(row: SkillRow): SkillItem {
  return {
    id: row.id,
    code: row.code,
    name: row.name,
    version: row.version,
    source: row.source,
    review_status: row.review_status,
    status: row.status,
    has_scripts: row.has_scripts,
    triggers: [...row.triggers],
    created_at: row.created_at,
  }
}

function grantsOf(code: string): { role_id: number; role_code: string; role_name: string }[] {
  const usePoint = `skill:${code}:use`
  return seed.role_catalog.filter((r) => (ROLE_GRANTS[r.role_code] ?? []).includes(usePoint))
}

// ---------- 上传（对抗文件名驱动场景；镜像 upload_skill 三道闸的 mock 简化版） ----------
function handleUpload(init: MockInit): MockResult {
  const body = (init.body ?? {}) as { file_name?: string; file_size_bytes?: number }
  const fileName = typeof body.file_name === 'string' ? body.file_name : ''
  const fileSize = typeof body.file_size_bytes === 'number' ? body.file_size_bytes : 0
  if (!fileName.toLowerCase().endsWith('.zip')) return fail(400, 40001, T.only_zip)
  if (fileSize > UPLOAD_MAX_BYTES) return fail(400, 40001, T.too_large)
  const lower = fileName.toLowerCase()
  const kw = seed.adversarial_keywords
  if (lower.includes(kw.traversal)) return fail(400, 40001, T.traversal)
  if (lower.includes(kw.badfront)) return fail(400, 40001, T.bad_frontmatter)
  if (lower.includes(kw.scanfail)) return fail(400, 40001, T.scan_reject)

  const base = fileName.replace(/\.zip$/i, '')
  const code = base.toLowerCase().replace(/[^a-z0-9-]+/g, '-').replace(/^-+|-+$/g, '') ||
    T.mock_upload_default_code
  const hasScripts = lower.includes(kw.scripts)
  // 同 code 已有 → 版本递增一行（镜像 bump_version：patch 段 +1）
  const siblings = rows.filter((r) => r.code === code)
  let version = '1.0.0'
  if (siblings.length > 0) {
    const latest = siblings.map((r) => r.version).sort().reverse()[0]
    const parts = latest.split('.').map((s) => Number(s) || 0)
    while (parts.length < 3) parts.push(0)
    parts[2] += 1
    version = parts.slice(0, 3).join('.')
  }
  const files = hasScripts ? ['SKILL.md', 'scripts/run.ps1'] : ['SKILL.md']
  const frontmatter = {
    name: code,
    description: `${T.mock_upload_desc_prefix}${code}`,
    triggers: [code],
    version,
  }
  const scanReport: Record<string, unknown> = {
    checker: 'skill_upload',
    skill_code: code,
    files: files.map((p) => ({ path: p, bytes: 1024, sha256: '0'.repeat(64) })),
    frontmatter,
    required_keys: ['name', 'description', 'triggers', 'version'],
    has_scripts: hasScripts,
    scan: { rules: seed.demo_skill.scan_report.scan.rules, hits: [], verdict: 'pass' },
    errors: [],
    verdict: 'pass',
  }
  idSeq += 1
  const row: SkillRow = {
    id: idSeq,
    code,
    name: code,
    version,
    source: 'upload',
    review_status: 'pending',
    status: 'disabled',
    has_scripts: hasScripts,
    triggers: [code],
    created_at: new Date().toISOString(),
    description: frontmatter.description,
    skill_md: `---\nname: ${code}\ndescription: ${frontmatter.description}\nversion: ${version}\ntriggers:\n  - ${code}\n---\n\n# ${code}\n`,
    scan_report: scanReport,
  }
  rows.push(row)
  const data: SkillUploadOut = {
    id: row.id,
    parse: { frontmatter, files },
    scan_report: scanReport,
    need_review: true,
  }
  return ok(data)
}

// ---------- @唤起候选（D10-21①：enabled+approved+持 skill:{code}:use；无点不出候选） ----------
function handleCandidates(perms: Set<string>, query: URLSearchParams): MockResult {
  const keyword = (query.get('keyword') ?? '').trim().toLowerCase()
  const seen = new Set<string>()
  const items: SkillCandidate[] = []
  const sorted = [...rows].sort((a, b) => a.code.localeCompare(b.code) || b.id - a.id)
  for (const row of sorted) {
    if (row.status !== 'enabled' || row.review_status !== 'approved') continue
    if (seen.has(row.code)) continue
    seen.add(row.code)
    if (!perms.has(`skill:${row.code}:use`)) continue
    if (keyword !== '') {
      const haystack = `${row.code} ${row.name} ${row.description ?? ''}`.toLowerCase()
      if (!haystack.includes(keyword)) continue
    }
    items.push({
      id: row.id,
      code: row.code,
      name: row.name,
      description: row.description,
      triggers: [...row.triggers],
    })
  }
  return ok(items)
}

/** 技能引用行（mock/index.ts 智能体绑定共用：id → {id,code,name}；未命中剔除） */
export function mockSkillRefs(ids: number[]): { id: number; code: string; name: string }[] {
  const refs: { id: number; code: string; name: string }[] = []
  for (const id of ids) {
    const row = rows.find((r) => r.id === id)
    if (row) refs.push({ id: row.id, code: row.code, name: row.name })
  }
  return refs
}

/** 校验智能体绑定 skill_ids：存在性（mock 与真实后端 40001 同码）；返回去重保序列表 */
export function mockValidateSkillIds(ids: unknown): number[] | null {
  if (!Array.isArray(ids)) return null
  const out: number[] = []
  for (const raw of ids) {
    const id = Number(raw)
    if (!Number.isInteger(id) || id < 1) return null
    if (!rows.some((r) => r.id === id)) return null
    if (!out.includes(id)) out.push(id)
  }
  return out
}

/** 定义包导入：skill_codes → ids（去重保序；缺失/非法返回 null，同真实后端 40001 口径） */
export function mockSkillIdsByCodes(codes: unknown): number[] | null {
  if (!Array.isArray(codes)) return null
  const out: number[] = []
  for (const raw of codes) {
    if (typeof raw !== 'string' || !raw.trim()) return null
    const row = rows.find((r) => r.code === raw.trim())
    if (!row) return null
    if (!out.includes(row.id)) out.push(row.id)
  }
  return out
}

// ---------- 对话沉淀草稿（R10-18；mock 无消息库访问，正文以占位口径生成） ----------
function handleDraft(init: MockInit): MockResult {
  const body = (init.body ?? {}) as { message_id?: number; name?: string; description?: string }
  const messageId = Number(body.message_id)
  if (!Number.isInteger(messageId) || messageId < 1) {
    return fail(400, 40001, T.draft_message_invalid)
  }
  const code = (body.name ?? `draft-skill-${messageId}`).trim()
  if (!DRAFT_CODE_RE.test(code)) return fail(400, 40001, T.draft_name_invalid)
  const desc = (body.description ?? '').trim() || T.draft_default_desc
  const draft =
    '---\n' +
    `name: ${code}\n` +
    `description: ${desc}\n` +
    'version: 1.0.0\n' +
    'triggers:\n' +
    '  - 待补充触发词\n' +
    '---\n\n' +
    `# ${code}\n\n` +
    `> 以下来自对话消息 #${messageId}，请整理为技能指令后另存为 zip 走上传流安装。\n\n` +
    `（mock 占位正文：真实模式由后端取 assistant 消息文本填充）\n`
  return ok({ draft_skill_md: draft })
}

export function handleIter10Skill(
  method: string,
  purePath: string,
  query: URLSearchParams,
  init: MockInit,
): MockResult | null {
  const mItem = purePath.match(/^\/skills\/(\d+)(\/review|\/enable|\/disable)?$/)
  const isCollection = purePath === '/skills'
  const isUpload = purePath === '/skills/upload'
  const isCandidates = purePath === '/skills/candidates'
  const isDraft = purePath === '/skills/draft-from-message'
  if (!isCollection && !isUpload && !isCandidates && !isDraft && !mItem) return null

  const auth = requireAuth(init)
  if (isMockResult(auth)) return auth
  const perms = effectivePerms(auth)

  // candidates 闸=agent:chat（非管理点）；其余管理面全挂 skill:manage
  if (isCandidates) {
    if (!perms.has('agent:chat')) return fail(403, 40301, T.forbidden_chat)
    if (method !== 'GET') return null
    return handleCandidates(perms, query)
  }
  if (!perms.has('skill:manage')) return fail(403, 40301, T.forbidden_manage)

  // GET /skills：分页列表（?status=&source=&keyword=；id 倒序）
  if (method === 'GET' && isCollection) {
    const status = query.get('status')
    const source = query.get('source')
    const keyword = (query.get('keyword') ?? '').trim().toLowerCase()
    const page = Math.max(1, Number(query.get('page')) || 1)
    const size = Math.max(1, Number(query.get('size')) || 20)
    let pool = [...rows]
    if (status) pool = pool.filter((r) => r.status === status)
    if (source) pool = pool.filter((r) => r.source === source)
    if (keyword !== '') {
      pool = pool.filter(
        (r) => r.code.toLowerCase().includes(keyword) || r.name.toLowerCase().includes(keyword),
      )
    }
    pool.sort((a, b) => b.id - a.id)
    const data: Page<SkillItem> = {
      items: pool.slice((page - 1) * size, page * size).map(toItem),
      total: pool.length,
      page,
      size,
    }
    return ok(data)
  }

  // POST /skills/upload：解析→扫描→落库一步完成（pending+disabled）
  if (method === 'POST' && isUpload) return handleUpload(init)

  // POST /skills/draft-from-message：R10-18 保存为技能草稿
  if (method === 'POST' && isDraft) return handleDraft(init)

  if (mItem) {
    const id = Number(mItem[1])
    const sub = mItem[2] ?? ''
    const row = rows.find((r) => r.id === id)

    // GET /skills/{id}：详情（skill_md+scan_report+bindings+grants）
    if (method === 'GET' && sub === '') {
      if (!row) return fail(404, 40401, T.not_found)
      const data: SkillDetail = {
        ...toItem(row),
        description: row.description,
        skill_md: row.skill_md,
        scan_report: row.scan_report,
        bindings: [],
        grants: grantsOf(row.code),
      }
      return ok(data)
    }

    // POST /skills/{id}/review：approve 前置扫描 verdict='pass'；reject 即停用
    if (method === 'POST' && sub === '/review') {
      if (!row) return fail(404, 40401, T.not_found)
      const body = (init.body ?? {}) as { action?: string }
      if (body.action === 'approve') {
        const verdict = (row.scan_report as { verdict?: unknown } | null)?.verdict
        if (verdict !== 'pass') return fail(400, 40001, T.review_scan_not_pass)
        row.review_status = 'approved'
      } else {
        row.review_status = 'rejected'
        row.status = 'disabled'
      }
      return ok(toItem(row))
    }

    // POST /skills/{id}/enable：前置 review_status='approved'（拍板⑧）
    if (method === 'POST' && sub === '/enable') {
      if (!row) return fail(404, 40401, T.not_found)
      if (row.review_status !== 'approved') return fail(400, 40001, T.enable_not_approved)
      row.status = 'enabled'
      return ok(toItem(row))
    }

    // POST /skills/{id}/disable：停用即 @候选不可见
    if (method === 'POST' && sub === '/disable') {
      if (!row) return fail(404, 40401, T.not_found)
      row.status = 'disabled'
      return ok(toItem(row))
    }

    // DELETE /skills/{id}：有绑定 40902（mock 绑定恒空，正常删除）
    if (method === 'DELETE' && sub === '') {
      if (!row) return fail(404, 40401, T.not_found)
      rows.splice(rows.indexOf(row), 1)
      return ok({ deleted: true })
    }
  }

  return null
}
