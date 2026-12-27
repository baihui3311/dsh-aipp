// 数据面管理写层（阶段 7）：datasources / api-connections 的 CRUD 与作业管理。
// 校验链对齐 Python datasource_service / api_sync_service；凭据 DPAPI 加密入库、
// 永不回显；配置变更 → status 复位 untested；出参对齐 _conn_out / _job_out。
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Worker } from 'node:worker_threads'
import { unprotect, protect } from './dpapi.js'
import { connInsecure, withTlsBypass } from './apifetch.js'
import { DatabaseSync } from 'node:sqlite'
import { isoZ } from './sqlite.js'
function safeParse(json) { try { return json ? JSON.parse(json) : null } catch { return null } }

// 方言连库测试统一走 Worker 线程（dialect-worker.mjs）：宿主主线程的 CJS 加载器
// 重定位补丁会污染动态 npm 加载，Worker 拥有干净模块副本；25s 超时兜底 terminate
const DIALECT_WORKER_PATH = join(dirname(fileURLToPath(import.meta.url)), 'dialect-worker.mjs')

function runDialectWorkerTest(type, connB64) {
  return new Promise((resolve) => {
    let w
    try {
      w = new Worker(DIALECT_WORKER_PATH, { workerData: { op: 'test', type, connB64 } })
    } catch (e) {
      return resolve({ ok: false, latency_ms: 0, message: 'Worker 启动失败：' + String((e && e.message) || e).slice(0, 120) })
    }
    const started = Date.now()
    let settled = false
    const done = (r) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      try { w.terminate() } catch { /* 已退出 */ }
      resolve(r)
    }
    const timer = setTimeout(() => done({ ok: false, latency_ms: Date.now() - started, message: '连库测试超时（25s）' }), 25000)
    w.once('message', (m) => done({
      ok: !!(m && m.ok),
      latency_ms: Number(m && m.latency_ms) || (Date.now() - started),
      message: String((m && m.message) || 'connect-failed'),
    }))
    w.once('error', (e) => done({ ok: false, latency_ms: Date.now() - started, message: String((e && e.message) || e).slice(0, 200) }))
    w.once('exit', (code) => { if (!settled) done({ ok: false, latency_ms: Date.now() - started, message: 'Worker 异常退出（code ' + code + '）' }) })
  })
}

// safeParse/isoZ/q0 由 tools.js/sqlite.js 导入复用；此处 re-export 避免循环
const __dbSyncMod = { DatabaseSync }

const CODE_RE = /^[a-z][a-z0-9_-]{0,63}$/

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message) { return { status, json: { code, message, data: null } } }
function writeAudit(db, action, target, detail) {
  db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)')
    .run(action, target, JSON.stringify(detail))
}
function q(ident) { return '"' + String(ident).replace(/"/g, '""') + '"' }
function tsNow() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }

export function connExtras(ds) {
  let extras = { headers: {}, insecure: false, table_prefix: '', write_mode: 'replace', empty_protect: true }
  try {
    const plain = JSON.parse(unprotect(Buffer.from(ds.conn_json_encrypted, 'base64')).toString('utf8'))
    for (const k of Object.keys(extras)) if (k in plain) extras[k] = plain[k]
  } catch { /* decrypt fail -> defaults（对齐 _conn_extras DpapiError 分支） */ }
  return extras
}

function connOut(db, ds) {
  const extras = connExtras(ds)
  const jobs = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id').all(ds.id)
  return {
    id: Number(ds.id), name: ds.name, code: ds.code, base_url: ds.host,
    auth_type: ds.auth_type, username: ds.username ?? null, status: ds.status,
    last_test_at: ds.last_test_at ? String(ds.last_test_at).replace('T', ' ').slice(0, 19) : null,
    last_test_reason: ds.last_test_reason ?? null, remark: ds.remark ?? null,
    headers: extras.headers, insecure: !!extras.insecure,
    table_prefix: extras.table_prefix || `api_${String(ds.code).replace(/[^A-Za-z0-9]/g, '_')}_`,
    write_mode: extras.write_mode || 'replace', empty_protect: extras.empty_protect !== false,
    created_at: ds.created_at ? String(ds.created_at).replace('T', ' ').slice(0, 19) : null,
    updated_at: ds.updated_at ? String(ds.updated_at).replace('T', ' ').slice(0, 19) : null,
    jobs: jobs.map((j) => ({
      id: Number(j.id), code: j.code, name: j.name, path: j.path, method: j.method || 'GET',
      target_table: j.target_table, enabled: !!j.enabled,
      last_run_at: j.last_run_at ? String(j.last_run_at).replace('T', ' ').slice(0, 19) : null,
      last_status: j.last_status ?? null, interval_minutes: Number(j.interval_minutes ?? 0),
      rows: Number(j.last_rows || 0),
    })),
    job_count: jobs.length,
    row_total: jobs.reduce((acc, j) => acc + Number(j.last_rows || 0), 0),
  }
}

function openWh(home) { return new DatabaseSync(join(home, 'data', 'm10warehouse.db')) }

// ---- datasources 写（对齐 create/update/delete_datasource）----
export function createDatasource(db, body, dpapi) {
  const code = String(body.code || '').trim()
  const name = String(body.name || '').trim()
  const type = body.type || 'mssql'
  if (!name) return err(400, 40001, 'name 不能为空')
  if (!code || !CODE_RE.test(code)) return err(400, 40001, '编码格式不合法（小写字母开头，小写字母/数字/_/-）')
  if (db.prepare('SELECT id FROM datasource WHERE tenant_id = 1 AND code = ?').get(code)) return err(400, 40001, '编码已存在')
  const database = type === 'api' || type === 'sqlite' ? '' : (body.database == null ? '' : String(body.database))
  if (type !== 'api' && type !== 'sqlite' && !database) return err(400, 40001, 'SQL 类数据源 database 必填')
  const authType = body.auth_type || (type === 'api' ? 'none' : 'sql')
  const enc = dpapi.protect(Buffer.from(JSON.stringify({
    host: body.host, port: Number(body.port ?? (type === 'api' ? 0 : 1433)),
    database, auth_type: authType, username: body.username ?? null, password: body.password ?? null,
  }), 'utf8'))
  // 动态列探测写入：ddl_sqlite 转换集与真实库（Python SQLAlchemy 建表）的
  // 可空性/列集存在差异——按库实际列集生成 INSERT（缺失列走 DEFAULT）。
  const cols = db.prepare('PRAGMA table_info(datasource)').all().map((c) => c.name)
  const vals = {
    code, name, type, host: String(body.host || ''),
    port: Number(body.port ?? (type === 'api' ? 0 : 1433)), database_name: database,
    auth_type: authType, username: body.username ?? null, conn_json_encrypted: enc,
    readonly: type === 'api' ? 0 : 1, status: 'untested', remark: body.remark ?? null,
    created_by: 1,
  }
  const names = cols.filter((c) => c in vals && vals[c] !== undefined)
  db.prepare(`INSERT INTO datasource (${names.map((n) => '"' + n + '"').join(', ')}) VALUES (${names.map(() => '?').join(', ')})`)
    .run(...names.map((n) => vals[n]))
  const id = Number(db.prepare('SELECT id FROM datasource ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'datasource.create', `datasource:${code}`, { ds_id: id, code, name })
  return { id }
}

export function updateDatasource(db, body, dpapi) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(body.id))
  if (!ds) return err(404, 40401, '数据源不存在')
  let conn = null
  try { conn = JSON.parse(unprotect(Buffer.from(ds.conn_json_encrypted, 'base64')).toString('utf8')) } catch { conn = {} }
  const sets = [], vals = [], changed = []
  if (body.name != null) { sets.push('name = ?'); vals.push(String(body.name).slice(0, 64)); changed.push('name') }
  if (body.host != null) { sets.push('host = ?'); vals.push(String(body.host)); changed.push('host'); conn.host = String(body.host) }
  if (body.port != null) { sets.push('port = ?'); vals.push(Number(body.port)); changed.push('port'); conn.port = Number(body.port) }
  if (body.database != null) { sets.push('database_name = ?'); vals.push(String(body.database)); changed.push('database'); conn.database = String(body.database) }
  if (body.auth_type != null) { sets.push('auth_type = ?'); vals.push(String(body.auth_type)); changed.push('auth_type'); conn.auth_type = String(body.auth_type) }
  if (body.username != null) { sets.push('username = ?'); vals.push(String(body.username)); changed.push('username'); conn.username = String(body.username) }
  if (body.password) { conn.password = String(body.password); changed.push('password') }
  if (body.remark != null) { sets.push('remark = ?'); vals.push(String(body.remark).slice(0, 200)); changed.push('remark') }
  if (changed.length) {
    sets.push('status = ?', 'last_test_at = NULL', 'last_test_reason = NULL',
      'conn_json_encrypted = ?', 'updated_at = CURRENT_TIMESTAMP')
    vals.push('untested', dpapi.protect(Buffer.from(JSON.stringify(conn), 'utf8')))
    db.prepare(`UPDATE datasource SET ${sets.join(', ')} WHERE id = ?`).run(...vals, ds.id)
    writeAudit(db, 'datasource.update', `datasource:${ds.code}`, { ds_id: ds.id, changed_fields: changed })
  }
  return { id: ds.id, changed_fields: changed }
}

export function deleteDatasource(db, id, force) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!ds) return err(404, 40401, '数据源不存在')
  const views = Number(db.prepare('SELECT COUNT(*) AS n FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ?').get(ds.id).n)
  const jobs = Number(db.prepare('SELECT COUNT(*) AS n FROM api_sync_job WHERE tenant_id = 1 AND datasource_id = ?').get(ds.id).n)
  if ((views || jobs) && !force) return err(400, 40902, `存在关联数据（视图 ${views} / 作业 ${jobs}），force=true 可强制删除`)
  db.prepare('DELETE FROM datasource WHERE id = ?').run(ds.id)
  writeAudit(db, 'datasource.delete', `datasource:${ds.code}`, { ds_id: ds.id, force: !!force })
  return { id: Number(id), deleted: true }
}

export async function datasourceTestWrite(db, dsId, dpapi) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(dsId))
  if (!ds) return err(404, 40401, '数据源不存在')
  if (ds.type === 'sqlite') {
    const okFlag = existsSync0(ds.host || '')
    db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
      .run(okFlag ? 'connected' : 'error', okFlag ? 'ok' : 'db_denied', ds.id)
    return { success: okFlag, latency_ms: 1, reason_code: okFlag ? null : 'db_denied' }
  }
  if (ds.type === 'api') {
    // 0.1.50（API 连接同步修复报告 20261227 遗留③）：真实 HTTP 可达性测试——
    // 原实现只回填历史状态，测试按钮状态永远停留 untested。任何 HTTP 响应
    // （含 4xx）都证明网络/TLS/服务可达 → connected，reason 记状态码；
    // 超时/DNS/TLS 拒绝 → error + 分类原因。insecure 标记生效。
    const base = String(ds.host || '').trim()
    if (!base) {
      db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
        .run('error', 'no-base-url', ds.id)
      return { success: false, latency_ms: 0, reason_code: 'no-base-url' }
    }
    const started = Date.now()
    let httpStatus = null
    let reason = ''
    let okFlag = false
    try {
      const resp = await withTlsBypass(connInsecure(ds), async () => fetch(base, { signal: AbortSignal.timeout(8000), redirect: 'follow' }))
      httpStatus = resp.status
      reason = 'http-' + httpStatus
      okFlag = true
    } catch (e2) {
      reason = '网络不可达：' + String((e2 && e2.message) || e2).slice(0, 120)
    }
    const latency = Date.now() - started
    db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
      .run(okFlag ? 'connected' : 'error', reason.slice(0, 160), ds.id)
    writeAudit(db, 'datasource.test', `datasource:${ds.code}`, { ds_id: ds.id, ok: okFlag, latency_ms: latency, reason })
    return { success: okFlag, latency_ms: latency, reason_code: okFlag ? null : reason.slice(0, 160), http_status: httpStatus }
  }
  // mssql / mysql / postgresql：Worker 线程真实连库（0.1.47，ERP 修复报告 2026-12-27
  // 第 3/4 层）——占位失败 pending-node-dialect 改为真测 SELECT 1；宿主主线程加载器
  // 补丁会污染动态 npm 加载，驱动测试一律经 dialect-worker.mjs 隔离执行，25s 兜底终止
  if (!ds.conn_json_encrypted) {
    db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
      .run('error', 'not-configured', ds.id)
    return { success: false, latency_ms: 0, reason_code: 'not-configured' }
  }
  const r = await runDialectWorkerTest(ds.type, String(ds.conn_json_encrypted))
  const reason = r.ok ? 'ok' : String(r.message || 'connect-failed').slice(0, 160)
  db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
    .run(r.ok ? 'connected' : 'error', reason, ds.id)
  writeAudit(db, 'datasource.test', `datasource:${ds.code}`, { ds_id: ds.id, ok: r.ok, latency_ms: r.latency_ms, reason })
  return { success: r.ok, latency_ms: r.latency_ms, reason_code: r.ok ? null : reason }
}

// ---- api-connections 作业管理（对齐 create_job/update_job/run_job/toggle）----
function jobOutRow(db, j) {
  return {
    id: Number(j.id), code: j.code, name: j.name, description: j.description ?? null,
    datasource_id: Number(j.datasource_id), path: j.path,
    method: String(j.method || 'GET').toUpperCase(), body: safeParse(j.body_json),
    query: safeParse(j.query_json), rows_path: j.rows_path ?? null,
    page_mode: j.page_mode || 'none', page_param: safeParse(j.page_param_json) || {},
    target_table: j.target_table, columns: safeParse(j.columns_json),
    write_mode: j.write_mode, pk_columns: (j.pk_columns || '').split(',').filter(Boolean),
    watermark_column: j.watermark_column ?? null, watermark_value: j.watermark_value ?? null,
    empty_protect: !!j.empty_protect, max_rows: Number(j.max_rows ?? 50000),
    interval_minutes: Number(j.interval_minutes ?? 60), enabled: !!j.enabled,
    last_run_at: isoZ(j.last_run_at), last_status: j.last_status ?? null,
    last_error: j.last_error ?? null, last_rows: j.last_rows != null ? Number(j.last_rows) : null,
    next_run_at: null, created_at: isoZ(j.created_at), updated_at: isoZ(j.updated_at),
  }
}

export function createJob(db, dsId, body, tablePrefix) {
  const code = String(body.code || '').trim()
  const name = String(body.name || '').trim()
  const path = String(body.path || '').trim()
  if (!code || !CODE_RE.test(code)) return err(400, 40001, '编码格式不合法（小写字母开头，小写字母/数字/_/-）')
  if (!name) return err(400, 40001, 'name 不能为空')
  if (!path) return err(400, 40001, 'path 必填')
  const table = (body.target_table || `${tablePrefix}${code}`).slice(0, 64)
  const dup = db.prepare('SELECT name FROM api_sync_job WHERE tenant_id = 1 AND (code = ? OR target_table = ?)').get(code, table)
  if (dup) return err(400, 40001, `同步作业 ${dup.code === code ? 'code' : '目标表 ' + table} 已被作业 ${dup.name} 占用，请改用其它 code`)
  db.prepare(`INSERT INTO api_sync_job (tenant_id, datasource_id, code, name, path, method, body_json, description, query_json, rows_path, page_mode, page_param_json, target_table, columns_json, write_mode, pk_columns, watermark_column, watermark_value, empty_protect, max_rows, interval_minutes, enabled, created_at, updated_at)
    VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)`)
    .run(dsId, code, name, path, String(body.method || 'GET').toUpperCase(),
      body.body ? JSON.stringify(body.body) : null, body.description ?? null,
      body.query ? JSON.stringify(body.query) : null, body.rows_path ?? null,
      body.page_mode || 'none', body.page_param ? JSON.stringify(body.page_param) : null,
      table, body.columns ? JSON.stringify(body.columns) : null,
      body.write_mode || 'replace', (body.pk_columns || []).join(','), body.watermark_column ?? null,
      body.watermark_value ?? null, body.empty_protect !== false, Number(body.max_rows ?? 50000),
      Number(body.interval_minutes ?? 60), body.enabled !== false)
  const row = db.prepare('SELECT * FROM api_sync_job ORDER BY id DESC LIMIT 1').get()
  writeAudit(db, 'api_job.create', `job:${row.code}`, { job_id: row.id, code: row.code })
  return jobOutRow(db, row)
}

export function updateJob(db, jobId, body) {
  const j = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(jobId))
  if (!j) return err(404, 40401, '作业不存在')
  const sets = [], vals = [], allowed = ['name', 'path', 'method', 'description', 'rows_path', 'page_mode', 'target_table', 'write_mode', 'pk_columns', 'watermark_column', 'watermark_value', 'empty_protect', 'max_rows', 'interval_minutes', 'enabled']
  const jsonCols = { query: 'query_json', page_param: 'page_param_json', columns: 'columns_json', body: 'body_json' }
  for (const k of allowed) {
    if (body[k] === undefined) continue
    if (jsonCols[k]) { sets.push(`${jsonCols[k]} = ?`); vals.push(body[k] ? JSON.stringify(body[k]) : null) }
    else { sets.push(`${k} = ?`); vals.push(k === 'max_rows' || k === 'interval_minutes' ? Number(body[k]) : String(body[k])) }
  }
  if (!sets.length) return jobOutRow(db, j)
  sets.push('updated_at = CURRENT_TIMESTAMP')
  db.prepare(`UPDATE api_sync_job SET ${sets.join(', ')} WHERE id = ?`).run(...vals, Number(jobId))
  writeAudit(db, 'api_job.update', `job:${j.code}`, { job_id: j.id, changed: sets.length })
  return jobOutRow(db, db.prepare('SELECT * FROM api_sync_job WHERE id = ?').get(j.id))
}

export function deleteJob(db, home, jobId) {
  const j = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(jobId))
  if (!j) return err(404, 40401, '作业不存在')
  const { DatabaseSync } = __dbSyncMod
  const wh = new __dbSyncMod.DatabaseSync(join(home, 'data', 'm10warehouse.db'))
  try { wh.exec(`DROP TABLE IF EXISTS ${q0(j.target_table)}`) } catch { /* not created */ } finally { wh.close() }
  db.prepare('DELETE FROM api_sync_run WHERE job_id = ?').run(j.id)
  db.prepare('DELETE FROM api_sync_job WHERE id = ?').run(j.id)
  writeAudit(db, 'api_job.delete', `job:${j.code}`, { job_id: j.id, dropped: j.target_table })
  return { id: Number(jobId), deleted: true, dropped_tables: [j.target_table] }
}

export function toggleJob(db, jobId, enabled) {
  const j = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(jobId))
  if (!j) return err(404, 40401, '作业不存在')
  db.prepare('UPDATE api_sync_job SET enabled = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?').run(enabled ? 1 : 0, j.id)
  return jobOutRow(db, db.prepare('SELECT * FROM api_sync_job WHERE id = ?').get(j.id))
}

export function listJobRuns(db, jobId, limit = 50) {
  const rows = db.prepare('SELECT * FROM api_sync_run WHERE tenant_id = 1 AND job_id = ? ORDER BY id DESC LIMIT ?').all(Number(jobId), Number(limit))
  return { items: rows.map((r) => ({
    id: Number(r.id), job_id: Number(r.job_id), trigger: r.trigger,
    started_at: isoZ(r.started_at), finished_at: isoZ(r.finished_at),
    duration_ms: Number(r.duration_ms ?? 0), http_status: r.http_status != null ? Number(r.http_status) : null,
    pages_fetched: Number(r.pages_fetched ?? 0), rows_fetched: Number(r.rows_fetched ?? 0),
    rows_written: Number(r.rows_written ?? 0), truncated: !!r.truncated,
    status: r.status, error: r.error ?? null, url_redacted: r.url_redacted ?? null,
    target_table: r.target_table ?? null,
  })) }
}

// ---- api-connections 写 ----
export function createApiConnection(db, body, dpapi) {
  const code = String(body.code || '').trim()
  const name = String(body.name || '').trim()
  const baseUrl = String(body.base_url || '').trim().replace(/\/$/, '')
  if (!name) return err(400, 40001, 'name 不能为空')
  if (!code || !CODE_RE.test(code)) return err(400, 40001, '编码格式不合法（小写字母开头，小写字母/数字/_/-）')
  if (db.prepare("SELECT id FROM datasource WHERE tenant_id = 1 AND type = 'api' AND code = ?").get(code)) return err(400, 40001, '编码已存在')
  let pathname = ''
  try { pathname = new URL(baseUrl).pathname } catch { return err(400, 40001, '接口地址不合法') }
  if (pathname && pathname !== '/') return err(400, 40001, `Base URL 只能是协议+主机+端口，当前带了路径 ${pathname}；接口路径请填到同步作业的 path 字段`)
  const authType = body.auth_type || 'none'
  const tablePrefix = body.table_prefix || `api_${code}_`
  const enc = dpapi.protect(Buffer.from(JSON.stringify({
    host: baseUrl, port: 0, database: null, auth_type: authType,
    username: body.username ?? null, password: body.password ?? null,
    headers: body.headers || {}, insecure: !!body.insecure,
    table_prefix: tablePrefix, write_mode: body.write_mode || 'replace', empty_protect: body.empty_protect !== false,
  }), 'utf8'))
  // 动态列探测写入（同 createDatasource）：ddl_sqlite 建表 database_name NOT NULL
  // 与真实库（可空）存在差异，按库实际列集过滤出参列。
  const cols = db.prepare('PRAGMA table_info(datasource)').all().map((c) => c.name)
  const vals = { code, name, type: 'api', host: baseUrl.replace(/\/$/, ''), port: 0,
    auth_type: authType, database_name: 'orders', username: body.username ?? null, conn_json_encrypted: enc,
    readonly: 0, status: 'untested', remark: body.remark ?? null, created_by: 1 }
  const names = cols.filter((c) => c in vals && vals[c] !== undefined)
  db.prepare(`INSERT INTO datasource (${names.map((n) => '"' + n + '"').join(', ')}) VALUES (${names.map(() => '?').join(', ')})`)
    .run(...names.map((n) => vals[n]))
  const id = Number(db.prepare('SELECT id FROM datasource ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'api_conn.create', `datasource:${code}`, { id, code, name })
  return { id }
}

export function updateApiConnection(db, dsId, body, dpapi) {
  return updateDatasource(db, { id: dsId, ...body }, dpapi)
}

export function deleteApiConnection(db, home, dsId, force) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(dsId))
  if (!ds) return err(404, 40401, 'API 连接不存在')
  if (ds.type !== 'api') return err(400, 40001, '数据源不是 API 类型')
  const jobs = db.prepare('SELECT id, target_table FROM api_sync_job WHERE tenant_id = 1 AND datasource_id = ?').all(ds.id)
  if (jobs.length && !force) return err(400, 40902, `该连接下仍有 ${jobs.length} 个同步作业，force=true 可强制删除`)
  const wh = new __dbSyncMod.DatabaseSync(join(home, 'data', 'm10warehouse.db'))
  try { for (const j of jobs) { try { wh.exec(`DROP TABLE IF EXISTS ${q0(j.target_table)}`) } catch { /* not created */ } } } finally { wh.close() }
  db.prepare('DELETE FROM api_sync_job WHERE datasource_id = ?').run(ds.id)
  db.prepare('DELETE FROM datasource WHERE id = ?').run(ds.id)
  writeAudit(db, 'api_conn.delete', `datasource:${ds.code}`, { ds_id: ds.id, dropped: jobs.map((j) => j.target_table) })
  return { id: Number(dsId), deleted: true, dropped_tables: jobs.map((j) => j.target_table) }
}

function q0(ident) { return '"' + String(ident).replace(/"/g, '""') + '"' }
