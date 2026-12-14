// 数据目录解耦 + schema 增量迁移（v0.1.33 设计）。
// 背景：库路径原先兜底落 pkgRoot/data（随插件目录），市场升级换装到新目录后
// resolveHome 找不到旧库 → 全新空库，用户已建智能体/发布物「被清空」。
// 本模块提供：稳定数据目录、旧库候选链、.pnpm 兄弟版本库抢救迁移、
// schema_migrations 内容哈希增量应用（未变更文件跳过、内容变更幂等重放）。
import { cpSync, existsSync, readdirSync, readFileSync, mkdirSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { homedir } from 'node:os'
import { basename, dirname, join } from 'node:path'

// 稳定数据根：与插件安装目录彻底解耦（市场升级 / pnpm 换目录都不影响）
export function stableHome() {
  return join(process.env.USERPROFILE || homedir(), '.dsh', 'm10-publisher')
}

// 库位置指针：记录最近一次解析的 home（写入稳定目录，用户级、不随插件目录替换消失）。
// junction/dev 形态（库在 pkgRoot/data，pkgRoot 内的 marker 会随市场换目录失效）靠它跨升级找回。
export function homePointerFile() {
  return join(stableHome(), 'home.pointer')
}

// 完整定位链（0.1.37 起 index.js 与 mcp.mjs 共用——此前两套逻辑分叉：index.js 认得
// 稳定目录而 mcp.mjs 不认得，现场 MCP 工具全量误报「未部署」）：
// env → marker（pkgRoot，显式即权威）→ 指针（用户级）→ 稳定目录自身库 → 历史部署
// 候选（含 pkgRoot）→ .pnpm 兄弟版本旧库抢救 → 全新安装落稳定目录。副作用：写
// marker/pointer 留痕（不可写时静默降级，不影响返回值）。
export function resolvePublisherHome({ pkgRoot, envHome }) {
  const marker = join(pkgRoot, 'm10-publisher.home')
  const pointer = homePointerFile()
  const remember = (h) => {
    try { mkdirSync(stableHome(), { recursive: true }); writeFileSync(pointer, h, 'utf8') } catch { /* pointer unwritable */ }
    return h
  }
  if (envHome) return remember(envHome)
  if (existsSync(marker)) {
    try { const m = readFileSync(marker, 'utf8').trim(); if (m) return remember(m) } catch { /* marker unreadable */ }
  }
  try { const p = readFileSync(pointer, 'utf8').trim(); if (p && hasDb(p)) return remember(p) } catch { /* pointer unreadable */ }
  const stable = stableHome()
  if (hasDb(stable)) return remember(stable)
  const legacy = [join(pkgRoot, 'M10-Publisher'), 'D:\\M10-Publisher',
    join(process.env.USERPROFILE || '', 'M10-Publisher'), 'C:\\M10-Publisher', 'E:\\M10-Publisher', pkgRoot]
  const hit = legacy.find((c) => hasDb(c))
  if (hit) {
    if (hit !== pkgRoot && !existsSync(marker)) { try { writeFileSync(marker, hit, 'utf8') } catch { /* marker unwritable */ } }
    return remember(hit)
  }
  const sib = findPnpmSiblingHome(pkgRoot)
  if (sib) {
    try {
      adoptIntoStable(sib, stable)
      try { writeFileSync(marker, stable, 'utf8') } catch { /* marker unwritable */ }
      return remember(stable)
    } catch { /* adopt 失败继续走全新稳定目录 */ }
  }
  try { mkdirSync(join(stable, 'data'), { recursive: true }) } catch { /* mkdir raced */ }
  return remember(stable)
}

export function hasDb(dir) {
  return existsSync(join(dir, 'data', 'm10agent.db'))
}

// .pnpm 兄弟版本抢救：市场升级装到 .pnpm/dsh-plugin-aipp@新版本/… 后，
// 旧版本目录里的库按版本号降序扫描（只认带 data/m10agent.db 的）。
export function findPnpmSiblingHome(pkgRoot) {
  let d = pkgRoot
  for (let i = 0; i < 8; i++) {
    if (basename(d) === '.pnpm') break
    const up = dirname(d)
    if (up === d) return null
    d = up
  }
  if (basename(d) !== '.pnpm') return null
  const cur = basename(pkgRoot) // dsh-plugin-aipp
  let entries
  try { entries = readdirSync(d).filter((n) => n.startsWith(cur + '@')) } catch { return null }
  const verOf = (n) => String(n.slice(cur.length + 1)).split('.').map((x) => parseInt(x, 10) || 0)
  entries.sort((a, b) => {
    const va = verOf(a), vb = verOf(b)
    for (let i = 0; i < Math.max(va.length, vb.length); i++) { const df = (vb[i] || 0) - (va[i] || 0); if (df) return df }
    return 0
  })
  for (const name of entries) {
    const cand = join(d, name, 'node_modules', cur)
    if (hasDb(cand)) return cand
  }
  return null
}

// 收编旧库：把旧 home 的 data/（与 work/ 导出目录）整目录复制进稳定目录。
// 仅在打开任何数据库连接之前调用（WAL 文件未锁定）。
export function adoptIntoStable(fromHome, toDir) {
  mkdirSync(join(toDir, 'data'), { recursive: true })
  cpSync(join(fromHome, 'data'), join(toDir, 'data'), { recursive: true })
  const work = join(fromHome, 'work')
  if (existsSync(work)) cpSync(work, join(toDir, 'work'), { recursive: true })
  return toDir
}

const fileHash = (text) => createHash('sha1').update(text).digest('hex')

// schema 增量应用：schema_migrations 记录 (name, sha1)。哈希一致 → 跳过；
// 新文件或内容变更 → 执行（文件本身幂等：CREATE IF NOT EXISTS / ALTER / WHERE NOT EXISTS 种子）。
// 老库首次接入（无迁移记录）时全量重放一轮并登记（基线化），此后真正增量。
export function applySchemaMigrations(db, schemaDir) {
  db.exec('CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, hash TEXT NOT NULL, applied_at TEXT NOT NULL)')
  const rec = new Map(db.prepare('SELECT name, hash FROM schema_migrations').all().map((r) => [r.name, r.hash]))
  const files = existsSync(schemaDir) ? readdirSync(schemaDir).filter((f) => f.endsWith('.sql')).sort() : []
  const failed = []
  let applied = 0, skipped = 0, baselined = false
  const isFresh = !db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT IN ('schema_migrations') LIMIT 1").get()
  if (!isFresh && rec.size === 0) baselined = true // 老库基线化：本轮全量重放登记
  const mark = db.prepare('INSERT INTO schema_migrations (name, hash, applied_at) VALUES (?, ?, ?) ON CONFLICT(name) DO UPDATE SET hash = excluded.hash, applied_at = excluded.applied_at')
  for (const f of files) {
    const text = readFileSync(join(schemaDir, f), 'utf8')
    const hash = fileHash(text)
    if (rec.get(f) === hash) { skipped++; continue }
    try {
      db.exec(text)
      mark.run(f, hash, new Date().toISOString())
      applied++
    } catch (e) {
      const msg = String((e && e.message) || e)
      if (/duplicate column|already exists/i.test(msg)) { mark.run(f, hash, new Date().toISOString()); applied++; continue } // 幂等口径（P1-6）
      failed.push(f + ': ' + msg.slice(0, 140))
    }
  }
  return { total: files.length, applied, skipped, failed, baselined }
}
