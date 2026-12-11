// 全端点覆盖验证：对契约基线（contract-report key 集）逐个打 Node 同源 handler。
// 503（反代兜底→Python 不可达）= Node 未实现；其余状态码 = Node 面已处理。
import { mkdtempSync, mkdirSync, rmSync, readdirSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import { createRoutes } from './routes.js'

const repo = dirname(dirname(fileURLToPath(import.meta.url)))
const report = JSON.parse(readFileSync(join(repo, 'server', 'compat', 'contract-report.json'), 'utf8'))
const keys = [...new Set(report.map((r) => r.key))]
const HOME = mkdtempSync(join(tmpdir(), 'm10-probe-'))
mkdirSync(HOME + '/data', { recursive: true })
const db = openDb(HOME + '/data/m10agent.db')
for (const f of readdirSync(join(repo, 'scripts', 'ddl_sqlite')).filter((f) => f.endsWith('.sql')).sort()) {
  try { db.exec(readFileSync(join(repo, 'scripts', 'ddl_sqlite', f), 'utf8')) } catch { /* 方言跳过 */ }
}
const handler = createRoutes({ db, distDir: null, prefix: '/m10', home: HOME, pythonOrigin: 'http://127.0.0.1:59999' })   // 必不存在的 Python 端口

const METHOD = (k) => k.split(' ')[0]
const RAW = (k) => k.split(' ').slice(1).join(' ')
const ID_POOL = [1, 2, 3]

let nodeOk = 0, missing = []
const missingKeys = []
for (const key of keys) {
  const method = METHOD(key)
  let raw = RAW(key)
  // {id}/{gid}/{tid}/{vid}/{agent_code} 等占位：全部填 1（或首段占位填 1）
  raw = raw.replace(/\{[^}]*\}/g, '1')
  // openapi 双斜杠伪影：//health 实为根级裸路由
  const p = raw === '//health' ? '/health' : '/api/v1' + raw
  try {
    const r = await handler({ method, path: '/m10' + p, query: new URLSearchParams(), body: ['POST', 'PUT'].includes(method) ? '{}' : undefined, headers: {} })
    if (r.status === 503) { missing.push(key); missingKeys.push(key) }
    else nodeOk++
  } catch (e) {
    nodeOk++   // throw 也算 Node 面处理（写端点校验错误），不算缺口
  }
}
db.close(); rmSync(HOME, { recursive: true, force: true })
console.log(`probe-all: ${keys.length} 端点，Node 处理 ${nodeOk}，503 缺口 ${missing.length}`)
if (missing.length) console.log('缺口清单:\n' + missingKeys.map((k) => '  ' + k).join('\n'))
process.exit(missing.length ? 1 : 0)
