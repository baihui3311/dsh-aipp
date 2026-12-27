// 阶段 1 同源路由（发布域只读面 + 产物页 + SPA 兜底 + 结构化 501）。
// createRoutes 独立导出（mold 同款）：冒烟探针可挂 node:http 全链路验证，零 Host 依赖。
// 契约基线：server/compat/openapi-python.json —— 响应封装 {code,message,data} 同形；
// 未实现端点一律 501 {code:50100,...}（双轨期切流按阶段补齐，写端点随阶段 2 MCP 一起切）。
import { existsSync, readFileSync, statSync, mkdirSync, writeFileSync } from 'node:fs'
import os from 'node:os'
import { join, resolve as pathResolve, isAbsolute as pathIsAbsolute } from 'node:path'
import * as store from './store.js'
import * as storeData from './store_data.js'
import * as sw from './store_write.js'
import * as sa from './store_admin.js'
import * as so from './store_apiops.js'
import * as sd from './store_dsadv.js'
import * as skb from './store_kbw.js'
import * as sar from './store_admin_read.js'
import * as kbjs from './kb.js'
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

// multipart/form-data 极简解包（kb 文档上传）：binary 往返保证字节安全
function parseMultipart(req) {
  const ct = (req.headers && req.headers['content-type']) || ''
  const m = /boundary=(?:"([^"]+)"|([^;]+))/i.exec(ct)
  if (!m || req.body == null) return null
  const boundary = '--' + (m[1] || m[2])
  const buf = Buffer.isBuffer(req.body) ? req.body : Buffer.from(String(req.body), 'binary')
  const parts = buf.toString('binary').split(boundary)
  const out = { fields: {}, files: [] }
  for (const part of parts) {
    const headEnd = part.indexOf('\r\n\r\n')
    if (headEnd < 0) continue
    const head = part.slice(0, headEnd)
    let body = part.slice(headEnd + 4)
    if (body.endsWith('\r\n')) body = body.slice(0, -2)
    const nameM = /name="([^"]+)"/i.exec(head)
    const fileM = /filename="([^"]*)"/i.exec(head)
    if (!nameM) continue
    if (fileM) out.files.push({ name: nameM[1], filename: fileM[1], bytes: Buffer.from(body, 'binary') })
    else out.fields[nameM[1]] = body
  }
  return out
}

// query: URLSearchParams 或普通对象；path: 去掉前缀后的路径（如 "/gallery"）
const STARTED_AT = Date.now()

export function createRoutes({ db, distDir, prefix = '/m10', home = '', startedAt = STARTED_AT, pythonOrigin = 'http://127.0.0.1:8010', ext = null, pluginVersion = '' }) {
  return async function handler(req) {
    const path = (req.path || '').replace(new RegExp('^' + prefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), '') || '/'
    const method = (req.method || 'GET').toUpperCase()
    const q = req.query || {}
    const qp = (k) => (q.get ? q.get(k) : q[k])

    // ---- 健康检查（无需鉴权，同 Python /health 语义） ----
    if (path === '/health') {
      // 根级裸 JSON（main.py health：无 {code,message,data} 信封；down 时 503）
      const h = store.healthShape ? store.healthShape({ home, startedAt }) : null
      void h
      const whPath = home ? join(home, 'data', 'm10warehouse.db') : 'data/m10warehouse.db'
      const dbPath = home ? join(home, 'data', 'm10agent.db') : 'data/m10agent.db'
      const dbUp = existsSync(dbPath)
      const body = { status: dbUp ? 'ok' : 'degraded', db: dbUp ? 'up' : 'down', version: '2.1.77-node', pid: process.pid, uptime_s: Math.round((Date.now() - startedAt) / 1000), db_path: dbPath, warehouse: whPath }
      return { status: dbUp ? 200 : 503, raw: JSON.stringify(body), contentType: 'application/json; charset=utf-8' }
    }
    if (path === '/api/v1/healthx' || path === '/healthz') {
      // B-3 身份字段对齐（现场报告 2026-12-11）：面板 mismatch 判定与 doctor 冒烟
      // 依赖 {status,db,version} 三元组 + pid/uptime_s/db_path/warehouse
      const whPath = home ? join(home, 'data', 'm10warehouse.db') : 'data/m10warehouse.db'
      return ok({
        status: 'ok', db: 'up', version: '2.1.77-node-stage1',
        // 0.1.46 前后端版本一致性检测：SPA 用自身版本与此字段比对，不一致时提示重启 DSH
        plugin_version: pluginVersion,
        pid: process.pid, uptime_s: Math.round((Date.now() - startedAt) / 1000),
        db_path: home ? join(home, 'data', 'm10agent.db') : 'data/m10agent.db',
        warehouse: whPath,
        // P1-6（2026-12-12 报告）：bootstrap schema 失败清单透出（空数组=全部就绪）
        schema_failed: (globalThis.__M10_SCHEMA_FAILED || []),
        // 0.1.33 数据目录解耦：迁移水位与库位置透出（系统信息页可见）
        schema: (globalThis.__M10_SCHEMA_INFO || {}),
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
        // 删除条目（快照按血缘保留）——复用 tools.js app_delete（三写事务+日志留痕）
        return ok(writeImpl().app_delete({ entry_id: Number(m[1]) }))
      }
    }
    if (method === 'GET' && path === '/api/v1/publish-logs')
      return ok(store.publishLogs(db, { action: qp('action'), actor: qp('actor'), page: qp('page') || 1, size: qp('size') || 50 }))
    if (method === 'GET' && path === '/api/v1/system-info') return ok(store.systemInfo(db, home))

    // ---- exports 落盘（批次 C OP-2）：预览副本直接写工作区 exports 目录 ----
    if (method === 'POST' && path === '/api/v1/exports/save') {
      const body = JSON.parse(req.body || '{}')
      if (!body.html || typeof body.html !== 'string') return err(400, 40001, 'html 必填（预览页 outerHTML 字符串）')
      const expDir = process.env.M10_EXPORTS_DIR
        ? (pathIsAbsolute(process.env.M10_EXPORTS_DIR) ? process.env.M10_EXPORTS_DIR : pathResolve(process.cwd(), process.env.M10_EXPORTS_DIR))
        : (home ? join(home, 'work', 'exports') : join(process.cwd(), 'work', 'exports'))
      mkdirSync(expDir, { recursive: true })
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
      const safe = String(body.title || 'webapp').replace(/[\\/:*?"<>|]/g, '_').slice(0, 60)
      const file = join(expDir, safe + '-' + stamp + '.html')
      writeFileSync(file, body.html, 'utf8')
      return ok({ file, dir: expDir, bytes: Buffer.byteLength(body.html, 'utf8') })
    }

    // ---- 数据面写层（阶段 7 续）：store_write.js 契约对齐 Python 管理面 ----
    const swr = (r) => (r && r.json && r.status ? r : ok(r))
    const jbody = () => { try { return JSON.parse(req.body || '{}') } catch { return {} } }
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
        // 0.1.47：真实连库测试经 Worker 异步执行（原同步占位 pending-node-dialect）
        return await wtryAsync(() => sw.datasourceTestWrite(db, Number(mt[1]), dpapiH))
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

    // ---- api-connections 运维（warehouse/dry-run/snapshot）----
    if (method === 'POST' && path === '/api/v1/api-connections/warehouse') return so.ensureWarehouse(db)
    if (method === 'POST' && path === '/api/v1/api-connections/dry-run') return wtryAsync(() => so.dryRun(db, jbody()))
    {
      const m = path.match(/^\/api\/v1\/api-connections\/jobs\/(\d+)\/(dry-run|snapshot)$/)
      if (m && method === 'POST' && m[2] === 'dry-run') return wtryAsync(() => so.dryRunJob(db, Number(m[1]), qp('max_preview')))
      if (m && method === 'POST' && m[2] === 'snapshot') return wtry(() => so.makeSnapshot(db, home, Number(m[1]), jbody()))
    }

    // ---- sys/categories 写 ----
    if (method === 'POST' && path === '/api/v1/sys/categories') return sa.createCategory(db, jbody())
    if (method === 'POST' && path === '/api/v1/sys/categories/import') {
      const mp = parseMultipart(req)
      const bytes = mp && mp.files.length ? mp.files[0].bytes : (req.body ? Buffer.from(String(req.body), 'binary') : null)
      if (!bytes || !bytes.length) return err(400, 40001, 'multipart file 字段缺失')
      return wtryAsync(() => sa.importCategories(db, bytes))
    }
    {
      const m = path.match(/^\/api\/v1\/sys\/categories\/(\d+)$/)
      if (m && method === 'PUT') return sa.updateCategory(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return sa.deleteCategory(db, Number(m[1]))
    }

    // ---- orgs 写 ----
    if (method === 'POST' && path === '/api/v1/orgs') return sa.createOrg(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/orgs\/(\d+)$/)
      const mv = path.match(/^\/api\/v1\/orgs\/(\d+)\/(move|status)$/)
      if (mv && method === 'PUT' && mv[2] === 'move') return sa.moveOrg(db, Number(mv[1]), jbody())
      if (mv && method === 'PUT' && mv[2] === 'status') return sa.setOrgStatus(db, Number(mv[1]), jbody())
      if (m && method === 'PUT') return sa.updateOrg(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return sa.deleteOrg(db, Number(m[1]))
    }

    // ---- configs 写 ----
    if (method === 'POST' && path === '/api/v1/configs') return sa.createConfig(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/configs\/([^/]+)\/([^/]+)$/)
      if (m && method === 'PUT') return sa.updateConfig(db, decodeURIComponent(m[1]), decodeURIComponent(m[2]), jbody())
      if (m && method === 'DELETE') return sa.deleteConfig(db, decodeURIComponent(m[1]), decodeURIComponent(m[2]))
    }

    // ---- i18n 写 ----
    if (method === 'PUT' && path === '/api/v1/i18n/entry') return sa.upsertI18n(db, jbody())
    if (method === 'POST' && path === '/api/v1/i18n/seed') return sa.seedI18n()
    if (method === 'POST' && path === '/api/v1/i18n/import') {
      const mp = parseMultipart(req)
      const bytes = mp && mp.files.length ? mp.files[0].bytes : (req.body ? Buffer.from(String(req.body), 'binary') : null)
      if (!bytes || !bytes.length) return err(400, 40001, 'multipart file 字段缺失')
      return wtryAsync(() => sa.importI18n(db, bytes))
    }

    // ---- memory 自助 ----
    if (method === 'POST' && path === '/api/v1/memory/clear') return sa.clearMemory(db)
    if (method === 'POST' && path === '/api/v1/memory/consolidate') return sa.consolidateMemory(db)
    {
      const m = path.match(/^\/api\/v1\/memory\/(\d+)$/)
      if (m && method === 'DELETE') return sa.deleteMemory(db, Number(m[1]))
    }

    // ---- agents 写 ----
    if (method === 'POST' && path === '/api/v1/agents') return sa.createAgent(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/agents\/(\d+)$/)
      const ma = path.match(/^\/api\/v1\/agents\/(\d+)\/(publish|offline)$/)
      if (ma && method === 'POST' && ma[2] === 'publish') return sa.publishAgent(db, Number(ma[1]))
      if (ma && method === 'POST' && ma[2] === 'offline') return sa.offlineAgent(db, Number(ma[1]))
      if (m && method === 'PUT') return sa.updateAgent(db, Number(m[1]), jbody())
    }

    // ---- apps 写 ----
    if (method === 'POST' && path === '/api/v1/apps') return sa.createApp(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/apps\/(\d+)$/)
      const ma = path.match(/^\/api\/v1\/apps\/(\d+)\/(publish|offline)$/)
      if (ma && method === 'POST' && ma[2] === 'publish') return sa.publishApp(db, Number(ma[1]))
      if (ma && method === 'POST' && ma[2] === 'offline') return sa.offlineApp(db, Number(ma[1]))
      if (m && method === 'PUT') return sa.updateApp(db, Number(m[1]), jbody())
    }

    // ---- webapps 写 ----
    if (method === 'POST' && path === '/api/v1/webapps') return sa.createWebapp(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/webapps\/(\d+)$/)
      if (m && method === 'PUT') return sa.updateWebapp(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return sa.deleteWebapp(db, Number(m[1]))
    }

    // ---- webapp-refresh-tasks 写 ----
    if (method === 'POST' && path === '/api/v1/webapp-refresh-tasks') return sa.createRefreshTask(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/webapp-refresh-tasks\/(\d+)(\/run)?$/)
      if (m && method === 'POST' && m[2] === '/run') return wtryAsync(() => sd.runRefreshTask(db, home, Number(m[1])))
      if (m && method === 'PUT') return sa.updateRefreshTask(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return sa.deleteRefreshTask(db, Number(m[1]))
    }

    // ---- discovery config ----
    if (method === 'PUT' && path === '/api/v1/discovery/config') return sa.putDiscoveryConfig(db, jbody())

    // ---- datasources 高级写（grants/views/templates/table-regs/preview）----
    {
      const dg = path.match(/^\/api\/v1\/datasources\/(\d+)\/grants(?:\/(\d+))?$/)
      if (dg && method === 'POST') return sd.bindGrant(db, Number(dg[1]), jbody())
      if (dg && method === 'DELETE') return sd.unbindGrant(db, Number(dg[1]), Number(dg[2]))
      const dv = path.match(/^\/api\/v1\/datasources\/(\d+)\/views(?:\/(\d+)(\/preview)?)?$/)
      if (dv && method === 'POST' && dv[3] === '/preview') return wtryAsync(() => sd.previewView(db, Number(dv[1]), Number(dv[2]), jbody()))
      if (dv && method === 'POST') return sd.registerView(db, Number(dv[1]), jbody())
      if (dv && method === 'DELETE') return sd.unregisterView(db, Number(dv[1]), Number(dv[2]))
      if (method === 'POST' && /^\/api\/v1\/datasources\/\d+\/tables\/preview$/.test(path)) {
        const dsId = Number(path.match(/^\/api\/v1\/datasources\/(\d+)\/tables\/preview$/)[1])
        return wtryAsync(() => sd.previewTable(db, dsId, jbody()))
      }
      const tr = path.match(/^\/api\/v1\/datasources\/(\d+)\/table-regs$/)
      if (tr && method === 'PUT') return sd.saveTableRegs(db, Number(tr[1]), jbody())
      const tp = path.match(/^\/api\/v1\/datasources\/(\d+)\/templates(?:\/(\d+)(\/test)?)?$/)
      if (tp && method === 'POST' && !tp[2]) return sd.createTemplate(db, Number(tp[1]), jbody())
      if (tp && method === 'POST' && tp[3] === '/test') return wtryAsync(() => sd.testTemplate(db, Number(tp[1]), Number(tp[2]), jbody()))
      if (tp && method === 'PUT') return sd.updateTemplate(db, Number(tp[1]), Number(tp[2]), jbody())
      if (tp && method === 'DELETE') return sd.deleteTemplate(db, Number(tp[1]), Number(tp[2]))
    }

    // ---- kb 管理写 ----
    if (method === 'POST' && path === '/api/v1/kb/search') {
      const b = jbody()
      return ok(kbjs.kbSearch(db, { query: b.query, base_ids: b.base_ids, top_k: b.top_k }))
    }
    if (method === 'POST' && path === '/api/v1/kb/bases') return skb.createBase(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/kb\/bases\/(\d+)$/)
      const mx = path.match(/^\/api\/v1\/kb\/bases\/(\d+)\/(restore|toggle|purge|docs|access|bindings)$/)
      if (mx && method === 'POST' && mx[2] === 'restore') return skb.restoreBase(db, Number(mx[1]))
      if (mx && method === 'POST' && mx[2] === 'toggle') return skb.toggleBase(db, Number(mx[1]), jbody())
      if (mx && method === 'POST' && mx[2] === 'purge') return skb.purgeBase(db, home, Number(mx[1]))
      if (mx && method === 'POST' && mx[2] === 'docs') {
        const baseId = Number(mx[1])
        const mp = parseMultipart(req)
        if (mp && mp.files.length) {
          const f = mp.files[0]
          return wtryAsync(() => skb.ingestDoc(db, home, baseId, f.filename, f.bytes))
        }
        const b = jbody()
        const bytes = b.content_base64 ? Buffer.from(String(b.content_base64), 'base64') : (b.content_text != null ? Buffer.from(String(b.content_text), 'utf8') : null)
        if (!b.file_name || bytes == null) return err(400, 40001, 'multipart file 字段缺失（或 JSON 兜底 file_name + content_base64/content_text）')
        return wtryAsync(() => skb.ingestDoc(db, home, baseId, b.file_name, bytes))
      }
      if (mx && method === 'POST' && mx[2] === 'access') return skb.setBaseAccess(db, Number(mx[1]), jbody())
      if (mx && method === 'PUT' && mx[2] === 'access') return skb.setBaseAccess(db, Number(mx[1]), jbody())
      if (mx && method === 'POST' && mx[2] === 'bindings') return skb.bindBase(db, Number(mx[1]), jbody())
      const mb = path.match(/^\/api\/v1\/kb\/bases\/(\d+)\/bindings\/([^/]+)$/)
      if (mb && method === 'DELETE') return skb.unbindBase(db, Number(mb[1]), decodeURIComponent(mb[2]))
      if (m && method === 'PUT') return skb.updateBase(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return skb.deleteBase(db, Number(m[1]))
    }
    {
      const m = path.match(/^\/api\/v1\/kb\/docs\/(\d+)$/)
      const mr = path.match(/^\/api\/v1\/kb\/docs\/(\d+)\/(reparse|access)$/)
      if (mr && method === 'POST' && mr[2] === 'reparse') return wtryAsync(() => skb.reparseDoc(db, Number(mr[1])))
      if (mr && method === 'PUT' && mr[2] === 'access') return skb.setDocAccess(db, Number(mr[1]), jbody())
      if (m && method === 'DELETE') return skb.deleteDoc(db, Number(m[1]))
    }
    if (method === 'POST' && path === '/api/v1/kb/grants') return skb.addGrant(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/kb\/grants\/(\d+)$/)
      if (m && method === 'DELETE') return skb.revokeGrant(db, Number(m[1]))
    }
    if (method === 'POST' && path === '/api/v1/kb/folders') return skb.createFolder(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/kb\/folders\/(\d+)$/)
      if (m && method === 'PUT') return skb.updateFolder(db, Number(m[1]), jbody())
      if (m && method === 'DELETE') return skb.deleteFolder(db, Number(m[1]))
    }

    // ---- 管理读层（阶段 7 续3）：52 个读端点全量 Node 化 ----
    const srq = () => { const o = {}; for (const k of q.keys()) o[k] = qp(k); return o }
    {
      if (method === 'GET' && path === '/api/v1/app-catalog') return sar.appCatalog(db)
      if (method === 'GET' && path === '/api/v1/apps') return sar.listApps(db, srq())
      if (method === 'GET' && path === '/api/v1/apps/categories') return sar.appCategories(db)
      if (method === 'GET' && path === '/api/v1/agents') return sar.listAgents(db, srq())
      if (method === 'GET' && path === '/api/v1/agents/options') return sar.agentOptions(db)
      {
        const m = path.match(/^\/api\/v1\/agents\/([^/]+)\/(versions|knowledge-bases)$/)
        if (m && method === 'GET' && m[2] === 'versions') return sar.agentVersions(db, m[1])
        if (m && method === 'GET' && m[2] === 'knowledge-bases') return sar.agentKnowledgeBases(db, decodeURIComponent(m[1]))
      }
      if (method === 'GET' && path === '/api/v1/datasources/options') return sar.datasourceOptions(db)
      if (method === 'GET' && path === '/api/v1/datasources/grant-users') return sar.grantUsers()
      const ds1 = path.match(/^\/api\/v1\/datasources\/(\d+)\/(grants|scan-views|tables|table-regs|scope-options|templates)$/)
      if (ds1 && method === 'GET') {
        const id = Number(ds1[1])
        if (ds1[2] === 'grants') return sar.listDsGrants(db, id)
        if (ds1[2] === 'scan-views') return wtryAsync(() => sar.scanViews(db, id))
        if (ds1[2] === 'tables') return wtryAsync(() => sar.listSourceTables(db, id, qp('keyword')))
        if (ds1[2] === 'table-regs') return sar.listTableRegs(db, id)
        if (ds1[2] === 'scope-options') return sar.scopeOptions()
        if (ds1[2] === 'templates') return sar.listDsTemplates(db, id)
      }
      const dvc = path.match(/^\/api\/v1\/datasources\/(\d+)\/views\/(\d+)\/columns$/)
      if (dvc && method === 'GET') return sar.listDsViewColumns(db, Number(dvc[1]), Number(dvc[2]))
      if (method === 'GET' && path === '/api/v1/discovery/config') return sar.discoveryConfig(db)
      if (method === 'GET' && path === '/api/v1/discovery/probe') return wtryAsync(() => sar.discoveryProbe(qp('url')))
      if (method === 'GET' && path === '/api/v1/audit/logs') return sar.auditLogs(db, srq())
      if (method === 'GET' && path === '/api/v1/audit/logs/export') return sar.auditLogsExport(db, srq())
      if (method === 'GET' && path === '/api/v1/audit/operators') return sar.auditOperators()
      if (method === 'GET' && path === '/api/v1/kb/agent-options') return sar.kbAgentOptions(db)
      if (method === 'GET' && path === '/api/v1/kb/folders') return sar.listKbFolders(db)
      if (method === 'GET' && path === '/api/v1/kb/folders/drives') return sar.listDrives()
      if (method === 'GET' && path === '/api/v1/kb/folders/browse') return sar.browseFolders(qp('path'))
      {
        const m = path.match(/^\/api\/v1\/kb\/folders\/(\d+)\/(files|search|reindex|recompile)$/)
        if (m && method === 'GET' && m[2] === 'files') return sar.folderFiles(db, Number(m[1]))
        if (m && method === 'POST' && m[2] === 'search') return await sar.folderSearch(db, Number(m[1]), jbody())
        if (m && method === 'POST' && m[2] === 'reindex') return await sar.folderReindex(db, Number(m[1]), jbody())
        if (m && method === 'POST' && m[2] === 'recompile') return wtry(() => sar.folderRecompile(db, Number(m[1])))
      }
      if (method === 'GET' && path === '/api/v1/kb/llm-status') return sar.llmConfigStatus(db)
      if (method === 'POST' && path === '/api/v1/kb/llm-key') return wtry(() => sar.setLlmConfig(db, dpapiMod, jbody()))
      if (method === 'GET' && path === '/api/v1/orgs/tree') return sar.orgsTree(db)
      if (method === 'GET' && path === '/api/v1/orgs/options') return sar.orgsOptions(db)
      const ou = path.match(/^\/api\/v1\/orgs\/(\d+)\/users$/)
      if (ou && method === 'GET') return sar.orgUsers(db, Number(ou[1]))
      if (method === 'GET' && path === '/api/v1/configs') return sar.listConfigs(db)
      if (method === 'GET' && path === '/api/v1/webapps') return sar.listWebapps(db, srq())
      if (method === 'GET' && path === '/api/v1/webapps/options') return sar.webappOptions(db)
      {
        const m = path.match(/^\/api\/v1\/webapps\/(\d+)$/)
        const mf = path.match(/^\/api\/v1\/webapps\/(\d+)\/files\/([^/]+)$/)
        if (mf && method === 'GET') return sar.getWebappFile(db, Number(mf[1]), decodeURIComponent(mf[2]))
        const ml = path.match(/^\/api\/v1\/webapps\/(\d+)\/latest$/)
        if (ml && method === 'GET') return sar.getWebappLatest(db, Number(ml[1]))
        if (m && method === 'GET') return sar.getWebapp(db, Number(m[1]))
      }
      {
        const m = path.match(/^\/api\/v1\/api-connections\/(\d+)\/test$/)
        if (m && method === 'POST') return wtryAsync(() => sar.testApiConnection(db, Number(m[1])))
        const mr = path.match(/^\/api\/v1\/api-connections\/jobs\/(\d+)\/runs$/)
        if (mr && method === 'GET') return sar.jobRuns(db, Number(mr[1]), srq())
      }
      if (method === 'GET' && path === '/api/v1/sys/categories/import-template') return wtryAsync(() => sar.categoryImportTemplate())
      if (method === 'GET' && path === '/api/v1/i18n/bundle') return sar.i18nBundle(db, qp('locale'))
      if (method === 'GET' && path === '/api/v1/i18n/namespaces') return sar.i18nNamespaces(db)
      if (method === 'GET' && path === '/api/v1/i18n/entries') return sar.i18nEntries(db, srq())
      if (method === 'GET' && path === '/api/v1/memory') return sar.listMemory(db, srq())
      if (method === 'GET' && path === '/api/v1/stats/dashboard') return sar.statsDashboard(db, srq())
      // datasources 读补充（表行直出）
      {
        const mg = path.match(/^\/api\/v1\/datasources\/(\d+)\/grants$/)
        void mg
        const kc = path.match(/^\/api\/v1\/kb\/docs\/(\d+)\/chunks$/)
        if (kc && method === 'GET') return sar.listKbChunks(db, Number(kc[1]), srq())
        const ka = path.match(/^\/api\/v1\/kb\/bases\/(\d+)\/access$/)
        if (ka && method === 'GET') return sar.getKbBaseAccess(db, Number(ka[1]))
        const kda = path.match(/^\/api\/v1\/kb\/docs\/(\d+)\/access$/)
        if (kda && method === 'GET') return sar.getKbDocAccess(db, Number(kda[1]))
        const kb2 = path.match(/^\/api\/v1\/kb\/bases\/(\d+)\/bindings$/)
        if (kb2 && method === 'GET') return sar.listKbBindings(db, Number(kb2[1]))
        const kd = path.match(/^\/api\/v1\/kb\/bases\/(\d+)\/docs$/)
        if (kd && method === 'GET') return sar.listKbDocs(db, Number(kd[1]), srq())
        if (method === 'GET' && path === '/api/v1/kb/bases') return sar.listKbBases(db, srq())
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
        const c = storeData.getApiConnection(db, m[1], home)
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
      // webapp_id 缺省 = 全局列表（定时任务屏）；带 webapp_id = 单产物过滤（详情抽屉）
      const base = 'SELECT t.*, d.name AS datasource_name FROM webapp_refresh_task t LEFT JOIN datasource d ON d.id = t.datasource_id AND d.tenant_id = 1 WHERE t.tenant_id = 1'
      const rows = wid
        ? db.prepare(base + ' AND t.webapp_id = ? ORDER BY t.id').all(Number(wid))
        : db.prepare(base + ' ORDER BY t.webapp_id, t.id').all()
      const item = (r) => {
        const e = db.prepare('SELECT id, kind, display_name, agent_code FROM app_entry WHERE tenant_id = 1 AND webapp_id = ? ORDER BY id DESC LIMIT 1').get(Number(r.webapp_id))
        let title = null
        if (e) {
          title = e.display_name || (e.agent_code ? ((db.prepare('SELECT name FROM agent WHERE tenant_id = 1 AND code = ?').get(e.agent_code) || {}).name ?? null) : null)
        }
        if (!title) title = 'webapp_' + r.webapp_id
        return {
          id: Number(r.id), webapp_id: Number(r.webapp_id), datasource_id: Number(r.datasource_id),
          datasource_name: r.datasource_name || null, title, kind: e ? e.kind : null,
          sql: r.sql, interval_minutes: Number(r.interval_minutes), enabled: !!r.enabled,
          row_limit: Number(r.row_limit), last_run_at: isoZ(r.last_run_at),
          last_status: r.last_status ?? null, last_error: r.last_error ?? null,
        }
      }
      return ok({ items: rows.map(item) })
    }
    // ---- SPA 静态兜底（单文件 SPA；真实文件直发，其余回 index.html） ----
    // ---- DSH 自动化任务只读联动（P2）：宿主 schedule 服务经 ext 探针透出 ----
    if (method === 'GET' && path === '/api/v1/dsh-schedules') {
      return wtryAsync(async () => {
        if (!ext || typeof ext.dshSchedules !== 'function') {
          return { available: false, reason: 'schedule probe not exposed in this runtime form' }
        }
        return await ext.dshSchedules()
      })
    }
    // ---- DSH 自动化任务创建（P2 扩展）：经 ext 调宿主 schedule.create ----
    if (method === 'POST' && path === '/api/v1/dsh-schedules') {
      if (!ext || typeof ext.dshScheduleCreate !== 'function') {
        return err(400, 40001, 'schedule creation not exposed in this runtime form')
      }
      return wtryAsync(() => ext.dshScheduleCreate(jbody()))
    }
    // ---- 发布产物 ↔ DSH 自动化任务 绑定（0.1.40） ----
    if (method === 'GET' && path === '/api/v1/dsh-binds') return sa.listDshBinds(db, qp('webapp_id') ? Number(qp('webapp_id')) : null)
    if (method === 'POST' && path === '/api/v1/dsh-binds') return sa.createDshBind(db, jbody())
    {
      const m = path.match(/^\/api\/v1\/dsh-binds\/(\d+)$/)
      if (m && method === 'DELETE') return sa.deleteDshBind(db, Number(m[1]))
    }
    // ---- DSH 自动化任务删除（对称能力）：经 ext 调宿主 schedule.delete ----
    {
      const m = path.match(/^\/api\/v1\/dsh-schedules\/([^/]+)$/)
      if (m && method === 'DELETE') {
        if (!ext || typeof ext.dshScheduleDelete !== 'function') {
          return err(400, 40001, 'schedule deletion not exposed in this runtime form')
        }
        return wtryAsync(() => ext.dshScheduleDelete({ sessionId: qp('sessionId') || '', id: m[1] }))
      }
    }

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
