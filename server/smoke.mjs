// 阶段 1 冒烟（mold 同款：零 Host 依赖，node:http 全链路）。
// 流程：临时库灌全套 SQLite DDL → 种子 → 插固定发布条目 → node:http 起 createRoutes
// → 断言响应封装同形 / 字段全集 / 产物页注入 / SPA 兜底 / 501 结构化。
// 运行：node server/smoke.mjs（退出码 0=全绿）
import { mkdtempSync, rmSync, readdirSync, readFileSync, mkdirSync, existsSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from 'node:http'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))   // D:\M10-Publisher
const ddlDir = join(repo, 'scripts', 'ddl_sqlite')
const distDir = join(repo, 'web', 'dist')

// -- 1. 临时库：全套 DDL（按文件名序 exec）--
const tmp = mkdtempSync(join(tmpdir(), 'm10-stage1-'))
mkdirSync(join(tmp, 'data'), { recursive: true })
const dbPath = join(tmp, 'data', 'm10agent.db')

const ddlFiles = existsSync(ddlDir)
  ? readdirSync(ddlDir).filter((f) => f.endsWith('.sql')).sort()
  : []

const { openDb } = await import('./sqlite.js')
const { createRoutes } = await import('./routes.js')
const db = openDb(dbPath)
let applied = 0
for (const f of ddlFiles) {
  const sql = readFileSync(join(ddlDir, f), 'utf8')
  try { db.exec(sql); applied++ } catch (e) { console.error('  ddl skip', f, e.message.slice(0, 80)) }
}
console.log('ddl files applied:', applied, '/', ddlFiles.length)

// -- 1.5 历史迁移兜底：kind 等列来自历史 ALTER（ddl_sqlite 建表不含）；
//      ddl_sqlite/002 含 SQL Server 方言残留在生产同样跳过（chat/llm 域，阶段 1 不消费）。
const appEntryCols = new Set(db.prepare('PRAGMA table_info(app_entry)').all().map((c) => c.name))
for (const [col, ddl] of [
  ['kind', "NVARCHAR(20) NOT NULL DEFAULT 'webapp'"],
  ['welcome_prompt', 'NVARCHAR(500) NULL'],
  ['preset_prompts_json', 'TEXT NULL'],
  ['description', 'NVARCHAR(500) NULL'],
  ['webapp_id', 'BIGINT NULL'],
  ['icon_svg', 'NVARCHAR(MAX) NULL'],
  ['published_at', 'DATETIME2(3) NULL'],
  ['updated_at', 'DATETIME2(3) NULL'],
  ['source', "NVARCHAR(20) NOT NULL DEFAULT 'ui'"],
]) {
  if (!appEntryCols.has(col)) db.exec(`ALTER TABLE app_entry ADD COLUMN ${col} ${ddl}`)
}

const wfCols = new Set(db.prepare('PRAGMA table_info(webapp_file)').all().map((c) => c.name))
if (!wfCols.has('provenance')) db.exec("ALTER TABLE webapp_file ADD COLUMN provenance NVARCHAR(10) NOT NULL DEFAULT 'sample'")

// ddl_sqlite 转换集缺 075（publisher 域表由 Python ensure_ddl 建立）——冒烟补最小形态
const tables = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
if (!tables.has('publish_log')) db.exec(`CREATE TABLE IF NOT EXISTS publish_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, entry_id BIGINT,
  action NVARCHAR(20), actor NVARCHAR(50), detail_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)`)

// -- 2. 固定数据：分类 + 发布条目 + webapp + 数据文件 --
db.exec(`INSERT OR IGNORE INTO app_category (tenant_id, code, name, icon_svg, sort, enabled) VALUES (1, 'yingxiao', '营销中心', '', 1, 1)`)
const catId = db.prepare('SELECT id FROM app_category WHERE code = ?').get('yingxiao').id
db.exec(`INSERT INTO webapp (tenant_id, title, description, html, created_by) VALUES (1, '冒烟大屏', 'stage1 smoke', '<html><head><title>x</title></head><body>ok</body></html>', 1)`)
const wid = db.prepare('SELECT id FROM webapp ORDER BY id DESC LIMIT 1').get().id
db.prepare(`INSERT INTO app_entry (tenant_id, category_id, agent_code, publish_status, published_at, display_name, kind, webapp_id, source, sort)
  VALUES (1, ?, 'webapp-' || ?, 'published', datetime('now'), '冒烟大屏', 'board', ?, 'dsh-session', 0)`).run(catId, wid, wid)
db.prepare(`INSERT INTO webapp_file (tenant_id, webapp_id, name, kind, content, updated_at, provenance)
  VALUES (1, ?, 'data', 'data', 'window.M10_DATA_FILES = {};', datetime('now'), 'api')`).run(wid)

// -- 3. node:http 起 createRoutes（契约 handler 适配 (req,res)）--
const routes = createRoutes({ db, distDir, prefix: '/m10', home: tmp })
const server = createServer(async (req, res) => {
  const u = new URL(req.url, 'http://127.0.0.1')
  const r = await routes({ method: req.method, path: u.pathname, query: u.searchParams })
  res.writeHead(r.status, Object.assign({ 'Content-Type': r.contentType || 'application/json; charset=utf-8' }, r.headers || {}))
  res.end(r.raw != null ? r.raw : JSON.stringify(r.json))
})
await new Promise((r) => server.listen(0, '127.0.0.1', r))
const base = 'http://127.0.0.1:' + server.address().port + '/m10'

// -- 4. 断言 --
let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) }
  else { fail++; console.log('  FAIL', name, extra != null ? extra : '') }
}
async function get(p) {
  const r = await fetch(base + p)
  const text = await r.text()
  let json = null
  try { json = JSON.parse(text) } catch { /* raw */ }
  return { status: r.status, text, json }
}

{ const r = await get('/api/v1/healthx')
  assert('healthx 身份字段（B-3 对齐）', r.json.data.pid && typeof r.json.data.uptime_s === 'number' && r.json.data.db_path && r.json.data.warehouse, JSON.stringify(r.json.data))
  void r }
{ const r = await get('/api/v1/gallery?category=all&kind=all')
  assert('gallery 200+封装', r.status === 200 && r.json.code === 0 && r.json.message === 'ok')
  assert('gallery items≥1', r.json.data.items.length >= 1)
  const e = r.json.data.items[0]
  const fields = ['id','kind','title','description','category_id','category','category_code','status','source','webapp_id','agent_code','welcome_prompt','preset_prompts','icon_svg','sort','published_at','preview_url','data_files']
  assert('gallery 字段全集', fields.every((f) => f in e), JSON.stringify(Object.keys(e)))
  assert('gallery when+counts', typeof e.when === 'string' && 'none' in r.json.data.category_counts) }
{ const r = await get('/api/v1/gallery?category=yingxiao')
  assert('gallery 分类过滤', r.json.data.items.length >= 1) }
{ const r = await get('/api/v1/publish-entries?page=1&size=50')
  assert('publish-entries 列表', r.json.code === 0 && r.json.data.total >= 1) }
{ const r = await get('/api/v1/publish-entries/' + (await get('/api/v1/publish-entries')).json.data.items[0].id)
  assert('publish-entries 详情', r.json.code === 0 && r.json.data.id > 0) }
{ const r = await get('/api/v1/publish-logs')
  assert('publish-logs 同形', r.json.code === 0 && Array.isArray(r.json.data.items)) }
{ const r = await get('/api/v1/sys/categories')
  assert('sys/categories 读面', r.json.code === 0 && Array.isArray(r.json.data.items)) }
{ const r = await get('/api/v1/system-info')
  assert('system-info 同形', r.json.code === 0 && '应用库' in r.json.data) }
{ const r = await get('/webapp/' + wid)
  assert('webapp 产物页注入', r.status === 200 && r.text.includes('/webapp/' + wid + '/files/data') && r.text.includes('location.reload')) }
{ const r = await get('/webapp/' + wid + '/latest')
  assert('webapp latest 水位', r.json.code === 0 && r.json.data.files && r.json.data.files.data) }
{ const r = await get('/webapp/' + wid + '/files/data')
  assert('webapp files/data', r.status === 200 && r.text.includes('M10_DATA_FILES')) }
{ const r = await get('/webapp/99999')
  assert('webapp 404 同形', r.status === 404 && r.json.code === 40401) }
{ const r = await get('/api/v1/datasources')
  // 反代兜底（阶段 6.5）：Python 8010 在场 → 透传真实数据；离场 → 503 结构化
  const proxied = r.status === 200 && r.json && r.json.code === 0
  const degraded = r.status === 503 && r.json && r.json.code === 50300
  assert('未实现端点反代兜底', proxied || degraded, JSON.stringify(r.json).slice(0, 120)) }
{ const r = await get('/')
  assert('SPA 静态兜底', r.status === 200 && r.text.includes('<') ) }

server.close()
try { db.close() } catch { /* already closed */ }
try { rmSync(tmp, { recursive: true, force: true, maxRetries: 3 }) } catch (e) { console.log('tmp cleanup skipped:', e.code) }
console.log(`\nstage-1 smoke: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
