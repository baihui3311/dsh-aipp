// 多方言数据源查询适配（阶段 5）：tedious(MSSQL) / mysql2(MySQL) / postgres.js(PG)。
// 纯 JS npm 依赖，随包分发。动态 import：模块缺失时结构化 pending（安装依赖即通）。
// 口径对齐 datasource_engine：SELECT-only 只读面；错误翻成人话（auth/网络/服务端）。

function classifyErr(e) {
  const m = String(e && e.message || e)
  if (/login failed|auth|access denied|28000/i.test(m)) return '认证不通过：' + m.slice(0, 120)
  if (/ENOTFOUND|ECONNREFUSED|ETIMEDOUT|timeout|network/i.test(m)) return '网络不可达：' + m.slice(0, 120)
  return m.slice(0, 200)
}

async function queryMssql(connInfo, sql, maxRows) {
  let tedious
  try { tedious = await import('tedious') } catch {
    const e = new Error('capability pending：npm 依赖 tedious 未安装（npm install tedious）'); e.pending = true; throw e
  }
  const { Connection, Request, TYPES } = tedious
  const cfg = {
    server: connInfo.host,
    authentication: {
      type: connInfo.auth_type === 'windows' ? 'ntlm' : 'default',
      options: connInfo.auth_type === 'windows'
        ? { userName: connInfo.username, password: connInfo.password }
        : { userName: connInfo.username, password: connInfo.password },
    },
    options: {
      database: connInfo.database,
      port: Number(connInfo.port) || 1433,
      encrypt: true,
      trustServerCertificate: true,
      rowCollectionOnRequestCompletion: true,
      useColumnNames: true,
    },
  }
  return await new Promise((resolve, reject) => {
    const conn = new Connection(cfg)
    const rows = []
    let errOut = null
    conn.on('connect', (e) => {
      if (e) { errOut = e; conn.close(); return }
      const rq = new Request(sql, (e2, rowCount) => {
        conn.close()
        if (e2 && !rows.length) { errOut = e2; return }
        resolve({ columns: rows.length ? Object.keys(rows[0]) : [], rows: rows.slice(0, maxRows) })
      })
      rq.on('row', (cols) => {
        const o = {}
        for (const c of cols) o[c.metadata.colName] = c.value === null ? null : (c.value instanceof Date ? c.value.toISOString() : c.value)
        rows.push(o)
      })
      conn.execSql(rq)
    })
    conn.on('error', (e) => { if (!rows.length) errOut = e })
    conn.connect()
    setTimeout(() => { if (errOut === null && !conn.closed) { errOut = new Error('查询超时'); conn.close() } }, 15000)
    const t = setInterval(() => {
      if (errOut) { clearInterval(t); reject(new Error(classifyErr(errOut))) }
      if (conn.closed && errOut) { clearInterval(t); reject(new Error(classifyErr(errOut))) }
      if (conn.closed) clearInterval(t)
    }, 200)
  })
}

async function queryMysql(connInfo, sql, maxRows) {
  let mysql
  try { mysql = await import('mysql2/promise') } catch {
    const e = new Error('capability pending：npm 依赖 mysql2 未安装（npm install mysql2）'); e.pending = true; throw e
  }
  let conn
  try {
    conn = await mysql.createConnection({
      host: connInfo.host, port: Number(connInfo.port) || 3306,
      user: connInfo.username, password: connInfo.password,
      database: connInfo.database, connectTimeout: 10000,
    })
    const [rows] = await conn.query(sql)
    return { columns: rows.length ? Object.keys(rows[0]) : [], rows: rows.slice(0, maxRows).map((r) => Object.values(r)) }
  } catch (e) {
    if (e.pending) throw e
    throw new Error(classifyErr(e))
  } finally {
    if (conn) await conn.end().catch(() => {})
  }
}

async function queryPg(connInfo, sql, maxRows) {
  let pg
  try { pg = (await import('postgres')).default } catch {
    const e = new Error('capability pending：npm 依赖 postgres 未安装（npm install postgres）'); e.pending = true; throw e
  }
  const url = `postgres://${encodeURIComponent(connInfo.username)}:${encodeURIComponent(connInfo.password)}@${connInfo.host}:${Number(connInfo.port) || 5432}/${connInfo.database}`
  const sqlClient = pg(url, { max: 1, connect_timeout: 10 })
  try {
    const rows = await sqlClient.unsafe(sql).limit(maxRows)
    return { columns: rows.length ? Object.keys(rows[0]) : [], rows: rows.map((r) => Object.values(r)) }
  } catch (e) {
    if (e.pending) throw e
    throw new Error(classifyErr(e))
  } finally {
    await sqlClient.end({ timeout: 5 }).catch(() => {})
  }
}

export async function queryDialect(ds, sql, maxRows) {
  const plain = unprotectMaybe(ds)
  const connInfo = JSON.parse(plain)
  if (ds.type === 'mssql') return queryMssql(connInfo, sql, maxRows)
  if (ds.type === 'mysql') return queryMysql(connInfo, sql, maxRows)
  if (ds.type === 'postgresql' || ds.type === 'postgres') return queryPg(connInfo, sql, maxRows)
  const e = new Error(`不支持的数据源类型：${ds.type}`); e.http = 400; throw e
}

// DPAPI 桥（避免与 tools.js 循环依赖，动态 import）；解密失败回结构化错误（对齐
// Python conn_extras 的容错口径——warehouse 兜底源等非 DPAPI 密文不崩进程）
async function unprotectMaybe(ds) {
  if (!ds.conn_json_encrypted) { const e = new Error('数据源凭据缺失'); e.http = 400; throw e }
  try {
    const { unprotect } = await import('./dpapi.js')
    return JSON.parse(unprotect(Buffer.from(String(ds.conn_json_encrypted), 'base64')).toString('utf8'))
  } catch {
    const x = new Error('凭据解密失败（DPAPI 上下文不一致或密文损坏）'); x.http = 400; throw x
  }
}
