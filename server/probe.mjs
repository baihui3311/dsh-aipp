// 逐端点差异探针（阶段 7 对齐辅助）：对指定 GET 端点打印 py/nd 完整差异字段。
// 用法：node server/probe.mjs '/m10/api/v1/gallery' ['/m10/api/v1/publish-entries' ...]
import { openDb } from './sqlite.js'
import { createRoutes } from './routes.js'

const HOME = 'D:/M10-Publisher'
const db = openDb(HOME + '/data/m10agent.db')
const routes = createRoutes({ db, distDir: HOME + '/web/dist', prefix: '/m10', home: HOME })

function deepDiff(a, b, path, out) {
  if (a === null || b === null || typeof a !== 'object' || typeof b !== 'object') {
    const sa = JSON.stringify(a), sb = JSON.stringify(b === undefined ? '__undef__' : b)
    if (sa !== sb) out.push(`${path}: py=${(sa || '').slice(0, 80)} nd=${(sb || '').slice(0, 80)}`)
    return out
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) out.push(`${path}: len py=${a.length} nd=${b.length}`)
    for (let i = 0; i < Math.min(a.length, b.length); i++) deepDiff(a[i], b[i], `${path}[${i}]`, out)
    return out
  }
  const keys = [...new Set([...Object.keys(a || {}), ...Object.keys(b || {})])]
  for (const k of keys) {
    if (['updated_at', 'created_at', 'published_at', 'last_run_at'].includes(k)) continue
    deepDiff((a || {})[k], (b || {})[k], `${path}.${k}`, out)
  }
  return out
}

const paths = process.argv.slice(2).map((p) => (p.startsWith('/') ? p : '/' + p))
for (const path of paths) {
  const py = await fetch('http://127.0.0.1:8010' + path.replace('/m10/api/v1', '/api/v1')).then((r) => r.json()).catch((e) => ({ err: e.message }))
  const nd = await routes({ method: 'GET', path, query: new URLSearchParams(), headers: {} })
  const ndData = nd.json ? nd.json.data : { __throw: String(nd.raw || '').slice(0, 80) }
  const pyData = py.data !== undefined ? py.data : py
  console.log(`=== ${path}  pyCode=${py.code} ndCode=${nd.json ? nd.json.code : 'raw'}`)
  const out = deepDiff(pyData, ndData, '', [])
  if (!out.length) console.log('   (identical)')
  for (const d of out.slice(0, 14)) console.log('  ', d.slice(0, 170))
}
process.exit(0)
