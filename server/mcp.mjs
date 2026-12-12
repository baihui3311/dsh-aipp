// Node 版 MCP stdio server（阶段 2）：与 Python mcp_stdio 同协议同契约。
// 差异：本入口零 Python 依赖（node:sqlite 直读 m10agent.db / m10warehouse.db），
// 随 npm 包分发——无 Python 的机器上发布域/落库/记忆/知识库关键词面全部可用。
// 协议：initialize / notifications/initialized / ping / tools/list / tools/call。
// stdout 纪律：协议帧只经 writeFrame 输出，任何诊断一律 stderr（MCP stdio 铁律）。
import { existsSync, readFileSync, statSync, mkdirSync, writeFileSync, appendFileSync } from 'node:fs'
import { createInterface } from 'node:readline'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { openDb } from './sqlite.js'
import { TOOLS, implement } from './tools.js'

const pkgRoot = dirname(dirname(fileURLToPath(import.meta.url)))
const PROTOCOL_VERSION = '2025-06-18'
const SERVER_NAME = 'm10-publisher'
const SERVER_VERSION = '2.1.77-node-stage2'
const OUT_LOG = join(pkgRoot, '.mcp-node.log')

const SERVER_INSTRUCTIONS = (
  'M10 发布台工具面（制造业 ERP 伴侣，Node 同源面）。常用流：' +
  '① 取数 ds_query(datasource_id 缺省=首个可用（非 error）数据源；datasource=\u0027warehouse\u0027 直接查 API 落库表，SELECT-only ≤200 行)；' +
  '② 本地文档 doc_read(path 绝对路径，md/txt 全量支持，offset 续读)；' +
  '③ 知识检索 kb_search(query, base_ids 缺省全部，关键词降级口径)；' +
  '④ 发布产物 app_publish(kind: agent=只传 prompt_preset（不支持 html/data）；webapp/app/board=传 html 或 html_path（单文件 ≤2MB，大页面推荐路径入参），' +
  'category_code 用 list_categories 查询匹配（拼错会 400 并给候选；不传落未分类）；可选 data/data_path=JSON 快照 ≤1MB——落库形状：页面读 window.M10_DATA_FILES["data"] = {meta:{updatedAt,view,truncated,provenance}, data:<原快照>}，取行写 D.data.rows（二维数组按列序）)；' +
  '刷新落库数据：先 api_tables() 看 job_code（支持 conn_code 过滤），再 api_sync(job_code)；' +
  '⑤ 交付 report_export(列+行 → html 落盘返回绝对路径，配 present 交付)；' +
  '⑥ 写操作自动过守闸（forbidden 拒绝；prompt 需带 confirm=true 重试），守闸前可 guard_check 预查。' +
  '维护用 app_list/app_update/app_unpublish。'
)

let _out = process.stdout
function writeFrame(msg) { _out.write(JSON.stringify(msg) + '\n') }
function result(id, data) { writeFrame({ jsonrpc: '2.0', id, result: { content: [{ type: 'text', text: JSON.stringify(data) }] } }) }
function error(id, code, message) { writeFrame({ jsonrpc: '2.0', id, error: { code, message } }) }
function logLine(s) { try { appendFileSync(OUT_LOG, new Date().toISOString() + ' ' + s + '\n') } catch { /* best effort */ } }

function backendHome() {
  // 对齐 index.js resolveHome 语义（0.1.23 摘除 Python，P0-3 现场修复收进仓库）：
  // 已有库优先（env/marker/历史部署），零 Python 形态库随包（pkgRoot 与 pkgRoot/data）
  const candidates = []
  if (process.env.M10_PUBLISHER_HOME) candidates.push(process.env.M10_PUBLISHER_HOME)
  const marker = join(pkgRoot, 'm10-publisher.home')
  if (existsSync(marker)) {
    try { candidates.push(readFileSync(marker, 'utf8').trim()) } catch { /* unreadable */ }
  }
  candidates.push(join(pkgRoot, 'M10-Publisher'), 'D:\\M10-Publisher',
    join(process.env.USERPROFILE || '', 'M10-Publisher'), 'C:\\M10-Publisher', 'E:\\M10-Publisher')
  candidates.push(pkgRoot, join(pkgRoot, 'data'))
  return candidates.filter(Boolean).find((c) => existsSync(join(c, 'data', 'm10agent.db')))
}

function typeOf(e) { return (e && e.constructor && e.constructor.name) || 'Error' }

function main() {
  let db = null
  let impl = null
  function logCall(tool, ok, ms) {
    try {
      if (!db) return
      db.prepare('INSERT INTO tool_call_log (tool, ok, ms, source) VALUES (?, ?, ?, ?)').run(tool, ok ? 1 : 0, ms, 'mcp-node')
      logLine('tool ' + tool + ' ok=' + ok + ' ms=' + ms)
    } catch { /* best effort：审计失败不破坏协议循环 */ }
  }
  async function handleLine(raw) {
    raw = String(raw).trim()
    if (!raw) return
    let msg
    try { msg = JSON.parse(raw) } catch { return }
    const method = msg.method || ''
    const id = msg.id
    const isReq = id != null
    if (method === 'initialize') {
      writeFrame({ jsonrpc: '2.0', id, result: {
        protocolVersion: (msg.params || {}).protocolVersion || PROTOCOL_VERSION,
        capabilities: { tools: {}, resources: { subscribe: false, listChanged: false } },
        serverInfo: { name: SERVER_NAME, version: SERVER_VERSION },
        instructions: SERVER_INSTRUCTIONS,
      } })
    } else if (method === 'notifications/initialized') {
      // no-op
    } else if (method === 'ping') {
      if (isReq) writeFrame({ jsonrpc: '2.0', id, result: {} })
    } else if (method === 'tools/list') {
      if (isReq) writeFrame({ jsonrpc: '2.0', id, result: { tools: TOOLS } })
    } else if (method === 'tools/call') {
      const params = msg.params || {}
      const name = params.name || ''
      const args = params.arguments || {}
      const t0 = Date.now()
      try {
        const implNow = ensureImpl()
        if (!implNow || typeof implNow[name] !== 'function') {
          const e = new Error(db ? '未知工具：' + name : 'M10 发布台后端未部署（数据目录缺失）：请在发布台界面点「本地重新部署」或运行 scripts\deploy_publisher.ps1')
          if (!db) e.pending = true
          if (isReq) error(id, -32602, typeOf(e) + ': ' + e.message)
          return
        }
        const data = await implNow[name](args)
        logCall(name, true, Date.now() - t0)
        if (isReq) result(id, data)
      } catch (e) {
        logCall(name, false, Date.now() - t0)
        process.stderr.write('[mcp] ' + name + ' failed: ' + (e && e.stack || String(e)) + '\n')
        if (isReq) error(id, -32000, (e && e.pending ? 'CapabilityPending: ' : typeOf(e) + ': ') + (e && e.message || String(e)))
      }
    } else if (isReq) {
      error(id, -32601, '未知方法：' + method)
    }
  }
  function ensureImpl() {
    if (impl) return impl
    const home = backendHome()
    const dbPath = home ? join(home, 'data', 'm10agent.db') : null
    if (!dbPath || !existsSync(dbPath)) return null   // 库缺失：协议活着，工具调用返回明确错误
    if (!db) db = openDb(dbPath)
    impl = implement(db, { existsSync, readFileSync, statSync, mkdirSync, writeFileSync }, { home })
    return impl
  }

  // MCP stdio 标准形态：readline 行接口（stdin 异步迭代不可 for-of）
  const rl = createInterface({ input: process.stdin, terminal: false })
  rl.on('line', handleLine)
}

main()
