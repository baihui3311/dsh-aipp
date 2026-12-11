// 阶段 2 冒烟：Node MCP stdio server 全链路（临时库）。
// spawn node mcp.mjs（env 指向临时库）→ 协议握手 → tools/list=17 → 守闸流程
// （无 confirm 409 → confirm=true 成功落库）→ app_list 查到 → api_query → 退出码。
import { mkdtempSync, rmSync, readdirSync, readFileSync, mkdirSync, existsSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const ddlDir = join(repo, 'scripts', 'ddl_sqlite')
const tmp = mkdtempSync(join(tmpdir(), 'm10-mcp-'))
mkdirSync(join(tmp, 'data'), { recursive: true })
mkdirSync(join(tmp, 'backend', 'app'), { recursive: true })
// mcp.mjs 探测判据：backend/app/main.py + .venv python 存在 → 造标记目录
writeFileSync(join(tmp, 'backend', 'app', 'main.py'), '# probe\n')
mkdirSync(join(tmp, '.venv', 'Scripts'), { recursive: true })
writeFileSync(join(tmp, '.venv', 'Scripts', 'python.exe'), '# probe\n')

const { openDb } = await import('./sqlite.js')
const db = openDb(join(tmp, 'data', 'm10agent.db'))
for (const f of readdirSync(ddlDir).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(ddlDir, f), 'utf8')) } catch { /* 方言/幂等跳过，同 stage-1 */ }
}
const cols = new Set(db.prepare('PRAGMA table_info(app_entry)').all().map((c) => c.name))
for (const [col, ddl] of [
  ['kind', "NVARCHAR(20) NOT NULL DEFAULT 'webapp'"],
  ['webapp_id', 'BIGINT NULL'],
  ['published_at', 'DATETIME2(3) NULL'],
  ['updated_at', 'DATETIME2(3) NULL'],
  ['icon_svg', 'NVARCHAR(MAX) NULL'],
  ['preset_prompts_json', 'TEXT NULL'],
  ['welcome_prompt', 'NVARCHAR(500) NULL'],
  ['description', 'NVARCHAR(500) NULL'],
  ['source', "NVARCHAR(20) NOT NULL DEFAULT 'ui'"],
]) if (!cols.has(col)) db.exec(`ALTER TABLE app_entry ADD COLUMN ${col} ${ddl}`)
const wfCols = new Set(db.prepare('PRAGMA table_info(webapp_file)').all().map((c) => c.name))
if (!wfCols.has('provenance')) db.exec("ALTER TABLE webapp_file ADD COLUMN provenance NVARCHAR(10) NOT NULL DEFAULT 'sample'")
const tables = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
if (!tables.has('publish_log')) db.exec(`CREATE TABLE IF NOT EXISTS publish_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, entry_id BIGINT,
  action NVARCHAR(20), actor NVARCHAR(50), detail_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)`)

// seed：分类
db.exec(`INSERT OR IGNORE INTO app_category (tenant_id, code, name, icon_svg, sort, enabled) VALUES (1, 'yingxiao', '营销中心', '', 1, 1)`)
db.close()

// -- spawn MCP server（env 指向临时 home）--
const child = spawn(process.execPath, [join(repo, 'server', 'mcp.mjs')], {
  env: Object.assign({}, process.env, { M10_PUBLISHER_HOME: tmp }),
  stdio: ['pipe', 'pipe', 'pipe'],
})
let buf = ''
const pending = new Map()
child.stdout.on('data', (d) => {
  buf += String(d)
  let i
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i); buf = buf.slice(i + 1)
    if (!line.trim()) continue
    try {
      const m = JSON.parse(line)
      if (m.id != null && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id) }
    } catch { /* non-JSON stdout would break protocol - surfaced via assert below */ }
  }
})
child.stderr.on('data', (d) => process.stderr.write('[srv] ' + String(d)))
function rpc(id, method, params) {
  return new Promise((resolve) => {
    pending.set(id, resolve)
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method, params }) + '\n')
  })
}

let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) }
  else { fail++; console.log('  FAIL', name, extra != null ? String(extra).slice(0, 200) : '') }
}

const init = await rpc(1, 'initialize', { protocolVersion: '2025-06-18' })
assert('initialize serverInfo', init.result && init.result.serverInfo.name === 'm10-publisher')
child.stdin.write(JSON.stringify({ jsonrpc: '2.0', method: 'notifications/initialized' }) + '\n')
const list = await rpc(2, 'tools/list', {})
assert('tools/list = 17', list.result.tools.length === 17, list.result.tools.length)
const names = list.result.tools.map((t) => t.name)
assert('17 工具名单齐', ['list_categories','app_publish','app_update','app_unpublish','app_list','kb_search','kb_ingest','memory_save','memory_recall','ds_query','ds_views','api_tables','api_sync','api_query','doc_read','report_export','guard_check'].every((n) => names.includes(n)))

// guard 流程：无 confirm → 409（prompt 档拦截）
const pub1 = await rpc(3, 'tools/call', { name: 'app_publish', arguments: { kind: 'board', title: '冒烟大屏', html: '<html><head></head><body>ok</body></html>', data: { kpi: 1 } } })
assert('app_publish 无 confirm 被守闸拦截（40904）', pub1.error && pub1.error.message.includes('40904') || (pub1.error && pub1.error.message.includes('confirm')), pub1.error && pub1.error.message)
// confirm=true → 成功
const pub2 = await rpc(4, 'tools/call', { name: 'app_publish', arguments: { kind: 'board', title: '冒烟大屏', html: '<html><head></head><body>ok</body></html>', data: { kpi: 1 }, confirm: true, category_code: 'yingxiao' } })
assert('app_publish confirm=true 成功', pub2.result && JSON.parse(pub2.result.content[0].text).published === true, pub2.error && pub2.error.message)
const entry = JSON.parse(pub2.result.content[0].text).entry
// list_categories 计数
const cats = await rpc(5, 'tools/call', { name: 'list_categories', arguments: {} })
const yc = JSON.parse(cats.result.content[0].text).categories.find((c) => c.code === 'yingxiao')
assert('list_categories 计数', yc && yc.count >= 1)
// app_list 查到
const lst = await rpc(6, 'tools/call', { name: 'app_list', arguments: { kind: 'board' } })
assert('app_list 查到发布物', JSON.parse(lst.result.content[0].text).items.length >= 1)
// api_query 空仓库查询
const aq = await rpc(7, 'tools/call', { name: 'api_query', arguments: { sql: "SELECT 1 AS x" } })
assert('api_query（warehouse 只读）', aq.result && JSON.parse(aq.result.content[0].text).row_count === 1, aq.error ? aq.error.message : JSON.stringify(aq.result))
// memory save/recall
await rpc(8, 'tools/call', { name: 'memory_save', arguments: { content: '供应商对账口径：按付款批次汇总' } })
const mr = await rpc(9, 'tools/call', { name: 'memory_recall', arguments: { query: '供应商对账' } })
assert('memory_recall 关键词命中', JSON.parse(mr.result.content[0].text).results.length >= 1)
// doc_read md 支持 + pending 分支
const mdFile = join(tmp, 'note.md')
writeFileSync(mdFile, '# 标题\n正文内容', 'utf8')
const dr = await rpc(10, 'tools/call', { name: 'doc_read', arguments: { path: mdFile } })
assert('doc_read md 全量支持', dr.result && JSON.parse(dr.result.content[0].text).has_more === false)
const dx = await rpc(11, 'tools/call', { name: 'doc_read', arguments: { path: 'D:/x.pdf' } })
assert('doc_read pdf 结构化 pending', dx.error && dx.error.message.includes('CapabilityPending'))
// guard_check 预查
const gc = await rpc(12, 'tools/call', { name: 'guard_check', arguments: { action: 'create', table_name: 'app_entry' } })
assert('guard_check 预查（默认 prompt）', JSON.parse(gc.result.content[0].text).decision === 'prompt')
// app_update 数据快照只刷
const up = await rpc(13, 'tools/call', { name: 'app_update', arguments: { entry_id: entry.id, data: { kpi: 2 }, confirm: true } })
assert('app_update 数据快照刷新', up.result && up.result.content[0].text.includes('"data_files"'))

child.stdin.end()
child.kill()
try { rmSync(tmp, { recursive: true, force: true }) } catch { /* windows handle lag */ }
console.log(`\nstage-2 mcp smoke: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
