<script setup lang="ts">
/**
 * 智能体新建/编辑抽屉（PRD 5.1；契约 §7.2；2.1.62 五步分组改版 → 2.1.68 单界面全字段改版）。
 * 版式：头部身份条 + 吸顶锚点导航（点击滚动定位、不切换面板）+ 五段全字段单页平铺；
 * 能力授权 9 个开关行复用全局 .cat-sw（选中 bg-ink，三套主题令牌自动跟随）。
 * - code 创建后锁定（编辑态灰显禁用）；分类下拉 7 类；模型留空=默认（全局）
 * - system_prompt 多行 + 标记段只读提示（DS_TOOLS/NO_DS_PERM 由服务端自动注入，无需手写）
 * - guardrails JSON 失焦 ISJSON 校验红字；保存即生成新版本快照（change_note 可选填；
 *   发布段展示当前版本→新版本与修改项，修改项=表单基线 diff）
 * - 绑定技能/网页小程序（skill_ids/webapp_ids 全量提交，[] =清空；不升版本，012 口径）
 * - 40001/40901 内联明细（code 冲突/字段校验服务端口径）；错误条常驻页脚上方（全段可见）
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, BIZ } from '../../api/http'
import { createAgent, listAppCategories, updateAgent } from '../../api/agent'
import { listModelChannels } from '../../api/channel'
import { listSkillCandidates } from '../../api/skill'
import { deleteWebapp, listWebapps, updateWebapp } from '../../api/webapp'
import { useToast } from '../../composables/useToast'
import texts from './texts.json'
import type {
  AgentDefinition,
  AgentItem,
  AgentSkillRef,
  AgentWebAppRef,
  AppCategoryOption,
  ModelChannelItem,
  SkillCandidate,
  WebAppItem,
} from '../../types'

const props = defineProps<{
  mode: 'create' | 'edit'
  /** 编辑态行数据（code/name 等列表字段） */
  agent: AgentItem | null
  /** 编辑态最新版本 definition_json（内容字段预填来源，契约无详情接口） */
  definition: AgentDefinition | null
  categories: AppCategoryOption[]
}>()
const emit = defineEmits<{ close: []; saved: [] }>()

const toast = useToast()
const router = useRouter()
const t = texts

interface FormState {
  code: string
  name: string
  category_code: string
  model: string
  channel_code: string
  report_enabled: boolean
  kb_write_enabled: boolean
  user_pref_enabled: boolean
  memory_enabled: boolean
  skill_write_enabled: boolean
  skill_install_enabled: boolean
  alert_write_enabled: boolean
  task_write_enabled: boolean
  api_write_enabled: boolean
  mcp_write_enabled: boolean
  system_prompt: string
  welcome_prompt: string
  guardrails_json: string
  change_note: string
}

const form = reactive<FormState>({
  code: '',
  name: '',
  category_code: '',
  model: '',
  channel_code: '',
  report_enabled: true,
  kb_write_enabled: false,
  user_pref_enabled: false,
  memory_enabled: false,
  skill_write_enabled: false,
  skill_install_enabled: false,
  alert_write_enabled: false,
  task_write_enabled: false,
  api_write_enabled: false,
  mcp_write_enabled: false,
  system_prompt: '',
  welcome_prompt: '',
  guardrails_json: '',
  change_note: '',
})

/** 分类选项：抽屉打开即实时拉「分类管理」的启用分类（父页快照仅作首帧回落，
 *  避免在「分类管理」新增/停用后回到本页仍看到旧列表；拉取失败保留父页快照）。 */
const categoryOptions = ref<AppCategoryOption[]>([...props.categories])
async function refreshCategories(): Promise<void> {
  try {
    const { items } = await listAppCategories()
    if (items.length > 0) categoryOptions.value = items
  } catch {
    /* 网络/限流失败：保留父页快照，不清空下拉 */
  }
}

/** 模型通道选项（迭代 10 T23，PRD §7.5b；拉取失败仅可保持当前设置） */
const channelOptions = ref<ModelChannelItem[]>([])
const channelLoadFailed = ref(false)

/** 技能候选（enabled+approved+持使用点；绑定后对话自动携带无需 @ 唤起） */
const skillOptions = ref<SkillCandidate[]>([])
const skillLoadFailed = ref(false)
const selectedSkillIds = ref<number[]>([])

/** 已绑定但不在候选清单的技能（如启用后被停用）——保留勾选不可取消，防保存误清 */
const hiddenBound = computed<AgentSkillRef[]>(() => {
  const bound = props.agent?.skills ?? []
  return bound.filter((s) => !skillOptions.value.some((o) => o.id === s.id))
})

/**
 * 勾选技能 → 系统提示词自动带上该技能+简单使用说明（迭代 11 拍板）。
 * 仅追加不删除：提示词已含 @code 时不重复；取消勾选不动已有文本（保守，防误删人工内容）。
 */
function onSkillToggle(s: SkillCandidate, e: Event): void {
  if (!(e.target as HTMLInputElement).checked) return
  const marker = `@${s.code}`
  if (form.system_prompt.includes(marker)) return
  const line = s.description
    ? `【技能】${marker}（${s.name}）：${s.description}`
    : `【技能】${marker}（${s.name}）`
  const base = form.system_prompt.trimEnd()
  form.system_prompt = base === '' ? line : `${base}\n\n${line}`
}

/** 网页小程序候选（全部已发布网页，012；勾选=绑定，保存提交 webapp_ids） */
const webapps = ref<WebAppItem[]>([])
const webappsLoadFailed = ref(false)
const selectedWebappIds = ref<number[]>([])

/** 已绑定但不在候选清单的网页（如拉取失败/超 50 条）——保留勾选，防保存误清 */
const hiddenBoundWebapps = computed<AgentWebAppRef[]>(() => {
  const bound = props.agent?.webapps ?? []
  return bound.filter((w) => !webapps.value.some((o) => o.id === w.id))
})

const renamingWebappId = ref<number | null>(null)
const renameWebappDraft = ref('')
const webappActingId = ref<number | null>(null)

async function fetchWebapps(): Promise<void> {
  try {
    const data = await listWebapps({ size: 50 })
    webapps.value = data.items
    webappsLoadFailed.value = false
  } catch {
    webapps.value = []
    webappsLoadFailed.value = true
  }
}

function startRenameWebapp(item: WebAppItem): void {
  renamingWebappId.value = item.id
  renameWebappDraft.value = item.title
}

async function saveRenameWebapp(item: WebAppItem): Promise<void> {
  if (webappActingId.value !== null) return
  const title = renameWebappDraft.value.trim()
  if (title === '' || title === item.title) {
    renamingWebappId.value = null
    return
  }
  webappActingId.value = item.id
  try {
    await updateWebapp(item.id, { title })
    renamingWebappId.value = null
    toast.show(t.drawer.webapp_rename_success, 'success')
    await fetchWebapps()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : t.errors.fallback, 'error')
  } finally {
    webappActingId.value = null
  }
}

async function removeWebapp(item: WebAppItem): Promise<void> {
  if (webappActingId.value !== null) return
  webappActingId.value = item.id
  try {
    await deleteWebapp(item.id)
    toast.show(t.drawer.webapp_delete_success, 'success')
    await fetchWebapps()
  } catch (e) {
    toast.show(e instanceof ApiError ? e.message : t.errors.fallback, 'error')
  } finally {
    webappActingId.value = null
  }
}

function openWebapp(item: WebAppItem): void {
  const route = router.resolve(`/webapp/${item.id}`)
  window.open(route.href, '_blank')
}

const fieldError = ref('')
const guardrailsError = ref('')
const saving = ref(false)

const isEdit = computed(() => props.mode === 'edit')

// —— 五段锚点导航（2.1.68 单界面全字段改版）：单页平铺，导航仅作滚动定位 ——
type StepKey = 'basic' | 'caps' | 'prompt' | 'bind' | 'publish'
const activeStep = ref<StepKey>('basic')
const formBodyEl = ref<HTMLElement | null>(null)
const steps: Array<{ key: StepKey; label: string }> = [
  { key: 'basic', label: t.drawer.step_basic },
  { key: 'caps', label: t.drawer.step_caps },
  { key: 'prompt', label: t.drawer.step_prompt },
  { key: 'bind', label: t.drawer.step_bind },
  { key: 'publish', label: t.drawer.step_publish },
]
const STEP_MARKS = ['①', '②', '③', '④', '⑤']

function sectionId(key: StepKey): string {
  return `afsec-${key}`
}

function scrollToStep(key: StepKey): void {
  activeStep.value = key
  document.getElementById(sectionId(key))?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

/** 滚动跟随高亮：以表单体可视口顶部命中的最近段落为准 */
function onBodyScroll(): void {
  const body = formBodyEl.value
  if (!body) return
  const bodyTop = body.getBoundingClientRect().top
  let current: StepKey = 'basic'
  for (const s of steps) {
    const el = document.getElementById(sectionId(s.key))
    if (el && el.getBoundingClientRect().top - bodyTop <= 40) current = s.key
  }
  activeStep.value = current
}

// 头部状态徽（AgentItem.status；语义色字面量走全站深色重定向块口径）
const statusText = computed(() => {
  const s = props.agent?.status
  if (s === 'published') return t.drawer.status_published
  if (s === 'offline') return t.drawer.status_offline
  return t.drawer.status_draft
})
const statusClass = computed(() => {
  const s = props.agent?.status
  if (s === 'published') return 'bg-[#ecfdf3] text-[#12805c]'
  if (s === 'offline') return 'bg-sidebar text-ink-faint'
  return 'bg-[#fffbeb] text-[#b25e09]'
})

// 发布步修改项：抽屉打开时的表单基线 vs 当前值（仅编辑态；技能/网页按选中集合比对）
const baseline = ref<Record<string, unknown>>({})
function snapshotBaseline(): void {
  baseline.value = {
    name: form.name.trim(),
    category_code: form.category_code,
    model: form.model.trim(),
    channel_code: form.channel_code,
    system_prompt: form.system_prompt,
    welcome_prompt: form.welcome_prompt.trim(),
    guardrails_json: form.guardrails_json.trim(),
    report_enabled: form.report_enabled,
    kb_write_enabled: form.kb_write_enabled,
    user_pref_enabled: form.user_pref_enabled,
    memory_enabled: form.memory_enabled,
    skill_write_enabled: form.skill_write_enabled,
    skill_install_enabled: form.skill_install_enabled,
    alert_write_enabled: form.alert_write_enabled,
    task_write_enabled: form.task_write_enabled,
    api_write_enabled: form.api_write_enabled,
    mcp_write_enabled: form.mcp_write_enabled,
    skills: [...selectedSkillIds.value].sort((a, b) => a - b).join(','),
    webapps: [...selectedWebappIds.value].sort((a, b) => a - b).join(','),
  }
}
const changedLabels = computed<string[]>(() => {
  if (!isEdit.value) return []
  const pairs: Array<[string, boolean]> = [
    [t.drawer.field_name, baseline.value.name !== form.name.trim()],
    [t.drawer.field_category, baseline.value.category_code !== form.category_code],
    [t.drawer.field_model, baseline.value.model !== form.model.trim()],
    [t.drawer.field_channel, baseline.value.channel_code !== form.channel_code],
    [t.drawer.field_system_prompt, baseline.value.system_prompt !== form.system_prompt],
    [t.drawer.field_welcome_prompt, baseline.value.welcome_prompt !== form.welcome_prompt.trim()],
    [t.drawer.field_guardrails, baseline.value.guardrails_json !== form.guardrails_json.trim()],
    [t.drawer.field_report_tool, baseline.value.report_enabled !== form.report_enabled],
    [t.drawer.field_kb_doc_tool, baseline.value.kb_write_enabled !== form.kb_write_enabled],
    [t.drawer.field_user_pref_tool, baseline.value.user_pref_enabled !== form.user_pref_enabled],
    [t.drawer.field_memory_tool, baseline.value.memory_enabled !== form.memory_enabled],
    [t.drawer.field_skill_tool, baseline.value.skill_write_enabled !== form.skill_write_enabled],
    [t.drawer.field_skill_install_tool, baseline.value.skill_install_enabled !== form.skill_install_enabled],
    [t.drawer.field_alert_tool, baseline.value.alert_write_enabled !== form.alert_write_enabled],
    [t.drawer.field_task_tool, baseline.value.task_write_enabled !== form.task_write_enabled],
    ['数据 API 生成工具', baseline.value.api_write_enabled !== form.api_write_enabled],
    ['MCP 连接生成工具', baseline.value.mcp_write_enabled !== form.mcp_write_enabled],
    [t.drawer.field_skills, baseline.value.skills !== [...selectedSkillIds.value].sort((a, b) => a - b).join(',')],
    [t.drawer.field_webapps, baseline.value.webapps !== [...selectedWebappIds.value].sort((a, b) => a - b).join(',')],
  ]
  return pairs.filter(([, changed]) => changed).map(([label]) => label)
})

const CODE_RE = /^[a-z0-9][a-z0-9-]{1,63}$/

// 抽屉打开时初始化表单（编辑态预填最新版本快照内容字段）
watch(
  () => props.agent,
  () => {
    const d = props.definition
    form.code = props.agent?.code ?? ''
    form.name = d?.name ?? props.agent?.name ?? ''
    form.category_code = d?.category_code ?? props.agent?.category_code ?? ''
    form.model = d?.model ?? ''
    form.channel_code = d?.channel_code ?? props.agent?.channel_code ?? ''
    form.report_enabled = props.agent?.report_enabled ?? true
    form.kb_write_enabled = props.agent?.kb_write_enabled ?? false
    form.user_pref_enabled = props.agent?.user_pref_enabled ?? false
    form.memory_enabled = props.agent?.memory_enabled ?? false
    form.skill_write_enabled = props.agent?.skill_write_enabled ?? false
    form.skill_install_enabled = props.agent?.skill_install_enabled ?? false
    form.alert_write_enabled = props.agent?.alert_write_enabled ?? false
    form.task_write_enabled = props.agent?.task_write_enabled ?? false
    form.api_write_enabled = props.agent?.api_write_enabled ?? false
    form.mcp_write_enabled = props.agent?.mcp_write_enabled ?? false
    form.system_prompt = d?.system_prompt ?? ''
    form.welcome_prompt = d?.welcome_prompt ?? ''
    // 后端快照键为 guardrails（解析后对象，agent_service._definition_json），mock 为 guardrails_json 字符串——双口径兼容预填
    form.guardrails_json = d?.guardrails_json ?? (d?.guardrails ? JSON.stringify(d.guardrails) : '')
    form.change_note = ''
    selectedSkillIds.value = (props.agent?.skills ?? []).map((s) => s.id)
    selectedWebappIds.value = (props.agent?.webapps ?? []).map((w) => w.id)
    fieldError.value = ''
    guardrailsError.value = ''
    activeStep.value = 'basic'
    snapshotBaseline()
  },
  { immediate: true },
)

/** guardrails 失焦 ISJSON 校验（PRD 5.1 红字；空串合法=NULL） */
function onGuardrailsBlur(): void {
  const raw = form.guardrails_json.trim()
  if (raw === '') {
    guardrailsError.value = ''
    return
  }
  try {
    JSON.parse(raw)
    guardrailsError.value = ''
  } catch {
    guardrailsError.value = t.drawer.guardrails_invalid
  }
}

/** 保存前前端必填校验，返回首条错误文案或 null */
function validate(): string | null {
  if (!isEdit.value) {
    if (form.code.trim().length === 0) return t.drawer.v_code_required
    if (!CODE_RE.test(form.code.trim())) return t.drawer.v_code_pattern
  }
  if (form.name.trim().length === 0) return t.drawer.v_name_required
  if (form.system_prompt.trim().length === 0) return t.drawer.v_system_prompt_required
  if (form.welcome_prompt.length > 500) return t.drawer.v_welcome_max
  if (guardrailsError.value !== '') return guardrailsError.value
  onGuardrailsBlur()
  return guardrailsError.value !== '' ? guardrailsError.value : null
}

async function submit(): Promise<void> {
  const err = validate()
  if (err !== null) {
    fieldError.value = err
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    const content = {
      name: form.name.trim(),
      category_code: form.category_code === '' ? null : form.category_code,
      model: form.model.trim() === '' ? null : form.model.trim(),
      system_prompt: form.system_prompt,
      welcome_prompt: form.welcome_prompt.trim() === '' ? null : form.welcome_prompt.trim(),
      guardrails_json: form.guardrails_json.trim() === '' ? null : form.guardrails_json.trim(),
      change_note: form.change_note.trim() === '' ? null : form.change_note.trim(),
      skill_ids: [...selectedSkillIds.value], // 绑定技能全量提交（[] =清空）
      webapp_ids: [...selectedWebappIds.value], // 绑定网页小程序全量提交（[] =清空，012）
    }
    if (isEdit.value && props.agent) {
      // 模型通道（迭代 10 T23）：空=平台默认通道（NULL），契约 §7.11 仅开放 PUT；
      // 报告产物工具授权（迭代 12）：智能体维度开关，运行期配置仅 PUT
      await updateAgent(props.agent.id, {
        ...content,
        channel_code: form.channel_code === '' ? null : form.channel_code,
        report_enabled: form.report_enabled,
        kb_write_enabled: form.kb_write_enabled,
        user_pref_enabled: form.user_pref_enabled,
        memory_enabled: form.memory_enabled,
        skill_write_enabled: form.skill_write_enabled,
        skill_install_enabled: form.skill_install_enabled,
        alert_write_enabled: form.alert_write_enabled,
        task_write_enabled: form.task_write_enabled,
        api_write_enabled: form.api_write_enabled,
        mcp_write_enabled: form.mcp_write_enabled,
      })
      toast.show(t.drawer.save_success_updated, 'success')
    } else {
      await createAgent({
        code: form.code.trim(),
        ...content,
        // 2.1.68：能力授权创建态可配（此前创建态禁用、恒落后端默认）
        report_enabled: form.report_enabled,
        kb_write_enabled: form.kb_write_enabled,
        user_pref_enabled: form.user_pref_enabled,
        memory_enabled: form.memory_enabled,
        skill_write_enabled: form.skill_write_enabled,
        skill_install_enabled: form.skill_install_enabled,
        alert_write_enabled: form.alert_write_enabled,
        task_write_enabled: form.task_write_enabled,
        api_write_enabled: form.api_write_enabled,
        mcp_write_enabled: form.mcp_write_enabled,
      })
      toast.show(t.drawer.save_success_created, 'success')
    }
    emit('saved')
    emit('close')
  } catch (e) {
    // 40001/40901 内联明细（字段校验/code 冲突服务端口径）；其余错误码按 code 分支 toast
    if (e instanceof ApiError && (e.code === BIZ.BAD_REQUEST || e.code === BIZ.CONFLICT_UNIQUE)) {
      fieldError.value = e.message
    } else {
      const map = t.errors as Record<string, string>
      toast.show(map[String(e instanceof ApiError ? e.code : -1)] ?? t.errors.fallback, 'error')
    }
  } finally {
    saving.value = false
  }
}

function onClose(): void {
  if (saving.value) return
  emit('close')
}

// 通道/技能候选清单拉取（失败降级：通道仅平台默认可选、技能保持当前绑定，不阻断表单）
// 网页小程序候选同时拉取（创建/编辑态均可勾选绑定，012；失败仅隐藏清单不阻断表单）
onMounted(() => {
  void refreshCategories()
  listModelChannels()
    .then((rows) => {
      channelOptions.value = rows
    })
    .catch(() => {
      channelLoadFailed.value = true
    })
  listSkillCandidates()
    .then((rows) => {
      skillOptions.value = rows
    })
    .catch(() => {
      skillLoadFailed.value = true
    })
  void fetchWebapps()
})
</script>

<template>
  <!-- 遮罩 + 右侧抽屉（2.1.68 单界面全字段：本抽屉加宽至 760，.drawer--wide 共用基座不动） -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer drawer--wide" style="width: 760px">
    <!-- 头部身份条 -->
    <div class="flex items-center gap-3 border-b border-line px-6 pb-4 pt-4">
      <div class="avatar-gradient flex h-[46px] w-[46px] shrink-0 items-center justify-center rounded-card text-white">
        <svg viewBox="0 0 24 24" class="h-5 w-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="4" y="7" width="16" height="12" rx="3" />
          <circle cx="9.5" cy="13" r="1.2" fill="currentColor" stroke="none" />
          <circle cx="14.5" cy="13" r="1.2" fill="currentColor" stroke="none" />
          <path d="M12 7V4M8 4h8" />
        </svg>
      </div>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-baseline gap-2">
          <span class="text-title text-ink">{{ isEdit ? t.drawer.title_edit : t.drawer.title_create }}</span>
          <span v-if="isEdit" class="font-mono text-[12px] text-ink-faint">{{ agent?.code }}</span>
        </div>
        <div v-if="isEdit" class="mt-1 flex flex-wrap items-center gap-1.5">
          <span class="rounded-full bg-sidebar px-2 py-0.5 text-[11px] text-ink-secondary">{{ form.name || agent?.name }}</span>
          <span class="rounded-full bg-sidebar px-2 py-0.5 font-mono text-[11px] text-ink-secondary">v{{ agent?.version }}</span>
          <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusClass">{{ statusText }}</span>
        </div>
      </div>
      <button
        type="button"
        class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 锚点导航（2.1.68 单界面全字段：点击滚动定位，不切换面板） -->
    <div class="flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-line px-6 py-2" style="scrollbar-width: none">
      <button
        v-for="(s, i) in steps"
        :key="s.key"
        type="button"
        class="flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-1 text-[12px] transition-colors"
        :class="activeStep === s.key ? 'border-ink bg-sidebar font-medium text-ink' : 'border-line bg-white text-ink-secondary hover:bg-sidebar'"
        :aria-current="activeStep === s.key ? 'true' : undefined"
        @click="scrollToStep(s.key)"
      >
        {{ STEP_MARKS[i] }}{{ s.label }}
      </button>
      <span class="ml-auto shrink-0 whitespace-nowrap text-[11px] text-ink-faint">{{ t.drawer.nav_hint }}</span>
    </div>

    <!-- 表单体：五段全字段单页平铺（锚点 id 供导航滚动定位；输入值全部落在 form 上） -->
    <div ref="formBodyEl" class="min-h-0 flex-1 overflow-y-auto px-6 py-4" @scroll.passive="onBodyScroll">
      <!-- ① 基本信息 -->
      <div :id="sectionId('basic')">
        <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink">
          <span>① {{ t.drawer.step_basic }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="mb-2 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ t.drawer.sec_identity }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_code }}</span>
          <input
            v-model="form.code"
            type="text"
            maxlength="64"
            :disabled="isEdit"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.code_hint }}</span>
        </label>
        <label class="mt-3 flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>
        <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label class="flex min-w-0 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_category }}</span>
            <select
              v-model="form.category_code"
              class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
            >
              <option value="">{{ t.drawer.category_option_none }}</option>
              <option v-for="c in categoryOptions" :key="c.code" :value="c.code">{{ c.name }}</option>
            </select>
          </label>
          <label class="flex min-w-0 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_model }}</span>
            <input
              v-model="form.model"
              type="text"
              maxlength="64"
              :placeholder="t.drawer.model_placeholder"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
        </div>
        <div class="mb-2 mt-4 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ t.drawer.sec_runtime }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="grid grid-cols-1 gap-3" :class="isEdit ? 'sm:grid-cols-2' : ''">
          <label v-if="isEdit" class="flex min-w-0 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_channel }}</span>
            <select
              v-model="form.channel_code"
              class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
            >
              <option value="">{{ t.drawer.channel_option_default }}</option>
              <option v-for="c in channelOptions" :key="c.code" :value="c.code">
                {{ c.name }}（{{ c.code }}）
              </option>
              <option
                v-if="form.channel_code !== '' && !channelOptions.some((c) => c.code === form.channel_code)"
                :value="form.channel_code"
              >
                {{ form.channel_code }}
              </option>
            </select>
            <span v-if="channelLoadFailed" class="text-[11px] text-ink-faint">{{ t.drawer.channel_load_failed }}</span>
          </label>
          <label class="flex min-w-0 flex-col gap-1">
            <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_welcome_prompt }}</span>
            <input
              v-model="form.welcome_prompt"
              type="text"
              maxlength="500"
              :placeholder="t.drawer.welcome_placeholder"
              class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
        </div>
      </div>

      <!-- ② 能力授权（开关行复用全局 .cat-sw；2.1.68 起创建态可配，保存随 create 提交） -->
      <div :id="sectionId('caps')" class="mt-5">
        <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink">
          <span>② {{ t.drawer.step_caps }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <p v-if="!isEdit" class="mb-1 rounded-control bg-sidebar px-2.5 py-1.5 text-[11px] text-ink-faint">{{ t.drawer.caps_create_note }}</p>

        <div class="mb-2 mt-3 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ t.drawer.sec_output }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.report_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">📄</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.report_tool_hint">{{ t.drawer.field_report_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_report_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.report_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.report_enabled }" @click="form.report_enabled = !form.report_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.kb_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">📚</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.kb_doc_tool_hint">{{ t.drawer.field_kb_doc_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_kb_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.kb_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.kb_write_enabled }" @click="form.kb_write_enabled = !form.kb_write_enabled"><i></i></button>
        </div>

        <div class="mb-2 mt-4 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ t.drawer.sec_memory }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.memory_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">🧠</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.memory_tool_hint">{{ t.drawer.field_memory_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_memory_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.memory_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.memory_enabled }" @click="form.memory_enabled = !form.memory_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.user_pref_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">⭐</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.user_pref_tool_hint">{{ t.drawer.field_user_pref_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_userpref_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.user_pref_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.user_pref_enabled }" @click="form.user_pref_enabled = !form.user_pref_enabled"><i></i></button>
        </div>

        <div class="mb-2 mt-4 flex items-center gap-2 text-[11px] text-ink-faint">
          <span>{{ t.drawer.sec_skilldata }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.skill_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">⚡</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.skill_tool_hint">{{ t.drawer.field_skill_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_skill_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.skill_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.skill_write_enabled }" @click="form.skill_write_enabled = !form.skill_write_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.skill_install_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">⬇</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.skill_install_tool_hint">{{ t.drawer.field_skill_install_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_skill_install_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.skill_install_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.skill_install_enabled }" @click="form.skill_install_enabled = !form.skill_install_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.api_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">🔌</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink">数据 API 生成工具</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_api_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.api_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.api_write_enabled }" @click="form.api_write_enabled = !form.api_write_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.mcp_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">🔗</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink">MCP 连接生成工具</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_mcp_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.mcp_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.mcp_write_enabled }" @click="form.mcp_write_enabled = !form.mcp_write_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 border-b border-line px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.alert_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">🔔</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.alert_tool_hint">{{ t.drawer.field_alert_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_alert_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.alert_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.alert_write_enabled }" @click="form.alert_write_enabled = !form.alert_write_enabled"><i></i></button>
        </div>
        <div class="flex items-center gap-3 px-1 py-2.5">
          <span class="flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-control bg-sidebar text-[13px]" :class="form.task_write_enabled ? 'bg-primary-light text-ink' : 'text-ink-secondary'">⏱️</span>
          <div class="min-w-0 flex-1">
            <div class="text-[12.5px] text-ink" :title="t.drawer.task_tool_hint">{{ t.drawer.field_task_tool }}</div>
            <div class="mt-0.5 text-[11px] leading-snug text-ink-faint">{{ t.drawer.cap_task_desc }}</div>
          </div>
          <button type="button" role="switch" :aria-checked="form.task_write_enabled" class="cat-sw shrink-0 disabled:opacity-50" :class="{ 'is-on': form.task_write_enabled }" @click="form.task_write_enabled = !form.task_write_enabled"><i></i></button>
        </div>
      </div>

      <!-- ③ 提示词 -->
      <div :id="sectionId('prompt')" class="mt-5">
        <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink">
          <span>③ {{ t.drawer.step_prompt }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex flex-col gap-4">
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_system_prompt }}</span>
          <textarea
            v-model="form.system_prompt"
            rows="8"
            :placeholder="t.drawer.system_prompt_placeholder"
            class="resize-y rounded-control border border-line px-3 py-2 font-mono text-[13px] leading-[1.6] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
          <span class="rounded-control bg-sidebar px-2 py-1 text-[11px] text-ink-faint">{{ t.drawer.marker_hint }}</span>
        </label>
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_guardrails }}</span>
          <textarea
            v-model="form.guardrails_json"
            rows="3"
            :placeholder="t.drawer.guardrails_placeholder"
            class="resize-none rounded-control border px-3 py-2 font-mono text-[13px] text-ink outline-none focus:ring-2"
            :class="guardrailsError ? 'border-[#c0342b] focus:ring-[#c0342b]/20' : 'border-line focus:border-primary focus:ring-primary/20'"
            @blur="onGuardrailsBlur"
          ></textarea>
          <span v-if="guardrailsError" class="text-[11px] text-[#c0342b]">{{ guardrailsError }}</span>
        </label>
        </div>
      </div>

      <!-- ④ 绑定 -->
      <div :id="sectionId('bind')" class="mt-5">
        <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink">
          <span>④ {{ t.drawer.step_bind }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex flex-col gap-4">
        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_skills }}</span>
          <div
            v-if="skillLoadFailed && hiddenBound.length === 0"
            class="text-[11px] text-ink-faint"
          >
            {{ t.drawer.skills_load_failed }}
          </div>
          <div
            v-else-if="skillOptions.length === 0 && hiddenBound.length === 0"
            class="text-[11px] text-ink-faint"
          >
            {{ t.drawer.skills_empty }}
          </div>
          <div v-else class="flex flex-wrap gap-1.5">
            <label
              v-for="s in skillOptions"
              :key="s.id"
              class="flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] transition-colors"
              :class="
                selectedSkillIds.includes(s.id)
                  ? 'border-primary bg-primary-light text-ink'
                  : 'border-line text-ink-secondary hover:bg-sidebar'
              "
            >
              <input
                v-model="selectedSkillIds"
                type="checkbox"
                :value="s.id"
                class="hidden"
                @change="onSkillToggle(s, $event)"
              />
              <span class="font-mono text-[11px] text-ink-faint">{{ s.code }}</span>
              <span>{{ s.name }}</span>
            </label>
            <span
              v-for="s in hiddenBound"
              :key="'hidden-' + s.id"
              class="flex items-center gap-1.5 rounded-full border border-line bg-sidebar px-2.5 py-1 text-[12px] text-ink-faint"
              :title="t.drawer.skills_load_failed"
            >
              <span class="font-mono text-[11px]">{{ s.code }}</span>
              <span>{{ s.name }}</span>
            </span>
          </div>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.skills_hint }}</span>
        </div>

        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_webapps }}</span>
          <div
            v-if="webappsLoadFailed && hiddenBoundWebapps.length === 0"
            class="text-[11px] text-ink-faint"
          >
            {{ t.drawer.webapps_load_failed }}
          </div>
          <div
            v-else-if="webapps.length === 0 && hiddenBoundWebapps.length === 0"
            class="text-[11px] text-ink-faint"
          >
            {{ t.drawer.webapps_empty }}
          </div>
          <div v-else class="flex flex-col gap-1.5">
            <template v-for="w in webapps" :key="w.id">
              <!-- 行内改名态（替换勾选行，避免误触勾选） -->
              <div
                v-if="renamingWebappId === w.id"
                class="flex items-center gap-1.5 rounded-control border border-primary px-2.5 py-1.5"
              >
                <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <path d="M3 9h18M7 6.5h.01" />
                </svg>
                <input
                  v-model="renameWebappDraft"
                  type="text"
                  maxlength="200"
                  class="min-w-0 flex-1 rounded-control border border-line px-2 py-0.5 text-[12px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
                  @keydown.enter="saveRenameWebapp(w)"
                  @keydown.esc="renamingWebappId = null"
                />
                <button
                  type="button"
                  class="shrink-0 rounded-control bg-primary px-2 py-0.5 text-[11px] font-medium text-white hover:bg-primary-hover disabled:opacity-60"
                  :disabled="webappActingId === w.id"
                  @click="saveRenameWebapp(w)"
                >
                  {{ t.drawer.webapp_rename_save }}
                </button>
                <button
                  type="button"
                  class="shrink-0 rounded-control border border-line bg-white px-2 py-0.5 text-[11px] text-ink-secondary hover:bg-sidebar"
                  @click="renamingWebappId = null"
                >
                  {{ t.drawer.webapp_rename_cancel }}
                </button>
              </div>
              <!-- 勾选绑定行：checkbox + 标题 + 来源 + 动作 -->
              <label
                v-else
                class="flex cursor-pointer items-center gap-1.5 rounded-control border px-2.5 py-1.5 transition-colors"
                :class="selectedWebappIds.includes(w.id) ? 'border-primary bg-primary-light' : 'border-line hover:bg-sidebar'"
              >
                <input v-model="selectedWebappIds" type="checkbox" :value="w.id" class="hidden" />
                <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0" :class="selectedWebappIds.includes(w.id) ? 'text-primary' : 'text-ink-faint'" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                  <rect x="3" y="4" width="18" height="16" rx="2" />
                  <path d="M3 9h18M7 6.5h.01" />
                </svg>
                <span class="min-w-0 flex-1 truncate text-[12px] text-ink" :title="w.title">{{ w.title }}</span>
                <span
                  v-if="w.source_agent_code"
                  class="shrink-0 font-mono text-[10px] text-ink-faint"
                  :title="w.source_agent_code"
                >{{ w.source_agent_code }}</span>
                <button
                  type="button"
                  class="shrink-0 rounded-control px-1.5 py-0.5 text-[11px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                  @click.prevent="openWebapp(w)"
                >
                  {{ t.drawer.webapp_btn_open }}
                </button>
                <button
                  v-if="isEdit && w.source_agent_code === agent?.code"
                  type="button"
                  class="shrink-0 rounded-control px-1.5 py-0.5 text-[11px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                  @click.prevent="startRenameWebapp(w)"
                >
                  {{ t.drawer.webapp_btn_rename }}
                </button>
                <button
                  v-if="isEdit && w.source_agent_code === agent?.code"
                  type="button"
                  class="shrink-0 rounded-control px-1.5 py-0.5 text-[11px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                  :disabled="webappActingId === w.id"
                  @click.prevent="removeWebapp(w)"
                >
                  {{ t.drawer.webapp_btn_delete }}
                </button>
              </label>
            </template>
            <div
              v-for="w in hiddenBoundWebapps"
              :key="'hidden-webapp-' + w.id"
              class="flex items-center gap-1.5 rounded-control border border-line bg-sidebar px-2.5 py-1.5 text-[12px] text-ink-faint"
              :title="t.drawer.webapps_load_failed"
            >
              <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
                <rect x="3" y="4" width="18" height="16" rx="2" />
                <path d="M3 9h18M7 6.5h.01" />
              </svg>
              <span class="min-w-0 flex-1 truncate">{{ w.title }}</span>
            </div>
          </div>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.webapps_hint }}</span>
        </div>
        </div>
      </div>

      <!-- ⑤ 发布（变更说明 + 版本快照对比） -->
      <div :id="sectionId('publish')" class="mt-5">
        <div class="mb-2 flex items-center gap-2 text-[12px] font-medium text-ink">
          <span>⑤ {{ t.drawer.step_publish }}</span><span class="h-px flex-1 bg-line"></span>
        </div>
        <div class="flex flex-col">
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_change_note }}</span>
          <input
            v-model="form.change_note"
            type="text"
            maxlength="200"
            :placeholder="t.drawer.change_note_placeholder"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>
        <div v-if="isEdit" class="mt-3 flex flex-wrap gap-4 rounded-card border border-line bg-sidebar px-4 py-3">
          <div class="min-w-[100px] flex-1">
            <div class="text-[11px] text-ink-faint">{{ t.drawer.pub_current }}</div>
            <div class="mt-0.5 font-mono text-[12.5px] font-medium text-ink">v{{ agent?.version }}</div>
          </div>
          <div class="min-w-[100px] flex-1">
            <div class="text-[11px] text-ink-faint">{{ t.drawer.pub_after }}</div>
            <div class="mt-0.5 font-mono text-[12.5px] font-medium text-ink">v{{ (agent?.version ?? 0) + 1 }}<span class="ml-1 font-sans text-[11px] font-normal text-ink-faint">{{ t.drawer.pub_new_snapshot }}</span></div>
          </div>
          <div class="min-w-[120px] flex-[2]">
            <div class="text-[11px] text-ink-faint">{{ t.drawer.pub_changed }}</div>
            <div class="mt-0.5 text-[12.5px] text-ink">{{ changedLabels.length > 0 ? changedLabels.join('、') : t.drawer.pub_changed_none }}</div>
          </div>
        </div>
        <p v-else class="mt-3 rounded-card border border-line bg-sidebar px-4 py-2.5 text-[12px] text-ink-secondary">{{ t.drawer.pub_create_note }}</p>
        <!-- 2.1.68：发布流程操作过程说明 -->
        <div class="mt-3 rounded-card border border-line bg-sidebar px-4 py-3">
          <div class="text-[12px] font-medium text-ink">{{ t.drawer.pub_flow_title }}</div>
          <ol class="mt-1.5 list-decimal space-y-1 pl-4 text-[12px] leading-5 text-ink-secondary">
            <li>{{ t.drawer.pub_flow_1 }}</li>
            <li>{{ t.drawer.pub_flow_2 }}</li>
            <li>{{ t.drawer.pub_flow_3 }}</li>
            <li>{{ t.drawer.pub_flow_4 }}</li>
          </ol>
        </div>
        </div>
      </div>
    </div>

    <!-- 服务端 40001·40901 / 前端校验错误条（常驻页脚上方，跨步骤可见） -->
    <div v-if="fieldError" class="border-t border-[#f5c2c7] bg-[#fef2f2] px-6 py-2 text-[12px] text-[#c0342b]">
      {{ fieldError }}
    </div>

    <!-- 底部操作 -->
    <div class="flex shrink-0 items-center gap-2 border-t border-line px-6 py-3">
      <span class="mr-auto text-[11px] text-ink-faint">{{ t.drawer.foot_note }}</span>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="onClose"
      >
        {{ t.drawer.btn_cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit"
      >
        {{ saving ? t.drawer.saving : t.drawer.btn_save }}
      </button>
    </div>
  </aside>
</template>
