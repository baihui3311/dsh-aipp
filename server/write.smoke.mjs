// store_write e2e：datasources/api-connections 管理写面（临时库）
import { mkdtempSync, rmSync, mkdirSync, readdirSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import * as dpapi from './dpapi.js'
import * as sw from './store_write.js'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const ddlDir = join(repo, 'scripts', 'ddl_sqlite')
const HOME = mkdtempSync(join(tmpdir(), 'm10-wtest-'))
mkdirSync(HOME + '/data', { recursive: true })
const db = openDb(HOME + '/data/m10agent.db')
for (const f of readdirSync(ddlDir).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(ddlDir, f), 'utf8')) } catch { /* 方言/幂等跳过 */ }
}
const wfCols = new Set(db.prepare('PRAGMA table_info(webapp_file)').all().map((c) => c.name))
if (!wfCols.has('provenance')) db.exec("ALTER TABLE webapp_file ADD COLUMN provenance NVARCHAR(10) NOT NULL DEFAULT 'sample'")
const kbDocCols = new Set(db.prepare('PRAGMA table_info(kb_doc)').all().map((c) => c.name))
if (!kbDocCols.has('is_active')) db.exec('ALTER TABLE kb_doc ADD COLUMN is_active BIT NOT NULL DEFAULT 1')
// 075 publisher 域表（ddl_sqlite 转换集缺）——冒烟补最小形态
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
if (!tables0.has('datasource_grant')) db.exec(`CREATE TABLE IF NOT EXISTS datasource_grant (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, datasource_id INTEGER NOT NULL)`)
if (!tables0.has('publish_log')) db.exec(`CREATE TABLE IF NOT EXISTS publish_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, entry_id BIGINT,
  action NVARCHAR(20), actor NVARCHAR(50), detail_json TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP)`)
// CK_ds_auth/CK_ds_type 旧约束在真实库已放宽（api/none 类型迁移）——冒烟同步放宽
{
  const dsCols = db.prepare('PRAGMA table_info(datasource)').all()
  const colDefs = dsCols.map((c) => `"${c.name}" ${c.type}${c.pk ? ' PRIMARY KEY' + (c.type.toUpperCase() === 'INTEGER' ? ' AUTOINCREMENT' : '') : ''}${c.notnull && !c.pk ? ' NOT NULL' : ''}${c.dflt_value ? ' DEFAULT ' + c.dflt_value : ''}`).join(', ')
  const colNames = dsCols.map((c) => `"${c.name}"`).join(', ')
  db.exec(`CREATE TABLE datasource_new (${colDefs})`)
  db.exec(`INSERT INTO datasource_new (${colNames}) SELECT ${colNames} FROM datasource`)
  db.exec('DROP TABLE datasource')
  db.exec('ALTER TABLE datasource_new RENAME TO datasource')
}
let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) }
  else { fail++; console.log('  FAIL', name, String(extra ?? '').slice(0, 150)) }
}
const r1 = sw.createDatasource(db, { code: 'erp-x', name: 'ERP主库', type: 'mssql', host: 'localhost', port: 1433, database: 'M10CloudBH', auth_type: 'sql', username: 'u', password: 'p' }, dpapi)
assert('create datasource', !!r1.id)
const r2 = sw.updateDatasource(db, { id: r1.id, name: 'ERP主库2' }, dpapi)
assert('update name-only keeps fields', r2.changed_fields.includes('name') && !r2.changed_fields.includes('password'))
const r3 = sw.updateDatasource(db, { id: r1.id, host: '192.168.0.111' }, dpapi)
assert('update config-change', r3.changed_fields.includes('host'))
const r4 = sw.deleteDatasource(db, r1.id, false)
assert('delete datasource', r4.deleted === true)
const r5 = sw.createApiConnection(db, { code: 'erp001', name: '销售源', base_url: 'http://127.0.0.1:61173', auth_type: 'none' }, dpapi)
assert('create api-connection', !!r5.id)
const dup = sw.createApiConnection(db, { code: 'dup', name: 'd', base_url: 'http://127.0.0.1:3900/api/orders', auth_type: 'none' }, dpapi)
assert('path base_url rejected', dup.status === 400 && dup.json.code === 40001)
const r7 = sw.deleteApiConnection(db, HOME, r5.id, true)
console.log('[dbg] before-assert rows:', JSON.stringify(db.prepare('SELECT id, type, code FROM datasource').all()))
assert('delete api-connection', r7.deleted === true, JSON.stringify(r7))
db.close(); rmSync(HOME, { recursive: true, force: true })
console.log(`store_write e2e: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
