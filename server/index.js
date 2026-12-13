import { existsSync, mkdirSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import { createRoutes, wrapHandler } from './routes.js'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const ROUTE_PREFIX = '/m10'   // 宿主 webServer 同源路由前缀（阶段 1 同源面）

export const name = 'dsh-plugin-aipp'

export const version = '0.1.32'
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
  ctx.effect(() => {
    const timer = setInterval(() => {
      try {
        const db = openDbIfExists(); if (!db) return
        const due = db.prepare('SELECT id FROM webapp_refresh_task WHERE tenant_id = 1 AND enabled = 1').all()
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
      const handler = wrapHandler(createRoutes({ db, distDir, prefix: ROUTE_PREFIX, home: resolveHome() }))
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
// 同源引擎的库解析（0.1.23 摘除 Python 后的唯一定位链）：
// 已有库的候选优先（env / marker / 历史部署目录），新库落包内 data/（随插件目录持久化）
function backendHomeCandidates() {
  const list = []
  if (process.env.M10_PUBLISHER_HOME) list.push(process.env.M10_PUBLISHER_HOME)
  const marker = join(pkgRoot, 'm10-publisher.home')
  if (existsSync(marker)) {
    try { list.push(readFileSync(marker, 'utf8').trim()) } catch { /* marker unreadable */ }
  }
  list.push(join(pkgRoot, 'M10-Publisher'), 'D:\\M10-Publisher',
    join(process.env.USERPROFILE || '', 'M10-Publisher'), 'C:\\M10-Publisher', 'E:\\M10-Publisher')
  list.push(pkgRoot)
  return list.filter(Boolean)
}
function resolveHome() {
  if (_home) return _home
  // 回退 pkgRoot（P1-10）：bootstrap 再拼一层 data/ → 最终 pkgRoot/data/，杜绝 data/data/ 双层嵌套
  const home = backendHomeCandidates().find((c) => existsSync(join(c, 'data', 'm10agent.db')))
    || pkgRoot
  _home = home
  return home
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
  const schemaDir = join(pkgRoot, 'server', 'schema')
  const db = openDb(dbPath)
  _schemaFailed = []
  if (existsSync(schemaDir)) {
    const files = readdirSync(schemaDir).filter((f) => f.endsWith('.sql')).sort()
    let applied = 0
    for (const f of files) {
      try {
        db.exec(readFileSync(join(schemaDir, f), 'utf8'))
        applied++
      } catch (e) {
        const msg = String((e && e.message) || e)
        if (/duplicate column|already exists/i.test(msg)) continue   // 幂等口径（P1-6）
        _schemaFailed.push(f + ': ' + msg.slice(0, 140))
        console.error('[dsh-plugin-aipp] schema ' + f + ' failed: ' + msg)
      }
    }
    console.info('[dsh-plugin-aipp] bootstrap: db ready at ' + dbPath + ' (schema applied: ' + applied + '/' + files.length + (_schemaFailed.length ? ', failed: ' + _schemaFailed.length : '') + ')')
  } else {
    console.info('[dsh-plugin-aipp] bootstrap: db ready at ' + dbPath + ' (no schema dir; existing db assumed)')
  }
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
  // ---- datasource CK 放宽（P0-5）：不重建表（CTAS 会丢主键/类型）。warehouse
  //      兜底源已改 auth_type='sql'（CK 允许集内），CK 不再构成阻碍；仅提示留痕。
  const dsSql = (db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='datasource'").get() || {}).sql || ''
  if (hasTable('datasource') && dsSql.includes('CK_ds_auth')) {
    console.info('[dsh-plugin-aipp] bootstrap: CK_ds_auth present — warehouse fallback uses auth_type=sql (allowed by CK)')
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
