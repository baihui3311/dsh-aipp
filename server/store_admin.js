// 管理写层（阶段 7 续2）：sys/categories + orgs + configs + i18n + memory
// + agents + apps + webapps + webapp-refresh-tasks + discovery。
// 出参/错误码对齐 Python 各 service（单用户 tenant=1、user_id=1）：
//   40001 参数 / 40303 内置保护 / 40401 不存在 / 40901 唯一冲突 / 40902 有关联。
import { join } from 'node:path'
import { isoZ } from './sqlite.js'

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message, data = null) { return { status, json: { code, message, data } } }
function now() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function tsNowIso() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function rand8() { return Math.random().toString(16).slice(2, 10).padEnd(8, '0') }
function writeAudit(db, action, target, detail) {
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)').run(action, target, JSON.stringify(detail ?? null)) } catch { /* audit table lag */ }
}
const AGENT_FLAGS = ['report_enabled', 'kb_write_enabled', 'user_pref_enabled', 'memory_enabled', 'skill_write_enabled', 'alert_write_enabled', 'task_write_enabled', 'api_write_enabled', 'mcp_write_enabled', 'skill_install_enabled']
const AGENT_FLAG_DEFAULTS = { report_enabled: true }
const CODE_RE_AGENT = /^[a-z0-9][a-z0-9-]{1,63}$/
const DEFAULT_ICON = '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/>'   // category_admin_service.DEFAULT_ICON

// 动态列探测缓存：ddl_sqlite 转换集与真实库列集存在差异（group_id/company_id 等）
const colCache = new Map()
function hasCol(db, table, col) {
  const key = table
  if (!colCache.has(key)) colCache.set(key, new Set(db.prepare(`PRAGMA table_info(${table})`).all().map((c) => c.name)))
  return colCache.get(key).has(col)
}

// ---- sys/categories（对齐 category_admin_service）----
export function createCategory(db, body) {
  const name = String(body.name || '').trim()
  if (!name) return err(400, 40001, '分类名称不能为空')
  if (name.length > 50) return err(400, 40001, '分类名称不能超过 50 字')
  let groupCode = body.group_code == null ? null : String(body.group_code)
  if (groupCode !== null && groupCode !== 'ai-brain') groupCode = null
  if (db.prepare('SELECT COUNT(*) AS n FROM app_category WHERE tenant_id = 1 AND name = ?').get(name).n)
    return err(409, 40901, `分类名称「${name}」已存在`)
  let code = 'cat_' + rand8()
  while (db.prepare('SELECT COUNT(*) AS n FROM app_category WHERE tenant_id = 1 AND code = ?').get(code).n) code = 'cat_' + rand8()
  const sort = Number(body.sort ?? 0)
  const t = tsNowIso()
  const vals = { tenant_id: 1, code, name, icon_svg: body.icon_svg || DEFAULT_ICON, sort, group_code: groupCode, group_id: body.group_id ?? null, company_id: body.company_id ?? null, enabled: 1, created_at: t, updated_at: t }
  const names = Object.keys(vals).filter((c) => c !== 'tenant_id' || hasCol(db, 'app_category', 'tenant_id'))
  const insertable = names.filter((c) => hasCol(db, 'app_category', c))
  db.prepare(`INSERT INTO app_category (${insertable.map((n) => '"' + n + '"').join(', ')}) VALUES (${insertable.map(() => '?').join(', ')})`)
    .run(...insertable.map((n) => vals[n]))
  const row = db.prepare('SELECT id FROM app_category WHERE code = ?').get(code)
  writeAudit(db, 'category.create', `category:${code}`, { name, group_code: groupCode, sort })
  return ok({ id: Number(row.id), code, name })
}

export function updateCategory(db, id, body) {
  const cat = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!cat) return err(404, 40401, '分类不存在')
  const sets = [], vals = [], changes = {}
  if (body.name != null) {
    const name = String(body.name).trim()
    if (!name || name.length > 50) return err(400, 40001, '分类名称 1-50 字')
    const dup = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND name = ? AND id != ?').get(name, cat.id)
    if (dup) return err(409, 40901, `分类名称「${name}」已存在`)
    sets.push('name = ?'); vals.push(name); changes.name = name
  }
  if (body.group_code !== undefined) { let g = body.group_code == null ? null : String(body.group_code); if (g !== null && g !== 'ai-brain') g = null; sets.push('group_code = ?'); vals.push(g); changes.group_code = g }
  if (body.sort != null) { sets.push('sort = ?'); vals.push(Number(body.sort)); changes.sort = Number(body.sort) }
  if (body.icon_svg !== undefined) { sets.push('icon_svg = ?'); vals.push(body.icon_svg || DEFAULT_ICON); changes.icon_svg = body.icon_svg ? 'set' : 'default' }
  if (body.enabled != null) { sets.push('enabled = ?'); vals.push(body.enabled ? 1 : 0); changes.enabled = !!body.enabled }
  if (body.group_id !== undefined && hasCol(db, 'app_category', 'group_id')) { sets.push('group_id = ?'); vals.push(body.group_id ?? null); changes.group_id = body.group_id ?? null }
  if (body.company_id !== undefined && hasCol(db, 'app_category', 'company_id')) { sets.push('company_id = ?'); vals.push(body.company_id ?? null); changes.company_id = body.company_id ?? null }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNowIso()); db.prepare(`UPDATE app_category SET ${sets.join(', ')} WHERE id = ?`).run(...vals, cat.id) }
  const cur = db.prepare('SELECT * FROM app_category WHERE id = ?').get(cat.id)
  writeAudit(db, 'category.update', `category:${cur.code}`, changes)
  return ok({ id: Number(cur.id), code: cur.code, name: cur.name, group_code: cur.group_code ?? null, group_id: cur.group_id ?? null, company_id: cur.company_id ?? null, sort: Number(cur.sort ?? 0), enabled: !!cur.enabled })
}

export function deleteCategory(db, id) {
  const cat = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!cat) return err(404, 40401, '分类不存在')
  const used = Number(db.prepare('SELECT COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 AND category_id = ?').get(cat.id).n)
  if (used) return err(409, 40902, `分类下仍有 ${used} 个应用条目`)
  try { db.prepare('DELETE FROM app_user_category WHERE category_id = ?').run(cat.id) } catch { /* table may lag */ }
  db.prepare('DELETE FROM app_category WHERE id = ?').run(cat.id)
  writeAudit(db, 'category.delete', `category:${cat.code}`, { name: cat.name })
  return ok({ deleted: true, code: cat.code })
}

// ---- orgs（对齐 org_service；sys_dept 层级 ≤3）----
function deptOut(db, d) {
  let userCount = 0
  try { userCount = Number(db.prepare('SELECT COUNT(*) AS n FROM sys_user WHERE tenant_id = 1 AND dept_id = ?').get(d.id).n) } catch { /* table may lag */ }
  return {
    id: Number(d.id), parent_id: d.parent_id != null ? Number(d.parent_id) : null, code: d.code, name: d.name,
    sort: Number(d.sort ?? 0), status: d.status || 'active', leader_user_id: d.leader_user_id != null ? Number(d.leader_user_id) : null,
    level: Number(d.level ?? 1), user_count: userCount,
    created_at: isoZ(d.created_at), updated_at: isoZ(d.updated_at),
  }
}
function deptLevel(db, parentId) {
  if (parentId == null) return 1
  const p = db.prepare('SELECT level FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(Number(parentId))
  return p ? Number(p.level || 1) + 1 : 1
}
export function createOrg(db, body) {
  const code = String(body.code || '').trim()
  const name = String(body.name || '').trim()
  if (!code || code.length > 50) return err(400, 40001, '编码 1-50 字')
  if (!name || name.length > 100) return err(400, 40001, '名称 1-100 字')
  if (db.prepare('SELECT id FROM sys_dept WHERE tenant_id = 1 AND code = ?').get(code)) return err(409, 40901, `编码 ${code} 已存在`)
  const parentId = body.parent_id == null ? null : Number(body.parent_id)
  if (parentId != null && !db.prepare('SELECT id FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(parentId)) return err(404, 40401, '父部门不存在')
  const level = deptLevel(db, parentId)
  if (level > 3) return err(400, 40001, '组织层级最多 3 级')
  const t = tsNowIso()
  db.prepare('INSERT INTO sys_dept (tenant_id, parent_id, code, name, sort, leader_user_id, status, created_at, updated_at, level) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
    .run(parentId, code, name, Number(body.sort ?? 0), body.leader_user_id ?? null, 'active', t, t, level)
  const row = db.prepare('SELECT * FROM sys_dept WHERE code = ? AND tenant_id = 1').get(code)
  writeAudit(db, 'org.create', `org:${code}`, { name, parent_id: parentId })
  return ok(deptOut(db, row))
}
export function updateOrg(db, id, body) {
  const d = db.prepare('SELECT * FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!d) return err(404, 40401, '部门不存在')
  const sets = [], vals = [], changes = {}
  if (body.name != null) { const n = String(body.name).trim(); if (!n || n.length > 100) return err(400, 40001, '名称 1-100 字'); sets.push('name = ?'); vals.push(n); changes.name = n }
  if (body.sort != null) { sets.push('sort = ?'); vals.push(Number(body.sort)); changes.sort = Number(body.sort) }
  if (body.leader_user_id !== undefined) { sets.push('leader_user_id = ?'); vals.push(body.leader_user_id ?? null); changes.leader_user_id = body.leader_user_id ?? null }
  if (body.code != null) {
    const c = String(body.code).trim()
    if (!c || c.length > 50) return err(400, 40001, '编码 1-50 字')
    if (db.prepare('SELECT id FROM sys_dept WHERE tenant_id = 1 AND code = ? AND id != ?').get(c, d.id)) return err(409, 40901, `编码 ${c} 已存在`)
    sets.push('code = ?'); vals.push(c); changes.code = c
  }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNowIso()); db.prepare(`UPDATE sys_dept SET ${sets.join(', ')} WHERE id = ?`).run(...vals, d.id) }
  writeAudit(db, 'org.update', `org:${d.code}`, changes)
  return ok(deptOut(db, db.prepare('SELECT * FROM sys_dept WHERE id = ?').get(d.id)))
}
export function moveOrg(db, id, body) {
  const d = db.prepare('SELECT * FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!d) return err(404, 40401, '部门不存在')
  const newParent = body.new_parent_id == null ? null : Number(body.new_parent_id)
  if (newParent != null) {
    if (!db.prepare('SELECT id FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(newParent)) return err(404, 40401, '目标部门不存在')
    // 成环：沿父链走，遇自身即环
    let cur = newParent, hops = 0
    while (cur != null && hops < 5) {
      if (Number(cur) === Number(d.id)) return err(400, 40001, '不能移动到自身子树下')
      const p = db.prepare('SELECT parent_id FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(cur)
      cur = p ? p.parent_id : null
      hops++
    }
  }
  const level = deptLevel(db, newParent)
  if (level > 3) return err(400, 40001, '组织层级最多 3 级')
  db.prepare('UPDATE sys_dept SET parent_id = ?, level = ?, updated_at = ? WHERE id = ?').run(newParent, level, tsNowIso(), d.id)
  // 子树 level 重算（≤3 层结构，直接刷两层）
  for (const c of db.prepare('SELECT id FROM sys_dept WHERE tenant_id = 1 AND parent_id = ?').all(d.id)) {
    db.prepare('UPDATE sys_dept SET level = ?, updated_at = ? WHERE id = ?').run(level + 1, tsNowIso(), c.id)
    for (const g of db.prepare('SELECT id FROM sys_dept WHERE parent_id = ?').all(c.id)) {
      db.prepare('UPDATE sys_dept SET level = ?, updated_at = ? WHERE id = ?').run(level + 2, tsNowIso(), g.id)
    }
  }
  writeAudit(db, 'org.move', `org:${d.code}`, { new_parent_id: newParent })
  return ok(deptOut(db, db.prepare('SELECT * FROM sys_dept WHERE id = ?').get(d.id)))
}
export function setOrgStatus(db, id, body) {
  const d = db.prepare('SELECT * FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!d) return err(404, 40401, '部门不存在')
  const status = String(body.status || '')
  if (status !== 'active' && status !== 'disabled') return err(400, 40001, 'status 仅支持 active/disabled')
  if (status !== d.status) {
    db.prepare('UPDATE sys_dept SET status = ?, updated_at = ? WHERE id = ?').run(status, tsNowIso(), d.id)
    writeAudit(db, status === 'active' ? 'org.enable' : 'org.disable', `org:${d.code}`, { status })
  }
  return ok(deptOut(db, db.prepare('SELECT * FROM sys_dept WHERE id = ?').get(d.id)))
}
export function deleteOrg(db, id) {
  const d = db.prepare('SELECT * FROM sys_dept WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!d) return err(404, 40401, '部门不存在')
  const children = Number(db.prepare('SELECT COUNT(*) AS n FROM sys_dept WHERE tenant_id = 1 AND parent_id = ?').get(d.id).n)
  if (children) return err(400, 40001, `存在 ${children} 个子部门，先删除子部门`, )
  db.prepare('DELETE FROM sys_dept WHERE id = ?').run(d.id)
  writeAudit(db, 'org.delete', `org:${d.code}`, { name: d.name })
  return ok({ deleted: true })
}

// ---- configs（对齐 sys_config_service；种子管控键禁删）----
const PROTECTED_KEYS = new Set(['command.confirm_expire_hours', 'data_scope.enforce', 'skill.upload_max_mb', 'skill.zip_max_entries'])
const VALUE_TYPES = new Set(['string', 'int', 'bool', 'json'])
function cfgValueCheck(valueType, value) {
  if (valueType === 'int') return String(Number(value)) === String(value).trim()
  if (valueType === 'bool') return value === 'true' || value === 'false' || value === true || value === false
  if (valueType === 'json') { try { JSON.parse(value); return true } catch { return false } }
  return true
}
function cfgOut(r) {
  return { cfg_key: r.cfg_key, cfg_value: r.cfg_value, value_type: r.value_type, description: r.description ?? null, updated_by: r.updated_by != null ? Number(r.updated_by) : null, updated_at: isoZ(r.updated_at) }
}
export function createConfig(db, body) {
  const group = String(body.group_code || '').trim(), key = String(body.cfg_key || '').trim(), value = body.cfg_value == null ? '' : String(body.cfg_value)
  if (!group || group.length > 50) return err(400, 40001, 'group_code 1-50 字')
  if (!key || key.length > 100) return err(400, 40001, 'cfg_key 1-100 字')
  if (!value) return err(400, 40001, 'cfg_value 不能为空')
  const vt = body.value_type || 'string'
  if (!VALUE_TYPES.has(vt)) return err(400, 40001, `value_type 仅支持 string/int/bool/json`)
  if (!cfgValueCheck(vt, value)) return err(400, 40001, `值与类型 ${vt} 不匹配`)
  if (db.prepare('SELECT id FROM sys_config WHERE tenant_id = 1 AND group_code = ? AND cfg_key = ?').get(group, key)) return err(409, 40901, `配置键 ${group}.${key} 已存在`)
  const desc = body.description == null ? null : String(body.description).slice(0, 300)
  db.prepare('INSERT INTO sys_config (tenant_id, group_code, cfg_key, cfg_value, value_type, description, updated_by, updated_at) VALUES (1, ?, ?, ?, ?, ?, 1, ?)')
    .run(group, key, value, vt, desc, tsNowIso())
  const row = db.prepare('SELECT * FROM sys_config WHERE group_code = ? AND cfg_key = ? AND tenant_id = 1').get(group, key)
  writeAudit(db, 'config.create', `config:${group}.${key}`, { value_type: vt })
  return ok(cfgOut(row))
}
export function updateConfig(db, group, key, body) {
  const row = db.prepare('SELECT * FROM sys_config WHERE tenant_id = 1 AND group_code = ? AND cfg_key = ?').get(String(group), String(key))
  if (!row) return err(404, 40401, '配置不存在')
  const value = body.cfg_value == null ? '' : String(body.cfg_value)
  if (!value) return err(400, 40001, 'cfg_value 不能为空')
  if (!cfgValueCheck(row.value_type, value)) return err(400, 40001, `值与类型 ${row.value_type} 不匹配`)
  const old = row.cfg_value
  db.prepare('UPDATE sys_config SET cfg_value = ?, updated_by = 1, updated_at = ? WHERE id = ?').run(value, tsNowIso(), row.id)
  writeAudit(db, 'config.update', `config:${group}.${key}`, { old, new: value })
  return ok(cfgOut(db.prepare('SELECT * FROM sys_config WHERE id = ?').get(row.id)))
}
export function deleteConfig(db, group, key) {
  const gk = String(key)
  if (PROTECTED_KEYS.has(gk)) return err(400, 40001, '种子管控键禁止删除')
  const row = db.prepare('SELECT * FROM sys_config WHERE tenant_id = 1 AND group_code = ? AND cfg_key = ?').get(String(group), gk)
  if (!row) return err(404, 40401, '配置不存在')
  db.prepare('DELETE FROM sys_config WHERE id = ?').run(row.id)
  writeAudit(db, 'config.delete', `config:${group}.${gk}`, null)
  return ok({ deleted: true })
}

// ---- i18n（对齐 i18n_service；seed 无内置语料时 added=0）----
export function upsertI18n(db, body) {
  const ns = String(body.ns || '').trim(), key = String(body.key || '').trim(), locale = String(body.locale || ''), text = String(body.text || '')
  if (!ns || ns.length > 50) return err(400, 40001, 'ns 1-50 字')
  if (!key || key.length > 200) return err(400, 40001, 'key 1-200 字')
  if (locale !== 'zh-CN' && locale !== 'en-US') return err(400, 40001, 'locale 仅支持 zh-CN/en-US')
  if (!text || text.length > 500) return err(400, 40001, 'text 1-500 字')
  const row = db.prepare('SELECT id FROM sys_i18n WHERE tenant_id = 1 AND ns = ? AND i18n_key = ? AND locale = ?').get(ns, key, locale)
  if (row) db.prepare("UPDATE sys_i18n SET text = ?, source = 'manual', updated_at = ? WHERE id = ?").run(text, tsNowIso(), row.id)
  else db.prepare("INSERT INTO sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at) VALUES (1, ?, ?, ?, ?, 'manual', ?)").run(ns, key, locale, text, tsNowIso())
  writeAudit(db, 'i18n.update', `i18n:${ns}:${key}:${locale}`, { text: text.slice(0, 50) })
  return ok({ ns, key, locale, text, source: 'manual' })
}
export function seedI18n() { return ok({ added: 0 }) }

// ---- memory（登录态自助）----
export function deleteMemory(db, id, userId = 1) {
  const r = db.prepare('DELETE FROM chat_memory WHERE tenant_id = 1 AND user_id = ? AND id = ?').run(userId, Number(id))
  return ok({ deleted: Number(r.changes) > 0 })
}
export function clearMemory(db, userId = 1) {
  const r = db.prepare('DELETE FROM chat_memory WHERE tenant_id = 1 AND user_id = ?').run(userId)
  return ok({ removed: Number(r.changes) })
}
export function consolidateMemory(db, userId = 1) {
  let active = 0
  try { active = Number(db.prepare('SELECT COUNT(*) AS n FROM chat_memory WHERE tenant_id = 1 AND user_id = ?').get(userId).n) } catch { /* table may lag */ }
  if (active < 120) return ok({ scheduled: false, active_count: active, message: 'active memories below threshold, skip' })
  return ok({ scheduled: false, active_count: active })
}

// ---- agents（对齐 agent_service；version 快照）----
function agentOut(db, a) {
  const skills = (() => {
    try {
      return db.prepare('SELECT s.id, s.code, s.name FROM agent_skill_binding b JOIN skill s ON s.id = b.skill_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY s.id').all(a.id)
        .map((s) => ({ id: Number(s.id), code: s.code, name: s.name }))
    } catch { return [] }
  })()
  const webapps = (() => {
    try {
      return db.prepare('SELECT w.id, w.title FROM agent_webapp_binding b JOIN webapp w ON w.id = b.webapp_id WHERE b.tenant_id = 1 AND b.agent_id = ? ORDER BY w.id').all(a.id)
        .map((w) => ({ id: Number(w.id), title: w.title }))
    } catch { return [] }
  })()
  let entryCount = 0
  try { entryCount = Number(db.prepare("SELECT COUNT(*) AS n FROM app_entry WHERE tenant_id = 1 AND agent_code = ?").get(a.code).n) } catch { /* table may lag */ }
  const out = { id: Number(a.id), code: a.code, name: a.name, category_code: a.category_code ?? null, model: a.model ?? null, channel_code: a.channel_code ?? null, status: a.status || 'draft', version: Number(a.version ?? 1), updated_at: isoZ(a.updated_at), entry_count: entryCount, skills, webapps }
  for (const f of AGENT_FLAGS) out[f] = !!(a[f] ?? AGENT_FLAG_DEFAULTS[f])
  return out
}
function agentSnapshot(db, agentId, version, note) {
  const a = db.prepare('SELECT * FROM agent WHERE id = ?').get(agentId)
  const def = {}
  for (const c of ['code', 'name', 'category_code', 'model', 'system_prompt', 'welcome_prompt', 'guardrails_json', 'status', 'channel_code', ...AGENT_FLAGS]) def[c] = a[c] ?? null
  try { db.prepare('INSERT INTO agent_version (agent_id, version, definition_json, change_note, created_by, created_at) VALUES (?, ?, ?, ?, 1, ?)').run(agentId, version, JSON.stringify(def), note ?? null, tsNowIso()) } catch { /* table may lag */ }
}
export function createAgent(db, body) {
  const code = String(body.code || '').trim()
  if (!code || !CODE_RE_AGENT.test(code)) return err(400, 40001, '编码 2-64 字（小写字母/数字开头，小写字母/数字/-）')
  if (!body.name || !String(body.name).trim()) return err(400, 40001, 'name 必填')
  if (db.prepare('SELECT id FROM agent WHERE tenant_id = 1 AND code = ?').get(code)) return err(409, 40901, `编码 ${code} 已存在`)
  if (body.system_prompt == null || !String(body.system_prompt).trim()) return err(400, 40001, 'system_prompt 必填')
  if (body.guardrails_json != null) { try { JSON.parse(String(body.guardrails_json)) } catch { return err(400, 40001, 'guardrails_json 须为合法 JSON 串') } }
  for (const sid of body.skill_ids || []) if (!db.prepare('SELECT id FROM skill WHERE tenant_id = 1 AND id = ?').get(Number(sid))) return err(400, 40001, `技能 ${sid} 不存在`)
  const t = tsNowIso()
  const flags = {}
  for (const f of AGENT_FLAGS) flags[f] = body[f] == null ? (AGENT_FLAG_DEFAULTS[f] ? 1 : 0) : (body[f] ? 1 : 0)
  db.prepare(`INSERT INTO agent (tenant_id, code, name, category_code, model, system_prompt, welcome_prompt, guardrails_json, status, version, created_by, created_at, updated_at, ${AGENT_FLAGS.join(', ')})
    VALUES (1, ?, ?, ?, ?, ?, ?, ?, 'draft', 1, 1, ?, ?, ${AGENT_FLAGS.map(() => '?').join(', ')})`)
    .run(code, String(body.name).slice(0, 100), body.category_code ?? null, body.model ?? null, String(body.system_prompt), body.welcome_prompt ?? null, body.guardrails_json ?? null, t, t, ...AGENT_FLAGS.map((f) => flags[f]))
  const a = db.prepare('SELECT * FROM agent WHERE code = ? AND tenant_id = 1').get(code)
  applyAgentBindings(db, a.id, body.skill_ids, body.webapp_ids)
  agentSnapshot(db, a.id, 1, body.change_note ?? null)
  writeAudit(db, 'agent.create', `agent:${code}`, { name: a.name })
  return ok(agentOut(db, db.prepare('SELECT * FROM agent WHERE id = ?').get(a.id)))
}
function applyAgentBindings(db, agentId, skillIds, webappIds) {
  if (Array.isArray(skillIds)) {
    try {
      db.prepare('DELETE FROM agent_skill_binding WHERE tenant_id = 1 AND agent_id = ?').run(agentId)
      for (const sid of skillIds) db.prepare('INSERT INTO agent_skill_binding (tenant_id, agent_id, skill_id, created_by) VALUES (1, ?, ?, 1)').run(agentId, Number(sid))
    } catch { /* table may lag */ }
  }
  if (Array.isArray(webappIds)) {
    try {
      db.prepare('DELETE FROM agent_webapp_binding WHERE tenant_id = 1 AND agent_id = ?').run(agentId)
      for (const wid of webappIds) db.prepare('INSERT INTO agent_webapp_binding (tenant_id, agent_id, webapp_id, created_by) VALUES (1, ?, ?, 1)').run(agentId, Number(wid))
    } catch { /* table may lag */ }
  }
}
export function updateAgent(db, id, body) {
  const a = db.prepare('SELECT * FROM agent WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!a) return err(404, 40401, '智能体不存在')
  if (body.code != null && String(body.code) !== a.code) return err(400, 40001, 'code 不可修改')
  const sets = [], vals = [], changes = {}
  const strFields = { name: 100, category_code: 50, model: 100, welcome_prompt: 500 }
  for (const [f, cap] of Object.entries(strFields)) {
    if (body[f] != null) { sets.push(`${f} = ?`); vals.push(String(body[f]).slice(0, cap)); changes[f] = String(body[f]).slice(0, cap) }
  }
  if (body.system_prompt != null) { sets.push('system_prompt = ?'); vals.push(String(body.system_prompt)); changes.system_prompt = 'updated' }
  if (body.guardrails_json !== undefined) {
    if (body.guardrails_json != null) { try { JSON.parse(String(body.guardrails_json)) } catch { return err(400, 40001, 'guardrails_json 须为合法 JSON 串') } }
    sets.push('guardrails_json = ?'); vals.push(body.guardrails_json ?? null); changes.guardrails_json = 'updated'
  }
  for (const f of AGENT_FLAGS) if (body[f] != null) { sets.push(`${f} = ?`); vals.push(body[f] ? 1 : 0); changes[f] = !!body[f] }
  for (const sid of body.skill_ids || []) if (!db.prepare('SELECT id FROM skill WHERE tenant_id = 1 AND id = ?').get(Number(sid))) return err(400, 40001, `技能 ${sid} 不存在`)
  if (sets.length) {
    sets.push('updated_at = ?'); vals.push(tsNowIso())
    db.prepare(`UPDATE agent SET ${sets.join(', ')} WHERE id = ?`).run(...vals, a.id)
  }
  applyAgentBindings(db, a.id, body.skill_ids, body.webapp_ids)
  const cur = db.prepare('SELECT * FROM agent WHERE id = ?').get(a.id)
  if (sets.length || Array.isArray(body.skill_ids) || Array.isArray(body.webapp_ids)) {
    const v = Number(cur.version || 1) + 1
    db.prepare('UPDATE agent SET version = ? WHERE id = ?').run(v, a.id)
    agentSnapshot(db, a.id, v, body.change_note ?? null)
  }
  writeAudit(db, 'agent.update', `agent:${a.code}`, changes)
  return ok(agentOut(db, db.prepare('SELECT * FROM agent WHERE id = ?').get(a.id)))
}
export function publishAgent(db, id) {
  const a = db.prepare('SELECT * FROM agent WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!a) return err(404, 40401, '智能体不存在')
  if (a.status !== 'published') db.prepare("UPDATE agent SET status = 'published', updated_at = ? WHERE id = ?").run(tsNowIso(), a.id)
  writeAudit(db, 'agent.publish', `agent:${a.code}`, null)
  return ok(agentOut(db, db.prepare('SELECT * FROM agent WHERE id = ?').get(a.id)))
}
export function offlineAgent(db, id) {
  const a = db.prepare('SELECT * FROM agent WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!a) return err(404, 40401, '智能体不存在')
  if (a.code === 'general-agent') return err(403, 40303, '内置智能体不可下线')
  db.prepare("UPDATE agent SET status = 'offline', updated_at = ? WHERE id = ?").run(tsNowIso(), a.id)
  writeAudit(db, 'agent.offline', `agent:${a.code}`, null)
  return ok(agentOut(db, db.prepare('SELECT * FROM agent WHERE id = ?').get(a.id)))
}

// ---- apps（对齐 app_publish_service.create_app/update_app）----
function appOut(db, e) {
  const agent = db.prepare('SELECT name, status FROM agent WHERE tenant_id = 1 AND code = ?').get(e.agent_code) || {}
  const cat = e.category_id != null ? db.prepare('SELECT name FROM app_category WHERE id = ?').get(Number(e.category_id)) : null
  let visibility = { mode: 'all', role_codes: [] }
  try { const v = JSON.parse(e.visibility_json || '{}'); visibility = { mode: v.mode || 'all', role_codes: v.role_ids || v.role_codes || [] } } catch { /* default */ }
  return {
    id: Number(e.id), agent_code: e.agent_code, agent_name: agent.name ?? null,
    category_id: e.category_id != null ? Number(e.category_id) : null, category_name: cat ? cat.name : null,
    display_name: e.display_name ?? null, icon_svg: e.icon_svg ?? null, welcome_prompt: e.welcome_prompt ?? null,
    preset_prompts: e.preset_prompts_json ? JSON.parse(e.preset_prompts_json) : [],
    tools_enabled: !!(e.tools_enabled ?? 1), chat_input_enabled: !!(e.chat_input_enabled ?? 1),
    visibility, publish_status: e.publish_status || 'draft', published_at: isoZ(e.published_at),
    sort: Number(e.sort ?? 0), updated_at: isoZ(e.updated_at),
  }
}
function appBodyChecks(body) {
  const presets = body.preset_prompts == null ? null : body.preset_prompts.map((p) => String(p))
  if (presets) {
    if (presets.length > 4) return 'preset_prompts 最多 4 条'
    for (const p of presets) { if (!p.trim()) return 'preset_prompts 含空白项'; if (p.length > 50) return 'preset_prompts 单条 ≤50 字' }
  }
  if (body.visibility != null) {
    const mode = body.visibility && body.visibility.mode
    if (mode !== 'all' && mode !== 'roles') return 'visibility.mode 仅支持 all/roles'
  }
  return null
}
function appUpsert(db, body, existing) {
  const agentCode = String(body.agent_code || '')
  if (!agentCode) return err(400, 40001, 'agent_code 必填')
  const agent = db.prepare('SELECT * FROM agent WHERE tenant_id = 1 AND code = ?').get(agentCode)
  if (!agent) return err(404, 40401, '智能体不存在')
  if (body.category_id == null) return err(400, 40001, 'category_id 必填')
  const cat = db.prepare('SELECT * FROM app_category WHERE tenant_id = 1 AND id = ?').get(Number(body.category_id))
  if (!cat) return err(400, 40001, '分类不存在')
  const bad = appBodyChecks(body)
  if (bad) return err(400, 40001, bad)
  const visibilityJson = JSON.stringify(body.visibility || { mode: 'all' })
  const display = body.display_name == null ? agent.name : String(body.display_name).slice(0, 100)
  const presets = body.preset_prompts == null ? null : JSON.stringify(body.preset_prompts.map((p) => String(p)))
  if (existing) {
    db.prepare('UPDATE app_entry SET category_id = ?, agent_code = ?, display_name = ?, icon_svg = ?, welcome_prompt = ?, preset_prompts_json = ?, tools_enabled = ?, chat_input_enabled = ?, visibility_json = ?, sort = ?, updated_at = ? WHERE id = ?')
      .run(cat.id, agentCode, display, body.icon_svg ?? existing.icon_svg ?? null, body.welcome_prompt ?? null, presets, body.tools_enabled === false ? 0 : 1, body.chat_input_enabled === false ? 0 : 1, visibilityJson, Number(body.sort ?? existing.sort ?? 0), tsNowIso(), existing.id)
    writeAudit(db, 'app.update', `app:${existing.id}`, { agent_code: agentCode })
    return ok(appOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(existing.id)))
  }
  db.prepare(`INSERT INTO app_entry (tenant_id, category_id, agent_code, sort, visibility_json, publish_status, published_at, created_at, updated_at, display_name, icon_svg, welcome_prompt, preset_prompts_json, tools_enabled, chat_input_enabled, kind, webapp_id, source)
    VALUES (1, ?, ?, ?, ?, 'draft', NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'catalog')`)
    .run(cat.id, agentCode, Number(body.sort ?? 0), visibilityJson, tsNowIso(), tsNowIso(), display, body.icon_svg ?? null, body.welcome_prompt ?? null, presets, body.tools_enabled === false ? 0 : 1, body.chat_input_enabled === false ? 0 : 1, 'agent')
  const id = Number(db.prepare('SELECT id FROM app_entry ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'app.create', `app:${id}`, { agent_code: agentCode })
  return ok(appOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(id)))
}
export function createApp(db, body) {
  const agent0 = db.prepare('SELECT id FROM agent WHERE tenant_id = 1 AND code = ?').get(String(body.agent_code || ''))
  if (agent0) {
    const dup = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND agent_code = ? AND category_id = ?').get(String(body.agent_code), Number(body.category_id))
    if (dup) return appUpsert(db, body, dup)   // 同(category,agent_code) 复用替换（publish_status 不变）
  }
  return appUpsert(db, body, null)
}
export function updateApp(db, id, body) {
  const e = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!e) return err(404, 40401, '应用不存在')
  return appUpsert(db, body, e)
}
export function publishApp(db, id) {
  const e = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!e) return err(404, 40401, '应用不存在')
  const agent = db.prepare('SELECT status FROM agent WHERE tenant_id = 1 AND code = ?').get(e.agent_code)
  if (!agent || agent.status !== 'published') return err(400, 40001, '所属智能体未发布，先发布智能体')
  db.prepare("UPDATE app_entry SET publish_status = 'published', published_at = COALESCE(published_at, ?), updated_at = ? WHERE id = ?").run(tsNowIso(), tsNowIso(), e.id)
  writeAudit(db, 'app.publish', `app:${e.id}`, null)
  return ok(appOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(e.id)))
}
export function offlineApp(db, id) {
  const e = db.prepare('SELECT * FROM app_entry WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!e) return err(404, 40401, '应用不存在')
  db.prepare("UPDATE app_entry SET publish_status = 'offline', updated_at = ? WHERE id = ?").run(tsNowIso(), e.id)
  writeAudit(db, 'app.offline', `app:${e.id}`, null)
  return ok(appOut(db, db.prepare('SELECT * FROM app_entry WHERE id = ?').get(e.id)))
}

// ---- webapps（对齐 webapp_service；artifact html 落 webapp）----
export function createWebapp(db, body) {
  const artifactId = Number(body.artifact_id || 0)
  if (artifactId < 1) return err(400, 40001, 'artifact_id 必填')
  const art = db.prepare('SELECT * FROM artifact WHERE tenant_id = 1 AND id = ?').get(artifactId)
  if (!art) return err(400, 40001, `产物 ${artifactId} 不存在或非 html 产物`)
  const title = body.title == null || !String(body.title).trim() ? String(art.title || '未命名产物') : String(body.title).slice(0, 200)
  const t = tsNowIso()
  db.prepare('INSERT INTO webapp (tenant_id, title, description, source_agent_code, source_artifact_id, html, created_by, created_at, updated_at) VALUES (1, ?, ?, ?, ?, ?, 1, ?, ?)')
    .run(title, body.description ?? null, art.kind === 'report' ? null : null, artifactId, '', t, t)
  const id = Number(db.prepare('SELECT id FROM webapp ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'webapp.publish', `webapp:${id}`, { title, artifact_id: artifactId })
  return ok({ id, title, description: body.description ?? null, source_agent_code: null, source_artifact_id: artifactId, created_at: isoZ(t), updated_at: isoZ(t) })
}
export function updateWebapp(db, id, body) {
  const w = db.prepare('SELECT * FROM webapp WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!w) return err(404, 40401, 'webapp 不存在')
  const sets = [], vals = []
  if (body.title != null) { sets.push('title = ?'); vals.push(String(body.title).slice(0, 200)) }
  if (body.description !== undefined) { sets.push('description = ?'); vals.push(body.description == null ? null : String(body.description).slice(0, 500)) }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNowIso()); db.prepare(`UPDATE webapp SET ${sets.join(', ')} WHERE id = ?`).run(...vals, w.id) }
  const cur = db.prepare('SELECT * FROM webapp WHERE id = ?').get(w.id)
  writeAudit(db, 'webapp.update', `webapp:${w.id}`, { changed: sets.length })
  return ok({ id: Number(cur.id), title: cur.title, description: cur.description ?? null, source_agent_code: cur.source_agent_code ?? null, source_artifact_id: cur.source_artifact_id != null ? Number(cur.source_artifact_id) : null, created_at: isoZ(cur.created_at), updated_at: isoZ(cur.updated_at) })
}
export function deleteWebapp(db, id) {
  const w = db.prepare('SELECT * FROM webapp WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!w) return err(404, 40401, 'webapp 不存在')
  try { db.prepare('DELETE FROM agent_webapp_binding WHERE tenant_id = 1 AND webapp_id = ?').run(w.id) } catch { /* table may lag */ }
  db.prepare('DELETE FROM webapp_file WHERE tenant_id = 1 AND webapp_id = ?').run(w.id)
  db.prepare('DELETE FROM webapp WHERE id = ?').run(w.id)
  writeAudit(db, 'webapp.delete', `webapp:${w.id}`, { title: w.title })
  return ok({ id: Number(id) })
}

// ---- webapp-refresh-tasks（对齐 webapp_refresh.py；SQLite 幂等建表）----
function ensureRefreshTable(db) {
  const t = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
  if (!t.has('webapp_refresh_task')) db.exec(`CREATE TABLE IF NOT EXISTS webapp_refresh_task (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, webapp_id INTEGER NOT NULL,
    datasource_id INTEGER NOT NULL, sql TEXT NOT NULL, interval_minutes INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1, row_limit INTEGER NOT NULL DEFAULT 500,
    last_run_at DATETIME, last_status NVARCHAR(20), last_error TEXT, created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)`)
}
function sqlGuard(sql) {
  const s = String(sql || '').trim().toLowerCase()
  return s.startsWith('select') || s.startsWith('with')
}
export function createRefreshTask(db, body) {
  ensureRefreshTable(db)
  if (!body.webapp_id || !db.prepare('SELECT id FROM webapp WHERE tenant_id = 1 AND id = ?').get(Number(body.webapp_id))) return err(400, 40001, 'webapp_id 不存在')
  if (!body.datasource_id || !db.prepare('SELECT id FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(body.datasource_id))) return err(400, 40001, '数据源不存在')
  if (!sqlGuard(body.sql)) return err(400, 40001, '仅允许 SELECT/WITH 查询')
  const interval = Math.max(1, Number(body.interval_minutes ?? 60))
  const rowLimit = Math.max(1, Math.min(Number(body.row_limit ?? 500), 500))
  db.prepare('INSERT INTO webapp_refresh_task (tenant_id, webapp_id, datasource_id, sql, interval_minutes, enabled, row_limit) VALUES (1, ?, ?, ?, ?, ?, ?)')
    .run(Number(body.webapp_id), Number(body.datasource_id), String(body.sql), interval, body.enabled === false ? 0 : 1, rowLimit)
  return ok({ id: Number(db.prepare('SELECT id FROM webapp_refresh_task ORDER BY id DESC LIMIT 1').get().id) })
}
export function updateRefreshTask(db, id, body) {
  ensureRefreshTable(db)
  const t = db.prepare('SELECT * FROM webapp_refresh_task WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!t) return err(404, 40401, '刷新任务不存在')
  const sets = [], vals = []
  if (body.datasource_id != null) {
    if (!db.prepare('SELECT id FROM datasource WHERE tenant_id = 1 AND id = ?').get(Number(body.datasource_id))) return err(400, 40001, '数据源不存在')
    sets.push('datasource_id = ?'); vals.push(Number(body.datasource_id))
  }
  if (body.sql != null) { if (!sqlGuard(body.sql)) return err(400, 40001, '仅允许 SELECT/WITH 查询'); sets.push('sql = ?'); vals.push(String(body.sql)) }
  if (body.interval_minutes != null) { sets.push('interval_minutes = ?'); vals.push(Math.max(1, Number(body.interval_minutes))) }
  if (body.enabled != null) { sets.push('enabled = ?'); vals.push(body.enabled ? 1 : 0) }
  if (body.row_limit != null) { sets.push('row_limit = ?'); vals.push(Math.max(1, Math.min(Number(body.row_limit), 500))) }
  if (sets.length) db.prepare(`UPDATE webapp_refresh_task SET ${sets.join(', ')} WHERE id = ?`).run(...vals, t.id)
  return ok({ id: Number(id) })
}
export function deleteRefreshTask(db, id) {
  ensureRefreshTable(db)
  const t = db.prepare('SELECT * FROM webapp_refresh_task WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!t) return err(404, 40401, '刷新任务不存在')
  db.prepare('DELETE FROM webapp_refresh_task WHERE id = ?').run(t.id)
  return ok({ id: Number(id), deleted: true })
}

// ---- webapp-dsh-binds（0.1.40：发布产物 ↔ DSH 自动化任务 绑定）----
// 绑定存本地库（dsh_id+session_id 指向宿主 schedule 服务的任务）；宿主任务本体
// 在 DSH 侧管理，这里只维护「哪个产物用哪个自动化任务」的对应关系。
function ensureDshBindTable(db) {
  const t = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
  if (!t.has('webapp_dsh_bind')) {
    db.exec(`CREATE TABLE IF NOT EXISTS webapp_dsh_bind (
      id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1,
      entry_id INTEGER NOT NULL, webapp_id INTEGER,
      dsh_id TEXT NOT NULL, session_id TEXT NOT NULL,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      CONSTRAINT UQ_dsh_bind UNIQUE (entry_id, dsh_id))`)
    return
  }
  // 0.1.40 迁移：webapp_id 键 → entry_id 键（覆盖智能体等无 webapp 类型）；旧表为测试期数据，直接重建
  const cols = new Set(db.prepare('PRAGMA table_info(webapp_dsh_bind)').all().map((c) => c.name))
  if (!cols.has('entry_id')) {
    db.exec('DROP TABLE webapp_dsh_bind')
    db.exec(`CREATE TABLE IF NOT EXISTS webapp_dsh_bind (
      id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1,
      entry_id INTEGER NOT NULL, webapp_id INTEGER,
      dsh_id TEXT NOT NULL, session_id TEXT NOT NULL,
      created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
      CONSTRAINT UQ_dsh_bind UNIQUE (entry_id, dsh_id))`)
  }
}
export function listDshBinds(db, webappId) {
  ensureDshBindTable(db)
  const base = 'SELECT b.*, e.kind AS entry_kind, e.display_name AS entry_name, a.name AS agent_name, e.webapp_id AS entry_webapp_id, d.name AS datasource_name FROM webapp_dsh_bind b JOIN app_entry e ON e.id = b.entry_id LEFT JOIN agent a ON a.tenant_id = 1 AND a.code = e.agent_code LEFT JOIN datasource d ON d.id = (SELECT t.datasource_id FROM webapp_refresh_task t WHERE t.webapp_id = b.webapp_id LIMIT 1) WHERE b.tenant_id = 1'
  const rows = webappId
    ? db.prepare(base + ' AND b.webapp_id = ? ORDER BY b.id DESC').all(Number(webappId))
    : db.prepare(base + ' ORDER BY b.entry_id, b.id').all()
  const items = rows.map((r) => {
    const title = r.entry_name || r.agent_name || ('webapp_' + r.entry_webapp_id)
    return {
      id: Number(r.id), entry_id: Number(r.entry_id), webapp_id: r.entry_webapp_id != null ? Number(r.entry_webapp_id) : null,
      title, kind: r.entry_kind ?? null, datasource_name: r.datasource_name || null,
      datasource_name: r.datasource_name || null, dsh_id: r.dsh_id, session_id: r.session_id, created_at: isoZ(r.created_at),
    }
  })
  return ok({ items })
}
export function createDshBind(db, body) {
  ensureDshBindTable(db)
  // body.entry_id = app_entry 主键直传；body.webapp_id = webapp 表 ID → 反查 app_entry
  let entryId = 0
  if (body.entry_id) {
    entryId = Number(body.entry_id)
  } else if (body.webapp_id) {
    const e = db.prepare('SELECT id FROM app_entry WHERE tenant_id = 1 AND webapp_id = ? ORDER BY id DESC LIMIT 1').get(Number(body.webapp_id))
    entryId = e ? Number(e.id) : 0
  }
  if (!entryId || !db.prepare('SELECT id FROM app_entry WHERE tenant_id = 1 AND id = ?').get(entryId)) return err(400, 40001, 'entry_id 不存在（webapp_id=' + (body.webapp_id || '-') + ' 无法匹配 app_entry）')
  if (!body.dsh_id || !body.session_id) return err(400, 40001, 'dsh_id / session_id 必填')
  const dup = db.prepare('SELECT id FROM webapp_dsh_bind WHERE tenant_id = 1 AND entry_id = ? AND dsh_id = ?').get(entryId, String(body.dsh_id))
  if (dup) return err(400, 40002, '该产物已关联此自动化任务')
  const wid = db.prepare('SELECT webapp_id FROM app_entry WHERE tenant_id = 1 AND id = ?').get(entryId)
  db.prepare('INSERT INTO webapp_dsh_bind (tenant_id, entry_id, webapp_id, dsh_id, session_id) VALUES (1, ?, ?, ?, ?)')
    .run(entryId, wid ? Number(wid.webapp_id) : null, String(body.dsh_id), String(body.session_id))
  return ok({ id: Number(db.prepare('SELECT id FROM webapp_dsh_bind ORDER BY id DESC LIMIT 1').get().id) })
}
export function deleteDshBind(db, id) {
  ensureDshBindTable(db)
  const t = db.prepare('SELECT * FROM webapp_dsh_bind WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!t) return err(404, 40401, '绑定不存在')
  db.prepare('DELETE FROM webapp_dsh_bind WHERE id = ?').run(t.id)
  return ok({ id: Number(id), deleted: true })
}

// ---- 批量导入（xlsx multipart；表头/逐行语义对齐 category_admin_service/i18n_service）----
async function xlsxRows(bytes) {
  const XLSX = await import('xlsx')
  const wb = XLSX.read(bytes, { type: 'buffer' })
  const ws = wb.Sheets[wb.SheetNames[0]]
  if (!ws) return []
  return XLSX.utils.sheet_to_json(ws, { header: 1, blankrows: false, raw: false })
}
export async function importCategories(db, bytes) {
  let rows
  try { rows = await xlsxRows(bytes) } catch { return err(400, 40001, 'Excel 解析失败') }
  if (!rows || !rows.length) return err(400, 40001, 'Excel 内容为空')
  const header = (rows[0] || []).map((c) => String(c ?? '').trim())
  if (!header.includes('分类名称')) return err(400, 40001, '表头须包含「分类名称」列（模板列：分组 / 分类名称 / 排序）')
  const colGroup = header.indexOf('分组') >= 0 ? header.indexOf('分组') : null
  const colName = header.indexOf('分类名称')
  const colSort = header.indexOf('排序') >= 0 ? header.indexOf('排序') : null
  let created = 0, updated = 0
  const skipped = []
  const normGroup = (v) => { const s = String(v ?? '').trim(); return s === 'ai-brain' ? s : null }
  const nextSort = (g) => {
    try {
      const r = g ? db.prepare('SELECT COALESCE(MAX(sort),0) AS m FROM app_category WHERE tenant_id = 1 AND group_code = ?').get(g) : db.prepare('SELECT COALESCE(MAX(sort),0) AS m FROM app_category WHERE tenant_id = 1').get()
      return Number(r.m || 0) + 1
    } catch { return 0 }
  }
  for (let i = 1; i < rows.length; i++) {
    const lineNo = i + 1
    const row = rows[i] || []
    const name = String(row[colName] ?? '').trim()
    if (!name) { if (skipped.length < 20) skipped.push(`第${lineNo}行：名称为空`); continue }
    const groupCode = colGroup != null ? normGroup(row[colGroup]) : null
    let sortVal = null
    if (colSort != null && row[colSort] != null && String(row[colSort]).trim() !== '') sortVal = Number(row[colSort]) || null
    const existing = db.prepare('SELECT id FROM app_category WHERE tenant_id = 1 AND name = ?').get(name)
    if (existing) {
      db.prepare('UPDATE app_category SET group_code = ?, sort = COALESCE(?, sort), updated_at = ? WHERE id = ?').run(groupCode, sortVal, tsNowIso(), existing.id)
      updated++
    } else {
      const code = 'cat_' + rand8()
      const vals = { tenant_id: 1, code, name, icon_svg: DEFAULT_ICON, sort: sortVal != null ? sortVal : nextSort(groupCode), group_code: groupCode, enabled: 1, created_at: tsNowIso(), updated_at: tsNowIso() }
      const insertable = Object.keys(vals).filter((c) => hasCol(db, 'app_category', c))
      db.prepare(`INSERT INTO app_category (${insertable.map((n) => '"' + n + '"').join(', ')}) VALUES (${insertable.map(() => '?').join(', ')})`).run(...insertable.map((n) => vals[n]))
      created++
    }
  }
  if (created || updated) writeAudit(db, 'category.import', 'category:import', { created, updated })
  return ok({ created, updated, skipped })
}
export async function importI18n(db, bytes) {
  let rows
  try { rows = await xlsxRows(bytes) } catch { return err(400, 40001, 'Excel 解析失败') }
  if (!rows || !rows.length) return err(400, 40001, 'Excel 内容为空')
  const header = (rows[0] || []).map((c) => String(c ?? '').trim().toLowerCase())
  if (!header.includes('ns') || !header.includes('key') || !header.includes('locale') || !header.includes('text')) return err(400, 40001, '表头须包含 ns/key/locale/text 四列')
  let imported = 0
  const failed = []
  for (let i = 1; i < rows.length; i++) {
    const row = rows[i] || []
    const get = (k) => String(row[header.indexOf(k)] ?? '').trim()
    const ns = get('ns'), key = get('key'), locale = get('locale'), text = get('text')
    const lineNo = i + 1
    try {
      if (!ns || ns.length > 50) throw new Error('ns 1-50 字')
      if (!key || key.length > 200) throw new Error('key 1-200 字')
      if (locale !== 'zh-CN' && locale !== 'en-US') throw new Error('locale 仅支持 zh-CN/en-US')
      if (!text || text.length > 500) throw new Error('text 1-500 字')
      const exist = db.prepare('SELECT id FROM sys_i18n WHERE tenant_id = 1 AND ns = ? AND i18n_key = ? AND locale = ?').get(ns, key, locale)
      if (exist) db.prepare("UPDATE sys_i18n SET text = ?, source = 'manual', updated_at = ? WHERE id = ?").run(text, tsNowIso(), exist.id)
      else db.prepare("INSERT INTO sys_i18n (tenant_id, ns, i18n_key, locale, text, source, updated_at) VALUES (1, ?, ?, ?, ?, 'manual', ?)").run(ns, key, locale, text, tsNowIso())
      imported++
    } catch (e) {
      if (failed.length < 50) failed.push({ row: lineNo, error: String(e && e.message || e).slice(0, 120) })
    }
  }
  return ok({ imported, failed })
}

// ---- discovery/config（sys_config group=discovery）----
function normUrl(u) {
  const s = String(u || '').trim()
  if (!s || s.length > 500) return null
  if (/\s/.test(s)) return null
  if (/^(file|javascript|data|vbscript|about):/i.test(s)) return null
  if (/^https?:\/\//i.test(s)) return s
  return 'https://' + s
}
function cfgGet(db, key) {
  try { return db.prepare('SELECT cfg_value FROM sys_config WHERE tenant_id = 1 AND group_code = ? AND cfg_key = ?').get('discovery', key) } catch { return null }
}
function cfgSet(db, key, value, description) {
  const row = cfgGet(db, key)
  if (row) db.prepare('UPDATE sys_config SET cfg_value = ?, updated_by = 1, updated_at = ? WHERE id = ?').run(value, tsNowIso(), row.id)
  else db.prepare('INSERT INTO sys_config (tenant_id, group_code, cfg_key, cfg_value, value_type, description, updated_by, updated_at) VALUES (1, ?, ?, ?, ?, ?, 1, ?)').run('discovery', key, value, 'string', description ?? null, tsNowIso())
}
export function putDiscoveryConfig(db, body) {
  const url = normUrl(body.url)
  if (!url) return err(400, 40001, 'url 不合法（http/https，≤500 字）')
  const note = body.note == null ? null : String(body.note).slice(0, 64)
  const prev = cfgGet(db, 'discovery.url')
  cfgSet(db, 'discovery.url', url, '发现页地址')
  if (note == null) { try { db.prepare("DELETE FROM sys_config WHERE tenant_id = 1 AND group_code = 'discovery' AND cfg_key = 'discovery.note'").run() } catch { /* ignore */ } }
  else cfgSet(db, 'discovery.note', note, '发现页备注')
  writeAudit(db, prev ? 'config.update' : 'config.create', 'config:discovery.discovery.url', { url })
  return ok({ url, note })
}
