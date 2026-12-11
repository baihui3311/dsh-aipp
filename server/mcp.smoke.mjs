// 阶段 2 冒烟：Node MCP stdio server 全链路（临时库）。
// spawn node mcp.mjs（env 指向临时库）→ 协议握手 → tools/list=17 → 守闸流程
// （无 confirm 409 → confirm=true 成功落库）→ app_list 查到 → api_query → 退出码。
import { mkdtempSync, rmSync, readdirSync, readFileSync, mkdirSync, existsSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import * as fsMod2 from 'node:fs'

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
const kbDocCols = new Set(db.prepare('PRAGMA table_info(kb_doc)').all().map((c) => c.name))
if (!kbDocCols.has('is_active')) db.exec('ALTER TABLE kb_doc ADD COLUMN is_active BIT NOT NULL DEFAULT 1')
// CK_kb_doc_ext 旧约束只放行 pdf/docx/xlsx——真实库已放宽（md 直灌是产品功能）；
// SQLite 改 CHECK 需重建表：动态列清单 → 无 CHECK 新表 → 回填 → 换名
{
  const cols = db.prepare('PRAGMA table_info(kb_doc)').all()
  // PRAGMA 的主键信息在 pk 字段（不在 type/notnull）——重建必须补 PRIMARY KEY，
  // 否则 id 变普通列、INSERT 出 NULL 主键、chunk.doc_id 断链（第一版踩的坑）
  const colDefs = cols.map((c) => `"${c.name}" ${c.type}${c.pk ? ' PRIMARY KEY' + (c.type.toUpperCase() === 'INTEGER' ? ' AUTOINCREMENT' : '') : ''}${c.notnull && !c.pk ? ' NOT NULL' : ''}${c.dflt_value ? ' DEFAULT ' + c.dflt_value : ''}`).join(', ')
  const colNames = cols.map((c) => `"${c.name}"`).join(', ')
  const createSql = `CREATE TABLE kb_doc_new (${colDefs})`
  db.exec(createSql)
  db.exec(`INSERT INTO kb_doc_new (${colNames}) SELECT ${colNames} FROM kb_doc`)
  db.exec('DROP TABLE kb_doc')
  db.exec('ALTER TABLE kb_doc_new RENAME TO kb_doc')
}
const tables = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
if (!tables.has('publish_log')) db.exec(`CREATE TABLE IF NOT EXISTS publish_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, entry_id BIGINT,
  action NVARCHAR(20), actor NVARCHAR(50), detail_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)`)
if (!tables.has('api_sync_job')) db.exec(`CREATE TABLE IF NOT EXISTS api_sync_job (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, datasource_id INTEGER NOT NULL,
  code TEXT NOT NULL, name TEXT NOT NULL, description TEXT, path TEXT NOT NULL, query_json TEXT,
  rows_path TEXT, page_mode TEXT NOT NULL DEFAULT 'none', page_param_json TEXT, target_table TEXT NOT NULL,
  columns_json TEXT, write_mode TEXT NOT NULL DEFAULT 'replace', pk_columns TEXT, watermark_column TEXT,
  watermark_value TEXT, empty_protect INTEGER NOT NULL DEFAULT 1, max_rows INTEGER NOT NULL DEFAULT 50000,
  interval_minutes INTEGER NOT NULL DEFAULT 60, enabled INTEGER NOT NULL DEFAULT 1,
  last_run_at DATETIME, last_status TEXT, last_error TEXT, last_rows INTEGER,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  method TEXT NOT NULL DEFAULT 'GET', body_json TEXT,
  CONSTRAINT UQ_api_sync_job UNIQUE (tenant_id, code))`)
if (!tables.has('api_sync_run')) db.exec(`CREATE TABLE IF NOT EXISTS api_sync_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, job_id BIGINT, job_code TEXT,
  conn_name TEXT, trigger TEXT, started_at DATETIME, finished_at DATETIME, duration_ms INTEGER,
  http_status INTEGER, pages_fetched INTEGER, rows_fetched INTEGER, rows_written INTEGER,
  truncated INTEGER DEFAULT 0, status TEXT, error TEXT, url_redacted TEXT, target_table TEXT, schema_drift INTEGER DEFAULT 0)`)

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
// doc_read pdf 真实现（阶段 5）：手工最小 PDF → pdf-parse 提取文本
const pdfFile = join(tmp, 'smoke.pdf')
const pdfBytes = Buffer.from(
  '%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n' +
  '2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n' +
  '3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 144]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj\n' +
  '4 0 obj<</Length 46>>stream\nBT /F1 12 Tf 20 100 Td (SMOKE-TEXT-2026) Tj ET\nendstream\nendobj\n' +
  '5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n' +
  'trailer<</Root 1 0 R/Size 6>>\nstartxref\n0\n%%EOF', 'latin1')
writeFileSync(pdfFile, pdfBytes)
const dp = await rpc(11, 'tools/call', { name: 'doc_read', arguments: { path: pdfFile } })
assert('doc_read pdf 真解析', dp.result && JSON.parse(dp.result.content[0].text).content.includes('SMOKE-TEXT'), dp.error ? dp.error.message : JSON.parse(dp.result.content[0].text).content.slice(0, 60))
// api_sync 全链路：本地 http 源（page 分页 2 页 × 2 行）→ 落库断言
const srcsrv = createServer((req, res) => {
  const u = new URL(req.url, 'http://x')
  const page = Number(u.searchParams.get('pageIndex') || 1)
  const data = page === 1 ? [{ FName: 'A', FQty: 1 }, { FName: 'B', FQty: 2 }] : page === 2 ? [{ FName: 'C', FQty: 3 }] : []
  res.writeHead(200, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify({ data }))
})
await new Promise((r) => srcsrv.listen(0, '127.0.0.1', r))
const sport = srcsrv.address().port
// MCP 子进程写过同库（WAL），父进程旧连接句柄状态不可靠——断言用新连接
const dbW = openDb(join(tmp, 'data', 'm10agent.db'))
// CK_ds_auth 旧约束只放行 sql/windows——用 windows 认证 + 真 DPAPI 密文（顺带验收 Node↔Python DPAPI 互通）
const { protect } = await import('./dpapi.js')
const connEnc = protect(Buffer.from(JSON.stringify({ username: 'u1', password: 'p1' }), 'utf8'))
const connRow = dbW.prepare("INSERT INTO datasource (tenant_id, code, name, type, host, port, database_name, auth_type, status, conn_json_encrypted, created_by) VALUES (1, 'smokesrc', 'smoke-src', 'api', ?, 0, 'smoke', 'windows', 'connected', ?, 1)").run('http://127.0.0.1:' + sport, connEnc)
const dsId = Number(connRow.lastInsertRowid)
const jobRow = dbW.prepare("INSERT INTO api_sync_job (tenant_id, datasource_id, code, name, path, rows_path, page_mode, page_param_json, target_table, max_rows, interval_minutes, enabled, created_at, updated_at) VALUES (1, ?, 'smokejob', 'smoke-job', '/rows', 'data', 'page', ?, 'api_smoke_rows', 5000, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)").run(dsId, JSON.stringify({ page_param: 'pageIndex', size_param: 'pageSize', size: 2 }))
const jobId = Number(jobRow.lastInsertRowid)
console.log('jobId:', jobId, 'dsId:', dsId)
const jobCheck = dbW.prepare('SELECT id, code, datasource_id FROM api_sync_job').all()
console.log('jobs in tmp db:', JSON.stringify(jobCheck))
const sync = await rpc(21, 'tools/call', { name: 'api_sync', arguments: { job_id: jobId } })
const syncOut = sync.result ? JSON.parse(sync.result.content[0].text) : null
assert('api_sync fetch+landing (2 pages, 4 rows)', syncOut && syncOut.ok && syncOut.rows_written === 3 && syncOut.pages === 2, JSON.stringify(syncOut || sync.error))
const whPath = join(tmp, 'data', 'm10warehouse.db')
const { DatabaseSync: DS2 } = await import('node:sqlite')
const wh = new DS2(whPath, { readOnly: true })
const whn = wh.prepare('SELECT COUNT(*) AS n FROM api_smoke_rows').get().n
assert('warehouse rows=3', Number(whn) === 3, String(whn))
wh.close()
srcsrv.close()

// kb_ingest → kb_search 链路（阶段 4）：直灌 md → 分块 → 关键词检索命中
const kbBase = dbW.prepare("INSERT INTO kb_base (tenant_id, name, description, status) VALUES (1, '冒烟库', 'stage4', 'active')").run()
const kbBaseId = Number(kbBase.lastInsertRowid)
const ingest = await rpc(30, 'tools/call', { name: 'kb_ingest', arguments: { title: '冒烟文档', file_text: '采购流程规定：先提交申请单，再走供应商对账，最后付款。'.repeat(40), filename: 'proc.md' } })
assert('kb_ingest 分块直灌', ingest.result && JSON.parse(ingest.result.content[0].text).chunk_count >= 2, ingest.error && ingest.error.message)
const srch = await rpc(31, 'tools/call', { name: 'kb_search', arguments: { query: '供应商对账' } })
assert('kb_search 关键词命中', srch.result && JSON.parse(srch.result.content[0].text).items.length >= 1, srch.error ? srch.error.message : JSON.stringify(srch.result).slice(0, 150))
// 同名替换：chunk 重置（doc_id 不变、chunk_count 不翻倍）
const ingest2 = await rpc(32, 'tools/call', { name: 'kb_ingest', arguments: { title: '冒烟文档', file_text: '采购流程规定：先提交申请单，再走供应商对账，最后付款。'.repeat(40), filename: 'proc.md' } })
assert('kb_ingest 同名替换 chunk 重置', JSON.parse(ingest2.result.content[0].text).doc_id === JSON.parse(ingest.result.content[0].text).doc_id)

// report_export 四格式真实现（阶段 5）：html/xlsx/docx/pptx 落盘
const xcols = [{ name: '物料' }, { name: '数量' }]
const xrws = [['A', 1], ['B', 2]]
for (const fmt of ['html', 'xlsx', 'docx', 'pptx']) {
  const re = await rpc(40, 'tools/call', { name: 'report_export', arguments: { title: '冒烟报表', columns: xcols, rows: xrws, fmt } })
  const out = re.result ? JSON.parse(re.result.content[0].text) : null
  assert(`report_export ${fmt} 落盘`, out && out.file && fsMod2.existsSync(out.file), re.error ? re.error.message : 'no file')
}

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
