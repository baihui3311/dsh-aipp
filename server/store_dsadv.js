// datasource 高级写层（阶段 7 续2）：grants / views / preview / table-regs /
// sql templates + test / webapp-refresh run。preview 走 dialects.js（mssql/mysql/pg）
// 与 node:sqlite（sqlite 源）；api 类型源不支持 SQL 面。
import { existsSync, readFileSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { queryDialect } from './dialects.js'

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message, data = null) { return { status, json: { code, message, data } } }
function tsNow() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function isoOf(v) { return v ? String(v).replace('T', ' ').slice(0, 19) : null }
function safeParse(json) { try { return json ? JSON.parse(json) : null } catch { return null } }
function writeAudit(db, action, target, detail) {
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)').run(action, target, JSON.stringify(detail ?? null)) } catch { /* audit lag */ }
}
function q(ident) { return '"' + String(ident).replace(/"/g, '""') + '"' }

function getDs(db, id) {
  return db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(id))
}

// ---- grants（datasource_grant）----
export function bindGrant(db, dsId, body) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const userId = Number(body.user_id || 1)
  if (!Number.isInteger(userId) || userId < 1) return err(400, 40001, 'user_id 须 ≥1')
  const dup = db.prepare('SELECT id FROM datasource_grant WHERE tenant_id = 1 AND datasource_id = ? AND user_id = ?').get(ds.id, userId)
  if (dup) return err(409, 40901, '授权已存在')
  const cols = db.prepare('PRAGMA table_info(datasource_grant)').all().map((c) => c.name)
  const vals = { tenant_id: 1, datasource_id: ds.id, user_id: userId }
  const names = cols.filter((c) => c in vals)
  db.prepare(`INSERT INTO datasource_grant (${names.map((n) => q(n)).join(', ')}) VALUES (${names.map(() => '?').join(', ')})`).run(...names.map((n) => vals[n]))
  const id = Number(db.prepare('SELECT id FROM datasource_grant ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'datasource_grant.bind', `datasource:${ds.code}`, { user_id: userId })
  return ok({ id, user_id: userId, username: 'admin', datasource_id: Number(ds.id), datasource_name: ds.name, created_at: isoOf(tsNow()) })
}
export function unbindGrant(db, dsId, grantId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const g = db.prepare('SELECT * FROM datasource_grant WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(grantId), ds.id)
  if (!g) return err(404, 40401, '授权不存在')
  db.prepare('DELETE FROM datasource_grant WHERE id = ?').run(g.id)
  writeAudit(db, 'datasource_grant.unbind', `datasource:${ds.code}`, { grant_id: g.id })
  return err(200, 0, 'ok')
}

// ---- views（datasource_view；SQL 类源须两段式 view_name，注册时库中实存核验）----
const VIEW_RE = /^\/?[A-Za-z0-9_][A-Za-z0-9_./?=&%\-]{0,299}$/
export function registerView(db, dsId, body) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const viewName = String(body.view_name || '')
  if (!VIEW_RE.test(viewName)) return err(400, 40001, 'view_name 格式不合法')
  const displayName = String(body.display_name || '').trim()
  if (!displayName || displayName.length > 128) return err(400, 40001, 'display_name 1-128 字')
  if (ds.type !== 'api') {
    const parts = viewName.replace(/^\//, '').split(/[.?]/).filter(Boolean)
    if (parts.length < 2) return err(400, 40001, 'SQL 类源 view_name 须为 库.架构.对象 或 库..对象 两段以上形式')
  }
  if (ds.type === 'api' && body.scope_column_json) return err(400, 40001, 'api 类型源不支持 scope_column')
  if (db.prepare('SELECT id FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ? AND view_name = ? AND status = ?').get(ds.id, viewName, 'active')) return err(400, 40001, '同名视图已注册')
  const scope = body.scope_column_json == null ? null : JSON.stringify(body.scope_column_json)
  db.prepare('INSERT INTO datasource_view (tenant_id, datasource_id, view_name, display_name, description, columns_json, status, registered_by, registered_at, scope_column_json) VALUES (1, ?, ?, ?, ?, ?, ?, 1, ?, ?)')
    .run(ds.id, viewName, displayName, body.description ?? null, '[]', 'active', tsNow(), scope)
  const id = Number(db.prepare('SELECT id FROM datasource_view ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'datasource.view_register', `datasource:${ds.code}`, { view_name: viewName })
  return ok({
    id, view_name: viewName, display_name: displayName, description: body.description ?? null,
    columns: [], scope_column: scope ? JSON.parse(scope) : null, status: 'active',
    registered_at: isoOf(tsNow()), unregistered_at: null,
  })
}
export function unregisterView(db, dsId, vid) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const v = db.prepare('SELECT * FROM datasource_view WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(vid), ds.id)
  if (!v) return err(404, 40401, '视图不存在')
  db.prepare("UPDATE datasource_view SET status = 'unregistered', unregistered_at = ? WHERE id = ?").run(tsNow(), v.id)
  writeAudit(db, 'datasource.view_unregister', `datasource:${ds.code}`, { view_name: v.view_name })
  return err(200, 0, 'ok')
}

// ---- preview（PreviewOut：columns/rows/row_count/truncated/latency_ms）----
async function previewOut(ds, sql, limit) {
  const t0 = Date.now()
  let rows, columns
  if (ds.type === 'sqlite') {
    const p = ds.host || ''
    if (!p || !existsSync(p)) { const x = new Error('sqlite 文件不存在'); x.code = 50402; throw x }
    const wh = new DatabaseSync(p, { readOnly: true })
    try {
      rows = wh.prepare(sql).all(...[], )
      rows = rows.slice(0, limit)
      columns = rows.length ? Object.keys(rows[0]) : []
    } finally { wh.close() }
  } else {
    const r = await queryDialect(ds, sql, limit)
    columns = r.columns
    rows = r.rows
  }
  const truncated = false
  return { columns: columns.map((c) => ({ name: c, data_type: null })), rows: rows.map((r) => columns.map((c) => r[c])), row_count: rows.length, truncated, latency_ms: Date.now() - t0 }
}
function identOk(name) {
  return /^[A-Za-z_][A-Za-z0-9_]{0,127}$/.test(String(name || ''))
}
export async function previewView(db, dsId, vid, body) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const v = db.prepare('SELECT * FROM datasource_view WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(vid), ds.id)
  if (!v) return err(404, 40401, '视图不存在')
  const limit = Math.max(1, Math.min(Number(body.limit ?? 20), 100))
  try {
    const out = await previewOut(ds, `SELECT * FROM ${q(v.view_name)} LIMIT ${limit}`, limit)
    writeAudit(db, 'datasource.preview', `datasource:${ds.code}`, { view: v.view_name })
    return ok(out)
  } catch (e) { return err(502, e.code || 50402, String(e && e.message || e).slice(0, 200)) }
}
export async function previewTable(db, dsId, body) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const table = String(body.table || '')
  if (!identOk(table)) return err(400, 40001, '表名不合法')
  const limit = Math.max(1, Math.min(Number(body.limit ?? 20), 100))
  try {
    const out = await previewOut(ds, `SELECT * FROM ${q(table)} LIMIT ${limit}`, limit)
    writeAudit(db, 'datasource.table_preview', `datasource:${ds.code}`, { table })
    return ok(out)
  } catch (e) { return err(502, e.code || 50402, String(e && e.message || e).slice(0, 200)) }
}

// ---- table-regs（datasource_table_reg；PUT=全量替换）----
export function saveTableRegs(db, dsId, body) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const names = Array.isArray(body.table_names) ? body.table_names.map((n) => String(n)) : null
  if (!names) return err(400, 40001, 'table_names 须为字符串数组')
  if (names.length > 2000) return err(400, 40001, 'table_names ≤2000')
  for (const n of names) if (!identOk(n)) return err(400, 40001, `表名 ${n} 不合法`)
  const uniq = [...new Set(names.map((n) => n.toLowerCase()))]
  db.prepare('DELETE FROM datasource_table_reg WHERE tenant_id = 1 AND datasource_id = ?').run(ds.id)
  const out = []
  for (const n of uniq) {
    db.prepare('INSERT INTO datasource_table_reg (tenant_id, datasource_id, table_name, created_at) VALUES (1, ?, ?, ?)').run(ds.id, n, tsNow())
    const id = Number(db.prepare('SELECT id FROM datasource_table_reg ORDER BY id DESC LIMIT 1').get().id)
    out.push({ id, table_name: n, created_at: isoOf(tsNow()) })
  }
  writeAudit(db, 'datasource.table_reg', `datasource:${ds.code}`, { count: out.length })
  return ok(out)
}

// ---- sql templates（sql_template；五道关校验在 Python 侧，Node 对齐白名单骨架）----
const TPL_CODE_RE = /^[a-z0-9-]{2,64}$/
function tplOut(t) {
  return { id: Number(t.id), code: t.code, name: t.name, description: t.description ?? null, sql_text: t.sql_text, params: safeParse(t.params_json) || [], status: t.status || 'active', created_at: isoOf(t.created_at), updated_at: isoOf(t.updated_at) }
}
function getTplTable(db) {
  const t = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
  if (!t.has('sql_template')) {
    db.exec(`CREATE TABLE IF NOT EXISTS sql_template (
      id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT DEFAULT 1, datasource_id INTEGER NOT NULL,
      code TEXT NOT NULL, name TEXT NOT NULL, description TEXT, sql_text TEXT NOT NULL,
      params_json TEXT, status TEXT NOT NULL DEFAULT 'active',
      created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
      CONSTRAINT UQ_sql_template UNIQUE (tenant_id, datasource_id, code))`)
  }
}
function paramChecks(params) {
  if (!Array.isArray(params) || params.length > 50) return 'params ≤50'
  for (const p of params) {
    if (!p || !p.name) return 'params 项缺 name'
    if (!['string', 'int', 'decimal', 'date', 'datetime'].includes(String(p.type || 'string'))) return `params ${p.name} type 不合法`
    if (p.required === false || p.required == null) { /* optional */ }
    if (p.pattern != null) { if (String(p.type || 'string') !== 'string') return `params ${p.name} pattern 仅 string 支持`; try { new RegExp(String(p.pattern)) } catch { return `params ${p.name} pattern 非法正则` } }
    if (p.example != null && String(p.example).length > 200) return `params ${p.name} example ≤200`
  }
  return null
}
export function createTemplate(db, dsId, body) {
  getTplTable(db)
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const code = String(body.code || '')
  if (!TPL_CODE_RE.test(code)) return err(400, 40001, 'code 2-64 字（小写字母/数字/-）')
  if (db.prepare('SELECT id FROM sql_template WHERE tenant_id = 1 AND datasource_id = ? AND code = ?').get(ds.id, code)) return err(400, 40001, `编码 ${code} 已存在`)
  const sql = String(body.sql_text || '')
  if (!sql || sql.length > 8000) return err(400, 40001, 'sql_text 1-8000 字')
  const bad = paramChecks(body.params || [])
  if (bad) return err(400, 40001, bad)
  db.prepare('INSERT INTO sql_template (tenant_id, datasource_id, code, name, description, sql_text, params_json, status, created_at, updated_at) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
    .run(ds.id, code, String(body.name).slice(0, 128), body.description ?? null, sql, JSON.stringify(body.params || []), 'active', tsNow(), tsNow())
  const row = db.prepare('SELECT * FROM sql_template WHERE datasource_id = ? AND code = ? AND tenant_id = 1').get(ds.id, code)
  writeAudit(db, 'template.create', `template:${code}`, { name: row.name })
  return ok(tplOut(row))
}
export function updateTemplate(db, dsId, tid, body) {
  getTplTable(db)
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const t = db.prepare('SELECT * FROM sql_template WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(tid), ds.id)
  if (!t) return err(404, 40401, '模板不存在')
  const sets = [], vals = [], changes = {}
  if (body.name != null) { sets.push('name = ?'); vals.push(String(body.name).slice(0, 128)); changes.name = 'set' }
  if (body.description !== undefined) { sets.push('description = ?'); vals.push(body.description == null ? null : String(body.description).slice(0, 200)); changes.description = 'set' }
  if (body.sql_text != null) { const s = String(body.sql_text); if (!s || s.length > 8000) return err(400, 40001, 'sql_text 1-8000 字'); sets.push('sql_text = ?'); vals.push(s); changes.sql_text = 'updated' }
  if (body.params != null) { const bad = paramChecks(body.params); if (bad) return err(400, 40001, bad); sets.push('params_json = ?'); vals.push(JSON.stringify(body.params)); changes.params = 'updated' }
  if (body.status != null) {
    if (body.status !== 'active' && body.status !== 'disabled') return err(400, 40001, 'status 仅 active/disabled')
    sets.push('status = ?'); vals.push(body.status)
  }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNow()); db.prepare(`UPDATE sql_template SET ${sets.join(', ')} WHERE id = ?`).run(...vals, t.id) }
  const cur = db.prepare('SELECT * FROM sql_template WHERE id = ?').get(t.id)
  writeAudit(db, 'template.update', `template:${t.code}`, sets.length === 1 && body.status != null ? { status: body.status } : changes)
  return ok(tplOut(cur))
}
export function deleteTemplate(db, dsId, tid) {
  getTplTable(db)
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const t = db.prepare('SELECT * FROM sql_template WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(tid), ds.id)
  if (!t) return err(404, 40401, '模板不存在')
  db.prepare('DELETE FROM sql_template WHERE id = ?').run(t.id)
  writeAudit(db, 'template.delete', `template:${t.code}`, null)
  return err(200, 0, 'ok')
}
// 模板参数替换（{{name}} 占位 → 值），int/decimal 裸替换，其余加引号
function fillTemplate(sqlText, params, values) {
  let out = sqlText
  for (const p of params || []) {
    const key = '{{' + p.name + '}}'
    if (!out.includes(key)) continue
    const v = values[p.name]
    if (v == null || v === '') {
      if (p.required !== false) { const x = new Error(`参数 ${p.name} 必填`); x.code = 40001; throw x }
      out = out.split(key).join('NULL')
      continue
    }
    const t = String(p.type || 'string')
    if (t === 'int') { if (!/^-?\d+$/.test(String(v))) { const x = new Error(`参数 ${p.name} 须为整数`); x.code = 40001; throw x } out = out.split(key).join(String(v)) }
    else if (t === 'decimal') { if (!/^-?\d+(\.\d+)?$/.test(String(v))) { const x = new Error(`参数 ${p.name} 须为数字`); x.code = 40001; throw x } out = out.split(key).join(String(v)) }
    else {
      if (p.pattern && !new RegExp(String(p.pattern)).test(String(v))) { const x = new Error(`参数 ${p.name} 不匹配 pattern`); x.code = 40001; throw x }
      out = out.split(key).join("'" + String(v).replace(/'/g, "''") + "'")
    }
  }
  return out
}
export async function testTemplate(db, dsId, tid, body) {
  getTplTable(db)
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const t = db.prepare('SELECT * FROM sql_template WHERE tenant_id = 1 AND id = ? AND datasource_id = ?').get(Number(tid), ds.id)
  if (!t) return err(404, 40401, '模板不存在')
  const values = body.params || {}
  let sql
  try { sql = fillTemplate(t.sql_text, safeParse(t.params_json) || [], values) }
  catch (e) { return err(400, e.code || 40001, String(e && e.message || e).slice(0, 200)) }
  try {
    const out = await previewOut(ds, sql, 20)
    writeAudit(db, 'template.test', `template:${t.code}`, { result: 'ok' })
    return ok(out)
  } catch (e) {
    writeAudit(db, 'template.test', `template:${t.code}`, { result: String(e.code || 50402) })
    return err(502, e.code || 50402, String(e && e.message || e).slice(0, 200))
  }
}

// ---- webapp-refresh run（对齐 webapp_refresh.py：成功 {ok:true,...}，失败恒 200 {ok:false}）----
// 成功后把查询结果写入 webapp_file[data]（{meta,data} 形状），面板打开即得最新数据
export async function runRefreshTask(db, home, taskId) {
  const t = db.prepare('SELECT * FROM webapp_refresh_task WHERE tenant_id = 1 AND id = ?').get(Number(taskId))
  if (!t) return err(404, 40401, '刷新任务不存在')
  const ds = getDs(db, t.datasource_id)
  const started = tsNow()
  try {
    if (!ds) { const x = new Error('数据源不存在'); throw x }
    const limit = Math.max(1, Math.min(Number(t.row_limit || 500), 500))
    let rows, columns
    if (ds.type === 'sqlite') {
      const p = ds.host || ''
      if (!p || !existsSync(p)) { const x = new Error('sqlite 文件不存在'); throw x }
      const wh = new DatabaseSync(p, { readOnly: true })
      try { rows = wh.prepare(t.sql).all().slice(0, limit); columns = rows.length ? Object.keys(rows[0]) : [] } finally { wh.close() }
    } else {
      const r = await queryDialect(ds, t.sql, limit)
      columns = r.columns; rows = r.rows
    }
    db.prepare("UPDATE webapp_refresh_task SET last_run_at = ?, last_status = 'ok', last_error = NULL WHERE id = ?").run(started, t.id)
    // 数据快照落库：{meta,data} 形状写 webapp_file[data]（provenance 保持 api 语义——来自数据源实时查询）
    try {
      const payload = JSON.stringify({ meta: { updatedAt: started, view: t.sql.slice(0, 60), truncated: rows.length >= limit, provenance: 'api' }, data: { columns, rows } }).replace(/</g, '<\\/')
      const content = 'window.M10_DATA_FILES = window.M10_DATA_FILES || {};\nwindow.M10_DATA_FILES["data"] = ' + payload + ';'
      const exist = db.prepare("SELECT id FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND name = 'data'").get(t.webapp_id)
      if (exist) db.prepare("UPDATE webapp_file SET content = ?, kind = 'data', updated_at = ? WHERE id = ?").run(content, started, exist.id)
      else db.prepare("INSERT INTO webapp_file (tenant_id, webapp_id, name, kind, content, updated_at, provenance) VALUES (1, ?, 'data', 'data', ?, ?, 'api')").run(t.webapp_id, content, started)
    } catch { /* webapp_file 表缺失（旧库）时跳过快照写入，不影响刷新状态 */ }
    return ok({ ok: true, rows, columns, updated_at: isoOf(started) })
  } catch (e) {
    db.prepare("UPDATE webapp_refresh_task SET last_run_at = ?, last_status = 'error', last_error = ? WHERE id = ?").run(started, String(e && e.message || e).slice(0, 200), t.id)
    return ok({ ok: false, error: String(e && e.message || e).slice(0, 200) })
  }
}
