// 方言连库测试 Worker（0.1.47，ERP 数据源连接失败修复报告 2026-12-27 第 4 层）：
// DeepSeek Harness 桌面宿主经 dsh-app-boot 给 CJS 加载器打重定位补丁（Module._resolveFilename
// → ResolutionRouter），主线程内动态加载运行期新装的 npm 包（tedious 及其依赖）时路由器
// 自身抛 TypeError，import() 与 require.resolve 全部不可用。worker_threads 的 Worker
// 拥有独立、干净的内置模块副本，补丁污染不到，驱动正常加载。
// 协议：workerData = { op:'test', type, connB64 }（DPAPI 密文，同一 Windows 用户在
// Worker 内解密）→ 回传 { ok, latency_ms, message }。仅做连库探测（SELECT 1），不带查询。
import { parentPort, workerData } from 'node:worker_threads'

function classifyErr(e) {
  const m = String(e && e.message || e)
  if (/login failed|auth|access denied|28000/i.test(m)) return '认证不通过：' + m.slice(0, 120)
  if (/ENOTFOUND|ECONNREFUSED|ETIMEDOUT|certificate|self-signed/i.test(m)) return '网络不可达：' + m.slice(0, 120)
  if (/capability pending/i.test(m)) return m.slice(0, 160)
  return m.slice(0, 200)
}

async function decryptConn(connB64) {
  const { unprotect } = await import('./dpapi.js')
  return JSON.parse(unprotect(String(connB64)).toString('utf8'))
}

async function testMssql(connInfo) {
  let tedious
  try { tedious = await import('tedious') } catch {
    const e = new Error('capability pending：npm 依赖 tedious 未安装'); e.pending = true; throw e
  }
  const { Connection, Request } = tedious
  const cfg = {
    server: connInfo.host,
    authentication: {
      type: connInfo.auth_type === 'windows' ? 'ntlm' : 'default',
      options: { userName: connInfo.username, password: connInfo.password },
    },
    options: {
      database: connInfo.database,
      port: Number(connInfo.port) || 1433,
      encrypt: true,
      trustServerCertificate: true,
    },
  }
  return await new Promise((resolve, reject) => {
    const conn = new Connection(cfg)
    let settled = false
    // 失败必须 reject（不能 resolve(错误对象)——resolve 错误会让调用方误判成功）
    const done = (err) => { if (!settled) { settled = true; try { conn.close() } catch { /* 已关闭 */ } err ? reject(err) : resolve() } }
    const timer = setTimeout(() => done(new Error('连接超时（12s）')), 12000)
    conn.on('connect', (e) => {
      if (e) { clearTimeout(timer); done(e); return }
      conn.execSql(new Request('SELECT 1', (e2) => {
        clearTimeout(timer)
        done(e2 || null)
      }))
    })
    conn.on('error', (e) => { clearTimeout(timer); done(e) })
    conn.connect()
  })
}

async function testMysql(connInfo) {
  let mysql
  try { mysql = await import('mysql2/promise') } catch {
    const e = new Error('capability pending：npm 依赖 mysql2 未安装'); e.pending = true; throw e
  }
  const conn = await mysql.createConnection({
    host: connInfo.host, port: Number(connInfo.port) || 3306,
    user: connInfo.username, password: connInfo.password,
    database: connInfo.database, connectTimeout: 10000,
  })
  try { await conn.query('SELECT 1') } finally { await conn.end().catch(() => {}) }
}

async function testPg(connInfo) {
  let pg
  try { pg = (await import('postgres')).default } catch {
    const e = new Error('capability pending：npm 依赖 postgres 未安装'); e.pending = true; throw e
  }
  const url = `postgres://${encodeURIComponent(connInfo.username)}:${encodeURIComponent(connInfo.password)}@${connInfo.host}:${Number(connInfo.port) || 5432}/${connInfo.database}`
  const client = pg(url, { max: 1, connect_timeout: 10 })
  try { await client`SELECT 1` } finally { await client.end({ timeout: 5 }).catch(() => {}) }
}

const started = Date.now()
let out = { ok: false, latency_ms: 0, message: '未知数据源类型：' + String(workerData && workerData.type) }
try {
  if (!parentPort) throw new Error('worker 缺少 parentPort')
  const { type, connB64 } = workerData || {}
  const connInfo = await decryptConn(connB64)
  if (type === 'mssql') await testMssql(connInfo)
  else if (type === 'mysql') await testMysql(connInfo)
  else if (type === 'postgresql' || type === 'postgres') await testPg(connInfo)
  else throw new Error('不支持的数据源类型：' + String(type))
  out = { ok: true, latency_ms: Date.now() - started, message: 'ok' }
} catch (e) {
  out = { ok: false, latency_ms: Date.now() - started, message: classifyErr(e) }
}
parentPort.postMessage(out)
