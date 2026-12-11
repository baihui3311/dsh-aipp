// jobs 管理写面 e2e（干净版）：create/update/toggle/run/delete
import { mkdtempSync, mkdirSync, rmSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createServer } from 'node:http'
import { DatabaseSync } from 'node:sqlite'
import { openDb } from './sqlite.js'
import { unprotect, protect } from './dpapi.js'
import * as sw from './store_write.js'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const HOME = mkdtempSync(join(tmpdir(), 'm10-jm6-'))
mkdirSync(HOME + '/data', { recursive: true })
const db = openDb(HOME + '/data/m10agent.db')
for (const f of readdirSync(join(repo, 'scripts', 'ddl_sqlite')).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(repo, 'scripts', 'ddl_sqlite', f), 'utf8')) } catch { /* 方言/幂等跳过 */ }
}
// CK 放宽（对齐真实库迁移）+ 缺表兜底
{
  const dsCols = db.prepare('PRAGMA table_info(datasource)').all()
  const colDefs = dsCols.map((c) => `"${c.name}" ${c.type}${c.pk ? ' PRIMARY KEY' + (c.type.toUpperCase() === 'INTEGER' ? ' AUTOINCREMENT' : '') : ''}${c.notnull && !c.pk ? ' NOT NULL' : ''}${c.dflt_value ? ' DEFAULT ' + c.dflt_value : ''}`).join(', ')
  const colNames = dsCols.map((c) => `"${c.name}"`).join(', ')
  db.exec(`CREATE TABLE datasource_new (${colDefs})`)
  db.exec(`INSERT INTO datasource_new (${colNames}) SELECT ${colNames} FROM datasource`)
  db.exec('DROP TABLE datasource')
  db.exec('ALTER TABLE datasource_new RENAME TO datasource')
  const tables = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
  if (!tables.has('api_sync_run')) db.exec(`CREATE TABLE IF NOT EXISTS api_sync_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, job_id BIGINT, job_code TEXT,
    conn_name TEXT, trigger TEXT, started_at DATETIME, finished_at DATETIME, duration_ms INTEGER,
    http_status INTEGER, pages_fetched INTEGER, rows_fetched INTEGER, rows_written INTEGER,
    truncated INTEGER DEFAULT 0, status TEXT, error TEXT, url_redacted TEXT, target_table TEXT, schema_drift INTEGER DEFAULT 0)`)
}

// 075 publisher 域表兜底（ddl_sqlite 转换集缺）
const tables0 = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
if (!tables0.has('api_sync_job')) db.exec(`CREATE TABLE IF NOT EXISTS api_sync_job (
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
if (!tables0.has('api_sync_run')) db.exec(`CREATE TABLE IF NOT EXISTS api_sync_run (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, job_id BIGINT, job_code TEXT,
  conn_name TEXT, trigger TEXT, started_at DATETIME, finished_at DATETIME, duration_ms INTEGER,
  http_status INTEGER, pages_fetched INTEGER, rows_fetched INTEGER, rows_written INTEGER,
  truncated INTEGER DEFAULT 0, status TEXT, error TEXT, url_redacted TEXT, target_table TEXT, schema_drift INTEGER DEFAULT 0)`)

let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) }
  else { fail++; console.log('  FAIL', name, String(extra ?? '').slice(0, 160)) }
}

// datasource + job
const dsId = sw.createDatasource(db, { code: 'jmsrc', name: '冒烟源', type: 'api', host: 'http://127.0.0.1:9', port: 0, auth_type: 'none' }, { protect: (b) => b, unprotect: (b) => b }).id
const j1 = sw.createJob(db, dsId, { code: 'jmjob', name: '冒烟作业', path: '/orders', rows_path: 'data', page_mode: 'page', page_param: { page_param: 'page', size_param: 'pageSize', size: 2 }, target_table: 'api_jm_orders', max_rows: 100 }, 'api_jm_')
assert('createJob', j1.code === 'jmjob' && j1.enabled === true)
const ju = sw.updateJob(db, j1.id, { name: '冒烟作业改', interval_minutes: 30 })
assert('updateJob', ju.name === '冒烟作业改' && ju.interval_minutes === 30)
const jt = sw.toggleJob(db, j1.id, false)
assert('toggleJob disabled', jt.enabled === false)
const jt2 = sw.toggleJob(db, j1.id, true)
assert('toggleJob enabled', jt2.enabled === true)

// 模拟源（page 分页 2 页：2+1）
const orders = [
  { 订单号: 'SO-1', 客户: '客户A', 金额: 100 },
  { 订单号: 'SO-2', 客户: '客户B', 金额: 200 },
  { 订单号: 'SO-3', 客户: '客户A', 金额: 300 },
]
let page = 0
const src = createServer((req, res) => {
  page += 1
  const data = page === 1 ? orders.slice(0, 2) : orders.slice(2)
  res.writeHead(200, { 'Content-Type': 'application/json' })
  res.end(JSON.stringify({ data }))
})
await new Promise((r) => src.listen(0, '127.0.0.1', r))
const sport = src.address().port
// 把 job 指向模拟源
db.prepare('UPDATE datasource SET host = ? WHERE id = ?').run('http://127.0.0.1:' + sport, dsId)

const { implement } = await import('./tools.js')
const impl = implement(db, { readdirSync, readFileSync, statSync, mkdirSync, existsSync: (p) => { try { statSync(p); return true } catch { return false } } }, { home: HOME })
const run = await impl.api_sync({ job_id: j1.id })
assert('api_sync 拉取落库（2 页 3 行）', run.ok === true && run.rows_written === 3 && run.pages === 2, JSON.stringify(run))
const runs = sw.listJobRuns(db, j1.id, 10)
assert('listJobRuns 历史', runs.items.length >= 1 && runs.items[0].rows_written === 3)
const wh = new DatabaseSync(join(HOME, 'data', 'm10warehouse.db'), { readOnly: true })
const n = wh.prepare('SELECT COUNT(*) AS n FROM api_jm_orders').get().n
wh.close()
assert('warehouse 行数=3', Number(n) === 3, String(n))
const jd = sw.deleteJob(db, HOME, j1.id)
assert('deleteJob 联动删表', jd.deleted === true)
const wh2 = new DatabaseSync(join(HOME, 'data', 'm10warehouse.db'), { readOnly: true })
let whExists = true
try { wh2.prepare("SELECT COUNT(*) FROM api_jm_orders").get() } catch { whExists = false }
wh2.close()
assert('warehouse 表已删', whExists === false)

src.close()
db.close(); rmSync(HOME, { recursive: true, force: true })
console.log(`jobs mgmt e2e: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
