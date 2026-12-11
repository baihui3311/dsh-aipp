// 阶段 1 同源路由（发布域只读面 + 产物页 + SPA 兜底 + 结构化 501）。
// createRoutes 独立导出（mold 同款）：冒烟探针可挂 node:http 全链路验证，零 Host 依赖。
// 契约基线：server/compat/openapi-python.json —— 响应封装 {code,message,data} 同形；
// 未实现端点一律 501 {code:50100,...}（双轨期切流按阶段补齐，写端点随阶段 2 MCP 一起切）。
import { existsSync, readFileSync, statSync, mkdirSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import { join } from 'node:path'
import * as store from './store.js'
import * as storeData from './store_data.js'
import * as sw from './store_write.js'
import * as dpapiMod from './dpapi.js'
import { isoZ } from './sqlite.js'
import { implement as implFn } from './tools.js'
let implCache = null

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message) { return { status, json: { code, message, data: null } } }
function notFound(message = '资源不存在') { return err(404, 40401, message) }

function webappPageHtml(db, id) {
  const html = store.webappPage(db, id)
  if (html == null) return notFound('webapp 不存在')
  return { status: 200, raw: html, contentType: 'text/html; charset=utf-8', headers: { 'Cache-Control': 'no-cache' } }
}

function webappLatestJson(db, id) {
  const latest = store.webappLatest(db, id)
  if (!latest) return notFound('webapp 不存在')
  return ok(latest)
}

function webappFileResp(db, id, name) {
  const f = store.webappFile(db, id, name)
  if (!f) return notFound('数据文件不存在')
  return {
    status: 200,
    raw: f.content,
    contentType: 'application/javascript; charset=utf-8',
    headers: { 'Cache-Control': 'no-cache' },
  }
}

function spaIndex(distDir) {
  const f = join(distDir, 'index.html')
  if (!existsSync(f)) return err(404, 40401, 'SPA dist not found')
  return { status: 200, raw: readFileSync(f, 'utf8'), contentType: 'text/html; charset=utf-8', headers: { 'Cache-Control': 'no-cache' } }
}

// query: URLSearchParams 或普通对象；path: 去掉前缀后的路径（如 "/gallery"）
const STARTED_AT = Date.now()

export function createRoutes({ db, distDir, prefix = '/m10', home = '', startedAt = STARTED_AT, pythonOrigin = 'http://127.0.0.1:8010' }) {
  return async function handler(req) {
    const path = (req.path || '').replace(new RegExp('^' + prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), '') || '/'
    const method = (req.method || 'GET').toUpperCase()
    const q = req.query || {}
    const qp = (k) => (q.get ? q.get(k) : q[k])

    // ---- 健康检查（无需鉴权，同 Python /health 语义） ----
    if (path === '/api/v1/healthx' || path === '/healthz') {
      // B-3 身份字段对齐（现场报告 2026-12-11）：面板 mismatch 判定与 doctor 冒烟
      // 依赖 {status,db,version} 三元组 + pid/uptime_s/db_path/warehouse
      const whPath = home ? join(home, 'data', 'm10warehouse.db') : 'data/m10warehouse.db'
      return ok({
        status: 'ok', db: 'up', version: '2.1.77-node-stage1',
        pid: process.pid, uptime_s: Math.round((Date.now() - startedAt) / 1000),
        db_path: home ? join(home, 'data', 'm10agent.db') : 'data/m10agent.db',
        warehouse: whPath,
      })
    }

    // ---- 发布域读面（阶段 1） ----
    if (method === 'GET' && path === '/api/v1/gallery')
      return ok(store.gallery(db, { category: qp('category'), kind: qp('kind'), q: qp('q') }))
    if (method === 'GET' && path === '/api/v1/sys/categories') return ok(store.sysCategories(db))
    if (method === 'GET' && path === '/api/v1/publish-entries')
      return ok(store.listEntries(db, {
        kind: qp('kind'), status: qp('status'), q: qp('q'), category: qp('category'),
        page: qp('page') || 1, size: qp('size') || 50,
      }))
    {
      const m = path.match(/^\/api\/v1\/publish-entries\/(\d+)$/)
      if (m && method === 'GET') {
        const e = store.entryDetail(db, m[1])
        return e ? ok(e) : notFound('发布条目不存在')
      }
    }

    // ---- 发布域写面（阶段 7）：actor=ui / confirm 恒真（界面人工操作），
    //      复用 tools.js 的发布域实现（守闸/血缘/2MB 校验/audit/log 全对齐） ----
    const writeImpl = () => {
      implCache = implCache || implFn(db, { existsSync, readFileSync, statSync, mkdirSync, writeFileSync }, { home, actor: 'ui', confirmDefault: true })
      return implCache
    }
    if (method === 'POST' && path === '/api/v1/publish-entries') {
      const body = JSON.parse(req.body || '{}')
      return ok(writeImpl().app_publish(body))
    }
    {
      const m = path.match(/^\/api\/v1\/publish-entries\/(\d+)\/(unpublish|republish)$/)
      if (m && method === 'POST') {
        const args = { entry_id: Number(m[1]), confirm: true }
        const r = m[2] === 'unpublish' ? writeImpl().app_unpublish(args) : writeImpl().app_republish(args)
        return ok(r)
      }
    }
    {
      const m = path.match(/^\/api\/v1\/publish-entries\/(\d+)$/)
      if (method === 'PUT' && m) {
        const body = JSON.parse(req.body || '{}')
        body.entry_id = Number(m[1])
        return ok(writeImpl().app_update(body))
      }
      if (method === 'DELETE' && m) {
        // 删除条目（快照按血缘保留）——对齐 publisher.py delete_entry
        const e = store.deleteEntry(db, Number(m[1]))
        return ok(e)
      }
    }
    if (method === 'GET' && path === '/api/v1/publish-logs')
      return ok(store.publishLogs(db, { action: qp('action'), actor: qp('actor'), page: qp('page') || 1, size: qp('size') || 50 }))
    if (method === 'GET' && path === '/api/v1/system-info') return ok(store.systemInfo(db))

    // ---- 数据面写层（阶段 7 续）：store_write.js 契约对齐 Python 管理面 ----
    const swr = (r) => (r && r.json && r.status ? r : ok(r))
    const wtry = (fn) => {
      try { return swr(fn()) }
      catch (e) { return err(e.http || 400, e.code || 40000, String((e && e.message) || e).slice(0, 200)) }
    }
    const wtryAsync = async (fn) => {
      try { return swr(await fn()) }
      catch (e) { return err(e.http || 400, e.code || 40000, String((e && e.message) || e).slice(0, 200)) }
    }
    const dpapiH = { protect: dpapiMod.protect, unprotect: dpapiMod.unprotect }
    {
      const m = path.match(/^\/api\/v1\/datasources\/(\d+)$/)
      if (method === 'POST' && path === '/api/v1/datasources')
        return wtry(() => sw.createDatasource(db, JSON.parse(req.body || '{}'), dpapiH))
      if (m && method === 'PUT') {
        const body = JSON.parse(req.body || '{}'); body.id = Number(m[1])
        return wtry(() => sw.updateDatasource(db, body, dpapiH))
      }
      if (m && method === 'DELETE') return wtry(() => sw.deleteDatasource(db, Number(m[1]), qp('force') === 'true'))
      const mt = path.match(/^\/api\/v1\/datasources\/(\d+)\/test$/)
      if (mt && method === 'POST') {
        const r = wtry(() => sw.datasourceTestWrite(db, Number(mt[1]), dpapiH))
        return r
      }
    }
    {
      const m = path.match(/^\/api\/v1\/api-connections\/(\d+)$/)
      if (method === 'POST' && path === '/api/v1/api-connections')
        return wtry(() => sw.createApiConnection(db, JSON.parse(req.body || '{}'), dpapiH))
      if (m && method === 'PUT') return wtry(() => sw.updateApiConnection(db, Number(m[1]), JSON.parse(req.body || '{}'), dpapiH))
      if (m && method === 'DELETE') return wtry(() => sw.deleteApiConnection(db, home, Number(m[1]), qp('force') === 'true'))
    }
    {
      const m = path.match(/^\/api\/v1\/api-connections\/jobs\/(\d+)(\/(run|toggle))?$/
      )
      if (method === 'POST' && path === '/api/v1/api-connections/jobs') {
        const body = JSON.parse(req.body || '{}')
        return wtry(() => {
          const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(body.datasource_id))
          if (!ds) return err(404, 40401, '数据源不存在')
          const extras = sw.connExtras(ds)
          const prefix = extras.table_prefix || `api_${String(ds.code).replace(/[^A-Za-z0-9]/g, '_')}_`
          return sw.createJob(db, Number(body.datasource_id), body, prefix)
        })
      }
      if (m && method === 'PUT' && !m[2]) return wtry(() => sw.updateJob(db, Number(m[1]), JSON.parse(req.body || '{}')))
      if (m && method === 'DELETE' && !m[2]) return wtry(() => sw.deleteJob(db, home, Number(m[1])))
      if (m && method === 'PUT' && m[3] === 'toggle') {
        const body = JSON.parse(req.body || '{}')
        return wtry(() => sw.toggleJob(db, Number(m[1]), body.enabled !== false))
      }
      if (m && method === 'POST' && m[3] === 'run') {
        return wtryAsync(() => writeImpl().api_sync({ job_id: Number(m[1]) }))
      }
    }

    // ---- 产物页（SPA 之外的同源产物面，与 main.py 三端点同形） ----
    {
      const m = path.match(/^\/webapp\/(\d+)$/)
      if (m && method === 'GET') return webappPageHtml(db, m[1])
    }
    {
      const m = path.match(/^\/webapp\/(\d+)\/latest$/)
      if (m && method === 'GET') return webappLatestJson(db, m[1])
    }
    {
      const m = path.match(/^\/webapp\/(\d+)\/files\/([^/]+)$/)
      if (m && method === 'GET') return webappFileResp(db, m[1], decodeURIComponent(m[2]))
    }

    // ---- 数据面读层（阶段 7 续）：datasources / api-connections / jobs / data ----
    if (method === 'GET' && path === '/api/v1/datasources') return ok(storeData.listDatasources(db))
    {
      const m = path.match(/^\/api\/v1\/datasources\/(\d+)$/)
      if (m && method === 'GET') {
        const ds = storeData.getDatasource(db, m[1])
        return ds ? ok(ds) : notFound('数据源不存在')
      }
      const mv = path.match(/^\/api\/v1\/datasources\/(\d+)\/views$/)
      if (mv && method === 'GET') return ok(storeData.datasourceViews(db, mv[1]))
    }
    if (method === 'GET' && path === '/api/v1/api-connections') return ok(storeData.listApiConnections(db, home))
    {
      const m = path.match(/^\/api\/v1\/api-connections\/(\d+)$/)
      if (m && method === 'GET') {
        const c = storeData.getApiConnection(db, m[1])
        return c ? ok(c) : notFound('API 连接不存在')
      }
      const mj = path.match(/^\/api\/v1\/api-connections\/jobs$/)
      if (mj && method === 'GET') return ok(storeData.listJobs(db, qp('datasource_id') ? Number(qp('datasource_id')) : null))
    }
    if (method === 'GET' && path === '/api/v1/api-connections/tables') return ok(storeData.warehouseTables(db, home))
    if (method === 'GET' && path === '/api/v1/api-connections/data') {
      const table = qp('table'), page = qp('page') || 1, size = qp('size') || 50, kw = qp('keyword') || ''
      const r = storeData.warehouseBrowse(home, table, page, size, kw)
      return r ? ok({ total: r.total, page: r.page, size: r.size, rows: r.rows, columns: r.columns, table }) : notFound(`表 ${table} 不存在`)
    }
    {
      const m = path.match(/^\/api\/v1\/api-connections\/data\/detail$/)
      if (m && method === 'GET') {
        const table = qp('table')
        const r = storeData.warehouseBrowse(home, table, 1, 3, '')
        return r ? ok({ table, columns: (r.columns || []).map((c) => ({ name: c })), sample: r.rows }) : notFound(`表 ${table} 不存在`)
      }
    }
    if (method === 'GET' && path === '/api/v1/webapp-refresh-tasks') {
      const wid = qp('webapp_id')
      if (!wid) { const e = new Error('webapp_id Field required'); e.http = 400; e.code = 40001; throw e }
      const rows = db.prepare('SELECT * FROM webapp_refresh_task WHERE tenant_id = 1 AND webapp_id = ? ORDER BY id').all(Number(wid))
      return ok({ items: rows.map((r) => ({
        id: Number(r.id), webapp_id: Number(r.webapp_id), datasource_id: Number(r.datasource_id),
        sql: r.sql, interval_minutes: Number(r.interval_minutes), enabled: !!r.enabled,
        row_limit: Number(r.row_limit), last_run_at: isoZ(r.last_run_at),
        last_status: r.last_status ?? null, last_error: r.last_error ?? null,
      })) })
    }
    // ---- SPA 静态兜底（单文件 SPA；真实文件直发，其余回 index.html） ----
    // ---- SPA 静态兜底（单文件 SPA；真实文件直发，其余回 index.html） ----
    if (distDir && method === 'GET' && !path.startsWith('/api/')) {
      const rel = path === '/' ? 'index.html' : decodeURIComponent(path).replace(/^\/+/, '')
      const f = join(distDir, rel)
      if (rel && !rel.includes('..') && existsSync(f)) {
        const types = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon' }
        const type = types[rel.slice(rel.lastIndexOf('.'))] || 'application/octet-stream'
        return { status: 200, raw: readFileSync(f), contentType: type }
      }
      return spaIndex(distDir)
    }

    // ---- 其余 /api/*：双轨切流——Python 后端在场时透明反代（同源全功能），
    //      不在场时结构化 503（面板壳/已实现面仍可用）。
    if (path.startsWith('/api/')) {
      try {
        const target = pythonOrigin + path + (req.search || '')
        const resp = await fetch(target, {
          method,
          headers: req.headers && req.headers.authorization ? { Authorization: req.headers.authorization } : {},
          signal: AbortSignal.timeout(15000),
        })
        const text = await resp.text()
        let json = null
        try { json = JSON.parse(text) } catch { /* 非 JSON 原样透传 text */ }
        return json
          ? { status: resp.status, json }
          : { status: resp.status, raw: text, contentType: resp.headers.get('content-type') || 'text/plain' }
      } catch (e) {
        return err(503, 50300, `Python 后端未运行（8010 不可达）：${String(e && e.message || e).slice(0, 100)}；同源只读面（画廊/产物页）不受影响`)
      }
    }
    return notFound('Not Found')
  }
}

// 宿主回调适配（erp server 同款）：兼容 Node 风格 (req,res) 与契约风格 (request)。
// 宿主传入 (req,res) 时读 body 并转契约请求；契约风格直接透传。
export function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = []
    req.on('data', (c) => chunks.push(c))
    req.on('end', () => resolve(Buffer.concat(chunks)))
    req.on('error', reject)
  })
}

export function wrapHandler(handler) {
  return async (a, b) => {
    if (b && typeof b.end === 'function') {
      const req = a, res = b
      const url = new URL(req.url, 'http://127.0.0.1')
      const rawBody = ['POST', 'PUT', 'DELETE'].includes(req.method) ? await readBody(req) : null
      const r = await Promise.resolve(handler({
        method: req.method,
        path: url.pathname,
        query: url.searchParams,
        headers: req.headers,
        body: rawBody ? rawBody.toString('utf8') : undefined,
      }))
        .then((r) => {
          res.writeHead(r.status, Object.assign({ 'Content-Type': r.contentType || 'application/json; charset=utf-8' }, r.headers || {}))
          res.end(r.raw != null ? r.raw : (r.json === undefined || r.json === null ? '' : JSON.stringify(r.json)))
        })
        .catch((e) => {
          const payload = JSON.stringify({ code: e.http || 500, message: String((e && e.message) || e).slice(0, 200), data: null })
          res.writeHead(e.http || 500, { 'Content-Type': 'application/json; charset=utf-8' })
          res.end(payload)
        })
      return undefined
    }
    return handler(a)
  }
}
