/**
 * 附件选择与组装（2026-09-07 附件功能；2026-10-17 目录引用 + 全格式登记）：纯逻辑模块，InputCard 消费。
 *
 * 双入口（InputCard 两个隐藏 input）：
 * - 选择文件：input[type=file][multiple] —— 全格式接收：文本白名单扩展读内容
 *   （既有预算闸不变），图片扩展走视觉轨（dataURL+canvas 压缩，kind=image，
 *   上限 4 张，不计文本字符预算），其余格式走「文件引用」轨（2026-10-20 用户口径
 *   「本地应用、不用上传」：仅登记名称+大小；Electron 下带 File.path 磁盘绝对
 *   路径，登记条目直接给模型【本机绝对路径】，read_local_file 无需再询问；
 *   浏览器无 path 时回落询问路径口径；2.1.41~2.1.53 的实体上传轨保留在
 *   buildAttachmentPayload 但 InputCard 不再接线，恢复只需把 uploader 传回）
 * - 选择文件夹：input[type=file][webkitdirectory] —— 「目录引用」口径
 *   （buildFolderReference）：挂 {文件夹名}/ 路径+文件相对路径清单
 *   （剔噪音目录段，≤200 条，每行带类型/大小），不读不上传任何文件内容；
 *   Electron 下由条目绝对路径推【目录绝对路径】，模型按「上级+相对路径」拼接读取
 *
 * 预算（与后端 schemas/chat.py 双闸同口径）：≤50 个文件；文本单文件读入后
 * >100_000 字符截断（留标记）；合计 >200_000 从尾部剔除；被剔除/超限文件
 * 不静默丢弃——追加「附件登记」清单（buildSkippedManifest）留名留大小。
 */
import { compressImage, fileToDataUrl } from './chat-image'

/** 单文件字符上限（截断后含标记须 ≤ schema max_length 100_000） */
export const ATTACH_MAX_FILE_CHARS = 100_000
/** 合计字符预算（后端 _ATTACHMENT_TOTAL_CHARS 同口径） */
export const ATTACH_MAX_TOTAL_CHARS = 200_000
/** 文件数上限（后端 ChatSendIn.attachments max_length=50 同口径） */
export const ATTACH_MAX_FILES = 50
/** 文本轨读入前字节预筛：超过直接按超限跳过（引用轨不预筛，登记条目恒为小文本） */
export const ATTACH_MAX_FILE_BYTES = 500_000

/** 图片轨字节预筛（压缩前原始文件；>15MB 视为超大原图按超限跳过） */
export const ATTACH_MAX_IMAGE_BYTES = 15_000_000
/** 单条消息图片数上限（视觉通道 token 成本闸，后端同口径校验） */
export const ATTACH_MAX_IMAGES = 4

/** 实体上传单文件字节上限（后端 attach_upload_max_mb=20 同口径；超出回落询问路径） */
export const ATTACH_UPLOAD_MAX_BYTES = 20 * 1024 * 1024
/** 每消息实体上传文件数上限（用户拍板 20 个；超出回落询问路径口径） */
export const ATTACH_UPLOAD_MAX_FILES = 20

const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'])

/** 文件名是否图片扩展（视觉轨） */
export function isImageName(name: string): boolean {
  return IMAGE_EXTS.has(extOf(name))
}

const TEXT_EXTS = new Set([
  'txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'jsonl', 'ndjson', 'log', 'xml', 'yml', 'yaml',
  'html', 'htm', 'css', 'scss', 'less', 'js', 'mjs', 'cjs', 'ts', 'tsx', 'jsx', 'vue', 'py',
  'sql', 'java', 'cs', 'go', 'rs', 'c', 'h', 'cpp', 'hpp', 'sh', 'bat', 'ps1', 'ini', 'cfg',
  'conf', 'properties', 'toml', 'env', 'ipynb', 'r', 'gradle',
])

/** 噪音目录段（点开头目录已按段过滤，此处补依赖/版本库/产物巨目录） */
const SKIP_DIR_SEGMENTS = new Set([
  'node_modules', '__pycache__', '.svn', 'dist', 'build', 'target', 'venv',
])

export interface PickedFile {
  /** 原始 File（happy-dom/浏览器；测试可传结构等价替身）。path=Electron 提供的磁盘绝对路径（浏览器无此属性） */
  source: { name: string; size: number; text(): Promise<string>; dataUrl?(): Promise<string>; path?: string }
  /** 相对路径（文件夹模式=webkitRelativePath；文件模式=原始文件名） */
  path: string
  /** 本机磁盘绝对路径（Electron File.path；浏览器环境缺省=登记时无法给出） */
  absPath?: string
}

/** 被跳过/剔除文件的登记条目（留名留大小，供 buildSkippedManifest 汇总） */
export interface SkippedEntry {
  path: string
  size: number
  absPath?: string
}

/**
 * 本机磁盘绝对路径统一入口：桌面客户端 preload 暴露的 m10Native.getPathForFile
 * 优先（Electron 32+ 已移除 File.path，legacy 属性仅在旧客户端/特殊环境存在），
 * 浏览器环境两者皆无 → undefined（登记条目回落询问路径口径）。
 */
export function localPathOf(source: unknown): string | undefined {
  const bridge = (globalThis as { m10Native?: { getPathForFile?: (f: unknown) => string } })
    .m10Native
  if (typeof bridge?.getPathForFile === 'function') {
    try {
      const p = bridge.getPathForFile(source)
      if (typeof p === 'string' && p.length > 0) return p
    } catch {
      /* 原生桥异常 → 回落 legacy 属性 */
    }
  }
  const legacy = (source as { path?: string }).path
  return typeof legacy === 'string' && legacy.length > 0 ? legacy : undefined
}

export interface PickOutcome {
  accepted: PickedFile[]
  /** 相对路径含噪音目录段（点开头/node_modules 等）——不登记，防垃圾入列 */
  skippedNoise: SkippedEntry[]
  /** 文本轨字节超限跳过 */
  skippedOversize: SkippedEntry[]
  /** 文件数超上限截断 */
  skippedCap: SkippedEntry[]
}

/** 字节数人性化显示（B/KB/MB/GB） */
export function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '未知大小'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1).replace(/\.0$/, '')} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1).replace(/\.0$/, '')} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function extOf(name: string): string {
  const idx = name.lastIndexOf('.')
  return idx > 0 ? name.slice(idx + 1).toLowerCase() : ''
}

/** 文件名（或相对路径末段）是否为文本白名单扩展：决定内容轨 vs 引用轨 */
export function isSupportedName(name: string): boolean {
  return TEXT_EXTS.has(extOf(name))
}

/** 相对路径是否整段可采（任一段命中噪音规则即弃；不看扩展名） */
function isNoisePath(path: string): boolean {
  const segments = path.split('/')
  for (let i = 0; i < segments.length - 1; i += 1) {
    const seg = segments[i]
    if (seg.startsWith('.') || SKIP_DIR_SEGMENTS.has(seg)) return true
  }
  return false
}

/**
 * 从 FileList 归一（两入口共用，2026-10-17 全格式口径）：
 * - 相对路径含噪音段 → skippedNoise
 * - 图片扩展 → 视觉轨（字节预筛 15MB）；文本白名单扩展 → 内容轨（预筛 500KB）；
 *   其余全格式 → 引用轨（不预筛）
 * - 采满 ATTACH_MAX_FILES 后余量 → skippedCap
 */
export function pickFiles(
  sources: Array<PickedFile['source']>,
  relativePaths: string[],
): PickOutcome {
  const outcome: PickOutcome = { accepted: [], skippedNoise: [], skippedOversize: [], skippedCap: [] }
  sources.forEach((source, i) => {
    const path = relativePaths[i] ?? source.name
    const absPath = localPathOf(source)
    const entry: SkippedEntry = { path, size: source.size, absPath }
    if (path.includes('/') && isNoisePath(path)) {
      outcome.skippedNoise.push(entry)
      return
    }
    if (isImageName(path)) {
      if (source.size > ATTACH_MAX_IMAGE_BYTES) {
        outcome.skippedOversize.push(entry)
        return
      }
    } else if (isSupportedName(path) && source.size > ATTACH_MAX_FILE_BYTES) {
      outcome.skippedOversize.push(entry)
      return
    }
    if (outcome.accepted.length >= ATTACH_MAX_FILES) {
      outcome.skippedCap.push(entry)
      return
    }
    outcome.accepted.push({ source, path, absPath })
  })
  return outcome
}

export interface ChatAttachmentPayload {
  filename: string
  content: string
  /** 视觉轨（2026-10-17）：kind=image 时 dataUrl 携带压缩后 dataURL，content 恒空串 */
  kind?: 'image'
  dataUrl?: string
}

/** 目录引用清单条目上限（防单附件超 100_000 字符闸；超出截断并留标记） */
export const FOLDER_REF_LIST_CAP = 200

/** 目录引用附件口径：filename 以 '/' 结尾=目录引用（只挂路径+清单，不传内容） */
export function isFolderRefName(filename: string): boolean {
  return filename.endsWith('/')
}

/** 目录清单是否可列：仅剔噪音目录段（点开头/node_modules 等），不看扩展名 */
function isListablePath(path: string): boolean {
  const segments = path.split('/')
  for (let i = 0; i < segments.length - 1; i += 1) {
    const seg = segments[i]
    if (seg.startsWith('.') || SKIP_DIR_SEGMENTS.has(seg)) return false
  }
  return true
}

/** 「文件引用」条目判定（chip 提示与 toast 计数用） */
export function isFileRefPayload(item: ChatAttachmentPayload): boolean {
  return !isFolderRefName(item.filename) && item.content.startsWith('【文件引用】')
}

/** 已实体上传到服务端的引用条目（InputCard 统计每消息实体上传余量用） */
export function isUploadedRefPayload(item: ChatAttachmentPayload): boolean {
  return isFileRefPayload(item) && item.content.includes('【服务端路径】')
}

/** 视觉轨条目判定（chip 缩略图与 toast 计数用） */
export function isImagePayload(item: ChatAttachmentPayload): boolean {
  return item.kind === 'image' && typeof item.dataUrl === 'string'
}

function fileRefItem(path: string, size: number, absPath?: string): ChatAttachmentPayload {
  if (absPath) {
    return {
      filename: path,
      content:
        `【文件引用】${path}（${formatSize(size)}，未上传内容）——文件在用户正在使用的电脑上。`
        + `【本机绝对路径】${absPath}（来自用户桌面客户端，磁盘真实路径）——请直接调用 `
        + `read_local_file 工具读取该路径，无需再向用户询问路径；用户桌面客户端（文件代理）`
        + `在线时即可读取其电脑文件；若读取报「路径不存在」，多为桌面客户端未连接，请提醒`
        + `用户打开 M10 Agent 桌面客户端并登录，或将文件拷贝到服务器后再提供路径。`,
    }
  }
  return {
    filename: path,
    content:
      `【文件引用】${path}（${formatSize(size)}，未上传内容）——本文件仅登记名称与大小`
      + `（本地应用口径，附件不上传服务器）；文件在用户正在使用的电脑上。如需读取内容，`
      + `请向用户询问其绝对路径，再调用 read_local_file 工具读取——用户桌面客户端`
      + `（文件代理）在线时可直接读取其电脑文件；若读取报「路径不存在」，多为桌面客户端`
      + `未连接，请提醒用户打开 M10 Agent 桌面客户端并登录，或将文件拷贝到服务器后再提供路径。`,
  }
}

/** 服务端已落盘的引用条目：真实路径给模型，read_local_file 直接读（docx/doc 服务端解析文本） */
function serverFileRefItem(path: string, size: number, serverPath: string): ChatAttachmentPayload {
  return {
    filename: path,
    content:
      `【文件引用】${path}（${formatSize(size)}，已上传至服务端）——【服务端路径】${serverPath}；`
      + `请直接调用 read_local_file 工具读取该路径（docx/doc 会自动解析文本），无需向用户询问路径。`,
  }
}

/** 实体上传器注入（api/uploadAttachment；纯逻辑模块不直接依赖 api 层，测试可传替身） */
export type AttachUploader = (
  file: Blob,
  filename: string,
) => Promise<{ path: string; filename: string; size: number }>

export interface UploadOptions {
  /** 实体上传器（缺省/未传=全部回落询问路径口径，即 2.1.41 行为） */
  uploader?: AttachUploader
  /** 本消息剩余实体上传名额（InputCard 按已有 isUploadedRefPayload 条目折算；缺省=不限） */
  maxUploads?: number
}

export interface FolderReferenceResult {
  item: ChatAttachmentPayload
  /** 清单内文件总数（噪音目录段剔除后） */
  fileCount: number
}

export interface FolderEntry {
  path: string
  size: number
  absPath?: string
}

/**
 * 从条目绝对路径推目录绝对路径的上一级：取磁盘路径中最后一次出现目录名段之前
 * 的部分（不含目录名段）。相对路径首段即目录名，因此「上级 + 相对路径」即完整
 * 绝对路径。反斜杠/正斜杠统一按段切；推不出（浏览器环境无 File.path）返回 null。
 */
export function folderRootOf(entries: FolderEntry[], folderName: string): string | null {
  for (const e of entries) {
    if (!e.absPath) continue
    const parts = e.absPath.split(/[\\/]+/).filter(Boolean)
    const idx = parts.lastIndexOf(folderName)
    if (idx <= 0) continue
    const root = parts.slice(0, idx).join('\\')
    if (e.absPath.startsWith('\\\\') || e.absPath.startsWith('//')) return '\\\\' + root
    return root
  }
  return null
}

/**
 * 文件夹入口 → 目录引用（2026-10-17 用户口径：选文件夹只挂路径与文件清单，
 * 不读不传任何文件内容）。清单每行带「大小 + 文本/二进制」标注，模型可预判
 * 读取优先级。浏览器 webkitdirectory 限制：拿不到磁盘绝对路径，清单为
 * 「{文件夹名}/…」相对路径。
 * 无一条可用相对路径时返回 null（调用方回落逐文件口径）。
 */
export function buildFolderReference(entries: FolderEntry[]): FolderReferenceResult | null {
  const withDir = entries.filter((e) => e.path.includes('/'))
  if (withDir.length === 0) return null
  const folderName = withDir[0].path.slice(0, withDir[0].path.indexOf('/'))
  const listed = withDir.filter((e) => isListablePath(e.path)).sort((a, b) => a.path.localeCompare(b.path))
  const shown = listed.slice(0, FOLDER_REF_LIST_CAP)
  const root = folderRootOf(withDir, folderName)
  const headLines = root
    ? [
        `【目录引用】${folderName}/ ——仅挂目录路径与文件清单，未上传文件内容。`,
        `【目录绝对路径】${root}\\${folderName} ——来自用户桌面客户端（磁盘真实路径）。`
          + `清单中每个文件的完整绝对路径 = ${root} + "\\" + 该文件相对路径`
          + `（例如 ${root}\\${(listed[0]?.path ?? folderName).split('/').join('\\')}），`
          + `请直接按拼接路径调用 read_local_file，无需向用户询问路径。`,
      ]
    : [
        `【目录引用】${folderName}/ ——仅挂目录路径与文件清单，未上传文件内容。`,
        `该目录来自用户正在使用的电脑（浏览器只能取相对路径清单），未上传文件内容；`
        + `用户桌面客户端（文件代理）在线时，按用户提供的绝对路径调用 read_local_file`
        + `即可直接读取其电脑上的文件；若读取报「路径不存在」，多为桌面客户端未连接——`
        + `提醒用户打开 M10 Agent 桌面客户端并登录，或将文件拷贝到服务器本机；附件不上传服务器。`,
      ]
  const lines = [
    ...headLines,
    `共 ${listed.length} 个文件：`,
    ...shown.map(
      (e) => `- ${e.path}（${formatSize(e.size)}，${isSupportedName(e.path) ? '文本' : '二进制'}）`,
    ),
  ]
  if (listed.length > shown.length) {
    lines.push(`…（文件过多，清单仅列前 ${FOLDER_REF_LIST_CAP} 个）`)
  }
  return {
    item: { filename: `${folderName}/`, content: lines.join('\n') },
    fileCount: listed.length,
  }
}

export interface AttachmentBuildResult {
  items: ChatAttachmentPayload[]
  /** 合计预算超限被整文件剔除的登记条目 */
  dropped: SkippedEntry[]
}

/** 截断标记（计入 100_000 上限内；slice 预算留足标记长度） */
const TRUNCATE_MARKER = (original: number): string =>
  `\n…（附件过长，已截断至前 ${ATTACH_MAX_FILE_CHARS} 字符，原文件共 ${original} 字符）`

/** 内容嗅探窗口：首段出现 NUL 字节按二进制处理（防改名二进制乱码入上下文） */
const BINARY_SNIFF_LEN = 8192

/**
 * 组装 payload（2026-10-17 全格式 + 视觉轨）：
 * - 图片轨 → dataURL 读入 + canvas 压缩（不计文本预算；超 ATTACH_MAX_IMAGES
 *   张的余量记入 dropped 留痕）
 * - 引用轨（非白名单扩展）→ 文件引用条目（不读内容，无预算压力）
 * - 内容轨：读入后首段含 NUL → 降级文件引用；超 100k 截断留标记；
 *   合计超 200_000 整文件剔除并记入 dropped
 */
export async function buildAttachmentPayload(
  accepted: PickedFile[],
  upload?: UploadOptions,
): Promise<AttachmentBuildResult> {
  const items: ChatAttachmentPayload[] = []
  const dropped: SkippedEntry[] = []
  let total = 0
  let imageCount = 0
  let uploadCount = 0
  for (const picked of accepted) {
    if (isImageName(picked.path)) {
      if (imageCount >= ATTACH_MAX_IMAGES) {
        dropped.push({ path: picked.path, size: picked.source.size, absPath: picked.absPath })
        continue
      }
      const raw = picked.source.dataUrl
        ? await picked.source.dataUrl()
        : await fileToDataUrl(picked.source as unknown as Blob)
      const dataUrl = await compressImage(raw)
      if (!dataUrl.startsWith('data:image/')) {
        dropped.push({ path: picked.path, size: picked.source.size, absPath: picked.absPath })
        continue
      }
      imageCount += 1
      items.push({ filename: picked.path, content: '', kind: 'image', dataUrl })
      continue
    }
    if (!isSupportedName(picked.path)) {
      // 实体上传轨（2026-10-19）：有上传器 + 名额未满 + ≤20MB → 上传落盘，
      // 服务端绝对路径写进条目；无上传器/超限/失败 → 回落询问路径口径
      if (
        upload?.uploader &&
        (upload.maxUploads === undefined || uploadCount < upload.maxUploads) &&
        picked.source.size <= ATTACH_UPLOAD_MAX_BYTES
      ) {
        try {
          const up = await upload.uploader(picked.source as unknown as Blob, picked.path)
          uploadCount += 1
          items.push(serverFileRefItem(picked.path, picked.source.size, up.path))
          continue
        } catch {
          // 上传失败（网络/闸/服务端错误）回落，不打断整批附件组装
        }
      }
      items.push(fileRefItem(picked.path, picked.source.size, picked.absPath))
      continue
    }
    const raw = await picked.source.text()
    if (raw.slice(0, BINARY_SNIFF_LEN).includes('\u0000')) {
      items.push(fileRefItem(picked.path, picked.source.size, picked.absPath))
      continue
    }
    let content = raw
    if (content.length > ATTACH_MAX_FILE_CHARS) {
      content = content.slice(0, ATTACH_MAX_FILE_CHARS - TRUNCATE_MARKER(content.length).length) + TRUNCATE_MARKER(content.length)
    }
    if (total + content.length > ATTACH_MAX_TOTAL_CHARS) {
      dropped.push({ path: picked.path, size: picked.source.size, absPath: picked.absPath })
      continue
    }
    total += content.length
    items.push({ filename: picked.path, content })
  }
  return { items, dropped }
}

/**
 * 超限留痕（2026-10-17 优化1）：被剔除/跳过的文件汇总为一条「附件登记」清单
 * 附件（名+大小），模型与用户都能看到哪些文件未上传，可引导改用
 * read_local_file 补读。无条目返回 null。
 */
export function buildSkippedManifest(skipped: SkippedEntry[]): ChatAttachmentPayload | null {
  if (skipped.length === 0) return null
  const lines = [
    `【附件登记】以下 ${skipped.length} 个文件因超出限制未上传内容（单文件/合计预算或数量上限）：`,
    ...skipped.map((e) =>
      e.absPath
        ? `- ${e.path}（${formatSize(e.size)}）——【本机绝对路径】${e.absPath}`
        : `- ${e.path}（${formatSize(e.size)}）`,
    ),
  ]
  return { filename: '未上传清单.md', content: lines.join('\n') }
}
