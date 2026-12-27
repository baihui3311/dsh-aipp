// 管理读层（阶段 7 续3）：52 个读端点全量 Node 化——出参对齐 Python
// catalog/apps/agents/datasources/discovery/audit/kb/orgs/configs/webapps/
// api-connections/i18n/memory/stats。信封两形态：{items,total,page,size} 与
// {items,total}/裸数组，按子代理提取的 Python 契约逐一对齐。
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { Worker } from 'node:worker_threads'
import { promises as fsp } from 'node:fs'
import { isoZ } from './sqlite.js'
import { bigramText, ftsPhrase, folderHitScore, countOccurrences } from './kb.js'
import { getLlmConfig, compileWikiBatch, llmStatus as gatewayLlmStatus } from './llm-gateway.js'

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message, data = null) { return { status, json: { code, message, data } } }
function raw(body, contentType, headers) { return { status: 200, raw: body, contentType, headers: headers || {} } }
function safeParse(json) { try { return json ? JSON.parse(json) : null } catch { return null } }
function nowStr() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function getDs(db, id) {
  return db.prepare('SELECT * FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(id))
}
function tryAll(db, sql, ...params) {
  try { return db.prepare(sql).all(...params) } catch { return [] }
}
function tryGet(db, sql, ...params) {
  try { return db.prepare(sql).get(...params) } catch { return undefined }
}

// ---- 角标 resolver（catalog BadgeResolver 子集）----
function resolveBadge(db, source) {
  if (source === 'count:agents') {
    return Number(tryGet(db, "SELECT COUNT(*) AS n FROM app_entry e JOIN agent a ON a.code = e.agent_code AND a.tenant_id = e.tenant_id WHERE e.tenant_id = 1 AND e.publish_status = 'published' AND a.status = 'published'")?.n || 0)
  }
  if (source === 'count:task_failed_recent') {
    const n = Number(tryGet(db, "SELECT COUNT(*) AS n FROM task_run r JOIN job_task t ON t.id = r.job_task_id WHERE r.tenant_id = 1 AND t.owner_user_id = 1 AND r.status IN ('error','timeout') AND r.started_at >= datetime('now', '-1 day')")?.n || 0)
    return n > 0 ? n : null
  }
  if (source === 'count:kb_doc_failed_recent') {
    const n = Number(tryGet(db, "SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1 AND is_active = 1 AND parse_status = 'failed'")?.n || 0)
    return n > 0 ? n : null
  }
  return null
}

// ---- app-catalog（catalog_service.get_catalog）----
function entryOut(db, e, agent) {
  const skills = tryAll(db, 'SELECT s.code, s.name, s.description FROM agent_skill_binding b JOIN skill s ON s.id = b.skill_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY s.id', agent.id)
    .map((s) => ({ code: s.code, name: s.name, description: s.description ?? null }))
  const webappRow = tryGet(db, 'SELECT w.id, w.title FROM agent_webapp_binding b JOIN webapp w ON w.id = b.webapp_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY b.id LIMIT 1', agent.id)
  let presets = []
  try { presets = e.preset_prompts_json ? JSON.parse(e.preset_prompts_json) : [] } catch { presets = [] }
  return {
    entry_id: Number(e.id), agent_code: e.agent_code,
    name: e.display_name || e.agent_name,
    welcome_prompt: e.welcome_prompt != null ? e.welcome_prompt : e.agent_welcome,
    sort: Number(e.sort || 0), icon_svg: e.icon_svg ?? null,
    preset_prompts: Array.isArray(presets) ? presets : [],
    tools_enabled: !!(e.tools_enabled ?? 1), chat_input_enabled: !!(e.chat_input_enabled ?? 1),
    skills, webapp: webappRow ? { id: Number(webappRow.id), title: webappRow.title } : null,
  }
}
// visibility 命中（visibility_hit 对齐）：单用户 roles/permissions 恒空集——
// perm/roles 模式按不可见（安全口径），all/all_except 直发
function menuPermGranted(db, permCode) {
  // 单用户口径（deps.py）：permissions=空集 → 权限闸全放行由 API 层控制；菜单行
  // permission_code 非空时按「需要权限点」过滤——对齐 _load_panels 的空集隐藏行为
  const has = tryAll(db, 'SELECT p.code FROM sys_user_role ur JOIN sys_role_permission rp ON rp.role_id = ur.role_id JOIN sys_permission p ON p.id = rp.permission_id WHERE ur.user_id = 1')
    .some((r) => r.code === permCode)
  return false   // Python 端 CurrentUser.permissions 恒空集 → 权限菜单恒隐藏
  void has
}
function visibilityHit(visJson) {
  let rule = { mode: 'all' }
  try { if (visJson) rule = JSON.parse(visJson) } catch { return false }
  if (!rule || typeof rule !== 'object') return false
  const mode = rule.mode || 'all'
  if (mode === 'all') return true
  if (mode === 'all_except') return true
  return false
}
export function appCatalog(db) {
  const cats = tryAll(db, 'SELECT * FROM app_category WHERE tenant_id = 1 AND enabled = 1 ORDER BY sort, id')
  const entries = tryAll(db, "SELECT e.*, a.name AS agent_name, a.welcome_prompt AS agent_welcome, a.status AS agent_status FROM app_entry e JOIN agent a ON a.code = e.agent_code AND a.tenant_id = e.tenant_id WHERE e.tenant_id = 1 AND e.publish_status = 'published' AND a.status = 'published' ORDER BY e.sort, e.id")
  const byCat = new Map()
  for (const e of entries) {
    if (!visibilityHit(e.visibility_json)) continue
    const cid = Number(e.category_id)
    if (!byCat.has(cid)) byCat.set(cid, [])
    byCat.get(cid).push(entryOut(db, e, e))
  }
  const menus = tryAll(db, "SELECT * FROM app_menu WHERE tenant_id = 1 AND enabled = 1 ORDER BY sort, id")
  const devSections = new Map()
  const sysMenus = []
  for (const m of menus) {
    if (m.permission_code && !menuPermGranted(db, m.permission_code)) continue   // _load_panels 权限闸（单用户恒空集）
    const out = { code: m.code, name: m.name, icon_svg: m.icon_svg ?? null, route: m.route, badge: resolveBadge(db, m.badge_source) }
    if (m.panel === 'dev') {
      const sec = String(m.section ?? 1)
      if (!devSections.has(sec)) devSections.set(sec, [])
      devSections.get(sec).push(out)
    } else if (m.panel === 'sys') sysMenus.push(out)
  }
  const quickActions = tryAll(db, 'SELECT * FROM app_quick_action WHERE tenant_id = 1 AND enabled = 1 ORDER BY sort, id')
    .map((qa) => ({ code: qa.code, name: qa.name, icon_svg: qa.icon_svg ?? null, action: safeParse(qa.action_json) || {} }))
  const admin = tryGet(db, 'SELECT id, chat_input_enabled FROM sys_user WHERE tenant_id = 1 ORDER BY id LIMIT 1') || { id: 1, chat_input_enabled: 1 }
  return ok({
    user: { id: Number(admin.id), name: 'admin', role_label: '', avatar_text: 'a', chat_input_enabled: !!(admin.chat_input_enabled ?? 1) },
    app_panel: { categories: cats.map((c) => ({ code: c.code, name: c.name, icon_svg: c.icon_svg, sort: Number(c.sort || 0), group_code: c.group_code ?? null, entries: byCat.get(Number(c.id)) || [] })) },
    dev_panel: { sections: [...devSections.keys()].sort().map((s) => ({ section: s, menus: devSections.get(s) })) },
    sys_panel: { menus: sysMenus },
    quick_actions: quickActions,
    stats: { agents: resolveBadge(db, 'count:agents'), skills: null },
  })
}

// ---- apps / agents 读 ----
function appRowOut(db, e) {
  const agent = tryGet(db, 'SELECT name, status FROM agent WHERE tenant_id = 1 AND code = ?', e.agent_code) || {}
  const cat = e.category_id != null ? tryGet(db, 'SELECT name FROM app_category WHERE id = ?', Number(e.category_id)) : null
  let visibility = { mode: 'all', role_codes: null }
  try { const v = JSON.parse(e.visibility_json || '{}'); visibility = { mode: v.mode || 'all', role_codes: v.role_ids || v.role_codes || null } } catch { /* default */ }
  let presets = []
  try { presets = e.preset_prompts_json ? JSON.parse(e.preset_prompts_json) : [] } catch { presets = [] }
  return {
    id: Number(e.id), agent_code: e.agent_code, agent_name: agent.name ?? null,
    category_id: e.category_id != null ? Number(e.category_id) : null, category_name: cat ? cat.name : null,
    display_name: e.display_name ?? null, icon_svg: e.icon_svg ?? null, welcome_prompt: e.welcome_prompt ?? null,
    preset_prompts: Array.isArray(presets) ? presets : [],
    tools_enabled: !!(e.tools_enabled ?? 1), chat_input_enabled: !!(e.chat_input_enabled ?? 1),
    visibility, publish_status: e.publish_status || 'draft', published_at: isoZ(e.published_at),
    sort: Number(e.sort || 0), updated_at: isoZ(e.updated_at),
  }
}
export function listApps(db, q) {
  const conds = ['tenant_id = 1']; const params = []
  if (q && q.agent_code) { conds.push('agent_code = ?'); params.push(String(q.agent_code)) }
  if (q && q.publish_status) { conds.push('publish_status = ?'); params.push(String(q.publish_status)) }
  const rows = tryAll(db, `SELECT * FROM app_entry WHERE ${conds.join(' AND ')} ORDER BY updated_at DESC, id`, ...params)
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  return ok({ items: rows.map((e) => appRowOut(db, e)), total: rows.length, page, size })
}
export function appCategories(db) {
  return ok({ items: tryAll(db, 'SELECT id, code, name FROM app_category WHERE tenant_id = 1 ORDER BY sort, id').map((c) => ({ id: Number(c.id), code: c.code, name: c.name })) })
}
function promptSummary(a) {
  const text = String(a.welcome_prompt || '').trim() || String(a.system_prompt || '').trim()
  if (!text) return null
  const CR = String.fromCharCode(13), LF = String.fromCharCode(10)
  for (const line of text.split(new RegExp(CR + '?' + LF))) {
    const stripped = line.trim().replace(/^#+/, '').trim()
    if (stripped) return stripped.slice(0, 160)
  }
  return null
}
function agentRowOut(db, a) {
  const skills = tryAll(db, 'SELECT s.id, s.code, s.name FROM agent_skill_binding b JOIN skill s ON s.id = b.skill_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY s.id', a.id).map((s) => ({ id: Number(s.id), code: s.code, name: s.name }))
  const webapps = tryAll(db, 'SELECT w.id, w.title FROM agent_webapp_binding b JOIN webapp w ON w.id = b.webapp_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY w.id', a.id).map((w) => ({ id: Number(w.id), title: w.title }))
  const entryCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 AND agent_code = ?', a.code)?.n || 0)
  const out = {
    id: Number(a.id), code: a.code, name: a.name, category_code: a.category_code ?? null, model: a.model ?? null,
    channel_code: a.channel_code ?? null, status: a.status || 'draft', version: Number(a.version || 1),
    description: promptSummary(a), guardrails: safeParse(a.guardrails_json), updated_at: isoZ(a.updated_at),
    entry_count: entryCount, skills, webapps,
  }
  for (const f of ['report_enabled', 'kb_write_enabled', 'user_pref_enabled', 'memory_enabled', 'skill_write_enabled', 'alert_write_enabled', 'task_write_enabled', 'api_write_enabled', 'mcp_write_enabled', 'skill_install_enabled']) out[f] = !!(a[f] ?? (f === 'report_enabled'))
  return out
}
export function listAgents(db, q) {
  const conds = ['tenant_id = 1']; const params = []
  if (q && q.keyword) { conds.push('(name LIKE ? OR code LIKE ?)'); params.push('%' + q.keyword + '%', '%' + q.keyword + '%') }
  if (q && q.status) { conds.push('status = ?'); params.push(String(q.status)) }
  const rows = tryAll(db, `SELECT * FROM agent WHERE ${conds.join(' AND ')} ORDER BY id DESC`, ...params)
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  return ok({ items: rows.slice((page - 1) * size, page * size).map((a) => agentRowOut(db, a)), total: rows.length, page, size })
}
export function agentOptions(db) {
  return ok(tryAll(db, "SELECT id, code, name FROM agent WHERE tenant_id = 1 AND status = 'published' ORDER BY id").map((a) => ({ id: Number(a.id), code: a.code, name: a.name })))
}
export function agentVersions(db, id) {
  const a = tryGet(db, 'SELECT * FROM agent WHERE tenant_id = 1 AND id = ?', Number(id))
  if (!a) return err(404, 40401, '智能体不存在')
  return ok({ items: tryAll(db, 'SELECT version, change_note, created_by, created_at, definition_json FROM agent_version WHERE agent_id = ? ORDER BY version DESC', a.id).map((v) => ({ version: Number(v.version), change_note: v.change_note ?? null, created_by: v.created_by != null ? Number(v.created_by) : 1, created_at: isoZ(v.created_at), definition_json: safeParse(v.definition_json) })) })
}
export function agentKnowledgeBases(db, idOrCode) {
  const a = Number.isInteger(Number(idOrCode)) && String(Number(idOrCode)) === String(idOrCode)
    ? tryGet(db, 'SELECT * FROM agent WHERE tenant_id = 1 AND id = ?', Number(idOrCode))
    : tryGet(db, 'SELECT * FROM agent WHERE tenant_id = 1 AND code = ?', String(idOrCode))
  if (!a) return err(404, 40401, '智能体不存在')
  const items = tryAll(db, 'SELECT b.* FROM agent_kb_binding k JOIN kb_base b ON b.id = k.base_id WHERE k.tenant_id = 1 AND k.agent_id = ? ORDER BY b.id', a.id).map((b) => {
    const docCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND is_active = 1', b.id)?.n || 0)
    const chunkCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_chunk c JOIN kb_doc d ON d.id = c.doc_id WHERE c.tenant_id = 1 AND c.base_id = ? AND d.is_active = 1', b.id)?.n || 0)
    return { base_id: Number(b.id), name: b.name, status: b.status || 'active', doc_count: docCount, chunk_count: chunkCount }
  })
  return ok({ items })
}

// ---- datasources 读补充 ----
export function datasourceOptions(db) {
  const items = tryAll(db, "SELECT id, name, code FROM datasource WHERE tenant_id = 1 ORDER BY id").map((d) => ({
    id: Number(d.id), name: d.name,
    views: tryAll(db, "SELECT id, view_name FROM datasource_view WHERE tenant_id = 1 AND datasource_id = ? AND status = 'active' ORDER BY id", d.id).map((v) => ({ id: Number(v.id), name: v.view_name })),
  }))
  return ok({ items })
}
export function grantUsers() {
  return ok([{ id: 1, username: 'admin', display_name: 'admin' }])
}
export async function scanViews(db, dsId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  try {
    if (ds.type === 'sqlite') {
      const p = ds.host || ''
      if (!p || !existsSync(p)) return ok({ view_names: [], scan_error: true })
      const { DatabaseSync } = await import('node:sqlite')
      const wh = new DatabaseSync(p, { readOnly: true })
      try {
        const names = wh.prepare("SELECT name FROM sqlite_master WHERE type='view' AND name NOT LIKE 'sqlite_%' ORDER BY name").all().map((r) => r.name)
        return ok({ view_names: names })
      } finally { wh.close() }
    }
    const { queryDialect } = await import('./dialects.js')
    const r = await queryDialect(ds, "SELECT table_name AS name FROM information_schema.views WHERE table_schema = DATABASE() ORDER BY table_name", 500)
    return ok({ view_names: r.rows.map((x) => x.name) })
  } catch { return ok({ view_names: [], scan_error: true }) }
}
export async function listSourceTables(db, dsId, keyword) {
  const t0 = Date.now()
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  try {
    let tables = []
    if (ds.type === 'sqlite') {
      const p = ds.host || ''
      if (!p || !existsSync(p)) throw new Error('sqlite 文件不存在')
      const { DatabaseSync } = await import('node:sqlite')
      const wh = new DatabaseSync(p, { readOnly: true })
      try {
        const rows = wh.prepare("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name").all()
        tables = rows.map((r) => ({ name: r.name, table_type: r.type === 'view' ? 'VIEW' : 'BASE TABLE', row_count: Number(wh.prepare(`SELECT COUNT(*) AS n FROM "${String(r.name).replace(/"/g, '""')}"`).get()?.n || 0) }))
      } finally { wh.close() }
    } else {
      const { queryDialect } = await import('./dialects.js')
      const r = await queryDialect(ds, "SELECT table_name AS name, table_type AS tt, NULL AS rc FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name", 2000)
      tables = r.rows.map((x) => ({ name: x.name, table_type: x.tt || 'BASE TABLE', row_count: null }))
    }
    if (keyword) tables = tables.filter((t) => t.name.toLowerCase().includes(String(keyword).toLowerCase()))
    return ok({ tables, table_count: tables.length, total_count: tables.length, keyword: keyword || null, latency_ms: Date.now() - t0 })
  } catch (e) {
    return ok({ tables: [], table_count: 0, total_count: 0, keyword: keyword || null, latency_ms: Date.now() - t0 })
  }
}
export function scopeOptions() { return ok({ values: [] }) }

// ---- discovery ----
function cfgGet(db, key) {
  return tryGet(db, 'SELECT cfg_value FROM sys_config WHERE tenant_id = 1 AND group_code = ? AND cfg_key = ?', 'discovery', key)
}
export function discoveryConfig(db) {
  return ok({ url: cfgGet(db, 'discovery.url')?.cfg_value ?? null, note: cfgGet(db, 'discovery.note')?.cfg_value ?? null })
}
export async function discoveryProbe(url) {
  try {
    const resp = await fetch(String(url), { signal: AbortSignal.timeout(8000), redirect: 'follow' })
    const xfo = resp.headers.get('x-frame-options') || ''
    const csp = resp.headers.get('content-security-policy') || ''
    if (/deny/i.test(xfo)) return ok({ embeddable: false, http_status: resp.status, reason: 'x-frame-options: deny' })
    if (/sameorigin/i.test(xfo)) return ok({ embeddable: false, http_status: resp.status, reason: 'x-frame-options: sameorigin' })
    const fa = /frame-ancestors\s+([^;]+)/i.exec(csp)
    if (fa && /'none'/i.test(fa[1])) return ok({ embeddable: false, http_status: resp.status, reason: 'csp frame-ancestors: none' })
    if (fa && !/\*/i.test(fa[1]) && !/'self'/i.test(fa[1])) return ok({ embeddable: false, http_status: resp.status, reason: 'csp frame-ancestors: ' + fa[1].trim().slice(0, 60) })
    return ok({ embeddable: true, http_status: resp.status, reason: 'allowed' })
  } catch {
    return ok({ embeddable: false, http_status: null, reason: 'probe_failed' })
  }
}

// ---- audit ----
function auditItem(a) {
  return {
    id: Number(a.id), user_id: a.user_id != null ? Number(a.user_id) : null, username: 'admin', name: 'admin',
    action: a.action, target: a.target ?? null, ip: a.ip ?? null,
    detail_json: a.detail_json ?? null, created_at: isoZ(a.created_at),
  }
}
export function auditLogs(db, q) {
  const conds = ['tenant_id = 1']; const params = []
  if (q && q.action) { conds.push('action = ?'); params.push(String(q.action)) }
  if (q && q.user_id) { conds.push('user_id = ?'); params.push(Number(q.user_id)) }
  if (q && q.keyword) { conds.push('(target LIKE ? OR detail_json LIKE ?)'); params.push('%' + q.keyword + '%', '%' + q.keyword + '%') }
  if (q && q.from) { conds.push('created_at >= ?'); params.push(String(q.from)) }
  if (q && q.to) { conds.push('created_at <= ?'); params.push(String(q.to)) }
  const rows = tryAll(db, `SELECT * FROM audit_log WHERE ${conds.join(' AND ')} ORDER BY id DESC`, ...params)
  const page = Math.max(1, Number((q && q.page) || 1)), size = [20, 50].includes(Number(q && q.size)) ? Number(q.size) : 20
  const start = (page - 1) * size
  return ok({ total: rows.length, page, size, items: rows.slice(start, start + size).map(auditItem) })
}
export function auditLogsExport(db, q) {
  const rows = tryAll(db, 'SELECT * FROM audit_log WHERE tenant_id = 1 ORDER BY id DESC LIMIT 10000')
  const head = '\uFEFFid,user,action,target,ip,created_at,detail\n'
  const body = rows.map((a) => [a.id, 'admin', a.action, a.target ?? '', a.ip ?? '', isoZ(a.created_at), String(a.detail_json ?? '').replace(/[\r\n]+/g, ' ')].map((v) => '"' + String(v).replace(/"/g, '""') + '"').join(',')).join('\n')
  return raw(head + body + '\n', 'text/csv; charset=utf-8', { 'Content-Disposition': 'attachment; filename=audit-logs.csv' })
}
export function auditOperators() {
  return ok({ items: [{ user_id: 1, username: 'admin', name: 'admin' }] })
}

// ---- kb 读补充 ----
function kbBaseOut(db, b) {
  const docCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND is_active = 1', b.id)?.n || 0)
  const chunkCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_chunk c JOIN kb_doc d ON d.id = c.doc_id WHERE c.tenant_id = 1 AND c.base_id = ? AND d.is_active = 1', b.id)?.n || 0)
  return {
    id: Number(b.id), name: b.name, description: b.description ?? null, embedding_model: b.embedding_model || 'bge-m3',
    status: b.status || 'active', doc_count: docCount, chunk_count: chunkCount,
    owner_user_id: b.owner_user_id != null ? Number(b.owner_user_id) : 1, visibility_json: b.visibility_json ?? null,
    my_perm: 'manage', deleted_at: b.deleted_at ? isoZ(b.deleted_at) : null,
    created_at: isoZ(b.created_at), updated_at: isoZ(b.updated_at),
  }
}
function kbDocOut(d) {
  return {
    id: Number(d.id), file_name: d.file_name, file_ext: d.file_ext ?? null,
    file_size_bytes: d.file_size_bytes != null ? Number(d.file_size_bytes) : null,
    parse_status: d.parse_status || 'done', error_summary: d.error_summary ?? null,
    chunk_count: Number(d.chunk_count || 0), sha256: d.sha256 ?? null,
    visibility_json: d.visibility_json ?? null, my_perm: 'write',
    created_at: isoZ(d.created_at), updated_at: isoZ(d.updated_at),
  }
}
export function listKbBases(db, q) {
  const kw = q && q.keyword ? String(q.keyword) : null
  const deleted = q && (q.deleted === 'true' || q.deleted === '1')
  let rows = tryAll(db, 'SELECT * FROM kb_base WHERE tenant_id = 1 AND is_active = ? ORDER BY id DESC', deleted ? 0 : 1)
  if (kw) rows = rows.filter((b) => b.name.includes(kw))
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  return ok({ items: rows.slice((page - 1) * size, page * size).map((b) => kbBaseOut(db, b)), total: rows.length, page, size })
}
export function listKbDocs(db, baseId, q) {
  const b = tryGet(db, 'SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?', Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  const rows = tryAll(db, 'SELECT * FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND is_active = 1 ORDER BY id DESC', b.id)
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  return ok({ items: rows.slice((page - 1) * size, page * size).map(kbDocOut), total: rows.length, page, size })
}
export function listKbChunks(db, docId, q) {
  const d = tryGet(db, 'SELECT * FROM kb_doc WHERE tenant_id = 1 AND id = ?', Number(docId))
  if (!d) return err(404, 40401, '文档不存在')
  const rows = tryAll(db, 'SELECT id, seq, content, token_count, meta_json FROM kb_chunk WHERE tenant_id = 1 AND doc_id = ? ORDER BY seq', d.id)
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Math.min(Number((q && q.size) || 50), 200))
  const start = (page - 1) * size
  return ok({ items: rows.slice(start, start + size).map((c) => ({ id: Number(c.id), seq: Number(c.seq), content: c.content, token_count: Number(c.token_count || 0), meta: safeParse(c.meta_json) })), total: rows.length, page, size })
}
function grantRows(db, scopeType, scopeId) {
  return tryAll(db, 'SELECT * FROM kb_grant WHERE tenant_id = 1 AND scope_type = ? AND scope_id = ? ORDER BY id', scopeType, scopeId)
    .map((g) => ({
      id: Number(g.id), subject_type: g.subject_type, subject_id: Number(g.subject_id), subject_label: null,
      perm: g.perm, granted_by: Number(g.granted_by || 1), granted_at: isoZ(g.granted_at),
      expire_at: g.expire_at ? isoZ(g.expire_at) : null,
      expired: !!(g.expire_at && String(g.expire_at) < nowStr()),
    }))
}
export function getKbBaseAccess(db, baseId) {
  const b = tryGet(db, 'SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?', Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  return ok({ base_id: Number(b.id), owner_user_id: b.owner_user_id != null ? Number(b.owner_user_id) : 1, visibility_json: b.visibility_json ?? null, grants: grantRows(db, 'base', b.id) })
}
export function getKbDocAccess(db, docId) {
  const d = tryGet(db, 'SELECT * FROM kb_doc WHERE tenant_id = 1 AND id = ?', Number(docId))
  if (!d) return err(404, 40401, '文档不存在')
  return ok({ doc_id: Number(d.id), base_id: Number(d.base_id), owner_user_id: d.owner_user_id != null ? Number(d.owner_user_id) : 1, visibility_json: d.visibility_json ?? null, grants: grantRows(db, 'doc', d.id) })
}
export function listKbBindings(db, baseId) {
  const b = tryGet(db, 'SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?', Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  const items = tryAll(db, 'SELECT b.agent_id, a.code, a.name, a.status, b.created_at FROM agent_kb_binding b JOIN agent a ON a.id = b.agent_id WHERE b.tenant_id = 1 AND b.base_id = ? ORDER BY b.id', b.id)
    .map((r) => ({ agent_id: Number(r.agent_id), agent_code: r.code, agent_name: r.name, agent_status: r.status, created_at: isoZ(r.created_at) }))
  return ok({ items })
}
export function kbAgentOptions(db) {
  return ok({ items: tryAll(db, "SELECT code, name, status FROM agent WHERE tenant_id = 1 AND status IN ('draft','published') ORDER BY name, id").map((a) => ({ code: a.code, name: a.name, status: a.status })) })
}

// ---- kb folders（链接目录浏览）----
function folderOut(f) {
  return { id: Number(f.id), name: f.name, path: f.path, enabled: Number(f.enabled ?? 1), file_count: null, created_at: isoZ(f.created_at), updated_at: isoZ(f.updated_at) }
}
export function listKbFolders(db) {
  const items = tryAll(db, 'SELECT * FROM kb_folder WHERE tenant_id = 1 ORDER BY id').map(folderOut)
  return ok({ items, total: items.length })
}
export function listDrives() {
  const items = []
  for (const letter of 'CDEFGH'.split('')) {
    const p = letter + ':\\'
    try { if (existsSync(p)) items.push(p) } catch { /* skip */ }
  }
  return ok({ items, total: items.length })
}
function dirEntries(path) {
  if (!path || !existsSync(path) || !statSync(path).isDirectory()) return null
  const items = []
  for (const name of readdirSync(path)) {
    const full = join(path, name)
    try { if (statSync(full).isDirectory()) items.push({ name, path: full }) } catch { /* skip */ }
  }
  return items
}
export function browseFolders(path) {
  if (!path) return ok({ path: '', items: listDrives().json.data.items.map((p) => ({ name: p, path: p })), parent: null })
  const items = dirEntries(String(path))
  if (items == null) return err(400, 40001, 'path 须为本机存在的目录')
  const parent = String(path).replace(/[\\/][^\\/]+[\\/]?$/, '') || null
  return ok({ path: String(path), items, parent })
}
function folderOrErr(db, id) {
  const f = tryGet(db, 'SELECT * FROM kb_folder WHERE tenant_id = 1 AND id = ?', Number(id))
  if (!f) return [null, err(404, 40401, '文件夹不存在')]
  if (!f.enabled) return [null, err(409, 40903, '文件夹已停用')]
  if (!existsSync(f.path)) return [null, err(409, 40903, '目录已失效')]
  return [f, null]
}
export function folderFiles(db, id) {
  const [f, e] = folderOrErr(db, id)
  if (e) return e
  const items = []
  const walk = (dir, rel) => {
    let names = []
    try { names = readdirSync(dir) } catch { return }
    for (const name of names) {
      const full = join(dir, name)
      const r = rel ? rel + '/' + name : name
      let st = null
      try { st = statSync(full) } catch { continue }
      if (st.isDirectory()) walk(full, r)
      else items.push({ file: r, size: st.size, ext: (name.split('.').pop() || '').toLowerCase() })
    }
  }
  walk(f.path, '')
  return ok({ path: f.path, items, total: items.length })
}

// 知识库文件夹检索（0.1.48，优化报告 20261227）：FTS5 索引主路 + 扫描降级路。
// 重扫描（重建/逐行匹配）放 kb-scan-worker.mjs Worker 线程；索引轻同步（mtime
// 比对）在主线程。噪音目录黑名单=业界通行集（ripgrep/VSCode search.exclude）。
const KB_SCAN_WORKER_PATH = join(dirname(fileURLToPath(import.meta.url)), 'kb-scan-worker.mjs')
const KB_NOISE_DIRS = ['obj', 'bin', 'build', 'dist', 'out', 'node_modules', '.git', '.svn', '.idea',
  '.vscode', '__pycache__', '.venv', 'venv', 'packages', 'cache', 'logs', 'debug', 'release']
const KB_SEARCH_EXTS = ['md', 'txt', 'csv', 'json', 'log']
const KB_MAX_FILE_BYTES = 5 * 1024 * 1024

function runKbScanWorker(payload, timeoutMs = 60000) {
  return new Promise((resolve) => {
    let w
    try {
      w = new Worker(KB_SCAN_WORKER_PATH, { workerData: payload })
    } catch (e) {
      return resolve({ error: 'Worker 启动失败：' + String((e && e.message) || e).slice(0, 120) })
    }
    let settled = false
    const done = (r) => { if (settled) return; settled = true; clearTimeout(timer); try { w.terminate() } catch { /* 已退出 */ } resolve(r) }
    const timer = setTimeout(() => done({ error: '扫描超时（60s）' }), timeoutMs)
    w.once('message', (m) => done(m && m.error ? m : { ...m, error: null }))
    w.once('error', (e) => done({ error: String((e && e.message) || e).slice(0, 200) }))
    w.once('exit', (code) => { if (!settled) done({ error: 'Worker 异常退出（code ' + code + '）' }) })
  })
}

function folderCfg(f) {
  const cfg = safeParse(f.exclude_json) || {}
  if (cfg.noiseDirs === false) return { noiseDirs: null, noiseFilterOn: false }
  const list = Array.isArray(cfg.noiseDirs) && cfg.noiseDirs.length ? cfg.noiseDirs.map((d) => String(d).toLowerCase()) : KB_NOISE_DIRS
  return { noiseDirs: new Set(list), noiseFilterOn: true }
}

// 轻遍历（主线程）：只 readdir+stat，不读文件内容——增量索引比对与噪音目录统计用
function lightWalk(folderPath, cfg, exts, subdir) {
  const out = []
  const noiseDirs = []
  const noiseFiles = new Map()
  const walk = (dir, rel) => {
    let names = []
    try { names = readdirSync(dir) } catch { return }
    for (const name of names) {
      if (name.startsWith('.')) continue
      const full = join(dir, name)
      const r = rel ? rel + '/' + name : name
      let st = null
      try { st = statSync(full) } catch { continue }
      if (st.isDirectory()) {
        if (cfg.noiseDirs && cfg.noiseDirs.has(name.toLowerCase())) {
          let cnt = 0
          try { cnt = readdirSync(full).length } catch { /* 目录不可读 */ }
          noiseDirs.push({ dir: r, files: cnt })
          continue
        }
        walk(full, r)
        continue
      }
      const ext = (name.split('.').pop() || '').toLowerCase()
      if (!exts.has(ext) || st.size > KB_MAX_FILE_BYTES) continue
      if (subdir && !(r === subdir || r.startsWith(subdir + '/'))) continue
      out.push({ rel: r, full, size: st.size, mtimeMs: st.mtimeMs })
    }
  }
  walk(folderPath, '')
  return { out, noiseDirs, noiseFiles }
}

function folderTerms(query) {
  // 检索词组（主线程逐行匹配口径）：ASCII 整词小写 + CJK 原串
  const segs = String(query || '').match(/[A-Za-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+/g) || []
  return segs.map((s) => (/^[A-Za-z0-9]+$/.test(s) ? s.toLowerCase() : s)).filter(Boolean)
}

function matchAll(text, termsLower) {
  let total = 0
  for (const t of termsLower) {
    const n = countOccurrences(text, t)
    if (!n) return 0
    total += n
  }
  return total
}

function hitLines(text, termsLower, maxLines) {
  const lines = []
  const raw = String(text || '').split(/\r?\n/)
  for (let i = 0; i < raw.length && lines.length < maxLines; i++) {
    if (matchAll(raw[i], termsLower)) lines.push({ line_no: i + 1, line: raw[i].slice(0, 300) })
  }
  return lines
}

// P3-11（发布评审 20261227）：BEGIN 撞 SQLITE_BUSY 时重试一次（openDb 已设
// busy_timeout=5000，能到这里说明已等过 5s；并发检索+重建同时开写的低概率窗口）
function beginRetry(db) {
  try { db.exec('BEGIN'); return } catch (e) {
    if (!/busy/i.test(String((e && e.message) || e))) throw e
  }
  db.exec('BEGIN')
}

// ---- Wiki 编译队列（0.1.52 语义检索 v2）：裸文本先行入索引（立即可搜），变更
//      文件后台批量送 LLM 编译 Wiki 元数据回填索引。查询路径永不触碰 LLM。
const KB_WIKI = { queue: [], db: null, running: false }
const KB_WIKI_BATCH = 8

function kbEnqueueWiki(db, items) {
  KB_WIKI.db = db
  for (const it of items) KB_WIKI.queue.push(it)
  drainKbWiki().catch(() => { /* 后台尽力 */ })
}

async function drainKbWiki() {
  if (KB_WIKI.running) return
  KB_WIKI.running = true
  const db = KB_WIKI.db
  try {
    while (KB_WIKI.queue.length && db) {
      const gw = getLlmConfig(db)
      if (!gw.available) { KB_WIKI.queue.length = 0; break } // 无 Key：编译停用（裸正文照常检索）
      const batch = KB_WIKI.queue.splice(0, KB_WIKI_BATCH)
      const stCompiling = db.prepare("UPDATE kb_folder_fts SET wiki_status = 'compiling' WHERE folder_id = ? AND file_rel = ?")
      const updOk = db.prepare('UPDATE kb_folder_fts SET wiki = ?, wiki_status = ?, wiki_meta = ? WHERE folder_id = ? AND file_rel = ?')
      const updFailed = db.prepare("UPDATE kb_folder_fts SET wiki_status = 'failed' WHERE folder_id = ? AND file_rel = ?")
      db.exec('BEGIN'); try { for (const it of batch) stCompiling.run(it.folderId, it.rel); db.exec('COMMIT') } catch (e2) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } }
      let res
      try {
        const docs = []
        for (const it of batch) {
          let body = ''
          try { body = await fsp.readFile(join(it.folderPath, it.rel), 'utf8') } catch { /* 文件已消失 */ }
          docs.push({ rel: it.rel, name: it.name, body })
        }
        res = await compileWikiBatch(db, docs)
      } catch (e2) {
        db.exec('BEGIN'); try { for (const it of batch) updFailed.run(it.folderId, it.rel); db.exec('COMMIT') } catch (e3) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } }
        continue
      }
      db.exec('BEGIN'); try {
        for (const it of batch) {
          const c = res.ok ? res.compiled.get(it.rel) : null
          if (!c) { updFailed.run(it.folderId, it.rel); continue }
          updOk.run(bigramText(c.wikiText || ''), 'ok', JSON.stringify({ title: c.title, aliases: c.aliases, summary: c.summary, topics: c.topics, compiled_at: new Date().toISOString() }), it.folderId, it.rel)
        }
        db.exec('COMMIT')
      } catch (e2) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } }
    }
  } finally { KB_WIKI.running = false }
}

// 增量索引同步（主线程）：轻遍历比对 mtime/size → 变更文件读内容 upsert、缺失删除
// 返回 null=FTS 不可用（降级扫描路）；否则 { indexed } 索引文件数
function folderSyncIndex(db, f, cfg, exts, subdir) {
  let tableOk = true
  try { db.prepare('SELECT count(*) AS n FROM kb_folder_fts LIMIT 1').get() } catch { tableOk = false }
  if (!tableOk) return null
  const { out } = lightWalk(f.path, cfg, exts, subdir)
  const rows = db.prepare('SELECT file_rel, mtime, size FROM kb_folder_fts WHERE folder_id = ?').all(Number(f.id))
  const indexed = new Map(rows.map((r) => [r.file_rel, r]))
  const wanted = new Map(out.map((o) => [o.rel, o]))
  const del = db.prepare('DELETE FROM kb_folder_fts WHERE folder_id = ? AND file_rel = ?')
  const ins = db.prepare("INSERT INTO kb_folder_fts (path, wiki, body, file_rel, folder_id, mtime, size, wiki_status, wiki_meta) VALUES (?, '', ?, ?, ?, ?, ?, 'none', NULL)")
  let changed = 0
  for (const rel of indexed.keys()) if (!wanted.has(rel)) { del.run(Number(f.id), rel); changed++ }
  const upserts = []
  for (const o of out) {
    const prev = indexed.get(o.rel)
    if (prev && Number(prev.mtime) === Math.round(o.mtimeMs) && Number(prev.size) === o.size) continue
    upserts.push(o)
  }
  const queued = []
  if (upserts.length) {
    beginRetry(db)
    try {
      for (const o of upserts) {
        let text = ''
        try { text = readFileSync(o.full, 'utf8') } catch { continue }
        del.run(Number(f.id), o.rel)
        ins.run(bigramText(o.rel), bigramText(text.slice(0, KB_MAX_FILE_BYTES)), o.rel, Number(f.id), String(Math.round(o.mtimeMs)), String(o.size))
        queued.push({ folderId: Number(f.id), folderPath: f.path, rel: o.rel, name: o.rel.split('/').pop() })
        changed++
      }
      db.exec('COMMIT')
    } catch (e2) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } throw e2 }
  }
  if (queued.length) kbEnqueueWiki(db, queued)
  return { indexed: db.prepare('SELECT count(*) AS n FROM kb_folder_fts WHERE folder_id = ?').get(Number(f.id)).n }
}

export async function folderSearch(db, id, body) {
  const [f, e] = folderOrErr(db, id)
  if (e) return e
  const started = Date.now()
  const query = String((body && body.query) || '').trim()
  if (!query) return err(400, 40001, 'query 必填')
  const cfg = folderCfg(f)
  const exts = new Set(Array.isArray(body.exts) && body.exts.length ? body.exts.map((x) => String(x).toLowerCase()).filter((x) => KB_SEARCH_EXTS.includes(x)) : KB_SEARCH_EXTS)
  const subdir = String((body && body.subdir) || '').replace(/\\/g, '/').replace(/\/+$/, '')
  const limit = Math.max(1, Math.min(Number(body.limit) || 30, 100))
  const maxLines = Math.max(1, Math.min(Number(body.max_lines_per_file) || 50, 200))
  const sort = String(body.sort || 'relevance')
  const termsLower = folderTerms(query)
  if (!termsLower.length) return err(400, 40001, 'query 需含有效词（字母/数字/中文）')

  // 索引轻同步 + FTS5 主路（单字 CJK 词组 bigram 表达不了 → 直接走扫描路）
  const syncRes = folderSyncIndex(db, f, cfg, exts, subdir)
  const phr = syncRes !== null ? ftsPhrase(query) : null
  if (syncRes !== null && !phr.hasSingleCjk) {
    try {
      const matchExpr = phr.expr
      const rows = db.prepare(`SELECT file_rel, path, wiki, wiki_meta, mtime, size, bm25(kb_folder_fts) AS rank
        FROM kb_folder_fts WHERE kb_folder_fts MATCH ? AND folder_id = ? ORDER BY rank LIMIT 300`)
        .all(matchExpr, Number(f.id))
      const wikiNeedles = termsLower.map((t) => bigramText(t)) // wiki 列是 bigram 预切分文本，needle 同口径
      const items = []
      let totalHits = 0
      let aliasFiles = 0
      for (const row of rows) {
        if (items.length >= limit) break
        const rel = row.file_rel
        const name = rel.split('/').pop()
        const ext = (name.split('.').pop() || '').toLowerCase()
        let text = ''
        try { text = await fsp.readFile(join(f.path, rel), 'utf8') } catch { continue }
        const lines = hitLines(text, termsLower, maxLines)
        const wikiHits = matchAll(row.wiki || '', wikiNeedles)
        if (!lines.length && !wikiHits) continue // FTS 命中但正文/别名均无原词（词组跨行等）：不计入
        const hits = lines.reduce((a, l) => a + matchAll(l.line, termsLower), 0)
        const pathHits = matchAll(rel, termsLower)
        const nameHits = matchAll(name, termsLower)
        const score = folderHitScore({ pathHits, nameHits, bodyHits: hits, wikiHits, ext })
        totalHits += hits
        const meta = safeParse(row.wiki_meta || '') || null
        const aliasOnly = !lines.length && wikiHits > 0 // 别名命中但正文无原词
        const best = aliasOnly
          ? { line_no: 0, line: 'Wiki · ' + [meta && meta.title, meta && meta.summary].filter(Boolean).join('：'), wiki: true }
          : { ...lines[0], wiki: false }
        items.push({
          file: rel, ext, size: Number(row.size), mtime: Number(row.mtime) || null,
          hits, score,
          score_parts: { path: pathHits * 8, name: nameHits * 6, body: hits, wiki: wikiHits * 7, ext: folderHitScore({ pathHits: 0, nameHits: 0, bodyHits: 0, ext }) },
          best, lines, alias_hit: wikiHits > 0,
          wiki_meta: meta ? { title: meta.title, aliases: meta.aliases, summary: meta.summary, topics: meta.topics } : null,
        })
        if (wikiHits > 0) aliasFiles++
      }
      items.sort((a, b) => b.score - a.score || b.hits - a.hits)
      const wikiStats = {}
      for (const w of db.prepare('SELECT wiki_status AS s, COUNT(*) AS n FROM kb_folder_fts WHERE folder_id = ? GROUP BY wiki_status').all(Number(f.id))) wikiStats[w.s || 'none'] = Number(w.n)
      return ok({
        query, engine: 'fts5', items, total: items.length, took_ms: Date.now() - started,
        stats: { hits: totalHits, files: items.length, scanned: syncRes.indexed, alias_files: aliasFiles, exts: [...exts], subdir: subdir || null },
        noise: cfg.noiseFilterOn ? { on: true, dirs: syncNoiseDirs(f, cfg, exts, subdir) } : { on: false },
        index: {
          files: syncRes.indexed,
          wiki: { ok: wikiStats.ok || 0, failed: wikiStats.failed || 0, none: wikiStats.none || 0, compiling: wikiStats.compiling || 0, queue: KB_WIKI.queue.length },
          llm: gatewayLlmStatus(db),
        },
        degraded: false,
      })
    } catch { /* FTS 异常 → 落到扫描降级路 */ }
  }

  // 扫描降级路（Worker）：无索引 / FTS 异常时
  const scan = await runKbScanWorker({
    op: 'scan-search', folderPath: f.path, query, exts: [...exts], maxBytes: KB_MAX_FILE_BYTES,
    noiseDirs: cfg.noiseFilterOn ? (cfg.noiseDirs ? [...cfg.noiseDirs] : KB_NOISE_DIRS) : false,
    subdir, limit, maxLinesPerFile: maxLines,
  })
  if (scan.error) return err(500, 50000, '检索失败：' + scan.error)
  const items = scan.files.map((x) => {
    const name = x.rel.split('/').pop()
    const score = folderHitScore({ pathHits: x.pathHits, nameHits: x.nameHits, bodyHits: x.hits, ext: x.ext })
    return { file: x.rel, ext: x.ext, size: x.size, mtime: Math.round(x.mtimeMs) || null, hits: x.hits, score,
      score_parts: { path: x.pathHits * 8, name: x.nameHits * 6, body: x.hits, ext: folderHitScore({ pathHits: 0, nameHits: 0, bodyHits: 0, ext: x.ext }) },
      best: x.lines[0], lines: x.lines }
  }).sort((a, b) => b.score - a.score || b.hits - a.hits).slice(0, limit)
  return ok({
    query, engine: 'scan', items, total: items.length, took_ms: Date.now() - started,
    stats: { hits: items.reduce((a, x) => a + x.hits, 0), files: items.length, scanned: scan.scanned, exts: [...exts], subdir: subdir || null },
    noise: cfg.noiseFilterOn ? { on: true, dirs: scan.noiseDirs } : { on: false },
    index: null, degraded: true,
  })
}

// 强制重编译（0.1.52）：全部索引行 wiki 置空入队，LLM 重新编译（LLM 不可用则队列停走，状态 none）
export function folderRecompile(db, id) {
  const [f, e] = folderOrErr(db, id)
  if (e) return e
  const rows = db.prepare('SELECT file_rel FROM kb_folder_fts WHERE folder_id = ?').all(Number(f.id))
  const queue = []
  db.exec('BEGIN'); try {
    const reset = db.prepare("UPDATE kb_folder_fts SET wiki = '', wiki_status = 'none', wiki_meta = NULL WHERE folder_id = ? AND file_rel = ?")
    for (const r of rows) { reset.run(Number(f.id), r.file_rel); queue.push({ folderId: Number(f.id), folderPath: f.path, rel: r.file_rel, name: r.file_rel.split('/').pop() }) }
    db.exec('COMMIT')
  } catch (e2) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } throw e2 }
  kbEnqueueWiki(db, queue)
  return ok({ id: Number(f.id), queued: queue.length, poll_hint_ms: 1500 }) // P3-18：异步编译，前端 1.5s 后刷新
}

// LLM 配置（0.1.52）：Key 以 DPAPI 加密存 sys_config(llm.api_key)，不解密回显
function llmCfgSet(db, key, value) {
  const ex = db.prepare("SELECT id FROM sys_config WHERE tenant_id = 1 AND group_code = 'llm' AND cfg_key = ?").get(key)
  if (ex) db.prepare('UPDATE sys_config SET cfg_value = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?').run(value, ex.id)
  else db.prepare("INSERT INTO sys_config (tenant_id, group_code, cfg_key, cfg_value, value_type, description, updated_by, updated_at) VALUES (1, 'llm', ?, ?, 'string', '知识库语义编译 LLM 配置', 1, CURRENT_TIMESTAMP)").run(key, value)
}
export function setLlmConfig(db, dpapi, body) {
  const apiKey = String((body && body.api_key) || '').trim()
  if (!apiKey) return err(400, 40001, 'api_key 不能为空')
  llmCfgSet(db, 'api_key', dpapi.protect(Buffer.from(apiKey, 'utf8')).toString('base64'))
  if (body.base_url) llmCfgSet(db, 'base_url', String(body.base_url).trim())
  if (body.model) llmCfgSet(db, 'model', String(body.model).trim())
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)').run('kb.llm_config', 'kb:llm', JSON.stringify({ base_url: !!body.base_url, model: !!body.model, key_set: true })) } catch { /* audit lag */ }
  return ok(gatewayLlmStatus(db))
}
export function llmConfigStatus(db) { return ok(gatewayLlmStatus(db)) }

// 噪音目录统计（轻遍历，只 readdir/stat）
function syncNoiseDirs(f, cfg, exts, subdir) {
  try { return lightWalk(f.path, cfg, exts, subdir).noiseDirs } catch { return [] }
}

// 重建索引（Worker 全量收集 → 事务重灌）
export async function folderReindex(db, id, body) {
  const [f, e] = folderOrErr(db, id)
  if (e) return e
  const started = Date.now()
  const cfg = folderCfg(f)
  const exts = KB_SEARCH_EXTS
  const collect = await runKbScanWorker({
    op: 'collect', folderPath: f.path, exts, maxBytes: KB_MAX_FILE_BYTES,
    noiseDirs: cfg.noiseFilterOn ? (cfg.noiseDirs ? [...cfg.noiseDirs] : KB_NOISE_DIRS) : false,
  })
  if (collect.error) return err(500, 50000, '重建失败：' + collect.error)
  const del = db.prepare('DELETE FROM kb_folder_fts WHERE folder_id = ?')
  // 0.1.53（发布评审 20261227 P2）：INSERT 补齐 wiki 列——旧 6 列写法使 wiki_status
  // 落 NULL 且不入编译队列，重建后语义编译静默停用（裸正文检索不受影响）
  const ins = db.prepare("INSERT INTO kb_folder_fts (path, wiki, body, file_rel, folder_id, mtime, size, wiki_status, wiki_meta) VALUES (?, '', ?, ?, ?, ?, ?, 'none', NULL)")
  beginRetry(db)
  try {
    del.run(Number(f.id))
    for (const ent of collect.entries) {
      ins.run(bigramText(ent.rel), bigramText(ent.body.slice(0, KB_MAX_FILE_BYTES)), ent.rel, Number(f.id), String(Math.round(ent.mtimeMs)), String(ent.size))
    }
    db.exec('COMMIT')
  } catch (e2) { try { db.exec('ROLLBACK') } catch { /* 已回滚 */ } throw e2 }
  // 重建后入编译队列（wiki 置 none 后不会再被 folderSyncIndex 视为变更，必须显式入队）
  kbEnqueueWiki(db, collect.entries.map((ent) => ({ folderId: Number(f.id), folderPath: f.path, rel: ent.rel, name: ent.rel.split('/').pop() })))
  writeKbAudit(db, f, collect.entries.length, collect.took_ms)
  return ok({
    id: Number(f.id), files: collect.entries.length, scanned: collect.scanned,
    truncated: !!collect.truncated, took_ms: collect.took_ms, total_ms: Date.now() - started,
    poll_hint_ms: 1500,
    index: { files: db.prepare('SELECT count(*) AS n FROM kb_folder_fts WHERE folder_id = ?').get(Number(f.id)).n },
  })
}

function writeKbAudit(db, f, files, tookMs) {
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)')
    .run('kb.reindex', `kb_folder:${f.id}`, JSON.stringify({ files, took_ms: tookMs })) } catch { /* audit lag */ }
}

// ---- orgs 读 ----
function deptOut(db, d) {
  const userCount = Number(tryGet(db, 'SELECT COUNT(*) AS n FROM sys_user WHERE tenant_id = 1 AND dept_id = ?', d.id)?.n || 0)
  return {
    id: Number(d.id), parent_id: d.parent_id != null ? Number(d.parent_id) : null, code: d.code, name: d.name,
    sort: Number(d.sort || 0), status: d.status || 'active', leader_user_id: d.leader_user_id != null ? Number(d.leader_user_id) : null,
    level: Number(d.level || 1), user_count: userCount, created_at: isoZ(d.created_at), updated_at: isoZ(d.updated_at), children: [],
  }
}
export function orgsTree(db) {
  const rows = tryAll(db, 'SELECT * FROM sys_dept WHERE tenant_id = 1 ORDER BY sort, id')
  const nodes = new Map(rows.map((d) => [Number(d.id), deptOut(db, d)]))
  const roots = []
  for (const d of rows) {
    const node = nodes.get(Number(d.id))
    const pid = d.parent_id != null ? Number(d.parent_id) : null
    if (pid != null && nodes.has(pid)) nodes.get(pid).children.push(node)
    else roots.push(node)
  }
  return ok(roots)
}
export function orgsOptions(db) {
  return ok(tryAll(db, "SELECT id, name, parent_id, level FROM sys_dept WHERE tenant_id = 1 AND status = 'active' ORDER BY sort, id").map((d) => ({ id: Number(d.id), name: d.name, parent_id: d.parent_id != null ? Number(d.parent_id) : null, level: Number(d.level || 1) })))
}
export function orgUsers(db, id) {
  const d = tryGet(db, 'SELECT * FROM sys_dept WHERE tenant_id = 1 AND id = ?', Number(id))
  if (!d) return err(404, 40401, '部门不存在')
  const items = tryAll(db, 'SELECT id, username, name, status FROM sys_user WHERE tenant_id = 1 AND dept_id = ? ORDER BY id', d.id)
    .map((u) => ({ id: Number(u.id), username: u.username, name: u.name ?? null, status: u.status || 'active' }))
  return ok({ items })
}

// ---- configs（裸数组分组）----
function cfgOut(r) {
  return { cfg_key: r.cfg_key, cfg_value: r.cfg_value, value_type: r.value_type, description: r.description ?? null, updated_by: r.updated_by != null ? Number(r.updated_by) : null, updated_at: isoZ(r.updated_at) }
}
export function listConfigs(db) {
  const rows = tryAll(db, 'SELECT * FROM sys_config WHERE tenant_id = 1 ORDER BY group_code, cfg_key')
  const byGroup = new Map()
  for (const r of rows) {
    if (!byGroup.has(r.group_code)) byGroup.set(r.group_code, [])
    byGroup.get(r.group_code).push(cfgOut(r))
  }
  return ok([...byGroup.entries()].map(([group_code, items]) => ({ group_code, items })))
}

// ---- webapps 读 ----
function webappW(w, withHtml) {
  const out = { id: Number(w.id), title: w.title, description: w.description ?? null, source_agent_code: w.source_agent_code ?? null, source_artifact_id: w.source_artifact_id != null ? Number(w.source_artifact_id) : null, created_at: isoZ(w.created_at), updated_at: isoZ(w.updated_at) }
  if (withHtml) out.html = w.html ?? ''
  return out
}
export function listWebapps(db, q) {
  let rows = tryAll(db, 'SELECT * FROM webapp WHERE tenant_id = 1 ORDER BY id DESC')
  if (q && q.keyword) rows = rows.filter((w) => (w.title || '').includes(String(q.keyword)))
  if (q && q.agent_code) rows = rows.filter((w) => w.source_agent_code === String(q.agent_code))
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  const items = rows.slice((page - 1) * size, page * size).map((w) => ({
    ...webappW(w, false),
    data_file_count: Number(tryGet(db, "SELECT COUNT(*) AS n FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND kind = 'data'", w.id)?.n || 0),
  }))
  return ok({ items, total: rows.length, page, size })
}
export function webappOptions(db) {
  return ok({ items: tryAll(db, 'SELECT id, title FROM webapp WHERE tenant_id = 1 ORDER BY id DESC').map((w) => ({ id: Number(w.id), title: w.title })) })
}
export function getWebapp(db, id) {
  const w = tryGet(db, 'SELECT * FROM webapp WHERE tenant_id = 1 AND id = ?', Number(id))
  if (!w) return err(404, 40401, 'webapp 不存在')
  const files = tryAll(db, 'SELECT name, kind, provenance, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? ORDER BY id', w.id)
    .map((f) => ({ name: f.name, kind: f.kind ?? null, provenance: f.provenance ?? null, updated_at: isoZ(f.updated_at) }))
  return ok({ ...webappW(w, true), files })
}
export function getWebappLatest(db, id) {
  const w = tryGet(db, 'SELECT * FROM webapp WHERE tenant_id = 1 AND id = ?', Number(id))
  if (!w) return err(404, 40401, 'webapp 不存在')
  const files = {}
  for (const f of tryAll(db, 'SELECT name, updated_at FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ?', w.id)) files[f.name] = isoZ(f.updated_at)
  return ok({ id: Number(w.id), updated_at: isoZ(w.updated_at), files })
}
export function getWebappFile(db, id, name) {
  const f = tryGet(db, 'SELECT * FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ? AND name = ?', Number(id), String(name))
  if (!f) return err(404, 40401, '数据文件不存在')
  return ok({ name: f.name, kind: f.kind ?? null, content: f.content, updated_at: isoZ(f.updated_at) })
}

// ---- api-connections 读 ----
export function jobRuns(db, jobId, q) {
  const limit = Math.max(1, Math.min(Number((q && q.limit) || 50), 200))
  const rows = tryAll(db, 'SELECT * FROM api_sync_run WHERE tenant_id = 1 AND job_id = ? ORDER BY id DESC LIMIT ?', Number(jobId), limit)
  return ok({ items: rows.map((r) => ({
    id: Number(r.id), job_id: Number(r.job_id), job_code: r.job_code ?? null, conn_name: r.conn_name ?? null,
    trigger: r.trigger, started_at: isoZ(r.started_at), finished_at: isoZ(r.finished_at),
    duration_ms: Number(r.duration_ms ?? 0), http_status: r.http_status != null ? Number(r.http_status) : null,
    pages_fetched: Number(r.pages_fetched ?? 0), rows_fetched: Number(r.rows_fetched ?? 0), rows_written: Number(r.rows_written ?? 0),
    truncated: !!r.truncated, status: r.status, error: r.error ?? null, url_redacted: r.url_redacted ?? null,
    target_table: r.target_table ?? null, schema_drift: r.schema_drift != null ? !!r.schema_drift : null,
  })), total: rows.length })
}
export async function testApiConnection(db, dsId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, 'API 连接不存在')
  if (ds.type !== 'api') return err(400, 40001, '数据源不是 API 类型')
  const t0 = Date.now()
  try {
    const resp = await fetch(String(ds.host || '').replace(/\/$/, ''), { signal: AbortSignal.timeout(8000) })
    return ok({ success: resp.status < 500, latency_ms: Date.now() - t0, reason_code: resp.status < 500 ? 'ok' : 'unreachable' })
  } catch {
    return ok({ success: false, latency_ms: Date.now() - t0, reason_code: 'unreachable' })
  }
}

// ---- 分类导入模板（xlsx 二进制）----
export async function categoryImportTemplate() {
  const exporters = await import('./exporters.js')
  const out = await exporters.exportReport('xlsx', 'category-import-template',
    ['分组', '分类名称', '排序'],
    [['ai-brain', '示例分类', '1']], 'work/exports')
  const bytes = readFileSync(out.file)
  return raw(bytes, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', { 'Content-Disposition': 'attachment; filename=category-import-template.xlsx' })
}

// ---- i18n 读 ----
export function i18nBundle(db, locale) {
  const loc = String(locale || 'zh-CN')
  const out = {}
  for (const r of tryAll(db, 'SELECT ns, i18n_key, text FROM sys_i18n WHERE tenant_id = 1 AND locale = ?', loc)) {
    if (!out[r.ns]) out[r.ns] = {}
    out[r.ns][r.i18n_key] = r.text
  }
  return ok(out)
}
export function i18nNamespaces(db) {
  const rows = tryAll(db, 'SELECT ns, COUNT(*) AS n FROM sys_i18n WHERE tenant_id = 1 GROUP BY ns ORDER BY ns')
  return ok({ items: rows.map((r) => ({ ns: r.ns, count: Number(r.n) })) })
}
export function i18nEntries(db, q) {
  let rows = tryAll(db, 'SELECT * FROM sys_i18n WHERE tenant_id = 1 ORDER BY ns, i18n_key')
  if (q && q.ns) rows = rows.filter((r) => r.ns === String(q.ns))
  if (q && q.q) rows = rows.filter((r) => r.i18n_key.includes(String(q.q)) || r.text.includes(String(q.q)))
  const grouped = new Map()
  for (const r of rows) {
    const key = r.ns + '::' + r.i18n_key
    if (!grouped.has(key)) grouped.set(key, { ns: r.ns, key: r.i18n_key, texts: {}, source: r.source, updated_at: null })
    grouped.get(key).texts[r.locale] = r.text
  }
  const items = [...grouped.values()]
  if (q && q.missing_locale) {
    const ml = String(q.missing_locale)
    const all = tryAll(db, 'SELECT DISTINCT locale FROM sys_i18n WHERE tenant_id = 1').map((r) => r.locale)
    if (all.length) rows = rows.filter(() => true), void rows
    return ok({ items: items.filter((it) => it.texts[ml] == null), total: items.filter((it) => it.texts[ml] == null).length, page: 1, size: items.length })
  }
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 50))
  return ok({ items: items.slice((page - 1) * size, page * size), total: items.length, page, size })
}

// ---- memory / stats / health ----
function memTime(v) {
  if (v == null) return null
  return String(v).replace('T', ' ').slice(0, 16)
}
export function listMemory(db, q, userId = 1) {
  const page = Math.max(1, Number((q && q.page) || 1)), size = Math.max(1, Number((q && q.size) || 20))
  const kw = q && q.keyword ? String(q.keyword) : null
  let rows = tryAll(db, 'SELECT * FROM chat_memory WHERE tenant_id = 1 AND user_id = ? AND is_active = 1 ORDER BY id DESC', userId)
  if (kw) rows = rows.filter((m) => (m.content || '').includes(kw))
  const start = (page - 1) * size
  return ok({
    total: rows.length, page, size,
    items: rows.slice(start, start + size).map((m) => ({
      id: Number(m.id), content: m.content, content_tokens: m.content_tokens != null ? Number(m.content_tokens) : null,
      usage_count: m.usage_count != null ? Number(m.usage_count) : null,
      last_used_at: memTime(m.last_used_at), created_at: memTime(m.created_at),
    })),
  })
}
export function statsDashboard(db, q) {
  const days = Math.max(1, Math.min(Number((q && q.days) || 14), 90))
  const out = { days }
  const byDay = new Map(tryAll(db, `SELECT date(created_at) AS d, COUNT(*) AS n FROM publish_log WHERE created_at >= datetime('now', '-${days - 1} days') GROUP BY date(created_at)`).map((r) => [String(r.d), Number(r.n)]))
  const daily = []
  const today = new Date()
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(today.getTime() - i * 86400000).toISOString().slice(0, 10)
    daily.push({ date: d, count: byDay.get(d) || 0 })
  }
  out.publish = {
    daily,
    total_entries: Number(tryGet(db, 'SELECT COUNT(*) AS n FROM app_entry WHERE tenant_id = 1')?.n || 0),
    published: Number(tryGet(db, "SELECT COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 AND publish_status = 'published'")?.n || 0),
    by_category: tryAll(db, "SELECT COALESCE(c.name,'未分类') AS name, COUNT(*) AS n FROM app_entry e LEFT JOIN app_category c ON c.id = e.category_id WHERE e.tenant_id = 1 AND e.publish_status='published' GROUP BY c.id ORDER BY COUNT(*) DESC")
      .map((r) => ({ name: r.name, count: Number(r.n) })),
  }
  const top = tryAll(db, "SELECT tool, COUNT(*) AS calls, CAST(ROUND(100.0 * SUM(ok) / COUNT(*), 1) AS INT) AS ok_rate FROM tool_call_log WHERE created_at >= datetime('now', '-6 days') GROUP BY tool ORDER BY calls DESC LIMIT 8")
  const calls7d = Number(tryGet(db, "SELECT COUNT(*) AS n FROM tool_call_log WHERE created_at >= datetime('now', '-6 days')")?.n || 0)
  const ok7d = Number(tryGet(db, "SELECT COUNT(*) AS n FROM tool_call_log WHERE created_at >= datetime('now', '-6 days') AND ok = 1")?.n || 0)
  out.tools = { top: top.map((r) => ({ tool: String(r.tool), calls: Number(r.calls), ok_rate: r.ok_rate })), calls7d, ok_rate: calls7d ? Math.round(1000 * ok7d / calls7d) / 10 : null }
  out.knowledge = {
    bases: Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_base WHERE tenant_id = 1')?.n || 0),
    docs: Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1')?.n || 0),
    chunks: Number(tryGet(db, 'SELECT COUNT(*) AS n FROM kb_chunk WHERE tenant_id = 1')?.n || 0),
    embedding: 'degraded',
  }
  return ok(out)
}
export function healthRoot(home, startedAt, version) {
  const whPath = home ? join(home, 'data', 'm10warehouse.db') : 'data/m10warehouse.db'
  const dbUp = existsSync(home ? join(home, 'data', 'm10agent.db') : 'data/m10agent.db')
  return {
    status: dbUp ? 'ok' : 'degraded', db: dbUp ? 'up' : 'down', version,
    pid: process.pid, uptime_s: Math.round((Date.now() - startedAt) / 1000),
    db_path: home ? join(home, 'data', 'm10agent.db') : 'data/m10agent.db',
    warehouse: whPath,
  }
}

// ---- 旧版直出端点（写层同构）----
function tplOut(t) {
  return { id: Number(t.id), code: t.code, name: t.name, description: t.description ?? null, sql_text: t.sql_text, params: safeParse(t.params_json) || [], status: t.status || 'active', created_at: isoZ(t.created_at), updated_at: isoZ(t.updated_at) }
}
export function listDsGrants(db, dsId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const items = tryAll(db, 'SELECT * FROM datasource_grant WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id', ds.id)
    .map((g) => ({ id: Number(g.id), user_id: Number(g.user_id), username: 'admin', datasource_id: Number(ds.id), datasource_name: ds.name, created_at: isoZ(g.created_at) }))
  return ok(items)
}
export function listDsTemplates(db, dsId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const items = tryAll(db, 'SELECT * FROM sql_template WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id', ds.id).map(tplOut)
  return ok({ items })
}
export function listTableRegs(db, dsId) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  return ok(tryAll(db, 'SELECT id, table_name, created_at FROM datasource_table_reg WHERE tenant_id = 1 AND datasource_id = ? ORDER BY id', ds.id)
    .map((r) => ({ id: Number(r.id), table_name: r.table_name, created_at: isoZ(r.created_at) })))
}
export function listDsViewColumns(db, dsId, vid) {
  const ds = getDs(db, dsId)
  if (!ds) return err(404, 40401, '数据源不存在')
  const v = tryGet(db, 'SELECT * FROM datasource_view WHERE tenant_id = 1 AND id = ? AND datasource_id = ?', Number(vid), ds.id)
  if (!v) return err(404, 40401, '视图不存在')
  const cols = safeParse(v.columns_json) || []
  return ok({ columns: cols.map((c, i) => ({ name: typeof c === 'string' ? c : c.name, data_type: typeof c === 'object' && c ? c.data_type ?? null : null, is_nullable: typeof c === 'object' && c ? !!c.is_nullable : true, ordinal: i })) })
}
