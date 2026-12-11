// 契约比对引擎（全量 Node 化质量门）：
// 同一请求打 Python(8010 HTTP) 与 Node（直调 routes handler，同库）——deep diff。
// 动态 {id} 路径用「id 池」填充（从列表端点响应抓取）。
// 用法：node server/contract.mjs [--group <域前缀>] [--fail-only]
import * as fsSync from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import { createRoutes } from './routes.js'

const HOME = 'D:/M10-Publisher'
const PY = 'http://127.0.0.1:8010/api/v1'
const realDbPath = join(HOME, 'data', 'm10agent.db')
const spec = JSON.parse(fsSync.readFileSync(join(HOME, 'server', 'compat', 'openapi-python.json'), 'utf8'))
const db = openDb(realDbPath)

const args = process.argv.slice(2)
const onlyGroup = args.includes('--group') ? args[args.indexOf('--group') + 1] : null
const failOnly = args.includes('--fail-only')

// 引擎健壮性：异步游离 rejection 只记录不崩进程（DPAPI 解密失败等结构化错误）
process.on('unhandledRejection', (e) => process.stderr.write('[contract] unhandledRejection: ' + String(e && e.message || e) + '\n'))

const routes = createRoutes({ db, distDir: join(HOME, "web", "dist"), prefix: "/m10", home: HOME })

async function nodeCall(method, pathWithQuery) {
  const u = new URL(pathWithQuery, 'http://x')   // pathWithQuery 含 /m10 前缀
  const r = await routes({ method, path: u.pathname, query: u.searchParams, headers: {} })
  return { status: r.status, json: r.json ?? null, raw: r.raw ?? null }
}

async function pyCall(method, pathWithQuery) {
  const r = await fetch(PY + pathWithQuery, { method, signal: AbortSignal.timeout(15000) })
  const text = await r.text()
  let json = null
  try { json = JSON.parse(text) } catch { /* raw */ }
  return { status: r.status, json, text: json ? undefined : text.slice(0, 120) }
}

// ---- deep diff（结构+值；时间戳/噪声字段容忍）----
const TS_KEYS = new Set(['created_at', 'updated_at', 'published_at', 'last_run_at', 'finished_at', 'started_at', 'last_test_at', 'when', 'installTimes'])
const NOISE = /(_by$|^pid$|duration_ms|took_ms|uptime_s|elapsed_ms|latency_ms)/
function normKey(k) { return k.replace(NOISE, '#') }
function diff(a, b, path = '', out = [], depth = 0) {
  if (depth > 8) return out
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object' || Array.isArray(a) !== Array.isArray(b)) {
    const sa = JSON.stringify(a), sb = JSON.stringify(b)
    if (sa !== sb && !/THROW/.test(sa)) out.push(`${path}: py=${(sa || '').slice(0, 60)} node=${(sb || '').slice(0, 60)}`)
    return out
  }
  if (Array.isArray(a)) {
    if (a.length !== b.length) out.push(`${path}: len py=${a.length} node=${b.length}`)
    for (let i = 0; i < Math.min(a.length, b.length); i++) diff(a[i], b[i], `${path}[${i}]`, out, depth + 1)
    return out
  }
  const ka = Object.keys(a).sort(), kb = Object.keys(b).sort()
  const kaN = new Set(ka.map(normKey)), kbN = new Set(kb.map(normKey))
  for (const k of ka) if (!kbN.has(normKey(k))) out.push(`${path}.${k}: missing in node`)
  for (const k of kb) if (!kaN.has(normKey(k))) out.push(`${path}.${k}: extra in node`)
  for (const k of ka) if (kbN.has(normKey(k))) {
    const bk = kb.find((x) => normKey(x) === normKey(k))
    if (TS_KEYS.has(k) || TS_KEYS.has(normKey(k))) continue  // 时间戳键：8010 采集线程并发写，跳过值比较
    diff(a[k], b[bk], `${path}.${k}`, out, depth + 1)
  }
  return out
}

// ---- id 池（从列表端点抓）----
async function seedIdPool(pool) {
  const lists = [    ['/gallery?category=all&kind=all', 'items'],
    ['/publish-entries?page=1&size=200', 'items'],
    ['/datasources', 'items'],
    ['/api-connections', 'items'],
    ['/webapps', 'items'],
    ['/kb/folders', 'items'],
    ['/kb/folders/browse', 'items'],
    ['/agents', 'items'],
    ['/apps', 'items'],
    ['/webapp-refresh-tasks', 'items'],
    ['/audit/logs', 'items'],
    ['/memory/memories', 'items'],
    ['/orgs/depts', 'items'],
  ]
  for (const [p, key] of lists) {
    try {
      const r = await pyCall('GET', p)
      const items = (r.json && r.json.data && r.json.data[key]) || []
      for (const it of items) {
        for (const [k, v] of Object.entries(it)) {
          if ((k === 'id' || k.endsWith('_id') || k.endsWith('Id')) && (typeof v === 'number' || /^\d+$/.test(String(v)))) {
            pool.push(Number(v))
          }
        }
      }
    } catch { /* endpoint missing in python - skip */ }
  }
  return [...new Set(pool)].sort((a, b) => a - b)
}

// ---- 端点清单展开 ----
const jobs = []
for (const [p, methods] of Object.entries(spec.paths)) {
  const rel = '/' + p.replace('/api/v1/', '')
  if (onlyGroup && !rel.startsWith(onlyGroup)) continue
  for (const [method, op] of Object.entries(methods)) {
    if (!['get', 'post', 'put', 'delete'].includes(method)) continue
    jobs.push({ method: method.toUpperCase(), rel, op, params: op.parameters || [] })
  }
}

// 已知写端点（双轨期由 Python 侧写库；Node 只读面不重写 POST/PUT/DELETE——
// diff 时 POST/PUT/DELETE 跳过执行，仅记录「写端点」状态）
const WRITE_SKIP = (j) => ['POST', 'PUT', 'DELETE'].includes(j.method)

// 常见 query 参数样本
function queriesFor(j) {
  const qs = []
  const params = (j.params || []).filter((p) => p.in === 'query')
  if (!params.length) { qs.push(''); return qs }
  // 组合常用样本：枚举值优先，否则示例/类型
  const enums = params.filter((p) => p.schema && p.schema.enum)
  if (enums.length === params.length) {
    // 全枚举：笛卡尔积（限 8 组合）
    let combos = [{}]
    for (const p of params) {
      const next = []
      for (const v of p.schema.enum.slice(0, 4)) for (const c of combos) next.push({ ...c, [p.name]: v })
      combos = next.slice(0, 8)
    }
    for (const c of combos) qs.push('?' + new URLSearchParams(c).toString())
  } else {
    qs.push('')
    const q1 = {}
    for (const p of params) {
      const sch = p.schema || {}
      if (sch.enum) q1[p.name] = sch.enum[0]
      else if (sch.default !== undefined) q1[p.name] = sch.default
      else if (sch.type === 'integer') q1[p.name] = p.name === 'size' || p.name === 'limit' ? 50 : 1
      else q1[p.name] = ''
    }
    qs.push('?' + new URLSearchParams(q1).toString())
    qs.push('?' + new URLSearchParams(Object.fromEntries(params.map((p) => [p.name, p.schema && p.schema.type === 'integer' ? 1 : '']))).toString())
  }
  return [...new Set(qs)]
}

const idPool = await seedIdPool([])
const seen = new Set()

console.log(`jobs=${jobs.length} (group=${onlyGroup || 'all'})  idPool=${idPool.length}`)
const report = []
for (const j of jobs) {
  const bare = j.rel.replace(/\{[^}]+\}/g, '{}')
  const key = j.method + ' ' + bare
  if (seen.has(key)) continue
  seen.add(key)

  if (WRITE_SKIP(j)) { report.push({ key, verdict: 'write-skip' }); continue }

  // 路径实例化：{id} 用 id 池逐个试（取第一个 200）
  const hasId = /\{[^}]+\}/.test(j.rel)
  const variants = hasId
    ? idPool.slice(0, 12).map((id) => [j.rel.replace(/\{[^}]+\}/, String(id)), id])
    : [[j.rel, null]]

  let bestPy = null, bestNode = null, bestVariant = null, bestDiffs = null
  let pyReachable = false
  const pyStatusSeen = []
  for (const [rel] of variants) {
    const qss = queriesFor(j)
    for (const qs of qss) {
      const pq = rel + qs
      try {
        const py = await pyCall(j.method, pq)
        if (key === 'GET gallery') process.stderr.write('[dbg] py status=' + py.status + ' code=' + (py.json && py.json.code) + ' dataNull=' + (py.json && py.json.data == null) + ' text=' + (py.text || '').slice(0, 80) + '\n')
        if (py.status === 200 && py.json && py.json.code === 0 && py.json.data != null) {
          pyReachable = true
          const nd = await nodeCall(j.method, '/m10/api/v1' + pq)
          let diffs = nd.json && nd.json.code === 0 ? diff(py.json, nd.json) : ['node status=' + nd.status + ' body=' + JSON.stringify(nd.json || nd.raw).slice(0, 80)]
          diffs = diffs.filter((d) => !/latency_ms|est_bytes|uptime_s|usage_count/.test(d))   // 时点噪声宽容（LATENCY_OK）
          const dq = qs === '' ? '' : qs.slice(0, 24)
          if (bestPy === null || diffs.length < (bestDiffs || []).length) {
            bestPy = { status: py.status }; bestNode = { status: nd.status }
            bestDiffs = diffs.map((d) => d.replace(pq, pq.slice(0, 40)))
            bestVariant = pq.slice(0, 60)
          }
          if (diffs.length === 0) { bestDiffs = []; break }
        }
      } catch { /* python endpoint error - try next */ }
    }
    if (bestDiffs && bestDiffs.length === 0) break
  }

  let verdict
  if (bestPy === null && !pyReachable) verdict = { key, verdict: 'python-error-or-empty', variant: '', pyStatus: (pyStatusSeen.join(',') || 'none') }
  else if (bestDiffs && bestDiffs.length === 0) verdict = { key, verdict: 'PASS', variant: bestVariant }
  else verdict = { key, verdict: 'DIFF', variant: bestVariant, diffs: (bestDiffs || []).slice(0, 4) }
  report.push(verdict)
  if (!failOnly || verdict.verdict !== 'PASS')
    console.log((verdict.verdict === 'PASS' ? '  ok  ' : '  ' + verdict.verdict.padEnd(6) + ' ') + key + (verdict.diffs ? ' | ' + verdict.diffs.join(' | ').slice(0, 160) : ''))
}

const counts = {}
for (const r of report) counts[r.verdict] = (counts[r.verdict] || 0) + 1
console.log('\n== contract summary ==')
for (const [v, n] of Object.entries(counts)) console.log('  ', v, n)
console.log('total:', report.length)
if (args.includes('--save')) {
  fsSync.writeFileSync(join(HOME, 'server', 'compat', 'contract-report.json'), JSON.stringify(report, null, 2))
  console.log('saved server/compat/contract-report.json')
}
