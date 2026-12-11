import { spawn } from 'node:child_process'
import { existsSync, openSync, readFileSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import { createRoutes, wrapHandler } from './routes.js'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const ROUTE_PREFIX = '/m10'   // 宿主 webServer 同源路由前缀（阶段 1 同源面）

export const name = 'dsh-plugin-aipp'
export const version = '0.1.22'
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
  // 市场安装只落挂载器 → 8010 无人听 → 每台新装机器面板必然「未部署或不可达」。
  // 宿主主进程（本文件）是市场安装后唯一自动执行入口：延后启动高峰，探测后端，
  // 缺失/未起即后台执行包内 deploy_publisher.ps1 -Light（有 Python 3.12 的机器即
  // 全自动：clone/tarball → venv → init_db → 起进程 → 健康检查）。幂等：已健康跳过、
  // 已装跳过 clone、端口在听跳过启动；30 分钟锁窗口防重复触发。
  ctx.effect(() => {
    const t = setTimeout(() => {
      autopilot().catch((e) => console.error('[dsh-plugin-aipp] autopilot failed:', e && e.message))
    }, 5000)
    return () => clearTimeout(t)
  }, 'dsh-plugin-aipp: backend autopilot')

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
      const handler = wrapHandler(createRoutes({ db, distDir, prefix: ROUTE_PREFIX, home: backendHomeCandidates().find((c) => existsSync(join(c, 'data', 'm10agent.db'))) || '' }))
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
function openDbIfExists() {
  // 探测链与 autopilot 一致；库缺失返回 null（路由降级 SPA+health，发布面 503 化）
  const home = backendHomeCandidates().find((c) => existsSync(join(c, 'data', 'm10agent.db')))
  if (!home) return null
  if (!_db) _db = openDb(join(home, 'data', 'm10agent.db'))
  return _db
}

const AUTOPILOT_PORT = 8010
const AUTOPILOT_LOCK_MS = 30 * 60 * 1000

function backendHomeCandidates() {
  const list = []
  if (process.env.M10_PUBLISHER_HOME) list.push(process.env.M10_PUBLISHER_HOME)
  const marker = join(pkgRoot, 'm10-publisher.home')
  if (existsSync(marker)) {
    try { list.push(readFileSync(marker, 'utf8').trim()) } catch { /* marker unreadable */ }
  }
  list.push(join(pkgRoot, 'M10-Publisher'), 'D:\\M10-Publisher',
    join(process.env.USERPROFILE || '', 'M10-Publisher'), 'C:\\M10-Publisher', 'E:\\M10-Publisher')
  return list.filter(Boolean)
}

async function backendHealthy() {
  try {
    const ctrl = new AbortController()
    const t = setTimeout(() => ctrl.abort(), 2500)
    const r = await fetch(`http://127.0.0.1:${AUTOPILOT_PORT}/health`, { signal: ctrl.signal, cache: 'no-store' })
    clearTimeout(t)
    const j = await r.json().catch(() => null)
    return !!(j && j.status && j.db)
  } catch { return false }
}

async function autopilot() {
  if (await backendHealthy()) return
  // 已有部署在跑（锁窗口内）→ 让它跑完，面板 deploying 轮询会收敛
  const lock = join(pkgRoot, '.autopilot.lock')
  try {
    if (existsSync(lock) && Date.now() - Number(statSync(lock).mtimeMs) < AUTOPILOT_LOCK_MS) return
  } catch { /* stat failed - proceed */ }
  const home = backendHomeCandidates().find(
    (c) => existsSync(join(c, 'backend', 'app', 'main.py')) && existsSync(join(c, '.venv', 'Scripts', 'python.exe')))
  try { writeFileSync(lock, String(Date.now())) } catch { /* lock write failed */ }
  let target
  if (home) {
    // 已装未起：Node 直接 spawn pythonw（stdio fd 提供有效 stdout/stderr——pythonw
    // 无控制台时 sys.stderr=None，logging 首写即崩；detached+unref 脱离宿主生命周期）。
    // 环境变量与 run_headless.cmd 逐项一致——缺 M10_ALLOW_DEV_JWT_SECRET 等会让
    // config fail-fast 秒退（此前 pythonw「起不来」的真实根因）。
    const pyw = join(home, '.venv', 'Scripts', 'pythonw.exe')
    const backend = join(home, 'backend')
    const out = openSync(join(backend, 'publisher.log'), 'a')
    const env = Object.assign({}, process.env, {
      APP_DB_KIND: 'sqlite',
      APP_DB_PATH: join(home, 'data', 'm10agent.db'),
      M10_ALLOW_DEV_JWT_SECRET: '1',
      PYTHONIOENCODING: 'utf-8',
      NO_PROXY: 'localhost,.localhost,127.0.0.1,127.0.0.0/8,::1',
      M10_EXPORTS_DIR: join(home, 'work', 'exports'),
    })
    const child = spawn(pyw,
      ['-X', 'utf8', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(AUTOPILOT_PORT)],
      { cwd: backend, detached: true, stdio: ['ignore', out, out], windowsHide: true, env })
    child.unref()
    console.info('[dsh-plugin-aipp] autopilot: pythonw launched (pid ' + child.pid + '), log: ' + join(backend, 'publisher.log'))
    return
  }
  // 未安装：包内一键部署器（clone 90s 超时兜底 codeload → venv → init_db → 起进程）。
  // 注：deploy_publisher.ps1 的 Write-Host 走信息流，不进 >> 重定向——部署进度看
  // backend\publisher.log 与面板收敛，本日志只承担错误流。
  const deploy = join(pkgRoot, 'scripts', 'deploy_publisher.ps1')
  if (!existsSync(deploy)) { console.error('[dsh-plugin-aipp] autopilot: deploy_publisher.ps1 missing in package'); return }
  console.info('[dsh-plugin-aipp] autopilot: backend not installed - deploying (light)')
  const log = join(pkgRoot, '.autopilot.log')
  const runner = join(pkgRoot, '.autopilot-run.ps1')
  const q = (s) => s.replace(/'/g, "''")
  writeFileSync(runner, `& '${q(deploy)}' >> '${q(log)}' 2>&1\n`)
  const child = spawn('powershell.exe',
    ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', runner],
    { detached: true, stdio: 'ignore', windowsHide: true })
  child.unref()
  console.info('[dsh-plugin-aipp] autopilot: worker launched (pid ' + child.pid + '), log: ' + log)
}

export function describe() {
  return { name, version, kind, launcher: './launcher.mjs', tools: 17 }
}
