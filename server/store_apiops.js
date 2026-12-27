// api-connections 运维写层（阶段 7 续2）：warehouse 兜底源 / dry-run / job dry-run /
// snapshot。dry-run 拉取循环与 tools.js apiSync 同语义（分页/信封/rows_path），
// 只拉不落；snapshot 拉 warehouse 目标表落 webapp_file[data]（provenance=api）。
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { unprotect } from './dpapi.js'
import { connInsecure, withTlsBypass } from './apifetch.js'

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message, data = null) { return { status, json: { code, message, data } } }
function tsNow() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function safeParse(json) { try { return json ? (typeof json === 'string' ? JSON.parse(json) : json) : null } catch { return null } }
function writeAudit(db, action, target, detail) {
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)').run(action, target, JSON.stringify(detail ?? null)) } catch { /* audit lag */ }
}

export function ensureWarehouse(db) {
  const row = db.prepare("SELECT * FROM datasource WHERE tenant_id = 1 AND type = 'api' AND code = 'warehouse'").get()
  if (row) return ok({ id: Number(row.id), created: false, code: 'warehouse', type: row.type })
  const enc = Buffer.from(JSON.stringify({ host: '', port: 0, database: null, auth_type: 'sql', username: null, password: null, headers: {}, insecure: false, table_prefix: 'api_warehouse_', write_mode: 'replace', empty_protect: true }), 'utf8').toString('base64')
  const cols = db.prepare('PRAGMA table_info(datasource)').all().map((c) => c.name)
  const vals = { code: 'warehouse', name: 'Warehouse 兜底源', type: 'api', host: '', port: 0, auth_type: 'sql', username: null, database_name: '', conn_json_encrypted: enc, readonly: 1, status: 'connected', remark: '内置 warehouse 兜底', created_by: 1 }
  const names = cols.filter((c) => c in vals && vals[c] !== undefined)
  db.prepare(`INSERT INTO datasource (${names.map((n) => '"' + n + '"').join(', ')}) VALUES (${names.map(() => '?').join(', ')})`).run(...names.map((n) => vals[n]))
  const id = Number(db.prepare('SELECT id FROM datasource ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'datasource.create', 'datasource:warehouse', { code: 'warehouse', builtin: true })
  return ok({ id, created: true, code: 'warehouse', type: 'api' })
}

// 拉取循环（与 tools.js apiSync 对齐；dry-run 只拉不落）
async function fetchRows(ds, jobLike, maxRows) {
  const base = String(ds.host || '').replace(/\/$/, '')
  const headers = {}
  let insecureFlag = false
  if (ds.auth_type === 'bearer' || ds.auth_type === 'basic') {
    // 0.1.50：密文须先 DPAPI unprotect 再 JSON.parse（原实现直接 parse 密文必失败，
    // 被静默吞掉 → Authorization 头从未设置）
    const conn = JSON.parse(unprotect(String(ds.conn_json_encrypted)).toString('utf8'))
    if (ds.auth_type === 'bearer') { const tk = String(conn.password || ''); if (tk) headers.Authorization = 'Bearer ' + tk }
    else headers.Authorization = 'Basic ' + Buffer.from((conn.username || '') + ':' + (conn.password || '')).toString('base64')
    insecureFlag = !!conn.insecure
  } else {
    insecureFlag = connInsecure(ds)
  }
  const pageParam = safeParse(jobLike.page_param_json ?? jobLike.page_param) || {}
  const query = safeParse(jobLike.query_json ?? jobLike.query) || {}
  const mode = jobLike.page_mode || 'none'
  const method = String(jobLike.method || 'GET').toUpperCase()
  const bodyTpl = safeParse(jobLike.body_json ?? jobLike.body)
  const rowsPath = jobLike.rows_path || ''
  const pageSize = Number(pageParam.size || 500)
  const rows = []
  let pages = 0, httpStatus = null, truncated = false, envelopeKeys = []
  const pull = async () => {
  while (true) {
    pages += 1
    const page = pages
    const params = new URLSearchParams()
    for (const [k, v] of Object.entries(query)) params.set(k, String(v))
    if (mode === 'page') { params.set(String(pageParam.page_param || 'pageIndex'), String(page)); params.set(String(pageParam.size_param || 'pageSize'), String(pageSize)) }
    const path = String(jobLike.path || '').replace(/^\/+/, '')
    const url = base + '/' + path + (params.toString() ? '?' + params.toString() : '')
    let resp, payload
    try {
      resp = await fetch(url, { method, headers, body: method !== 'GET' && bodyTpl ? JSON.stringify(bodyTpl) : undefined, signal: AbortSignal.timeout(15000) })
      httpStatus = resp.status
      payload = await resp.json()
    } catch (e) { const x = new Error('网络不可达：' + (e && e.message || e)); x.http = 502; x.code = 50402; throw x }
    if (httpStatus === 401 || httpStatus === 403) { const x = new Error('认证不通过（HTTP ' + httpStatus + '）'); x.http = 502; x.code = 50402; throw x }
    if (httpStatus >= 400) { const x = new Error('请求失败（HTTP ' + httpStatus + '）'); x.http = 502; x.code = 50402; throw x }
    envelopeKeys = payload && typeof payload === 'object' ? Object.keys(payload) : []
    let batch = payload
    if (rowsPath) {
      for (const part of rowsPath.split('.')) {
        if (batch && typeof batch === 'object' && part in batch) batch = batch[part]
        else { const x = new Error(`rows_path 未命中：${rowsPath} 缺 ${part}`); x.http = 502; x.code = 40001; throw x }
      }
    }
    if (!Array.isArray(batch)) { const x = new Error('rows_path 命中的不是数组'); x.http = 502; x.code = 40001; throw x }
    rows.push(...batch)
    if (rows.length >= maxRows) { truncated = true; rows.length = maxRows; break }
    if (!batch.length || (mode !== 'none' && batch.length < pageSize)) break
    if (mode === 'none') break
  }
  }
  await withTlsBypass(insecureFlag, pull)
  return { rows, pages, httpStatus, truncated, envelopeKeys }
}

function deriveColumns(rows) {
  const keys = new Set()
  for (const r of rows.slice(0, 50)) if (r && typeof r === 'object') Object.keys(r).forEach((k) => keys.add(k))
  return [...keys]
}

export async function dryRun(db, body) {
  const dsId = body.datasource_id == null ? null : Number(body.datasource_id)
  if (!body.path && dsId == null) return err(400, 40001, 'path 与 datasource_id 至少提供其一')
  const ds = dsId == null ? null : db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(dsId)
  if (dsId != null && !ds) return err(404, 40401, '数据源不存在')
  const jobLike = {
    path: body.path, method: body.method || 'GET', body: body.body ?? null,
    query: body.query ?? null, rows_path: body.rows_path || '', page_mode: body.page_mode || 'none',
    page_param: body.page_param ?? null, max_rows: body.max_rows,
  }
  const host = body.host || (ds ? ds.host : '')
  const maxRows = Math.max(1, Number(body.max_rows || 50))
  const t0 = Date.now()
  const { rows, pages, httpStatus, truncated, envelopeKeys } = await fetchRows({ ...ds, host }, jobLike, maxRows)
  const columns = deriveColumns(rows)
  const maxPreview = Math.max(1, Math.min(Number(body.max_preview || 20), 200))
  return ok({
    columns, preview: rows.slice(0, maxPreview), rows_total: rows.length,
    est_bytes: JSON.stringify(rows).length, http_status: httpStatus, pages, truncated,
    drift: false, envelope_keys: envelopeKeys,
    url_redacted: String(jobLike.method).toUpperCase() + ' ' + String(host).replace(/\/$/, '') + '/' + String(body.path || '').replace(/^\/+/, ''),
    run_id: 'dr-' + Date.now(), duration_ms: Date.now() - t0,
  })
}

export async function dryRunJob(db, jobId, maxPreviewQ) {
  const job = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(jobId))
  if (!job) return err(404, 40401, '作业不存在')
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(job.datasource_id))
  if (!ds) return err(404, 40401, '所属连接不存在')
  const maxPreview = Math.max(1, Math.min(Number(maxPreviewQ || 20), 200))
  const { rows, pages, httpStatus, truncated, envelopeKeys } = await fetchRows(ds, job, Math.max(1, Number(job.max_rows || 50)))
  const columns = deriveColumns(rows)
  return ok({
    columns, preview: rows.slice(0, maxPreview), rows_total: rows.length,
    est_bytes: JSON.stringify(rows).length, http_status: httpStatus, pages, truncated, drift: false,
    envelope_keys: envelopeKeys,
    url_redacted: String(job.method || 'GET').toUpperCase() + ' ' + String(ds.host).replace(/\/$/, '') + '/' + String(job.path || '').replace(/^\/+/, ''),
    run_id: 'dr-' + Date.now(),
  })
}

export function makeSnapshot(db, home, jobId, body) {
  const job = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(jobId))
  if (!job) return err(404, 40401, '作业不存在')
  const webappId = Number(body.webapp_id || 0)
  if (!webappId || !db.prepare('SELECT id FROM webapp WHERE tenant_id = 1 AND id = ?').get(webappId)) return err(400, 40001, 'webapp_id 不存在')
  const rowLimit = Math.max(1, Math.min(Number(body.row_limit ?? 500), 500))
  const wh = new DatabaseSync(join(home, 'data', 'm10warehouse.db'), { readOnly: true })
  let columns = [], rows = []
  try {
    const info = wh.prepare(`PRAGMA table_info("${String(job.target_table).replace(/"/g, '""')}")`).all()
    if (!info.length) return err(404, 40401, `目标表 ${job.target_table} 尚未落库`)
    columns = info.map((c) => c.name)
    rows = wh.prepare(`SELECT * FROM "${String(job.target_table).replace(/"/g, '""')}" LIMIT ?`).all(rowLimit)
  } finally { wh.close() }
  // 落 webapp_file[data]（provenance=api）——行内 JS 快照约定
  const payload = JSON.stringify({ columns, rows, table: job.target_table })
  const content = 'M10_DATA_FILES["data"] = ' + payload + ';'
  const exist = db.prepare("SELECT id FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND name = 'data'").get(webappId)
  if (exist) db.prepare("UPDATE webapp_file SET content = ?, kind = 'data', provenance = 'api', updated_at = ? WHERE id = ?").run(content, tsNow(), exist.id)
  else db.prepare("INSERT INTO webapp_file (tenant_id, webapp_id, name, kind, content, updated_at, provenance) VALUES (1, ?, 'data', 'data', ?, ?, 'api')").run(webappId, content, tsNow())
  writeAudit(db, 'api_sync.snapshot', `job:${job.code}`, { webapp_id: webappId, rows: rows.length })
  return ok({ webapp_id: webappId, rows: rows.length, table: job.target_table })
}
