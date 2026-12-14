// 发布域访问层（阶段 1）：与 Python publish_service / main.py 产物页端点逐字段同形。
// 契约基线：server/compat/openapi-python.json（115 端点）+ 运行实例实抓响应。
import { isoZ, fmtMD } from './sqlite.js'
import fsMod from 'node:fs'
import { join as joinPath } from 'node:path'

// 宿主挂载前缀（P0-1/P0-2 现场修复收进仓库，2026-12-12 报告）：同源面挂在
// /m10/* 下，preview_url 与产物页注入的 script/fetch 必须带前缀，否则新标签 404。
// 覆盖：env M10_MOUNT_PREFIX（不写死）。
const M10_MOUNT = process.env.M10_MOUNT_PREFIX ?? '/m10'
const m10Url = (p) => (p ? (String(p).startsWith(M10_MOUNT + '/') ? p : M10_MOUNT + p) : p)

const UNCATEGORIZED = 'none'

function categoryOf(db, categoryId) {
  const c = db.prepare('SELECT id, name, code FROM app_category WHERE id = ?').get(categoryId)
  return c || null
}

// 对齐 publish_service.files_brief：name/kind/provenance/updated_at（无 content）
function filesBrief(db, webappId) {
  let cols
  try {
    cols = db.prepare('PRAGMA table_info(webapp_file)').all()
  } catch { return [] }
  if (!cols.some((c) => c.name === 'provenance')) return []
  const rows = db.prepare(
    'SELECT name, kind, provenance, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ?'
  ).all(webappId)
  return rows.map((r) => ({
    name: r.name,
    kind: r.kind,
    provenance: r.provenance || 'sample',
    updated_at: isoZ(r.updated_at),
  }))
}

// 对齐 publish_service._entry_out 字段全集
function entryOut(db, e) {
  const cat = categoryOf(db, e.category_id)
  // 对齐 _entry_out：kind=agent 时 title 回退 agent 表 name（Agent JOIN）
  let agentName = null
  if ((e.kind == null || e.kind === 'agent') && e.agent_code) {
    const a = db.prepare('SELECT name FROM agent WHERE tenant_id = 1 AND code = ?').get(e.agent_code)
    agentName = a ? a.name : null
  }
  return {
    id: Number(e.id),
    kind: e.kind,
    title: e.display_name || agentName || '',
    description: e.description ?? null,
    category_id: Number(e.category_id),
    category: cat ? cat.name : '未分类',
    category_code: cat ? cat.code : UNCATEGORIZED,
    status: e.publish_status,
    source: e.source,
    webapp_id: e.webapp_id != null ? Number(e.webapp_id) : null,
    agent_code: e.agent_code || null,
    welcome_prompt: e.welcome_prompt ?? null,
    preset_prompts: e.preset_prompts_json ? JSON.parse(e.preset_prompts_json) : [],
    icon_svg: e.icon_svg ?? null,
    sort: Number(e.sort ?? 0),
    published_at: isoZ(e.published_at),
    preview_url: e.webapp_id != null ? m10Url(`/webapp/${e.webapp_id}`) : null,
    data_files: e.webapp_id != null ? filesBrief(db, e.webapp_id) : [],
  }
}


function loadEntry(db, entryId) {
  return db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(entryId)
}

export function entryDetail(db, entryId) {
  const e = loadEntry(db, entryId)
  return e ? entryOut(db, e) : null
}

export function listEntries(db, { kind, category, status, q, page = 1, size = 50 } = {}) {
  const conds = ['tenant_id = 1']
  const params = []
  if (kind) { conds.push('kind = ?'); params.push(kind) }
  if (status) { conds.push('publish_status = ?'); params.push(status) }
  if (q) { conds.push('display_name LIKE ?'); params.push('%' + q + '%') }
  if (category) {
    const cat = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND code = ?').get(category)
    conds.push('category_id = ?'); params.push(cat ? cat.id : -1)
  }
  const total = db.prepare(`SELECT COUNT(*) AS n FROM app_entry WHERE ${conds.join(' AND ')}`).get(...params).n
  const rows = db.prepare(
    `SELECT * FROM app_entry WHERE ${conds.join(' AND ')} ORDER BY sort, id DESC LIMIT ? OFFSET ?`
  ).all(...params, Number(size), (Number(page) - 1) * Number(size))
  return { total: Number(total), page: Number(page), size: Number(size), items: rows.map((r) => entryOut(db, r)) }
}

// 对齐 publish_service.gallery：published 条目 + 分类 chips 计数 + when
export function gallery(db, { category, kind, q } = {}) {
  const catRows = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 ORDER BY sort, id').all()
  const catById = new Map(catRows.map((c) => [Number(c.id), c]))
  const conds = ['tenant_id = 1', "publish_status = 'published'"]
  const params = []
  if (category && category !== 'all') {
    const cat = /^\d+$/.test(String(category)) ? catById.get(Number(category)) : catRows.find((c) => c.code === category)
    conds.push('category_id = ?'); params.push(cat ? cat.id : -1)
  }
  if (kind && kind !== 'all') { conds.push('kind = ?'); params.push(kind) }
  if (q) { conds.push('display_name LIKE ?'); params.push('%' + q + '%') }
  const rows = db.prepare(
    `SELECT * FROM app_entry WHERE ${conds.join(' AND ')} ORDER BY sort, id DESC`
  ).all(...params)
  const counts = {}
  for (const c of catRows) counts[c.code] = 0
  counts[UNCATEGORIZED] = 0
  for (const e of db.prepare('SELECT category_id FROM app_entry WHERE tenant_id = 1 AND publish_status = ?').all('published')) {
    const c = catById.get(Number(e.category_id))
    const key = c ? c.code : UNCATEGORIZED
    counts[key] = (counts[key] || 0) + 1
  }
  const items = rows.map((r) => {
    const out = entryOut(db, r)
    out.when = r.published_at ? fmtMD(out.published_at) : ''
    return out
  })
  return { items, total: items.length, category_counts: counts }
}

// 对齐 /publish-logs（时间倒序）
export function publishLogs(db, { action, actor, page = 1, size = 50 } = {}) {
  const conds = ['1=1']; const params = []
  if (action) { conds.push('action = ?'); params.push(action) }
  if (actor) { conds.push('actor = ?'); params.push(actor) }
  const where = conds.join(' AND ')
  const total = db.prepare(`SELECT COUNT(*) AS n FROM publish_log WHERE ${where}`).get(...params).n
  const rows = db.prepare(
    `SELECT * FROM publish_log WHERE ${where} ORDER BY id DESC LIMIT ? OFFSET ?`
  ).all(...params, Number(size), (Number(page) - 1) * Number(size))
  return {
    total: Number(total),
    items: rows.map((r) => ({
      id: Number(r.id),
      entry_id: r.entry_id != null ? Number(r.entry_id) : null,
      action: r.action,
      actor: r.actor,
      detail: r.detail_json,
      created_at: isoZ(r.created_at),
    })),
  }
}

// 对齐 /sys/categories 读面（category_admin_service.list_categories）：app_category 全量
// （含停用）+ app_entry 条目计数；AI大脑组在前、组内 sort,id。
export function sysCategories(db) {
  const cats = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 ORDER BY sort, id').all()
  const counts = new Map(
    db.prepare('SELECT category_id AS cid, COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 GROUP BY category_id')
      .all().map((r) => [Number(r.cid), Number(r.n)])
  )
  const items = cats.map((c) => ({
    id: Number(c.id),
    code: c.code,
    name: c.name,
    icon_svg: c.icon_svg ?? null,
    sort: Number(c.sort ?? 0),
    group_code: c.group_code ?? null,
    group_id: c.group_id != null ? Number(c.group_id) : null,
    company_id: c.company_id != null ? Number(c.company_id) : null,
    enabled: !!c.enabled,
    entry_count: counts.get(Number(c.id)) || 0,
    group_name: null,
    company_name: null,
  }))
  // AI大脑组在前（ai-brain group_code），其余按 sort,id（SQL 已排）
  items.sort((a, b) => (a.group_code === 'ai-brain' ? 0 : 1) - (b.group_code === 'ai-brain' ? 0 : 1))
  return { items }
}

// 对齐 main.py /webapp/{id}/latest
export function webappLatest(db, webappId) {
  const row = db.prepare('SELECT id, updated_at FROM webapp WHERE tenant_id = 1 AND id = ?').get(webappId)
  if (!row) return null
  const files = {}
  for (const f of filesBrief(db, webappId)) files[f.name] = f.updated_at
  return { id: Number(row.id), updated_at: isoZ(row.updated_at), files }
}

// 对齐 main.py /webapp/{id}：存储 HTML + 服务端合成动态层（data script + 30s 轮询）
export function webappPage(db, webappId) {
  const row = db.prepare('SELECT id, html, updated_at FROM webapp WHERE tenant_id = 1 AND id = ?').get(webappId)
  if (!row) return null
  const latest = webappLatest(db, webappId)
  const ts = (latest && latest.files && latest.files.data) || 'none'
  let inject = ''
  // 平台工具条（2026-12-12：产物页 HTML 另存 + EXCEL 数据导出）——注入在 head 最前，
  // 类名 m10-pub-* 与产物页面隔离；数据来自 M10_DATA_FILES（data 注入脚本之后可用）
  inject += `<style id="m10-pub-tb-style">
#m10-pub-tb{position:fixed;top:10px;right:10px;z-index:2147482000;display:flex;gap:6px;opacity:.45;transition:opacity .2s;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;}
#m10-pub-tb:hover{opacity:1;}
#m10-pub-tb button{height:26px;padding:0 10px;border-radius:8px;border:0.5px solid rgba(0,0,0,.18);background:rgba(255,255,255,.92);color:#1F2329;font-size:12px;cursor:pointer;display:inline-flex;align-items:center;gap:4px;}
#m10-pub-tb button:hover{background:#1F6FEB;color:#fff;border-color:#1F6FEB;}
</style>`
  inject += `<div id="m10-pub-tb" title="${'M10 发布台 · 产物工具'}">
  <button onclick="m10PubSaveHtml()" title="把当前页面（含已渲染内容）另存为 HTML 文件">💾 ${'另存 HTML'}</button>
  <button onclick="m10PubExportXls()" title="把数据快照导出为 Excel 文件（.xls）">📊 ${'导出 Excel'}</button>
</div>
<script>
function m10PubSaveHtml(){
  var html = '<!DOCTYPE html>\\n' + document.documentElement.outerHTML;
  var name = (document.title || 'm10-webapp').replace(/[\\\\/:*?"<>|]/g, '_') + '.html';
  var b = new Blob([html], { type: 'text/html;charset=utf-8' });
  var a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(function(){ try { URL.revokeObjectURL(a.href); } catch(e){} }, 4000);
  return true;
}
function m10PubExportXls(){
  var D = (window.M10_DATA_FILES || {})['data'];
  var raw = D && D.data;
  var rows = null, cols = null;
  if (raw && Array.isArray(raw.rows) && raw.rows.length && Array.isArray(raw.rows[0])) {   // {rows:[[...]]} 二维数组
    rows = raw.rows;
    var tbl = document.querySelector('table');
    var th = tbl ? tbl.querySelectorAll('tr:first-child th, thead th') : [];
    cols = th.length === (rows[0] || []).length ? [].map.call(th, function(x) { return x.textContent; }) : (raw.columns || rows[0].map(function(_, i) { return '列' + (i + 1); }));
  } else if (raw && Array.isArray(raw.rows) && raw.rows.length && (raw.rows[0] instanceof Object)) {   // {rows:[{col:v}]} 对象数组
    rows = raw.rows;
    cols = Object.keys(rows[0]);
  } else if (raw && Array.isArray(raw) && raw.length && (raw[0] instanceof Object) && !(raw[0] instanceof Array)) {
    rows = raw; cols = Object.keys(raw[0]);                    // [{col:v},...] 对象数组
  } else if (raw && !Array.isArray(raw) && (raw instanceof Object)) {
    cols = Object.keys(raw); rows = [cols.map(function(k) { return raw[k]; })];   // 单对象
  } else if (Array.isArray(raw)) { rows = raw.map(function(v) { return [v]; }); cols = ['值']; }
  if (!rows || !rows.length) { alert('没有可导出的数据行（数据快照缺失或为空）'); return false; }
  var escX = function(s) { return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;'); };
  var xml = '<?xml version="1.0" encoding="UTF-8"?><?mso-application progid="Excel.Sheet"?>' +
    '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">' +
    '<Styles><Style ss:ID="h"><Font ss:Bold="1"/></Style></Styles>' +
    '<Worksheet ss:Name="data"><Table>' +
    '<Row>' + cols.map(function(c) { return '<Cell ss:StyleID="h"><Data ss:Type="String">' + escX(c) + '</Data></Cell>'; }).join('') + '</Row>' +
    rows.map(function(r) {
      var cells = (Array.isArray(r)) ? r : cols.map(function(c) { return r[c]; });
      return '<Row>' + cells.map(function(v) {
        var s = (v == null ? '' : String(v));
        var isNum = /^-?\\d+(\\.\\d+)?$/.test(s);
        return '<Cell><Data ss:Type="' + (isNum ? 'Number' : 'String') + '">' + escX(s) + '</Data></Cell>';
      }).join('') + '</Row>';
    }).join('') +
    '</Table></Worksheet></Workbook>';
  var b = new Blob([xml], { type: 'application/vnd.ms-excel;charset=utf-8' });
  var name = (document.title || 'm10-data').replace(/[\\\\/:*?"<>|]/g, '_') + '.xls';
  var a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(function(){ try { URL.revokeObjectURL(a.href); } catch(e){} }, 4000);
  return true;
}
</script>`
  if (ts !== 'none') inject += `<script src="${m10Url(`/webapp/${webappId}/files/data`)}"></script>\n`
  inject += (
    `<script>(function p(){fetch('${m10Url("/webapp/" + webappId)}/latest').then(function(r){return r.json()})` +
    `.then(function(j){var t=((j.data||{}).files||{})["data"]||"none";` +
    `if(t!==_M10_TS_)location.reload();else setTimeout(p,30000)})` +
    `.catch(function(){setTimeout(p,30000)})})();</script>`
  ).replace('_M10_TS_', JSON.stringify(ts))
  let html = row.html || ''
  if (html.includes('</head>')) html = html.replace('</head>', inject + '</head>')
  else html = inject + html
  return html
}

export function webappFile(db, webappId, name) {
  const row = db.prepare(
    'SELECT name, kind, content, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND name = ?'
  ).get(webappId, name)
  if (!row) return null
  return { name: row.name, kind: row.kind, content: row.content, updated_at: isoZ(row.updated_at) }
}

// 对齐 /system-info 六宫格（stats_service.system_info 全字段同形）
export function systemInfo(db, home = '') {
  let sizeMb = 0, tableCount = 0, dsTotal = 0
  try {
    const dbPath = joinPath(home || '.', 'data', 'm10agent.db')
    if (fsMod.existsSync(dbPath)) sizeMb = Math.round(fsMod.statSync(dbPath).size / 1024 / 1024 * 10) / 10
    tableCount = Number(db.prepare("SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").get().n)
    dsTotal = Number(db.prepare('SELECT COUNT(*) AS n FROM datasource WHERE tenant_id = 1').get().n)
  } catch { /* detached db */ }
  return {
    应用库: { value: 'SQLite · WAL', detail: `${joinPath(home || '.', 'data', 'm10agent.db')} · ${sizeMb} MB · ${tableCount} 表 · busy_timeout=5000` },
    版本: { value: '发布台 2.1.77（publisher）', detail: '源 2e83c2e · schema rev 062（发布域对齐）' },
    '嵌入模型': { value: '未就绪（降级关键词）', detail: 'models/bge-m3' },
    'DSH 挂载': { value: 'stdio 由 DSH 宿主拉起', detail: 'serverName=m10 · 17 工具 + resources · timeout=300s' },
    '数据源': { value: `${dsTotal} 个已配置`, detail: '连通状态见数据源页最近测试列' },
    'DPAPI': { value: '当前用户上下文', detail: 'init_db 与服务同为登录账户；换账户需重录口令' },
  }
}
