/**
 * 对话接口（任务分解-迭代2.md 契约 7.2/7.3）。
 * - SSE 客户端：fetch + ReadableStream + AbortController + 手动分帧解析（D2-2；
 *   EventSource 只支持 GET 且不能自定义请求头，认证与入参都过不去，故不用）。
 *   流开始前的错误走 JSON 信封抛 ApiError；流开始后的错误走 error 事件（共享约定 8）；
 *   未知事件类型（stopped 等契约保留事件）一律忽略；
 *   心跳注释帧（": ping"）忽略。
 * - 迭代 10（任务分解-迭代10 §7.12）：ChatStreamParams +expertId（D10-22 会话级专家绑定，
 *   chat_session.expert_id 持久化）；SSE confirm 卡片事件（R10-08）经 onConfirm 分发——
 *   handler 未注册时忽略（旧调用方安静降级，同 tool 系 D4-11 混部口径）。
 * - AbortController 承载"用户停止"语义：abort = 中断（D2-3）。
 * - sessions 6 接口封装：列表/详情/消息分页/重命名/删除/置顶（归属失败 40401 不暴露存在性）。
 */
import { apiRequest, ApiError, BIZ, expireSession, tokenStore } from './http'
import type {
  AdminSessionDetailOut,
  AdminSessionListOut,
  ArtifactOut,
  ChatMessagePage,
  ChatSessionDetail,
  ChatSessionListOut,
  ConfirmMessageContent,
  RefreshData,
  SseArtifactData,
  SseConfirmData,
  SseDeltaData,
  SseDoneData,
  SseErrorData,
  SseRoundData,
  SseToolEndData,
  SseToolStartData,
  SseUsageData,
} from '../types'

/** SSE 对话请求入参（sessionId 为 null 时新建会话，agentCode 仅新建时消费）。
 *  迭代 6（D6-12）：entryId=应用入口 id（app_entry.id），仅新建会话时透传；
 *  命中 tools_enabled=0 的 published entry → 服务端工具闸口生效，未传/null 回落 agent 级默认。
 *  迭代 10（D10-22）：expertId=专家 id（expert.id），会话级专家绑定；缺省/null=不绑定。
 *  2026-09-07（附件功能）：attachments=文本附件（内容内联传输，后端拼入本轮 user 消息）。 */
export interface ChatStreamParams {
  sessionId: number | null
  agentCode: string | null
  input: string
  entryId?: number | null
  /** 专家 id（expert.id；仅新建会话时消费，续聊以会话为准） */
  expertId?: number | null
  /** 2026-09-12（027）：模型通道 code（仅新建会话时消费并持久化 chat_session.channel_code，
   *  续聊继承；缺省/null=走 agent 绑定/默认通道既有口径） */
  channelCode?: string | null
  /** 2.1.48（三档权限）：权限档位 readonly/auto/full（仅新建会话时消费并持久化
   *  chat_session.permission_mode，续聊继承；缺省/null=auto 既有行为零漂移） */
  permissionMode?: string | null
  /** 附件（2026-10-17 视觉输入：kind='image' 时 data 携带 dataURL；文本附件同既有口径） */
  attachments?: { filename: string; content: string; kind?: 'image'; data?: string }[] | null
  /** ADK 对照 create_session(state)（024 DDL）：初始状态种子，仅新建会话（sessionId=null）时
   *  消费并持久化到 chat_session.initial_state_json；续聊传值忽略。值限基础类型，总长 ≤4KB。 */
  sessionState?: Record<string, string | number | boolean | null> | null
}

/**
 * SSE 事件回调（按事件类型分发；调用方按 data.code 分支，禁按 message）。
 * 迭代 4 增量（§7.3）：onToolStart/onToolEnd/onArtifact 可选——
 * tool_start→tool_end→[artifact] 按 tool_call_id 配对，artifact 紧跟其 tool_end。
 */
export interface ChatStreamHandlers {
  onDelta: (content: string) => void
  onDone: (data: SseDoneData) => void
  onError: (err: SseErrorData) => void
  onToolStart?: (data: SseToolStartData) => void
  onToolEnd?: (data: SseToolEndData) => void
  onArtifact?: (data: SseArtifactData) => void
  /** 迭代 10（§7.12，R10-08）：确认卡片事件（起草落库后下发；按 message_id 就地更新卡片） */
  onConfirm?: (data: SseConfirmData) => void
  /** 工具轮间隙提示（2026-09-07）：LLM 轮开始（≥2 轮）时下发；handler 未注册时忽略（D4-11 同口径） */
  onRound?: (data: SseRoundData) => void
  /** C-2 SSE 帧 v2：每轮真实 LLM 用量事件；handler 未注册时忽略（D4-11 同口径） */
  onUsage?: (data: SseUsageData) => void
  /**
   * 2026-09-12 空转批次：重试链 reset——某次尝试已下发部分 delta 后失败且链上
   * 还有下一步。收到后应清空当前轮已流式文本缓冲；后端紧随重放存量 parts 的
   * 单帧 delta（前轮/缓冲轮贡献不丢）；handler 未注册时忽略（D4-11 同口径）
   */
  onReset?: () => void
}

const SSE_PATH = '/api/v1/chat/completions'
const TRANSCRIBE_PATH = '/api/v1/chat/transcribe'

/**
 * 语音转写（2026-10-17 录音入口）：原始音频字节 + 容器扩展名 → 转写文本。
 * 40102 过期即广播会话过期（与流前校验同口径，不自动重放——录音场景重录即可）。
 */
export async function transcribeAudio(blob: Blob, ext: string): Promise<string> {
  let res: Response
  try {
    res = await fetch(`${TRANSCRIBE_PATH}?ext=${encodeURIComponent(ext)}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        ...(tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {}),
      },
      body: blob,
    })
  } catch {
    throw new ApiError(-1, '网络异常', 0)
  }
  const body = (await res.json().catch(() => null)) as {
    code?: number
    message?: string
    data?: { text?: string }
  } | null
  if (!res.ok || !body || typeof body.code !== 'number' || body.code !== 0) {
    const code = body && typeof body.code === 'number' ? body.code : BIZ.INTERNAL
    const message = body && typeof body.message === 'string' ? body.message : '语音转写失败'
    if (res.status === 401 && code === BIZ.TOKEN_INVALID) expireSession()
    throw new ApiError(code, message, res.status)
  }
  return body.data?.text ?? ''
}

const ATTACH_UPLOAD_PATH = '/api/v1/chat/attachments/upload'

export interface AttachUploadResult {
  path: string
  filename: string
  size: number
}

/**
 * 附件实体上传（2026-10-19「只落盘给路径」）：非文本白名单文件原始字节 →
 * 服务端落盘，返回服务端绝对路径（前端写进「文件引用」条目，模型直接调
 * read_local_file 读取，不再向用户询问本机路径）。
 */
export async function uploadAttachment(file: Blob, filename: string): Promise<AttachUploadResult> {
  let res: Response
  try {
    res = await fetch(`${ATTACH_UPLOAD_PATH}?filename=${encodeURIComponent(filename)}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        ...(tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {}),
      },
      body: file,
    })
  } catch {
    throw new ApiError(-1, '网络异常', 0)
  }
  const body = (await res.json().catch(() => null)) as {
    code?: number
    message?: string
    data?: AttachUploadResult
  } | null
  if (!res.ok || !body || typeof body.code !== 'number' || body.code !== 0) {
    const code = body && typeof body.code === 'number' ? body.code : BIZ.INTERNAL
    const message = body && typeof body.message === 'string' ? body.message : '文件上传失败'
    if (res.status === 401 && code === BIZ.TOKEN_INVALID) expireSession()
    throw new ApiError(code, message, res.status)
  }
  if (!body.data || typeof body.data.path !== 'string' || body.data.path === '') {
    throw new ApiError(BIZ.INTERNAL, '文件上传失败', res.status)
  }
  return body.data
}

/** SSE 链路专用的 token 刷新（40102 流前错误时重放一次；与 http 层 D-8 同口径） */
async function refreshTokens(): Promise<boolean> {
  const refreshToken = tokenStore.refresh
  if (!refreshToken) return false
  try {
    const data = await apiRequest<RefreshData>('/auth/refresh', {
      method: 'POST',
      body: { refresh_token: refreshToken },
      auth: false,
      retry: false,
    })
    tokenStore.save(data.access_token, data.refresh_token)
    return true
  } catch {
    return false
  }
}

/**
 * 发起 SSE 对话流。resolve 仅代表流读取结束（终态经 onDone/onError 回调上报）；
 * 流前校验失败（40102/40301/40001/40304/40401/42901）抛 ApiError；
 * 网络中断（非用户 abort）抛 ApiError(code=-1)；用户 abort 时静默 resolve。
 */
export async function streamChat(
  params: ChatStreamParams,
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
  retried = false,
): Promise<void> {
  let res: Response
  try {
    res = await fetch(SSE_PATH, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {}),
      },
      body: JSON.stringify({
        session_id: params.sessionId,
        agent_code: params.agentCode,
        input: params.input,
        // 迭代 6（D6-12）：应用入口闸口；null 与不传同语义（服务端忽略回落默认）
        entry_id: params.entryId ?? null,
        // 迭代 10（D10-22）：会话级专家绑定；null 与不传同语义
        expert_id: params.expertId ?? null,
        // 2026-09-12（027）：会话级通道绑定；null 与不传同语义（服务端续聊忽略）
        channel_code: params.channelCode ?? null,
        // 2.1.48（三档权限）：会话权限档位；null 与不传同语义（=auto，服务端续聊忽略）
        permission_mode: params.permissionMode ?? null,
        // 2026-09-07（附件功能）：文本附件；null 与不传同语义（服务端零附件零漂移）
        attachments: params.attachments ?? null,
        // ADK 对照 create_session(state)（024）：初始状态种子；null 与不传同语义（服务端续聊忽略）
        session_state: params.sessionState ?? null,
      }),
      signal,
    })
  } catch {
    if (signal.aborted) return
    throw new ApiError(-1, '网络异常', 0)
  }

  const contentType = res.headers.get('content-type') ?? ''
  if (!res.ok || !contentType.includes('text/event-stream')) {
    // 流开始前校验失败：JSON 信封（契约 7.2）
    let code: number = BIZ.INTERNAL
    let message = '服务响应格式异常'
    try {
      const body = (await res.json()) as { code?: number; message?: string }
      if (typeof body.code === 'number') {
        code = body.code
        message = typeof body.message === 'string' ? body.message : message
      }
    } catch {
      // 非 JSON 错误页：按通用内部错误处理
    }
    // 40102 → 刷新后原样重放一次；刷新失败广播会话过期（跳登录）
    if (res.status === 401 && code === BIZ.TOKEN_INVALID && !retried) {
      const refreshed = await refreshTokens()
      if (refreshed) return streamChat(params, handlers, signal, true)
      expireSession()
    }
    throw new ApiError(code, message, res.status)
  }

  if (res.body === null) {
    throw new ApiError(-1, '网络异常', 0)
  }
  await pumpSse(res.body, handlers, signal)
}

/** 读取响应流并手动分帧：帧以空行（\n\n）分隔，尾部残帧随下一包补齐 */
async function pumpSse(
  body: ReadableStream<Uint8Array>,
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  const reader = body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buf = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      let sep = buf.indexOf('\n\n')
      while (sep >= 0) {
        const frame = buf.slice(0, sep)
        buf = buf.slice(sep + 2)
        dispatchFrame(frame, handlers)
        sep = buf.indexOf('\n\n')
      }
    }
    buf += decoder.decode()
    if (buf.trim().length > 0) dispatchFrame(buf, handlers)
  } catch {
    if (signal.aborted) return
    throw new ApiError(-1, '网络异常', 0)
  } finally {
    reader.releaseLock()
  }
}

/** 单帧解析与分发：event:/data: 行；注释帧与未知事件忽略（契约 7.2 事件全枚举） */
function dispatchFrame(frame: string, handlers: ChatStreamHandlers): void {
  let event = 'message'
  const dataLines: string[] = []
  for (const rawLine of frame.split('\n')) {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
    if (line.length === 0 || line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).replace(/^ /, ''))
    }
  }
  if (dataLines.length === 0) return
  let parsed: unknown
  try {
    parsed = JSON.parse(dataLines.join('\n'))
  } catch {
    return // 非 JSON 帧防御性忽略
  }
  switch (event) {
    case 'delta': {
      const data = parsed as Partial<SseDeltaData>
      handlers.onDelta(typeof data.content === 'string' ? data.content : '')
      break
    }
    case 'done':
      handlers.onDone(parsed as SseDoneData)
      break
    case 'error':
      handlers.onError(parsed as SseErrorData)
      break
    // 迭代 4 启用（§7.3）：handler 未注册时忽略（旧调用方安静降级，D4-11 混部口径）
    case 'tool_start':
      handlers.onToolStart?.(parsed as SseToolStartData)
      break
    case 'tool_end':
      handlers.onToolEnd?.(parsed as SseToolEndData)
      break
    case 'artifact':
      handlers.onArtifact?.(parsed as SseArtifactData)
      break
    // 迭代 10 启用（§7.12，R10-08）：confirm 卡片事件；handler 未注册时忽略（D4-11 同口径）
    case 'confirm':
      handlers.onConfirm?.(parsed as SseConfirmData)
      break
    // 工具轮间隙提示（2026-09-07）：round 事件；handler 未注册时忽略（D4-11 同口径）
    case 'round':
      handlers.onRound?.(parsed as SseRoundData)
      break
    // C-2 SSE 帧 v2：每轮真实用量事件；handler 未注册时忽略（D4-11 同口径）
    case 'usage':
      handlers.onUsage?.(parsed as SseUsageData)
      break
    // 2026-09-12 空转批次：重试链 reset；handler 未注册时忽略（D4-11 同口径）
    case 'reset':
      handlers.onReset?.()
      break
    default:
      break // stopped 等契约保留事件：忽略行为顺延
  }
}

// ---------- 会话管理组（契约 7.3，全部挂 agent:chat 权限点） ----------

/** GET /chat/sessions：本人会话列表（置顶优先 + updated_at 倒序，每页 20） */
/** 会话列表排序口径（B1）：置顶优先恒为首序，这里只切时间字段与方向 */
export type SessionOrder = 'updated_desc' | 'updated_asc' | 'created_desc' | 'created_asc'

/** 页签参数（B1）：与后端 counts 的「置顶优先互斥」三桶同口径 */
export interface SessionListFilters {
  q?: string
  order?: SessionOrder
  source?: 'user' | 'task'
  pinned?: boolean
}

/** GET /chat/local-bridge/status：桌面客户端文件代理连接状态（2.1.55 方案A阶段1，徽标用） */
export function getLocalBridgeStatus(): Promise<{ connected: boolean }> {
  return apiRequest<{ connected: boolean }>('/chat/local-bridge/status')
}

export function listSessions(page = 1, size = 20, f: SessionListFilters = {}): Promise<ChatSessionListOut> {
  const parts = [`page=${page}`, `size=${size}`]
  if (f.q) parts.push(`q=${encodeURIComponent(f.q)}`)
  if (f.order) parts.push(`order=${f.order}`)
  if (f.source) parts.push(`source=${f.source}`)
  if (f.pinned !== undefined) parts.push(`pinned=${f.pinned ? 'true' : 'false'}`)
  return apiRequest<ChatSessionListOut>(`/chat/sessions?${parts.join('&')}`)
}

/** GET /chat/sessions/{id}：会话详情（agent_status 供"已下线仅供回看"横幅） */
export function getSession(id: number): Promise<ChatSessionDetail> {
  return apiRequest<ChatSessionDetail>(`/chat/sessions/${id}`)
}

/** GET /chat/sessions/{id}/messages：消息分页回放（无 before_seq 取最近 size 条，响应正序） */
export function getSessionMessages(id: number, beforeSeq?: number, size = 20): Promise<ChatMessagePage> {
  const query = beforeSeq !== undefined ? `before_seq=${beforeSeq}&size=${size}` : `size=${size}`
  return apiRequest<ChatMessagePage>(`/chat/sessions/${id}/messages?${query}`)
}

/** PUT /chat/sessions/{id}：重命名（trim 1~200 字，40001） */
export function renameSession(id: number, title: string): Promise<ChatSessionDetail> {
  return apiRequest<ChatSessionDetail>(`/chat/sessions/${id}`, {
    method: 'PUT',
    body: { title },
  })
}

/** DELETE /chat/sessions/{id}：软删（此后该 id 所有接口 40401） */
export function deleteSession(id: number): Promise<null> {
  return apiRequest<null>(`/chat/sessions/${id}`, { method: 'DELETE' })
}

/** PUT /chat/sessions/{id}/pin：置顶/取消 */
export function pinSession(id: number, isPinned: boolean): Promise<ChatSessionDetail> {
  return apiRequest<ChatSessionDetail>(`/chat/sessions/${id}/pin`, {
    method: 'PUT',
    body: { is_pinned: isPinned },
  })
}

/**
 * PUT /chat/sessions/{id}/rewind：轮级撤回（2026-09-11，ADK rewind 对照）。
 * beforeSeq=要撤回的用户消息 seq：该行及其后全部消息隐藏（非破坏性，服务端标墓碑）；
 * 摘要边界被覆盖时服务端全量回退。错误码：40401 归属 / 40001 目标非未撤回用户消息。
 */
export function rewindSession(id: number, beforeSeq: number): Promise<ChatSessionDetail> {
  return apiRequest<ChatSessionDetail>(`/chat/sessions/${id}/rewind`, {
    method: 'PUT',
    body: { before_seq: beforeSeq },
  })
}

/**
 * GET /chat/sessions/{id}/export：会话导出 JSON 文件下载（2026-09-11；非信封响应，
 * 与 exportArtifactFile 同口径：Content-Disposition 文件名解析 + 错误走 JSON 信封）。
 * 服务端全量文本面过 redact 脱敏管道；撤回段不导出。
 */
export async function exportSessionFile(id: number): Promise<void> {
  let res: Response
  try {
    res = await fetch(`/api/v1/chat/sessions/${id}/export`, {
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  const contentType = res.headers.get('Content-Type') ?? ''
  if (res.ok && !contentType.includes('application/json')) {
    const buf = await res.arrayBuffer()
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
    const plain = /filename="?([^";]+)"?/i.exec(disposition)
    const filename = star ? decodeURIComponent(star[1]) : (plain?.[1] ?? `session-${id}.json`)
    downloadFile(buf, contentType, filename)
    return
  }
  let code: number = BIZ.INTERNAL
  let message = '导出失败，请稍后重试'
  try {
    const body = (await res.json()) as { code?: number; message?: string }
    if (typeof body.code === 'number') {
      code = body.code
      message = typeof body.message === 'string' ? body.message : message
    }
  } catch {
    // 非 JSON 错误页：按通用内部错误处理
  }
  throw new ApiError(code, message, res.status)
}

// ---------- artifact 组（迭代 4 契约 7.6） ----------

/**
 * PUT /chat/messages/{message_id}/command-receipt：确认卡片就地更新为回执（迭代 10 §7.12，R10-08）。
 * 确认/取消成功后调用：服务端按库内事实派生终态 status/result 合并进 content_json 并剥离
 * confirm_token（D10-17 用后作废），不信客户端；幂等重 PUT 同结果。
 * 错误码：40401 消息不存在/非本人、40001 非 confirm 卡片、40901 命令未完结无回执。
 */
export interface CommandReceiptOut {
  id: number
  session_id: number
  content: ConfirmMessageContent
}

export function updateCommandReceipt(messageId: number): Promise<CommandReceiptOut> {
  return apiRequest<CommandReceiptOut>(`/chat/messages/${messageId}/command-receipt`, { method: 'PUT' })
}

/**
 * GET /chat/artifacts/{id}：live 路径全量拉取（SSE artifact 事件只带摘要，D4-8）。
 * 无 datasource:read → 40301；非本人 artifact → 40401（不暴露存在性）。
 */
export function getArtifact(id: number): Promise<ArtifactOut> {
  return apiRequest<ArtifactOut>(`/chat/artifacts/${id}`)
}

// ---------- artifact 导出组（迭代 11：四格式文件下载） ----------

export type ExportFormat = 'html' | 'xlsx' | 'docx' | 'pptx'

/** 触发浏览器下载（迭代 11：blob 按响应 Content-Type 构造，非 CSV 专用） */
function downloadFile(buf: BlobPart, contentType: string, filename: string): void {
  const blob = new Blob([buf], { type: contentType })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

/**
 * GET /chat/artifacts/{id}/export?format=html|xlsx|docx|pptx：产物导出为文件（迭代 11）。
 * 真实响应为非信封二进制：Content-Type 分支 + arrayBuffer 字节保真（与审计 CSV 导出同口径，
 * B-1 修复先例：xlsx/docx/pptx 为 zip 字节，任何文本解码都会破坏）；
 * 文件名优先 RFC 5987 filename*=UTF-8''（保中文标题），回落 ASCII filename。
 * 错误走 JSON 信封：40001 格式 / 40301 无点 / 40401 归属。
 */
export async function exportArtifactFile(id: number, format: ExportFormat): Promise<void> {
  let res: Response
  try {
    res = await fetch(`/api/v1/chat/artifacts/${id}/export?format=${format}`, {
      headers: tokenStore.access ? { Authorization: `Bearer ${tokenStore.access}` } : {},
    })
  } catch {
    throw new ApiError(-1, '网络异常，请检查连接后重试', 0)
  }
  const contentType = res.headers.get('Content-Type') ?? ''
  if (res.ok && !contentType.includes('application/json')) {
    const buf = await res.arrayBuffer()
    const disposition = res.headers.get('Content-Disposition') ?? ''
    const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
    const plain = /filename="?([^";]+)"?/i.exec(disposition)
    const filename = star ? decodeURIComponent(star[1]) : (plain?.[1] ?? `artifact.${format}`)
    downloadFile(buf, contentType, filename)
    return
  }
  // 错误分支：JSON 信封（40001/40301/40401/42901）
  let code: number = BIZ.INTERNAL
  let message = '导出失败，请稍后重试'
  try {
    const body = (await res.json()) as { code?: number; message?: string }
    if (typeof body.code === 'number') {
      code = body.code
      message = typeof body.message === 'string' ? body.message : message
    }
  } catch {
    // 非 JSON 错误页：按通用内部错误处理
  }
  throw new ApiError(code, message, res.status)
}

// ---------- 管理面会话审计组（024 批次5③，全部挂 session:read 权限点） ----------

/**
 * GET /chat/admin/sessions：跨用户会话列表（updated_at 倒序，含已删除会话）。
 * keyword 模糊匹配标题/用户名；无 session:read → 40301。
 */
export function adminListSessions(page = 1, size = 20, keyword?: string): Promise<AdminSessionListOut> {
  const kw = keyword && keyword.trim() ? `&keyword=${encodeURIComponent(keyword.trim())}` : ''
  return apiRequest<AdminSessionListOut>(`/chat/admin/sessions?page=${page}&size=${size}${kw}`)
}

/**
 * GET /chat/admin/sessions/{id}：会话原始详情（只读审计视图）。
 * 原始消息流含撤回墓碑行（hidden=true）与 meta_json 全量原样（不脱敏）。
 * 错误码：40401 不存在 / 40301 无点。
 */
export function adminGetSession(id: number): Promise<AdminSessionDetailOut> {
  return apiRequest<AdminSessionDetailOut>(`/chat/admin/sessions/${id}`)
}
