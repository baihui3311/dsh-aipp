// 新架构「用数据重测」（2026-12-11 清库后全链路）：真实业务形态数据，
// 三通道交叉（Node MCP stdio / Python 8010 HTTP / 宿主 3080 同源），同库互见断言。
// 运行：node server/retest.mjs（对真实库 m10agent.db 写入业务数据，退出码 0=全绿）
// P2-1（2026-12-12 报告）：本脚本会留下验收条目（#24/#25/#26 等）——残留下架走
// 维护流程（app_unpublish），或运行前设 M10_RETEST_TMP_HOME=1 用临时 HOME（不碰真实库）。
// 验收页面消费快照必须用 {meta,data} 形状：D.data.rows（二维数组按列序），见 P2-6。
import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import { join } from 'node:path'

const HOME = 'D:/M10-Publisher'
const TOKEN = (process.env.DSH_TOKEN_URL || '').match(/token=([^&]+)/)?.[1] || ''
const WEB = 'http://127.0.0.1:3080'
let pass = 0, fail = 0
function assert(name, cond, extra) {
  if (cond) { pass++; console.log('  ok ', name) }
  else { fail++; console.log('  FAIL', name, extra != null ? String(extra).slice(0, 200) : '') }
}

// -- MCP stdio 客户端（对真实库）--
const child = spawn(process.execPath, [join(HOME, 'server', 'mcp.mjs')], {
  env: { ...process.env, M10_PUBLISHER_HOME: HOME },
  stdio: ['pipe', 'pipe', 'pipe'],
})
let buf = ''
const pending = new Map()
let rpcId = 100
child.stdout.on('data', (d) => {
  buf += String(d)
  let i
  while ((i = buf.indexOf('\n')) >= 0) {
    const line = buf.slice(0, i); buf = buf.slice(i + 1)
    if (!line.trim()) continue
    try {
      const m = JSON.parse(line)
      if (m.id != null && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id) }
    } catch { /* ignore */ }
  }
})
child.stderr.on('data', () => { /* diagnostics */ })
async function tool(name, args) {
  const id = ++rpcId
  const p = new Promise((resolve) => pending.set(id, resolve))
  child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } }) + '\n')
  const m = await p
  if (m.error) { const e = new Error(m.error.message); e.pending = /CapabilityPending/.test(m.error.message); throw e }
  return JSON.parse(m.result.content[0].text)
}
async function http8010(path, opt) {
  const r = await fetch('http://127.0.0.1:8010/api/v1' + path, opt)
  return { status: r.status, json: await r.json().catch(() => null) }
}

await new Promise((r) => setTimeout(r, 800))
console.log('== 0. 幂等清理（本脚本历史数据）==')
{
  const { openDb } = await import('./sqlite.js')
  const db = openDb(join(HOME, 'data', 'm10agent.db'))
  const titles = ['华北销售数据大屏', '库存查询-华北仓', '采购助手-华北', '供应商对账单-12月']
  const ids = []
  for (const t of titles) {
    for (const e of db.prepare('SELECT id, webapp_id, agent_code, kind FROM app_entry WHERE tenant_id = 1 AND display_name = ?').all(t)) {
      ids.push(Number(e.id))
      if (e.webapp_id != null) { db.prepare('DELETE FROM webapp_file WHERE webapp_id = ?').run(e.webapp_id); db.prepare('DELETE FROM webapp WHERE id = ?').run(e.webapp_id) }
      if (e.agent_code) db.prepare('DELETE FROM agent WHERE code = ?').run(e.agent_code)
      db.prepare('DELETE FROM app_entry WHERE id = ?').run(e.id)
    }
  }
  for (const j of db.prepare("SELECT id, datasource_id FROM api_sync_job WHERE code IN ('sales_order_node','smokejob')").all()) {
    db.prepare('DELETE FROM api_sync_run WHERE job_id = ?').run(j.id)
    db.prepare('DELETE FROM api_sync_job WHERE id = ?').run(j.id)
    db.prepare('DELETE FROM datasource WHERE id = ?').run(j.datasource_id)
  }
  for (const d of db.prepare("SELECT id FROM kb_doc WHERE file_name = 'proc.md'").all()) {
    db.prepare('DELETE FROM kb_chunk WHERE doc_id = ?').run(d.id)
    db.prepare('DELETE FROM kb_doc WHERE id = ?').run(d.id)
  }
  db.prepare("DELETE FROM chat_memory WHERE content LIKE '%华北销售目标口径%' OR content LIKE '%供应商对账差异%'").run()
  db.prepare("DELETE FROM datasource WHERE code = 'erp001-node'").run()
  try { db.exec("DROP TABLE IF EXISTS api_erp001_sales_order") } catch { /* not yet created */ }
  db.close()
  console.log('  cleaned:', ids.length, 'entries')
}

console.log('== A. 发布域（真实业务数据，Node MCP 写入）==')
{
  const months = ['1月','2月','3月','4月','5月','6月','7月','8月','9月','10月','11月','12月']
  const sales = months.map((m, i) => ({ 月份: m + '（华北）', 销售额: 820 + i * 37 + (i % 3) * 55, 目标: 900, 达成率: Math.round((82 + i * 3.7) * 10) / 10 }))
  const pub = await tool('app_publish', {
    kind: 'board', title: '华北销售数据大屏', category_code: 'yingxiao',
    description: '月度销售额/目标/达成率（真实业务数据重测）',
    html: '<!DOCTYPE html><html><head><meta charset="utf-8"><title>华北销售大屏</title></head><body><h1>华北销售大屏</h1><div id="app"></div><script>const D=M10_DATA_FILES["data"];document.getElementById("app").textContent="数据行数:"+D.data.rows.length;</script></body></html>',
    data: { columns: [{ name: '月份' }, { name: '销售额' }, { name: '目标' }, { name: '达成率' }], rows: sales.map((s) => [s.月份, s.销售额, s.目标, s.达成率]), meta: sales },
    confirm: true,
  })
  assert('A1 board 发布（12 行月度销售数据快照）', pub.published === true && pub.entry.data_files.length === 1)
  globalThis.__wid = pub.entry.webapp_id
}
{
  const stock = [
    { 物料编码: 'MAT-1001', 物料名称: '冷轧板 1.5mm', 库存: 420, 单位: '张', 仓库: '原料一库' },
    { 物料编码: 'MAT-1002', 物料名称: '电解铜 8mm', 库存: 86, 单位: 'kg', 仓库: '原料一库' },
    { 物料编码: 'MAT-2001', 物料名称: '轴承 6204', 库存: 1200, 单位: '套', 仓库: '标准件库' },
    { 物料编码: 'MAT-2002', 物料名称: '伺服电机 750W', 库存: 45, 单位: '台', 仓库: '成品库' },
    { 物料编码: 'MAT-3001', 物料名称: '控制柜柜体', 库存: 60, 单位: '台', 仓库: '成品库' },
    { 物料编码: 'MAT-3002', 物料名称: '线束套件 A', 库存: 300, 单位: '套', 仓库: '半成品库' },
    { 物料编码: 'MAT-4001', 物料名称: '触摸屏 10寸', 库存: 80, 单位: '块', 仓库: '标准件库' },
    { 物料编码: 'MAT-4002', 物料名称: 'PLC 模块', 库存: 150, 单位: '块', 仓库: '标准件库' },
  ]
  const pub = await tool('app_publish', {
    kind: 'webapp', title: '库存查询-华北仓', category_code: 'cangchu',
    html: '<!DOCTYPE html><html><head><meta charset="utf-8"><title>库存查询</title></head><body><h1>库存查询</h1><table id="t"></table><script>const D=M10_DATA_FILES["data"];document.getElementById("t").innerHTML=D.data.map(r=>"<tr>"+r.join("")+"</tr>").join("");</script></body></html>',
    data: { rows: stock.map((s) => Object.values(s)) },
    confirm: true,
  })
  assert('A2 webapp 发布（8 项库存清单）', pub.published === true && pub.entry.data_files.length === 1)
}
{
  const pub = await tool('app_publish', {
    kind: 'agent', title: '采购助手-华北', category_code: 'caigou',
    prompt_preset: ['按采购制度核对请购单', '生成供应商对账清单'],
    welcome_prompt: '我是华北采购助手，请描述采购需求',
    confirm: true,
  })
  assert('A3 agent 发布（采购助手）', pub.published === true && pub.entry.agent_code.startsWith('dsh-'))
}

console.log('== B. Python 8010 写入口交叉（同库互见）==')
{
  const r = await http8010('/publish-entries', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      kind: 'webapp', title: '供应商对账单-12月',
      html: '<!DOCTYPE html><html><head><meta charset="utf-8"><title>对账</title></head><body><h1>供应商对账单</h1></body></html>',
      data: { columns: [{ name: '供应商' }, { name: '应付' }, { name: '账期' }], rows: [['华东传动', 128500, '月结30天'], ['北方轴承', 66200, '月结45天']] },
    }),
  })
  assert('B1 Python 8010 发布供应商对账单', r.status === 200 && r.json.code === 0, JSON.stringify(r.json).slice(0, 120))
  const gid = await http8010('/gallery?category=all&kind=all')
  const titles = (gid.json.data.items || []).map((i) => i.title)
  assert('B2 Node 写入的条目在 Python 画廊可见', titles.includes('华北销售数据大屏') && titles.includes('库存查询-华北仓'), titles.join(',').slice(0, 120))
}

console.log('== C. API 落库（真实形态销售订单进度，Node api_sync 拉取）==')
{
  const orders = Array.from({ length: 10 }, (_, i) => ({
    订单号: 'SO-2026-' + String(1001 + i),
    客户: ['一汽解放', '三一重工', '徐工集团', '中联重科'][i % 4],
    产品: '液压油缸 ' + (200 + i) + 'mm',
    数量: 20 + i * 5,
    金额: (i + 1) * 18500,
    状态: ['已排产', '生产中', '已发货', '已签收'][i % 4],
    交期: '2026-12-' + String(10 + i),
  }))
  let page = 0
  const src = createServer((req, res) => {
    page += 1
    const data = page === 1 ? orders.slice(0, 6) : orders.slice(6)
    res.writeHead(200, { 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ code: 0, data }))
  })
  await new Promise((r) => src.listen(0, '127.0.0.1', r))
  const sport = src.address().port
  globalThis.__db = null
  // 连接+作业（阶段 1 读面无建连接端点——数据面直插，与 Python create_connection 等价形态）
  const { openDb } = await import('./sqlite.js')
  const db = openDb(join(HOME, 'data', 'm10agent.db'))
  const enc = Buffer.from(JSON.stringify({ username: '', password: '' }), 'utf8')
  db.prepare("INSERT INTO datasource (tenant_id, code, name, type, host, port, database_name, auth_type, status, conn_json_encrypted, created_by) VALUES (1, 'erp001-node', '销售订单源-node', 'api', ?, 0, 'orders', 'none', 'connected', ?, 1)").run('http://127.0.0.1:' + sport, enc)
  const dsId = Number(db.prepare('SELECT id FROM datasource WHERE code = ?').get('erp001-node').id)
  db.prepare(`INSERT INTO api_sync_job (tenant_id, datasource_id, code, name, path, rows_path, page_mode, page_param_json, target_table, max_rows, interval_minutes, enabled, created_at, updated_at)
    VALUES (1, ?, 'sales_order_node', '销售订单进度-node', '/orders', 'data', 'page', ?, 'api_erp001_sales_order', 5000, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)`)
    .run(dsId, JSON.stringify({ page_param: 'page', size_param: 'pageSize', size: 6 }))
  db.close()
  const sync = await tool('api_sync', { job_code: 'sales_order_node' })
  assert('C1 api_sync 分页拉取落库（2 页 10 行）', sync.ok === true && sync.rows_written === 10 && sync.pages === 2, JSON.stringify(sync))
  const q = await tool('api_query', { sql: "SELECT 客户, COUNT(*) AS 订单数, SUM(金额) AS 总金额 FROM api_erp001_sales_order GROUP BY 客户 ORDER BY 总金额 DESC" })
  assert('C2 api_query 聚合查询', q.row_count === 4 && q.rows[0][1] === 3, JSON.stringify(q))
  const t = await tool('api_tables', {})
  const row = (t.items || []).find((x) => x.table === 'api_erp001_sales_order')
  assert('C3 api_tables 看到落库表', row && Number(row.rows) === 10)
  src.close()
}

console.log('== D. 知识库 + 记忆（真实业务文档）==')
{
  const doc = [
    '# 采购管理制度（华北分部）', '',
    '## 1. 供应商对账流程',
    '每月 25 日前，采购员按付款批次导出对账清单，与供应商核对后提交财务复核；',
    '对账差异超过 5% 时须附差异说明，由采购主管签字确认后调整。',
    '', '## 2. 请购审批',
    '单笔金额 5 万元以下由部门经理审批；5-20 万元报采购总监；20 万元以上上总裁办公会。',
    '', '## 3. 库存盘点',
    '原料库每月末盘点，成品库季度盘点；盘盈盘亏 2% 以内记入制造费用。',
  ].join('\n')
  const ing = await tool('kb_ingest', { title: '采购管理制度', file_text: doc, filename: 'procurement.md' })
  assert('D1 kb_ingest 分块直灌', ing.ingested === true && ing.chunk_count >= 1, JSON.stringify(ing))
  const s = await tool('kb_search', { query: '供应商对账流程' })
  assert('D2 kb_search 命中对账流程', s.items.length >= 1 && s.items[0].content.includes('对账'), JSON.stringify(s.items[0] || {}).slice(0, 120))
  await tool('memory_save', { content: '华北销售目标口径：达成率=销售额/月度目标，目标 900 万/月' })
  await tool('memory_save', { content: '供应商对账差异超 5% 需采购主管签字确认' })
  const mr = await tool('memory_recall', { query: '达成率' })
  assert('D3 memory_recall 命中业务口径', mr.results.length >= 1)
}

console.log('== E. 三通道交叉一致性 ==')
{
  const m10 = await fetch(WEB + '/m10/api/v1/gallery?category=all&kind=all', { headers: TOKEN ? { Authorization: 'Bearer ' + TOKEN } : {} })
  const m10Json = await m10.json().catch(() => null)
  const py = await http8010('/gallery?category=all&kind=all')
  const m10Titles = new Set(((m10Json.data || {}).items || []).map((i) => i.title))
  const pyTitles = (py.json.data.items || []).map((i) => i.title)
  assert('E1 宿主同源 /m10 与 Python 8010 同库互见', pyTitles.every((t) => m10Titles.has(t)), 'python=' + pyTitles.length + ' m10=' + m10Titles.size)
  const page = await fetch('http://127.0.0.1:8010/webapp/' + globalThis.__wid)
  const html = await page.text()
  assert('E2 产物页在线（含数据注入脚本）', page.status === 200 && html.includes('/files/data'), page.status)
  const latest = await fetch('http://127.0.0.1:8010/webapp/' + globalThis.__wid + '/latest')
  const lj = await latest.json()
  assert('E3 /latest 水位（数据文件就绪）', lj.data && lj.data.files && lj.data.files.data)
}

child.stdin.end(); child.kill()
console.log(`\n用数据重测: ${pass} passed, ${fail} failed`)
process.exit(fail ? 1 : 0)
