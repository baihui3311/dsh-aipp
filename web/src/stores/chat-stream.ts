/**
 * 对话流引擎（chat.ts 拆分 P1-29）：模块级非响应式运行态 + 50ms 合帧 + SSE 事件状态机。
 *
 * 职责：delta 合帧渲染、abort 通道、在途工具表、confirm 卡/artifact/live 终态收口——
 * 全部以「函数 + 显式传入 store」实现；store（./chat）只做编排与消费方 API 承载。
 * 本模块与 store 存在类型级循环引用（import type，编译期擦除），运行时单向依赖。
 *
 * 50ms 合帧渲染（D1/R5）：delta 先入模块级缓冲，setTimeout 50ms 周期 flush 到响应式文本，
 * 避免逐 token 直渲在低配终端掉帧闪屏；用 setTimeout 而非 rAF（后台标签页节流异常）。
 */
import { ApiError, BIZ, resolveApiMode, tokenStore } from '../api/http'
import * as chatApi from '../api/chat'
import { chatMock } from './chat-mock-bridge'
import expertTexts from '../components/chat/texts-expert.json'
import { useToast } from '../composables/useToast'
import type {
  ArtifactUi,
  ChatAttachmentMeta,
  ChatStreamStore,
  ChatUiMessage,
} from './chat-types'
import type {
  ChatMessageOut,
  ConfirmMessageContent,
  SseArtifactData,
  SseConfirmData,
  SseDoneData,
  SseRoundData,
  SseToolEndData,
  SseToolStartData,
  SseUsageData,
  ToolCallContent,
} from '../types'

/** 引擎函数的 store 参数最小结构面（真 store 实例结构兼容） */
type ChatStore = ChatStreamStore

// ---------- 模块级非响应式运行态（不进 Pinia state，避免无意义深度响应） ----------
let localSeq = 0
let abortCtl: AbortController | null = null
let flushTimer: number | null = null
let deltaBuffer = ''
/** 当前进行中的 assistant 气泡（响应式对象引用，flush 直接改 text 触发渲染） */
let activeAssistant: ChatUiMessage | null = null
/** 当前进行中的 user 气泡 localId（loading 态停止=放弃本次时一并移除） */
let activeUserLocalId: number | null = null
/** context_truncated 一次性轻提示去重（按会话，R2-03） */
const contextHinted = new Set<number>()
/** 在途工具调用（tool_call_id → tool 行响应式消息；tool_end 配对/中断置灰用） */
const inflightTools = new Map<string, ChatUiMessage>()
/** 最近一次成功 tool_end 的耗时（artifact 紧跟其 tool_end，卡片状态栏「查询耗时」来源） */
let lastToolLatencyMs: number | null = null

const FLUSH_INTERVAL_MS = 50

function scheduleFlush(): void {
  if (flushTimer !== null) return
  flushTimer = window.setTimeout(() => {
    flushTimer = null
    flushDelta()
  }, FLUSH_INTERVAL_MS)
}

function flushDelta(): void {
  if (deltaBuffer.length === 0) return
  if (activeAssistant) activeAssistant.text += deltaBuffer
  deltaBuffer = ''
}

function cancelFlush(): void {
  if (flushTimer !== null) {
    window.clearTimeout(flushTimer)
    flushTimer = null
  }
}

/** 中断/链路错误时在途工具进度置灰「已停止」（A1④：已完成折叠块与已产 artifact 保留） */
function stopInflightTools(): void {
  inflightTools.forEach((msg) => {
    if (msg.toolCall && msg.toolCall.phase === 'running') msg.toolCall.phase = 'stopped'
  })
  inflightTools.clear()
}

/** 生成进度条（2026-09-12）：轮流态清理（终态/中断/切换会话统一口径） */
function resetTurnProgress(store: ChatStore): void {
  store.turnStartedAt = null
  store.turnToolRunning = 0
  store.turnToolCount = 0
  store.turnReportPhase = false
}

/** 本地自增 key（openSession mock 卡片合并等外部增量场景） */
export function nextLocalSeq(): number {
  localSeq += 1
  return localSeq
}

/** resend 复用原 user 气泡（首轮已落库）：清 activeUserLocalId 防 40903 终态误删该气泡 */
export function clearActiveUserLocalId(): void {
  activeUserLocalId = null
}

export function toUiMessage(m: ChatMessageOut): ChatUiMessage {
  localSeq += 1
  const isTool = m.role === 'tool' && m.msg_type === 'tool_call'
  const toolContent = isTool ? (m.content as ToolCallContent) : null
  // 迭代 10（§7.12）：assistant 行 msg_type='confirm' → 确认卡片（正文为卡片素材，无文本）
  const isConfirm = m.role === 'assistant' && m.msg_type === 'confirm'
  const confirmContent = isConfirm ? (m.content as ConfirmMessageContent) : null
  // 2026-09-07（附件功能）：user 行 content_json.attachments 元数据 → 气泡附件行
  const userAttachments =
    m.role === 'user' && !isTool
      ? ((m.content as { attachments?: ChatAttachmentMeta[] | null }).attachments ?? undefined)
      : undefined
  return {
    localId: localSeq,
    id: m.id,
    seq: m.seq,
    role: m.role,
    msgType: m.msg_type,
    text: isTool || isConfirm ? '' : (m.content as { text: string }).text,
    status: m.truncated ? 'stopped' : 'done',
    truncated: m.truncated,
    errorCode: null,
    model: m.model,
    tokensIn: m.tokens_in,
    tokensOut: m.tokens_out,
    latencyMs: m.latency_ms,
    // 迭代 4 D4-7：tool 行回放为静态折叠块（无进度条态，PRD 5.1）
    toolCall: toolContent
      ? {
          toolCallId: `replay_${m.id}`,
          tool: toolContent.tool,
          display: toolContent.display,
          args: toolContent.args ?? {},
          phase: toolContent.status === 'ok' ? 'ok' : 'error',
          rowCount: toolContent.row_count,
          latencyMs: toolContent.latency_ms,
          truncated: toolContent.truncated,
          error: toolContent.error,
        }
      : null,
    // 迭代 4 D4-8：assistant 内嵌 artifacts 直接渲染（回放不重新拉取）
    artifacts: (m.artifacts ?? []).map((a) => ({
      id: a.id,
      kind: a.kind,
      title: a.title,
      rowCount: a.row_count,
      truncated: a.truncated,
      latencyMs: null,
      state: 'ready' as const,
      errorCode: null,
      data: a,
    })),
    confirm: confirmContent,
    // 2026-09-07（附件功能）：user 行附件元数据（回放气泡附件 chip 行）
    attachments: userAttachments,
  }
}

export function pushUserMessage(
  store: ChatStore,
  text: string,
  attachments?: ChatAttachmentMeta[],
): ChatUiMessage {
  localSeq += 1
  const msg: ChatUiMessage = {
    localId: localSeq,
    id: null,
    seq: store.messages.length > 0 ? store.messages[store.messages.length - 1].seq + 1 : 1,
    role: 'user',
    msgType: 'text',
    text,
    status: 'done',
    truncated: false,
    errorCode: null,
    model: null,
    tokensIn: null,
    tokensOut: null,
    latencyMs: null,
    toolCall: null,
    artifacts: [],
    confirm: null,
    ...(attachments && attachments.length > 0 ? { attachments } : {}),
  }
  store.messages.push(msg)
  activeUserLocalId = msg.localId
  return msg
}

export function pushAssistantPlaceholder(store: ChatStore): ChatUiMessage {
  localSeq += 1
  const msg: ChatUiMessage = {
    localId: localSeq,
    id: null,
    seq: store.messages.length > 0 ? store.messages[store.messages.length - 1].seq + 1 : 1,
    role: 'assistant',
    msgType: 'text',
    text: '',
    status: 'loading',
    truncated: false,
    errorCode: null,
    model: null,
    tokensIn: null,
    tokensOut: null,
    latencyMs: null,
    toolCall: null,
    artifacts: [],
    confirm: null,
  }
  store.messages.push(msg)
  // 必须持有响应式代理（而非原始对象）：直接改原始对象不经过 Proxy set 陷阱，视图不更新
  activeAssistant = store.messages[store.messages.length - 1]
  return activeAssistant
}

/**
 * tool_start（迭代 4 §7.3）：建 role='tool' 进度消息并登记在途表（tool_end 配对/中断置灰）。
 * 布局（D4-7 + spike 形态①）：
 * - 常规：插入 assistant 占位气泡之前（user → tool… → assistant）
 * - delta 前言先于 tool_start（真实模型要工具轮先发 content 前言）：前言已在当前气泡上文渲染，
 *   则前言气泡封口（保持其文字），tool 行追加其后，并新开 assistant 续写气泡承接后续 delta——
 *   时间序忠实呈现 前言→工具→正文，无布局错乱。
 */
export function pushToolMessage(store: ChatStore, data: SseToolStartData): void {
  // 先把合帧缓冲中的前言残段 flush 进气泡，再判定布局
  cancelFlush()
  flushDelta()
  const hasPreface = activeAssistant !== null && activeAssistant.text.length > 0
  localSeq += 1
  const msg: ChatUiMessage = {
    localId: localSeq,
    id: null,
    seq: store.messages.length > 0 ? store.messages[store.messages.length - 1].seq + 1 : 1,
    role: 'tool',
    msgType: 'tool_call',
    text: '',
    status: 'done',
    truncated: false,
    errorCode: null,
    model: null,
    tokensIn: null,
    tokensOut: null,
    latencyMs: null,
    toolCall: {
      toolCallId: data.tool_call_id,
      tool: data.tool,
      display: data.display,
      args: data.args ?? {},
      phase: 'running',
      rowCount: null,
      latencyMs: null,
      truncated: false,
      error: null,
    },
    artifacts: [],
    confirm: null,
  }
  if (hasPreface) {
    // 前言气泡封口：tool 行与续写气泡依次追加在其后
    store.messages.push(msg)
    inflightTools.set(data.tool_call_id, store.messages[store.messages.length - 1])
    localSeq += 1
    const continuation: ChatUiMessage = {
      localId: localSeq,
      id: null,
      seq: msg.seq + 1,
      role: 'assistant',
      msgType: 'text',
      text: '',
      status: 'streaming',
      truncated: false,
      errorCode: null,
      model: null,
      tokensIn: null,
      tokensOut: null,
      latencyMs: null,
      toolCall: null,
      artifacts: [],
      confirm: null,
    }
    store.messages.push(continuation)
    activeAssistant = store.messages[store.messages.length - 1]
  } else {
    const anchorIdx = activeAssistant
      ? store.messages.findIndex((m) => m.localId === activeAssistant?.localId)
      : -1
    if (anchorIdx >= 0) {
      store.messages.splice(anchorIdx, 0, msg)
      inflightTools.set(data.tool_call_id, store.messages[anchorIdx])
    } else {
      store.messages.push(msg)
      inflightTools.set(data.tool_call_id, store.messages[store.messages.length - 1])
    }
  }
  // 工具阶段同样视为生成中（loading→streaming 态切换由 delta 承担；工具事件先到时直接进 streaming）
  if (store.phase === 'loading') {
    store.phase = 'streaming'
    if (activeAssistant) activeAssistant.status = 'streaming'
  }
  // 生成进度条（2026-09-12）：在途工具计数；save_report 启动即进入产出物生成阶段
  store.turnToolRunning += 1
  if (data.tool === 'save_report') store.turnReportPhase = true
}

/** tool_end（§7.3 按 tool_call_id 配对）：进度条 → 折叠态（ok/error）；记录耗时供 artifact 状态栏 */
export function finishToolCall(data: SseToolEndData): void {
  const msg = inflightTools.get(data.tool_call_id)
  if (!msg?.toolCall) return
  inflightTools.delete(data.tool_call_id)
  msg.toolCall.phase = data.status === 'ok' ? 'ok' : 'error'
  msg.toolCall.rowCount = data.row_count
  msg.toolCall.latencyMs = data.latency_ms
  msg.toolCall.truncated = data.truncated
  msg.toolCall.error = data.error
  if (data.status === 'ok') lastToolLatencyMs = data.latency_ms
}

/**
 * artifact 事件（§7.3 摘要；D4-8 live 路径）：挂到当前 assistant 气泡并即拉全量渲染
 * （文字未写完表格卡已可见）；失败置 errorCode 由卡片按 code 分支呈现。
 */
export function attachArtifact(store: ChatStore, data: SseArtifactData): void {
  if (!activeAssistant) return
  const entry: ArtifactUi = {
    id: data.artifact_id,
    kind: data.kind,
    title: data.title,
    rowCount: data.row_count,
    truncated: data.truncated,
    latencyMs: lastToolLatencyMs,
    state: 'loading',
    errorCode: null,
    data: null,
  }
  activeAssistant.artifacts.push(entry)
  // 必须持有响应式代理再异步改（同 pushAssistantPlaceholder 口径）：改原始对象绕过
  // Proxy set 陷阱不触发渲染——最后一张卡的 GET 常在 done 终态渲染之后才返回，
  // 流末再无其他响应式变更，卡将永远停在 loading 骨架（2026-09-07 实证修复）
  void fetchArtifact(store, activeAssistant.artifacts[activeAssistant.artifacts.length - 1])
}

/** live 路径全量拉取（GET /chat/artifacts/{id}；40301 无点 / 40401 归属，按 code 分支） */
export async function fetchArtifact(_store: ChatStore, entry: ArtifactUi): Promise<void> {
  try {
    const full = await chatApi.getArtifact(entry.id)
    entry.data = full
    entry.rowCount = full.row_count
    entry.truncated = full.truncated
    entry.state = 'ready'
  } catch (e) {
    entry.errorCode = e instanceof ApiError ? e.code : -1
    entry.state = 'error'
  }
}

/**
 * SSE confirm 卡片事件（迭代 10 §7.12，R10-08）：tool_end 之后、正文 delta 之前到达——
 * 卡片行插入 activeAssistant 占位气泡之前（回放序：user → tool… → confirm 卡 → assistant 正文）。
 * 帧形态守卫：T10 实测帧为平铺（command_id/title/... + additive message_id/tool_call_id），
 * T26⑤ D10-33① 类型已平铺化对齐后端实帧——嵌套 content 分支保留作防御（content 缺省即按平铺取）。
 */
export function pushConfirmCard(store: ChatStore, data: SseConfirmData): void {
  cancelFlush()
  flushDelta()
  const raw = data as unknown as Record<string, unknown>
  const nested = raw.content as ConfirmMessageContent | undefined
  const content: ConfirmMessageContent =
    nested && typeof nested === 'object' && typeof nested.command_id !== 'undefined'
      ? nested
      : ({
          command_id: raw.command_id as number | string,
          command_pk: raw.command_pk as number | undefined,
          scene_code: String(raw.scene_code ?? ''),
          title: String(raw.title ?? ''),
          params: (raw.params as Record<string, unknown>) ?? {},
          preview: raw.preview as string,
          expire_at: (raw.expire_at as string | null) ?? null,
          confirm_token: String(raw.confirm_token ?? ''),
          // allow 档自动执行卡（C-3）帧内即带终态——重组不得丢失，否则 live 渲染成待确认
          status: raw.status as ConfirmMessageContent['status'],
          result: (raw.result as Record<string, unknown> | null) ?? null,
        } as ConfirmMessageContent)
  const messageId = typeof raw.message_id === 'number' ? raw.message_id : null
  localSeq += 1
  const msg: ChatUiMessage = {
    localId: localSeq,
    id: messageId,
    seq: store.messages.length > 0 ? store.messages[store.messages.length - 1].seq + 1 : 1,
    role: 'assistant',
    msgType: 'confirm',
    text: '',
    status: 'done',
    truncated: false,
    errorCode: null,
    model: null,
    tokensIn: null,
    tokensOut: null,
    latencyMs: null,
    toolCall: null,
    artifacts: [],
    confirm: content,
  }
  const anchorIdx = activeAssistant
    ? store.messages.findIndex((m) => m.localId === activeAssistant?.localId)
    : -1
  if (anchorIdx >= 0) {
    store.messages.splice(anchorIdx, 0, msg)
  } else {
    store.messages.push(msg)
  }
  // 卡片到达同样视为生成中（loading→streaming 态切换与 tool 事件同口径）
  if (store.phase === 'loading') {
    store.phase = 'streaming'
    if (activeAssistant) activeAssistant.status = 'streaming'
  }
}

/** SSE 驱动：建立 abort 通道，分发事件到三态状态机 + 工具状态机（mock/real 同管线） */
export async function driveStream(store: ChatStore, params: chatApi.ChatStreamParams): Promise<void> {
  // 生成进度条（2026-09-12）：轮流计时起点 + 工具计数/产出物阶段归零（终态见各 finish*/stop/discard）
  store.turnStartedAt = Date.now()
  store.turnToolRunning = 0
  store.turnToolCount = 0
  store.turnReportPhase = false
  const signal = (abortCtl = new AbortController()).signal
  const handlers: chatApi.ChatStreamHandlers = {
    onDelta(content: string): void {
      if (signal.aborted) return
      store.roundNo = 0
      if (store.phase === 'loading') {
        store.phase = 'streaming'
        if (activeAssistant) activeAssistant.status = 'streaming'
      }
      deltaBuffer += content
      scheduleFlush()
    },
    onDone(data: SseDoneData): void {
      if (signal.aborted) return
      finishDone(store, data)
    },
    onError(err: { code: number }): void {
      if (signal.aborted) return
      finishError(store, err.code)
    },
    onToolStart(data: SseToolStartData): void {
      if (signal.aborted) return
      pushToolMessage(store, data)
    },
    onToolEnd(data: SseToolEndData): void {
      if (signal.aborted) return
      finishToolCall(data)
      // 生成进度条（2026-09-12）：在途-1、已完成+1（进度宽度事件驱动依据）
      store.turnToolRunning = Math.max(0, store.turnToolRunning - 1)
      store.turnToolCount += 1
    },
    onArtifact(data: SseArtifactData): void {
      if (signal.aborted) return
      // 生成进度条（2026-09-12）：report 工件到达同样置产出物生成阶段（防 save_report 名分歧）
      if (data.kind === 'report') store.turnReportPhase = true
      attachArtifact(store, data)
    },
    onConfirm(data: SseConfirmData): void {
      if (signal.aborted) return
      pushConfirmCard(store, data)
    },
    onRound(data: SseRoundData): void {
      if (signal.aborted) return
      store.roundNo = data.round
    },
    onUsage(data: SseUsageData): void {
      if (signal.aborted) return
      // C-2：每轮真实用量挂到在途 assistant 行（admin dev 调试悬浮展示明细）
      if (activeAssistant) {
        ;(activeAssistant.roundUsage ??= []).push({
          round: data.round,
          tokensIn: data.tokens_in,
          tokensOut: data.tokens_out,
          estimated: data.estimated,
        })
      }
      // 批次 N+1：会话级上下文占用——每帧 tokens_in/out 即本轮 prompt+completion，
      // 多轮覆盖取最后帧=最终上下文（与压缩触发阈值可视化同源）
      store.contextTokens = data.tokens_in + data.tokens_out
      store.contextEstimated = data.estimated
    },
    onReset(): void {
      if (signal.aborted) return
      // 2026-09-12 空转批次：重试链 reset——清空本轮已流式文本（含未 flush 缓冲），
      // 后端紧随重放存量 parts 的单帧 delta，两端缓冲重新对齐
      deltaBuffer = ''
      if (activeAssistant) activeAssistant.text = ''
    },
  }
  try {
    const mock = resolveApiMode() === 'mock' ? chatMock() : null
    if (mock !== null) {
      await mock.mockStreamChat(params, handlers, signal)
    } else {
      await chatApi.streamChat(params, handlers, signal)
    }
  } catch (e) {
    if (signal.aborted) return
    // 迭代 3 P2-1（契约 7.4）：40903 为流前互斥拒绝（user 消息未落库），toast 提示不渲染错误卡片
    if (e instanceof ApiError && e.code === BIZ.CHAT_IN_FLIGHT) {
      finishInFlight(store)
      return
    }
    // 迭代 10（D10-22）：专家流前闸 40001（不存在/已停用，backend 3.55 先于 user 落库）——
    // 同 40903 口径移除本地占位 + toast，并清除失效的待生效选择（防重发再撞）
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST && params.expertId != null) {
      finishExpertInvalid(store)
      return
    }
    // P1-4：断线恢复优先——后端 partial 落库（truncated=1）可回捞时零丢失收尾
    const sid = store.sessionId
    if (sid != null && sid > 0 && (await recoverPartialFromServer(store, sid))) {
      if (abortCtl?.signal === signal) abortCtl = null
      return
    }
    finishError(store, e instanceof ApiError ? e.code : -1)
  } finally {
    if (abortCtl?.signal === signal) abortCtl = null
  }
}

/** done 终态：合入残缓冲、回填五要素、新会话回填 sessionId、context_truncated 一次性轻提示 */
export function finishDone(store: ChatStore, data: SseDoneData): void {
  cancelFlush()
  flushDelta()
  if (activeAssistant) {
    activeAssistant.status = 'done'
    activeAssistant.id = data.message_id
    activeAssistant.model = data.model
    activeAssistant.tokensIn = data.tokens_in
    activeAssistant.tokensOut = data.tokens_out
    activeAssistant.latencyMs = data.latency_ms
  }
  if (store.sessionId === null && data.session_id > 0) {
    store.sessionId = data.session_id
  }
  // 迭代 10（D10-22）：发送成功——待生效选择落为会话绑定（backend 4b 已持久化 chat_session.expert_id）
  if (store.pendingExpert !== null) {
    store.boundExpert = store.pendingExpert
    store.pendingExpert = null
  }
  // 迭代 10 mock：新会话回填后把本会话起草的确认卡与专家绑定归并到真实会话 id（回放可检索）
  const mock = resolveApiMode() === 'mock' ? chatMock() : null
  if (mock !== null && data.session_id > 0) {
    mock.mockBindConfirmCardsToSession(tokenStore.access, data.session_id)
    mock.mockBindExpertToSession(tokenStore.access, data.session_id)
  }
  if (data.context_truncated && !contextHinted.has(data.session_id)) {
    contextHinted.add(data.session_id)
    // R2-03 一次性轻提示（UI 框架层常量，A2 扫描白名单豁免项；规避扫描模式中的菜单名同形串）
    useToast().show('会话较长，建议开启新对话', 'info')
  }
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
  activeAssistant = null
  activeUserLocalId = null
  inflightTools.clear()
  lastToolLatencyMs = null
}

/**
 * 40903 在飞互斥终态（D3-7/契约 7.4）：服务端流前拒绝、user 消息未落库 ——
 * 移除本地占位气泡（避免回放时出现服务端不存在的孤儿消息）+ toast，不渲染错误卡片。
 */
export function finishInFlight(store: ChatStore): void {
  cancelFlush()
  deltaBuffer = ''
  store.messages = store.messages.filter(
    (m) => m.localId !== activeAssistant?.localId && m.localId !== activeUserLocalId,
  )
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
  activeAssistant = null
  activeUserLocalId = null
  // R3-13① 文案（PRD 5.4 枚举，UI 框架层常量，A2 扫描白名单豁免项）
  useToast().show('上一条回复生成中，请稍候', 'info')
}

/**
 * 迭代 10（D10-22，T22）：专家流前闸 40001 终态（backend 3.55 先于 user 落库拒绝）——
 * 与 40903 同口径：移除本地占位气泡（服务端零落库）+ toast，清除失效待生效选择。
 */
export function finishExpertInvalid(store: ChatStore): void {
  cancelFlush()
  deltaBuffer = ''
  store.messages = store.messages.filter(
    (m) => m.localId !== activeAssistant?.localId && m.localId !== activeUserLocalId,
  )
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
  activeAssistant = null
  activeUserLocalId = null
  store.pendingExpert = null
  useToast().show(expertTexts.errors.bind_invalid, 'info')
}

/** error 终态：错误卡片（已生成的部分文本保留展示）+「重发」入口；在途工具同样置灰 */
/** P1-4 断线恢复（DSH active-stream-reconnect 轻量对照，2026-10-03）：
 * 流中断（网络断/异常）时后端已把已生成部分落库（truncated=1）——拉会话消息
 * 用落库的 assistant 文本替换在途占位（零丢失），返回 true=恢复成功；
 * 拉取失败/无落库部分返回 false（调用方回落错误卡）。 */
async function recoverPartialFromServer(store: ChatStore, sessionId: number): Promise<boolean> {
  try {
    const page = await chatApi.getSessionMessages(sessionId)
    const last = [...page.items].reverse().find(
      m => m.role === 'assistant' && m.msg_type === 'text',
    )
    if (!last || last.truncated !== true) return false
    const content = last.content as { text?: string }
    const partial = (content?.text ?? '').trim()
    if (!partial) return false
    cancelFlush()
    flushDelta()
    if (activeAssistant) {
      activeAssistant.text = partial + '\n\n（连接中断，以上为已生成的部分内容）'
      activeAssistant.status = 'done'
    }
    store.phase = 'idle'
    store.roundNo = 0
    resetTurnProgress(store)
    activeAssistant = null
    activeUserLocalId = null
    return true
  } catch {
    return false
  }
}

export function finishError(store: ChatStore, code: number): void {
  cancelFlush()
  flushDelta()
  stopInflightTools()
  if (activeAssistant) {
    activeAssistant.status = 'error'
    activeAssistant.errorCode = code
  }
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
  activeAssistant = null
  activeUserLocalId = null
}

/** 停止（PRD 5.3）：loading=放弃本次无落库回空闲；streaming=abort，已生成部分保留+「已停止生成」；在途工具置灰（A1④） */
export function stopActive(store: ChatStore): void {
  if (store.phase === 'idle') return
  const ctl = abortCtl
  abortCtl = null
  ctl?.abort()
  cancelFlush()
  flushDelta()
  stopInflightTools()
  if (store.phase === 'loading') {
    store.messages = store.messages.filter(
      (m) => m.localId !== activeAssistant?.localId && m.localId !== activeUserLocalId,
    )
  } else if (activeAssistant) {
    // R5-14/D5-13①：streaming 相且零文本 delta 且无产物（工具事件先把相位推入 streaming 即被停止）——
    // 移除空助手占位，不留「已停止」空壳气泡；tool 行与 user 气泡保留（tool 行是独立消息项、
    // user 消息服务端已落库）；后端「parts or artifact_ids 守卫」零 delta 零产物不落库，前后端口径一致。
    if (activeAssistant.text.trim() === '' && activeAssistant.artifacts.length === 0) {
      store.messages = store.messages.filter((m) => m.localId !== activeAssistant?.localId)
    } else {
      activeAssistant.status = 'stopped'
      activeAssistant.truncated = true
    }
  }
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
  activeAssistant = null
  activeUserLocalId = null
  deltaBuffer = ''
}

/** 中止进行中的流并清理运行态（切换会话/新对话/登出前调用；不做保留语义，由调用方重置消息列表） */
export function discardActive(store: ChatStore): void {
  const ctl = abortCtl
  abortCtl = null
  ctl?.abort()
  cancelFlush()
  deltaBuffer = ''
  inflightTools.clear()
  lastToolLatencyMs = null
  activeAssistant = null
  activeUserLocalId = null
  store.phase = 'idle'
  store.roundNo = 0
  resetTurnProgress(store)
}
