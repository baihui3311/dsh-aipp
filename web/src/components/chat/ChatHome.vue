<script setup lang="ts">
/**
 * 智能对话主页（PRD 5.1 主区结构 + 迭代 6 PRD 5.3/5.5 增量）。
 * - 空会话：迭代 1 欢迎态（标题/徽标/Tab/输入卡片/快捷操作/页脚，不变）
 *   迭代 6：应用条目选中时欢迎语按应用覆盖渲染 + 预置提示词 chips 横排（点击=直接发送
 *   非回填，生成中禁用；无预置提示词的存量条目维持引导词回填旧行为，零漂移）
 *   2026-09-07 拍板：无智能体上下文的默认态（登录落地/回主界面）仅品牌标语两行，
 *   不渲染标题/徽标/Tab/输入卡/快捷卡/免责声明；应用条目与开发新建对话维持原欢迎态
 *   2026-09-21 拍板：欢迎态去品牌 LOGO/标语/三 Tab/预置提示词 chips（默认态品牌页保留）
 * - 有消息：消息流布局不变；会话绑定智能体已下线时展示「仅供回看」横幅（R2-11）
 *   迭代 6：taskReplay（运行历史页「查看会话」进入）→ 顶部横幅（任务系统会话，仅供回放）
 *   + 输入区隐藏（只读回放）
 * - URL 契约（D6-12）：/chat?agent=…&entry=… → 由目录数据定位条目并选中（幂等去重，
 *   已有会话/消息时不抢占当前对话）
 * - 2026-10-14 第 6 期（设计稿 P07）：企业应用态展开侧栏分类 → 主区落 AppBrowse
 *   （应用详情横幅 + 卡片墙，无输入卡）；「发起对话」= 原侧栏条目点击动作
 * - 空会话三栏改版（2026-09-06，千问办公参考）：左=最近任务（会话历史迁入，选中联动右栏）
 *   中=欢迎区+输入卡（原布局不变） 右=执行面板（执行进程/产出物/调用的技能）；
 *   有消息分支不变
 * - 会话态顶栏改版（2026-09-10 拍板）：开发态移除徽标+三 Tab 两行，改一行状态栏式标题
 *   （首条提示词前 30 字）；输入卡与消息列同宽 860 左右对齐（InputCard 组件级改动）
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ChatHeader from './ChatHeader.vue'
import AgentBadge from './AgentBadge.vue'
import InputCard from './InputCard.vue'
import MessageList from './MessageList.vue'
import RecentTasksPanel from './RecentTasksPanel.vue'
import ExecutionPanel from './ExecutionPanel.vue'
import CanvasPanel from './CanvasPanel.vue'
import AppBrowse from '../app/AppBrowse.vue'
import ChatLanding from './ChatLanding.vue'
import { ApiError } from '../../api/http'
import { getLocalBridgeStatus } from '../../api/chat'
import { listAgentOptions } from '../../api/agent'
import { getWebapp } from '../../api/webapp'
import { chatErrorText, useChatStore, type ArtifactUi } from '../../stores/chat'
import { useCatalogStore } from '../../stores/catalog'
import { useSkin } from '../../composables/useSkin'
import { useToast } from '../../composables/useToast'
import chatTexts from './texts.json'
import type { CatalogEntry, ChatSessionSummary } from '../../types'

const chat = useChatStore()
const catalog = useCatalogStore()
const { skin } = useSkin()
const route = useRoute()
const router = useRouter()
const toast = useToast()
const hasMessages = computed(() => chat.messages.length > 0)

// ---------- 绑定网页小程序缩略图（迭代 11：应用入口直达看板） ----------
const webappThumb = ref<{ id: number; title: string; html: string } | null>(null)
/** 缩略图按容器实际宽度缩放（大屏设计稿 1920×1080） */
const thumbScale = ref(0.35)
const thumbEl = ref<HTMLDivElement | null>(null)
/** 加载失败可见化（静默置空会让真机上 401/403/429/断网全部表现为「缩略图区域空白」，无从排查） */
const thumbError = ref<string | null>(null)
let thumbResizeObserver: ResizeObserver | null = null

async function loadWebappThumb(wid: number): Promise<void> {
  thumbError.value = null
  try {
    const detail = await getWebapp(wid)
    // 异步返回前应用可能已被切走：仅当仍选中同一看板时采用
    if (catalog.currentAgent?.webapp?.id === wid) {
      webappThumb.value = { id: wid, title: detail.title, html: detail.html }
    }
  } catch (e) {
    webappThumb.value = null
    thumbError.value = e instanceof ApiError ? `看板加载失败（${e.code}）：${e.message}` : '看板加载失败：网络异常'
    console.error('[ChatHome] webapp thumb load failed:', e)
  }
}

watch(thumbEl, (el, _prev, onCleanup) => {
  thumbResizeObserver?.disconnect()
  if (!el) return
  const apply = (): void => {
    const w = el.clientWidth
    if (w > 0) thumbScale.value = w / 1920
  }
  apply()
  thumbResizeObserver = new ResizeObserver(apply)
  thumbResizeObserver.observe(el)
  onCleanup(() => {
    thumbResizeObserver?.disconnect()
    thumbResizeObserver = null
  })
})

watch(
  // 通用类-通用智能体条目独立（2026-09-21 拍板）：不渲染看板缩略图（与对话框恒显示同一拍板逻辑）
  () => [catalog.currentAgent?.webapp?.id ?? null, catalog.currentAgent?.agentCode ?? ''] as const,
  async ([wid, agentCode]) => {
    if (wid === null || agentCode === 'general-agent') {
      webappThumb.value = null
      thumbError.value = null
      return
    }
    await loadWebappThumb(wid)
  },
  { immediate: true },
)

/** 点击缩略图 → 全屏看板页（/webapp/:id） */
function openWebapp(): void {
  const wid = webappThumb.value?.id
  if (wid !== undefined) void router.push(`/webapp/${wid}`)
}

// ---------- 三栏：最近任务（点击直开会话） + 执行面板联动 ----------
const selectedTask = ref<ChatSessionSummary | null>(null)

/** 企业应用条目上下文（entry_id>0 的应用）：会话界面隐藏「最近任务」栏（用户拍板 2026-09-06）；
 *  2026-10-03 方案 A：通用类-通用智能体条目放开——业务用户在企业应用态与通用智能体
 *  的对话历史可见（数据层 chat_session 本就按 user_id 隔离，纯显示层放开） */
const isAppEntry = computed(() => (catalog.currentAgent?.entryId ?? 0) > 0)
const isGeneralEntry = computed(() => isAppEntry.value && catalog.currentAgent?.agentCode === 'general-agent')

/**
 * 对话框（输入卡）显示闸（2.1.65 拍板收口）：企业应用条目态下**仅通用智能体**保留对话框，
 * 其余条目一律隐藏（此前按条目闸 ∧ 用户闸双开关，实际各条目都开着导致全都有输入卡）。
 * 开发态新建对话/无上下文默认态（entryId<=0）不受影响。
 */
const inputHidden = computed(() => {
  const agent = catalog.currentAgent
  if (agent === null || agent.entryId <= 0) return false
  return agent.agentCode !== 'general-agent'
})

/** 会话列表就绪后默认选中最近一条（右栏即有内容；无会话保持空态）；
 *  当前会话在列时优先选中该行（与中栏消息流一致） */
watch(
  () => chat.sessionsLoaded,
  () => {
    if (selectedTask.value === null && chat.sessions.length > 0) {
      const restored =
        chat.sessionId !== null ? chat.sessions.find((s) => s.id === chat.sessionId) : undefined
      selectedTask.value = restored ?? chat.sessions[0] ?? null
    }
  },
  { immediate: true },
)

/**
 * 点击历史会话（三栏预览，2026-09-06 拍板）：不切会话态布局——previewMode 下中间列就地
 * 刷新为该会话消息流、右栏执行面板联动、底部输入卡原位保留可续聊；错误经 toast。
 */
async function onOpenTask(s: ChatSessionSummary): Promise<void> {
  selectedTask.value = s
  chat.previewMode = true
  try {
    await chat.openSession(s.id)
  } catch (e) {
    toast.show(e instanceof ApiError ? chatErrorText(e.code) : chatErrorText(-1), 'error')
  }
}

/** 三栏预览态标题：选中会话标题（列表摘要，与历史页同源） */
const previewTitle = computed(() => selectedTask.value?.title ?? '历史对话')

/** 三栏预览激活态（选中会话的消息流展示中） */
const previewActive = computed(() => chat.previewMode && hasMessages.value)

/** 会话态顶栏标题（2026-09-10 拍板）：首条用户提示词前 30 字（超长省略号；空白回落「新对话」） */
const conversationTitle = computed(() => {
  const firstUser = chat.messages.find((m) => m.role === 'user')
  const text = (firstUser?.text ?? '').replace(/\s+/g, ' ').trim()
  if (text === '') return '新对话'
  return text.length > 30 ? `${text.slice(0, 30)}…` : text
})

/** 第 3 期外壳：执行面板收缩态由本组件持有（栏头收起钮与会话头「详情」chip 同一开关）；
 *  默认展开——2026-09-07 拍板「对话态保留左右栏」不变，chip 只是给用户一条更快的收放路径 */
const panelCollapsed = ref(false)

/**
 * 第 4 期画布：本会话内全部报告产物按消息顺序构成版本序列（save_report 每产一件即一版，
 * 零后端改动）；画布开关存 chat store（入口卡在 MessageBubble 深层，避免逐层传 prop）。
 */
const canvasVersions = computed(() => {
  const out: Array<{ artifact: ArtifactUi; messageLocalId: number }> = []
  for (const m of chat.messages) {
    for (const a of m.artifacts) if (a.kind === 'report') out.push({ artifact: a, messageLocalId: m.localId })
  }
  return out
})
const canvasIndex = computed(() =>
  canvasVersions.value.findIndex((v) => v.artifact.id === chat.canvasArtifactId),
)
const canvasOpen = computed(() => canvasIndex.value >= 0)
/** 画布开着又产出新报告 → 自动跟到最新一版（「再改一下」的连续迭代体验） */
const lastReportId = computed(() =>
  canvasVersions.value.length > 0 ? canvasVersions.value[canvasVersions.value.length - 1].artifact.id : null,
)
watch(lastReportId, (id, prev) => {
  if (id !== null && id !== prev && canvasOpen.value) chat.openCanvas(id)
})
/** 画布让位：正文列 860（ChatGPT 版式 768）→ 560，消息流与输入卡共用同一变量 */
const chatColStyle = computed(() => (canvasOpen.value ? { '--chat-col-w': '560px' } : undefined))

function selectCanvasVersion(i: number): void {
  const v = canvasVersions.value[i]
  if (v) chat.openCanvas(v.artifact.id)
}

/** 批次 N+1：上下文占用指示（64K 窗口常量；30K=chat_compaction_trigger_tokens 压缩预警线） */
const CTX_WINDOW_TOKENS = 65536
const CTX_COMPACT_THRESHOLD = 30000
const contextHint = computed(() => {
  if (chat.contextTokens === null) return null
  const t = chat.contextTokens
  const size = t >= 10000 ? `${(t / 1000).toFixed(1)}K` : String(t)
  const pct = Math.round((t / CTX_WINDOW_TOKENS) * 100)
  return `${chat.contextEstimated ? '≈' : ''}上下文 ${size} · ${pct}%`
})
const contextWarn = computed(
  () => chat.contextTokens !== null && chat.contextTokens >= CTX_COMPACT_THRESHOLD,
)

/** 2.1.48（三档权限）：会话态顶栏档位角标（仅非 auto 档出标；label 与 texts-mode 同源）。
 *  用生效档位（待生效优先，否则会话绑定）——活会话首轮 bound 尚未回填也能出标 */
const modeBadge = computed(() => {
  const m = chat.effectivePermissionMode
  if (!m || m === 'auto') return null
  return m === 'readonly' ? '只读' : m === 'full' ? '完全控制' : null
})
const modeBadgeWarn = computed(() => chat.effectivePermissionMode === 'full')

/** 2.1.55（方案A阶段1）：桌面客户端文件代理连接状态徽标（30s 轮询；
 * BS 浏览器无客户端恒「未连接」，可读性不受影响——仅提示能力差异）
 * 2.1.65：轮询收紧到 15s，并在窗口重新聚焦/可见时立即刷新——桥重连后徽标不再滞后半分钟；
 * 点击徽标也可手动刷新。 */
const bridgeConnected = ref<boolean | null>(null)
let bridgeTimer: number | null = null
async function refreshBridgeStatus(): Promise<void> {
  try {
    bridgeConnected.value = !!(await getLocalBridgeStatus()).connected
  } catch {
    bridgeConnected.value = null
  }
}
function onBridgeFocus(): void {
  void refreshBridgeStatus()
}
function onBridgeVisibility(): void {
  if (document.visibilityState === 'visible') void refreshBridgeStatus()
}
onMounted(() => {
  void refreshBridgeStatus()
  bridgeTimer = window.setInterval(() => void refreshBridgeStatus(), 15_000)
  window.addEventListener('focus', onBridgeFocus)
  document.addEventListener('visibilitychange', onBridgeVisibility)
})
onBeforeUnmount(() => {
  if (bridgeTimer) {
    clearInterval(bridgeTimer)
    bridgeTimer = null
  }
  window.removeEventListener('focus', onBridgeFocus)
  document.removeEventListener('visibilitychange', onBridgeVisibility)
})
const bridgeBadge = computed(() =>
  bridgeConnected.value === null ? null : bridgeConnected.value ? '文件代理·已连接' : '文件代理·未连接',
)
const bridgeBadgeTitle = computed(() =>
  bridgeConnected.value
    ? '桌面客户端已连接：可直接读取您电脑上的文件（点击刷新状态）'
    : '桌面客户端未连接：仅可读取服务器本机文件；打开桌面客户端并登录后即可读取您电脑上的文件（点击刷新状态）',
)

/**
 * 对话态右栏摘要（2026-09-07 拍板：对话状态保留左右栏）：当前会话。
 * sessions 已含则取列表行（标题/计数真实）；新会话首轮未入列时就地构造摘要
 * （标题=首条用户消息，agent 名取目录徽标），done 后会话列表刷新即换成真实行。
 */
const currentSummary = computed<ChatSessionSummary | null>(() => {
  if (chat.sessionId === null) return null
  const found = chat.sessions.find((s) => s.id === chat.sessionId)
  if (found) return found
  const firstUser = chat.messages.find((m) => m.role === 'user')
  return {
    id: chat.sessionId,
    agent_code: chat.activeAgentCode ?? '',
    agent_name: catalog.currentAgent?.name ?? '',
    title: firstUser?.text ?? '新对话',
    is_pinned: false,
    last_message_preview: firstUser?.text ?? '',
    message_count: chat.messages.length,
    updated_at: new Date().toISOString(),
    created_at: new Date().toISOString(),
    source: 'user',
  }
})

/** 轮次完成刷新键（执行面板回放聚合重算） */
const panelRefresh = ref(0)

/** 轮次完成（busy 真→假）：执行面板刷新 + 会话列表刷新（新会话进最近任务，2026-09-07 拍板） */
watch(
  () => chat.busy,
  (busy, prev) => {
    if (prev && !busy && chat.sessionId !== null) {
      panelRefresh.value++
      void chat.fetchSessions().catch(() => {})
    }
  },
)

/** 应用欢迎态（仅当条目带预置提示词的应用上下文时启用；欢迎语空值已由服务端回落 agent 值） */
const appWelcome = computed(() => {
  const agent = catalog.currentAgent
  return agent !== null && agent.entryId > 0 && agent.presetPrompts.length > 0 ? agent.welcomePrompt : ''
})
/** 有智能体上下文（应用条目/开发新建对话绑定）：欢迎态渲染输入卡等对话家具；
 *  无上下文默认态（登录落地/回主界面，2026-09-07 拍板）仅品牌标语两行，不显示对话框 */
const hasAgentContext = computed(() => catalog.currentAgent !== null)
/** 通用类条目欢迎态只留对话框（20261016 拍板）：徽标与执行面板都不渲染，
 *  会话建立后（hasMessages）恢复执行面板 */
const generalWelcomeBare = computed(
  () => isGeneralEntry.value && hasAgentContext.value && !hasMessages.value && !previewActive.value,
)

/**
 * 企业应用浏览页（第 6 期 P07）：侧栏展开某个分类即落「横幅 + 卡片墙」。
 * 判据从「无智能体上下文」改成「非应用条目」——第 10 期落地页会自动补绑通用智能体，
 * 再看 currentAgent===null 会让浏览页永远出不来。
 */
const browseVisible = computed(
  () =>
    catalog.mode === 'app' &&
    !hasMessages.value &&
    (catalog.currentAgent?.entryId ?? 0) <= 0 &&
    catalog.browseCategory !== null,
)

/**
 * 对话空态落地页（第 10 期 P02）：大字问候 + 输入卡 + 建议 chips。
 * 只在 ChatGPT 版式启用——办公版式维持 2026-09-07 拍板（默认态仅品牌标语、无对话框）。
 * 覆盖两个入口：登录落地的无上下文态，与开发态「新建对话」（entryId=0 的通用智能体）。
 */
const landingVisible = computed(
  () =>
    skin.value === 'chatgpt' &&
    !hasMessages.value &&
    !previewActive.value &&
    !browseVisible.value &&
    (catalog.currentAgent?.entryId ?? 0) <= 0,
)

/** 落地页要能直接发问：无上下文时补绑平台通用智能体（与 /chat/new 同一动作，后端 agent_code 必填） */
watch(
  landingVisible,
  (v) => {
    if (v && catalog.currentAgent === null) {
      catalog.setCurrentAgentBrief({ agentCode: 'general-agent', name: '通用智能体' })
    }
  },
  { immediate: true },
)

/** chips 点击=回填输入框（不直接发送） */
function onPickChip(text: string): void {
  catalog.fillInput(text)
}

/** 浏览页「发起对话」/点卡片：与侧栏条目点击同一动作（切智能体=另起新会话） */
function launchEntry(entry: CatalogEntry): void {
  if (chat.sessionId !== null || chat.messages.length > 0) chat.startNew()
  catalog.selectAgent(entry)
  void router.push({ path: '/chat', query: { agent: entry.agent_code, entry: String(entry.entry_id) } })
}

/** 浏览页「打开看板」：进全屏看板页（与欢迎态缩略图同一入口） */
function openEntryWebapp(entry: CatalogEntry): void {
  const wid = entry.webapp?.id
  if (wid !== undefined) void router.push(`/webapp/${wid}`)
}

/**
 * /chat?agent=…&entry=… 应用入口（D6-12）：目录数据定位条目并选中。
 * 幂等守卫：已选同条目 / 已有会话或消息（含只读回放）时跳过，不抢占当前对话。
 */
async function applyEntryQuery(): Promise<void> {
  const agent = typeof route.query.agent === 'string' ? route.query.agent : ''
  const entryRaw = typeof route.query.entry === 'string' ? route.query.entry : ''
  if (agent === '' || entryRaw === '') return
  const entryId = Number(entryRaw)
  if (!Number.isInteger(entryId)) return
  if (chat.sessionId !== null || chat.messages.length > 0) return
  if (catalog.currentAgent?.entryId === entryId) return
  if (!catalog.catalog) {
    try {
      await catalog.fetchCatalog()
    } catch {
      return
    }
  }
  for (const cat of catalog.categories) {
    const found = cat.entries.find((e) => e.entry_id === entryId && e.agent_code === agent)
    if (found) {
      catalog.selectAgent(found)
      return
    }
  }
}

watch(
  () => [route.query.agent, route.query.entry],
  () => {
    void applyEntryQuery()
  },
  { immediate: true },
)

/**
 * /chat?agent=…&state=… 跨页种子（ADK 对照 create_session(state)，024）：
 * 大屏全屏页/知识条目「发给智能体分析」跳转——解析 URL-encoded JSON 种子暂存
 * chat.pendingSeed（首轮发送随 session_state 持久化，stores/chat 消费即清），
 * 目标智能体走 dev 独立对话态（setCurrentAgentBrief，entryId=0）。
 * 显式种子跳转=新分析意图：apply 即剥离 query 保一次性；已有会话/消息时 startNew
 * 不抢占旧会话（服务端仍可回看）；种子非法（非 JSON/非平面对象）静默忽略——服务端
 * prepare_chat 还有同口径校验兜底。
 */
async function applyAgentSeedQuery(): Promise<void> {
  const agent = typeof route.query.agent === 'string' ? route.query.agent : ''
  const stateRaw = typeof route.query.state === 'string' ? route.query.state : ''
  if (agent === '' || stateRaw === '') return
  const seed: Record<string, string | number | boolean | null> = {}
  try {
    const parsed: unknown = JSON.parse(stateRaw)
    if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) return
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>).slice(0, 20)) {
      if (typeof k !== 'string' || k.length === 0) continue
      if (v === null || typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean') {
        seed[k] = v
      }
    }
  } catch {
    return
  }
  // 显式种子跳转 = 新分析意图：剥离 query（一次性语义，watcher 重放不重复抢占）；
  // 已有会话/消息时 startNew 结束当前会话视图（旧会话仍在服务端可回看），种子必达
  void router.replace({ query: { ...route.query, agent: undefined, state: undefined } })
  if (chat.sessionId !== null || chat.messages.length > 0) chat.startNew()
  if (catalog.currentAgent?.agentCode === agent) {
    chat.pendingSeed = seed
    return
  }
  if (!catalog.catalog) {
    try {
      await catalog.fetchCatalog()
    } catch {
      return
    }
  }
  try {
    const options = await listAgentOptions()
    const found = options.find((o) => o.code === agent)
    catalog.setCurrentAgentBrief({ agentCode: agent, name: found?.name ?? agent })
  } catch {
    catalog.setCurrentAgentBrief({ agentCode: agent, name: agent })
  }
  chat.pendingSeed = seed
}

watch(
  () => [route.query.agent, route.query.entry, route.query.state],
  () => {
    void applyEntryQuery()
    void applyAgentSeedQuery()
  },
  { immediate: true },
)
</script>

<template>
  <!-- 三栏框架（2026-09-07 拍板：对话状态也保留左右栏）：左=最近任务（默认收缩竖条） /
       中=预览消息流 或 会话态消息流 或 品牌默认态 或 欢迎态 / 右=执行面板。
       previewMode（点左栏历史会话）不切会话态布局：中栏就地刷新消息流、输入卡原位可续聊 -->
  <div class="flex min-h-0 flex-1 overflow-hidden" :style="chatColStyle">
    <!-- 左栏：最近任务（会话历史迁入；点击=就地预览；企业应用条目下隐藏（通用智能体条目
         2026-10-03 放开且只列通用智能体会话）；品牌默认态不渲染） -->
    <RecentTasksPanel
      v-if="(!isAppEntry || isGeneralEntry) && (previewActive || hasAgentContext || hasMessages)"
      :selected-id="selectedTask?.id ?? null"
      :agent-filter="isGeneralEntry ? 'general-agent' : undefined"
      @open="onOpenTask"
    />

    <!-- 中栏 -->
    <div class="flex min-w-0 flex-1 flex-col overflow-hidden">
      <!-- 顶部标题行：预览态/应用欢迎态有；会话态无（2026-09-07 拍板：消息窗口上移加高）；
           落地页无（第 10 期 P02：问候语即标题） -->
      <div
        v-if="previewActive || (hasAgentContext && !hasMessages && !landingVisible)"
        class="flex h-12 shrink-0 items-center px-6"
      >
        <div class="text-title text-ink">{{ previewActive ? previewTitle : '新的任务' }}</div>
      </div>
      <!-- 预览态：选中会话的消息流（复用 MessageList，含上拉加载更早；直发即续聊）；pb 与输入卡留间隔 -->
      <div v-if="previewActive" class="flex min-h-0 flex-1 flex-col px-6 pb-4 pt-1">
        <MessageList />
      </div>
      <!-- 会话态（发送后进入；2026-09-07 拍板：左右栏保留，本分支承载消息流） -->
      <div v-else-if="hasMessages" class="flex min-h-0 flex-1 flex-col overflow-hidden">
        <!-- 会话态顶栏（2026-09-10 拍板）：开发态移除徽标+三 Tab 两行，改一行状态栏式标题
             （首条提示词前 30 字）；应用条目维持徽标行（纯净界面口径不变） -->
        <div v-if="!isAppEntry" class="flex h-10 shrink-0 items-center border-b border-line px-6">
          <span class="min-w-0 truncate text-[13px] text-ink-secondary" :title="conversationTitle">{{ conversationTitle }}</span>
          <!-- 批次 N+1：上下文占用指示（流中 usage 帧更新 / resume 从持久化 usage 恢复；超压缩阈值预警色） -->
          <span
            v-if="contextHint"
            class="ml-4 shrink-0 text-[11px]"
            :class="contextWarn ? 'text-[#c0342b]' : 'text-ink-faint'"
            :title="contextWarn ? '已接近压缩阈值，本轮回复后将自动压缩历史' : '当前会话上下文占用（64K 窗口）'"
          >{{ contextHint }}</span>
          <!-- 2.1.48（三档权限）：会话档位角标（readonly=中性 / full=警示色，auto 不出标零噪音） -->
          <span
            v-if="modeBadge"
            class="ml-2 shrink-0 rounded-full px-2 py-0.5 text-[11px]"
            :class="modeBadgeWarn ? 'bg-[#fef2f2] text-[#c0342b]' : 'bg-primary-light text-ink-secondary'"
            :title="modeBadgeWarn ? '本会话为完全控制档：写工具已放开、命令免确认自动执行' : '本会话为只读档：写操作与联网检索已关闭'"
          >{{ modeBadge }}</span>
          <!-- 2.1.55 方案A阶段1：桌面客户端文件代理连接状态徽标（绿=在线可读本机文件）
               2.1.65：点击立即刷新（15s 轮询 + 聚焦/可见即刷） -->
          <button
            v-if="bridgeBadge"
            type="button"
            class="ml-2 shrink-0 cursor-pointer rounded-full px-2 py-0.5 text-[11px]"
            :class="bridgeConnected ? 'bg-[#f0f9eb] text-[#4d7c0f]' : 'bg-primary-light text-ink-faint'"
            :title="bridgeBadgeTitle"
            @click="refreshBridgeStatus"
          >{{ bridgeBadge }}</button>
          <!-- 第 3 期外壳：「详情」chip 收放右栏执行面板（<1280px 面板本就隐藏，chip 同步隐藏） -->
          <button
            type="button"
            class="ml-auto hidden shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border border-line px-2.5 py-1 text-[12px] text-ink-secondary transition-colors hover:bg-primary-light hover:text-ink xl:flex"
            :aria-pressed="!panelCollapsed"
            :title="panelCollapsed ? '展开执行面板（执行进程 / 产出物 / 调用的技能）' : '收起执行面板'"
            @click="panelCollapsed = !panelCollapsed"
          >
            <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <path d="M4 5h16M4 12h10M4 19h16" />
            </svg>
            详情
          </button>
        </div>
        <div v-else class="px-6 pt-6">
          <AgentBadge />
        </div>
        <div class="flex min-h-0 flex-1 flex-col overflow-hidden px-6 pt-2">
          <!-- 任务系统会话只读回放横幅（PRD 5.5；文案见 chat/texts.json，UI 框架层常量） -->
          <div
            v-if="chat.taskReplay"
            class="mx-auto mb-3 w-full max-w-[680px] rounded-control border border-line bg-primary-light px-3 py-2 text-center text-[13px] text-ink-secondary"
          >
            {{ chatTexts.task.replay_banner }}
          </div>
          <!-- 智能体已下线横幅（R2-11；文案见 PRD 5.5，UI 框架层常量，A2 扫描白名单豁免项） -->
          <div
            v-else-if="chat.sessionOffline"
            class="mx-auto mb-3 w-full max-w-[680px] rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-center text-[13px] text-[#c0342b]"
          >
            该智能体已下线，本会话仅供回看
          </div>
          <MessageList />
          <!-- 只读回放隐藏输入区（PRD 5.5）；应用条目/用户对话框双闸关闭亦隐藏（037） -->
          <InputCard v-if="!chat.taskReplay && !inputHidden" />
          <div class="pb-3 text-center text-[11px] text-ghost">内容由 AI 生成，请注意甄别</div>
        </div>
      </div>
      <!-- 企业应用浏览态（第 6 期 P07）：展开分类=落该分类「应用详情横幅 + 卡片墙」，无输入卡 -->
      <div
        v-else-if="browseVisible"
        class="flex min-h-0 flex-1 flex-col overflow-y-auto px-6 py-5"
      >
        <AppBrowse @start="launchEntry" @open="openEntryWebapp" />
      </div>
      <!-- 对话空态落地页（第 10 期 P02，仅 ChatGPT 版式）：大字问候 + 输入卡 + 建议 chips -->
      <div
        v-else-if="landingVisible"
        class="flex min-h-0 flex-1 flex-col justify-center overflow-y-auto px-6 py-4"
      >
        <ChatLanding @pick="onPickChip">
          <InputCard v-if="!inputHidden" />
        </ChatLanding>
        <div class="pb-2 pt-1 text-center text-[11px] text-ghost">内容由 AI 生成，请注意甄别</div>
      </div>
      <!-- 默认态（无智能体上下文，2026-09-07 拍板）：仅品牌标语两行，无标题/徽标/Tab/对话框/快捷卡 -->
      <div
        v-else-if="!hasAgentContext"
        class="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-6 py-4"
      >
        <ChatHeader />
      </div>
      <!-- 欢迎态（有智能体上下文；2026-09-21 拍板：去品牌 LOGO/标语/三 Tab/预置提示词 chips，纯对话家具） -->
      <div v-else class="flex min-h-0 flex-1 flex-col items-center justify-center overflow-y-auto px-6 py-4">
        <!-- 通用类条目只留对话框（20261016 用户拍板）；其他应用条目维持徽标 -->
        <AgentBadge v-if="!isGeneralEntry" />
        <!-- 应用覆盖欢迎语（PRD 5.3）：19 期起收成看板卡上方一行小字（看板升主视觉） -->
        <div v-if="appWelcome" class="mx-auto mb-2 w-[92%] max-w-[1200px] truncate text-center text-[13px] text-ink-faint">
          {{ appWelcome }}
        </div>
        <!-- 绑定网页小程序缩略图（迭代 11 起为应用入口直达看板；19 期：宽度=主区 92%（上限 1200px）
             16:9 等比，scale 由 ResizeObserver 按容器宽实时算——看板按比例填满窗口，点击开全屏页） -->
        <div
          v-if="webappThumb"
          ref="thumbEl"
          class="group relative mx-auto mt-1 w-[92%] max-w-[1200px] cursor-pointer overflow-hidden rounded-xl border border-line bg-white shadow-sm transition-shadow hover:shadow-md"
          :title="webappThumb.title"
          @click="openWebapp"
        >
          <div class="aspect-video w-full overflow-hidden">
            <iframe
              :srcdoc="webappThumb.html"
              sandbox="allow-scripts"
              class="pointer-events-none select-none border-0"
              :style="{
                width: '1920px',
                height: '1080px',
                transform: `scale(${thumbScale})`,
                transformOrigin: '0 0',
              }"
            ></iframe>
          </div>
          <div
            class="absolute inset-0 flex items-center justify-center bg-black/0 transition-colors duration-200 group-hover:bg-black/25"
          >
            <span
              class="rounded-full bg-white px-4 py-1.5 text-[13px] text-ink opacity-0 shadow transition-opacity duration-200 group-hover:opacity-100"
            >
              {{ chatTexts.webapp.thumb_open }}
            </span>
          </div>
        </div>
        <!-- 加载失败可见化：错误原因 + 重试（替代静默空白） -->
        <div
          v-else-if="thumbError"
          class="mx-auto mt-2 flex w-[92%] max-w-[1200px] items-center justify-between rounded-xl border border-line bg-white px-4 py-3 shadow-sm"
        >
          <span class="text-[13px] text-ink-secondary">{{ thumbError }}</span>
          <button
            type="button"
            class="shrink-0 rounded-full border border-primary px-4 py-1 text-[13px] text-primary transition-colors hover:bg-primary-light"
            @click="loadWebappThumb(catalog.currentAgent?.webapp?.id ?? 0)"
          >
            重试
          </button>
        </div>
      </div>
      <!-- 底部停靠输入卡：预览/应用欢迎态（会话态输入卡在会话容器内，落地页在问候下方）；
           双闸关闭隐藏（037） -->
      <div
        v-if="(previewActive || (hasAgentContext && !hasMessages && !landingVisible)) && !inputHidden"
        class="shrink-0 px-6"
      >
        <InputCard />
        <!-- 页脚免责声明（原型 .footer-note，UI 框架文本） -->
        <div class="pb-2 text-center text-[11px] text-ghost">内容由 AI 生成，请注意甄别</div>
      </div>
    </div>

    <!-- 右侧画布（第 4 期）：报告/看板分屏直开，画布打开时执行面板让位（关画布即回） -->
    <CanvasPanel
      v-if="canvasOpen"
      :versions="canvasVersions"
      :index="canvasIndex"
      @update:index="selectCanvasVersion"
      @close="chat.closeCanvas()"
    />

    <!-- 右栏：执行面板（执行进程/产出物/调用的技能；预览态跟随选中会话，会话态跟随当前会话；
         轮次完成经 refresh-key 重放刷新） -->
    <ExecutionPanel
      v-if="!canvasOpen && !generalWelcomeBare && (previewActive || hasAgentContext || hasMessages)"
      v-model:collapsed="panelCollapsed"
      :session="previewActive ? selectedTask : currentSummary"
      :refresh-key="panelRefresh"
    />
  </div>
</template>
