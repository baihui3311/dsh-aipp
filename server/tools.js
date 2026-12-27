// 17 个 MCP 工具的 Node 实现（阶段 2）。schema 与 Python mcp_stdio TOOLS 逐字对齐；
// 语义对齐口径（现场报告 2026-12-10/11 定稿）：
//   - 发布写路径过守闸：forbidden 拒绝 / prompt 需 confirm=true（缺省拦截）
//   - ds_query：warehouse 直接路由落库查询；缺省选源跳过 status='error'；多方言源 pending
//   - 写审计 publish_log / audit_log / 三处版本回声一致性由库与调用方共同保证
// 暂缓能力（结构化 pending，随阶段 4/5 落地）：doc_read 的 pdf/docx/xlsx 分支、
// report_export 的 xlsx/docx/pptx 分支、多方言 ds_query。
import { createHash } from 'node:crypto'
import { DatabaseSync } from 'node:sqlite'
import { join } from 'node:path'
import { unprotect } from './dpapi.js'
import { connInsecure, withTlsBypass } from './apifetch.js'
import * as kbjs from './kb.js'

// 宿主挂载前缀（P0-1 现场修复收进仓库，2026-12-12 报告）：preview_url 带前缀
const M10_MOUNT = process.env.M10_MOUNT_PREFIX ?? '/m10'
const m10Url = (p) => (p ? (String(p).startsWith(M10_MOUNT + '/') ? p : M10_MOUNT + p) : p)

const PENDING = (what) => { const e = new Error('capability pending (node rollout stage 4/5): ' + what); e.pending = true; throw e }

// ---------------------------------------------------------------------------
// schema（与 Python TOOLS 对齐）
// ---------------------------------------------------------------------------
const S = (props, required) => ({ type: 'object', properties: props, required })

export const TOOLS = [
  { name: 'list_categories', description: '列出发布台全部分类（code/name/条目计数），供发布时匹配目标分类', inputSchema: S({}, []) },
  { name: 'app_publish', description: '发布智能体/小程序/应用/数据大屏到发布台（三写事务：内容+上架+日志）。kind=agent 时传 prompt_preset；其余传 html 或 html_path（大页面推荐路径），可选 data/data_path=数据快照（JSON ≤1MB；页面读 M10_DATA_FILES["data"]={meta:{updatedAt,view,truncated,provenance}, data:<原快照>}，取行用 D.data.rows 二维数组）。写操作过守闸：prompt 档需带 confirm=true 重试', inputSchema: S({
    kind: { type: 'string', enum: ['agent', 'webapp', 'app', 'board'] },
    title: { type: 'string' },
    description: { type: 'string' },
    category_code: { type: 'string', description: '目标分类 code；不匹配落未分类' },
    html: { type: 'string', description: 'kind≠agent 时与 html_path 二选一；单文件 HTML ≤2MB' },
    html_path: { type: 'string', description: '单文件 HTML 的绝对路径（≤2MB；大页面推荐，避免整页塞进工具参数）' },
    prompt_preset: { type: 'array', items: { type: 'string' }, description: 'kind=agent 时的启动提示词列表' },
    welcome_prompt: { type: 'string' },
    icon_svg: { type: 'string' },
    data: { type: 'object', description: '数据快照（JSON 对象/数组，≤1MB）' },
    data_path: { type: 'string', description: '数据快照 JSON 文件的绝对路径（≤1MB；与 data 二选一）' },
    confirm: { type: 'boolean', description: '守闸 prompt 档的确认标记；缺省 false，需确认时工具会报 409 提示重试' },
  }, ['kind', 'title']) },
  { name: 'app_update', description: '更新发布条目（元数据；html/html_path=重发快照；data/data_path=只刷数据快照不动 HTML）', inputSchema: S({
    entry_id: { type: 'integer' },
    title: { type: 'string' }, description: { type: 'string' },
    category_code: { type: 'string' }, icon_svg: { type: 'string' },
    sort: { type: 'integer' }, html: { type: 'string' },
    html_path: { type: 'string', description: '单文件 HTML 绝对路径（≤2MB；与 html 二选一）' },
    data: { type: 'object', description: '数据快照（JSON ≤1MB）' },
    data_path: { type: 'string', description: '数据快照 JSON 文件绝对路径（≤1MB；与 data 二选一）' },
    status: { type: 'string', enum: ['published', 'disabled'] },
    confirm: { type: 'boolean', description: '守闸 prompt 档的确认标记' },
  }, ['entry_id']) },
  { name: 'app_unpublish', description: '下架发布条目（可恢复）', inputSchema: S({ entry_id: { type: 'integer' }, confirm: { type: 'boolean', description: '守闸 prompt 档的确认标记' } }, ['entry_id']) },
  { name: 'app_list', description: '列出发布条目（kind/category/status/q 过滤）', inputSchema: S({
    kind: { type: 'string' }, category: { type: 'string' },
    status: { type: 'string', enum: ['published', 'disabled'] }, q: { type: 'string' },
  }, []) },
  { name: 'kb_search', description: '知识库检索（FTS；模型未就绪自动降级关键词）。base_ids 缺省=全部库', inputSchema: S({
    query: { type: 'string' },
    base_ids: { type: 'array', items: { type: 'integer' } },
    top_k: { type: 'integer', default: 6 },
  }, ['query']) },
  { name: 'kb_ingest', description: '知识库单文档直灌（同步解析入库；file_text+filename 或 base_id 指定）', inputSchema: S({
    title: { type: 'string' }, file_text: { type: 'string' }, filename: { type: 'string', default: 'ingest.md' }, base_id: { type: 'integer' },
  }, ['title', 'file_text']) },
  { name: 'memory_save', description: '保存长期记忆（写入后可被 memory_recall 检索）', inputSchema: S({ content: { type: 'string' } }, ['content']) },
  { name: 'memory_recall', description: '检索长期记忆（关键词降级口径，top5）', inputSchema: S({ query: { type: 'string' }, top_k: { type: 'integer', default: 5 } }, ['query']) },
  { name: 'ds_query', description: '数据源只读 SQL 查询（SELECT only，限 200 行）。datasource 可传 code（warehouse=API 落库表直查）；多方言源（mssql/mysql/pg）待 Node 阶段 5', inputSchema: S({
    datasource: { type: 'string', description: '数据源 code（推荐）或 id 字符串；warehouse=API 落库表' },
    datasource_id: { type: 'integer', description: '数据源 id；缺省=首个可用（非 error）数据源' },
    sql: { type: 'string', description: '只读 SELECT' },
    max_rows: { type: 'integer', default: 200 },
  }, ['sql']) },
  { name: 'ds_views', description: '列出某数据源已注册视图（含列摘要）', inputSchema: S({ datasource_id: { type: 'integer' } }, ['datasource_id']) },
  { name: 'api_tables', description: '列出 API 落库表（warehouse）：表名/行数/列数/最近同步/归属作业与连接', inputSchema: S({ conn_code: { type: 'string', description: '只看某连接 code 的表；缺省全部' } }, []) },
  { name: 'api_sync', description: '立即执行一次 API 同步作业（拉 JSON → 落 warehouse 表），返回行数/耗时/截断标记', inputSchema: S({
    job_code: { type: 'string', description: '作业 code（api_sync_job.code）' },
    job_id: { type: 'integer' },
  }, []) },
  { name: 'api_query', description: 'warehouse 只读 SQL 查询（SELECT only，限 200 行）——API 落库表专用', inputSchema: S({ sql: { type: 'string' }, max_rows: { type: 'integer', default: 200 } }, ['sql']) },
  { name: 'doc_read', description: '本地文档解析读取（md/txt 全量支持；pdf/docx/xlsx 待 Node 阶段 4/5，调用将返回 pending 提示；offset 分页续读）', inputSchema: S({
    path: { type: 'string' }, offset: { type: 'integer', default: 0 }, limit: { type: 'integer', default: 4000, description: '本次返回字符数上限' },
  }, ['path']) },
  { name: 'report_export', description: '表格数据导出为文件（html 全量支持并落盘返回绝对路径；xlsx/docx/pptx 待 Node 阶段 5）', inputSchema: S({
    title: { type: 'string' },
    columns: { type: 'array', items: { type: 'object' } },
    rows: { type: 'array', items: { type: 'array' } },
    fmt: { type: 'string', enum: ['html', 'xlsx', 'docx', 'pptx'], default: 'xlsx' },
  }, ['title', 'columns', 'rows', 'fmt']) },
  { name: 'guard_check', description: '写操作守闸预查（forbidden>prompt>allow 规则判定，数据面写闸）', inputSchema: S({
    scene_code: { type: 'string', default: 'chat' },
    action: { type: 'string', description: 'create/update/delete/query 等' },
    table_name: { type: 'string', description: "目标表或资源，'*' 通配规则可命中" },
  }, ['action', 'table_name']) },
]

// ---------------------------------------------------------------------------
// guard（对齐 command_policy.decide + publish_service._guard_write）
// ---------------------------------------------------------------------------
export function guardDecide(db, { scene_code = 'chat', action, table }) {
  const rules = db.prepare(
    'SELECT action, table_name, decision, source, scope FROM command_policy_rule WHERE tenant_id = 1 AND scene_code = ?'
  ).all(scene_code)
  const matched = rules.filter((r) => (r.action === '*' || r.action === action) && (r.table_name === '*' || r.table_name === table))
  const explicit = matched.filter((r) => r.source === 'approved' || r.source === 'manual')
  const pool = explicit.length ? explicit : matched
  const rank = { forbidden: 0, prompt: 1, allow: 2 }
  let best = null
  for (const r of pool) {
    if (r.decision in rank && (best === null || rank[r.decision] < best)) best = rank[r.decision]
  }
  return best === null ? 'prompt' : ({ 0: 'forbidden', 1: 'prompt', 2: 'allow' })[best]
}

function guardWrite(db, action, confirm) {
  const decision = guardDecide(db, { action, table: 'app_entry' })
  if (decision === 'forbidden') {
    const e = new Error(`该操作被守闸规则禁止（${action} app_entry）`); e.code = 40301; e.http = 403; throw e
  }
  if (decision === 'prompt' && !confirm) {
    // P3-1：文案明确「用户已明确要求发布时可直接 confirm=true」；结构化 retry_with 供调用方自动重试
    const e = new Error('该操作需用户确认（守闸 prompt 档）：用户已明确要求发布时，带 confirm=true 重试；否则请到发布台界面人工执行')
    e.code = 40904; e.http = 409; e.detail = { retry_with: { confirm: true } }; throw e
  }
}

// ---------------------------------------------------------------------------
// 发布域（对齐 publish_service）
// ---------------------------------------------------------------------------
const DATA_MAX_BYTES = 1_000_000
const HTML_MAX_BYTES = 2_000_000
const KINDS = ['agent', 'webapp', 'app', 'board']

function resolveCategory(db, categoryCode) {
  if (categoryCode) {
    let row = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND code = ?').get(categoryCode)
    if (!row) row = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND name LIKE ?').get('%' + categoryCode + '%')
    if (row) return Number(row.id)
    // P3-2：传入的 code 匹配不到 → 明确 400（拼错静默落「未分类」难以发现）。
    // 未传 category_code（undefined/null）仍走未分类回退。
    const cands = db.prepare('SELECT code, name FROM app_category WHERE tenant_id = 1 AND enabled = 1 ORDER BY sort, id LIMIT 8').all()
    const e = new Error(`分类 ${categoryCode} 不存在（传 code 或完整名称；未传此参数才是落「未分类」）。近似候选：${cands.map((c) => c.code).join(', ')}`)
    e.http = 400; throw e
  }
  let fb = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND code = ?').get('none')
  if (!fb) {
    db.prepare("INSERT INTO app_category (tenant_id, code, name, icon_svg, sort, enabled) VALUES (1, 'none', '未分类', '', 999, 1)").run()
    fb = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND code = ?').get('none')
  }
  return Number(fb.id)
}

function renderAdhocDataFile(data, updatedAt, viewName = 'adhoc', provenance = 'sample') {
  const payload = { meta: { updatedAt, updatedAt, view: viewName, truncated: false, provenance }, data }
  const body = JSON.stringify(payload).replace(/</g, '<\\/')
  return 'window.M10_DATA_FILES = window.M10_DATA_FILES || {};\nwindow.M10_DATA_FILES["data"] = ' + body + ';\n'
}

function upsertWebappFile(db, webappId, name, content, provenance) {
  const row = db.prepare('SELECT id FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND name = ?').get(webappId, name)
  const now = new Date().toISOString().slice(0, 19).replace('T', ' ')
  if (!row) {
    db.prepare('INSERT INTO webapp_file (tenant_id, webapp_id, name, kind, content, updated_at, provenance) VALUES (1, ?, ?, ?, ?, ?, ?)')
      .run(webappId, name, 'data', content, now, provenance)
  } else {
    db.prepare('UPDATE webapp_file SET content = ?, updated_at = ?, provenance = ? WHERE id = ?').run(content, now, provenance, row.id)
  }
  db.prepare('UPDATE webapp SET updated_at = ? WHERE id = ?').run(now, webappId)
}

function writeDataSnapshot(db, webappId, data, provenance = 'sample') {
  const now = new Date().toISOString().replace(/\.\d+Z$/, 'Z')
  let content
  try { content = renderAdhocDataFile(data, now, 'adhoc', provenance) } catch (e) { const err = new Error('data 不可 JSON 序列化：' + e.message); err.http = 400; throw err }
  if (Buffer.byteLength(content, 'utf8') > DATA_MAX_BYTES) { const err = new Error(`data 序列化后超 ${DATA_MAX_BYTES / 1000}KB 上限`); err.http = 400; throw err }
  upsertWebappFile(db, webappId, 'data', content, provenance)
  return now
}

function writeAudit(db, action, target, detail, ip = null) {
  db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json, ip) VALUES (1, 1, ?, ?, ?, ?)')
    .run(action, target, detail == null ? null : JSON.stringify(detail), ip)
}

function publishLog(db, entryId, action, actor, detail) {
  // 真实库列集与模型不同步（075 建表无 tenant_id 等）——动态列探测写入
  const cols = new Set(db.prepare('PRAGMA table_info(publish_log)').all().map((c) => c.name))
  const names = ['entry_id', 'action', 'actor', 'detail_json'].filter((c) => cols.has(c))
  const vals = { entry_id: entryId, action, actor, detail_json: JSON.stringify(detail) }
  db.prepare(`INSERT INTO publish_log (${names.map((n) => '"' + n + '"').join(', ')}) VALUES (${names.map(() => '?').join(', ')})`)
    .run(...names.map((n) => vals[n]))
  // OP-3 webhook 通知（fire-and-forget）：配置 sys_config(notify.webhook)=POST URL 后，
  // 每条发布事件实时外发；失败静默（通知不阻塞主流程）
  try {
    const hook = db.prepare("SELECT cfg_value FROM sys_config WHERE tenant_id = 1 AND group_code = 'notify' AND cfg_key = 'webhook'").get()
    if (hook && hook.cfg_value) {
      fetch(String(hook.cfg_value), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: 'm10-publisher', event: action, entry_id: entryId, actor, detail, at: new Date().toISOString() }),
        signal: AbortSignal.timeout(5000),
      }).catch(() => {})
    }
  } catch { /* 通知失败不影响主流程 */ }
}

function entryOut(db, e) {
  const cat = db.prepare('SELECT name, code FROM app_category WHERE id = ?').get(e.category_id) || null
  // P2-5：kind 缺省（种子行）与 agent 都回退 agent 表名——与 store.js 同口径
  let agentName = null
  if ((e.kind == null || e.kind === 'agent') && e.agent_code) {
    const a = db.prepare('SELECT name FROM agent WHERE tenant_id = 1 AND code = ?').get(e.agent_code)
    agentName = a ? a.name : null
  }
  let dataFiles = []
  if (e.webapp_id != null) {
    const hasProv = db.prepare('PRAGMA table_info(webapp_file)').all().some((c) => c.name === 'provenance')
    const rows = hasProv
      ? db.prepare('SELECT name, kind, provenance, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ?').all(e.webapp_id)
      : db.prepare('SELECT name, kind, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ?').all(e.webapp_id)
    dataFiles = rows.map((r) => ({ name: r.name, kind: r.kind, provenance: r.provenance || 'sample', updated_at: isoOf(r.updated_at) }))
  }
  return {
    id: Number(e.id), kind: e.kind, title: e.display_name || agentName || '', description: e.description ?? null,
    category_id: Number(e.category_id), category: cat ? cat.name : '未分类', category_code: cat ? cat.code : 'none',
    status: e.publish_status, source: e.source,
    webapp_id: e.webapp_id != null ? Number(e.webapp_id) : null, agent_code: e.agent_code || null,
    welcome_prompt: e.welcome_prompt ?? null,
    preset_prompts: e.preset_prompts_json ? JSON.parse(e.preset_prompts_json) : [],
    icon_svg: e.icon_svg ?? null, sort: Number(e.sort ?? 0), published_at: isoOf(e.published_at),
    preview_url: e.webapp_id != null ? m10Url(`/webapp/${e.webapp_id}`) : null, data_files: dataFiles,
  }
}

function isoOf(v) {
  if (v == null) return null
  const s = String(v).replace(' ', 'T')
  return (/[Zz]|[+-]\d{2}:?\d{2}$/.test(s) ? s : s + 'Z')
}

function nextWebapp(db, { title, description, html }) {
  db.prepare('INSERT INTO webapp (tenant_id, title, description, source_agent_code, source_artifact_id, html, created_by) VALUES (1, ?, ?, NULL, NULL, ?, 1)')
    .run(String(title).slice(0, 200) || '未命名网页', (description || '').trim().slice(0, 500) || null, html)
  return Number(db.prepare('SELECT id FROM webapp ORDER BY id DESC LIMIT 1').get().id)
}

function resolveHtml(html, htmlPath, fsMod) {
  if (html != null && htmlPath) { const e = new Error('html 与 html_path 二选一'); e.http = 400; throw e }
  if (htmlPath) {
    if (!(fsMod.isAbsolute && fsMod.isAbsolute(htmlPath)) && !/^[A-Za-z]:[\\/]/.test(htmlPath)) { const e = new Error('html_path 须为绝对路径'); e.http = 400; throw e }
    if (!fsMod.existsSync(htmlPath)) { const e = new Error('html_path 文件不存在：' + htmlPath); e.http = 400; throw e }
    const raw = fsMod.readFileSync(htmlPath)
    if (raw.length > HTML_MAX_BYTES) { const e = new Error(`HTML 超过 ${HTML_MAX_BYTES / 1_000_000}MB 上限（${raw.length} 字节）`); e.http = 400; throw e }
    html = raw.toString('utf8')
    const head = html.replace(/^[\uFEFF \t\r\n]+/, '').toLowerCase()
    if (!(head.startsWith('<!doctype') || head.startsWith('<html'))) { const e = new Error('html_path 文件须是完整单文件 HTML（<!DOCTYPE 或 <html 开头）'); e.http = 400; throw e }
  } else if (html != null) {
    if (Buffer.byteLength(html, 'utf8') > HTML_MAX_BYTES) { const e = new Error(`HTML 超过 ${HTML_MAX_BYTES / 1_000_000}MB 上限`); e.http = 400; throw e }
  }
  return html
}

function resolveData(data, dataPath, fsMod) {
  if (data != null && dataPath) { const e = new Error('data 与 data_path 二选一'); e.http = 400; throw e }
  if (dataPath) {
    if (!/^[A-Za-z]:[\\/]/.test(dataPath) && !dataPath.startsWith('/')) { const e = new Error('data_path 须为绝对路径'); e.http = 400; throw e }
    if (!fsMod.existsSync(dataPath)) { const e = new Error('data_path 文件不存在：' + dataPath); e.http = 400; throw e }
    const st = fsMod.statSync(dataPath)
    if (st.size > DATA_MAX_BYTES) { const e = new Error(`data 文件超过 ${DATA_MAX_BYTES / 1000}KB 上限`); e.http = 400; throw e }
    // P2-2：Windows PowerShell 5 Set-Content 默认写 UTF-8 BOM——解析前剥除
    try { data = JSON.parse(fsMod.readFileSync(dataPath, 'utf8').replace(/^\uFEFF/, '')) } catch (e2) { const err = new Error('data_path 不是合法 JSON：' + e2.message); err.http = 400; throw err }
  }
  return data
}

// ---------------------------------------------------------------------------
// 工具实现表（db: DatabaseSync；fs: node:fs 模块）
// ---------------------------------------------------------------------------
export function implement(db, fsMod, opts = {}) {
  const ACTOR = opts.actor || 'dsh'
  const CONFIRM_DEFAULT = !!opts.confirmDefault
  const home = opts.home || ''

  function listCategories() {
    const cats = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 ORDER BY sort, id').all()
    const counts = new Map(db.prepare('SELECT category_id AS cid, COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 GROUP BY category_id').all().map((r) => [Number(r.cid), Number(r.n)]))
    return { categories: cats.map((c) => ({ code: c.code, name: c.name, count: counts.get(Number(c.id)) || 0 })) }
  }

  function appPublish(args) {
    const kind = String(args.kind || '').toLowerCase()
    if (!KINDS.includes(kind)) { const e = new Error(`kind 仅支持 ${KINDS.join('/')}`); e.http = 400; throw e }
    const title = String(args.title || '').trim()
    if (!title) { const e = new Error('title 必填'); e.http = 400; throw e }
    if (kind === 'agent' && (args.html != null || args.html_path != null || args.data != null || args.data_path != null)) {
      const e = new Error('kind=agent 不支持 html/data：智能体请用 welcome_prompt / prompt_preset；页面类请用 webapp/app/board（P2-3）')
      e.http = 400; throw e
    }
    const html = resolveHtml(args.html ?? null, args.html_path ?? null, fsMod)
    const data = resolveData(args.data ?? null, args.data_path ?? null, fsMod)
    guardWrite(db, 'create', args.confirm != null ? !!args.confirm : CONFIRM_DEFAULT)
    const categoryId = resolveCategory(db, args.category_code)
    const now = new Date().toISOString()
    let webappId = null, agentCode = null
    if (kind === 'agent') {
      const code = 'dsh-' + createHash('sha1').update(title, 'utf8').digest('hex').slice(0, 8)
      let row = db.prepare('SELECT id FROM agent WHERE tenant_id = 1 AND code = ?').get(code)
      if (!row) {
        const persona = (args.welcome_prompt || `You are the [${title}] agent.`) +
          (args.prompt_preset && args.prompt_preset.length ? '\n\n' + args.prompt_preset.map((p) => '- ' + p).join('\n') : '')
        db.prepare('INSERT INTO agent (tenant_id, code, name, category_code, system_prompt, welcome_prompt, status, created_by) VALUES (1, ?, ?, ?, ?, ?, ?, 1)')
          .run(code, title, args.category_code ?? null, persona, args.welcome_prompt || null, 'published')
      } else {
        db.prepare('UPDATE agent SET name = ?, status = ? WHERE id = ?').run(title, 'published', row.id)
      }
      agentCode = code
      // P1-2：同名智能体同分类重复发布 → 友好 409（原生 UNIQUE 约束错误对调用方无指引）
      const dup = db.prepare('SELECT id FROM app_entry WHERE tenant_id = 1 AND category_id = ? AND agent_code = ?').get(categoryId, agentCode)
      if (dup) {
        const e = new Error(`同名智能体已存在于该分类（条目 #${dup.id}）：请改用 app_update(entry_id=${dup.id}) 更新，或修改标题`)
        e.http = 409; e.code = 40901; throw e
      }
    } else {
      if (!(html || '').trim()) { const e = new Error('kind=webapp/app/board 须提供 html'); e.http = 400; throw e }
      webappId = nextWebapp(db, { title, description: args.description, html })
      agentCode = `webapp-${webappId}`
      if (data != null) writeDataSnapshot(db, webappId, data)
    }
    db.prepare(`INSERT INTO app_entry (tenant_id, category_id, agent_code, publish_status, published_at, display_name, icon_svg, welcome_prompt, preset_prompts_json, kind, webapp_id, source, description)
      VALUES (1, ?, ?, 'published', ?, ?, ?, ?, ?, ?, ?, ?, ?)`)
      .run(categoryId, agentCode, now, title, args.icon_svg ?? null, args.welcome_prompt ?? null,
        args.prompt_preset ? JSON.stringify(args.prompt_preset) : null, kind, webappId,
        'dsh-session', args.description ?? null)
    const entryId = Number(db.prepare('SELECT id FROM app_entry ORDER BY id DESC LIMIT 1').get().id)
    publishLog(db, entryId, 'publish', ACTOR, { kind, category: args.category_code ?? null, title })
    writeAudit(db, 'publish.publish', `app:${entryId}`, { kind, title })
    // P3-3：发布回执带产物自检（页内渲染一次，不发网络请求）
    const pageHtml = webappId != null ? db.prepare('SELECT html FROM webapp WHERE id = ?').get(webappId)?.html || '' : ''
    const injectOk = webappId != null ? pageHtml.includes('/files/data') : null
    return { published: true, entry: entryOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(entryId)), gallery_url: M10_MOUNT + '/', hint: '已在发布台画廊可见；可在 DSH 会话继续用 app_list/app_update 维护',
      page_bytes: webappId != null ? Buffer.byteLength(pageHtml, 'utf8') : null,
      data_bytes: webappId != null && data != null ? Buffer.byteLength(JSON.stringify({ meta: {}, data }), 'utf8') : null,
      inject_ok: injectOk }
  }

  function appUpdate(args) {
    const e0 = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(args.entry_id))
    if (!e0) { const e = new Error('发布条目不存在'); e.http = 404; throw e }
    const html = resolveHtml(args.html ?? null, args.html_path ?? null, fsMod)
    const data = resolveData(args.data ?? null, args.data_path ?? null, fsMod)
    guardWrite(db, 'update', args.confirm != null ? !!args.confirm : CONFIRM_DEFAULT)
    const changes = {}
    if (args.title != null) {
      db.prepare('UPDATE app_entry SET display_name = ? WHERE id = ?').run(String(args.title).slice(0, 100), e0.id)
      changes.title = String(args.title).slice(0, 100)
      if (e0.agent_code && !e0.agent_code.startsWith('webapp-')) db.prepare('UPDATE agent SET name = ? WHERE code = ?').run(changes.title, e0.agent_code)
    }
    if (args.description != null) db.prepare('UPDATE app_entry SET description = ? WHERE id = ?').run(args.description, e0.id)
    if (args.category_code != null) {
      const cid = resolveCategory(db, args.category_code)
      db.prepare('UPDATE app_entry SET category_id = ? WHERE id = ?').run(cid, e0.id)
      // P2-4：同步 agent.category_code（双真相源对齐）
      if (e0.agent_code && !String(e0.agent_code).startsWith('webapp-')) {
        db.prepare('UPDATE agent SET category_code = ? WHERE tenant_id = 1 AND code = ?').run(args.category_code, e0.agent_code)
      }
      changes.category = args.category_code
    }
    if (args.icon_svg != null) db.prepare('UPDATE app_entry SET icon_svg = ? WHERE id = ?').run(args.icon_svg, e0.id)
    if (args.sort != null) db.prepare('UPDATE app_entry SET sort = ? WHERE id = ?').run(Number(args.sort), e0.id)
    if (args.status === 'disabled' || args.status === 'offline') { db.prepare("UPDATE app_entry SET publish_status = 'offline' WHERE id = ?").run(e0.id); changes.status = 'offline' }
    else if (args.status === 'published') { db.prepare("UPDATE app_entry SET publish_status = 'published' WHERE id = ?").run(e0.id); changes.status = 'published' }
    if (html != null && e0.webapp_id != null) {
      db.prepare('UPDATE webapp SET html = ?, updated_at = ? WHERE id = ?').run(html, new Date().toISOString().slice(0, 19).replace('T', ' '), e0.webapp_id)
      changes.html = '重新发布快照'
    } else if (html != null && e0.webapp_id == null) {
      // P2-3：agent 条目无网页产物，html 更新静默丢弃 → 明确 400
      const e = new Error('该条目没有网页产物（kind=agent），不支持 html/html_path 更新')
      e.http = 400; throw e
    }
    if (data != null) {
      if (e0.webapp_id == null) { const e = new Error('kind=agent 无数据快照（data 仅适用于 webapp/app/board）'); e.http = 400; throw e }
      writeDataSnapshot(db, e0.webapp_id, data)
      changes.data = '更新数据快照'
    }
    db.prepare('UPDATE app_entry SET updated_at = ? WHERE id = ?').run(new Date().toISOString().slice(0, 19).replace('T', ' '), e0.id)
    if (Object.keys(changes).length) {
      publishLog(db, e0.id, args.status === 'disabled' ? 'unpublish' : 'update', ACTOR, changes)
      writeAudit(db, 'publish.update', `app:${e0.id}`, changes)
    }
    return entryOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(e0.id))
  }

  function appRepublish(args) {
    const e0 = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(args.entry_id))
    if (!e0) { const e = new Error('发布条目不存在'); e.http = 404; throw e }
    guardWrite(db, 'update', true)
    db.prepare("UPDATE app_entry SET publish_status = 'published', updated_at = ? WHERE id = ?").run(new Date().toISOString().slice(0, 19).replace('T', ' '), e0.id)
    publishLog(db, e0.id, 'update', ACTOR, { status: 'published' })
    return entryOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(e0.id))
  }

  function appDelete(args) {
    const e0 = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(args.entry_id))
    if (!e0) { const e = new Error('发布条目不存在'); e.http = 404; throw e }
    db.prepare('DELETE FROM app_entry WHERE id = ?').run(e0.id)
    publishLog(db, e0.id, 'delete', ACTOR, { title: e0.display_name })
    return { id: e0.id, deleted: true }
  }

  function appUnpublish(args) {
    const e0 = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(args.entry_id))
    if (!e0) { const e = new Error('发布条目不存在'); e.http = 404; throw e }
    guardWrite(db, 'update', args.confirm != null ? !!args.confirm : CONFIRM_DEFAULT)
    db.prepare("UPDATE app_entry SET publish_status = 'offline', updated_at = ? WHERE id = ?").run(new Date().toISOString().slice(0, 19).replace('T', ' '), e0.id)
    publishLog(db, e0.id, 'unpublish', ACTOR, {})
    return { ok: true, id: e0.id, status: 'offline' }
  }

  function appList(args) {
    const conds = ['tenant_id = 1']; const params = []
    if (args.kind) { conds.push('kind = ?'); params.push(args.kind) }
    if (args.status) { conds.push('publish_status = ?'); params.push(args.status) }
    if (args.q) { conds.push('(display_name LIKE ? OR agent_code IN (SELECT code FROM agent WHERE tenant_id = 1 AND name LIKE ?))'); params.push('%' + args.q + '%', '%' + args.q + '%') }
    if (args.category) {
      const cat = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND code = ?').get(args.category)
      conds.push('category_id = ?'); params.push(cat ? cat.id : -1)
    }
    const rows = db.prepare(`SELECT * FROM app_entry WHERE ${conds.join(' AND ')} ORDER BY sort, id DESC LIMIT 50 OFFSET 0`).all(...params)
    return { total: rows.length, items: rows.map((r) => entryOut(db, r)) }
  }

  function warehouseQuery(sql, maxRows = 200) {
    const stmt = String(sql || '').trim().replace(/;$/, '')
    const low = stmt.toLowerCase()
    if (!low.startsWith('select')) { const e = new Error('仅允许 SELECT 查询'); e.http = 400; throw e }
    if (['pragma', 'attach', 'detach', 'insert', 'update', 'delete', 'drop', 'alter'].some((w) => low.includes(w))) { const e = new Error('warehouse 查询面只读，禁止写与库结构语句'); e.http = 400; throw e }
    const limit = Math.max(1, Math.min(Number(maxRows || 200), 2000))
    const wh = join(home, 'data', 'm10warehouse.db')
    // 对齐 Python：warehouse 文件缺失时 sqlite 自动建空库继续（SELECT 1 等仍可查）
    const w = new DatabaseSync(wh)
    try {
      const res = w.prepare(`SELECT * FROM (${stmt}) LIMIT ${limit}`)
      const cols = res.columns().map((c) => c.name)
      const rows = res.all().map((r) => Object.values(r))
      return { columns: cols, rows, row_count: rows.length, source: 'warehouse' }
    } finally { w.close() }
  }

  function apiTables(args) {
    // P1-1（2026-12-12 报告）：按工具描述补齐 job_code/列/同步状态；conn_code 过滤生效
    const connCode = String(args.conn_code || '').trim()
    const wh = join(home, 'data', 'm10warehouse.db')
    const items = []
    if (fsMod.existsSync(wh)) {
      const w = new DatabaseSync(wh, { readOnly: true })
      try {
        const tabs = w.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").all().map((r) => r.name)
        const jobs = db.prepare('SELECT id, code, target_table, datasource_id, last_run_at, last_status, last_rows FROM api_sync_job WHERE tenant_id = 1').all()
        for (const t of tabs) {
          const n = w.prepare(`SELECT COUNT(*) AS n FROM "${t.replace(/"/g, '""')}"`).get().n
          const cols = w.prepare(`PRAGMA table_info("${t.replace(/"/g, '""')}")`).all().map((c) => c.name)
          const job = jobs.find((j) => j.target_table === t) || null
          const ds = job && job.datasource_id != null
            ? db.prepare('SELECT code, name FROM datasource WHERE tenant_id = 1 AND id = ?').get(job.datasource_id)
            : null
          if (connCode && (!ds || ds.code !== connCode)) continue
          items.push({
            table: t, rows: Number(n), columns: cols.filter((c) => !c.startsWith('_m10_')).length,
            job_id: job ? Number(job.id) : null, job_code: job ? job.code : null,
            datasource_code: ds ? ds.code : null, conn_name: ds ? ds.name : null,
            last_run_at: job ? isoOf(job.last_run_at) : null,
            last_status: job ? job.last_status : null, last_rows: job ? job.last_rows : null,
          })
        }
      } finally { w.close() }
    }
    return { items, row_total: items.reduce((a, b) => a + b.rows, 0),
      hint: 'api_query(sql) 查数；api_sync(job_code=<上表 job_code>) 现场刷新' }
  }

  async function dsQuery(args) {
    const sql = String(args.sql || '').trim()
    if (!sql.toLowerCase().startsWith('select')) { const e = new Error('ds_query 仅允许 SELECT（写操作走应用发布/guard 流程）'); e.http = 400; throw e }
    const ref = String(args.datasource || '').trim()
    if (ref.toLowerCase() === 'warehouse') {
      const out = warehouseQuery(sql, Number(args.max_rows || 200))
      return { columns: out.columns, rows: out.rows, row_count: out.row_count, datasource: '本地数据仓库（API 落库）', datasource_code: 'warehouse' }
    }
    // 多方言源：Node 阶段 5 前 pending；sqlite 源可真查
    let ds = null
    if (ref) {
      ds = /^\d+$/.test(ref)
        ? db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(ref))
        : db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND code = ?').get(ref)
      if (!ds) { const e = new Error(`数据源 ${ref} 不存在：可用 api_tables 看 API 落库表，或在发布台『数据源』页确认 code`); e.http = 400; throw e }
    } else if (args.datasource_id != null) {
      ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(args.datasource_id))
    } else {
      ds = db.prepare("SELECT * FROM datasource WHERE tenant_id = 1 AND status != 'error' ORDER BY id").get()
    }
    if (!ds) {
      const e = new Error('没有可用数据源（其余数据源均不可达：本机可能未安装 SQL Server ODBC 驱动，请安装 msodbcsql17/18 后到发布台『数据源』页重新测试）；API 落库数据请用 api_tables / api_query 查询'); e.http = 400; throw e
    }
    if (ds.type === 'api') { const e = new Error(`数据源 ${ds.code} 是 API 连接（无 SQL 面）：查落库数据请用 api_query 或 warehouse 数据源`); e.http = 400; throw e }
    if (ds.type !== 'sqlite' && ds.type !== 'api') {
      // 阶段 5：多方言取数（tedious/mysql2/postgres 纯 JS，随包分发）
      const out = await (await import('./dialects.js')).queryDialect(ds, sql, Number(args.max_rows || 200))
      return { columns: out.columns, rows: out.rows, row_count: out.rows.length, datasource: ds.name, datasource_code: ds.code }
    }
    const out = warehouseQuery(sql, Number(args.max_rows || 200))
    return { columns: out.columns, rows: out.rows, row_count: out.row_count, datasource: ds.name, datasource_code: ds.code }
  }

  function dsViews(args) {
    const rows = db.prepare("SELECT id, view_name, display_name, status FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ? AND status = 'active'").all(Number(args.datasource_id))
    return { views: rows.map((v) => ({ id: Number(v.id), name: v.view_name, display: v.display_name, status: v.status })) }
  }

  async function apiSync(args) {
    let job = null
    if (args.job_id != null) job = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND id = ?').get(Number(args.job_id))
    else if (args.job_code) job = db.prepare('SELECT * FROM api_sync_job WHERE tenant_id = 1 AND code = ?').get(String(args.job_code).trim())
    if (!job) { const e = new Error('作业不存在：用 api_tables 看 job_code'); e.http = 404; throw e }
    const ds = db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(job.datasource_id))
    if (!ds) { const e = new Error('所属连接不存在'); e.http = 404; throw e }

    const started = Date.now()
    const base = String(ds.host || '').replace(/\/$/, '')
    const headers = {}
    let insecureFlag = false
    if (ds.auth_type === 'bearer' || ds.auth_type === 'basic') {
      const plain = unprotect(Buffer.from(ds.conn_json_encrypted, 'base64')).toString('utf8')
      const conn = JSON.parse(plain)
      if (ds.auth_type === 'bearer') { const tk = String(conn.password || ''); if (tk) headers.Authorization = 'Bearer ' + tk }
      else { const cred = Buffer.from((conn.username || '') + ':' + (conn.password || '')).toString('base64'); headers.Authorization = 'Basic ' + cred }
      insecureFlag = !!conn.insecure
    } else if (ds.conn_json_encrypted) {
      insecureFlag = connInsecure(ds) // none 认证也可勾选自签证书不校验（0.1.50）
    }

    const capRows = Math.max(1, Math.min(Number(job.max_rows || 50000), 50000))
    const pageParam = JSON.parse(job.page_param_json || '{}')
    const query = JSON.parse(job.query_json || '{}')
    const mode = job.page_mode || 'none'
    const method = String(job.method || 'GET').toUpperCase()
    let bodyTpl = null
    if (job.body_json) { try { bodyTpl = typeof job.body_json === 'string' ? JSON.parse(job.body_json) : job.body_json } catch { bodyTpl = null } }
    const rowsPath = job.rows_path || ''
    const pageSize = Number(pageParam.size || 500)
    const rows = []
    let pages = 0, httpStatus = null, truncated = false
    const pullRows = async () => {
    while (true) {
      pages += 1
      const page = pages
      const params = new URLSearchParams()
      for (const [k, v] of Object.entries(query)) params.set(k, String(v))
      if (mode === 'page') { params.set(String(pageParam.page_param || 'pageIndex'), String(page)); params.set(String(pageParam.size_param || 'pageSize'), String(pageSize)) }
      const path = String(job.path || '').replace(/^\/+/, '')
      const url = base + '/' + path + (params.toString() ? '?' + params.toString() : '')
      let resp, payload
      try {
        resp = await fetch(url, {
          method,
          headers,
          body: method !== 'GET' && bodyTpl ? JSON.stringify(bodyTpl) : undefined,
          signal: AbortSignal.timeout(15000),
        })
        httpStatus = resp.status
        payload = await resp.json()
      } catch (e) {
        const err = new Error('网络不可达：' + (e && e.message || e)); err.http = 502; throw err
      }
      if (httpStatus === 401 || httpStatus === 403) { const e = new Error('认证不通过（HTTP ' + httpStatus + '）'); e.http = 502; throw e }
      if (httpStatus >= 500) { const e = new Error('服务端拒绝（HTTP ' + httpStatus + '）'); e.http = 502; throw e }
      if (httpStatus >= 400) { const e = new Error('请求失败（HTTP ' + httpStatus + '）：' + JSON.stringify(payload).slice(0, 150)); e.http = 502; throw e }
      // rows_path 点路径定位；取不到必须报错——「接口换了信封」不能被误读成「源没数据」
      let batch = payload
      if (rowsPath) {
        for (const part of rowsPath.split('.')) {
          if (batch && typeof batch === 'object' && part in batch) batch = batch[part]
          else { const e = new Error(`rows_path 未命中：${rowsPath} 缺 ${part}（响应信封键：${Object.keys(payload).join(',').slice(0, 80)}）`); e.http = 502; throw e }
        }
      }
      if (!Array.isArray(batch)) { const e = new Error('rows_path 命中的不是数组'); e.http = 502; throw e }
      rows.push(...batch)
      if (rows.length >= capRows) { truncated = true; rows.length = capRows; break }
      if (!batch.length || (mode !== 'none' && batch.length < pageSize)) break
      if (mode === 'none') break
    }
    }
    await withTlsBypass(insecureFlag, pullRows)

    // 落库：warehouse REPLACE + 列推断 + _m10_ 三列（对齐 landing 语义）
    const whPath = join(home, 'data', 'm10warehouse.db')
    fsMod.mkdirSync(join(home, 'data'), { recursive: true })
    const wh = new DatabaseSync(whPath)
    try {
      const t = String(job.target_table)
      const keys = new Set()
      for (const r of rows.slice(0, 50)) if (r && typeof r === 'object') Object.keys(r).forEach((k) => keys.add(k))
      const colList = [...keys]
      if (!colList.length && rows.length) { const e = new Error('行集不是对象数组，无法推断列'); e.http = 502; throw e }
      const exists = wh.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name = ?").get(t)
      const now = new Date().toISOString().slice(0, 19).replace('T', ' ')
      const runId = String(Date.now())
      if (!exists) {
        const defs = colList.map((c) => '"' + c + '" TEXT').join(', ')
        wh.exec(`CREATE TABLE IF NOT EXISTS "${t}" (${defs ? defs + ', ' : ''}"_m10_synced_at" TEXT, "_m10_run_id" TEXT, "_m10_hash" TEXT)`)
      } else {
        const have = new Set(wh.prepare(`PRAGMA table_info("${t}")`).all().map((c) => c.name))
        for (const c of colList) if (!have.has(c)) wh.exec(`ALTER TABLE "${t}" ADD COLUMN "${c}" TEXT`)
        for (const c of ['_m10_synced_at', '_m10_run_id', '_m10_hash']) if (!have.has(c)) wh.exec(`ALTER TABLE "${t}" ADD COLUMN "${c}" TEXT`)
      }
      wh.exec(`DELETE FROM "${t}"`)
      const allCols = colList.concat(['_m10_synced_at', '_m10_run_id', '_m10_hash'])
      const ins = wh.prepare(`INSERT INTO "${t}" (${allCols.map((c) => '"' + c + '"').join(', ')}) VALUES (${allCols.map(() => '?').join(', ')})`)
      for (const r of rows) {
        const vals = colList.map((c) => (r && typeof r === 'object' && r[c] != null ? String(r[c]) : null))
        const hash = createHash('sha1').update(JSON.stringify(r)).digest('hex')
        ins.run(...vals, now, runId, hash)
      }
      // 作业状态/运行历史在主库（m10agent.db），warehouse 只承载落库数据表
      db.prepare('UPDATE api_sync_job SET last_run_at = ?, last_status = ?, last_error = ?, last_rows = ? WHERE id = ?').run(now, 'ok', null, rows.length, job.id)
      db.prepare(`INSERT INTO api_sync_run (tenant_id, job_id, job_code, conn_name, trigger, started_at, finished_at, duration_ms, http_status, pages_fetched, rows_fetched, rows_written, truncated, status, url_redacted, target_table)
        VALUES (1, ?, ?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, 'ok', ?, ?)`)
        .run(job.id, job.code, ds.name, new Date(started).toISOString().slice(0, 19).replace('T', ' '), now, Date.now() - started, httpStatus, pages, rows.length, rows.length, truncated ? 1 : 0, method + ' ' + base + '/' + String(job.path || '').replace(/^\/+/, ''), t)
    } finally { wh.close() }

    return { ok: true, rows_written: rows.length, pages, http_status: httpStatus, truncated,
             duration_ms: Date.now() - started, job_code: job.code, target_table: job.target_table }
  }

  function kbSearch(args) {
    return kbjs.kbSearch(db, { query: args.query, base_ids: args.base_ids, top_k: args.top_k })
  }

  function kbIngest(args) {
    return kbjs.kbIngest(db, home, args)
  }

  function memorySave(args) {
    // 降级口径：无嵌入（embedding=NULL），检索走关键词 LIKE
    const r = db.prepare('INSERT INTO chat_memory (tenant_id, user_id, session_id, content, embedding, content_tokens) VALUES (1, 1, NULL, ?, NULL, ?)')
      .run(String(args.content), Number(String(args.content).length))
    return { saved: true, item: { id: Number(r.lastInsertRowid), content: args.content } }
  }

  function memoryRecall(args) {
    const topK = Number(args.top_k || 5)
    const rows = db.prepare('SELECT id, content, session_id, created_at FROM chat_memory WHERE tenant_id = 1 AND user_id = 1 AND content LIKE ? ORDER BY id DESC LIMIT ?')
      .all('%' + args.query + '%', topK)
    return { results: rows.map((r) => ({ id: Number(r.id), content: r.content, session_id: r.session_id != null ? Number(r.session_id) : null, created_at: isoOf(r.created_at), score: 0.35 })), mode: 'keyword-fallback' }
  }

  async function docRead(args) {
    const p = String(args.path || '')
    const ext = (p.split('.').pop() || '').toLowerCase()
    let text
    if (ext === 'md' || ext === 'txt') {
      text = fsMod.readFileSync(p, 'utf8')
    } else if (ext === 'pdf' || ext === 'docx' || ext === 'xlsx') {
      text = await (await import('./parsers.js')).parseAny(ext, fsMod.readFileSync(p))
    } else {
      text = fsMod.readFileSync(p, 'utf8')   // 未知扩展按文本读（Python 版宽容口径）
    }
    const offset = Number(args.offset || 0), limit = Number(args.limit || 4000)
    return { content: text.slice(offset, offset + limit), total: text.length, offset, has_more: offset + limit < text.length }
  }

  async function reportExport(args) {
    const fmt = args.fmt || 'xlsx'
    const workDir = join(home, 'work', 'exports')
    const cols = args.columns || [], rows = args.rows || []
    const exporters = (await import('./exporters.js'))
    const out = await exporters.exportReport(fmt, String(args.title || 'report'), cols, rows, workDir)
    return { file: out.file, fmt: out.fmt, rows: out.rows }
  }

  function escHtml(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') }

  function guardCheck(args) {
    const decision = guardDecide(db, { scene_code: args.scene_code || 'chat', action: args.action, table: args.table_name })
    return { decision, hint: 'forbidden=禁止执行；prompt=需用户确认；allow=放行' }
  }

  return {
    list_categories: () => listCategories(),
    app_publish: (a) => appPublish(a),
    app_update: (a) => appUpdate(a),
    app_unpublish: (a) => appUnpublish(a),
    app_republish: (a) => appRepublish(a),
    app_delete: (a) => appDelete(a),
    app_list: (a) => appList(a),
    kb_search: (a) => kbSearch(a),
    kb_ingest: (a) => kbIngest(a),
    memory_save: (a) => memorySave(a),
    memory_recall: (a) => memoryRecall(a),
    ds_query: (a) => dsQuery(a),
    ds_views: (a) => dsViews(a),
    api_tables: (a) => apiTables(a),
    api_sync: (a) => apiSync(a),
    api_query: (a) => warehouseQuery(String(a.sql || ''), Number(a.max_rows || 200)),
    doc_read: (a) => docRead(a),
    report_export: (a) => reportExport(a),
    guard_check: (a) => guardCheck(a),
  }
}