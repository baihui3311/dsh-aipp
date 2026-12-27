// 知识库 Node 面（阶段 4）：kb_ingest 直灌（md/txt + 分块管道）+ kb_search 关键词降级
// 语义对齐 kb_chunker/kb_search_service：chunk=1024 字符窗/128 重叠（est-token ×2），
// terms=去空白去单字非字母数字，关键词路=子串计数 min-max 归一（degraded 单路 fused=kw_norm）。
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createHash } from 'node:crypto'

const CHUNK_CHARS = 1024
const OVERLAP_CHARS = 128
const ALLOWED_EXTS = new Set(['md', 'txt', 'pdf', 'docx', 'xlsx'])

function terms(query) {
  // 对齐 jieba_terms 过滤规则：去空白 token、去「长度 1 且非字母数字」。
  // jieba 无纯 JS 等价物——ASCII 用整词、CJK 连续段拆 bi-gram（多字词粒度，
  // 单字会被本过滤规则滤光；bi-gram 子串计分对中文检索召回稳定）。
  const segs = String(query).match(/[A-Za-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+/g) || []
  const out = []
  for (const seg of segs) {
    if (/^[A-Za-z0-9]+$/.test(seg)) { out.push(seg.toLowerCase()); continue }
    if (seg.length === 1) { out.push(seg); continue }
    for (let i = 0; i + 2 <= seg.length; i++) out.push(seg.slice(i, i + 2))
  }
  return out
}

// ---- 0.1.48 知识库文件夹检索（FTS5 + 应用层 bigram，优化报告 20261227）----
// 写入与查询必须共用同一套切分（写入侧 bigramText 预切分入库，查询侧 ftsPhrase
// 生成短语匹配）；ASCII 整词小写、CJK 拆 2 字组——2 字中文词稳定命中。
export function bigramTokens(text) {
  const segs = String(text || '').match(/[A-Za-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+/g) || []
  const out = []
  for (const seg of segs) {
    if (/^[A-Za-z0-9]+$/.test(seg)) { out.push(seg.toLowerCase()); continue }
    if (seg.length === 1) { out.push(seg); continue }
    for (let i = 0; i + 2 <= seg.length; i++) out.push(seg.slice(i, i + 2))
  }
  return out
}
export function bigramText(text) { return bigramTokens(text).join(' ') }

// FTS5 MATCH 表达式：CJK 词组生成带引号的 bigram 短语；ASCII 词生成前缀查询
// （"wms*" 可命中 wms14——FTS5 token 是全等匹配，不带 * 会漏 ASCII 子词）。
// 词组间 AND（多词 = 全部命中才算命中）。FTS5 语法内双引号折成两个。
// 返回 { expr, hasSingleCjk }：单字 CJK 词组无法用 bigram 索引表达（token 全等），
// 调用方应转扫描路。
export function ftsPhrase(query) {
  const segs = String(query || '').match(/[A-Za-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+/g) || []
  const groups = []
  let hasSingleCjk = false
  for (const seg of segs) {
    if (/^[A-Za-z0-9]+$/.test(seg)) { groups.push(`"${seg.toLowerCase().replace(/"/g, '""')}"*`); continue }
    if (seg.length === 1) { hasSingleCjk = true; groups.push(`"${seg.replace(/"/g, '""')}"`); continue }
    const toks = Array.from({ length: seg.length - 1 }, (_, i) => seg.slice(i, i + 2))
    groups.push(`"${toks.map((t) => t.replace(/"/g, '""')).join(' ')}"`)
  }
  return { expr: groups.join(' AND '), hasSingleCjk }
}

// 文件夹命中相关度（优化报告 §3 P0 公式）：路径×8 + 文件名×6 + 正文词频 + 类型权重
const FOLDER_EXT_WEIGHT = { md: 3, csv: 3, json: 3, txt: 2, log: 1 }
export function folderExtWeight(ext) { return FOLDER_EXT_WEIGHT[String(ext || '').toLowerCase()] || 1 }
export function countOccurrences(text, term) {
  if (!term) return 0
  const hay = String(text || '').toLowerCase()
  const needle = String(term).toLowerCase()
  if (!needle) return 0
  let idx = 0, n = 0
  while ((idx = hay.indexOf(needle, idx)) !== -1) { n++; idx += needle.length }
  return n
}
export function folderHitScore({ pathHits, nameHits, bodyHits, wikiHits = 0, ext }) {
  return pathHits * 8 + nameHits * 6 + bodyHits + (wikiHits || 0) * 7 + folderExtWeight(ext)
}

export function chunkText(text, maxChars = CHUNK_CHARS, overlapChars = OVERLAP_CHARS) {
  const chunks = []
  let start = 0
  while (start < text.length) {
    const end = Math.min(start + maxChars, text.length)
    chunks.push(text.slice(start, end))
    if (end >= text.length) break
    start = end - overlapChars
  }
  return chunks
}

function sha256(buf) { return createHash('sha256').update(buf).digest('hex') }

// kb_ingest：md/txt 真实现（pdf/docx/xlsx 随阶段 5 解析库落地）
export function kbIngest(db, home, args) {
  const ext = (String(args.filename || 'ingest.md').split('.').pop() || '').toLowerCase()
  if (!ALLOWED_EXTS.has(ext)) { const e = new Error('仅支持 pdf/docx/xlsx/md 文件'); e.http = 400; throw e }
  if (ext !== 'md' && ext !== 'txt') PENDING_INGEST(ext)
  const text = String(args.file_text || '')
  if (!text) { const e = new Error('file_text 为空'); e.http = 400; throw e }
  if (Buffer.byteLength(text, 'utf8') > 20 * 1024 * 1024) { const e = new Error('文件超过 20MB 上限，请拆分后上传'); e.http = 400; throw e }

  let baseId = args.base_id != null ? Number(args.base_id) : null
  if (!baseId) {
    const first = db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1 ORDER BY id LIMIT 1').get()
    if (!first) { const e = new Error('知识库为空：请先在发布台『知识库』页新建库'); e.http = 400; throw e }
    baseId = Number(first.id)
  } else if (!db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1 AND id = ?').get(baseId)) {
    const e = new Error('知识库不存在'); e.http = 404; throw e
  }

  const fileName = String(args.filename || 'ingest.md')
  const safeName = fileName.replace(/[\\/:*?"<>|]/g, '_')
  const existing = db.prepare(
    'SELECT id FROM kb_doc WHERE tenant_id = 1 AND base_id = ? AND file_name = ? AND is_active = 1'
  ).get(baseId, fileName)

  const root = join(home, 'kb_files')
  let docId
  const now = new Date().toISOString().slice(0, 19).replace('T', ' ')
  if (existing) {
    // 同名=替换（R7-13）：行保留刷新、parse_status 重置、旧 chunk 全删
    docId = Number(existing.id)
    const rel = `${baseId}/${docId}_${safeName}`
    db.prepare('UPDATE kb_doc SET file_size_bytes = ?, sha256 = ?, storage_path = ?, parse_status = ?, updated_at = ? WHERE id = ?')
      .run(Buffer.byteLength(text, 'utf8'), sha256(Buffer.from(text, 'utf8')), rel, 'pending', now, docId)
    db.prepare('DELETE FROM kb_chunk WHERE doc_id = ?').run(docId)
  } else {
    db.prepare(`INSERT INTO kb_doc (tenant_id, base_id, file_name, file_ext, file_size_bytes, storage_path, sha256, parse_status, created_at, updated_at)
      VALUES (1, ?, ?, ?, ?, '', ?, 'pending', ?, ?)`)
      .run(baseId, fileName, ext, Buffer.byteLength(text, 'utf8'), sha256(Buffer.from(text, 'utf8')), now, now)
    docId = Number(db.prepare('SELECT id FROM kb_doc ORDER BY id DESC LIMIT 1').get().id)
    const rel = `${baseId}/${docId}_${safeName}`
    db.prepare('UPDATE kb_doc SET storage_path = ? WHERE id = ?').run(rel, docId)
  }

  // 磁盘落盘（storage_path 相对 kb_files 根）
  const abs = join(root, String(`${baseId}/${docId}_${safeName}`))
  mkdirSync(dirnameOf(abs), { recursive: true })
  writeFileSync(abs, text, 'utf8')

  // 分块（1024 字符窗 / 128 重叠；embedding NULL=关键词路参与）
  const chunks = chunkText(text)
  const ins = db.prepare('INSERT INTO kb_chunk (tenant_id, base_id, doc_id, seq, content, token_count, embedding, meta_json) VALUES (1, ?, ?, ?, ?, ?, NULL, NULL)')
  chunks.forEach((c, i) => ins.run(baseId, docId, i + 1, c, Math.ceil(c.length / 2)))
  db.prepare("UPDATE kb_doc SET parse_status = 'done' WHERE id = ?").run(docId)

  return { ingested: true, doc_id: docId, base_id: baseId, parse_status: 'done', chunk_count: chunks.length }
}

function PENDING_INGEST(ext) {
  const e = new Error(`capability pending (node rollout stage 5): kb_ingest for ${ext} files (需解析库；md/txt 已全量支持)`)
  e.pending = true
  throw e
}

function dirnameOf(p) { return p.slice(0, Math.max(p.lastIndexOf('/'), p.lastIndexOf('\\'))) }

// kb_search：degraded 关键词单路（对齐 kb_search_service 降级矩阵 D7-15⑥：
// 嵌入全 NULL → fused=kw_norm、vector_score 全 0、degraded=true、结构不变）
export function kbSearch(db, { query, base_ids, top_k = 6 }) {
  const started = Date.now()
  const k = Math.max(1, Math.min(Number(top_k || 6), 50))
  const ids = base_ids && base_ids.length ? base_ids
    : db.prepare('SELECT id FROM kb_base WHERE tenant_id = 1').all().map((r) => Number(r.id))
  const termsList = terms(query)
  const candidates = []
  for (const bid of ids) {
    let rows
    try {
      rows = db.prepare(`SELECT c.id, c.doc_id, c.seq, c.content, c.token_count, c.meta_json, d.file_name
        FROM kb_chunk c JOIN kb_doc d ON d.id = c.doc_id
        WHERE c.tenant_id = 1 AND c.base_id = ? AND d.is_active = 1`).all(bid)
    } catch { continue }
    candidates.push(...rows)
  }
  // 关键词路：子串计数（覆盖全部候选，未命中 0 分）
  const raw = new Map()
  for (const c of candidates) {
    let score = 0
    for (const t of termsList) {
      let idx = 0, n = 0
      while ((idx = c.content.indexOf(t, idx)) !== -1) { n++; idx += t.length }
      score += n
    }
    raw.set(Number(c.id), score)
  }
  // min-max 归一
  let max = 0
  for (const v of raw.values()) if (v > max) max = v
  const norm = new Map()
  for (const [id, v] of raw) norm.set(id, max > 0 ? v / max : 0)
  const items = candidates
    .map((c) => ({
      chunk_id: Number(c.id), doc_id: Number(c.doc_id), doc_name: c.file_name,
      seq: Number(c.seq), content: c.content, token_count: Number(c.token_count),
      meta: c.meta_json ? JSON.parse(c.meta_json) : null,
      vector_score: 0, keyword_score: norm.get(Number(c.id)) || 0,
      fused_score: norm.get(Number(c.id)) || 0,
    }))
    .filter((it) => it.fused_score > 0)
    .sort((a, b) => b.fused_score - a.fused_score)
    .slice(0, k)
  return { degraded: true, engine: 'app', took_ms: Date.now() - started, items }
}
