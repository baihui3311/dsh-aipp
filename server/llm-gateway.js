// LLM 网关（0.1.52，语义检索设计说明 v2 20261227：索引时 LLM Wiki 编译）。
// Key 读取优先级：sys_config(llm.api_key，DPAPI 密文) → 环境变量 DEEPSEEK_API_KEY；
// 均无 → available:false（语义编译停用，裸文本检索不受影响）。端点/模型可经
// sys_config(llm.base_url / llm.model) 覆盖，兼容 OpenAI 兼容网关。
import { unprotect } from './dpapi.js'
import { bigramText } from './kb.js'
import { createHash } from 'node:crypto'

const LLM_TIMEOUT_MS = 30000
const WIKI_BATCH_DOCS = 8
const WIKI_BODY_CHARS = 4000

function cfgRow(db, key) {
  try {
    const r = db.prepare("SELECT cfg_value FROM sys_config WHERE tenant_id = 1 AND group_code = 'llm' AND cfg_key = ?").get(key)
    return r && r.cfg_value ? String(r.cfg_value) : null
  } catch { return null }
}

export function getLlmConfig(db) {
  let apiKey = null
  try {
    const enc = cfgRow(db, 'api_key')
    if (enc) apiKey = unprotect(enc).toString('utf8')
  } catch { /* 解密失败按未配置 */ }
  if (!apiKey && process.env.DEEPSEEK_API_KEY) apiKey = process.env.DEEPSEEK_API_KEY
  const baseUrl = (cfgRow(db, 'base_url') || 'https://api.deepseek.com').replace(/\/$/, '')
  const model = cfgRow(db, 'model') || 'deepseek-flash'
  return { apiKey, baseUrl, model, available: !!apiKey }
}

export function llmStatus(db) {
  const c = getLlmConfig(db)
  return { available: c.available, model: c.model, base_url: c.baseUrl, key_set: !!c.apiKey, key_from_env: !cfgRow(db, 'api_key') && !!process.env.DEEPSEEK_API_KEY }
}

async function chat(db, { messages, maxTokens = 800, temperature = 0.3, timeoutMs = LLM_TIMEOUT_MS }) {
  const c = getLlmConfig(db)
  if (!c.available) { const e = new Error('llm-disabled'); e.llmDisabled = true; throw e }
  const resp = await fetch(c.baseUrl + '/chat/completions', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + c.apiKey },
    body: JSON.stringify({ model: c.model, messages, temperature, max_tokens: maxTokens }),
    signal: AbortSignal.timeout(timeoutMs),
  })
  if (!resp.ok) { const e = new Error('LLM HTTP ' + resp.status); e.llmHttp = resp.status; throw e }
  const j = await resp.json()
  return String(j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content || '')
}

// 从 LLM 输出中提取首个 JSON 数组（容错剥离 markdown 围栏/前后杂文本）
function extractJsonArray(text) {
  const m = String(text || '').match(/\[[\s\S]*\]/)
  if (!m) return null
  try { const v = JSON.parse(m[0]); return Array.isArray(v) ? v : null } catch { return null }
}

const WIKI_SYSTEM_PROMPT = `你是知识库索引编译器。为每份文档生成 Wiki 式检索元数据，让"口语问法、同义词、别称"也能搜到它。
只输出 JSON 数组，每个元素对应一份文档，不要解释、不要markdown：
[{"i":1,"title":"...","aliases":["别名","口语问法","同义词","英文对照", 3-8个],
  "summary":"一句话摘要","topics":["主题1","主题2"]}]

规则：
1. aliases 必须包含正文里【没有出现】的相关问法/别称（这是它的价值）；
2. title 从文档内容提炼（忽略原文件名）；语言跟随文档；
3. 文档过短或无实质内容时 aliases 给空数组。`

// 批量 Wiki 编译：docs = [{ rel, name, body }]（≤8 项）。
// 编译缓存：按 docs 内容 hash（LRU 500）——同内容重编译零 LLM 消耗。
// 返回 { ok:true, compiled: Map(rel → {title, aliases, summary, topics, wikiText}), cached }
//   | { ok:false, error }
const WIKI_CACHE = new Map()
const WIKI_CACHE_MAX = 500

function wikiCacheKey(docs) {
  const h = createHash('sha256')
  for (const d of docs) h.update(String(d.rel) + '\x00' + String(d.body || '').slice(0, WIKI_BODY_CHARS) + '\x01')
  return h.digest('hex')
}

export async function compileWikiBatch(db, docs) {
  if (!docs || !docs.length) return { ok: true, compiled: new Map(), cached: false }
  const cacheKey = wikiCacheKey(docs)
  if (WIKI_CACHE.has(cacheKey)) {
    const compiled = WIKI_CACHE.get(cacheKey)
    WIKI_CACHE.delete(cacheKey); WIKI_CACHE.set(cacheKey, compiled) // LRU 触碰
    return { ok: true, compiled, cached: true }
  }
  const payload = docs.map((d, i) => ({ i: i + 1, name: d.name, body: String(d.body || '').slice(0, WIKI_BODY_CHARS) }))
  const user = JSON.stringify(payload)
  let content = null
  for (let attempt = 0; attempt < 2 && content === null; attempt++) {
    const raw = await chat(db, {
      messages: [{ role: 'system', content: WIKI_SYSTEM_PROMPT }, { role: 'user', content: user + (attempt ? '\n（只输出 JSON 数组）' : '') }],
      maxTokens: 800,
      temperature: 0.3,
    })
    content = extractJsonArray(raw)
  }
  if (content === null) return { ok: false, error: 'LLM 输出不可解析' }
  const compiled = new Map()
  docs.forEach((d, i) => {
    const item = content.find((x) => Number(x && x.i) === i + 1) || content[i] || null
    if (!item || typeof item !== 'object') return
    const aliases = Array.isArray(item.aliases) ? item.aliases.filter((a) => typeof a === 'string' && a.length > 0 && a.length <= 20).slice(0, 8) : []
    const title = typeof item.title === 'string' ? item.title.slice(0, 60) : ''
    const summary = typeof item.summary === 'string' ? item.summary.slice(0, 120) : ''
    const topics = Array.isArray(item.topics) ? item.topics.filter((t) => typeof t === 'string').slice(0, 5) : []
    // wiki 可检索文本：title + 别名 + 摘要 + 主题（bigram 预切分由调用方执行）
    const wikiText = [title, ...aliases, summary, ...topics].filter(Boolean).join('\n')
    compiled.set(d.rel, { title, aliases, summary, topics, wikiText })
  })
  if (WIKI_CACHE.size >= WIKI_CACHE_MAX) WIKI_CACHE.delete(WIKI_CACHE.keys().next().value)
  WIKI_CACHE.set(cacheKey, compiled)
  return { ok: true, compiled, cached: false }
}

// wiki 列可检索文本（调用方入库前执行）：与 body 同为 bigram 预切分口径
export function wikiIndexText(compiled) {
  return bigramText(compiled.wikiText || '')
}
