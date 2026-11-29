/**
 * 对话域类型与文案助手（chat.ts 拆分 P1-29：纯类型/纯函数，无 Pinia 依赖）。
 * 三态状态机与 50ms 合帧引擎见 ./chat-stream；store 编排见 ./chat。
 */
import { BIZ } from '../api/http'
import chatTexts from '../components/chat/texts.json'
import type {
  ArtifactOut,
  ChatSessionSummary,
  ConfirmMessageContent,
  ExpertOption,
  ModelChannelOption,
  ToolCallError,
} from '../types'

export type ChatPhase = 'idle' | 'loading' | 'streaming'
export type ChatMessageStatus = 'loading' | 'streaming' | 'done' | 'stopped' | 'error'

/** 工具调用 UI 态（迭代 4 PRD 5.1：running 进度条 → ok/error 折叠块；stopped 中断置灰） */
export interface ToolCallUi {
  toolCallId: string
  tool: string
  /** tool_start 事件 display（「正在查询 {名称}…」，服务端组串） */
  display: string
  args: Record<string, unknown>
  phase: 'running' | 'ok' | 'error' | 'stopped'
  rowCount: number | null
  latencyMs: number | null
  truncated: boolean
  error: ToolCallError | null
}

/** artifact 表格卡 UI 态（live=摘要+拉取；replay=内嵌全量直接渲染，D4-8 双路径） */
export interface ArtifactUi {
  id: number
  kind: string
  title: string
  rowCount: number
  truncated: boolean
  /** 查询耗时（live 路径取自其 tool_end；回放内嵌无此字段为 null，状态栏按缺省处理） */
  latencyMs: number | null
  state: 'loading' | 'ready' | 'error'
  errorCode: number | null
  data: ArtifactOut | null
}

/** 用户附件元数据（2026-09-07 附件功能；气泡附件行展示，回放取自 content_json.attachments） */
export interface ChatAttachmentMeta {
  filename: string
  chars: number
  /** 视觉轨图片（2026-10-17：kind=image 附件，正文经 image_url 进 LLM） */
  image?: boolean
  /** 文件引用条目（2026-10-17 全格式口径：仅登记名+大小，未上传内容） */
  refOnly?: boolean
}

/** 消息流 UI 模型（服务端消息行 + 本地渲染态） */
export interface ChatUiMessage {
  /** 本地自增 key（服务端 id 未回填前 v-for 使用） */
  localId: number
  /** 服务端消息 id（done 事件 / 回放回填；本地临时为 null） */
  id: number | null
  seq: number
  role: 'user' | 'assistant' | 'tool'
  /** 迭代 10（§7.12）：'text'（默认）/'tool_call'/'confirm'——卡片渲染分流依据 */
  msgType: string
  text: string
  status: ChatMessageStatus
  /** 中断标记（"已停止生成"，读消息行 truncated 字段，共享约定 11） */
  truncated: boolean
  /** 错误业务码（error 卡片按 code 分支文案；非错误为 null） */
  errorCode: number | null
  /** 以下四项仅 assistant 行有值（done 事件 / 回放；admin dev 调试悬浮的数据来源，R2-15） */
  model: string | null
  tokensIn: number | null
  tokensOut: number | null
  latencyMs: number | null
  /** C-2 SSE 帧 v2：assistant 行每轮真实 LLM 用量（usage 事件流内累积；回放无此数据为空） */
  roundUsage?: Array<{ round: number; tokensIn: number; tokensOut: number; estimated: boolean }>
  /** role='tool' 时的工具调用态（迭代 4 D4-7） */
  toolCall: ToolCallUi | null
  /** assistant 行回合内 artifacts（迭代 4 D4-8） */
  artifacts: ArtifactUi[]
  /** 迭代 10（R10-08）：msgType='confirm' 时的确认卡片正文（终态由 receipt 就地更新） */
  confirm: ConfirmMessageContent | null
  /** 2026-09-07（附件功能）：user 行附件元数据（发送即挂 / 回放取自 content_json；无附件缺省不设） */
  attachments?: ChatAttachmentMeta[]
}

export interface ChatState {
  phase: ChatPhase
  messages: ChatUiMessage[]
  /** 当前会话 id（null = 未落库的新对话） */
  sessionId: number | null
  /** 当前对话绑定的智能体（新建时取自目录，续聊时以会话为准） */
  activeAgentCode: string | null
  /** 会话绑定智能体的实时状态（非 published → "已下线仅供回看"，R2-11） */
  sessionAgentStatus: string | null
  /** 会话详情/消息回放加载中 */
  sessionLoading: boolean
  /** 消息分页：还有更早消息可上拉加载 */
  hasMoreMessages: boolean
  loadingOlder: boolean
  /** 历史会话列表（HistoryView） */
  sessions: ChatSessionSummary[]
  sessionsTotal: number
  sessionsPage: number
  sessionsLoading: boolean
  sessionsLoaded: boolean
  /** 迭代 6（PRD 5.5）：任务系统会话只读回放态（顶部横幅 + 输入区隐藏） */
  taskReplay: boolean
  /** 三栏新建对话页点历史会话的就地预览态：中/右栏刷新该会话内容，布局不切会话态（2026-09-06） */
  previewMode: boolean
  /** 第 4 期画布：右侧画布打开中的报告产物 id（null=未打开；开新会话/切会话清零） */
  canvasArtifactId: number | null
  /** 迭代 10（D10-22，T22）：待生效专家选择（选择器选中、尚未随消息落库；null=未选择） */
  pendingExpert: ExpertOption | null
  /** 迭代 10（D10-22，T22）：会话已绑定专家（服务端 chat_session.expert_id 持久值；null=未绑定） */
  boundExpert: ExpertOption | null
  /** 2026-09-12（027）：待生效通道选择（新建对话可选；随首条消息 payload channel_code 落库；null=未选择） */
  pendingChannel: ModelChannelOption | null
  /** 2026-09-12（027）：会话已绑定通道（服务端 chat_session.channel_code 持久值回显；null=未绑定） */
  boundChannel: { code: string; name: string } | null
  /** 2.1.48（三档权限）：待生效档位选择（新建对话可选；随首条消息 payload permission_mode 落库；null=auto） */
  pendingPermissionMode: string | null
  /** 2.1.48（三档权限）：会话已绑定档位（服务端 chat_session.permission_mode 持久值回显；null=auto） */
  boundPermissionMode: string | null
  /** 工具轮间隙提示（round 事件，2026-09-07）：≥2 表示模型静默轮进行中（delta 恢复/终态即清零） */
  roundNo: number
  /** ADK 对照 create_session(state)（024）：跨页跳转携带的初始状态种子（/chat?state=… 解析而来）——
   *  首轮发送随 session_state 持久化并立即清空（消费一次）；startNew 一并丢弃 */
  pendingSeed: Record<string, string | number | boolean | null> | null
  /** 批次 N+1：当前上下文占用 tokens（最后轮 LLM prompt+completion；null=未知/无记录回放），顶栏指示器数据源 */
  contextTokens: number | null
  /** 当前上下文值是否为估算（usage estimated → 指示器标 ≈） */
  contextEstimated: boolean
  /** 生成进度条（2026-09-12）：本轮流驱动起点 epoch ms（driveStream 入口置值，终态清理；null=未在流中） */
  turnStartedAt: number | null
  /** 生成进度条：本轮在途工具数（tool_start +1 / tool_end -1） */
  turnToolRunning: number
  /** 生成进度条：本轮已完成工具数（进度宽度事件驱动依据） */
  turnToolCount: number
  /** 生成进度条：产出物生成阶段（save_report 工具启动 / report 工件到达 → true） */
  turnReportPhase: boolean
}

/**
 * 流引擎函数的 store 参数最小结构面（chat-stream 用）：
 * 显式接口而非 ReturnType<useChatStore>——后者与引擎函数签名互相引用成真循环；
 * Pinia store 实例结构兼容本接口（多出的字段/方法不影响按结构赋值）。
 */
export interface ChatStreamStore {
  phase: ChatPhase
  messages: ChatUiMessage[]
  sessionId: number | null
  pendingExpert: ExpertOption | null
  boundExpert: ExpertOption | null
  roundNo: number
  contextTokens: number | null
  contextEstimated: boolean
  turnStartedAt: number | null
  turnToolRunning: number
  turnToolCount: number
  turnReportPhase: boolean
}

/** 错误文案（PRD 5.5 全量枚举，UI 框架层常量，按 code 分支禁按 message —— A2 扫描白名单豁免项） */
export function chatErrorText(code: number): string {
  switch (code) {
    case BIZ.LLM_UNAVAILABLE:
    case BIZ.INTERNAL:
      return '智能体暂时开小差了，请稍后重试'
    case BIZ.RATE_LIMITED:
      return '提问太频繁了，休息一下再试'
    case BIZ.FORBIDDEN:
      return '当前账号未开通对话权限，请联系管理员'
    case BIZ.AGENT_OFFLINE:
      return '该智能体已下线，本会话仅供回看'
    case BIZ.NOT_FOUND:
      return '会话不存在或已被删除'
    case BIZ.BAD_REQUEST:
      return '内容过长，请精简后再发'
    case -1:
      return '连接中断，请检查网络后重试'
    default:
      return '智能体暂时开小差了，请稍后重试'
  }
}

/** 工具失败类别文案（服务端未给出 message 时的按 code 兜底；无堆栈） */
export function toolErrorText(code: number): string {
  const map: Record<string, string> = {
    [String(BIZ.FORBIDDEN)]: chatTexts.tool.err_40301,
    [String(BIZ.NOT_FOUND)]: chatTexts.tool.err_40401,
    [String(BIZ.RATE_LIMITED)]: chatTexts.tool.err_42901,
    [String(BIZ.PREVIEW_TIMEOUT)]: chatTexts.tool.err_50401,
    [String(BIZ.DS_UNREACHABLE)]: chatTexts.tool.err_50402,
  }
  return map[String(code)] ?? chatTexts.tool.err_fallback
}

/**
 * 工具失败原因（服务端 message 优先——只有后端知道失败在哪张表/哪条语句、为什么失败；
 * 旧会话回放无 message 时才按 code 兜底）。
 */
export function toolFailureText(error: ToolCallError | null): string {
  const message = error?.message?.trim()
  return message || toolErrorText(error?.code ?? -1)
}

/** 折叠态标题行「一句话原因」：取完整失败原因的首个句子（全文与失败语句见展开详情） */
export function failureBriefOf(error: ToolCallError | null): string {
  const message = toolFailureText(error)
  return message.split(/[。；;]/)[0].trim() || message
}

/** artifact 拉取失败文案（40301/40401 按 code 分支，其余 fallback） */
export function artifactErrorText(code: number): string {
  return toolErrorText(code)
}

/**
 * 折叠块标题行文案（PRD 5.1「已查询 {名称}」）：对服务端 display（§7.3 契约格式
 * 「正在查询 X…/正在执行 X…/正在查看 X…」）做机械变换（去进行时前缀与省略号），非业务文案。
 */
export function doneDisplayOf(display: string): string {
  return display.replace(/^正在/, '已').replace(/…\s*$/, '')
}
