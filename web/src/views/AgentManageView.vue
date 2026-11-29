<script setup lang="ts">
/**
 * 智能体管理页（迭代 6，路由 /dev/agents；PRD 5.1）。
 * 2026-10-16 能力目录改版（设计稿 §4-1）：从「一行 6 个平铺按钮的表格」升级为目录外壳标准页——
 * 卡片墙（默认）+ 表格（可切，列一不减）+ 搜索/状态页签/分类下拉/排序/分页，整页详情见 AgentDetailView。
 * 原能力一项不减：抽屉表单与校验、版本历史、发布为应用、定义包导入导出、发布/下线两段式确认、40301 错误面板。
 * 操作分层：卡上只留「编辑」+ 发布开关 + ···（版本/发布为应用/导出/发布或下线）。
 * 开关只承载「发布」这一即时动作（设计稿 §2-2 规则⑥：开关不弹确认），
 * 下线需要两段式确认 → ··· 菜单展开卡片底部确认条（.cat-confirm），语义与改版前一致。
 * 文案全部来自 components/agent/texts.json（JSON 豁免硬编码扫描）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '../api/http'
import {
  exportAgentManifest,
  getAgentVersions,
  importAgentManifest,
  listAgents,
  listAppCategories,
  listApps,
  offlineAgent,
  publishAgent,
} from '../api/agent'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { byDateAsc, byDateDesc, byNameAsc, useCatalog } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import texts from '../components/agent/texts.json'
import AgentFormDrawer from '../components/agent/AgentFormDrawer.vue'
import AgentVersionsDrawer from '../components/agent/AgentVersionsDrawer.vue'
import AppPublishDrawer from '../components/agent/AppPublishDrawer.vue'
import SvgIcon from '../components/common/SvgIcon.vue'
import type { RowMenuItem } from '../components/common/RowMenu.vue'
import type { AgentDefinition, AgentItem, AppCategoryOption, AppItem } from '../types'

const toast = useToast()
const router = useRouter()
const t = texts
const c = t.catalog

const BUILTIN_CODE = 'general-agent'

/** 列表分页拉全量：改版后过滤/排序/分页都在前端（useCatalog），服务端 size 只是取数窗口 */
const FETCH_SIZE = 50
const FETCH_MAX_PAGES = 20

const items = ref<AgentItem[]>([])
const loaded = ref(false)
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)
const categories = ref<AppCategoryOption[]>([])
/** 应用条目：智能体真实图标（emoji/SVG）与应用欢迎语覆盖的唯一现成来源，一次全量拉取 */
const apps = ref<AppItem[]>([])

// 抽屉态
const formOpen = ref(false)
const formMode = ref<'create' | 'edit'>('create')
const formAgent = ref<AgentItem | null>(null)
const formDefinition = ref<AgentDefinition | null>(null)
const versionsAgent = ref<AgentItem | null>(null)
const publishAgentFor = ref<AgentItem | null>(null)
/** 下线二次确认进行中 / 操作进行中的行 id */
const confirmingOfflineId = ref<number | null>(null)
const actingId = ref<number | null>(null)
const editLoadingId = ref<number | null>(null)

const ERROR_TEXTS = t.errors as Record<string, string>
function errorText(code: number): string {
  return ERROR_TEXTS[String(code)] ?? t.errors.fallback
}

function statusText(status: string): string {
  const map: Record<string, string> = {
    published: t.page.status_published,
    draft: t.page.status_draft,
    offline: t.page.status_offline,
  }
  return map[status] ?? status
}

function statusTone(status: string): CatalogTag['tone'] {
  if (status === 'published') return 'ok'
  if (status === 'offline') return 'muted'
  return 'warn'
}

function statusClass(status: string): string {
  switch (status) {
    case 'published':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'offline':
      return 'bg-muted text-ink-faint'
    default:
      return 'bg-[#fffbeb] text-[#b25e09]'
  }
}

function categoryName(code: string | null): string {
  if (code === null) return t.page.category_none
  return categories.value.find((x) => x.code === code)?.name ?? code
}

async function fetchList(): Promise<void> {
  loading.value = true
  loadErrorCode.value = null
  try {
    const all: AgentItem[] = []
    let page = 1
    for (;;) {
      const data = await listAgents({ page, size: FETCH_SIZE })
      all.push(...data.items)
      if (data.items.length === 0 || all.length >= data.total || page >= FETCH_MAX_PAGES) break
      page += 1
    }
    items.value = all
    loaded.value = true
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

/** 应用条目与分类都是辅助信息，失败不阻塞列表（图标回落内置、分类下拉只剩「全部」） */
async function fetchSideData(): Promise<void> {
  try {
    categories.value = (await listAppCategories()).items
  } catch {
    categories.value = []
  }
  try {
    apps.value = (await listApps({ size: 100 })).items
  } catch {
    apps.value = []
  }
}

// ---------- 卡片可读文本与护栏标签 ----------
/**
 * 描述与护栏都直接读 GET /agents 行字段（2026-10-16 能力目录改版随列表透出）。
 * 改版前列表不给任何可读文本，只能对每行懒拉 GET /agents/{id}/versions 取最新快照——
 * 一页 48 张卡就是 48 次请求，会打爆按路由分桶的限流（同 #47 那次整站 429 连锁的成因）。
 */
function isReadonlyGuard(a: AgentItem): boolean {
  return a.guardrails !== null && a.guardrails !== undefined && a.guardrails.readonly === true
}

/** 能力开关键名 → 文案（与抽屉 9 项开关同源；顺序即卡片标签顺序） */
const TOOL_KEYS = [
  'report_enabled',
  'kb_write_enabled',
  'user_pref_enabled',
  'memory_enabled',
  'skill_write_enabled',
  'skill_install_enabled',
  'api_write_enabled',
  'mcp_write_enabled',
  'alert_write_enabled',
  'task_write_enabled',
] as const

function toolCount(a: AgentItem): { on: number; total: number } {
  const record = a as unknown as Record<string, unknown>
  let on = 0
  for (const k of TOOL_KEYS) if (record[k] === true) on += 1
  return { on, total: TOOL_KEYS.length }
}

/** 应用条目图标即智能体真实图标（同侧栏 iconOf 口径：'<' 开头按 SVG，否则按 emoji 文本） */
function rawIconOf(a: AgentItem): string | null {
  for (const app of apps.value) {
    if (app.agent_code === a.code && app.icon_svg !== null && app.icon_svg !== '') return app.icon_svg
  }
  return null
}
function emojiIconOf(a: AgentItem): string | null {
  const raw = rawIconOf(a)
  return raw !== null && !raw.startsWith('<') ? raw : null
}
function svgIconOf(a: AgentItem): string | null {
  const raw = rawIconOf(a)
  return raw !== null && raw.startsWith('<') ? raw : null
}

function descOf(a: AgentItem): string {
  return a.description?.trim() || c.desc_fallback
}

// ---------- 目录外壳状态 ----------
const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs, filtered } =
  useCatalog<AgentItem>(items, {
    text: (a) => {
      const appNames = apps.value.filter((x) => x.agent_code === a.code).map((x) => x.display_name ?? '')
      return [
        a.name,
        a.code,
        categoryName(a.category_code),
        a.model ?? '',
        a.channel_code ?? '',
        (a.skills ?? []).map((s) => `${s.code} ${s.name}`).join(' '),
        (a.webapps ?? []).map((w) => w.title).join(' '),
        appNames.join(' '),
        a.description ?? '',
      ].join(' ')
    },
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'published', label: c.tab_published },
      { key: 'draft', label: c.tab_draft },
      { key: 'offline', label: c.tab_offline },
    ],
    tabOf: (a) => a.status,
    // 未分类用 'none' 哨兵：'' 在 useCatalog 里恒等于「不过滤」
    filterOf: (a) => a.category_code ?? 'none',
    sorts: [
      { key: 'updated', label: c.sort_updated_desc, cmp: byDateDesc((a) => a.updated_at) },
      { key: 'updated_asc', label: c.sort_updated_asc, cmp: byDateAsc((a) => a.updated_at) },
      { key: 'name', label: c.sort_name_asc, cmp: byNameAsc((a) => a.name) },
      { key: 'version', label: c.sort_version_desc, cmp: (a, b) => b.version - a.version },
    ],
    defaultSort: 'updated',
    storageKey: 'agents',
  })

const filterOptions = computed(() => [
  { value: '', label: c.filter_category_all },
  { value: 'none', label: c.filter_category_none },
  ...categories.value.map((x) => ({ value: x.code, label: x.name })),
])

const meta = computed(() => {
  const published = items.value.filter((a) => a.status === 'published').length
  return c.meta_count.replace('{total}', String(items.value.length)).replace('{published}', String(published))
})

function cardTags(a: AgentItem): CatalogTag[] {
  const out: CatalogTag[] = [{ text: c.tag_version.replace('{n}', String(a.version)), mono: true }]
  const skills = a.skills?.length ?? 0
  if (skills > 0) out.push({ text: c.tag_skills.replace('{n}', String(skills)), tone: 'skill', key: a.code })
  const webapps = a.webapps?.length ?? 0
  if (webapps > 0) out.push({ text: c.tag_webapps.replace('{n}', String(webapps)) })
  if (a.entry_count > 0) out.push({ text: c.tag_apps.replace('{n}', String(a.entry_count)) })
  out.push({ text: a.channel_code ? c.tag_channel.replace('{code}', a.channel_code) : c.tag_channel_default })
  const tools = toolCount(a)
  out.push({ text: c.tag_tools.replace('{on}', String(tools.on)).replace('{total}', String(tools.total)) })
  if (isReadonlyGuard(a)) out.push({ text: c.tag_guard_readonly, tone: 'warn' })
  return out
}

function cardMeta(a: AgentItem): string[] {
  const skills = a.skills?.length ?? 0
  return [
    c.meta_skills.replace('{n}', String(skills)),
    a.entry_count > 0 ? c.meta_apps.replace('{n}', String(a.entry_count)) : c.meta_apps_none,
    fmtDateTime(a.updated_at),
  ]
}

function cardMenu(a: AgentItem): RowMenuItem[] {
  const out: RowMenuItem[] = [
    { key: 'versions', label: c.op_versions },
    { key: 'publish_app', label: c.op_publish_app },
    { key: 'export', label: c.op_export },
  ]
  if (a.status !== 'published') out.push({ key: 'publish', label: c.op_publish })
  if (a.status === 'published' && a.code !== BUILTIN_CODE) out.push({ key: 'offline', label: c.op_offline, danger: true })
  return out
}

/**
 * 右上开关只在「发布」这一即时动作上出现（设计稿 §2-2 规则⑥：开关不弹确认）。
 * 已发布行不给开关——下线需要两段式确认，走 ··· 菜单展开卡片底部确认条（§4-1 帧同为无开关形态）。
 */
function switchTitle(a: AgentItem): string {
  return a.status === 'published' ? '' : c.switch_publish_title
}

function openDetail(a: AgentItem): void {
  void router.push(`/dev/agents/${a.id}`)
}

function openCreate(): void {
  formMode.value = 'create'
  formAgent.value = null
  formDefinition.value = null
  confirmingOfflineId.value = null
  formOpen.value = true
}

/** 编辑：拉最新版本快照预填（definition_json 内容字段全量，共享约定 46） */
async function openEdit(agent: AgentItem): Promise<void> {
  if (editLoadingId.value !== null) return
  editLoadingId.value = agent.id
  confirmingOfflineId.value = null
  try {
    const data = await getAgentVersions(agent.id)
    formMode.value = 'edit'
    formAgent.value = agent
    formDefinition.value = data.items[0]?.definition_json ?? null
    formOpen.value = true
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    editLoadingId.value = null
  }
}

function openVersions(agent: AgentItem): void {
  confirmingOfflineId.value = null
  versionsAgent.value = agent
}

function openPublishApp(agent: AgentItem): void {
  confirmingOfflineId.value = null
  publishAgentFor.value = agent
}

async function onPublish(agent: AgentItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = agent.id
  try {
    await publishAgent(agent.id)
    toast.show(t.page.publish_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    actingId.value = null
  }
}

async function confirmOffline(agent: AgentItem): Promise<void> {
  if (actingId.value !== null) return
  actingId.value = agent.id
  try {
    await offlineAgent(agent.id)
    confirmingOfflineId.value = null
    toast.show(t.page.offline_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    actingId.value = null
  }
}

/** 开关 = 发布（现网即无确认的即时动作）；下线一律走 ··· 菜单展开的确认条 */
function onToggle(agent: AgentItem): void {
  if (agent.status !== 'published') void onPublish(agent)
}

function onCardAction(key: string, agent: AgentItem): void {
  if (key === 'edit') void openEdit(agent)
}

function onCardMenu(key: string, agent: AgentItem): void {
  if (key === 'versions') openVersions(agent)
  else if (key === 'publish_app') openPublishApp(agent)
  else if (key === 'export') void onExport(agent)
  else if (key === 'publish') void onPublish(agent)
  else if (key === 'offline') confirmingOfflineId.value = agent.id
}

/** 标签点击=按 code 检索（同插件页口径） */
function onTag(key: string): void {
  keyword.value = key
}

// 定义包导入/导出（ADK 对照 #129：声明式装配）
const importing = ref(false)
const importFileInput = ref<HTMLInputElement | null>(null)

function triggerImport(): void {
  importFileInput.value?.click()
}

async function onImportFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || importing.value) return
  let manifest: unknown
  try {
    manifest = JSON.parse(await file.text())
  } catch {
    toast.show(t.page.import_file_invalid, 'error')
    return
  }
  importing.value = true
  try {
    const result = await importAgentManifest(manifest)
    toast.show(
      result.mode === 'create' ? t.page.import_success_created : t.page.import_success_updated,
      'success',
    )
    await fetchList()
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    importing.value = false
  }
}

async function onExport(agent: AgentItem): Promise<void> {
  try {
    await exportAgentManifest(agent.id)
    toast.show(t.page.export_success, 'success')
  } catch (e) {
    toast.show(errorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
  void fetchSideData()
})
</script>

<template>
  <CatalogShell
    :title="t.page.title"
    :desc="t.page.subtitle"
    :meta="loaded ? meta : undefined"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-options="filterOptions"
    :filter-label="c.filter_category_all"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.page.loading"
    :error-text="loadErrorCode !== null ? errorText(loadErrorCode) : ''"
    :retry-text="t.page.retry"
    :empty="loaded && filtered.length === 0"
    :empty-text="t.page.empty"
    :total="total"
    v-model:keyword="keyword"
    v-model:tab="tab"
    v-model:filter="filter"
    v-model:sort="sort"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="fetchList"
  >
    <template #actions>
      <button
        v-if="loadErrorCode === null"
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="importing"
        @click="triggerImport"
      >
        {{ t.page.btn_import }}
      </button>
      <input
        ref="importFileInput"
        type="file"
        accept="application/json,.json"
        class="hidden"
        @change="onImportFileChange"
      />
      <button
        v-if="loadErrorCode === null"
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="openCreate"
      >
        {{ t.page.new_button }}
      </button>
    </template>

    <template #cards>
      <CatalogCard
        v-for="a in paged"
        :key="a.id"
        :name="a.name"
        :sub="`${a.code} · ${categoryName(a.category_code)}`"
        :desc="descOf(a)"
        :tags="cardTags(a)"
        :meta="cardMeta(a)"
        :status="a.code === BUILTIN_CODE ? t.page.builtin_badge : statusText(a.status)"
        :status-tone="a.code === BUILTIN_CODE ? 'muted' : statusTone(a.status)"
        :switch-on="a.status === 'published' ? null : false"
        :switch-disabled="actingId !== null"
        :switch-title="switchTitle(a)"
        :actions="[{ key: 'edit', label: c.op_edit, disabled: editLoadingId !== null }]"
        :menu="cardMenu(a)"
        :detail-label="catalogTexts.detail"
        :icon-class="rawIconOf(a) ? undefined : CAT_ICON_CLASS.agent"
        @open="openDetail(a)"
        @toggle="onToggle(a)"
        @action="(k: string) => onCardAction(k, a)"
        @menu="(k: string) => onCardMenu(k, a)"
        @tag="onTag"
      >
        <!-- 图标三态：应用条目 emoji → 应用条目 SVG → 内置智能体图标兜底
             （#icon 插槽一旦提供就会顶掉组件内的兜底，所以兜底也得写在插槽里） -->
        <template #icon>
          <span v-if="emojiIconOf(a)" class="text-[16px] leading-none">{{ emojiIconOf(a) }}</span>
          <SvgIcon v-else-if="svgIconOf(a)" :svg="svgIconOf(a)" :size="16" />
          <svg v-else viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="CAT_ICON.agent" /></svg>
        </template>
        <template #foot>
          <!-- 下线两段式：确认条内联在卡片底部（.cat-confirm），语义与改版前完全一致 -->
          <div v-if="confirmingOfflineId === a.id" class="cat-confirm">
            <span class="flex-1">{{ t.page.offline_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="actingId === a.id"
              @click.stop="confirmOffline(a)"
            >
              {{ t.page.offline_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click.stop="confirmingOfflineId = null"
            >
              {{ t.page.offline_confirm_no }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="border-b border-line text-left text-[12px] text-ink-faint">
            <th class="px-3 py-2 font-medium">{{ t.page.col_name }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_code }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_category }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_status }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_version }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_updated_at }}</th>
            <th class="px-3 py-2 font-medium">{{ t.page.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="agent in paged" :key="agent.id">
            <tr class="border-b border-line align-top">
              <td class="px-3 py-2.5">
                <div class="flex items-center gap-1.5">
                  <span class="font-medium text-ink">{{ agent.name }}</span>
                  <span
                    v-if="agent.code === BUILTIN_CODE"
                    class="rounded-full bg-muted px-1.5 py-px text-[10px] text-ink-faint"
                    :title="t.page.builtin_hint"
                  >
                    {{ t.page.builtin_badge }}
                  </span>
                </div>
                <div class="mt-0.5 text-[11px] text-ink-faint">
                  {{ t.page.entry_count_prefix }}{{ agent.entry_count }}{{ t.page.entry_count_suffix }}
                </div>
              </td>
              <td class="px-3 py-2.5 font-mono text-[12px] text-ink-secondary">{{ agent.code }}</td>
              <td class="px-3 py-2.5 text-ink-secondary">{{ categoryName(agent.category_code) }}</td>
              <td class="px-3 py-2.5">
                <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusClass(agent.status)">
                  {{ statusText(agent.status) }}
                </span>
              </td>
              <td class="px-3 py-2.5 text-ink-secondary">{{ t.page.version_prefix }}{{ agent.version }}</td>
              <td class="px-3 py-2.5 text-[12px] text-ink-faint">{{ fmtDateTime(agent.updated_at) }}</td>
              <td class="px-3 py-2.5">
                <div class="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(agent)"
                  >
                    {{ c.op_detail }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="editLoadingId === agent.id"
                    @click="openEdit(agent)"
                  >
                    {{ t.page.btn_edit }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openVersions(agent)"
                  >
                    {{ t.page.btn_versions }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openPublishApp(agent)"
                  >
                    {{ t.page.btn_publish_app }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onExport(agent)"
                  >
                    {{ t.page.btn_export }}
                  </button>
                  <button
                    v-if="agent.status !== 'published'"
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="actingId === agent.id"
                    @click="onPublish(agent)"
                  >
                    {{ t.page.btn_publish }}
                  </button>
                  <button
                    v-if="agent.status === 'published' && agent.code !== BUILTIN_CODE"
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b] disabled:opacity-50"
                    :disabled="actingId === agent.id"
                    @click="confirmingOfflineId = agent.id"
                  >
                    {{ t.page.btn_offline }}
                  </button>
                </div>
              </td>
            </tr>
            <!-- 下线二次确认行（改版前同款语义，皮肤统一为 .cat-confirm） -->
            <tr v-if="confirmingOfflineId === agent.id" class="border-b border-line">
              <td colspan="7" class="px-3 py-2">
                <div class="cat-confirm">
                  <span class="flex-1">{{ t.page.offline_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                    :disabled="actingId === agent.id"
                    @click="confirmOffline(agent)"
                  >
                    {{ t.page.offline_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingOfflineId = null"
                  >
                    {{ t.page.offline_confirm_no }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>

  <!-- 抽屉：新建/编辑 + 版本历史 + 发布为应用（改版未动版式与校验） -->
  <AgentFormDrawer
    v-if="formOpen"
    :mode="formMode"
    :agent="formAgent"
    :definition="formDefinition"
    :categories="categories"
    @close="formOpen = false"
    @saved="fetchList"
  />
  <AgentVersionsDrawer
    v-if="versionsAgent"
    :agent="versionsAgent"
    @close="versionsAgent = null"
  />
  <AppPublishDrawer
    v-if="publishAgentFor"
    :agent="publishAgentFor"
    @close="publishAgentFor = null"
    @saved="fetchList"
  />
</template>
