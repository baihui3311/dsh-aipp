import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { isoZ, openDb } from './sqlite.js'
import { createRoutes, wrapHandler } from './routes.js'
import * as sa from './store_admin.js'
import { applySchemaMigrations, resolvePublisherHome } from './migrations.js'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const ROUTE_PREFIX = '/m10'   // 宿主 webServer 同源路由前缀（阶段 1 同源面）

export const name = 'dsh-plugin-aipp'

export const version = '0.1.51'
export const kind = 'publisher-companion'
// 注入 agentPresets 服务：预设注册由声明式 bundle patch（presets/aipp-dsh-inventoryagent.patch.yml，
// 0.1.11 及以前）迁移到这里的编程注册 —— 该声明式行的 name 字段是 @deepseek-ai/dsh-agent-preset，
// 与官方 dsh-web-app 层的 4 个预设条目跨层重名，触发 dshmarket 诊断页「同名插件」提示；
// 0.1.12 起声明式行删除（package.json bundle.patch 与 presets/ 一并摘除），注册参数逐项不变：
//   id: aipp-dsh-inventoryagent / order: 100 / plugins: []
// 宿主过旧（无 agentPresets 服务）时本条目保持 pending，不拖垮宿主（与 m10-glue inject ['commands'] 同模式）。
export const inject = ['agentPresets', 'webServer']

// 本条目存在的意义：让 loader 拥有 dsh-plugin-aipp 入口，从而——
//   1. client 半区（client.js：DSH 左侧菜单「M10 工作发布台」）进入 boot graph；
//   2. 「库存盘点智能体」预设（aipp-dsh-inventoryagent）在服务端编程注册；
// MCP stdio 挂载不在这里做：本宿主不存在 mcpManager 服务（0.1.1/0.1.2 的
// ctx.mcpManager.register 方案会让入口永久 pending、菜单与工具一起消失），
// 官方形态是 cordis.patch.yml 插入 @deepseek-ai/dsh-mcp-client（见同目录 patch，
// 由 !!js 表达式按 profile 安装目录定位 launcher.mjs，仓库内零机器绝对路径）。

const PRESET = {
  id: 'aipp-dsh-inventoryagent',
  order: 100,
  plugins: [],
  // plugins 留空数组为 schema 必填键（可空不可删）；全局唯一 m10 MCP 实例由
  // cordis.patch.yml 注册，preset 下的 agent 直接使用全局 m10 工具。
}

export function apply(ctx) {
  _hostCtx = ctx   // 宿主上下文引用：webServer 路由经 ext.dshSchedules 软探测宿主 schedule 服务（P2 联动）
  // agent-preset-registry 对重复预设 id 抛 Duplicate agent preset —— 声明式行已随 0.1.12
  // 一次性移除，编程注册是唯一注册路径。
  // 生命周期形态（0.1.14 修正）：effect 用回调函数、返回异步 disposer——cordis 4.1.0 的
  // 同步生成器 effect 只接受 yield 函数（m10-glue 的 commands.register 即同步返回），
  // yield Promise 会抛 TypeError: Invalid effect，导致条目激活失败被管理器撤销（0.1.13 事故）。
  // 0.1.23 真机修复：apply 时刻 agentPresets 可能尚未就绪（异步服务组装晚于插件 apply），
  // 裸调 ctx.agentPresets.register 抛 TypeError → 条目被撤销 → 后续 effect/inject 全部
  // 失效且零日志（2026-12-11 真机三次重启复现）。改为防御式轮询注册，服务就绪即注册。
  console.info('[dsh-plugin-aipp] apply entered (inject: agentPresets+webServer)')
  ctx.effect(() => {
    let unregister = null
    const tryReg = () => {
      if (unregister) return
      try {
        const svc = ctx.agentPresets
        if (!svc || typeof svc.register !== 'function') {
          console.info('[dsh-plugin-aipp] preset service not ready, retrying')
          return
        }
        const r = svc.register(PRESET)
        Promise.resolve(r).then((dispose) => {
          unregister = dispose
          console.info('[dsh-plugin-aipp] agent preset registered: ' + PRESET.id)
        }).catch((e) => console.error('[dsh-plugin-aipp] preset register rejected:', e && e.message))
      } catch (e) {
        console.error('[dsh-plugin-aipp] preset register threw:', e && e.message)
      }
    }
    tryReg()
    const t = setInterval(tryReg, 3000)
    setTimeout(() => clearInterval(t), 300000)
    return async () => {
      clearInterval(t)
      await Promise.resolve(unregister)
    }
  }, 'dsh-plugin-aipp: preset lifecycle')

  // 后端自治守护（0.1.22，对齐 dsh-erp/dsh-mold 的「首次安装即用」）：
  // 它们的引擎随包分发、apply 即初始化；本插件的 Publisher 后端是 Python 独立进程，
  // Node bootstrap（0.1.23 摘除 Python）：引擎随宿主进程、apply 即初始化——
  // 库缺失时执行包内 schema 建库（erp/mold 同款「首次安装即用」，零外部依赖）。
  // 延后 5 秒避开宿主启动高峰；幂等：库已存在即跳过 DDL。
  ctx.effect(() => {
    const t = setTimeout(() => {
      try {
        openDbIfExists()
        console.info('[dsh-plugin-aipp] bootstrap done (home: ' + resolveHome() + ')')
      } catch (e) {
        console.error('[dsh-plugin-aipp] bootstrap failed:', e && e.message)
      }
    }, 5000)
    return () => clearTimeout(t)
  }, 'dsh-plugin-aipp: node bootstrap')

  // 刷新任务自动调度（OP-1，2026-12-12 报告）：每 60s 扫描 enabled 且到点的
  // webapp-refresh-task 执行（查询数据源→写 {meta,data} 快照）。防重入集合
  // 保证同任务不并发；DSH 关闭即停（调度状态在表内，重启无损续跑）。
  const refreshing = new Set()
  let autoBindBusy = false
  ctx.effect(() => {
    const timer = setInterval(() => {
      try {
        const db = openDbIfExists(); if (!db) return
        const due = db.prepare('SELECT id, last_run_at, interval_minutes FROM webapp_refresh_task WHERE tenant_id = 1 AND enabled = 1').all()
          .filter(t => {
            if (refreshing.has(t.id)) return false
            if (!t.last_run_at) return true
            return Date.now() >= new Date(String(t.last_run_at).replace(' ', 'T') + 'Z').getTime() + Number(t.interval_minutes || 60) * 60000
          })
        for (const t of due) {
          refreshing.add(t.id)
          import('./store_dsadv.js').then(m => m.runRefreshTask(db, resolveHome(), t.id))
            .catch(e => console.error('[dsh-plugin-aipp] refresh task ' + t.id + ' failed:', e && e.message))
            .finally(() => refreshing.delete(t.id))
        }
      } catch (e) { console.error('[dsh-plugin-aipp] refresh scheduler:', e && e.message) }
      // 发布产物自动关联 DSH 自动化任务（0.1.40，覆盖智能体/应用/小程序/数据大屏全部类型）：
      // 已发布且未绑定的条目 → 宿主 schedule.create（每天 08:00 投递查看提示词进最近会话）；
      // 条目已删除 → 同步删除宿主自动化与绑定。无会话/无服务时静默跳过，下轮重试。
      if (!autoBindBusy) {
        autoBindBusy = true
        Promise.resolve().then(async () => {
          try {
            const svc = _hostCtx && typeof _hostCtx.get === 'function' ? _hostCtx.get('schedule') : null
            const sessSvc = _hostCtx && typeof _hostCtx.get === 'function' ? _hostCtx.get('sessions') : null
            const adb = openDbIfExists()
            if (!svc || typeof svc.create !== 'function' || typeof svc.delete !== 'function' || !sessSvc || typeof sessSvc.list !== 'function' || !adb) return
            const tz2 = (Intl.DateTimeFormat().resolvedOptions().timeZone) || 'UTC'
            const sArr = (typeof sessSvc.list === 'function' ? sessSvc.list() : null) || []
            const lastSess = sArr.length ? sArr[sArr.length - 1] : null
            const sid = lastSess ? String(lastSess.id ?? lastSess.sessionId ?? '') : ''
            if (!sid) { console.error('[m10-auto] no host session for automation binding'); return }
            const binds = sa.listDshBinds(adb, null)
            const pending = adb.prepare("SELECT e.id, e.webapp_id, COALESCE(e.display_name, (SELECT a.name FROM agent a WHERE a.tenant_id = 1 AND a.code = e.agent_code), 'webapp_' || e.id) AS title FROM app_entry e WHERE e.tenant_id = 1 AND e.publish_status = 'published' AND NOT EXISTS (SELECT 1 FROM webapp_dsh_bind b WHERE b.entry_id = e.id)").all()
            for (const p of pending) {
              try {
                const rec = await Promise.race([
                  Promise.resolve(svc.create(sid, { title: String((p.title + ' · 每日查看').slice(0, 120)), prompt: '查看发布产物「' + p.title + '」的最新内容与数据，简要汇总关键信息与变化。', daily: { time: '08:00:00.000', time_zone: tz2 } })),
                  new Promise((_, rej) => setTimeout(() => rej(new Error('create timeout')), 6000)),
                ])
                adb.prepare('INSERT INTO webapp_dsh_bind (tenant_id, entry_id, webapp_id, dsh_id, session_id) VALUES (1, ?, ?, ?, ?)').run(p.id, p.webapp_id != null ? Number(p.webapp_id) : null, String(rec.id), sid)
                console.error('[m10-auto] automation created for entry ' + p.id + ' (' + String(p.title).slice(0, 30) + ')')
              } catch (e2) { console.error('[m10-auto] create failed for entry ' + p.id + ': ' + String(e2 && e2.message || e2).slice(0, 100)) }
            }
            const orphans = adb.prepare('SELECT b.id, b.entry_id, b.dsh_id, b.session_id FROM webapp_dsh_bind b WHERE b.tenant_id = 1 AND NOT EXISTS (SELECT 1 FROM app_entry e WHERE e.id = b.entry_id)').all()
            for (const b of orphans) {
              try {
                await Promise.race([Promise.resolve(svc.delete({ sessionId: b.session_id, id: b.dsh_id })), new Promise((_, rej) => setTimeout(() => rej(new Error('timeout')), 6000))])
                adb.prepare('DELETE FROM webapp_dsh_bind WHERE id = ?').run(b.id)
                console.error('[m10-auto] orphan automation cleaned for entry ' + b.entry_id)
              } catch (e3) { console.error('[m10-auto] orphan delete skipped (host delete failed): entry ' + b.entry_id + ' — will retry next cycle') }
            }
          } catch (e) { console.error('[m10-auto] watcher: ' + String(e && e.message || e).slice(0, 120)) }
          finally { autoBindBusy = false }
        })
      }
    }, 60000)
    return () => clearInterval(timer)
  }, 'dsh-plugin-aipp: refresh-task scheduler')


  // 同源路由（阶段 1 架构改造）：宿主 webServer 挂 /m10/* 发布域只读面 + 产物页 + SPA。
  // webServer 可能晚于本插件就绪（erp 同款）：ctx.inject 在可用时回调；缺失时仅降级
  // （无同源面，面板 8010 链路不受影响）。
  // 同源注册（幂等）：inject 即时回调 + 启动轮询兜底（webServer 服务组装时序
  // 存在间歇竞态——实测三次启动一次未触发 inject 回调，轮询直到注册成功）
  let sameOriginRegistered = false
  const registerSameOrigin = (scope) => {
    if (sameOriginRegistered) return
    try {
      // 兼容两种传入形态：inject/ctx.get 的回调给的是 webServer 服务实例本身
      // （有 register 方法），而非 { webServer } scope 包装——二者都接受
      const svc = scope && scope.webServer ? scope.webServer : scope
      if (!svc || typeof svc.register !== 'function') return
      const db = openDbIfExists()
      const distDir = join(pkgRoot, 'web', 'dist')
      const handler = wrapHandler(createRoutes({
        db, distDir, prefix: ROUTE_PREFIX, home: resolveHome(),
        pluginVersion: version,
        // P2 联动（0.1.40）：宿主 schedule 服务的只读探针——软探测（不在 inject 里声明，
        // 避免宿主缺该服务时本条目 pending）；catalog() 超时/异常一律降级为不可用。
        ext: {
          dshSchedules: async () => {
            try {
              const svc = _hostCtx && typeof _hostCtx.get === 'function' ? _hostCtx.get('schedule') : null
              if (!svc || typeof svc.catalog !== 'function') return { available: false, reason: 'host has no schedule service' }
              const entries = await Promise.race([
                Promise.resolve(svc.catalog()),
                new Promise((_, rej) => setTimeout(() => rej(new Error('catalog timeout')), 4000)),
              ])
              return {
                available: true,
                items: (entries || []).map((e) => {
                  // 宿主 schedule 任务记录的会话绑定在 target.sessionId（0.1.44 曾误读顶层 sessionId，恒空）
                  const tgt = e.target && typeof e.target === 'object' ? e.target : {}
                  const sessId = String(e.sessionId ?? (tgt.kind === 'session' ? tgt.sessionId : '') ?? '')
                  return {
                    id: String(e.id ?? ''),
                    title: String(e.title ?? ''),
                    kind: String(e.kind ?? tgt.kind ?? ''),
                    sessionId: sessId,
                    status: String(e.status ?? 'active'),
                    scheduledAt: e.scheduledAt ? isoZ(e.scheduledAt) : null,
                    scheduledAtLocal: e.scheduledAtLocal ? String(e.scheduledAtLocal) : null,
                    everySeconds: e.everySeconds ?? null,
                    afterSeconds: e.afterSeconds ?? null,
                    time: e.time ?? null,
                    timeZone: e.timeZone ?? null,
                    weekdays: e.weekdays ?? null,
                    expression: e.expression ?? null,
                    rule: e.rule ? String(e.rule).slice(0, 200) : null,
                    lastDeliveryAt: e.lastDelivery && e.lastDelivery.deliveredAt ? isoZ(e.lastDelivery.deliveredAt) : null,
                  }
                }),
              }
            } catch (e) {
              return { available: false, reason: String((e && e.message) || e).slice(0, 140) }
            }
          },
          dshScheduleDelete: async (body) => {
            const svc = _hostCtx && typeof _hostCtx.get === 'function' ? _hostCtx.get('schedule') : null
            if (!svc || typeof svc.delete !== 'function') throw Object.assign(new Error('host has no schedule service'), { http: 400, code: 40001 })
            if (!body || !body.sessionId || !body.id) throw Object.assign(new Error('sessionId / id required'), { http: 400, code: 40001 })
            const r = await Promise.race([
              Promise.resolve(svc.delete({ sessionId: body.sessionId, id: body.id })),
              new Promise((_, rej) => setTimeout(() => rej(new Error('delete timeout')), 6000)),
            ])
            return { available: true, result: r ?? null }
          },
          dshScheduleCreate: async (body) => {
            const svc = _hostCtx && typeof _hostCtx.get === 'function' ? _hostCtx.get('schedule') : null
            if (!svc || typeof svc.create !== 'function') throw Object.assign(new Error('host has no schedule service'), { http: 400, code: 40001 })
            if (!body || !body.sessionId || !body.request) throw Object.assign(new Error('sessionId / request required'), { http: 400, code: 40001 })
            const rec = await Promise.race([
              Promise.resolve(svc.create(body.sessionId, body.request)),
              new Promise((_, rej) => setTimeout(() => rej(new Error('create timeout')), 6000)),
            ])
            return { available: true, item: {
              id: String(rec.id ?? ''), title: String(rec.title ?? ''), kind: String(rec.kind ?? ''),
              sessionId: String(rec.sessionId ?? body.sessionId), status: String(rec.status ?? 'active'),
              scheduledAt: rec.scheduledAt ? isoZ(rec.scheduledAt) : null,
            } }
          },
        },
      }))
      svc.register({ kind: 'prefix', path: ROUTE_PREFIX, handler })
      sameOriginRegistered = true
      console.info('[dsh-plugin-aipp] webServer route registered: ' + ROUTE_PREFIX + '/* (db: ' + (db ? 'attached' : 'missing') + ')')
    } catch (e) {
      console.error('[dsh-plugin-aipp] webServer registration failed:', e && e.message)
    }
  }
  ctx.inject(['webServer'], (scope) => registerSameOrigin(scope))
  ctx.effect(() => {
    // 轮询窗口 5 分钟：pnpm install 强制重发现（restart_web.ps1）后的 webServer
    // 组装可达数分钟，60 秒窗口实测不够（2026-12-11 真机复发）；注册成功即清，幂等无害。
    // 每 tick 向 stderr 打一行诊断（url.log/err.log 可见）——竞态定位用。
    const t0 = Date.now()
    const t = setInterval(() => {
      if (sameOriginRegistered) { clearInterval(t); return }
      const ws = (ctx.get && ctx.get('webServer')) || null
      console.error('[dsh-plugin-aipp] retry tick ' + Math.round((Date.now() - t0) / 1000) + 's: webServer=' + (ws ? 'available' : 'missing') + ', inject=' + (typeof ctx.inject))
      registerSameOrigin(ws)
      if (sameOriginRegistered) clearInterval(t)
    }, 3000)
    setTimeout(() => { clearInterval(t); if (!sameOriginRegistered) console.error('[dsh-plugin-aipp] retry window (5min) expired without registration') }, 300000)
    return () => clearInterval(t)
  }, 'dsh-plugin-aipp: same-origin registration retry')
}

let _db = null
let _home = null
let _hostCtx = null   // 宿主 cordis 上下文（apply 时赋值；P2 联动用于软探测宿主 schedule 服务）
// 同源引擎的库定位（0.1.37 起与 mcp.mjs 共用 migrations.js 的 resolvePublisherHome，
// 杜绝两套逻辑分叉——现场曾因 mcp.mjs 旧候选链不认稳定目录而全量误报「未部署」）：
// env → marker → 稳定目录指针 → 稳定目录 → 历史部署候选 → .pnpm 兄弟抢救 → 新装落稳定目录
function resolveHome() {
  if (_home) return _home
  _home = resolvePublisherHome({ pkgRoot, envHome: process.env.M10_PUBLISHER_HOME })
  return _home
}
function q0ident(ident) { return '"' + String(ident).replace(/"/g, '""') + '"' }
// Node bootstrap（erp/mold 同款「引擎随包、apply 即初始化」）：库缺失时执行包内
// schema/*.sql 建库（DDL 与 Python 迁移同源转换），warehouse 目录随之确保。
// P0-4/P1-6（2026-12-12 报告）：schema 静态 DDL 兜不住 ALTER TABLE ADD COLUMN 与
// CHECK 约束放宽——发布域依赖的列/表在此程序化幂等补齐；schema 失败只吞幂等错，
// 其余记入 schema_failed 并在 /health 透出，不再静默。
let _schemaFailed = []
export function bootstrapDb() {
  const home = resolveHome()
  const dataDir = join(home, 'data')
  mkdirSync(dataDir, { recursive: true })
  const dbPath = join(dataDir, 'm10agent.db')
  const schemaDir = process.env.M10_SCHEMA_DIR || join(pkgRoot, 'server', 'schema')
  const db = openDb(dbPath)
  _schemaFailed = []
  // 增量迁移：schema_migrations 内容哈希——未变更文件跳过，新补丁/内容变更才执行
  // （文件本身幂等）。老库首轮基线化登记，此后升级只跑新补丁，数据不动。
  const mig = applySchemaMigrations(db, schemaDir)
  _schemaFailed = mig.failed
  globalThis.__M10_SCHEMA_FAILED = mig.failed
  globalThis.__M10_SCHEMA_INFO = { total: mig.total, applied: mig.applied, skipped: mig.skipped, baselined: mig.baselined, home, db_path: dbPath }
  console.info('[dsh-plugin-aipp] bootstrap: db ready at ' + dbPath
    + ' (schema ' + mig.applied + '/' + mig.total + ' applied, ' + mig.skipped + ' unchanged'
    + (mig.baselined ? ', legacy db baselined' : '')
    + (_schemaFailed.length ? ', failed: ' + _schemaFailed.length : '') + ')')
  // ---- 发布域对齐（P0-4）：代码写入依赖的列，按 PRAGMA 缺啥补啥 ----
  const colsOf = (t) => new Set(db.prepare('PRAGMA table_info(' + q0ident(t) + ')').all().map((c) => c.name))
  const hasTable = (t) => !!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?").get(t)
  if (hasTable('app_entry')) {
    const c = colsOf('app_entry')
    const need = { kind: "NVARCHAR(10)", webapp_id: 'BIGINT', source: "NVARCHAR(20) DEFAULT 'dsh-session'", description: 'NVARCHAR(500)' }
    for (const [col, ddl] of Object.entries(need)) {
      if (!c.has(col)) { db.exec('ALTER TABLE app_entry ADD COLUMN ' + q0ident(col) + ' ' + ddl); console.info('[dsh-plugin-aipp] bootstrap: app_entry ADD ' + col) }
    }
  }
  if (hasTable('webapp_file') && !colsOf('webapp_file').has('provenance')) {
    db.exec("ALTER TABLE webapp_file ADD COLUMN provenance NVARCHAR(20) NOT NULL DEFAULT 'sample'")
    console.info('[dsh-plugin-aipp] bootstrap: webapp_file ADD provenance')
  }
  // ---- datasource 规范化重建（0.1.50，API 连接同步修复报告 20261227）：两类
  //      畸形都重建为规范表：① 旧 CHECK（CK_ds_auth 仅 sql/windows、CK_ds_ro
  //      强制 readonly=1）→ api 类型连接任何配置都无法入库；② 裸表无主键
  //      （id INT 无 PK → 新建行 id=NULL，后续按 id 的操作永远查不到）。
  //      重建=规范列集去 CHECK 留 PK 自增，重建前 VACUUM INTO 备份，FK 已关。
  if (hasTable('datasource')) {
    const dsCkSql = (db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='datasource'").get() || {}).sql || ''
    const dsInfo = db.prepare('PRAGMA table_info(datasource)').all()
    const dsPkOk = dsInfo.some((c) => c.name === 'id' && c.pk === 1)
    const legacyCk = dsCkSql.includes('CK_ds_auth') && !dsCkSql.includes('bearer')
    if (legacyCk || !dsPkOk) {
      const NEW_DS_COLS = new Map([
        ['id', 'INTEGER PRIMARY KEY AUTOINCREMENT'],
        ['tenant_id', 'INT DEFAULT 1'], ['code', 'NVARCHAR(60)'], ['name', 'NVARCHAR(100)'],
        ['type', 'NVARCHAR(20)'], ['host', 'NVARCHAR(260)'], ['port', 'INT'],
        ['database_name', 'NVARCHAR(100)'], ['auth_type', "NVARCHAR(20) DEFAULT 'sql'"],
        ['username', 'NVARCHAR(100)'], ['password', 'NVARCHAR(200)'], ['conn_json_encrypted', 'TEXT'],
        ['remark', 'NVARCHAR(200)'], ['readonly', 'INTEGER DEFAULT 1'],
        ['status', "NVARCHAR(20) DEFAULT 'untested'"], ['last_test_at', 'DATETIME2(3)'],
        ['last_test_reason', 'NVARCHAR(200)'],
        ['created_at', 'DATETIME2(3) DEFAULT CURRENT_TIMESTAMP'],
        ['updated_at', 'DATETIME2(3) DEFAULT CURRENT_TIMESTAMP'],
      ])
      const backupPath = join(home, 'data', 'datasource-backup-before-dsck-' + new Date().toISOString().slice(0, 19).replace(/[:T-]/g, '') + '.db')
      try { db.exec("VACUUM INTO '" + backupPath.replace(/'/g, "''") + "'"); console.info('[dsh-plugin-aipp] bootstrap: datasource backup → ' + backupPath) } catch (be) { console.info('[dsh-plugin-aipp] bootstrap: backup skip: ' + String((be && be.message) || be).slice(0, 80)) }
      const defs = [...NEW_DS_COLS].map(([n, ddl]) => q0ident(n) + ' ' + ddl)
      db.exec('CREATE TABLE datasource_v50 (' + defs.join(', ') + ');')
      const common = dsInfo.filter((c) => NEW_DS_COLS.has(c.name)).map((c) => q0ident(c.name))
      if (common.length) db.exec('INSERT OR IGNORE INTO datasource_v50 (' + common.join(', ') + ') SELECT ' + common.join(', ') + ' FROM datasource;')
      db.exec('DROP TABLE datasource;')
      db.exec('ALTER TABLE datasource_v50 RENAME TO datasource;')
      for (const ix of db.prepare("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='datasource' AND sql IS NOT NULL").all()) {
        try { db.exec(ix.sql) } catch { /* 索引重建尽力 */ }
      }
      console.info('[dsh-plugin-aipp] bootstrap: datasource rebuilt (legacyCk=' + legacyCk + ', pkFixed=' + !dsPkOk + ', cols=' + NEW_DS_COLS.size + ', copied=' + common.length + ')')
    }
  }
  // ---- kb_doc 重建（0.1.49，发布评审 20261227 P2 连带）：007 建表的
  //      CK_kb_doc_ext 仅允许 pdf/docx/xlsx，kbIngest/ingestDoc 写 md/txt 会被
  //      CHECK 拒绝；SQLite 无法 ALTER CHECK，程序化重建（检测旧 SQL 幂等）。
  //      FK 已在 openDb 关闭，drop 父表安全；拷贝按两表共有列进行（老库可能有
  //      is_active/deleted_at，也可能刚由 064 补上——任一形态都兼容）。
  if (hasTable('kb_doc')) {
    const kbDocSql = (db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='kb_doc'").get() || {}).sql || ''
    if (kbDocSql.includes('CK_kb_doc_ext') && !/md/.test(kbDocSql)) {
      // 兜底补列（正常先经 064；防基线化/异常形态下拷贝撞 no such column）
      const c0 = colsOf('kb_doc')
      if (!c0.has('is_active')) db.exec('ALTER TABLE kb_doc ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1')
      if (!c0.has('deleted_at')) db.exec('ALTER TABLE kb_doc ADD COLUMN deleted_at DATETIME2(3) NULL')
      db.exec(`
        CREATE TABLE kb_doc_v49 (
          id               INTEGER PRIMARY KEY AUTOINCREMENT,
          tenant_id        INT NOT NULL DEFAULT 1,
          base_id          INT NOT NULL,
          file_name        NVARCHAR(260) NOT NULL,
          file_ext         NVARCHAR(10)  NOT NULL,
          file_size_bytes  BIGINT NOT NULL,
          storage_path     NVARCHAR(500) NOT NULL,
          sha256           NVARCHAR(64)  NULL,
          parse_status     NVARCHAR(20)  NOT NULL DEFAULT 'pending',
          error_summary    NVARCHAR(500) NULL,
          chunk_count      INT NOT NULL DEFAULT 0,
          uploaded_by      INT NULL,
          is_active        INTEGER NOT NULL DEFAULT 1,
          deleted_at       DATETIME2(3) NULL,
          created_at       DATETIME2(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
          updated_at       DATETIME2(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
          CONSTRAINT CK_kb_doc_ext_v49 CHECK (file_ext IN ('pdf', 'docx', 'xlsx', 'md', 'txt')),
          CONSTRAINT CK_kb_doc_ps_v49 CHECK (parse_status IN ('pending', 'parsing', 'done', 'failed', 'blocked_model'))
        );
        INSERT INTO kb_doc_v49 (id, tenant_id, base_id, file_name, file_ext, file_size_bytes, storage_path,
          sha256, parse_status, error_summary, chunk_count, uploaded_by, is_active, deleted_at, created_at, updated_at)
          SELECT id, tenant_id, base_id, file_name, file_ext, file_size_bytes, storage_path,
          sha256, parse_status, error_summary, chunk_count, uploaded_by,
          COALESCE(is_active, 1), deleted_at, created_at, updated_at FROM kb_doc;
        DROP TABLE kb_doc;
        ALTER TABLE kb_doc_v49 RENAME TO kb_doc;
        CREATE INDEX IF NOT EXISTS IX_kb_doc_base_status ON kb_doc (base_id, parse_status);
      `)
      console.info('[dsh-plugin-aipp] bootstrap: kb_doc rebuilt (ext CHECK relaxed to pdf/docx/xlsx/md/txt, is_active/deleted_at included)')
    }
  }
  return db
}
function openDbIfExists() {
  // 库缺失时 bootstrap 建库（零 Python 部署形态）；异常返回 null（路由降级 SPA+health）
  if (_db) return _db
  try {
    _db = bootstrapDb()
  } catch (e) {
    console.error('[dsh-plugin-aipp] bootstrap failed:', e && e.message)
    return null
  }
  return _db
}

export function describe() {
  return { name, version, kind, launcher: './launcher.mjs', tools: 17 }
}
