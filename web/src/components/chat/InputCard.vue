<script setup lang="ts">
/**
 * 输入卡片 + 工具栏（原型 .input-card；PRD 5.3 三态改造）。
 *
 * 三态（D1）：
 *   idle      发送钮可点（输入非空且已选智能体/在会话中且会话未下线）
 *   loading   输入框锁定只读；发送钮=停止钮（点击=放弃本次，无消息落库，回到空闲）
 *   streaming 发送钮=停止钮（点击=abort，已生成保留+「已停止生成」）；输入框解锁可预输入禁发送
 * 键位：Enter 发送 / Shift+Enter 换行（保留 Ctrl/Cmd+Enter 别名；IME 组词中 Enter 不触发）。
 *
 * 2026-10-16 方案 B（对话框能力选择器改版，设计稿 docs/设计稿-对话能力选择器-20261016）：
 * - 四个选择器统一为「+ 菜单回显当前值 → 二级浮层（两层行）」与「模型两层胶囊 → 浮层」两种入口；
 *   通道从 + 菜单独立出来（语义不同类：能力 vs 算力，且仅新建会话可选）
 * - 浮层结构收敛：搜索（候选 ≥8）+ 分组 + 两层行 + max-height 236 内滚 + ↑↓/Enter/Esc；
 *   修掉现网技能 43 条撑到 2822px、智能体/专家 11 条溢出 72px 顶出视口的缺陷
 * - 菜单不关、子层右侧 cascade 同底对齐；Esc 两段退出（先关子层回菜单，再关菜单）
 * - 后端契约零改动：技能仍是文本内 @code 词元（后端词边界首匹配）、智能体仍是切换对话目标、
 *   专家仍是会话级绑定（无解绑）、通道仍是新建会话首条消息落库
 *
 * 迭代 10 遗留口径（保留）：@唤起候选（闸=agent:chat，仅已授权 enabled+approved）、
 * 专家待生效选择 pendingExpert 随下一条消息落库、通道仅新建会话可选、附件内容内联随本轮发送。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { listSkillCandidates, uploadSkill } from '../../api/skill'
import { listExpertOptions } from '../../api/expert'
import { listAgentOptions } from '../../api/agent'
import { listModelChannelOptions } from '../../api/channel'
import { useCatalogStore } from '../../stores/catalog'
import { useChatStore } from '../../stores/chat'
import { useAuthStore } from '../../stores/auth'
import { useSkin } from '../../composables/useSkin'
import { ExpertChip, SkillChip } from './messageRenderers'
import SkillMentionPopup from './SkillMentionPopup.vue'
import ExpertPickerPopup from './ExpertPickerPopup.vue'
import AgentPickerPopup from './AgentPickerPopup.vue'
import ChannelPickerPopup from './ChannelPickerPopup.vue'
import ModePickerPopup from './ModePickerPopup.vue'
import textsExpert from './texts-expert.json'
import textsAgent from './texts-agent.json'
import textsSkill from './texts-skill.json'
import textsChannel from './texts-channel.json'
import textsMode from './texts-mode.json'
import { skillToastText } from '../skill/skillShared'
import {
  ATTACH_MAX_FILES,
  buildAttachmentPayload,
  buildFolderReference,
  buildSkippedManifest,
  isFileRefPayload,
  isImagePayload,
  isFolderRefName,
  localPathOf,
  pickFiles,
  type ChatAttachmentPayload,
} from './chat-attachments'
import { isRecorderSupported, recorderExt, startRecording, type RecorderHandle } from './chat-recorder'
import { transcribeAudio } from '../../api/chat'
import { useToast } from '../../composables/useToast'
import { useIsMobile } from '../../composables/useIsMobile'
import type { AgentOption, ExpertOption, ModelChannelOption, SkillCandidate } from '../../types'

const catalog = useCatalogStore()
const { skin } = useSkin()
const chat = useChatStore()
const toast = useToast()

const text = ref('')
const areaRef = ref<HTMLTextAreaElement | null>(null)

/** 已有对话目标（新对话需已选智能体；续聊以会话为准） */
const hasTarget = computed(() => chat.sessionId !== null || catalog.currentAgent !== null)
/** 占位文案只承诺已实现的能力（智能体入口在 + 菜单，无 / 触发） */
const composerPlaceholder = computed(() =>
  skin.value === 'chatgpt'
    ? '问我任何事 — 输入 @ 唤起技能，或从 + 菜单选智能体'
    : '请选择左侧智能体后开始对话，输入@唤起技能或选择智能体',
)
const canSend = computed(
  () => chat.phase === 'idle' && !chat.sessionOffline && hasTarget.value && text.value.trim().length > 0,
)
/** 输入框只读：仅 loading（首 delta 前）锁定；streaming 可预输入下一条 */
const inputReadonly = computed(() => chat.phase === 'loading')

// ---------- 候选集（四个选择器的数据源，各自首开拉取） ----------
const candidates = ref<SkillCandidate[]>([])
const candidatesLoading = ref(false)
const expertItems = ref<ExpertOption[]>([])
const expertLoading = ref(false)
const expertError = ref(false)
const agentItems = ref<AgentOption[]>([])
const agentLoading = ref(false)
const agentError = ref(false)
const channelItems = ref<ModelChannelOption[]>([])
const channelLoading = ref(false)
const channelError = ref(false)

// ---------- 浮层状态机（2026-10-16 方案 B） ----------
type LayerKind = '' | 'skill' | 'agent' | 'expert' | 'channel' | 'mode'
/** 当前展开的二级浮层；'' 表示无 */
const layerKind = ref<LayerKind>('')
/** + 菜单展开态（菜单与子层可同时展开，cascade 同底对齐） */
const plusMenuOpen = ref(false)
const plusAttachOpen = ref(false)
/** 技能浮层由菜单进入（多选、出搜索框）还是由文本 @ 进入（插入词元后关闭） */
const skillFromMenu = ref(false)
/** @ 词元浮层独立开关（保留迭代 10 语义：随词元自动开关） */
const mentionOpen = ref(false)
/** 键盘高亮索引（指向 layerList，切层即归零） */
const activeIdx = ref(0)

const skillKeyword = ref('')
const agentKeyword = ref('')
const expertKeyword = ref('')

const RECENT_KEY = 'm10.recentSkillCodes'
const recentSkillCodes = ref<string[]>(readRecent())

function readRecent(): string[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY)
    const arr = raw === null ? [] : (JSON.parse(raw) as unknown)
    return Array.isArray(arr) ? arr.filter((x): x is string => typeof x === 'string').slice(0, 5) : []
  } catch {
    return []
  }
}
function writeRecent(code: string): void {
  const next = [code, ...recentSkillCodes.value.filter((c) => c !== code)].slice(0, 5)
  recentSkillCodes.value = next
  try {
    localStorage.setItem(RECENT_KEY, JSON.stringify(next))
  } catch {
    /* 隐私模式写失败不影响功能，仅丢最近使用分组 */
  }
}

const layerOpen = computed(() => layerKind.value !== '')
/** 左层（菜单 cascade）与右层（模型胶囊）互斥，避免两个浮层同时压住输入卡 */
const leftLayerOpen = computed(() => plusMenuOpen.value || (layerOpen.value && layerKind.value !== 'channel'))
const channelLayerOpen = computed(() => layerKind.value === 'channel')

// ---------- 各层可见列表（搜索过滤 + 分组排序；键盘索引与渲染共用同一口径） ----------
function matchKw(kw: string, ...fields: (string | null)[]): boolean {
  const k = kw.trim().toLowerCase()
  if (k === '') return true
  return fields.some((f) => (f ?? '').toLowerCase().includes(k))
}

/** 技能：菜单模式按「最近使用 → 全部」重排（mention 模式保持接口顺序） */
const visibleCandidates = computed<SkillCandidate[]>(() => {
  if (!skillFromMenu.value || recentSkillCodes.value.length === 0) return candidates.value
  const byCode = new Map(candidates.value.map((c) => [c.code, c]))
  const head = recentSkillCodes.value.map((c) => byCode.get(c)).filter((c): c is SkillCandidate => c !== undefined)
  const headCodes = new Set(head.map((c) => c.code))
  return [...head, ...candidates.value.filter((c) => !headCodes.has(c.code))]
})
const skillRecentCount = computed(() =>
  skillFromMenu.value ? visibleCandidates.value.filter((c) => recentSkillCodes.value.includes(c.code)).length : 0,
)
/** 智能体：当前对话目标置顶（浮层按 splitIndex 切两组，顺序必须与此一致） */
const visibleAgents = computed<AgentOption[]>(() => {
  const hit = agentItems.value.filter((a) => matchKw(agentKeyword.value, a.name, a.code))
  const cur = catalog.currentAgent?.agentCode
  if (cur === undefined || cur === null) return hit
  return [...hit.filter((a) => a.code === cur), ...hit.filter((a) => a.code !== cur)]
})
const agentSplitIndex = computed(() => {
  const cur = catalog.currentAgent?.agentCode
  return cur !== undefined && cur !== null && visibleAgents.value[0]?.code === cur ? 1 : 0
})
/** 专家：生效选择（待生效优先）置顶 */
const visibleExperts = computed<ExpertOption[]>(() => {
  const hit = expertItems.value.filter((e) => matchKw(expertKeyword.value, e.name, e.code))
  const cur = effectiveExpert.value?.id ?? null
  if (cur === null) return hit
  return [...hit.filter((e) => e.id === cur), ...hit.filter((e) => e.id !== cur)]
})
const expertSplitIndex = computed(() => (effectiveExpert.value !== null && visibleExperts.value[0]?.id === effectiveExpert.value.id ? 1 : 0))
const visibleChannels = computed(() => channelItems.value)
const channelSplitIndex = computed(() => (visibleChannels.value.length > 0 && visibleChannels.value[0].is_default ? 1 : 0))

/** 当前层的可键盘导航列表 */
const layerList = computed<readonly { code?: string; id?: number; mode?: string }[]>(() => {
  switch (layerKind.value) {
    case 'skill':
      return visibleCandidates.value
    case 'agent':
      return visibleAgents.value
    case 'expert':
      return visibleExperts.value
    case 'channel':
      return visibleChannels.value
    case 'mode':
      return modeItems.value
    default:
      return []
  }
})

// ---------- 迭代 10：@唤起候选浮层 + 技能 chip（D10-21，保留） ----------
/** 光标前文本的活跃 @词元（词边界 @ + 至多 50 位 code 字符；与后端词边界口径同源） */
const MENTION_RE = /(^|[^\w-])@([a-z0-9-]{0,50})$/

/** 已知候选集（code→candidate）：chip 渲染的校验来源；每次候选响应并入（删 chip 只动文本） */
const knownCandidates = ref(new Map<string, SkillCandidate>())
let mentionTimer: number | undefined
/** 词元防抖基准（变化才重置高亮，方向键 keyup 不复位） */
let lastKeyword: string | null = null
/** Esc 抑制：关闭后同词元不再自动重开（输入/点击解除） */
let mentionSuppressed = false

/** 依光标位置探测活跃 @词元：命中开浮层并按词元取候选（防抖），失配即关 */
function detectMention(): void {
  if (mentionSuppressed) return
  const el = areaRef.value
  const pos = el ? el.selectionStart : text.value.length
  const before = text.value.slice(0, pos)
  const m = before.match(MENTION_RE)
  if (m === null) {
    closeMention()
    return
  }
  if (!mentionOpen.value) {
    mentionOpen.value = true
    skillFromMenu.value = false
    if (layerKind.value !== 'skill') {
      layerKind.value = 'skill'
      activeIdx.value = 0
    }
  }
  const keyword = m[2]
  if (keyword !== lastKeyword) {
    activeIdx.value = 0
    lastKeyword = keyword
  }
  window.clearTimeout(mentionTimer)
  mentionTimer = window.setTimeout(() => {
    void fetchCandidates(keyword)
  }, 200)
}

/** 输入事件：解除 Esc 抑制后探测（真实输入才重开同词元浮层） */
function onTextInput(): void {
  mentionSuppressed = false
  detectMention()
}

/** 点击输入卡：关掉所有浮层后按新光标位置重新探测 @ */
function onAreaClick(): void {
  mentionSuppressed = false
  closeLayer()
  closePlusMenu()
  detectMention()
}

async function fetchCandidates(keyword: string): Promise<void> {
  candidatesLoading.value = true
  try {
    const items = await listSkillCandidates(keyword === '' ? undefined : keyword)
    candidates.value = items
    const map = new Map(knownCandidates.value)
    for (const it of items) map.set(it.code, it)
    knownCandidates.value = map
    if (activeIdx.value >= items.length) activeIdx.value = 0
  } catch {
    // 候选失败静默（40301/网络异常不打断输入，按空候选渲染）
    candidates.value = []
  } finally {
    candidatesLoading.value = false
  }
}

/** 菜单模式的技能搜索：词元不参与，输入即防抖重取候选 */
watch(skillKeyword, () => {
  if (layerKind.value === 'skill' && skillFromMenu.value) {
    window.clearTimeout(mentionTimer)
    mentionTimer = window.setTimeout(() => {
      void fetchCandidates(skillKeyword.value)
    }, 200)
  }
})

function closeMention(): void {
  if (!mentionOpen.value) return
  mentionOpen.value = false
  window.clearTimeout(mentionTimer)
  if (!skillFromMenu.value && layerKind.value === 'skill') closeLayer()
}

/** 选中候选：替换活跃 @词元为 @code 词元（含尾随空格），候选并入已知集 */
function insertSkillToken(item: SkillCandidate): void {
  const el = areaRef.value
  const pos = el ? el.selectionStart : text.value.length
  const before = text.value.slice(0, pos)
  const m = before.match(MENTION_RE)
  let caret = pos + item.code.length + 1
  if (m !== null) {
    const at = pos - m[2].length - 1
    text.value = `${text.value.slice(0, at)}@${item.code} ${text.value.slice(pos)}`
    caret = at + item.code.length + 2
  } else {
    text.value = `${text.value}@${item.code} `
    caret = text.value.length
  }
  const map = new Map(knownCandidates.value)
  map.set(item.code, item)
  knownCandidates.value = map
  writeRecent(item.code)
  void nextTick(() => {
    const el2 = areaRef.value
    if (el2) {
      el2.focus()
      el2.setSelectionRange(caret, caret)
    }
  })
}

/** 浮层选中入口：mention 模式插词元并关；menu 模式勾选/取消勾选，浮层保持打开 */
function onSkillPick(item: SkillCandidate): void {
  if (skillFromMenu.value) {
    if (chips.value.some((c) => c.code === item.code)) {
      removeChip(item.code)
    } else {
      insertSkillToken(item)
    }
    return
  }
  insertSkillToken(item)
  closeMention()
  closeLayer()
}

function moveActive(delta: number): void {
  const n = layerList.value.length
  if (n === 0) return
  activeIdx.value = (activeIdx.value + delta + n) % n
}

/** chip 行：文本中已识别 @code 词元（词边界，与后端首匹配口径同源）对已知候选集校验派生 */
const chips = computed<SkillCandidate[]>(() => {
  const out: SkillCandidate[] = []
  const seen = new Set<string>()
  for (const m of text.value.matchAll(/@([a-z0-9][a-z0-9-]{0,49})(?![\w-])/g)) {
    const idx = m.index ?? 0
    if (idx > 0 && /[\w-]/.test(text.value[idx - 1])) continue
    const code = m[1]
    if (seen.has(code)) continue
    seen.add(code)
    const candidate = knownCandidates.value.get(code)
    if (candidate) out.push(candidate)
  }
  return out
})
const selectedSkillCodes = computed(() => chips.value.map((c) => c.code))

/** 移除 chip = 删文本中首个匹配 @code 词元（含一个尾随空格；chip-文本一致性口径） */
function removeChip(code: string): void {
  const re = new RegExp(`(^|[^\\w-])@${code}(?![\\w-]) ?`)
  text.value = text.value.replace(re, '$1')
}

/** 清空已选技能 = 删掉文本里全部已识别词元（菜单模式汇总条） */
function clearSkillChips(): void {
  for (const code of selectedSkillCodes.value) removeChip(code)
}

/** 工具栏「技能」入口（+ 菜单行）：多选模式浮层；再点一次收起子层保留菜单 */
async function openSkillLayer(fromMenu: boolean): Promise<void> {
  if (inputReadonly.value) return
  if (fromMenu && layerKind.value === 'skill') {
    closeLayer()
    return
  }
  closeMention()
  mentionSuppressed = true
  skillFromMenu.value = fromMenu
  plusMenuOpen.value = fromMenu
  layerKind.value = 'skill'
  activeIdx.value = 0
  if (candidates.value.length === 0) await fetchCandidates(skillKeyword.value)
}

// ---------- 浮层内「上传技能包安装」（2026-09-08 双入口；闸=skill:manage） ----------
const auth = useAuthStore()
const canUploadSkill = computed(() => auth.hasPerm('skill:manage'))
const skillZipInputRef = ref<HTMLInputElement | null>(null)
const skillUploading = ref(false)

function onSkillZipUpload(): void {
  if (skillUploading.value) return
  skillZipInputRef.value?.click()
}

/** 选中 zip → uploadSkill（解析→扫描→落库 pending+disabled 一步完成）；成功/失败 toast */
async function onSkillZipChange(e: Event): Promise<void> {
  const input = e.target as HTMLInputElement
  const file = input.files && input.files.length > 0 ? input.files[0] : null
  input.value = ''
  if (file === null || skillUploading.value) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    toast.show(textsSkill.mention.upload_not_zip, 'error')
    return
  }
  skillUploading.value = true
  try {
    await uploadSkill(file)
    toast.show(`${file.name} ${textsSkill.mention.upload_success}`, 'success')
  } catch (err) {
    toast.show(skillToastText(err), 'error')
  } finally {
    skillUploading.value = false
  }
}

// ---------- 专家（D10-22）/ 智能体 / 通道：菜单或胶囊进入同一层状态机 ----------
const effectiveExpert = computed(() => chat.effectiveExpert)
const expertRemovable = computed(() => chat.pendingExpert !== null)
const presenceText = computed(() =>
  effectiveExpert.value === null
    ? ''
    : textsExpert.presence.replace('{name}', effectiveExpert.value.name),
)

async function openExpertLayer(): Promise<void> {
  if (inputReadonly.value) return
  if (layerKind.value === 'expert') {
    closeLayer()
    return
  }
  closeMention()
  layerKind.value = 'expert'
  plusMenuOpen.value = true
  activeIdx.value = 0
  expertLoading.value = true
  expertError.value = false
  try {
    expertItems.value = await listExpertOptions()
  } catch {
    expertItems.value = []
    expertError.value = true
  } finally {
    expertLoading.value = false
  }
}

function onSelectExpert(item: ExpertOption): void {
  chat.selectExpert(item)
  closeLayer()
}

function onRemoveExpert(): void {
  chat.clearPendingExpert()
}

const effectiveChannel = computed(() => chat.effectiveChannel)
const channelRemovable = computed(() => chat.pendingChannel !== null && chat.sessionId === null)
/** 续聊锁定：服务端忽略 channel_code，胶囊置灰并说明原因 */
const channelLocked = computed(() => chat.sessionId !== null)
const channelBtnEnabled = computed(() => !inputReadonly.value && !channelLocked.value)

async function fetchChannels(): Promise<void> {
  channelLoading.value = true
  channelError.value = false
  try {
    channelItems.value = await listModelChannelOptions()
  } catch {
    channelItems.value = []
    channelError.value = true
  } finally {
    channelLoading.value = false
  }
}

async function onToggleChannel(): Promise<void> {
  if (channelLayerOpen.value) {
    closeLayer()
    return
  }
  if (!channelBtnEnabled.value) return
  closeMention()
  closePlusMenu()
  layerKind.value = 'channel'
  activeIdx.value = 0
  if (channelItems.value.length === 0) await fetchChannels()
}

function onSelectChannel(item: ModelChannelOption): void {
  chat.selectChannel(item)
  closeLayer()
}

function onRemoveChannel(): void {
  chat.clearPendingChannel()
}

// ---------- 权限档位（2.1.48 三档：readonly/auto/full；仅新建会话可选，续聊继承） ----------
const effectiveMode = computed(() => chat.effectivePermissionMode)
/** 续聊锁定：服务端忽略 permission_mode，浮层非选中行置灰并说明原因（通道同口径） */
const modeLocked = computed(() => chat.sessionId !== null)
const modeMenuLabel = computed(() => {
  const m = effectiveMode.value ?? 'auto'
  if (m === 'readonly') return textsMode.picker.readonly_label
  if (m === 'full') return textsMode.picker.full_label
  return textsMode.picker.auto_label
})
/** chip 数据源：仅非 auto 档出 chip（缺省档零噪音） */
const modeChipLabel = computed(() =>
  effectiveMode.value !== null && effectiveMode.value !== 'auto' ? modeMenuLabel.value : '',
)
const modeChipRemovable = computed(() => chat.sessionId === null)
const modeItems = computed(() => [{ mode: 'readonly' }, { mode: 'auto' }, { mode: 'full' }])

async function openModeLayer(): Promise<void> {
  if (inputReadonly.value) return
  if (layerKind.value === 'mode') {
    closeLayer()
    return
  }
  closeMention()
  layerKind.value = 'mode'
  plusMenuOpen.value = true
  activeIdx.value = 0
}

function onSelectMode(mode: string): void {
  chat.selectPermissionMode(mode)
  closeLayer()
}

/** 模型胶囊两层内容：显式选过 > 会话绑定 > 自动回落默认通道（boundChannel 无模型名，锁定态只说时机） */
const channelPill = computed<{ l1: string; l2: string }>(() => {
  const t = textsChannel.picker
  const picked = chat.pendingChannel
  if (picked !== null) {
    return { l1: picked.name, l2: channelLocked.value ? t.sub_locked : `${picked.model_name} · ${picked.provider}` }
  }
  const bound = chat.boundChannel
  if (bound !== null) {
    return { l1: bound.name, l2: t.sub_locked }
  }
  const def = channelItems.value.find((c) => c.is_default) ?? null
  if (def !== null) {
    return { l1: t.pill_auto_prefix + def.name, l2: `${def.model_name} · ${def.provider}` }
  }
  return { l1: t.button_label, l2: '' }
})

async function openAgentLayer(): Promise<void> {
  if (inputReadonly.value) return
  if (layerKind.value === 'agent') {
    closeLayer()
    return
  }
  closeMention()
  layerKind.value = 'agent'
  plusMenuOpen.value = true
  activeIdx.value = 0
  agentLoading.value = true
  agentError.value = false
  try {
    agentItems.value = await listAgentOptions()
  } catch {
    agentItems.value = []
    agentError.value = true
  } finally {
    agentLoading.value = false
  }
}

/** 选中智能体=切换对话目标（已有会话/消息时另起新对话）；currentAgent 置 brief 后 hasTarget 成立 */
function onSelectAgent(item: AgentOption): void {
  if (chat.sessionId !== null || chat.messages.length > 0) chat.startNew()
  catalog.setCurrentAgentBrief({ agentCode: item.code, name: item.name })
  closeLayer()
  void nextTick(() => {
    areaRef.value?.focus()
  })
}

function closeLayer(): void {
  layerKind.value = ''
  activeIdx.value = 0
  mentionOpen.value = false
  window.clearTimeout(mentionTimer)
}

function closePlusMenu(): void {
  plusMenuOpen.value = false
  plusAttachOpen.value = false
}

/** + 钮：展开/收起菜单。展开时收起任何子层与右层；收起时连带关子层 */
function onTogglePlus(): void {
  if (inputReadonly.value) return
  const next = !plusMenuOpen.value
  closeMention()
  mentionSuppressed = true
  if (layerKind.value === 'channel') layerKind.value = ''
  layerKind.value = ''
  activeIdx.value = 0
  if (next) {
    plusMenuOpen.value = true
    plusAttachOpen.value = false
  } else {
    closePlusMenu()
  }
}

function onPlusAttach(): void {
  plusAttachOpen.value = !plusAttachOpen.value
}

function onPlusPickFiles(): void {
  if (!attachEnabled.value) return
  closePlusMenu()
  fileInputRef.value?.click()
}

function onPlusPickFolder(): void {
  if (!attachEnabled.value) return
  closePlusMenu()
  dirInputRef.value?.click()
}

/** Esc 两段退出：子层 → 回菜单；仅菜单 → 关菜单；mention → 原抑制语义 */
function onEscape(): void {
  if (layerKind.value !== '') {
    const backToMenu = skillFromMenu.value || layerKind.value === 'agent' || layerKind.value === 'expert' || layerKind.value === 'mode'
    closeLayer()
    if (!backToMenu) closePlusMenu()
    return
  }
  if (plusMenuOpen.value) {
    closePlusMenu()
    return
  }
  mentionSuppressed = true
  closeMention()
}

/** 当前层回车：按 kind 分派到各自的选中口径 */
function onLayerEnter(): void {
  const item = layerList.value[activeIdx.value]
  if (item === undefined) return
  switch (layerKind.value) {
    case 'skill':
      onSkillPick(item as SkillCandidate)
      break
    case 'agent':
      onSelectAgent(item as AgentOption)
      break
    case 'expert':
      onSelectExpert(item as ExpertOption)
      break
    case 'channel':
      if (channelBtnEnabled.value) onSelectChannel(item as ModelChannelOption)
      break
    case 'mode':
      onSelectMode((item as { mode: string }).mode)
      break
  }
}

// ---------- 附件（2026-09-07；2026-09-21 起入口归 + 菜单附件行） ----------
const { isMobile } = useIsMobile()
const fileInputRef = ref<HTMLInputElement | null>(null)
const dirInputRef = ref<HTMLInputElement | null>(null)
const attachments = ref<ChatAttachmentPayload[]>([])
const attachEnabled = computed(() => !inputReadonly.value && !chat.sessionOffline)

/** FileList 统一入口：筛选 → 组装（全格式：文本读内容/其余文件引用）→ 并入 chips + 汇总 toast */
async function handlePicked(fileList: FileList | null): Promise<void> {
  if (fileList === null || fileList.length === 0) return
  const sources = Array.from(fileList)
  const relativePaths = sources.map((f) => {
    const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath
    return rel !== undefined && rel.length > 0 ? rel : f.name
  })
  const outcome = pickFiles(sources, relativePaths)
  // 2.1.54 本地应用口径：附件不实体上传（2026-10-19 上传轨停用），非文本文件
  // 一律登记名称+大小；2.1.57 起 Electron File.path 带入登记条目，模型拿
  // 到【本机绝对路径】后直接 read_local_file，浏览器环境回落询问路径口径
  const { items, dropped } = await buildAttachmentPayload(outcome.accepted)
  const manifest = buildSkippedManifest([...outcome.skippedOversize, ...outcome.skippedCap, ...dropped])
  const room = ATTACH_MAX_FILES - attachments.value.length
  const all = manifest !== null ? [...items, manifest] : items
  const adding = all.slice(0, Math.max(0, room))
  if (adding.length > 0) attachments.value = [...attachments.value, ...adding]
  const notAdded = all.length - adding.length
  const refCount = adding.filter(isFileRefPayload).length
  const imgCount = adding.filter(isImagePayload).length
  if (adding.length > 0 && notAdded === 0) {
    const marks = [
      ...(refCount > 0 ? [`${refCount} 个文件引用`] : []),
      ...(imgCount > 0 ? [`${imgCount} 张图片`] : []),
    ]
    toast.show(
      marks.length > 0
        ? `已添加 ${adding.length} 个附件（含 ${marks.join('、')}）`
        : `已添加 ${adding.length} 个附件`,
      'success',
    )
  } else if (adding.length > 0) {
    toast.show(`已添加 ${adding.length} 个附件，${notAdded} 个未加入（超出限制）`, 'info')
  } else {
    toast.show(`未添加附件：超出限制（跳过 ${notAdded} 个）`, 'error')
  }
}

function onFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  void handlePicked(input.files)
  input.value = ''
}

/** 文件夹入口：只挂目录引用（路径+清单，不读内容）；无相对路径时回落逐文件口径 */
function onDirChange(e: Event): void {
  const input = e.target as HTMLInputElement
  void handleFolderPicked(input.files)
  input.value = ''
}

async function handleFolderPicked(fileList: FileList | null): Promise<void> {
  if (fileList === null || fileList.length === 0) return
  const sources = Array.from(fileList)
  const relativePaths = sources.map((f) => {
    const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath
    return rel !== undefined && rel.length > 0 ? rel : f.name
  })
  const entries = sources.map((f, i) => ({
    path: relativePaths[i],
    size: f.size,
    absPath: localPathOf(f),
  }))
  const ref = buildFolderReference(entries)
  if (ref === null) {
    // 浏览器未给出相对路径（个别环境不支持 webkitdirectory）→ 回落文件读取口径
    void handlePicked(fileList)
    return
  }
  if (attachments.value.length >= ATTACH_MAX_FILES) {
    toast.show(`附件数已达上限（${ATTACH_MAX_FILES}）`, 'error')
    return
  }
  attachments.value = [...attachments.value, ref.item]
  toast.show(`已挂目录引用 ${ref.item.filename}（${ref.fileCount} 个文件，未上传内容）`, 'success')
}

function removeAttachment(idx: number): void {
  attachments.value = attachments.value.filter((_, i) => i !== idx)
}

// ---------- 语音转写（2026-10-17 录音入口：本地 faster-whisper ASR） ----------
const recording = ref(false)
const recorderRef: { handle: RecorderHandle | null } = { handle: null }

/** 麦克风钮：点击开始，再点停止 → 转写文本追加进输入框（可编辑后发送） */
async function onMicClick(): Promise<void> {
  if (recording.value) {
    const handle = recorderRef.handle
    recorderRef.handle = null
    recording.value = false
    if (handle === null) return
    try {
      const blob = await handle.stop()
      if (blob.size === 0) {
        toast.show('未录到音频', 'error')
        return
      }
      const transcribed = await transcribeAudio(blob, recorderExt(blob.type))
      if (!transcribed.trim()) {
        toast.show('未识别到语音内容', 'info')
        return
      }
      text.value = text.value ? `${text.value} ${transcribed.trim()}` : transcribed.trim()
      toast.show('语音已转写', 'success')
    } catch (err) {
      toast.show(err instanceof Error && err.message ? `转写失败：${err.message}` : '转写失败，请重试', 'error')
    }
    return
  }
  if (!isRecorderSupported()) {
    toast.show('当前浏览器不支持录音', 'error')
    return
  }
  try {
    recorderRef.handle = await startRecording()
    recording.value = true
    toast.show('录音中，再次点击结束', 'info')
  } catch {
    toast.show('麦克风授权失败', 'error')
  }
}

// 切换会话/新对话：未发送的附件不跨会话携带
watch(
  () => chat.sessionId,
  () => {
    attachments.value = []
  },
)

// 回填监听：智能体引导词 / 快捷操作文案（生成中禁回填，PRD 5.3 状态闸门）
watch(
  () => catalog.fillSeq,
  async (seq) => {
    if (seq === 0 || chat.busy) return
    catalog.fillConsumed = seq
    closeMention()
    text.value = catalog.fillText
    await nextTick()
    const el = areaRef.value
    if (el) {
      el.focus()
      const end = el.value.length
      el.setSelectionRange(end, end)
    }
  },
)

// 品牌默认态首点条目时本卡尚未挂载，回填序号已自增但无人消费：挂载时补发一次未消费的回填
onMounted(() => {
  if (catalog.fillSeq > 0 && catalog.fillSeq !== catalog.fillConsumed && !chat.busy) {
    text.value = catalog.fillText
    catalog.fillConsumed = catalog.fillSeq
  }
  // 胶囊未选态要显示「自动 · 默认通道名」，故新建对话时预取一次通道（失败静默，点开浮层会再取）
  if (chat.sessionId === null && channelItems.value.length === 0) void fetchChannels()
})

function onSend(): void {
  if (!canSend.value) return
  const input = text.value
  const items = attachments.value
  closeMention()
  closeLayer()
  closePlusMenu()
  text.value = ''
  attachments.value = []
  chat.send(input, items.length > 0 ? items : undefined)
}

function onStop(): void {
  chat.stop()
}

/** 键位挂在输入卡根节点：浮层搜索框（INPUT）与文本域共用一套 ↑↓/Enter/Esc */
function onKeydown(e: KeyboardEvent): void {
  const inSearch = (e.target as HTMLElement | null)?.tagName === 'INPUT'
  if (layerOpen.value) {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      moveActive(1)
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      moveActive(-1)
      return
    }
    if ((e.key === 'Enter' && !e.isComposing) || e.key === 'Tab') {
      e.preventDefault()
      onLayerEnter()
      return
    }
  }
  if (e.key === 'Escape') {
    e.preventDefault()
    onEscape()
    return
  }
  if (inSearch) return // 搜索框里的 Enter 只做筛选，不发送消息
  if (e.key !== 'Enter') return
  if (e.shiftKey) return
  if (e.isComposing) return // 中文输入法组词期间的 Enter 是选词，不发送
  e.preventDefault()
  onSend()
}
</script>

<template>
  <div
    class="chat-col relative mx-auto mb-5 w-full rounded-[20px] border border-line bg-white p-4 shadow-[0_4px_24px_rgba(0,0,0,0.06)]"
    @keydown="onKeydown"
  >
    <!-- 左层：+ 菜单与二级浮层同底对齐（cascade），锚整张输入卡上沿外侧，不遮输入文本 -->
    <div v-if="leftLayerOpen" class="composer-layer">
      <div v-if="plusMenuOpen" class="plus-menu" role="menu">
        <button
          type="button"
          class="plus-menu-item"
          :class="!attachEnabled ? 'plus-menu-item-disabled' : ''"
          role="menuitem"
          @click="onPlusAttach"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" /></svg>
          <span class="flex-1 text-left">附件</span>
          <span v-if="attachments.length > 0" class="plus-menu-cur">{{ attachments.length }} 个 ›</span>
          <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform duration-150" :class="plusAttachOpen ? 'rotate-180' : ''" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6" /></svg>
        </button>
        <div v-if="plusAttachOpen" class="plus-menu-sub">
          <button type="button" class="plus-menu-item plus-menu-item-sub" :disabled="!attachEnabled" @click="onPlusPickFiles">
            <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z" /><path d="M13 2v7h7" /></svg>
            <span>选择文件</span>
          </button>
          <button type="button" class="plus-menu-item plus-menu-item-sub" :disabled="!attachEnabled" @click="onPlusPickFolder">
            <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" /></svg>
            <span>选择文件夹</span>
          </button>
        </div>
        <div class="plus-menu-sep" />
        <!-- 四行归一：右侧回显当前值，不点开也能看清「这轮配了什么」 -->
        <button
          type="button"
          class="plus-menu-item"
          :class="layerKind === 'skill' ? 'plus-menu-item-on' : ''"
          role="menuitem"
          @click="openSkillLayer(true)"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-[#6b3fd4]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z" /></svg>
          <span class="flex-1 text-left">{{ textsSkill.mention.title }}</span>
          <span class="plus-menu-cur" :class="chips.length > 0 ? 'plus-menu-cur-set' : ''">{{ chips.length > 0 ? textsSkill.mention.selected_count.replace('{n}', String(chips.length)) + ' ›' : '' }}</span>
        </button>
        <button
          type="button"
          class="plus-menu-item"
          :class="layerKind === 'agent' ? 'plus-menu-item-on' : ''"
          role="menuitem"
          @click="openAgentLayer"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-[#157eec]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4" /><path d="M4 20c0-4 4-6 8-6s8 2 8 6" /></svg>
          <span class="flex-1 text-left">{{ textsAgent.picker.button_label }}</span>
          <span class="plus-menu-cur" :class="catalog.currentAgent ? 'plus-menu-cur-set' : ''">{{ catalog.currentAgent ? catalog.currentAgent.name + ' ›' : '' }}</span>
        </button>
        <button
          type="button"
          class="plus-menu-item"
          :class="layerKind === 'expert' ? 'plus-menu-item-on' : ''"
          role="menuitem"
          @click="openExpertLayer"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-[#12805c]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z" /></svg>
          <span class="flex-1 text-left">{{ textsExpert.picker.button_label }}</span>
          <span class="plus-menu-cur" :class="effectiveExpert ? 'plus-menu-cur-set' : ''">{{ effectiveExpert ? effectiveExpert.name + ' ›' : '' }}</span>
        </button>
        <div class="plus-menu-sep" />
        <button
          type="button"
          class="plus-menu-item"
          :class="layerKind === 'mode' ? 'plus-menu-item-on' : ''"
          role="menuitem"
          @click="openModeLayer"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-[#b25e09]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z" /><path d="M9 12l2 2 4-4" /></svg>
          <span class="flex-1 text-left">{{ textsMode.picker.button_label }}</span>
          <span class="plus-menu-cur" :class="effectiveMode ? 'plus-menu-cur-set' : ''">{{ modeMenuLabel + ' ›' }}</span>
        </button>
      </div>

      <SkillMentionPopup
        v-if="layerKind === 'skill'"
        :items="visibleCandidates"
        :active-index="activeIdx"
        :loading="candidatesLoading"
        :can-upload="canUploadSkill"
        :mode="skillFromMenu ? 'menu' : 'mention'"
        :keyword="skillKeyword"
        :recent-count="skillRecentCount"
        :selected-codes="selectedSkillCodes"
        @select="onSkillPick"
        @upload="onSkillZipUpload"
        @clear="clearSkillChips"
        @done="closeLayer"
        @update:keyword="skillKeyword = $event"
      />
      <AgentPickerPopup
        v-else-if="layerKind === 'agent'"
        :items="visibleAgents"
        :loading="agentLoading"
        :error="agentError"
        :current-code="catalog.currentAgent?.agentCode ?? null"
        :active-index="activeIdx"
        :keyword="agentKeyword"
        :split-index="agentSplitIndex"
        @select="onSelectAgent"
        @update:keyword="agentKeyword = $event"
      />
      <ExpertPickerPopup
        v-else-if="layerKind === 'expert'"
        :items="visibleExperts"
        :loading="expertLoading"
        :error="expertError"
        :current-id="effectiveExpert?.id ?? null"
        :active-index="activeIdx"
        :keyword="expertKeyword"
        :split-index="expertSplitIndex"
        @select="onSelectExpert"
        @update:keyword="expertKeyword = $event"
      />
      <ModePickerPopup
        v-else-if="layerKind === 'mode'"
        :current-mode="effectiveMode"
        :locked="modeLocked"
        @select="onSelectMode"
      />
    </div>

    <!-- 右层：模型通道浮层（锚胶囊右侧，与左层互斥） -->
    <div v-if="channelLayerOpen" class="composer-layer composer-layer-right">
      <ChannelPickerPopup
        :items="visibleChannels"
        :loading="channelLoading"
        :error="channelError"
        :current-code="effectiveChannel?.code ?? null"
        :locked="channelLocked"
        :active-index="activeIdx"
        :split-index="channelSplitIndex"
        @select="onSelectChannel"
      />
    </div>

    <!-- 技能 chip 行 + 专家 chip + 通道 chip（逐条可移除的选择；胶囊只做入口与读数） -->
    <div v-if="chips.length > 0 || effectiveExpert || effectiveChannel || modeChipLabel" class="mb-2 flex flex-wrap items-center gap-1.5">
      <ExpertChip
        v-if="effectiveExpert"
        :expert="effectiveExpert"
        :removable="expertRemovable"
        @remove="onRemoveExpert"
      />
      <SkillChip v-for="c in chips" :key="c.code" :skill="c" @remove="removeChip(c.code)" />
      <span
        v-if="effectiveChannel"
        class="attach-chip"
        :title="`本会话模型通道：${effectiveChannel.name}（${effectiveChannel.code}）`"
      >
        <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="7" rx="2" /><rect x="2" y="13" width="20" height="7" rx="2" /><path d="M6 7.5h.01M6 16.5h.01" /></svg>
        <span class="max-w-[220px] truncate">{{ effectiveChannel.name }}</span>
        <button
          v-if="channelRemovable"
          type="button"
          class="attach-chip-x"
          title="移除通道选择"
          @click="onRemoveChannel"
        >×</button>
      </span>
      <span
        v-if="modeChipLabel"
        class="attach-chip"
        :title="`本会话权限档位：${modeChipLabel}${modeLocked ? '（续聊沿用，新建对话可换）' : '（新建对话时生效）'}`"
      >
        <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z" /><path d="M9 12l2 2 4-4" /></svg>
        <span class="max-w-[220px] truncate">{{ modeChipLabel }}</span>
        <button
          v-if="modeChipRemovable"
          type="button"
          class="attach-chip-x"
          title="移除档位选择（回落标准档）"
          @click="chat.clearPendingPermissionMode()"
        >×</button>
      </span>
    </div>

    <!-- 附件 chips 行（待发送） -->
    <div v-if="attachments.length > 0" class="mb-2 flex flex-wrap items-center gap-1.5">
      <span
        v-for="(a, i) in attachments"
        :key="`${a.filename}-${i}`"
        class="attach-chip"
        :title="isFolderRefName(a.filename) ? `${a.filename}（目录引用，未上传内容）` : isImagePayload(a) ? `${a.filename}（图片，视觉输入）` : isFileRefPayload(a) ? `${a.filename}（文件引用，未上传内容）` : `${a.filename}（${a.content.length} 字符）`"
      >
        <img v-if="isImagePayload(a)" :src="a.dataUrl" class="h-4 w-4 shrink-0 rounded object-cover" alt="" />
        <svg v-else viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" /></svg>
        <span class="max-w-[240px] truncate">{{ a.filename }}</span>
        <button type="button" class="attach-chip-x" title="移除附件" @click="removeAttachment(i)">×</button>
      </span>
    </div>

    <!-- 专家画像在场提示（D10-22：人设/绑定技能/知识库本轮生效） -->
    <div v-if="presenceText" class="mb-2 px-1 text-[12px] text-ink-faint">{{ presenceText }}</div>

    <textarea
      ref="areaRef"
      v-model="text"
      class="min-h-[72px] w-full resize-none border-none bg-transparent text-[15px] leading-[1.7] text-ink outline-none placeholder:text-ghost"
      :class="inputReadonly ? 'cursor-not-allowed text-ink-faint' : ''"
      :placeholder="composerPlaceholder"
      :readonly="inputReadonly"
      @input="onTextInput"
      @keyup="detectMention"
      @click="onAreaClick"
      @blur="closeMention"
    />

    <div class="mt-2 flex items-center justify-between gap-2">
      <!-- 左侧：+ 号（附件 + 三项能力入口） -->
      <div class="flex min-w-0 shrink-0 items-center">
        <button
          type="button"
          class="tool-btn tool-btn-active !px-2"
          :class="plusMenuOpen ? 'tool-btn-open' : ''"
          title="添加（附件 / 技能 / 智能体 / 专家套件）"
          aria-label="添加能力"
          @click="onTogglePlus"
        >
          <svg
            viewBox="0 0 24 24"
            class="h-4 w-4 transition-transform duration-200"
            :class="plusMenuOpen ? 'rotate-45' : ''"
            fill="none"
            stroke="currentColor"
            stroke-width="1.8"
            stroke-linecap="round"
          ><path d="M12 5v14M5 12h14" /></svg>
        </button>
      </div>

      <!-- 右侧：模型两层胶囊（独立于 + 菜单） + 语音 + 发送 -->
      <div class="flex min-w-0 flex-nowrap items-center gap-2">
        <button
          type="button"
          class="chan-pill"
          :class="[effectiveChannel || chat.pendingChannel ? 'chan-pill-set' : '', channelLocked ? 'chan-pill-lock' : '', channelLayerOpen ? 'chan-pill-open' : '']"
          :disabled="!channelBtnEnabled"
          :title="channelLocked ? textsChannel.picker.title_attr_locked : textsChannel.picker.title_attr"
          @click="onToggleChannel"
        >
          <svg viewBox="0 0 24 24" class="chan-pill-ic" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="7" rx="2" /><rect x="2" y="13" width="20" height="7" rx="2" /><path d="M6 7.5h.01M6 16.5h.01" /></svg>
          <span class="min-w-0 flex-1 text-left leading-[1.25]">
            <span class="block truncate text-[12.5px] font-medium text-ink">{{ channelPill.l1 }}</span>
            <span v-if="channelPill.l2" class="block truncate font-mono text-[11px] text-ink-faint">{{ channelPill.l2 }}</span>
          </span>
          <svg viewBox="0 0 24 24" class="h-3 w-3 shrink-0 text-ghost" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6" /></svg>
        </button>
        <button
          v-if="!isMobile.value"
          type="button"
          class="tool-btn"
          :class="recording ? 'text-red-500' : ''"
          :disabled="inputReadonly || chat.busy"
          :title="recording ? '录音中，点击结束' : '语音输入（录音后转写为文字）'"
          @click="onMicClick"
        >
          <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="12" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
        </button>

        <!-- 停止钮（loading / streaming） -->
        <button
          v-if="chat.busy"
          type="button"
          title="停止生成"
          class="flex h-9 w-9 items-center justify-center rounded-full bg-ink text-white transition-all duration-200 hover:bg-primary-hover"
          @click="onStop"
        >
          <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="2" /></svg>
        </button>
        <!-- 发送钮（idle；千问风圆形） -->
        <button
          v-else
          type="button"
          title="发送"
          class="flex h-9 w-9 items-center justify-center rounded-full text-white transition-all duration-200"
          :class="canSend ? 'bg-primary hover:bg-primary-hover' : 'cursor-not-allowed bg-primary-light'"
          :disabled="!canSend"
          @click="onSend"
        >
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7" /></svg>
        </button>
      </div>
    </div>

    <!-- 附件双入口（隐藏）/ 技能包上传入口（隐藏，浮层动作行触发） -->
    <input ref="fileInputRef" type="file" multiple class="hidden" @change="onFileChange" />
    <input ref="dirInputRef" type="file" webkitdirectory class="hidden" @change="onDirChange" />
    <input ref="skillZipInputRef" type="file" accept=".zip" class="hidden" @change="onSkillZipChange" />
  </div>
</template>

<style scoped>
/* 千问风胶囊工具钮 */
.tool-btn {
  @apply flex items-center gap-1 rounded-full border border-line bg-white px-3 py-[5px] text-[13px] text-ink-secondary transition-all duration-150 disabled:cursor-not-allowed disabled:border-transparent disabled:opacity-45;
}
.tool-btn-active {
  @apply cursor-pointer opacity-100 hover:bg-primary-light hover:text-ink;
}
.tool-btn-open {
  @apply bg-primary-light text-ink;
}
/* 左层：菜单 + 二级浮层同底对齐（cascade），锚输入卡上沿外侧 */
.composer-layer {
  @apply absolute bottom-full left-0 z-30 mb-2 flex items-end gap-2 pl-4;
}
.composer-layer-right {
  @apply left-auto right-0 items-start gap-0 pl-0 pr-4;
}
.plus-menu {
  @apply w-[268px] shrink-0 rounded-card border border-line bg-white py-1 shadow-pop;
}
.plus-menu-item {
  @apply flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left text-[13px] text-ink transition-colors hover:bg-primary-light disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:bg-transparent;
}
.plus-menu-item-on {
  @apply bg-primary-light;
  box-shadow: inset 2px 0 0 rgb(var(--c-ink));
}
.plus-menu-item-disabled {
  @apply cursor-not-allowed opacity-45 hover:bg-transparent;
}
.plus-menu-cur {
  @apply ml-auto max-w-[124px] shrink-0 truncate text-right text-[12px] text-ink-faint;
}
.plus-menu-cur-set {
  @apply text-ink;
}
.plus-menu-sep {
  @apply my-1.5 h-px bg-line;
}
.plus-menu-sub {
  @apply py-0.5;
}
.plus-menu-item-sub {
  @apply py-1.5 pl-8 text-[12.5px] text-ink-secondary;
}
/* 模型两层胶囊（通道从 + 菜单独立出来；第一层通道名，第二层模型名 · provider） */
.chan-pill {
  @apply flex min-w-[176px] max-w-[248px] cursor-pointer items-center gap-[9px] rounded-control border border-line bg-white px-[9px] py-[5px] text-ink-secondary transition-all duration-150;
}
.chan-pill:hover:not(:disabled) {
  @apply bg-primary-light;
}
.chan-pill-set {
  @apply border-transparent bg-primary-light;
}
.chan-pill-open {
  @apply border-transparent bg-primary-soft;
}
.chan-pill:disabled {
  @apply cursor-not-allowed opacity-55;
}
.chan-pill-ic {
  @apply h-4 w-4 shrink-0 text-ink-secondary;
}
/* 附件 / 通道 chip（待发送与待生效选择） */
.attach-chip {
  @apply inline-flex items-center gap-1 rounded-full border border-line bg-white py-1 pl-2.5 pr-1.5 text-[12px] text-ink;
}
.attach-chip-x {
  @apply ml-0.5 flex h-4 w-4 cursor-pointer items-center justify-center rounded-full text-[13px] leading-none text-ink-faint transition-colors hover:bg-primary-soft hover:text-ink;
}
</style>
