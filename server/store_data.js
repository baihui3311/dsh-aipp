// 数据面读层 DAO（阶段 7 续）：datasources / api-connections / jobs
// / warehouse tables+data——出参对齐 Python datasource_out / _conn_out / _job_out。
// extras（headers/insecure/table_prefix/write_mode/empty_protect）存于 DPAPI
// conn_json 内部（对齐 _conn_extras：解密失败回 CONN_DEFAULTS，凭据不出）。
import { join } from 'node:path'
import * as fsSync2 from 'node:fs'
import { existsSync } from 'node:fs'
import { DatabaseSync } from 'node:sqlite'
import { isoZ } from './sqlite.js'
import { unprotect } from './dpapi.js'

const CONN_DEFAULTS = { headers: {}, insecure: false, table_prefix: '', write_mode: 'replace', empty_protect: true }

function safeParse(json) { try { return json ? JSON.parse(json) : null } catch { return null } }
function decryptConn(ds) {
  try { return JSON.parse(unprotect(Buffer.from(ds.conn_json_encrypted, 'base64')).toString('utf8')) }
  catch { return null }
}
function connExtras(ds) {
  const plain = decryptConn(ds)
  const out = { ...CONN_DEFAULTS }
  if (plain) for (const k of Object.keys(out)) if (k in plain) out[k] = plain[k]
  return out
}
function openWh(home) { return new DatabaseSync(join(home, 'data', 'm10warehouse.db')) }
function q(ident) { return '"' + String(ident).replace(/"/g, '""') + '"' }

// ---- datasources（对齐 datasource_out 白名单 + view/grant 计数）----
function datasourceOut(db, ds) {
  let viewCount = 0, grantCount = 0
  try { viewCount = Number(db.prepare("SELECT COUNT(*) AS n FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ? AND status = 'active'").get(ds.id).n) } catch { /* table may lag */ }
  try { grantCount = Number(db.prepare('SELECT COUNT(*) AS n FROM datasource_grant WHERE tenant_id = 1 AND datasource_id = ?').get(ds.id).n) } catch { /* table may lag */ }
  return {
    id: Number(ds.id), name: ds.name, code: ds.code, type: ds.type,
    host: ds.host, port: Number(ds.port ?? 0), database: ds.database_name,
    auth_type: ds.auth_type, username: ds.username ?? null,
    readonly: !!ds.readonly, status: ds.status,
    last_test_at: isoZ(ds.last_test_at), last_test_reason: ds.last_test_reason ?? null,
    remark: ds.remark ?? null, view_count: viewCount, grant_count: grantCount,
    created_at: isoZ(ds.created_at), updated_at: isoZ(ds.updated_at),
  }
}

export function listDatasources(db) {
  const rows = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 ORDER BY id').all()
  return { items: rows.map((ds) => datasourceOut(db, ds)) }
}

export function getDatasource(db, id) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(id))
  return ds ? datasourceOut(db, ds) : null
}

export function datasourceViews(db, dsId) {
  const rows = db.prepare('SELECT id, view_name, display_name, status, datasource_id, registered_at AS created_at FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id').all(Number(dsId))
  return { items: rows.map((r) => ({ id: Number(r.id), view_name: r.view_name, display_name: r.display_name ?? null, status: r.status, datasource_id: Number(r.datasource_id), created_at: isoZ(r.created_at) })) }
}

// 探活：sqlite 真探活；api 回读状态；其余回显状态（Node 面不提供 pyodbc 探活，
// 多方言连通验证走 MCP ds_query 实查）
export function datasourceTest(db, dsId) {
  const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(dsId))
  if (!ds) return null
  if (ds.type === 'sqlite') {
    const ok = existsSync(ds.host || '')
    db.prepare('UPDATE datasource SET status = ?, last_test_at = CURRENT_TIMESTAMP, last_test_reason = ? WHERE id = ?')
      .run(ok ? 'connected' : 'error', ok ? 'ok' : 'db_denied', ds.id)
    return { success: ok, latency_ms: 1, reason_code: ok ? null : 'db_denied' }
  }
  return { success: ds.status === 'connected', latency_ms: 0, reason_code: ds.last_test_reason || null }
}

// ---- api-connections（对齐 _conn_out + _job_out）----
function jobOut(j) {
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

export function connOut(db, ds, home) {
  const extras = connExtras(ds)
  const jobs = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id').all(ds.id)
  // 行数口径：last_rows（Node sync 写入）优先，历史行（Python 时代未写）回退
  // warehouse 实际 COUNT——与 tables 端点同口径，避免「落库 0 行」假象
  const whCounts = (() => {
    const map = new Map()
    if (!home) return map
    try {
      const wh = new DatabaseSync(join(home, 'data', 'm10warehouse.db'), { readOnly: true })
      try {
        for (const j of jobs) {
          try { map.set(j.target_table, Number(wh.prepare('SELECT COUNT(*) AS n FROM "' + String(j.target_table).replace(/"/g, '""') + '"').get()?.n || 0)) } catch { map.set(j.target_table, 0) }
        }
      } finally { wh.close() }
    } catch { /* warehouse 缺失按 0 */ }
    return map
  })()
  const rowsOf = (j) => j.last_rows != null ? Number(j.last_rows) : (whCounts.get(j.target_table) ?? 0)
  return {
    id: Number(ds.id), name: ds.name, code: ds.code, base_url: ds.host,
    auth_type: ds.auth_type, username: ds.username ?? null, status: ds.status,
    last_test_at: isoZ(ds.last_test_at), last_test_reason: ds.last_test_reason ?? null,
    remark: ds.remark ?? null, headers: extras.headers, insecure: !!extras.insecure,
    table_prefix: extras.table_prefix || `api_${String(ds.code).replace(/[^A-Za-z0-9]/g, '_')}_`,
    write_mode: extras.write_mode, empty_protect: !!extras.empty_protect,
    created_at: isoZ(ds.created_at), updated_at: isoZ(ds.updated_at),
    jobs: jobs.map((j) => Object.assign(jobOut(j), { rows: rowsOf(j), last_rows: rowsOf(j) })), job_count: jobs.length,
    row_total: jobs.reduce((acc, j) => acc + rowsOf(j), 0),
  }
}

function warehouseBytes(home) {
  try { return fsSync2.statSync(join(home, 'data', 'm10warehouse.db')).size } catch { return 0 }
}

export function listApiConnections(db, home) {
  const rows = db.prepare("SELECT * FROM datasource WHERE tenant_id = 1 AND type = 'api' ORDER BY id").all()
  const items = rows.map((ds) => connOut(db, ds, home))
  return {
    items, total: items.length,
    job_total: items.reduce((a, b) => a + b.job_count, 0),
    row_total: items.reduce((a, b) => a + b.row_total, 0),
    warehouse_bytes: warehouseBytes(home),
  }
}

export function getApiConnection(db, dsId, home) {
  const ds = db.prepare("SELECT * FROM datasource WHERE tenant_id = 1 AND type = 'api' AND id = ?").get(Number(dsId))
  return ds ? connOut(db, ds, home) : null
}

export function listJobs(db, dsId) {
  const rows = dsId != null
    ? db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id').all(Number(dsId))
    : db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 ORDER BY id').all()
  return { total: rows.length, items: rows.map(jobOut) }
}

// ---- warehouse 浏览（tables + 分页 data）----
export function warehouseTables(db, home) {
  const wh = openWh(home)
  const items = []
  let dbBytes = 0, dbPath = ''
  const jobs = db.prepare("SELECT id, code, name, write_mode, enabled, interval_minutes, last_status, last_error, datasource_id, target_table FROM api_sync_job WHERE tenant_id = 1").all()
  const jobsByTable = new Map(jobs.map((j) => [j.target_table, j]))
  const dsById = new Map(db.prepare("SELECT id, code, name, status, auth_type FROM datasource WHERE tenant_id = 1").all().map((d) => [Number(d.id), d]))
  const connIds = new Set(jobs.map((j) => Number(j.datasource_id)))
  const conns = {}
  for (const cid of connIds) { const d = dsById.get(cid); if (d) conns[cid] = d }
  try {
    const pageInfo = wh.prepare('PRAGMA page_size').get()
    const pageCount = wh.prepare('PRAGMA page_count').get()
    dbBytes = Number(pageInfo.page_size) * Number(pageCount.page_count)
    dbPath = join(home, 'data', 'm10warehouse.db')
    const names = wh.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").all().map((r) => r.name)
    for (const t of names) {
      const colsAll = wh.prepare(`PRAGMA table_info(${q(t)})`).all().map((c) => c.name)
      const cols = colsAll.filter((c) => !c.startsWith('_m10_'))
      const n = Number(wh.prepare(`SELECT COUNT(*) AS n FROM ${q(t)}`).get().n)
      // data_bytes 口径对齐 Python：按全列（含 _m10_）计算
      const sizeExpr = colsAll.map((c) => `COALESCE(SUM(LENGTH(CAST(${q(c)} AS TEXT))),0)`).join(' + ') || '0'
      const dataBytes = Number(wh.prepare(`SELECT ${sizeExpr} FROM ${q(t)}`).get()?.[Object.keys(wh.prepare(`SELECT ${sizeExpr} FROM ${q(t)}`).get())[0]] ?? 0)
      const j = jobsByTable.get(t)
      const d = dsById.get(Number(j.datasource_id)) || null
      const lastSynced = j ? String((db.prepare('SELECT last_run_at FROM api_sync_job WHERE id = ?').get(j.id) || {}).last_run_at || '').replace('T', ' ').slice(0, 19) : null
      items.push({
        table: t, columns: cols.length, rows: n, data_bytes: dataBytes,
        last_synced_at: lastSynced,
        job_id: j ? Number(j.id) : null, job_name: j ? j.name : null, job_code: j ? j.code : null,
        write_mode: j ? j.write_mode : null, enabled: j ? !!j.enabled : false,
        interval_minutes: j ? Number(j.interval_minutes) : null,
        last_status: j ? j.last_status : null,
        last_error: j && j.last_error ? String(j.last_error).slice(0, 180) : null,
        conn_id: d ? Number(d.id) : (j ? Number(j.datasource_id) : null),
        conn_code: d ? d.code : null, conn_name: d ? d.name : null,
        conn_status: d ? d.status : null, conn_auth_type: d ? d.auth_type : null,
      })
      void lastSynced
    }
  } finally { wh.close() }
  // 组聚合（对齐 tables() 的 groups）+ 孤儿组后置
  const buckets = new Map()
  for (const it of items) {
    const cid = it.conn_id
    if (!buckets.has(cid)) buckets.set(cid, [])
    buckets.get(cid).push(it)
  }
  const groups = []
  for (const [cid, gitems] of buckets) {
    const d = cid ? dsById.get(cid) : null
    const statuses = gitems.filter((r) => r.job_id).map((r) => String(r.last_status || ''))
    let worst = 'pending'
    if (statuses.includes('error')) worst = 'error'
    else if (statuses.length && gitems.filter((r) => r.job_id).every((r) => !r.enabled)) worst = 'disabled'
    else if (statuses.includes('ok')) worst = 'ok'
    groups.push({
      conn_id: cid, conn_code: d ? d.code : null, conn_name: d ? d.name : null,
      conn_status: d ? d.status : null, conn_auth_type: d ? d.auth_type : null,
      table_count: gitems.length, row_total: gitems.reduce((a, b) => a + b.rows, 0),
      data_bytes: gitems.reduce((a, b) => a + b.data_bytes, 0),
      last_synced_at: gitems.map((r) => r.last_synced_at).filter(Boolean).sort().pop() || null,
      worst_status: worst, orphan: !cid,
    })
  }
  groups.sort((a, b) => (b.last_synced_at || '').localeCompare(a.last_synced_at || ''))
  groups.sort((a, b) => Number(a.orphan) - Number(b.orphan))
  const connTotal = Number(db.prepare("SELECT COUNT(*) AS n FROM datasource WHERE tenant_id = 1 AND type = 'api'").get().n)
  return { items, groups, db_bytes: dbBytes, db_path: dbPath, row_total: items.reduce((a, b) => a + b.rows, 0), conn_total: connTotal, table_total: items.length, orphan_count: groups.filter((g) => g.orphan).length }
}

export function warehouseBrowse(home, table, page, size, keyword) {
  const wh = openWh(home)
  try {
    const info = wh.prepare(`PRAGMA table_info(${q(table)})`).all()
    if (!info.length) return null
    const total = Number(wh.prepare(`SELECT COUNT(*) AS n FROM ${q(table)}${keyword ? ` WHERE CAST(rowid AS TEXT) LIKE '%${keyword}%'` : ''}`).get().n)
    const cols = info.map((c) => c.name)
    const off = (Number(page) - 1) * Number(size)
    const stmt = `SELECT rowid AS _rowid, ${cols.map(q).join(', ')} FROM ${q(table)}${keyword ? ` WHERE ${cols.map((c) => `CAST(${q(c)} AS TEXT) LIKE '%${keyword}%'`).join(' OR ')}` : ''} ORDER BY rowid LIMIT ${Number(size)} OFFSET ${off}`
    // rows 对齐 Python 契约：二维数组（按列序），SPA 按 r[列索引] 解析
    const rows = wh.prepare(stmt).all().map((r) => cols.map((c) => r[c]))
    return { total, page: Number(page), size: Number(size), columns: cols, rows, table }
  } finally { wh.close() }
}
