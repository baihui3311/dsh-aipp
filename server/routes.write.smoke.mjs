// routes 数据面写面 e2e：POST/PUT/DELETE datasources + api-connections + jobs + run + toggle
import { mkdtempSync, mkdirSync, rmSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { DatabaseSync } from 'node:sqlite'
import { createServer } from 'node:http'
import { openDb } from './sqlite.js'
import { createRoutes } from './routes.js'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const HOME = mkdtempSync(join(tmpdir(), 'm10-rw-'))
mkdirSync(HOME + '/data', { recursive: true })
const db = openDb(HOME + '/data/m10agent.db')
for (const f of readdirSync(join(repo, 'scripts', 'ddl_sqlite')).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(repo, 'scripts', 'ddl_sqlite', f), 'utf8')) } catch { /* 方言跳过 */ }
}
// CK 放宽（对齐真实库迁移）+ 075 兜底
{
  const dsCols = db.prepare('PRAGMA table_info(datasource)').all()
  const colDefs = dsCols.map((c) => `"${c.name}" ${c.type}${c.pk ? ' PRIMARY KEY' + (c.type.toUpperCase() === 'INTEGER' ? ' AUTOINCREMENT' : '') : ''}${c.notnull && !c.pk ? ' NOT NULL' : ''}${c.dflt_value ? ' DEFAULT ' + c.dflt_value : ''}`).join(', ')
  const colNames = dsCols.map((c) => `"${c.name}"`).join(', ')
  db.exec(`CREATE TABLE datasource_new (${colDefs})`)
  db.exec(`INSERT INTO datasource_new (${colNames}) SELECT ${colNames} FROM datasource`)
  db.exec('DROP TABLE datasource')
  db.exec('ALTER TABLE datasource_new RENAME TO datasource')
}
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
  else { fail++; console.log('  FAIL', name, String(extra ?? '').slice(0, 200)) }
}
const handler = createRoutes({ db, distDir: null, prefix: '/m10', home: HOME })
async function call(method, p, body) {
  const [base, qs] = p.split('?')
  const r = await handler({ method, path: '/m10' + base, query: new URLSearchParams(qs || ''), body: body ? JSON.stringify(body) : undefined, headers: {} })
  return r
}

// datasources 写
const c1 = await call('POST', '/api/v1/datasources', { code: 'rwsrc', name: '路由源', type: 'mssql', host: 'localhost', port: 1433, database: 'DB1', auth_type: 'sql', username: 'u', password: 'p' })
assert('POST datasources', c1.status === 200 && c1.json.data.id >= 1, JSON.stringify(c1.json))
const dsId = c1.json.data.id
const c2 = await call('PUT', '/api/v1/datasources/' + dsId, { name: '路由源2' })
assert('PUT datasources', c2.status === 200 && c2.json.data.changed_fields.includes('name'), JSON.stringify(c2.json))
const c2b = await call('POST', '/api/v1/datasources/' + dsId + '/test', {})
assert('POST datasources test (mssql pending)', c2b.status === 200 && c2b.json.data.reason_code === 'pending-node-dialect', JSON.stringify(c2b.json))
const c3 = await call('DELETE', '/api/v1/datasources/' + dsId)
assert('DELETE datasources', c3.status === 200 && c3.json.data.deleted === true, JSON.stringify(c3.json))
const c4 = await call('POST', '/api/v1/datasources', { code: 'BAD', name: 'x', type: 'mssql', host: 'h', database: 'd' })
assert('POST datasources 校验 400', c4.status === 400 && c4.json.code === 40001, JSON.stringify(c4.json))

// api-connections 写
const a1 = await call('POST', '/api/v1/api-connections', { code: 'rwapi', name: '路由连接', base_url: 'http://127.0.0.1:9', auth_type: 'none' })
assert('POST api-connections', a1.status === 200 && a1.json.data.id >= 1, JSON.stringify(a1.json))
const connId = a1.json.data.id

// 模拟源（page 2 页 3 行）
const orders = [
  { 订单号: 'SO-1', 金额: 100 }, { 订单号: 'SO-2', 金额: 200 }, { 订单号: 'SO-3', 金额: 300 },
]
let page = 0
const src = createServer((rq, rs) => {
  page += 1
  const data = page === 1 ? orders.slice(0, 2) : orders.slice(2)
  rs.writeHead(200, { 'Content-Type': 'application/json' })
  rs.end(JSON.stringify({ data }))
})
await new Promise((r) => src.listen(0, '127.0.0.1', r))
const sport = src.address().port
db.prepare('UPDATE datasource SET host = ? WHERE id = ?').run('http://127.0.0.1:' + sport, connId)

const j1 = await call('POST', '/api/v1/api-connections/jobs', { datasource_id: connId, code: 'rwjob', name: '路由作业', path: '/orders', rows_path: 'data', page_mode: 'page', page_param: { page_param: 'page', size_param: 'pageSize', size: 2 }, target_table: 'api_rw_orders', max_rows: 100 })
assert('POST api-connections/jobs', j1.status === 200 && j1.json.data.code === 'rwjob', JSON.stringify(j1.json))
const jobId = j1.json.data.id
const jt = await call('PUT', '/api/v1/api-connections/jobs/' + jobId + '/toggle', { enabled: false })
assert('PUT jobs toggle off', jt.status === 200 && jt.json.data.enabled === false, JSON.stringify(jt.json))
await call('PUT', '/api/v1/api-connections/jobs/' + jobId + '/toggle', { enabled: true })
const ju = await call('PUT', '/api/v1/api-connections/jobs/' + jobId, { name: '路由作业改', interval_minutes: 30 })
assert('PUT jobs update', ju.status === 200 && ju.json.data.name === '路由作业改', JSON.stringify(ju.json))
const run = await call('POST', '/api/v1/api-connections/jobs/' + jobId + '/run')
assert('POST jobs run（2 页 3 行）', run.status === 200 && run.json.data.rows_written === 3 && run.json.data.pages === 2, JSON.stringify(run.json))
const wh = new DatabaseSync(join(HOME, 'data', 'm10warehouse.db'), { readOnly: true })
const n = Number(wh.prepare('SELECT COUNT(*) AS n FROM api_rw_orders').get().n)
wh.close()
assert('warehouse 行数=3', n === 3, String(n))
const jd = await call('DELETE', '/api/v1/api-connections/jobs/' + jobId)
assert('DELETE jobs', jd.status === 200 && jd.json.data.deleted === true, JSON.stringify(jd.json))
const ac = await call('DELETE', '/api/v1/api-connections/' + connId + '?force=true')
assert('DELETE api-connections force', ac.status === 200 && ac.json.data.deleted === true, JSON.stringify(ac.json))

// 错误传播（写面 throw → 结构化 4xx，不炸 handler）
const je = await call('POST', '/api/v1/api-connections/jobs', { datasource_id: 999999, code: 'x1', name: 'n', path: '/x' })
assert('jobs 数据源不存在 404/400', je.status === 404 || je.status === 400, JSON.stringify(je))

src.close()
db.close(); rmSync(HOME, { recursive: true, force: true })
console.log(`routes write e2e: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
