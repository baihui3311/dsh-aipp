// 知识库文件夹扫描 Worker（0.1.48，优化报告 20261227）：全目录读取/逐行匹配是重
// 同步 I/O，放 Worker 线程避免阻塞宿主事件循环（复用 0.1.47 worker 隔离模式）。
// 纯文件系统 + 文本处理，不触数据库。协议：
//   workerData = { op:'collect', folderPath, exts, maxBytes, noiseDirs, subdir? }
//                → { entries:[{rel,size,mtimeMs,body}], scanned, noiseDirs, truncated }
//   workerData = { op:'scan-search', folderPath, query, exts, maxBytes, noiseDirs, subdir?, limit }
//                → { files:[{rel,size,mtimeMs,ext,hits,lines,scanned}], noiseDirs, scanned }
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { parentPort, workerData } from 'node:worker_threads'
import { bigramTokens, countOccurrences } from './kb.js'

// 噪音目录黑名单（业界通行集：ripgrep/VSCode search.exclude/zg 默认排除口径）
export const DEFAULT_NOISE_DIRS = ['obj', 'bin', 'build', 'dist', 'out', 'node_modules', '.git', '.svn',
  '.idea', '.vscode', '__pycache__', '.venv', 'venv', 'packages', 'cache', 'logs', 'debug', 'release']

function noiseSet(cfg) {
  if (cfg && cfg.noiseDirs === false) return null // 文件夹级关闭噪音过滤
  const list = Array.isArray(cfg && cfg.noiseDirs) && cfg.noiseDirs.length ? cfg.noiseDirs : DEFAULT_NOISE_DIRS
  return new Set(list.map((d) => String(d).toLowerCase()))
}

function matchQuery(termsLower, text) {
  // 多词 AND：全部词出现才算命中；返回该文本总命中次数
  let total = 0
  for (const t of termsLower) {
    const n = countOccurrences(text, t)
    if (!n) return 0
    total += n
  }
  return total
}

function collectLines(termsLower, text, maxLines) {
  const lines = []
  const raw = text.split(/\r?\n/)
  for (let i = 0; i < raw.length && lines.length < maxLines; i++) {
    if (matchQuery(termsLower, raw[i])) lines.push({ line_no: i + 1, line: String(raw[i]).slice(0, 300) })
  }
  return lines
}

function walkFiles(cfg) {
  const ns = noiseSet(cfg)
  const exts = new Set((cfg.exts || ['md', 'txt', 'csv', 'json', 'log']).map((e) => String(e).toLowerCase()))
  const maxBytes = Number(cfg.maxBytes) || 5 * 1024 * 1024
  const subdir = String(cfg.subdir || '').replace(/\\/g, '/').replace(/\/+$/, '')
  const out = []
  const noiseDirs = []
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
        if (ns && ns.has(name.toLowerCase())) { noiseDirs.push({ dir: r, files: -1 }); continue }
        walk(full, r)
        continue
      }
      const ext = (name.split('.').pop() || '').toLowerCase()
      if (!exts.has(ext) || st.size > maxBytes) continue
      if (subdir && !(r === subdir || r.startsWith(subdir + '/'))) continue
      out.push({ rel: r, full, size: st.size, mtimeMs: st.mtimeMs, ext })
    }
  }
  walk(cfg.folderPath, '')
  return { out, noiseDirs }
}

function termList(q) {
  // 扫描路匹配口径：ASCII 整词小写 + CJK 原串（子串级，不做 bigram——逐行 includes）
  const segs = String(q || '').match(/[A-Za-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+/g) || []
  return segs.map((s) => (/^[A-Za-z0-9]+$/.test(s) ? s.toLowerCase() : s)).filter(Boolean)
}

const started = Date.now()
let result = { error: '未知操作' }
try {
  const cfg = workerData || {}
  if (!parentPort) throw new Error('worker 缺少 parentPort')
  if (cfg.op === 'collect') {
    const { out, noiseDirs } = walkFiles(cfg)
    const entries = []
    let bytes = 0
    const cap = Number(cfg.bodyCapBytes) || 64 * 1024 * 1024
    let truncated = false
    for (const f of out) {
      let body = ''
      try { body = readFileSync(f.full, 'utf8') } catch { continue }
      bytes += body.length
      if (bytes > cap) { truncated = true; break }
      entries.push({ rel: f.rel, size: f.size, mtimeMs: f.mtimeMs, body })
    }
    result = { entries, scanned: out.length, noiseDirs, truncated, took_ms: Date.now() - started }
  } else if (cfg.op === 'scan-search') {
    const termsLower = termList(cfg.query)
    if (!termsLower.length) throw new Error('query 必填')
    const { out, noiseDirs } = walkFiles(cfg)
    const limit = Math.max(1, Math.min(Number(cfg.limit) || 30, 100))
    const maxLinesPerFile = Math.max(1, Math.min(Number(cfg.maxLinesPerFile) || 50, 200))
    const files = []
    let scanned = 0
    for (const f of out) {
      scanned++
      let text = ''
      try { text = readFileSync(f.full, 'utf8') } catch { continue }
      const lines = collectLines(termsLower, text, maxLinesPerFile)
      if (!lines.length) continue
      const name = f.rel.split('/').pop()
      files.push({
        rel: f.rel, size: f.size, mtimeMs: f.mtimeMs, ext: f.ext,
        hits: lines.reduce((a, l) => a + matchQuery(termsLower, l.line), 0),
        lines,
        // 供主线程评分：路径/文件名命中数按整词串口径
        pathHits: matchQuery(termsLower, f.rel), nameHits: matchQuery(termsLower, name),
        bodySample: lines.map((l) => l.line).join('\n').slice(0, 4000),
      })
      if (files.length >= limit * 4) break // 候选池 4×limit，评分后截 top limit
    }
    result = { files, scanned, noiseDirs, took_ms: Date.now() - started }
  } else {
    throw new Error('未知操作：' + String(cfg.op))
  }
} catch (e) {
  result = { error: String((e && e.message) || e).slice(0, 200) }
}
parentPort.postMessage(result)
