/**
 * 对话 store（T04 核心，契约 7.2/7.3 + PRD 5.2/5.3/5.4）——编排层。
 *
 * 三态状态机（PRD 5.3，D1）：
 *   idle      空闲：发送钮可点（输入非空且已选智能体/在会话中）
 *   loading   加载中：发送后 ~ 首 delta 前；输入框锁定；助手气泡三点跳动；停止=放弃本次无落库
 *   streaming 生成中：首 delta 后；50ms 合帧渲染；输入框解锁可预输入禁发送；停止=abort 保留已生成
 *
 * P1-29 拆分（995 行 → 三件）：本文件仅保留 state/getters 与编排动作（薄委托）；
 * 流引擎（模块级运行态 + 50ms 合帧 + 工具/confirm 卡/artifact 状态机）在 ./chat-stream；
 * 纯类型与文案助手在 ./chat-types（本文件 re-export 保持消费方 import 路径不变）。
 *
 * mock SSE 生成器（dev-only，T04 并行期）：实现在 chat-mock-dev.ts（含回放/绑定 mock 合并），
 * 经 chat-mock-bridge 懒载——生产构建 DEV 静态替换后整棵 mock 依赖树摇树剔除不入包。
 * real 模式走 api/chat.ts 真流；mock 模式按契约事件序列模拟 delta 逐段 / done 五要素 /
 * error 50301，支持中断与错误重发场景。
 * 场景开关（localStorage）：m10_mock_chat_scenario = ok(默认) | error(流中途 50301) | error-pre(首 delta 前 50301)
 *                          | tool-slow（工具步骤拉长至 8s，供「tool_start 后零 delta 即停止」
 *                            R5-14 空气泡回归场景演示：输入工具关键词触发 tool_start → 相位进 streaming
 *                            → 点击停止 → 空助手占位被移除，仅 tool 行与 user 气泡保留）
 *                          m10_mock_agent_offline = 1 时发送返 40304（R2-11 演示）
 *                          m10_mock_chat_inflight = 1 时发送返 40903（迭代 3 P2-1 在飞互斥演示，D3-7）
 *
 * 迭代 4 增量（任务分解-迭代4.md §7.3/D4-6/D4-7/D4-8，PRD 5.1/5.2）：
 * - tool_start→tool_end→[artifact] 三事件驱动工具状态机：tool_start 按 tool_call_id 建
 *   role='tool' 进度消息（插入 assistant 占位气泡之前，布局 user→tool…→assistant，D4-7），
 *   tool_end 配对收口为折叠态；artifact 事件挂到 assistant 气泡（轻量摘要 + GET 全量拉取，D4-8）
 * - 中断适配（A1④）：abort 时在途工具进度置灰「已停止」，已完成折叠块与已产 artifact 保留
 * - 历史回放：tool 行→折叠块静态渲染、assistant 内嵌 artifacts 直接渲染（回放不重新拉取）
 * - mock 工具场景：mockPlanToolScenario 按输入关键词规划（蓝本待 T02 spike 实录校准）；
 *   无 datasource:read 用户零工具痕迹（D6 mock 镜像）
 */
import { defineStore } from 'pinia'
import { BIZ, resolveApiMode, tokenStore } from '../api/http'
import * as chatApi from '../api/chat'
import { chatMock } from './chat-mock-bridge'
import { useCatalogStore } from './catalog'
import type { ChatSessionDetail, ExpertOption, ModelChannelOption } from '../types'
import type { ArtifactUi, ChatAttachmentMeta, ChatState, ChatUiMessage } from './chat-types'
import type { ChatAttachmentPayload } from '../components/chat/chat-attachments'
import { isFileRefPayload, isImagePayload } from '../components/chat/chat-attachments'
import {
  clearActiveUserLocalId,
  discardActive as discardActiveStream,
  driveStream as driveStreamEngine,
  fetchArtifact as fetchArtifactEngine,
  finishDone as finishDoneEngine,
  finishError as finishErrorEngine,
  finishExpertInvalid as finishExpertInvalidEngine,
  finishInFlight as finishInFlightEngine,
  nextLocalSeq,
  pushAssistantPlaceholder as pushAssistantPlaceholderEngine,
  pushConfirmCard as pushConfirmCardEngine,
  pushToolMessage as pushToolMessageEngine,
  pushUserMessage as pushUserMessageEngine,
  stopActive,
  toUiMessage,
  attachArtifact as attachArtifactEngine,
  finishToolCall as finishToolCallEngine,
} from './chat-stream'

// 消费方 API 保持不变（类型与文案助手实现在 ./chat-types）
export type {
  ArtifactUi,
  ChatAttachmentMeta,
  ChatMessageStatus,
  ChatPhase,
  ChatUiMessage,
  ToolCallUi,
} from './chat-types'
export {
  artifactErrorText,
  chatErrorText,
  doneDisplayOf,
  failureBriefOf,
  toolErrorText,
  toolFailureText,
} from './chat-types'

export const useChatStore = defineStore('chat', {
  state: (): ChatState => ({
    phase: 'idle',
    messages: [],
    sessionId: null,
    activeAgentCode: null,
    sessionAgentStatus: null,
    sessionLoading: false,
    hasMoreMessages: false,
    loadingOlder: false,
    sessions: [],
    sessionsTotal: 0,
    sessionsPage: 1,
    sessionsLoading: false,
    sessionsLoaded: false,
    taskReplay: false,
    previewMode: false,
    /** 第 4 期画布：当前在右侧画布打开的报告产物 id（null=未打开；随会话切换清零） */
    canvasArtifactId: null,
    pendingExpert: null,
    boundExpert: null,
    pendingChannel: null,
    boundChannel: null,
    pendingPermissionMode: null,
    boundPermissionMode: null,
    roundNo: 0,
    pendingSeed: null,
    contextTokens: null,
    contextEstimated: false,
    turnStartedAt: null,
    turnToolRunning: 0,
    turnToolCount: 0,
    turnReportPhase: false,
  }),
  getters: {
    /** 生成中（loading/streaming）：快捷操作与引导词禁回填、发送禁用（PRD 5.3） */
    busy: (s): boolean => s.phase !== 'idle',
    /** 会话绑定智能体已下线：仅供回看，禁止发送（R2-11） */
    sessionOffline: (s): boolean =>
      s.sessionAgentStatus !== null && s.sessionAgentStatus !== 'published',
    /** 迭代 10（D10-22）：当前生效专家（chip/在场提示数据源）=待生效选择优先，否则已绑定值 */
    effectiveExpert: (s): ExpertOption | null => s.pendingExpert ?? s.boundExpert,
    /** 2026-09-12（027）：当前生效通道（chip 数据源）=待生效选择优先，否则会话绑定回显 */
    effectiveChannel: (s): { code: string; name: string } | null =>
      s.pendingChannel ?? s.boundChannel,
    /** 2.1.48（三档权限）：当前生效档位=待生效选择优先，否则会话绑定回显；null=auto */
    effectivePermissionMode: (s): string | null =>
      s.pendingPermissionMode ?? s.boundPermissionMode,
  },
  actions: {
    /** 发送一条消息（三态闸门：仅 idle 可发；输入 trim 后 1~4000 字；附件随本轮内联发送） */
    async send(input: string, attachments?: ChatAttachmentPayload[]): Promise<void> {
      const text = input.trim()
      if (this.phase !== 'idle' || text.length === 0 || this.sessionOffline) return
      const catalog = useCatalogStore()
      const agentCode =
        this.sessionId !== null ? null : (this.activeAgentCode ?? catalog.currentAgent?.agentCode ?? null)
      if (this.sessionId === null && agentCode === null) return
      if (this.sessionId === null) this.activeAgentCode = agentCode
      // 迭代 6（D6-12）：仅新建会话透传应用入口 id（entryId=0 表示非目录来源不透传）
      const entryId =
        this.sessionId === null && catalog.currentAgent && catalog.currentAgent.entryId > 0
          ? catalog.currentAgent.entryId
          : null

      // 2026-09-07（附件功能）：气泡元数据={filename, chars}；payload 仅非空时带 key（存量测试精确匹配零漂移）
      const items = attachments ?? []
      this.pushUserMessage(
        text,
        items.map((a) => ({
          filename: a.filename,
          chars: a.content.length,
          ...(isImagePayload(a) ? { image: true } : {}),
          ...(isFileRefPayload(a) ? { refOnly: true } : {}),
        })),
      )
      this.pushAssistantPlaceholder()
      this.phase = 'loading'
      if (text.length > 4000) {
        // 本地预检（契约 7.2：input ≤ 4000 字 → 40001），不出网络即得错误卡片
        this.finishError(BIZ.BAD_REQUEST)
        return
      }
      // ADK 对照 create_session(state)（024）：跨页种子仅首轮新建携带，发出即消费（防续聊/重发重复带上）
      const seed = this.sessionId === null ? this.pendingSeed : null
      this.pendingSeed = null
      await this.driveStream(
        // 迭代 10（D10-22）：expertId=待生效选择（显式传>持久值）；null=继承/不绑定
        // 2026-09-12（027）：channelCode=新建会话首条消息携带用户手选通道（续聊服务端忽略）
        {
          sessionId: this.sessionId,
          agentCode,
          entryId,
          input: text,
          expertId: this.pendingExpert?.id ?? null,
          channelCode: this.sessionId === null ? (this.pendingChannel?.code ?? null) : null,
          permissionMode: this.sessionId === null ? this.pendingPermissionMode : null,
          ...(items.length > 0
            ? {
                // 视觉轨字段映射：payload.dataUrl → 契约字段 data（后端 ChatAttachmentIn.data）
                attachments: items.map((a) => ({
                  filename: a.filename,
                  content: a.content,
                  ...(a.kind ? { kind: a.kind } : {}),
                  ...(a.kind === 'image' && a.dataUrl ? { data: a.dataUrl } : {}),
                })),
              }
            : {}),
          ...(seed !== null ? { sessionState: seed } : {}),
        },
      )
    },

    /** 错误卡片「重发」/ 回答操作条「重新生成」（第 10 期 P04）：原 input 重新走一遍
     *  （保留用户气泡，移除该回合的 tool 行/前言/错误卡或已完成的回答） */
    async resend(errorLocalId: number): Promise<void> {
      if (this.phase !== 'idle') return
      const idx = this.messages.findIndex((m) => m.localId === errorLocalId)
      if (idx < 0) return
      const errMsg = this.messages[idx]
      if (errMsg.status !== 'error' && errMsg.status !== 'done') return
      // 迭代 4：错误卡前可能隔着 tool 行/前言气泡（工具回合失败）——回退到最近一条 user 消息取原 input
      let userIdx = idx - 1
      while (userIdx >= 0 && this.messages[userIdx].role !== 'user') userIdx -= 1
      if (userIdx < 0) return
      const input = this.messages[userIdx].text
      this.messages.splice(userIdx + 1, idx - userIdx)
      this.pushAssistantPlaceholder()
      // resend 复用原 user 气泡（首轮已落库）：40903 终态仅移除助手占位，不得误删该气泡
      clearActiveUserLocalId()
      this.phase = 'loading'
      const agentCode = this.sessionId !== null ? null : this.activeAgentCode
      // 迭代 6（D6-12）：重发与首发同口径，新建会话透传应用入口 id
      const catalog = useCatalogStore()
      const entryId =
        this.sessionId === null && catalog.currentAgent && catalog.currentAgent.entryId > 0
          ? catalog.currentAgent.entryId
          : null
      await this.driveStream(
        {
          sessionId: this.sessionId,
          agentCode,
          entryId,
          input,
          expertId: this.pendingExpert?.id ?? null,
          channelCode: this.sessionId === null ? (this.pendingChannel?.code ?? null) : null,
          permissionMode: this.sessionId === null ? this.pendingPermissionMode : null,
        },
      )
    },

    /** 停止（PRD 5.3）：loading=放弃本次；streaming=abort 保留已生成+「已停止生成」；在途工具置灰（A1④） */
    stop(): void {
      stopActive(this)
    },

    /**
     * 轮级撤回（2026-09-11，ADK rewind 对照）：撤回该用户消息及其后全部消息（服务端
     * 标墓碑非破坏性），本地裁剪 seq < beforeSeq，原 input 经 catalog 回填通道回输入框
     * （「编辑重发」；回填由 InputCard 消费，生成中禁回填闸复用 PRD 5.3）。
     */
    async rewindTo(seq: number): Promise<void> {
      if (this.phase !== 'idle' || this.sessionId === null) return
      const idx = this.messages.findIndex((m) => m.seq === seq && m.role === 'user')
      if (idx < 0) return
      const input = this.messages[idx].text
      await chatApi.rewindSession(this.sessionId, seq)
      this.messages = this.messages.filter((m) => m.seq < seq)
      useCatalogStore().fillInput(input)
    },

    /**
     * 打开历史会话续聊：详情（agent 实时元数据）+ 最近 20 条消息回放（PRD 5.4）。
     *
     * preload（2026-10-16 流水页目录改版）：详情页 hero 已经取过一次 GET /sessions/{id}，
     * 回放再取一遍就是同一请求打两枪（限流桶白烧）。调用方把手上的详情传进来即可省一笔；
     * 不传时行为与原来完全一致。
     */
    async openSession(id: number, preload?: ChatSessionDetail): Promise<void> {
      this.discardActive()
      this.taskReplay = false
      this.canvasArtifactId = null
      // 迭代 10（D10-22）：切换会话先清零专家态，再按回放素材恢复（见下）
      this.pendingExpert = null
      this.boundExpert = null
      // 2026-09-12（027）：切换会话先清零通道态，再按详情回显恢复（见下）
      this.pendingChannel = null
      this.boundChannel = null
      // 2.1.48（三档权限）：切换会话先清零档位态，再按详情回显恢复（见下）
      this.pendingPermissionMode = null
      this.boundPermissionMode = null
      this.sessionLoading = true
      try {
        const detail = preload ?? await chatApi.getSession(id)
        this.sessionId = detail.id
        this.activeAgentCode = detail.agent_code
        this.sessionAgentStatus = detail.agent_status
        const page = await chatApi.getSessionMessages(id)
        this.messages = page.items.map(toUiMessage)
        // 批次 N+1：resume 回放 token 用量——上下文占用从持久化 usage 恢复（无记录 null，顶栏显示 --）
        this.contextTokens =
          page.usage && page.usage.last_tokens_in !== null
            ? page.usage.last_tokens_in + (page.usage.last_tokens_out ?? 0)
            : null
        this.contextEstimated = page.usage?.estimated ?? false
        // 迭代 10 mock 回放合并：mock 会话库（封盘件）不承载 msg_type='confirm' 行与专家绑定——
        // 确认卡由 iter10_command 注册表、专家绑定由 iter10_expert 注册表（均 localStorage 持久化）
        // 补充合并；卡追加于尾部（演示口径：不精确恢复 seq 位次；real 模式由服务端回放，本分支不触发）。
        const mock = resolveApiMode() === 'mock' ? chatMock() : null
        if (mock !== null) {
          this.boundExpert = mock.mockExpertForReplay(tokenStore.access, id)
          for (const card of mock.mockConfirmCardsForReplay(tokenStore.access, id)) {
            if (this.messages.some((m) => m.id === card.message_id)) continue
            this.messages.push({
              localId: nextLocalSeq(),
              id: card.message_id,
              seq: this.messages.length > 0 ? this.messages[this.messages.length - 1].seq + 1 : 1,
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
              confirm: card.content,
            })
          }
        } else {
          // 迭代 10（T26⑤ D10-33③）：real 模式经 SessionOut expert 三字段恢复绑定 chip（未绑定/专家已删除回显 null）
          this.boundExpert = detail.expert_id
            ? { id: detail.expert_id, code: detail.expert_code ?? '', name: detail.expert_name ?? '' }
            : null
          // 2026-09-12（027）：SessionOut channel 双字段恢复绑定 chip（未绑定=未选，走 agent/默认通道口径）
          this.boundChannel = detail.channel_code
            ? { code: detail.channel_code, name: detail.channel_name ?? detail.channel_code }
            : null
          // 2.1.48（三档权限）：SessionOut.permission_mode 恢复档位回显（null/缺省=auto）
          this.boundPermissionMode = detail.permission_mode ?? null
        }
        this.hasMoreMessages = page.has_more
        this.phase = 'idle'
        // 徽标同步：名称实时取元数据（禁快照），不回填引导词
        useCatalogStore().setCurrentAgentBrief({ agentCode: detail.agent_code, name: detail.agent_name })
      } finally {
        this.sessionLoading = false
      }
    },

    /** 上拉加载更早消息（before_seq=当前首条 seq，prepend，MessageList 负责保持滚动位置） */
    async loadOlderMessages(): Promise<void> {
      if (this.sessionId === null || !this.hasMoreMessages || this.loadingOlder) return
      const first = this.messages[0]
      if (!first) return
      this.loadingOlder = true
      try {
        const page = await chatApi.getSessionMessages(this.sessionId, first.seq)
        this.messages = [...page.items.map(toUiMessage), ...this.messages]
        this.hasMoreMessages = page.has_more
      } finally {
        this.loadingOlder = false
      }
    },

    /**
     * 打开任务系统会话只读回放（迭代 6 PRD 5.5：运行历史页「查看会话」入口）：
     * 与 openSession 同管线，回放态 taskReplay=true → 顶部横幅 + 输入区隐藏。
     */
    async openTaskSession(id: number, preload?: ChatSessionDetail): Promise<void> {
      this.previewMode = false
      await this.openSession(id, preload)
      this.taskReplay = true
    },

    /** 开启新对话（切换智能体 / 离开历史会话时调用） */
    startNew(): void {
      this.discardActive()
      this.sessionId = null
      this.activeAgentCode = null
      this.sessionAgentStatus = null
      this.messages = []
      this.hasMoreMessages = false
      this.taskReplay = false
      this.previewMode = false
      this.canvasArtifactId = null
      // 迭代 10（D10-22）：新对话不带既有绑定（新会话缺省=无专家；选择器可重新选）
      this.pendingExpert = null
      this.boundExpert = null
      // 2026-09-12（027）：新对话不带既有通道绑定（选择器可重新选）
      this.pendingChannel = null
      this.boundChannel = null
      // 2.1.48（三档权限）：新对话不带既有档位（选择器可重新选；缺省=auto）
      this.pendingPermissionMode = null
      this.boundPermissionMode = null
      // ADK 对照批次：显式另起新对话丢弃跨页种子（种子只属于触发跳转的那次意图）
      this.pendingSeed = null
      // 批次 N+1：新对话上下文占用归零（首轮 usage 帧重新填充）
      this.contextTokens = null
      this.contextEstimated = false
    },

    /**
     * 迭代 10（D10-22，T22）：选择器选中专家——置为待生效选择，随下一条消息 payload expert_id 落库
     * （backend 3.55 显式传>会话持久值；显式传异值=切换；首绑审计 expert.bind 为服务端语义）
     */
    selectExpert(expert: ExpertOption): void {
      this.pendingExpert = expert
    },

    /** 迭代 10（D10-22）：移除待生效选择（契约无解绑语义——已绑定 boundExpert 不可经此清除） */
    clearPendingExpert(): void {
      this.pendingExpert = null
    },

    /**
     * 2026-09-12（027）：选择器选中模型通道——置为待生效选择，随新建会话首条消息
     * payload channel_code 落库（backend 3.7 用户手选>agent 绑定/默认通道；仅新建会话
     * 消费，续聊继承 chat_session.channel_code 持久值）
     */
    selectChannel(option: ModelChannelOption): void {
      this.pendingChannel = option
    },

    /** 2026-09-12（027）：移除待生效通道选择（会话内绑定不可经此清除——仅新建会话可选） */
    clearPendingChannel(): void {
      this.pendingChannel = null
    },

    /**
     * 2.1.48（三档权限）：选择器选中档位——置为待生效选择，随新建会话首条消息 payload
     * permission_mode 落库（仅新建会话消费，续聊继承 chat_session.permission_mode 持久值）
     */
    selectPermissionMode(mode: string): void {
      this.pendingPermissionMode = mode
    },

    /** 2.1.48（三档权限）：移除待生效档位选择（回落 auto；会话内绑定不可经此清除） */
    clearPendingPermissionMode(): void {
      this.pendingPermissionMode = null
    },

    /** 历史会话列表：首页（置顶优先 + updated_at 倒序，每页 20） */
    async fetchSessions(): Promise<void> {
      this.sessionsLoading = true
      try {
        const data = await chatApi.listSessions(1, 20)
        this.sessions = data.items
        this.sessionsTotal = data.total
        this.sessionsPage = 1
        this.sessionsLoaded = true
      } finally {
        this.sessionsLoading = false
      }
    },

    /** 历史会话列表：滚动加载下一页 */
    async loadMoreSessions(): Promise<void> {
      if (this.sessionsLoading || this.sessions.length >= this.sessionsTotal) return
      this.sessionsLoading = true
      try {
        const nextPage = this.sessionsPage + 1
        const data = await chatApi.listSessions(nextPage, 20)
        this.sessions = [...this.sessions, ...data.items]
        this.sessionsTotal = data.total
        this.sessionsPage = nextPage
      } finally {
        this.sessionsLoading = false
      }
    },

    /** 重命名（inline 编辑确认；失败由调用方 toast） */
    async renameSession(id: number, title: string): Promise<void> {
      const detail = await chatApi.renameSession(id, title)
      const target = this.sessions.find((s) => s.id === id)
      if (target) target.title = detail.title
    },

    /** 删除（软删；若删的是当前会话则回新对话态） */
    async removeSession(id: number): Promise<void> {
      await chatApi.deleteSession(id)
      this.sessions = this.sessions.filter((s) => s.id !== id)
      this.sessionsTotal = Math.max(0, this.sessionsTotal - 1)
      if (this.sessionId === id) this.startNew()
    },

    /**
     * 置顶/取消（本地同步排序：置顶优先 + updated_at 倒序）。
     *
     * next 必传：原实现是 `find` 不到目标就 return——历史会话改版后本页自己持有服务端分页
     * 列表，第 2 页之后的会话根本不在 `chat.sessions` 里，点置顶会静默不发请求（看起来没反应）。
     * 现在一律按调用方给定的目标态发请求，本地只在侧栏持有该行时同步排序。
     */
    async togglePin(id: number, next: boolean): Promise<void> {
      await chatApi.pinSession(id, next)
      const target = this.sessions.find((s) => s.id === id)
      if (!target) return
      target.is_pinned = next
      this.sessions = [...this.sessions].sort(
        (a, b) => Number(b.is_pinned) - Number(a.is_pinned) || b.updated_at.localeCompare(a.updated_at),
      )
    },

    /** 登出/换号时清空全部对话态（防串号） */
    /** 第 4 期画布：入口卡点开在右侧画布打开该报告产物 / 画布头关闭 */
    openCanvas(artifactId: number): void {
      this.canvasArtifactId = artifactId
    },
    closeCanvas(): void {
      this.canvasArtifactId = null
    },

    reset(): void {
      this.discardActive()
      this.$reset()
    },

    // ---------- 内部编排（模板/组件不直接调用；薄委托到 ./chat-stream 引擎） ----------

    pushUserMessage(text: string, attachments?: ChatAttachmentMeta[]): ChatUiMessage {
      return pushUserMessageEngine(this, text, attachments)
    },

    pushAssistantPlaceholder(): ChatUiMessage {
      return pushAssistantPlaceholderEngine(this)
    },

    pushToolMessage(data: Parameters<typeof pushToolMessageEngine>[1]): void {
      pushToolMessageEngine(this, data)
    },

    finishToolCall(data: Parameters<typeof finishToolCallEngine>[0]): void {
      finishToolCallEngine(data)
    },

    attachArtifact(data: Parameters<typeof attachArtifactEngine>[1]): void {
      attachArtifactEngine(this, data)
    },

    /** live 路径全量拉取（GET /chat/artifacts/{id}；40301 无点 / 40401 归属，按 code 分支） */
    async fetchArtifact(entry: ArtifactUi): Promise<void> {
      await fetchArtifactEngine(this, entry)
    },

    /** 重试拉取 artifact（卡片错误态「重试」入口） */
    retryArtifact(messageLocalId: number, artifactId: number): void {
      const msg = this.messages.find((m) => m.localId === messageLocalId)
      const entry = msg?.artifacts.find((a) => a.id === artifactId)
      if (!entry || entry.state === 'loading') return
      entry.state = 'loading'
      entry.errorCode = null
      void this.fetchArtifact(entry)
    },

    pushConfirmCard(data: Parameters<typeof pushConfirmCardEngine>[1]): void {
      pushConfirmCardEngine(this, data)
    },

    /** SSE 驱动（引擎建立 abort 通道并分发事件，mock/real 同管线） */
    async driveStream(params: chatApi.ChatStreamParams): Promise<void> {
      await driveStreamEngine(this, params)
    },

    /** done 终态：合入残缓冲、回填五要素、新会话回填 sessionId、context_truncated 一次性轻提示 */
    finishDone(data: Parameters<typeof finishDoneEngine>[1]): void {
      finishDoneEngine(this, data)
    },

    /** 40903 在飞互斥终态（D3-7/契约 7.4）：移除本地占位气泡 + toast，不渲染错误卡片 */
    finishInFlight(): void {
      finishInFlightEngine(this)
    },

    /** 迭代 10（D10-22，T22）：专家流前闸 40001 终态（与 40903 同口径 + 清失效待生效选择） */
    finishExpertInvalid(): void {
      finishExpertInvalidEngine(this)
    },

    /** error 终态：错误卡片（已生成的部分文本保留展示）+「重发」入口；在途工具同样置灰 */
    finishError(code: number): void {
      finishErrorEngine(this, code)
    },

    /** 中止进行中的流并清理运行态（切换会话/新对话/登出前调用；不做保留语义，由调用方重置消息列表） */
    discardActive(): void {
      discardActiveStream(this)
    },
  },
})
