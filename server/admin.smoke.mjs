// admin 写面 e2e：categories/orgs/configs/i18n/memory/agents/apps/webapps/
// refresh-tasks/discovery/warehouse/dry-run/snapshot/grants/views/templates/kb
import { mkdtempSync, mkdirSync, rmSync, readdirSync, readFileSync, statSync, existsSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { DatabaseSync } from 'node:sqlite'
import { createServer } from 'node:http'
import { openDb } from './sqlite.js'
import { createRoutes } from './routes.js'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const HOME = mkdtempSync(join(tmpdir(), 'm10-adm-'))
mkdirSync(HOME + '/data', { recursive: true })
const db = openDb(HOME + '/data/m10agent.db')
for (const f of readdirSync(join(repo, 'scripts', 'ddl_sqlite')).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(repo, 'scripts', 'ddl_sqlite', f), 'utf8')) } catch { /* 方言跳过 */ }
}
// 补列（ddl_sqlite 转换集落后于真实库迁移——列集对齐真实库 PRAGMA）
function ensureCols(table, cols) {
  const have = new Set(db.prepare(`PRAGMA table_info(${table})`).all().map((c) => c.name))
  for (const [name, ddl] of Object.entries(cols)) if (!have.has(name)) db.exec(`ALTER TABLE ${table} ADD COLUMN ${name} ${ddl}`)
}
ensureCols('sys_dept', { level: 'INTEGER NOT NULL DEFAULT 1' })
ensureCols('app_category', { group_id: 'INT', company_id: 'INT' })
ensureCols('app_entry', {
  kind: "NVARCHAR(20) NOT NULL DEFAULT 'agent'", webapp_id: 'INT',
  source: "NVARCHAR(20) NOT NULL DEFAULT 'catalog'", description: 'TEXT',
})
ensureCols('kb_base', { visibility_json: 'TEXT', owner_user_id: 'INT DEFAULT 1', is_active: 'BIT NOT NULL DEFAULT 1', deleted_at: 'DATETIME' })
ensureCols('kb_doc', { visibility_json: 'TEXT', owner_user_id: 'INT DEFAULT 1', is_active: 'BIT NOT NULL DEFAULT 1', deleted_at: 'DATETIME' })
ensureCols('webapp_file', { provenance: "NVARCHAR(10) NOT NULL DEFAULT 'sample'" })
// CK_kb_doc_ext 旧约束在真实库已放宽（+md）——冒烟重建去 CK
{
  const kbCols = db.prepare('PRAGMA table_info(kb_doc)').all()
  const colDefs = kbCols.map((c) => `"${c.name}" ${c.type}${c.pk ? ' PRIMARY KEY' + (c.type.toUpperCase() === 'INTEGER' ? ' AUTOINCREMENT' : '') : ''}${c.notnull && !c.pk ? ' NOT NULL' : ''}${c.dflt_value ? ' DEFAULT ' + c.dflt_value : ''}`).join(', ')
  const colNames = kbCols.map((c) => `"${c.name}"`).join(', ')
  db.exec(`CREATE TABLE kb_doc_new (${colDefs})`)
  db.exec(`INSERT INTO kb_doc_new (${colNames}) SELECT ${colNames} FROM kb_doc`)
  db.exec('DROP TABLE kb_doc')
  db.exec('ALTER TABLE kb_doc_new RENAME TO kb_doc')
}
// 兜底表（ddl_sqlite 转换集缺失，列集对齐真实库）
db.exec(`CREATE TABLE IF NOT EXISTS sys_i18n (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT NOT NULL DEFAULT 1, ns NVARCHAR(50) NOT NULL,
  i18n_key NVARCHAR(200) NOT NULL, locale NVARCHAR(10) NOT NULL, text NVARCHAR(500) NOT NULL,
  source NVARCHAR(20) NOT NULL DEFAULT 'manual', updated_at DATETIME2(3) NOT NULL DEFAULT CURRENT_TIMESTAMP)`)
db.exec(`CREATE TABLE IF NOT EXISTS webapp_refresh_task (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, webapp_id INTEGER NOT NULL,
  datasource_id INTEGER NOT NULL, sql TEXT NOT NULL, interval_minutes INTEGER NOT NULL DEFAULT 60,
  enabled INTEGER NOT NULL DEFAULT 1, row_limit INTEGER NOT NULL DEFAULT 500,
  last_run_at DATETIME, last_status NVARCHAR(20), last_error TEXT, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)`)
db.exec(`CREATE TABLE IF NOT EXISTS kb_grant (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT NOT NULL DEFAULT 1, scope_type TEXT NOT NULL,
  scope_id INT NOT NULL, subject_type TEXT NOT NULL, subject_id INT NOT NULL, perm TEXT NOT NULL,
  granted_by INT NOT NULL DEFAULT 1, granted_at DATETIME2(3) NOT NULL DEFAULT CURRENT_TIMESTAMP, expire_at DATETIME2(3))`)
// CK 放宽（对齐真实库迁移）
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
async function call(method, p, body, headers) {
  const [base, qs] = p.split('?')
  const r = await handler({ method, path: '/m10' + base, query: new URLSearchParams(qs || ''), body: body == null ? undefined : (typeof body === 'string' || Buffer.isBuffer(body) ? body : JSON.stringify(body)), headers: headers || {} })
  return r
}
const j = (r) => r.json && r.json.data

// ---- categories ----
const c1 = await call('POST', '/api/v1/sys/categories', { name: '报表', group_code: 'ai-brain', sort: 3 })
assert('category create', c1.status === 200 && j(c1).code.startsWith('cat_') && j(c1).name === '报表', JSON.stringify(c1.json))
const catId = j(c1).id
const c2 = await call('POST', '/api/v1/sys/categories', { name: '报表' })
assert('category dup 40901', c2.status === 409 && c2.json.code === 40901, JSON.stringify(c2.json))
const c3 = await call('PUT', '/api/v1/sys/categories/' + catId, { name: '报表2', sort: 9 })
assert('category update', c3.status === 200 && j(c3).name === '报表2' && j(c3).sort === 9, JSON.stringify(c3.json))
const c4 = await call('DELETE', '/api/v1/sys/categories/' + catId)
assert('category delete', c4.status === 200 && j(c4).deleted === true, JSON.stringify(c4.json))

// ---- orgs ----
const o1 = await call('POST', '/api/v1/orgs', { code: 'hq', name: '集团' })
assert('org root level1', o1.status === 200 && j(o1).level === 1 && j(o1).parent_id === null, JSON.stringify(o1.json))
const o2 = await call('POST', '/api/v1/orgs', { code: 'sales', name: '销售部', parent_id: j(o1).id })
assert('org child level2', j(o2).level === 2, JSON.stringify(o2.json))
const o3 = await call('POST', '/api/v1/orgs', { code: 'east', name: '华东组', parent_id: j(o2).id })
const o4 = await call('POST', '/api/v1/orgs', { code: 'deep', name: '四级', parent_id: j(o3).id })
assert('org >3 levels rejected', o4.status === 400 && o4.json.code === 40001, JSON.stringify(o4.json))
const o5 = await call('PUT', '/api/v1/orgs/' + j(o1).id + '/move', { new_parent_id: j(o3).id })
assert('org move cycle rejected', o5.status === 400, JSON.stringify(o5.json))
const o6 = await call('DELETE', '/api/v1/orgs/' + j(o1).id)
assert('org delete with children rejected', o6.status === 400, JSON.stringify(o6.json))
const o7 = await call('PUT', '/api/v1/orgs/' + j(o2).id + '/status', { status: 'disabled' })
assert('org disable', j(o7).status === 'disabled', JSON.stringify(o7.json))

// ---- configs ----
const k1 = await call('POST', '/api/v1/configs', { group_code: 'ui', cfg_key: 'theme', cfg_value: 'dark', value_type: 'int' })
assert('config int mismatch 40001', k1.status === 400 && k1.json.code === 40001, JSON.stringify(k1.json))
const k2 = await call('POST', '/api/v1/configs', { group_code: 'ui', cfg_key: 'theme', cfg_value: 'dark', value_type: 'string', description: '主题' })
assert('config create', k2.status === 200 && j(k2).cfg_key === 'theme', JSON.stringify(k2.json))
const k3 = await call('POST', '/api/v1/configs', { group_code: 'ui', cfg_key: 'theme', cfg_value: 'x' })
assert('config dup 40901', k3.status === 409, JSON.stringify(k3.json))
const k4 = await call('PUT', '/api/v1/configs/ui/theme', { cfg_value: 'light' })
assert('config update', j(k4).cfg_value === 'light', JSON.stringify(k4.json))
const k5 = await call('DELETE', '/api/v1/configs/x/command.confirm_expire_hours')
assert('config protected 40001', k5.status === 400 && k5.json.code === 40001, JSON.stringify(k5.json))
const k6 = await call('DELETE', '/api/v1/configs/ui/theme')
assert('config delete', j(k6).deleted === true, JSON.stringify(k6.json))

// ---- i18n / memory ----
const i1 = await call('PUT', '/api/v1/i18n/entry', { ns: 'gallery', key: 'title', locale: 'zh-CN', text: '画廊' })
assert('i18n upsert', j(i1).source === 'manual', JSON.stringify(i1.json))
const i2 = await call('POST', '/api/v1/i18n/seed', {})
assert('i18n seed', i2.status === 200 && typeof j(i2).added === 'number', JSON.stringify(i2.json))
db.prepare("INSERT INTO chat_memory (tenant_id, user_id, session_id, content, embedding, content_tokens) VALUES (1, 1, NULL, '记事一', NULL, 3)").run()
const m1 = await call('POST', '/api/v1/memory/clear', {})
assert('memory clear', j(m1).removed >= 1, JSON.stringify(m1.json))
const m2 = await call('POST', '/api/v1/memory/consolidate', {})
assert('memory consolidate', j(m2).scheduled === false, JSON.stringify(m2.json))

// ---- agents + apps ----
const a1 = await call('POST', '/api/v1/agents', { code: 'sales-agent', name: '销售助手', system_prompt: '你是销售助手', report_enabled: true })
assert('agent create draft v1', a1.status === 200 && j(a1).status === 'draft' && j(a1).version === 1, JSON.stringify(a1.json))
const agentId = j(a1).id
const a2 = await call('POST', '/api/v1/agents', { code: 'sales-agent', name: 'x', system_prompt: 'x' })
assert('agent dup 40901', a2.status === 409, JSON.stringify(a2.json))
const a3 = await call('PUT', '/api/v1/agents/' + agentId, { name: '销售助手2', memory_enabled: true })
assert('agent update v2', j(a3).version === 2 && j(a3).name === '销售助手2' && j(a3).memory_enabled === true, JSON.stringify(a3.json))
const a4 = await call('POST', '/api/v1/agents/' + agentId + '/publish', {})
assert('agent publish', j(a4).status === 'published', JSON.stringify(a4.json))
const a5 = await call('POST', '/api/v1/agents/' + agentId + '/offline', {})
assert('agent offline', j(a5).status === 'offline', JSON.stringify(a5.json))

// 分类重建（前面删了）
const cat2 = await call('POST', '/api/v1/sys/categories', { name: '默认分类' })
const app1 = await call('POST', '/api/v1/apps', { agent_code: 'sales-agent', category_id: j(cat2).id, display_name: '销售应用', preset_prompts: ['你好'] })
assert('app create draft', app1.status === 200 && j(app1).publish_status === 'draft' && j(app1).agent_name === '销售助手2', JSON.stringify(app1.json))
const appId = j(app1).id
await call('POST', '/api/v1/agents/' + agentId + '/publish', {})
const app2 = await call('POST', '/api/v1/apps/' + appId + '/publish', {})
assert('app publish', j(app2).publish_status === 'published', JSON.stringify(app2.json))
const app3 = await call('PUT', '/api/v1/apps/' + appId, { agent_code: 'sales-agent', category_id: j(cat2).id, display_name: '销售应用改' })
assert('app update', j(app3).display_name === '销售应用改', JSON.stringify(app3.json))

// ---- webapps + refresh-tasks ----
const w1 = await call('POST', '/api/v1/webapps', { artifact_id: 9999 })
assert('webapp missing artifact 40001', w1.status === 400, JSON.stringify(w1.json))
db.prepare("INSERT INTO artifact (tenant_id, session_id, message_id, kind, title, storage_key, meta_json, created_by, created_at) VALUES (1, 1, 1, 'report', '报表', '', '{}', 1, ?)").run(Date.now())
const artRow = db.prepare('SELECT id FROM artifact ORDER BY id DESC LIMIT 1').get()
const w2 = await call('POST', '/api/v1/webapps', { artifact_id: artRow.id, title: '销售看板' })
assert('webapp create', w2.status === 200 && j(w2).title === '销售看板', JSON.stringify(w2.json))
const webappId = j(w2).id
// refresh task：sqlite 源（本临时 db 文件）真跑
const sqliteDs = await call('POST', '/api/v1/datasources', { code: 'adm-sqlite', name: '临时SQLite', type: 'sqlite', host: join(HOME, 'data', 'm10agent.db'), port: 0 })
const dsSqliteId = j(sqliteDs).id
const rt1 = await call('POST', '/api/v1/webapp-refresh-tasks', { webapp_id: webappId, datasource_id: dsSqliteId, sql: 'DELETE FROM agent' })
assert('refresh task sql guard', rt1.status === 400, JSON.stringify(rt1.json))
const rt2 = await call('POST', '/api/v1/webapp-refresh-tasks', { webapp_id: webappId, datasource_id: dsSqliteId, sql: 'SELECT code, name FROM agent' })
assert('refresh task create', rt2.status === 200, JSON.stringify(rt2.json))
const rt3 = await call('POST', '/api/v1/webapp-refresh-tasks/' + j(rt2).id + '/run', {})
assert('refresh task run sqlite', rt3.status === 200 && j(rt3).ok === true && j(rt3).rows.length >= 1, JSON.stringify(rt3.json))
const rt4 = await call('PUT', '/api/v1/webapp-refresh-tasks/' + j(rt2).id, { enabled: false })
assert('refresh task update', rt4.status === 200, JSON.stringify(rt4.json))
const rt5 = await call('DELETE', '/api/v1/webapp-refresh-tasks/' + j(rt2).id)
assert('refresh task delete', j(rt5).deleted === true, JSON.stringify(rt5.json))

// ---- discovery ----
const d1 = await call('PUT', '/api/v1/discovery/config', { url: 'portal.example.com/x', note: '入口' })
assert('discovery url normalize', j(d1).url === 'https://portal.example.com/x', JSON.stringify(d1.json))
const d2 = await call('PUT', '/api/v1/discovery/config', { url: 'javascript:alert(1)' })
assert('discovery dangerous rejected', d2.status === 400, JSON.stringify(d2.json))

// ---- api-connections warehouse / dry-run / snapshot ----
const wh1 = await call('POST', '/api/v1/api-connections/warehouse', {})
assert('warehouse ensure created', j(wh1).created === true && j(wh1).code === 'warehouse', JSON.stringify(wh1.json))
const wh2 = await call('POST', '/api/v1/api-connections/warehouse', {})
assert('warehouse ensure idempotent', j(wh2).created === false && j(wh2).id === j(wh1).id, JSON.stringify(wh2.json))

const orders = [{ 订单号: 'S1', 金额: 10 }, { 订单号: 'S2', 金额: 20 }, { 订单号: 'S3', 金额: 30 }]
const src = createServer((rq, rs) => {
  const u = new URL(rq.url, 'http://x')
  const pg = Number(u.searchParams.get('page') || 1)
  rs.writeHead(200, { 'Content-Type': 'application/json' })
  rs.end(JSON.stringify({ data: pg === 1 ? orders.slice(0, 2) : orders.slice(2) }))
})
await new Promise((r) => src.listen(0, '127.0.0.1', r))
const sport = src.address().port
const apiDs = await call('POST', '/api/v1/api-connections', { code: 'admapi', name: '冒烟API', base_url: 'http://127.0.0.1:' + sport, auth_type: 'none' })
const apiDsId = j(apiDs).id
const dr1 = await call('POST', '/api/v1/api-connections/dry-run', { datasource_id: apiDsId, path: '/orders', rows_path: 'data', page_mode: 'page', page_param: { page_param: 'page', size_param: 'pageSize', size: 2 }, max_preview: 3 })
assert('dry-run 3 rows 2 pages', dr1.status === 200 && j(dr1).rows_total === 3 && j(dr1).pages === 2 && j(dr1).envelope_keys.join() === 'data', JSON.stringify(dr1.json))
const jb1 = await call('POST', '/api/v1/api-connections/jobs', { datasource_id: apiDsId, code: 'admjob', name: '冒烟作业', path: '/orders', rows_path: 'data', page_mode: 'page', page_param: { page_param: 'page', size_param: 'pageSize', size: 2 }, target_table: 'api_adm_orders', max_rows: 100 })
const jobId = j(jb1).id
await call('POST', '/api/v1/api-connections/jobs/' + jobId + '/run')
const dr2 = await call('POST', '/api/v1/api-connections/jobs/' + jobId + '/dry-run?max_preview=2')
assert('job dry-run', dr2.status === 200 && j(dr2).rows_total === 3 && j(dr2).preview.length === 2, JSON.stringify(dr2.json))
const sn1 = await call('POST', '/api/v1/api-connections/jobs/' + jobId + '/snapshot', { webapp_id: webappId, row_limit: 2 })
assert('snapshot 2 rows', sn1.status === 200 && j(sn1).rows === 2 && j(sn1).table === 'api_adm_orders', JSON.stringify(sn1.json))
const wf = db.prepare("SELECT content, provenance FROM webapp_file WHERE webapp_id = ? AND name = 'data'").get(webappId)
assert('snapshot webapp_file 落行', wf && wf.provenance === 'api' && wf.content.includes('M10_DATA_FILES'), wf && wf.content.slice(0, 80))

// ---- datasource grants / views / templates ----
const g1 = await call('POST', '/api/v1/datasources/' + apiDsId + '/grants', { user_id: 1 })
assert('grant bind', g1.status === 200 && j(g1).user_id === 1, JSON.stringify(g1.json))
const g2 = await call('POST', '/api/v1/datasources/' + apiDsId + '/grants', { user_id: 1 })
assert('grant dup 40901', g2.status === 409, JSON.stringify(g2.json))
const v1 = await call('POST', '/api/v1/datasources/' + apiDsId + '/views', { view_name: 'vw_orders', display_name: '订单视图' })
assert('view register (api 免两段式)', v1.status === 200 && j(v1).status === 'active', JSON.stringify(v1.json))
const viewId = j(v1).id
const v2 = await call('DELETE', '/api/v1/datasources/' + apiDsId + '/views/' + viewId)
assert('view unregister', v2.status === 200, JSON.stringify(v2.json))
const t1 = await call('POST', '/api/v1/datasources/' + apiDsId + '/templates', { code: 'ord-by-amt', name: '按金额查订单', sql_text: 'SELECT * FROM x WHERE amt > {{min_amt}}', params: [{ name: 'min_amt', type: 'int', required: true }] })
assert('template create', t1.status === 200 && j(t1).code === 'ord-by-amt', JSON.stringify(t1.json))
const tplId = j(t1).id
const t2 = await call('POST', '/api/v1/datasources/' + apiDsId + '/templates/' + tplId + '/test', { params: { min_amt: 'abc' } })
assert('template test int 校验 40001', t2.status === 400 && t2.json.code === 40001, JSON.stringify(t2.json))
const t3 = await call('PUT', '/api/v1/datasources/' + apiDsId + '/table-regs', { table_names: ['Orders', 'orders', 'Customers'] })
assert('table-regs lower 去重', t3.status === 200 && j(t3).length === 2, JSON.stringify(t3.json))

// ---- kb 写面 ----
const kb1 = await call('POST', '/api/v1/kb/bases', { name: '销售手册', description: '产品资料' })
assert('kb base create', kb1.status === 200 && j(kb1).embedding_model === 'bge-m3', JSON.stringify(kb1.json))
const kbId = j(kb1).id
const md = '# 手册\n\nM10 发布台支持 api_sync 同步数据。'
const up1 = await call('POST', '/api/v1/kb/bases/' + kbId + '/docs', { file_name: 'manual.md', content_text: md })
assert('kb doc ingest (JSON 兜底)', up1.status === 200 && j(up1).parse_status === 'parsed', JSON.stringify(up1.json))
const docId = j(up1).id
// multipart 形态上传
const boundary = '----b10'
const mpBody = Buffer.concat([
  Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="memo.md"\r\nContent-Type: text/markdown\r\n\r\n`),
  Buffer.from('# 备忘\n\n第二份文档内容 kb_doc', 'utf8'),
  Buffer.from(`\r\n--${boundary}--\r\n`),
])
const up2 = await call('POST', '/api/v1/kb/bases/' + kbId + '/docs', mpBody, { 'content-type': 'multipart/form-data; boundary=' + boundary })
assert('kb doc ingest (multipart)', up2.status === 200 && j(up2).file_name === 'memo.md', JSON.stringify(up2.json))
const ks1 = await call('POST', '/api/v1/kb/search', { query: 'api_sync 同步' })
assert('kb search 命中', ks1.status === 200 && (j(ks1).results || j(ks1).items || []).length >= 1, JSON.stringify(ks1.json).slice(0, 200))
const rp1 = await call('POST', '/api/v1/kb/docs/' + docId + '/reparse', {})
assert('kb doc reparse', rp1.status === 200 && j(rp1).parse_status === 'parsed', JSON.stringify(rp1.json))
const gr1 = await call('POST', '/api/v1/kb/grants', { base_id: kbId, subject_type: 'user', subject_id: 1, perm: 'read' })
assert('kb grant add', j(gr1).added === true, JSON.stringify(gr1.json))
const gr2 = await call('POST', '/api/v1/kb/grants', { base_id: kbId, subject_type: 'user', subject_id: 1, perm: 'read' })
assert('kb grant dup added:false', j(gr2).added === false, JSON.stringify(gr2.json))
const gr3 = await call('DELETE', '/api/v1/kb/grants/' + j(gr1).id)
assert('kb grant revoke', j(gr3).deleted === true, JSON.stringify(gr3.json))
const bd1 = await call('POST', '/api/v1/kb/bases/' + kbId + '/bindings', { agent_code: 'sales-agent' })
assert('kb bind', j(bd1).bound === true, JSON.stringify(bd1.json))
const kb2 = await call('DELETE', '/api/v1/kb/bases/' + kbId)
assert('kb delete bound 40902', kb2.status === 409, JSON.stringify(kb2.json))
const bd2 = await call('DELETE', '/api/v1/kb/bases/' + kbId + '/bindings/sales-agent')
assert('kb unbind', j(bd2).unbound === true, JSON.stringify(bd2.json))
const kb3 = await call('DELETE', '/api/v1/kb/bases/' + kbId)
assert('kb soft delete', j(kb3).deleted === true, JSON.stringify(kb3.json))
const kb4 = await call('POST', '/api/v1/kb/bases/' + kbId + '/purge', {})
assert('kb purge', j(kb4).purged === true, JSON.stringify(kb4.json))
const kb5 = await call('POST', '/api/v1/kb/bases', { name: '回收站库' })
const kb5Id = j(kb5).id
const kb6 = await call('POST', '/api/v1/kb/bases/' + kb5Id + '/restore', {})
assert('kb restore 未删库 40001', kb6.status === 400, JSON.stringify(kb6.json))
const f1 = await call('POST', '/api/v1/kb/folders', { name: 'x', path: 'D:/definitely/not/exist-dir-xyz' })
assert('kb folder path 校验 40001', f1.status === 400, JSON.stringify(f1.json))
const f2 = await call('POST', '/api/v1/kb/folders', { name: '共享目录', path: HOME })
assert('kb folder create', f2.status === 200 && j(f2).enabled === true, JSON.stringify(f2.json))
const f3 = await call('DELETE', '/api/v1/kb/folders/' + j(f2).id)
assert('kb folder delete', j(f3).deleted === true, JSON.stringify(f3.json))

src.close()
db.close(); rmSync(HOME, { recursive: true, force: true })
console.log(`admin write e2e: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
