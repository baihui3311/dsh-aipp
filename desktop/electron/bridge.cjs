/**
 * M10 Agent 桌面客户端本地文件代理（2.1.55，本机 Agent 改造方案A·阶段1）。
 *
 * 登录后经 WS 长连接注册到后端（/api/v1/ws/local-bridge?token=<access_token>），
 * 接收 read_local_file 工具调用并在本机磁盘执行，回传与后端
 * local_file_service.resolve 完全同形状的结构化结果（分页/cursor 逻辑全在服务端）。
 *
 * 阶段1 解析范围：文本类（txt/md/csv/json/代码等）、.doc 启发式。
 * 阶段3（2.1.59）：docx/xlsx/xls/pdf/pptx 由捆绑 Python（pytools/，内嵌
 * 解释器 + 与服务器同版解析库）执行 py_extract.py，提取口径与服务器
 * local_file_service 逐字对齐；组件缺失/超时结构化报错不崩连接。
 */
const fs = require('fs')
const path = require('path')
const crypto = require('crypto')
const { spawn } = require('child_process')
const WebSocket = require('./vendor/ws')

const LIST_CAP = 200
const READ_MAX_CHARS = 100_000
const READ_MAX_BYTES = 5 * 1024 * 1024

// 写入限额（2.1.58 阶段2，与后端 local_file_service.write_files 同口径）
const WRITE_MAX_FILES = 30
const WRITE_MAX_FILE_CHARS = 60_000
const WRITE_MAX_TOTAL_CHARS = 200_000

// 结构化解析（2.1.59 阶段3）：docx/xlsx/xls/pdf/pptx 由捆绑 Python 执行 py_extract.py
const PY_EXTRACT_TIMEOUT_MS = 120_000

const TEXT_EXTS = new Set(('txt,md,markdown,csv,tsv,json,jsonl,ndjson,log,xml,yml,yaml,html,htm,css,scss,less,' +
  'js,mjs,cjs,ts,tsx,jsx,vue,py,sql,java,cs,go,rs,c,h,cpp,hpp,sh,bat,ps1,ini,cfg,conf,properties,toml,env,' +
  'ipynb,r,gradle,srt,lrc').split(','))
const DOC_EXTS = new Set(['doc'])
const DOCX_EXTS = new Set(['docx'])
const XLSX_EXTS = new Set(['xlsx'])
const XLS_EXT = new Set(['xls'])
const PDF_EXTS = new Set(['pdf'])
const PPTX_EXTS = new Set(['pptx'])
const STRUCT_EXTS = new Set([...DOCX_EXTS, ...DOC_EXTS, ...XLSX_EXTS, ...XLS_EXT, ...PDF_EXTS, ...PPTX_EXTS])

const DOC_RUN_RE = /[\u4e00-\u9fffA-Za-z0-9，。：；、（）()【】《》\-\d\u3000\s]{6,}/g

// ---------- 路径归一化（与后端 _normalize_path 同口径） ----------
function normalizePath(p) {
  let clean = String(p || '').trim()
  for (const q of ['"', "'", '「', '」', '『', '』', '“', '”', '‘', '’']) clean = clean.split(q).join('')
  clean = clean.trim()
  const low = clean.toLowerCase()
  if (low.startsWith('file:///')) clean = decodeURIComponent(clean.slice('file:///'.length))
  else if (low.startsWith('file://')) clean = decodeURIComponent(clean.slice('file://'.length))
  return clean.trim()
}

function fmtMtime(ts) {
  const d = new Date(ts)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

function decodeBytes(raw) {
  for (const enc of ['utf-8', 'gbk', 'utf-16le']) {
    try { return new TextDecoder(enc, { fatal: true }).decode(raw) } catch { /* 试下一编码 */ }
  }
  return new TextDecoder('utf-8').decode(raw)
}

// ---------- list（与后端 list_dir 同形状：子目录优先、名称序、200 条上限） ----------
function listDir(dir) {
  let entries
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true })
  } catch (e) {
    return { status: 'error', path: dir, message: `目录读取失败：${e.message}` }
  }
  const items = []
  for (const ent of entries) {
    try {
      const full = path.join(dir, ent.name)
      if (ent.isDirectory()) items.push({ name: ent.name, type: 'dir', size: 0, mtime: fmtMtime(fs.statSync(full).mtimeMs) })
      else if (ent.isFile()) {
        const st = fs.statSync(full)
        items.push({ name: ent.name, type: 'file', size: st.size, mtime: fmtMtime(st.mtimeMs) })
      } else items.push({ name: ent.name, type: 'unknown', size: 0, mtime: '' })
    } catch { items.push({ name: ent.name, type: 'unknown', size: 0, mtime: '' }) }
  }
  items.sort((a, b) => (a.type === 'dir' ? 0 : 1) - (b.type === 'dir' ? 0 : 1) || (a.name < b.name ? -1 : 1))
  const payload = { status: 'ok', path: dir, kind: 'dir', total: items.length, entries: items.slice(0, LIST_CAP) }
  if (items.length > LIST_CAP) {
    payload.truncated = true
    payload.note = `目录共 ${items.length} 项，仅返回前 ${LIST_CAP} 项（按子目录优先+名称排序）`
  }
  return payload
}

// ---------- read（文本 + .doc 启发式 + 结构化五格式走捆绑 Python） ----------
function extractDocText(raw) {
  const text = new TextDecoder('utf-16le', { fatal: false }).decode(raw)
  const runs = text.match(DOC_RUN_RE) || []
  return runs.map((r) => r.trim()).filter(Boolean).join('\n').slice(0, READ_MAX_CHARS)
}

// 捆绑解析组件定位：打包后 resources/pytools；开发态 repo desktop/pytools
function pyToolDir() {
  const candidates = []
  if (process.resourcesPath) candidates.push(path.join(process.resourcesPath, 'pytools'))
  candidates.push(path.join(__dirname, '..', 'pytools'))
  for (const dir of candidates) {
    if (fs.existsSync(path.join(dir, 'python', 'python.exe'))) return dir
  }
  return null
}

// 结构化格式解析：子进程跑 py_extract.py，stdout 末行 JSON；null=组件缺失/超时/崩溃
function pyExtract(p) {
  return new Promise((resolve) => {
    const dir = pyToolDir()
    if (!dir) { resolve(null); return }
    let done = false
    const finish = (v) => { if (!done) { done = true; resolve(v) } }
    let proc
    try {
      proc = spawn(path.join(dir, 'python', 'python.exe'),
        [path.join(dir, 'py_extract.py'), p],
        { env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, windowsHide: true })
    } catch {
      finish(null)
      return
    }
    const timer = setTimeout(() => { try { proc.kill() } catch { /* 忽略 */ } finish(null) }, PY_EXTRACT_TIMEOUT_MS)
    let out = ''
    proc.stdout.on('data', (d) => { out += d.toString('utf8') })
    proc.on('error', () => { clearTimeout(timer); finish(null) })
    proc.on('close', () => {
      clearTimeout(timer)
      const line = out.trim().split(/\r?\n/).filter(Boolean).pop()
      if (!line) { finish(null); return }
      try { finish(JSON.parse(line)) } catch { finish(null) }
    })
  })
}

async function readFile(p) {
  let st
  try { st = fs.statSync(p) } catch { return { status: 'error', path: p, message: '文件不存在' } }
  if (st.isDirectory()) return { status: 'error', path: p, message: '该路径是目录，请用 mode=list 列目录' }
  const size = st.size
  const ext = path.extname(p).slice(1).toLowerCase()
  const base = { status: 'ok', path: p, kind: 'file', size, ext }
  if (size > READ_MAX_BYTES && !STRUCT_EXTS.has(ext)) {
    return { ...base, status: 'error', message: `文件过大（${size} 字节 > ${READ_MAX_BYTES}），不支持读取` }
  }
  const started = Date.now()
  if (DOC_EXTS.has(ext)) {
    let raw
    try { raw = fs.readFileSync(p) } catch (e) { return { status: 'error', path: p, message: `文件读取失败：${e.message}` } }
    base.content = extractDocText(raw)
    base.parse = 'doc_heuristic'
    base.note = '旧版 .doc 二进制格式经启发式提取，表格线/样式丢失，内容可能不完整；请结合上下文谨慎引用'
  } else if (STRUCT_EXTS.has(ext)) {
    const parsed = await pyExtract(p)
    if (parsed && parsed.status === 'ok') {
      Object.assign(base, parsed)
      base.path = p // 归一化后路径优先于子进程回传的原始路径
    } else if (parsed && parsed.status === 'error') {
      return { status: 'error', path: p, message: parsed.message }
    } else if (parsed) {
      return { status: 'error', path: p, message: parsed.message || '解析失败' }
    } else if (!pyToolDir()) {
      return {
        status: 'unsupported', path: p, size, ext,
        message: `客户端未随附结构化解析组件（更新/重装桌面客户端可获得）；`
          + '可解析格式：文本类（txt/md/csv/json/代码等）、.doc（启发式）',
      }
    } else {
      return {
        status: 'error', path: p, size, ext,
        message: `客户端结构化解析组件执行失败（超时或崩溃），请重试；`
          + '可解析格式：docx/xlsx/xls/pdf/pptx、文本类、.doc',
      }
    }
  } else if (TEXT_EXTS.has(ext) || !ext) {
    let raw
    try { raw = fs.readFileSync(p) } catch (e) { return { status: 'error', path: p, message: `文件读取失败：${e.message}` } }
    base.content = decodeBytes(raw).slice(0, READ_MAX_CHARS)
    base.parse = 'text'
  } else {
    return {
      status: 'unsupported', path: p, size, ext,
      message: `.${ext || '无扩展名'} 为二进制格式，暂无解析器。`
        + '可解析格式：文本类（txt/md/csv/json/代码等）、docx/doc、xlsx/xls、pdf、pptx',
    }
  }
  if ((base.content || '').length >= READ_MAX_CHARS) {
    base.truncated = true
    base.note = (base.note || '') + `内容超 ${READ_MAX_CHARS} 字符已截断`
  }
  base.latency_ms = Date.now() - started
  return base
}

// ---------- batch（BFS 递归 + 签名指纹；与后端 batch_tree 同形状） ----------
function walkFiles(root) {
  const out = []
  const queue = [root]
  while (queue.length) {
    const cur = queue.shift()
    let entries = []
    try { entries = fs.readdirSync(cur, { withFileTypes: true }) } catch { continue }
    entries.sort((a, b) => (a.isDirectory() === b.isDirectory() ? (a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1) : a.isDirectory() ? -1 : 1))
    for (const ent of entries) {
      const full = path.join(cur, ent.name)
      try {
        if (ent.isDirectory()) queue.push(full)
        else if (ent.isFile()) out.push(full)
      } catch { /* 跳过不可访问项 */ }
    }
  }
  return out
}

async function batchTree(dir) {
  const files = walkFiles(dir)
  const sig = files.map((f) => {
    try { const st = fs.statSync(f); return `${f}|${st.size}|${Math.floor(st.mtimeMs)}` } catch { return `${f}|-1|0` }
  })
  const fingerprint = crypto.createHash('sha1').update(sig.join('\n'), 'utf8').digest('hex').slice(0, 12)
  const items = []
  let total = 0
  for (const f of files) {
    const r = await readFile(f)
    const content = r.status === 'ok' ? String(r.content || '') : ''
    total += content.length
    items.push({
      path: f, name: path.basename(f), ext: path.extname(f).slice(1).toLowerCase(),
      status: String(r.status || 'error'), parse: r.parse || null,
      chars: content.length, content,
    })
  }
  return { root: dir, file_count: items.length, total_chars: total, files: items, files_fingerprint: fingerprint }
}

// ---------- 工具入口（与后端 resolve 同分派） ----------
async function resolveTool(args) {
  const clean = normalizePath(args && args.path)
  if (!clean) return { status: 'error', message: 'path 必填' }
  const mode = String((args && args.mode) || 'auto')
  let targetMode = mode
  try {
    if (targetMode === 'auto') targetMode = fs.statSync(clean).isDirectory() ? 'list' : 'read'
  } catch {
    return { status: 'error', path: clean, message: '路径不存在' }
  }
  if (targetMode === 'list') {
    let st
    try { st = fs.statSync(clean) } catch { return { status: 'error', path: clean, message: '路径不存在' } }
    if (!st.isDirectory()) return { status: 'error', path: clean, message: '该路径是文件，请用 mode=read 读文件' }
    return listDir(clean)
  }
  if (targetMode === 'batch') {
    let st
    try { st = fs.statSync(clean) } catch { return { status: 'error', path: clean, message: '路径不存在' } }
    if (!st.isDirectory()) {
      return { status: 'error', path: clean, message: 'mode=batch 仅支持目录（批量递归精读）；单文件请用 mode=read' }
    }
    return { ...(await batchTree(clean)), status: 'ok', mode: 'batch' }
  }
  return readFile(clean)
}

// ---------- write（2.1.58 阶段2：写前确认弹窗；校验/落盘与后端 write_files 同口径） ----------
// 「本会话全部允许」的记忆粒度：客户端进程内的可写根 Set（同根后续写入免弹窗，
// 客户端重启即失效——比聊天会话略保守，安全侧）
const sessionWritableRoots = new Set()

function isAbsoluteLocal(p) {
  return /^[a-zA-Z]:[\\/]/.test(p) || p.startsWith('\\\\') || p.startsWith('//')
}

async function writeTool(args, requestApproval) {
  const clean = normalizePath(args && args.path)
  if (!clean) return { status: 'error', message: 'path 必填（写入根目录，本机绝对路径）' }
  if (!isAbsoluteLocal(clean)) {
    return { status: 'error', path: clean, message: 'path 须为本机绝对路径（如 D:\\知识库\\wiki）' }
  }
  const files = args && args.files
  if (!Array.isArray(files) || !files.length) {
    return { status: 'error', path: clean, message: 'files 必填（非空数组，每项 {path, content}）' }
  }
  if (files.length > WRITE_MAX_FILES) {
    return { status: 'error', path: clean,
             message: `单次最多写入 ${WRITE_MAX_FILES} 个文件，超出请分多次调用` }
  }
  const parsed = []
  let totalChars = 0
  for (let i = 0; i < files.length; i++) {
    const item = files[i]
    if (!item || typeof item !== 'object' || Array.isArray(item)) {
      return { status: 'error', path: clean, message: `files[${i + 1}] 须为对象 {path, content}` }
    }
    const rel = normalizePath(String(item.path || '')).replace(/\\/g, '/').replace(/^\/+|\/+$/g, '')
    const parts = rel.split('/').filter((p) => p && p !== '.')
    if (!parts.length) {
      return { status: 'error', path: clean, message: `files[${i + 1}].path 必填（相对根目录的文件路径）` }
    }
    if (parts.some((p) => p === '..' || p.includes(':'))) {
      return { status: 'error', path: clean,
               message: `files[${i + 1}].path 非法：不得包含 .. 或盘符（仅相对根目录的子路径）` }
    }
    const content = item.content == null ? '' : String(item.content)
    if (content.length > WRITE_MAX_FILE_CHARS) {
      return { status: 'error', path: clean,
               message: `files[${i + 1}] 内容 ${content.length} 字符超单文件上限 ${WRITE_MAX_FILE_CHARS}，请拆分文件或分多次调用` }
    }
    totalChars += content.length
    if (totalChars > WRITE_MAX_TOTAL_CHARS) {
      return { status: 'error', path: clean,
               message: `单次写入总量超 ${WRITE_MAX_TOTAL_CHARS} 字符上限，请分多次调用` }
    }
    parsed.push({ parts, rel, content })
  }
  const overwrite = args.overwrite !== false
  // 写前确认弹窗（主进程注入；拒绝/关窗均按拒绝处理，绝不落盘）
  if (typeof requestApproval !== 'function') {
    return { status: 'error', denied: false, path: clean,
             message: '客户端未配置写入确认弹窗，已取消本次写入' }
  }
  if (!sessionWritableRoots.has(clean)) {
    let choice
    try {
      choice = await requestApproval({
        root: clean,
        overwrite,
        files: parsed.map((it) => ({ path: it.rel, chars: it.content.length })),
      })
    } catch (e) {
      return { status: 'error', denied: true, path: clean,
               message: `写入确认弹窗异常（${e.message}），未写入任何文件` }
    }
    if (choice === 'session') sessionWritableRoots.add(clean)
    else if (choice !== 'once') {
      return { status: 'error', denied: true, path: clean,
               message: '用户在客户端确认弹窗中拒绝了本次写入，未写入任何文件；'
                        + '请勿重试同一路径，先与用户确认写入意图或调整方案' }
    }
  }
  const outFiles = []
  let written = 0
  let skipped = 0
  for (const it of parsed) {
    const full = path.join(clean, ...it.parts)
    try {
      fs.mkdirSync(path.dirname(full), { recursive: true })
      if (fs.existsSync(full) && !overwrite) {
        outFiles.push({ path: it.rel, status: 'exists_skipped', chars: 0 })
        skipped++
        continue
      }
      fs.writeFileSync(full, it.content, 'utf8')
      outFiles.push({ path: it.rel, status: 'written', chars: it.content.length })
      written++
    } catch (e) {
      return { status: 'error', path: clean, files: outFiles,
               message: `写入 ${it.rel} 失败：${e.message}` }
    }
  }
  return {
    status: 'ok', mode: 'write', root: clean,
    files: outFiles, written, exists_skipped: skipped, total_chars: totalChars,
    note: '以上文件已实际写入用户本机磁盘；若本次计划写入的文件尚未全部写完，'
          + '请继续调用本工具补齐剩余文件，全部完成后列出实际目录树与文件清单，'
          + '再向用户总结交付',
  }
}

// ---------- WS 客户端（token 经 webContents localStorage 获取） ----------
// 2.1.64 现场缺陷修复（连上即断死循环）：
// ① 比较**身份键**（JWT sub+tv）而非 token 原文——前端静默刷新 access_token 时身份不变，
//    旧实现会把长连接拆掉重建，token 抖动期即形成「连上→毫秒级关闭→10s 重连」风暴；
// ② 读空去抖——页面导航/重载瞬间 executeJavaScript 会偶发读回空串，旧实现一次读空即拆桥；
// ③ 连接世代号——迟到的 close/message 回调不得动已接替的新连接（含主动关闭后的重连排期）；
// ④ startBridge 幂等——重复建窗不再叠加轮询定时器（旧实现会泄漏一个永久并行的 watch）；
// ⑤ 全程落盘诊断（close code/reason/决策依据），现场可回传定位。
let ws = null
let generation = 0
let currentServer = null
let reconnectTimer = null
let tokenProbeTimer = null
let lastIdentity = ''
let emptyReads = 0
let stopped = false
let writeApprovalHook = null
let diagSink = null

function diag(event, detail) {
  const line = `${new Date().toISOString()} ${event}${detail ? ' ' + JSON.stringify(detail) : ''}`
  console.log('[m10-bridge]', line)
  if (typeof diagSink === 'function') {
    try { diagSink(line) } catch { /* 诊断不得影响主流程 */ }
  }
}

// JWT payload 的 sub+tv；非 JWT（测试桩/异常格式）退回原文比较，语义与原实现一致
function identityOf(token) {
  try {
    const seg = String(token).split('.')[1] || ''
    const payload = JSON.parse(Buffer.from(seg, 'base64').toString('utf8'))
    if (payload && payload.sub != null) return `${payload.sub}:${payload.tv == null ? '' : payload.tv}`
  } catch { /* 落到原文比较 */ }
  return String(token)
}

function wsUrl(serverUrl, token) {
  return serverUrl.replace(/^http/i, 'ws') + '/api/v1/ws/local-bridge?token=' + encodeURIComponent(token)
}

// 主动拆桥：先抬世代再 close，令该连接的迟到回调（含重连排期）全部作废
function dropConnection(reason) {
  const sock = ws
  ws = null
  generation += 1
  if (sock) { try { sock.close(1000, reason) } catch { /* 忽略 */ } }
}

// 2.1.72 现场邮件 WD-3：经网关（IIS ARR :80/:8443）时 WebSocket 帧可能不被转发
// （握手 101 合规但帧被吞 → close 1006 循环）。连续 N 次 1006 后，提示回退
// 后端直连端口（:8100）——是否切换由设置页/用户决策，桥侧只落盘诊断与提示。
let consecutiveAbnormalClose = 0

function connect(serverUrl, token) {
  if (ws && (ws.readyState === 0 || ws.readyState === 1)) return
  const gen = generation + 1
  let sock
  try {
    // rejectUnauthorized=false：容忍 IIS 自签名证书（2.1.61 HTTPS 部署），对 ws:// 明文无影响
    sock = new WebSocket(wsUrl(serverUrl, token), { handshakeTimeout: 8000, rejectUnauthorized: false })
  } catch (e) {
    diag('建连抛错，转退避重连', { msg: e.message })
    scheduleReconnect(serverUrl, token)
    return
  }
  generation = gen
  ws = sock
  sock.on('open', () => {
    consecutiveAbnormalClose = 0
    diag('文件代理已连接', { server: serverUrl, gen })
  })
  sock.on('message', (raw) => {
    if (gen !== generation) return
    let msg = null
    try { msg = JSON.parse(raw.toString('utf8')) } catch { return }
    if (!msg || msg.type !== 'tool_call') return
    const argPath = String((msg.args && msg.args.path) || '')
    const startedAt = Date.now()
    diag('收到工具调用', { tool: msg.tool, mode: (msg.args && msg.args.mode) || 'auto', path: argPath.slice(0, 160) })
    const handle = async () => {
      if (msg.tool === 'read_local_file') return resolveTool(msg.args || {})
      if (msg.tool === 'write_local_file') return writeTool(msg.args || {}, writeApprovalHook)
      return { status: 'error', message: `未知工具：${msg.tool}` }
    }
    Promise.resolve().then(handle).then((result) => {
      diag('工具回传', { tool: msg.tool, status: result && result.status, ms: Date.now() - startedAt })
      try { sock.send(JSON.stringify({ type: 'tool_result', id: msg.id, result })) } catch { /* 断线由重连兜底 */ }
    }).catch((e) => {
      const result = { status: 'error', message: `客户端执行异常：${e.message}` }
      diag('工具异常', { tool: msg.tool, msg: e.message, ms: Date.now() - startedAt })
      try { sock.send(JSON.stringify({ type: 'tool_result', id: msg.id, result })) } catch { /* 忽略 */ }
    })
  })
  sock.on('close', (code, reason) => {
    const stale = gen !== generation
    diag('连接关闭', { code, reason: String(reason || ''), stale, gen })
    if (stale || ws !== sock) return
    ws = null
    // 1006=异常关闭（无握手完成）；连续多次 → 高度怀疑网关不转发 WS 帧，
    // 提示直连后端端口（:8100）可绕过网关限制（现场邮件第 2 项口径）
    if (code === 1006) {
      consecutiveAbnormalClose += 1
      if (consecutiveAbnormalClose === 3) {
        diag(
          '连续异常关闭（疑似网关不转发 WebSocket 帧）',
          { hint: '请在服务器地址后显式使用后端直连端口（如 http://IP:8100）重试；'
                + '或改用本方标准 HTTPS :8443 部署口径', consecutive: consecutiveAbnormalClose }
        )
      }
    } else if (code === 1000) {
      consecutiveAbnormalClose = 0
    }
    scheduleReconnect(serverUrl, token)
  })
  sock.on('error', (e) => diag('连接异常（重连兜底）', { msg: e.message }))
}

function scheduleReconnect(serverUrl, token) {
  if (stopped || reconnectTimer) return
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null
    if (!stopped && lastIdentity && !ws) connect(serverUrl, token)
  }, 10_000)
}

// token 出现在登录后（localStorage 写入晚于 loadURL），低频轮询直到拿到再建连。
// 判据是身份键（sub+tv）：同一用户刷新 token 不动连接；换账号/登出才重建；
// 读空须连续两次（页面导航期偶发空串不拆桥）。getToken 可返回 Promise。
function startTokenWatch(getToken) {
  if (tokenProbeTimer) clearInterval(tokenProbeTimer)
  tokenProbeTimer = setInterval(() => {
    Promise.resolve().then(getToken).then((token) => {
      token = String(token || '')
      if (!token) {
        emptyReads += 1
        if (emptyReads === 2 && ws) {
          diag('连续读空判定登出，拆桥')
          dropConnection('logout')
          lastIdentity = ''
        }
        return
      }
      emptyReads = 0
      const identity = identityOf(token)
      if (identity === lastIdentity) {
        // 身份未变：连接缺失时交给重连退避兜底，绝不在轮询里直连
        //（直连会与退避定时器竞争，多端同账号时放大成互踢风暴）
        if (!ws && !reconnectTimer && currentServer && !stopped) {
          scheduleReconnect(currentServer, token)
        }
        return
      }
      const first = !lastIdentity
      lastIdentity = identity
      diag(first ? '取得登录身份，建桥' : '登录身份变化，重建桥', { identity, first })
      if (ws) dropConnection('identity_changed')
      if (currentServer) connect(currentServer, token)
    }).catch(() => { /* 读取失败下轮再试 */ })
  }, 4000)
}

function startBridge(serverUrl, getToken, requestWriteApproval, logger) {
  stopped = false
  currentServer = serverUrl
  writeApprovalHook = typeof requestWriteApproval === 'function' ? requestWriteApproval : null
  diagSink = typeof logger === 'function' ? logger : null
  startTokenWatch(getToken)
}

function stopBridge() {
  stopped = true
  if (tokenProbeTimer) { clearInterval(tokenProbeTimer); tokenProbeTimer = null }
  if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null }
  if (ws) dropConnection('shutdown')
  lastIdentity = ''
  emptyReads = 0
}

module.exports = { resolveTool, writeTool, startBridge, stopBridge, identityOf, diag }
