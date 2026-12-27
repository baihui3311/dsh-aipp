// kb 管理写层（阶段 7 续2）：bases CRUD/toggle/restore/purge、docs 上传/软删/reparse、
// access/grants、agent bindings、folders。对齐 kb.py/kb_folder.py 出参（单用户恒 user_id=1）。
// multipart 上传在 routes 层解出 {file_name, bytes} 后走 ingestDoc；JSON 兜底 content_text。
import { join, dirname } from 'node:path'
import { mkdirSync, writeFileSync, existsSync, rmSync, statSync, readdirSync, readFileSync } from 'node:fs'
import { isoZ } from './sqlite.js'
import { chunkText } from './kb.js'

function ok(data) { return { status: 200, json: { code: 0, message: 'ok', data } } }
function err(status, code, message, data = null) { return { status, json: { code, message, data } } }
function tsNow() { return new Date().toISOString().slice(0, 19).replace('T', ' ') }
function writeAudit(db, action, target, detail) {
  try { db.prepare('INSERT INTO audit_log (tenant_id, user_id, action, target, detail_json) VALUES (1, 1, ?, ?, ?)').run(action, target, JSON.stringify(detail ?? null)) } catch { /* audit lag */ }
}
const DOC_EXTS = new Set(['pdf', 'docx', 'xlsx', 'md', 'txt'])
const DOC_MAX_BYTES = 20 * 1024 * 1024

function baseOut(db, b) {
  let docCount = 0, chunkCount = 0
  try { docCount = Number(db.prepare('SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND is_active = 1').get(b.id).n) } catch { /* lag */ }
  try { chunkCount = Number(db.prepare('SELECT COUNT(*) AS n FROM kb_chunk c JOIN kb_doc d ON d.id = c.doc_id WHERE c.tenant_id = 1 AND c.base_id = ? AND d.is_active = 1').get(b.id).n) } catch { /* lag */ }
  return {
    id: Number(b.id), name: b.name, description: b.description ?? null, embedding_model: b.embedding_model || 'bge-m3',
    status: b.status || 'active', doc_count: docCount, chunk_count: chunkCount,
    created_by: b.created_by != null ? Number(b.created_by) : 1, created_at: isoZ(b.created_at), updated_at: isoZ(b.updated_at),
  }
}
function grantRows(db, scopeType, scopeId) {
  try {
    return db.prepare('SELECT * FROM kb_grant WHERE tenant_id = 1 AND scope_type = ? AND scope_id = ? ORDER BY id').all(scopeType, scopeId)
      .map((g) => ({
        id: Number(g.id), subject_type: g.subject_type, subject_id: Number(g.subject_id),
        subject_label: null, perm: g.perm, granted_by: Number(g.granted_by || 1),
        granted_at: isoZ(g.granted_at), expire_at: g.expire_at ? isoZ(g.expire_at) : null,
        expired: !!(g.expire_at && String(g.expire_at) < tsNow()),
      }))
  } catch { return [] }
}
function ensureGrantTable(db) {
  const t = new Set(db.prepare("SELECT name FROM sqlite_master WHERE type='table'").all().map((r) => r.name))
  if (!t.has('kb_grant')) db.exec(`CREATE TABLE IF NOT EXISTS kb_grant (
    id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INT NOT NULL DEFAULT 1, scope_type TEXT NOT NULL,
    scope_id INT NOT NULL, subject_type TEXT NOT NULL, subject_id INT NOT NULL, perm TEXT NOT NULL,
    granted_by INT NOT NULL DEFAULT 1, granted_at DATETIME2(3) NOT NULL DEFAULT CURRENT_TIMESTAMP, expire_at DATETIME2(3))`)
}

// ---- bases ----
export function createBase(db, body) {
  const name = String(body.name || '').trim()
  if (!name || name.length > 100) return err(400, 40001, '名称 1-100 字')
  if (db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1 AND name = ? AND is_active = 1').get(name)) return err(409, 40901, `知识库「${name}」已存在`)
  const t = tsNow()
  db.prepare('INSERT INTO kb_base (tenant_id, name, description, embedding_model, status, created_by, created_at, updated_at, is_active) VALUES (1, ?, ?, ?, ?, 1, ?, ?, 1)')
    .run(name, body.description == null ? null : String(body.description).slice(0, 500), 'bge-m3', 'active', t, t)
  const row = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND name = ? ORDER BY id DESC').get(name)
  writeAudit(db, 'kb.create', `kb:${row.id}`, { name })
  return ok(baseOut(db, row))
}
export function updateBase(db, id, body) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  const sets = [], vals = []
  if (body.name != null) {
    const name = String(body.name).trim()
    if (!name || name.length > 100) return err(400, 40001, '名称 1-100 字')
    const dup = db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1 AND name = ? AND is_active = 1 AND id != ?').get(name, b.id)
    if (dup) return err(409, 40901, `知识库「${name}」已存在`)
    sets.push('name = ?'); vals.push(name)
  }
  if (body.description !== undefined) { sets.push('description = ?'); vals.push(body.description == null ? null : String(body.description).slice(0, 500)) }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNow()); db.prepare(`UPDATE kb_base SET ${sets.join(', ')} WHERE id = ?`).run(...vals, b.id) }
  writeAudit(db, 'kb.update', `kb:${b.id}`, { changed: sets.length })
  return ok(baseOut(db, db.prepare('SELECT * FROM kb_base WHERE id = ?').get(b.id)))
}
export function toggleBase(db, id, body) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  const status = String(body.status || '')
  if (status !== 'active' && status !== 'disabled') return err(400, 40001, 'status 仅 active/disabled')
  db.prepare('UPDATE kb_base SET status = ?, updated_at = ? WHERE id = ?').run(status, tsNow(), b.id)
  writeAudit(db, 'kb.toggle', `kb:${b.id}`, { status })
  return ok(baseOut(db, db.prepare('SELECT * FROM kb_base WHERE id = ?').get(b.id)))
}
export function deleteBase(db, id) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  let bindings = 0
  try { bindings = Number(db.prepare('SELECT COUNT(*) AS n FROM agent_kb_binding WHERE tenant_id = 1 AND base_id = ?').get(b.id).n) } catch { /* lag */ }
  if (bindings) return err(409, 40902, `仍有 ${bindings} 个智能体绑定，先解绑`)
  db.prepare('UPDATE kb_base SET is_active = 0, deleted_at = ?, updated_at = ? WHERE id = ?').run(tsNow(), tsNow(), b.id)
  writeAudit(db, 'kb.offline', `kb:${b.id}`, { name: b.name })
  return ok({ id: Number(id), deleted: true })
}
export function restoreBase(db, id) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  if (b.is_active !== 0) return err(400, 40001, '该库不在回收站')
  if (db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1 AND name = ? AND is_active = 1').get(b.name)) return err(409, 40901, `同名知识库「${b.name}」已存在`)
  db.prepare('UPDATE kb_base SET is_active = 1, deleted_at = NULL, status = ?, updated_at = ? WHERE id = ?').run('active', tsNow(), b.id)
  writeAudit(db, 'kb.restore', `kb:${b.id}`, null)
  return ok(baseOut(db, db.prepare('SELECT * FROM kb_base WHERE id = ?').get(b.id)))
}
export function purgeBase(db, home, id) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  if (b.is_active !== 0) return err(400, 40001, '仅回收站中的库可彻底删除')
  try { db.prepare('DELETE FROM kb_chunk WHERE tenant_id = 1 AND base_id = ?').run(b.id) } catch { /* lag */ }
  try { db.prepare('DELETE FROM kb_doc WHERE tenant_id = 1 AND base_id = ?').run(b.id) } catch { /* lag */ }
  ensureGrantTable(db)
  try { db.prepare("DELETE FROM kb_grant WHERE tenant_id = 1 AND scope_type = 'base' AND scope_id = ?").run(b.id) } catch { /* lag */ }
  try { db.prepare("DELETE FROM kb_grant WHERE tenant_id = 1 AND scope_type = 'doc' AND scope_id IN (SELECT id FROM kb_doc WHERE base_id = ?)").run(b.id) } catch { /* lag */ }
  const dir = join(home, 'data', 'kb', String(b.id))
  try { if (existsSync(dir)) rmSync(dir, { recursive: true, force: true }) } catch { /* dir cleanup best effort */ }
  db.prepare('DELETE FROM kb_base WHERE id = ?').run(b.id)
  writeAudit(db, 'kb.purge', `kb:${b.id}`, { name: b.name })
  return ok({ id: Number(id), purged: true })
}

// ---- docs ----
export async function ingestDoc(db, home, baseId, fileName, bytes) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  if (b.status !== 'active') return err(400, 40001, '知识库已停用，先启用')
  const ext = (String(fileName || '').split('.').pop() || '').toLowerCase()
  if (!DOC_EXTS.has(ext)) return err(400, 40001, '扩展名仅支持 pdf/docx/xlsx/md/txt')
  if (bytes && bytes.length > DOC_MAX_BYTES) return err(400, 40001, '文件 ≤20MB')
  const alive = Number(db.prepare('SELECT COUNT(*) AS n FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND is_active = 1').get(b.id).n)
  if (alive >= 200) return err(400, 40001, '存活文档已达 200 上限')
  const dir = join(home, 'data', 'kb', String(b.id))
  mkdirSync(dir, { recursive: true })
  const sha = (bytes ? bytes.length : 0) + '-' + String(fileName)
  const replaced = db.prepare('SELECT * FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND file_name = ? AND is_active = 1').get(b.id, String(fileName))
  let docId
  if (replaced) {
    docId = replaced.id
    db.prepare('UPDATE kb_doc SET file_size_bytes = ?, updated_at = ? WHERE id = ?').run(bytes ? bytes.length : 0, tsNow(), docId)
    try { db.prepare('DELETE FROM kb_chunk WHERE tenant_id = 1 AND doc_id = ?').run(docId) } catch { /* lag */ }
  } else {
    const storage = join(dir, String(Date.now()) + '-' + String(fileName))
    writeFileSync(storage, bytes || Buffer.alloc(0))
    db.prepare(`INSERT INTO kb_doc (tenant_id, base_id, file_name, file_ext, file_size_bytes, storage_path, sha256, parse_status, uploaded_by, created_at, updated_at, is_active)
      VALUES (1, ?, ?, ?, ?, ?, ?, 'done', 1, ?, ?, 1)`)
      .run(b.id, String(fileName), ext, bytes ? bytes.length : 0, storage, sha, tsNow(), tsNow())
    docId = Number(db.prepare('SELECT id FROM kb_doc ORDER BY id DESC LIMIT 1').get().id)
  }
  // 直灌：解析 → chunk → kb_chunk（无嵌入，关键词检索口径）
  try {
    let text = ''
    if (ext === 'md' || ext === 'txt') text = (bytes || Buffer.alloc(0)).toString('utf8')
    else text = await (await import('./parsers.js')).parseAny(ext, bytes || Buffer.alloc(0))
    const chunks = chunkText(text)
    let seq = 0
    for (const c of chunks) {
      db.prepare('INSERT INTO kb_chunk (tenant_id, base_id, doc_id, seq, content, token_count, embedding) VALUES (1, ?, ?, ?, ?, ?, NULL)')
        .run(b.id, docId, seq++, c, Math.ceil(c.length / 4))
    }
    db.prepare('UPDATE kb_doc SET chunk_count = ? WHERE id = ?').run(chunks.length, docId)
  } catch { /* parse fail → keyword 空，不阻塞上传 */ }
  writeAudit(db, 'kb.doc_upload', `doc:${docId}`, { file_name: fileName, replaced: !!replaced })
  return ok({ id: Number(docId), file_name: String(fileName), parse_status: "done", replaced: !!replaced })
}
export function deleteDoc(db, docId) {
  const d = db.prepare('SELECT * FROM kb_doc WHERE tenant_id = 1 AND id = ?').get(Number(docId))
  if (!d) return err(404, 40401, '文档不存在')
  const b = db.prepare('SELECT * FROM kb_base WHERE id = ?').get(d.base_id)
  if (b && b.status === 'disabled') return err(400, 40001, '库已停用，不能删除文档')
  db.prepare('UPDATE kb_doc SET is_active = 0, deleted_at = ?, updated_at = ? WHERE id = ?').run(tsNow(), tsNow(), d.id)
  writeAudit(db, 'kb.doc_offline', `doc:${d.id}`, { file_name: d.file_name })
  return ok({ id: Number(docId), deleted: true })
}
export async function reparseDoc(db, docId) {
  const d = db.prepare('SELECT * FROM kb_doc WHERE tenant_id = 1 AND id = ?').get(Number(docId))
  if (!d) return err(404, 40401, '文档不存在')
  if (!d.storage_path || !existsSync(d.storage_path)) return err(400, 40001, '源文件缺失，无法重解析')
  try { db.prepare('DELETE FROM kb_chunk WHERE tenant_id = 1 AND doc_id = ?').run(d.id) } catch { /* lag */ }
  let chunks = []
  try {
    const ext = d.file_ext || (String(d.file_name).split('.').pop() || '').toLowerCase()
    const bytes = readFileSync(d.storage_path)
    const text = (ext === 'md' || ext === 'txt') ? bytes.toString('utf8') : await (await import('./parsers.js')).parseAny(ext, bytes)
    chunks = chunkText(text)
    let seq = 0
    for (const c of chunks) {
      db.prepare('INSERT INTO kb_chunk (tenant_id, base_id, doc_id, seq, content, token_count, embedding) VALUES (1, ?, ?, ?, ?, ?, NULL)')
        .run(d.base_id, d.id, seq++, c, Math.ceil(c.length / 4))
    }
    db.prepare("UPDATE kb_doc SET parse_status = 'done', chunk_count = ?, error_summary = NULL, updated_at = ? WHERE id = ?").run(chunks.length, tsNow(), d.id)
  } catch (e) {
    db.prepare("UPDATE kb_doc SET parse_status = 'failed', error_summary = ?, updated_at = ? WHERE id = ?").run(String(e && e.message || e).slice(0, 200), tsNow(), d.id)
  }
  const cur = db.prepare('SELECT * FROM kb_doc WHERE id = ?').get(d.id)
  writeAudit(db, 'kb.reparse', `doc:${d.id}`, { parse_status: cur.parse_status })
  return ok({ id: Number(cur.id), parse_status: cur.parse_status, chunk_count: Number(cur.chunk_count || 0) })
}

// ---- access / grants ----
export function setBaseAccess(db, id, body) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!b) return err(404, 40401, '知识库不存在')
  if (body.visibility != null) {
    const mode = body.visibility && body.visibility.mode
    if (mode !== 'all' && mode !== 'roles') return err(400, 40001, 'visibility.mode 仅 all/roles')
    db.prepare('UPDATE kb_base SET visibility_json = ? WHERE id = ?').run(JSON.stringify(body.visibility), b.id)
  }
  const owner = body.owner_user_id == null ? 1 : Number(body.owner_user_id)
  db.prepare('UPDATE kb_base SET owner_user_id = ? WHERE id = ?').run(owner, b.id)
  writeAudit(db, 'kb.access_update', `kb:${b.id}`, null)
  const cur = db.prepare('SELECT * FROM kb_base WHERE id = ?').get(b.id)
  ensureGrantTable(db)
  return ok({ base_id: Number(cur.id), owner_user_id: owner, visibility_json: cur.visibility_json ?? null, grants: grantRows(db, 'base', cur.id) })
}
export function setDocAccess(db, id, body) {
  const d = db.prepare('SELECT * FROM kb_doc WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!d) return err(404, 40401, '文档不存在')
  if (body.visibility != null) {
    const mode = body.visibility && body.visibility.mode
    if (mode !== 'all' && mode !== 'roles') return err(400, 40001, 'visibility.mode 仅 all/roles')
    db.prepare('UPDATE kb_doc SET visibility_json = ? WHERE id = ?').run(JSON.stringify(body.visibility), d.id)
  }
  const owner = body.owner_user_id == null ? 1 : Number(body.owner_user_id)
  db.prepare('UPDATE kb_doc SET owner_user_id = ? WHERE id = ?').run(owner, d.id)
  writeAudit(db, 'kb.doc_access_update', `doc:${d.id}`, null)
  const cur = db.prepare('SELECT * FROM kb_doc WHERE id = ?').get(d.id)
  ensureGrantTable(db)
  return ok({ doc_id: Number(cur.id), base_id: Number(cur.base_id), owner_user_id: owner, visibility_json: cur.visibility_json ?? null, grants: grantRows(db, 'doc', cur.id) })
}
export function addGrant(db, body) {
  ensureGrantTable(db)
  const baseId = Number(body.base_id || 0)
  const scopeType = body.doc_id != null ? 'doc' : 'base'
  const scopeId = scopeType === 'doc' ? Number(body.doc_id) : baseId
  const subjectType = String(body.subject_type || '')
  if (!['user', 'role', 'org'].includes(subjectType)) return err(400, 40001, 'subject_type 仅 user/role/org')
  const subjectId = Number(body.subject_id || 0)
  if (subjectId < 1) return err(400, 40001, 'subject_id ≥1')
  const perm = String(body.perm || '')
  if (!['read', 'write', 'manage'].includes(perm)) return err(400, 40001, 'perm 仅 read/write/manage')
  const dup = db.prepare('SELECT id FROM kb_grant WHERE tenant_id = 1 AND scope_type = ? AND scope_id = ? AND subject_type = ? AND subject_id = ? AND perm = ?').get(scopeType, scopeId, subjectType, subjectId, perm)
  if (dup) return ok({ added: false, id: Number(dup.id) })
  db.prepare('INSERT INTO kb_grant (tenant_id, scope_type, scope_id, subject_type, subject_id, perm, granted_by, expire_at) VALUES (1, ?, ?, ?, ?, ?, 1, ?)')
    .run(scopeType, scopeId, subjectType, subjectId, perm, body.expire_at ?? null)
  const id = Number(db.prepare('SELECT id FROM kb_grant ORDER BY id DESC LIMIT 1').get().id)
  writeAudit(db, 'kb.grant_add', `grant:${id}`, { scope: scopeType + ':' + scopeId, subject: subjectType + ':' + subjectId, perm })
  return ok({ added: true, id })
}
export function revokeGrant(db, grantId) {
  ensureGrantTable(db)
  const g = db.prepare('SELECT * FROM kb_grant WHERE tenant_id = 1 AND id = ?').get(Number(grantId))
  if (!g) return ok({ deleted: false })
  db.prepare('DELETE FROM kb_grant WHERE id = ?').run(g.id)
  writeAudit(db, 'kb.grant_revoke', `grant:${g.id}`, null)
  return ok({ deleted: true })
}

// ---- bindings（agent_kb_binding）----
export function bindBase(db, baseId, body) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  const code = String(body.agent_code || '')
  const agent = db.prepare('SELECT * FROM agent WHERE tenant_id = 1 AND code = ?').get(code)
  if (!agent) return err(404, 40401, '智能体不存在')
  if (agent.status === 'offline') return err(400, 40001, '智能体已下线')
  const dup = db.prepare('SELECT id FROM agent_kb_binding WHERE tenant_id = 1 AND base_id = ? AND agent_id = ?').get(b.id, agent.id)
  if (dup) return ok({ bound: false, id: Number(dup.id), agent_code: code })
  db.prepare('INSERT INTO agent_kb_binding (tenant_id, agent_id, base_id, created_by, created_at) VALUES (1, ?, ?, 1, ?)').run(agent.id, b.id, tsNow())
  writeAudit(db, 'kb.bind', `kb:${b.id}`, { agent_code: code })
  return ok({ bound: true, agent_id: Number(agent.id), agent_code: code, agent_name: agent.name, agent_status: agent.status, created_at: isoZ(tsNow()) })
}
export function unbindBase(db, baseId, agentCode) {
  const b = db.prepare('SELECT * FROM kb_base WHERE tenant_id = 1 AND id = ?').get(Number(baseId))
  if (!b) return err(404, 40401, '知识库不存在')
  const agent = db.prepare('SELECT id FROM agent WHERE tenant_id = 1 AND code = ?').get(String(agentCode))
  if (agent) db.prepare('DELETE FROM agent_kb_binding WHERE tenant_id = 1 AND base_id = ? AND agent_id = ?').run(b.id, agent.id)
  writeAudit(db, 'kb.unbind', `kb:${b.id}`, { agent_code: String(agentCode) })
  return ok({ unbound: true })
}

// ---- folders（kb_folder）----
export function createFolder(db, body) {
  const name = String(body.name || '').trim()
  const path = String(body.path || '').trim()
  if (!name || name.length > 100) return err(400, 40001, '名称 1-100 字')
  if (!path || path.length > 500) return err(400, 40001, 'path 1-500 字')
  if (!existsSync(path) || !statSync(path).isDirectory()) return err(400, 40001, 'path 须为本机存在的目录')
  if (db.prepare('SELECT id FROM kb_folder WHERE tenant_id = 1 AND name = ?').get(name)) return err(409, 40901, `文件夹「${name}」已存在`)
  const t = tsNow()
  db.prepare('INSERT INTO kb_folder (tenant_id, name, path, enabled, created_at, updated_at) VALUES (1, ?, ?, ?, ?, ?)')
    .run(name, path, body.enabled === false ? 0 : 1, t, t)
  const row = db.prepare('SELECT * FROM kb_folder WHERE name = ? AND tenant_id = 1').get(name)
  return ok({ id: Number(row.id), name, path, enabled: !!row.enabled })
}
export function updateFolder(db, id, body) {
  const f = db.prepare('SELECT * FROM kb_folder WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!f) return err(404, 40401, '文件夹不存在')
  const sets = [], vals = []
  if (body.name != null) {
    const name = String(body.name).trim()
    if (!name || name.length > 100) return err(400, 40001, '名称 1-100 字')
    const dup = db.prepare('SELECT id FROM kb_folder WHERE tenant_id = 1 AND name = ? AND id != ?').get(name, f.id)
    if (dup) return err(409, 40901, `文件夹「${name}」已存在`)
    sets.push('name = ?'); vals.push(name)
  }
  if (body.path != null) {
    const path = String(body.path).trim()
    if (!path || path.length > 500) return err(400, 40001, 'path 1-500 字')
    if (!existsSync(path) || !statSync(path).isDirectory()) return err(400, 40001, 'path 须为本机存在的目录')
    sets.push('path = ?'); vals.push(path)
  }
  if (body.enabled != null) { sets.push('enabled = ?'); vals.push(body.enabled ? 1 : 0) }
  if (sets.length) { sets.push('updated_at = ?'); vals.push(tsNow()); db.prepare(`UPDATE kb_folder SET ${sets.join(', ')} WHERE id = ?`).run(...vals, f.id) }
  const cur = db.prepare('SELECT * FROM kb_folder WHERE id = ?').get(f.id)
  return ok({ id: Number(cur.id), name: cur.name, path: cur.path, enabled: !!cur.enabled })
}
export function deleteFolder(db, id) {
  const f = db.prepare('SELECT * FROM kb_folder WHERE tenant_id = 1 AND id = ?').get(Number(id))
  if (!f) return err(404, 40401, '文件夹不存在')
  db.prepare('DELETE FROM kb_folder WHERE id = ?').run(f.id)
  return ok({ id: Number(id), deleted: true })
}
