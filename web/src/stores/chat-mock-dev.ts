/**
 * chat mock SSE 生成器（dev-only，经 chat-mock-bridge 加载；生产构建整棵依赖树不入包）。
 * 自 chat.ts 原位平移（T04 并行期产物；契约事件序列：delta 逐段 / done 五要素 / error 50301）。
 * 场景开关（localStorage）：m10_mock_chat_scenario = ok(默认) | error | error-pre | tool-slow；
 *   m10_mock_agent_offline = 1 发送返 40304；m10_mock_chat_inflight = 1 发送返 40903。
 */
import { ApiError, BIZ, tokenStore } from '../api/http'
import type * as chatApi from '../api/chat'
import { mockPlanToolScenario, mockRecordTurn, type MockToolCallSpec } from '../api/mock'
import { mockDraftConfirmCard } from '../api/mock/iter10_command'
import { mockResolveExpertBind } from '../api/mock/iter10_expert'
import mockReplies from '../api/mock/data/chat-replies.json'

// 回放/绑定 helper 仍住在 mock 注册表模块（iter10_command/iter10_expert）；经本模块转出口，
// chat.ts 生产静态图才无 mock 边（四者随本模块一起被摇树剔除）
export { mockBindConfirmCardsToSession, mockConfirmCardsForReplay } from '../api/mock/iter10_command'
export { mockBindExpertToSession, mockExpertForReplay } from '../api/mock/iter10_expert'

const MOCK_FIRST_TOKEN_MS = 520
const MOCK_DELTA_INTERVAL_MS = 34
const MOCK_MODEL = 'deepseek-v4-flash'
/** 迭代 4：单个工具执行演示耗时（tool_start→tool_end 间隔，进度条可见） */
const MOCK_TOOL_STEP_MS = 900

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, ms)
  })
}

/** 按输入哈希稳定选一条演示回复（覆盖标题/列表/表格/代码块渲染路径） */
function pickMockReply(input: string): string {
  const replies = mockReplies.replies
  let hash = 0
  for (let i = 0; i < input.length; i += 1) {
    hash = (hash * 31 + input.charCodeAt(i)) >>> 0
  }
  return replies[hash % replies.length]
}

/** 落库 mock 会话库（供历史列表/回放读取）；token 失效时返回兜底 id（不影响 UI 流程演示） */
function persistMockTurn(
  params: chatApi.ChatStreamParams,
  replyText: string,
  truncated: boolean,
  startedAt: number,
  toolCalls?: MockToolCallSpec[],
): { sessionId: number; messageId: number } {
  const saved = mockRecordTurn(tokenStore.access, {
    sessionId: params.sessionId,
    agentCode: params.agentCode,
    input: params.input,
    reply: replyText,
    truncated,
    model: MOCK_MODEL,
    tokensIn: Math.ceil(params.input.length / 2),
    tokensOut: Math.ceil(replyText.length / 2),
    latencyMs: Date.now() - startedAt,
    toolCalls,
  })
  return saved ?? { sessionId: params.sessionId ?? 0, messageId: 0 }
}

/** 逐段流出助手回复（2~4 字不规则分段，模拟上游 delta 原样透传，D1）；返回是否被中断 */
async function streamMockReply(
  reply: string,
  handlers: chatApi.ChatStreamHandlers,
  signal: AbortSignal,
  onChunk: (produced: string) => void,
): Promise<boolean> {
  let produced = ''
  let i = 0
  while (i < reply.length) {
    if (signal.aborted) {
      onChunk(produced)
      return true
    }
    const step = 2 + Math.floor(Math.random() * 3)
    const chunk = reply.slice(i, i + step)
    produced += chunk
    i += step
    handlers.onDelta(chunk)
    await delay(MOCK_DELTA_INTERVAL_MS)
  }
  onChunk(produced)
  return false
}

export async function mockStreamChat(
  params: chatApi.ChatStreamParams,
  handlers: chatApi.ChatStreamHandlers,
  signal: AbortSignal,
): Promise<void> {
  // R2-11 演示：智能体已下线 → 流前 40304（历史可回看）
  if (window.localStorage.getItem('m10_mock_agent_offline') === '1') {
    await delay(120)
    throw new ApiError(BIZ.AGENT_OFFLINE, 'agent offline', 403)
  }
  // 迭代 3 P2-1 演示：同会话在飞流互斥 → 流前 JSON 信封 40903（D3-7，HTTP 409）
  if (window.localStorage.getItem('m10_mock_chat_inflight') === '1') {
    await delay(120)
    throw new ApiError(BIZ.CHAT_IN_FLIGHT, 'chat in flight', 409)
  }
  await delay(MOCK_FIRST_TOKEN_MS) // 模拟首 token 延迟（loading 三点跳动可见）
  if (signal.aborted) return
  const scenario = window.localStorage.getItem('m10_mock_chat_scenario') ?? 'ok'
  if (scenario === 'error-pre') {
    handlers.onError({ code: BIZ.LLM_UNAVAILABLE, message: '' })
    return
  }
  // 迭代 10（D10-22，T22）：专家绑定流前闸（镜像 backend 3.55：闸 agent:chat；
  // 不存在/已停用 40001 先于 user 落库——mock 此处抛出即 driveStream catch → finishExpertInvalid）
  if (params.expertId != null) {
    const resolved = mockResolveExpertBind(tokenStore.access, params.sessionId ?? 0, params.expertId)
    if (resolved !== null && 'status' in resolved) {
      await delay(120)
      const body = resolved.body as { code: number; message: string }
      throw new ApiError(body.code, body.message, resolved.status)
    }
  }
  const startedAt = Date.now()
  // R5-14 回归场景：tool-slow 把单步工具执行拉长至 8s（用户有充足窗口在零 delta 状态下点击停止）
  const toolStepMs = scenario === 'tool-slow' ? 8000 : MOCK_TOOL_STEP_MS
  // 迭代 4：工具场景规划（关键词驱动；无 datasource:read 返回零步骤引导语，D6 零工具痕迹）
  const toolPlan = mockPlanToolScenario(params.input, tokenStore.access)
  const reply = toolPlan !== null ? toolPlan.reply : pickMockReply(params.input)
  const doneSpecs: MockToolCallSpec[] = []
  let produced = ''
  if (toolPlan !== null) {
    // spike 形态①：delta 前言先于 tool_start（真实模型要工具轮先发 content 前言再发 tool_calls）
    if (toolPlan.preface) {
      const prefaceAborted = await streamMockReply(toolPlan.preface, handlers, signal, (p) => {
        produced = p
      })
      if (prefaceAborted) {
        persistMockTurn(params, produced, true, startedAt, doneSpecs)
        return
      }
    }
    for (const spec of toolPlan.steps) {
      // §7.3 时序：tool_start → tool_end → [artifact]
      handlers.onToolStart?.({
        tool_call_id: spec.toolCallId,
        tool: spec.tool,
        display: spec.display,
        args: spec.args,
      })
      await delay(toolStepMs)
      if (signal.aborted) {
        // 工具在途停止（A1④）：已完成的工具行保留落库，在途工具行不落库（结果丢弃口径）
        persistMockTurn(params, produced, true, startedAt, doneSpecs)
        return
      }
      handlers.onToolEnd?.({
        tool_call_id: spec.toolCallId,
        tool: spec.tool,
        status: spec.status,
        row_count: spec.rowCount,
        latency_ms: spec.latencyMs,
        truncated: spec.truncated,
        error: spec.error,
      })
      doneSpecs.push(spec)
      if (spec.status === 'ok' && spec.artifactId !== null && spec.artifactTitle !== null) {
        handlers.onArtifact?.({
          artifact_id: spec.artifactId,
          kind: 'data_table',
          title: spec.artifactTitle,
          row_count: spec.rowCount,
          truncated: spec.truncated,
        })
      }
      await delay(120)
      if (signal.aborted) {
        persistMockTurn(params, produced, true, startedAt, doneSpecs)
        return
      }
    }
  }
  // 迭代 10（§7.12 R10-08）：报工关键词 → 起草确认卡片（tool_end 之后、正文 delta 之前，契约时序）
  if (/报工/.test(params.input)) {
    await delay(120)
    if (signal.aborted) {
      persistMockTurn(params, produced, true, startedAt, doneSpecs)
      return
    }
    const drafted = mockDraftConfirmCard(tokenStore.access, params.input)
    if (drafted !== null && !('status' in drafted)) {
      // 帧形态对齐后端实帧平铺（T26⑤ D10-33①：tool_call_id/message_id + ConfirmMessageContent 平铺展开）
      handlers.onConfirm?.({
        tool_call_id: `mock-confirm-${drafted.message_id}`,
        message_id: drafted.message_id,
        ...drafted.content,
      })
      await delay(120)
      if (signal.aborted) {
        persistMockTurn(params, produced, true, startedAt, doneSpecs)
        return
      }
    }
  }
  if (toolPlan?.forcedFinal === true) {
    // spike 形态②：第 4 轮（round>max_rounds）无 tool_start、无流式碎片——
    // 缓冲后一段单帧 delta 直接出现（DSML 已被后端清洗，前端永远见不到 DSML 字样）
    await delay(650)
    if (signal.aborted) {
      persistMockTurn(params, produced, true, startedAt, doneSpecs)
      return
    }
    handlers.onDelta(reply)
    produced += reply
  } else {
    const base = produced
    const aborted = await streamMockReply(reply, handlers, signal, (p) => {
      produced = base + p
    })
    if (aborted) {
      // 用户停止：已生成部分落库 truncated=1（D2-3；已产 artifact 保留，A1④）
      persistMockTurn(params, produced, true, startedAt, doneSpecs)
      return
    }
  }
  if (scenario === 'error') {
    // 流中途故障：已生成部分落库 truncated=1，error 事件 50301（重试回退耗尽口径）
    persistMockTurn(params, produced, true, startedAt, doneSpecs)
    handlers.onError({ code: BIZ.LLM_UNAVAILABLE, message: '' })
    return
  }
  const saved = persistMockTurn(params, produced, false, startedAt, doneSpecs)
  handlers.onDone({
    session_id: saved.sessionId,
    message_id: saved.messageId,
    tokens_in: Math.ceil(params.input.length / 2),
    tokens_out: Math.ceil(produced.length / 2),
    latency_ms: Date.now() - startedAt,
    model: MOCK_MODEL,
    context_truncated: false,
    estimated: true,
  })
}
