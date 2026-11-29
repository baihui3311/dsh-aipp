<script setup lang="ts">
/**
 * 技能管理页（迭代 10，R10-06；PRD §7.2；契约 §7.4 全挂 skill:manage）。
 * 2026-10-16 能力目录改版（设计稿 §5-1）：升级为目录外壳标准页——卡片墙（默认，43 条正是分页
 * 最吃紧的一页）+ 表格（可切，九列一列不减）+ 搜索/状态页签/来源下拉/排序/TablePager；
 * 整页详情见 SkillDetailView（/dev/skills/:code），只读抽屉 SkillDetailDrawer 原样保留不改。
 * 原能力一项不减：上传流、启停、审核通过/驳回（含 scripts 强制人工确认）、删除二次确认、40301 错误面板。
 * 承载位置变化而语义不变：审核确认条从「行下」搬到「卡下 #foot」，文案与审计口径一字不改。
 * 分页口径变化：外壳的过滤/排序/分页统一在客户端（useCatalog），故首接口一次取全量
 * （后端 size 上限 100 → 循环取完即停），不再把关键词/状态/来源透传给服务端做二次过滤。
 * 页面文案全部来自 components/skill/texts.json（JSON 豁免硬编码扫描同 kb 先例）。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { deleteSkill, disableSkill, enableSkill, listSkills, reviewSkill } from '../api/skill'
import CatalogCard, {
  type CatalogAction,
  type CatalogTag,
  type CatalogTone,
} from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { skillErrorText, skillTexts, skillToastText } from '../components/skill/skillShared'
import SkillUploadCard from '../components/skill/SkillUploadCard.vue'
import { byDateAsc, byDateDesc, byNameAsc, useCatalog, type CatalogOptionDef } from '../composables/useCatalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import type { SkillItem, SkillSource } from '../types'

/**
 * 列表行的本地视图模型：卡片描述槽要 SKILL.md 的 description，但 GET /skills 的 `_row_out`
 * 至今不透出该字段（详情接口才有），types/index.ts 本任务禁改，故页面侧交集可选消费——
 * 非字符串即视为「未透出」，描述槽出提示串，不拿别的字段硬凑。
 * （bound_agents 已在 SkillItem 落定，不再在此重复声明。）
 */
type SkillRow = SkillItem & {
  description?: string | null
}

/** 后端 GET /skills 的 size 上限（契约 §7.4 le=100）；循环取全量的兜底页数上限 */
const LIST_SIZE = 100
const LIST_MAX_PAGES = 20

const toast = useToast()
const router = useRouter()
const t = skillTexts
const c = t.catalog

const items = ref<SkillRow[]>([])
const loading = ref(false)
const loadErrorCode = ref<number | null>(null)

/** 上传卡开合（入口在 #actions，卡体渲染在 #under-bar） */
const uploadOpen = ref(false)
/** 启停进行中的行 id（切换期间整页开关禁用，同插件页口径） */
const togglingId = ref<number | null>(null)

/** 删除二次确认进行中的行 id */
const confirmingDeleteId = ref<number | null>(null)
const deleting = ref(false)
/** 审核确认条（action=approve 仅含 scripts 包强制；action=reject 一律二次确认） */
const confirmingReview = ref<{ id: number; action: 'approve' | 'reject' } | null>(null)
const reviewing = ref(false)

async function fetchList(): Promise<void> {
  loading.value = true
  try {
    const acc: SkillRow[] = []
    for (let p = 1; p <= LIST_MAX_PAGES; p += 1) {
      const res = await listSkills({ page: p, size: LIST_SIZE })
      acc.push(...(res.items as SkillRow[]))
      if (res.items.length === 0 || acc.length >= res.total) break
    }
    items.value = acc
    loadErrorCode.value = null
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

function sourceText(source: SkillSource): string {
  const map = {
    upload: t.list.source_upload,
    dialog: t.list.source_dialog,
    market: t.list.source_market,
    suite: t.list.source_suite,
  }
  return map[source]
}

function reviewText(row: SkillItem): string {
  const map = {
    pending: t.list.review_pending,
    approved: t.list.review_approved,
    rejected: t.list.review_rejected,
  }
  return map[row.review_status]
}

/**
 * 状态归类（页签 / 卡右上状态位 / meta 计数三处共用同一函数）：
 * 审核语义优先于启用语义——待审核与已驳回的行必然停用，若按 status 归类会把它们混进「已停用」，
 * 待审核页签的高频动作（通过/驳回）就找不到落点了。
 */
function stateKey(row: SkillItem): 'enabled' | 'pending' | 'disabled' | 'rejected' {
  if (row.review_status === 'pending') return 'pending'
  if (row.review_status === 'rejected') return 'rejected'
  return row.status === 'enabled' ? 'enabled' : 'disabled'
}

function stateText(row: SkillItem): string {
  const k = stateKey(row)
  if (k === 'enabled') return t.list.status_enabled
  if (k === 'pending') return t.list.review_pending
  if (k === 'rejected') return t.list.review_rejected
  return t.list.status_disabled
}

function stateTone(row: SkillItem): CatalogTone {
  const k = stateKey(row)
  if (k === 'enabled') return 'ok'
  if (k === 'pending') return 'warn'
  if (k === 'rejected') return 'err'
  return 'muted'
}

// ---------- 目录外壳状态 ----------
const { keyword, tab, filter, sort, view, page, size, sizes, paged, total, tabCounts, sortDefs, tabs } =
  useCatalog<SkillRow>(items, {
    text: (s) => `${s.name} ${s.code} ${s.version} ${s.triggers.join(' ')}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'enabled', label: c.tab_enabled },
      { key: 'pending', label: c.tab_pending },
      { key: 'disabled', label: c.tab_disabled },
      { key: 'rejected', label: c.tab_rejected },
    ],
    tabOf: (s) => stateKey(s),
    filterOf: (s) => s.source,
    sorts: [
      { key: 'updated_desc', label: c.sort_updated_desc, cmp: byDateDesc((s) => s.updated_at) },
      { key: 'updated_asc', label: c.sort_updated_asc, cmp: byDateAsc((s) => s.updated_at) },
      { key: 'name', label: c.sort_name_asc, cmp: byNameAsc((s) => s.name) },
    ],
    defaultSort: 'updated_desc',
    defaultSize: 12,
    storageKey: 'skills',
  })

const filterOptions: CatalogOptionDef[] = [
  { value: '', label: c.filter_source_all },
  { value: 'upload', label: c.filter_source_upload },
  { value: 'dialog', label: c.filter_source_dialog },
  { value: 'market', label: c.filter_source_market },
  { value: 'suite', label: c.filter_source_suite },
]

const meta = computed(() => {
  let enabled = 0
  let pending = 0
  for (const s of items.value) {
    const k = stateKey(s)
    if (k === 'enabled') enabled += 1
    else if (k === 'pending') pending += 1
  }
  return c.meta_count
    .replace('{enabled}', String(enabled))
    .replace('{pending}', String(pending))
    .replace('{total}', String(items.value.length))
})

const emptyText = computed(() => (items.value.length === 0 ? t.list.empty : c.empty_filtered))

/**
 * 卡片槽位（§5-1）：43 个技能里 42 个 name===code，故名称槽恒放 code、
 * 副行只在两者不同时才放中文显示名——同一个字符串不画两遍。
 */
function cardName(row: SkillRow): string {
  return row.code
}
function cardSub(row: SkillRow): string | undefined {
  return row.name === row.code ? undefined : row.name
}
function cardDesc(row: SkillRow): string {
  const d = typeof row.description === 'string' ? row.description.trim() : ''
  return d === '' ? c.desc_missing : d
}
function cardTags(row: SkillRow): CatalogTag[] {
  const out: CatalogTag[] = [
    // key=code：点标签即把 code 写进搜索框（§2-1「可点即筛选」）
    { text: `@${row.code}`, key: row.code, tone: 'skill', mono: true },
    { text: sourceText(row.source) },
    { text: `v${row.version}`, mono: true },
  ]
  // 含脚本是审核动作的前置事实，优先级高于触发词数（卡面标签恒 ≤4）
  if (row.has_scripts) out.unshift({ text: t.list.has_scripts_badge, tone: 'err' })
  else if (row.triggers.length > 0) out.push({ text: c.tag_triggers.replace('{n}', String(row.triggers.length)) })
  return out
}
function cardMeta(row: SkillRow): string[] {
  const out: string[] = []
  const n = row.bound_agents
  if (typeof n === 'number') out.push(n > 0 ? c.meta_bound.replace('{n}', String(n)) : c.meta_unbound)
  if (row.updated_at) out.push(fmtDateTime(row.updated_at))
  return out
}

/** 开关只在「已通过」行出现：待审核/已驳回行点启用必撞服务端 40001（enable 前置 approved） */
function cardSwitchOn(row: SkillRow): boolean | null {
  return row.review_status === 'approved' ? row.status === 'enabled' : null
}

function cardActions(row: SkillRow): CatalogAction[] {
  if (row.review_status !== 'pending') return []
  return [
    { key: 'approve', label: t.list.op_approve },
    { key: 'reject', label: t.list.op_reject },
  ]
}

function onTag(key: string): void {
  keyword.value = key
}

function onCardMenu(key: string, row: SkillRow): void {
  if (key === 'delete') askDelete(row)
}

function onCardAction(key: string, row: SkillRow): void {
  if (key === 'approve') askApprove(row)
  else if (key === 'reject') askReject(row)
}

function openDetail(row: SkillItem): void {
  void router.push(`/dev/skills/${encodeURIComponent(row.code)}`)
}

// ---------- 审核（含 scripts 包「通过」强制人工确认条，拍板⑧） ----------
function askApprove(row: SkillItem): void {
  confirmingDeleteId.value = null
  if (row.has_scripts) {
    confirmingReview.value = { id: row.id, action: 'approve' }
    return
  }
  void doReview(row.id, 'approve')
}

function askReject(row: SkillItem): void {
  confirmingDeleteId.value = null
  confirmingReview.value = { id: row.id, action: 'reject' }
}

async function doReview(id: number, action: 'approve' | 'reject'): Promise<void> {
  if (reviewing.value) return
  reviewing.value = true
  try {
    await reviewSkill(id, { action })
    confirmingReview.value = null
    toast.show(action === 'approve' ? t.list.review_approve_success : t.list.review_reject_success, 'success')
    void fetchList()
  } catch (e) {
    toast.show(skillToastText(e), 'error')
  } finally {
    reviewing.value = false
  }
}

// ---------- 启停（enable 前置 review_status='approved'，违反 40001 → toast 服务端明细） ----------
async function onToggle(row: SkillItem): Promise<void> {
  if (togglingId.value !== null) return
  togglingId.value = row.id
  try {
    if (row.status === 'enabled') {
      await disableSkill(row.id)
      toast.show(t.list.disable_success, 'success')
    } else {
      await enableSkill(row.id)
      toast.show(t.list.enable_success, 'success')
    }
    void fetchList()
  } catch (e) {
    toast.show(skillToastText(e), 'error')
  } finally {
    togglingId.value = null
  }
}

// ---------- 删除（二次确认内嵌卡下/行下；40902 绑定中 → toast 服务端明细，按 code 分支） ----------
function askDelete(row: SkillItem): void {
  confirmingReview.value = null
  confirmingDeleteId.value = row.id
}

async function confirmDelete(row: SkillItem): Promise<void> {
  if (deleting.value) return
  deleting.value = true
  try {
    await deleteSkill(row.id)
    confirmingDeleteId.value = null
    toast.show(t.list.delete_success, 'success')
    void fetchList()
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.CONFLICT_RELATED) {
      toast.show(e.message, 'error')
    } else {
      toast.show(skillToastText(e), 'error')
    }
  } finally {
    deleting.value = false
  }
}

function onUploaded(): void {
  void fetchList()
}

onMounted(() => {
  // 加载失败由 loadErrorCode 驱动错误面板（含 40301 越权直达），无需 toast
  void fetchList()
})
</script>

<template>
  <CatalogShell
    :title="t.list.title"
    :desc="t.list.subtitle"
    :meta="meta"
    :search-placeholder="c.search_placeholder"
    :tabs="tabs"
    :tab-counts="tabCounts"
    :filter-label="c.filter_label"
    :filter-options="filterOptions"
    :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
    :loading="loading"
    :loading-text="t.common.loading"
    :error-text="loadErrorCode !== null ? skillErrorText(loadErrorCode) : ''"
    :retry-text="t.common.retry"
    :empty="paged.length === 0"
    :empty-text="emptyText"
    :total="total"
    :sizes="sizes"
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
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="uploadOpen = !uploadOpen"
      >
        {{ t.list.upload_button }}
      </button>
    </template>

    <!-- 上传流卡（zip 选择→解析结果卡→扫描报告卡→[含 scripts 强制]人工确认→安装） -->
    <template #under-bar>
      <SkillUploadCard v-if="uploadOpen" @installed="onUploaded" @close="uploadOpen = false" />
    </template>

    <template #cards>
      <CatalogCard
        v-for="row in paged"
        :key="row.id"
        :name="cardName(row)"
        :sub="cardSub(row)"
        :desc="cardDesc(row)"
        :icon-path="CAT_ICON.skill"
        :icon-class="CAT_ICON_CLASS.skill"
        :tags="cardTags(row)"
        :meta="cardMeta(row)"
        :status="stateText(row)"
        :status-tone="stateTone(row)"
        :switch-on="cardSwitchOn(row)"
        :switch-disabled="togglingId !== null"
        :switch-title="row.status === 'enabled' ? t.list.op_disable : t.list.op_enable"
        :actions="cardActions(row)"
        :menu="[{ key: 'delete', label: c.op_delete_menu, danger: true }]"
        :detail-label="catalogTexts.detail"
        @open="openDetail(row)"
        @toggle="onToggle(row)"
        @action="(k: string) => onCardAction(k, row)"
        @menu="(k: string) => onCardMenu(k, row)"
        @tag="onTag"
      >
        <!-- 审核/删除确认条：语义与改版前完全一致，只是承载位置从行下变卡下 -->
        <template v-if="confirmingReview?.id === row.id" #foot>
          <div
            class="cat-confirm mt-1"
            :class="
              confirmingReview.action === 'approve'
                ? 'border-[#f4d06f] bg-[#fffaeb] text-[#b25e09]'
                : ''
            "
          >
            <span class="flex-1">
              {{ confirmingReview.action === 'approve' ? t.list.approve_scripts_confirm : t.list.reject_confirm_text }}
            </span>
            <button
              type="button"
              class="rounded-control px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :class="confirmingReview.action === 'approve' ? 'bg-[#12805c]' : 'bg-[#c0342b]'"
              :disabled="reviewing"
              @click.stop="doReview(row.id, confirmingReview!.action)"
            >
              {{ confirmingReview.action === 'approve' ? t.list.approve_confirm_yes : t.list.reject_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click.stop="confirmingReview = null"
            >
              {{ t.common.cancel }}
            </button>
          </div>
        </template>
        <template v-else-if="confirmingDeleteId === row.id" #foot>
          <div class="cat-confirm mt-1">
            <span class="flex-1">{{ t.list.delete_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
              :disabled="deleting"
              @click.stop="confirmDelete(row)"
            >
              {{ deleting ? t.list.deleting : t.list.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click.stop="confirmingDeleteId = null"
            >
              {{ t.common.cancel }}
            </button>
          </div>
        </template>
      </CatalogCard>
    </template>

    <!-- 表格视图：改版前九列一列不减（含启用状态与审核状态两列） -->
    <template #table>
      <table class="tbl w-full border-collapse text-[13px]">
        <thead>
          <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_name }}</th>
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_code }}</th>
            <th class="w-20 px-4 py-2.5 font-medium">{{ t.list.col_version }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_source }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_review }}</th>
            <th class="w-24 px-4 py-2.5 font-medium">{{ t.list.col_status }}</th>
            <th class="px-4 py-2.5 font-medium">{{ t.list.col_triggers }}</th>
            <th class="w-44 px-4 py-2.5 font-medium">{{ t.list.col_updated }}</th>
            <th class="w-56 px-4 py-2.5 font-medium">{{ t.list.col_actions }}</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="row in paged" :key="row.id">
            <tr class="border-t border-line">
              <td class="px-4 py-2.5">
                <span class="font-medium text-ink">{{ row.name }}</span>
                <span
                  v-if="row.has_scripts"
                  class="ml-1.5 rounded-full bg-[#fffaeb] px-2 py-0.5 text-[11px] font-medium text-[#b25e09]"
                >
                  {{ t.list.has_scripts_badge }}
                </span>
              </td>
              <td class="px-4 py-2.5 text-ink-secondary">{{ row.code }}</td>
              <td class="px-4 py-2.5 text-ink">{{ row.version }}</td>
              <td class="px-4 py-2.5 text-ink-secondary">{{ sourceText(row.source) }}</td>
              <td class="px-4 py-2.5">
                <span
                  class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                  :class="
                    row.review_status === 'approved'
                      ? 'bg-[#ecfdf3] text-[#12805c]'
                      : row.review_status === 'pending'
                        ? 'bg-[#fffaeb] text-[#b25e09]'
                        : 'bg-[#fef2f2] text-[#c0342b]'
                  "
                >
                  {{ reviewText(row) }}
                </span>
              </td>
              <td class="px-4 py-2.5">
                <span
                  class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                  :class="row.status === 'enabled' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-muted text-ink-faint'"
                >
                  {{ row.status === 'enabled' ? t.list.status_enabled : t.list.status_disabled }}
                </span>
              </td>
              <td class="max-w-[180px] truncate px-4 py-2.5 text-ink-secondary">
                {{ row.triggers.length > 0 ? row.triggers.join('、') : t.common.none }}
              </td>
              <td class="whitespace-nowrap px-4 py-2.5 text-[12px] text-ink-secondary">
                {{ row.updated_at ? fmtDateTime(row.updated_at) : '—' }}
              </td>
              <td class="px-4 py-2.5">
                <div class="flex items-center gap-1">
                  <template v-if="row.review_status === 'pending'">
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#12805c]"
                      @click="askApprove(row)"
                    >
                      {{ t.list.op_approve }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                      @click="askReject(row)"
                    >
                      {{ t.list.op_reject }}
                    </button>
                  </template>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="onToggle(row)"
                  >
                    {{ row.status === 'enabled' ? t.list.op_disable : t.list.op_enable }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                    @click="askDelete(row)"
                  >
                    {{ t.list.op_delete }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="openDetail(row)"
                  >
                    {{ t.list.op_detail }}
                  </button>
                </div>
              </td>
            </tr>

            <!-- 审核确认条（含 scripts 包「通过」强制人工确认；驳回一律二次确认） -->
            <tr v-if="confirmingReview?.id === row.id" class="border-t border-line">
              <td colspan="9" class="px-4 py-2">
                <div
                  class="flex items-center gap-3 rounded-control border px-3 py-2"
                  :class="
                    confirmingReview.action === 'approve'
                      ? 'border-[#f4d06f] bg-[#fffaeb]'
                      : 'border-[#f5c2c7] bg-[#fef2f2]'
                  "
                >
                  <span
                    class="flex-1 text-[12px]"
                    :class="confirmingReview.action === 'approve' ? 'text-[#b25e09]' : 'text-[#c0342b]'"
                  >
                    {{
                      confirmingReview.action === 'approve'
                        ? t.list.approve_scripts_confirm
                        : t.list.reject_confirm_text
                    }}
                  </span>
                  <button
                    type="button"
                    class="rounded-control px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :class="confirmingReview.action === 'approve' ? 'bg-[#12805c]' : 'bg-[#c0342b]'"
                    :disabled="reviewing"
                    @click="doReview(row.id, confirmingReview!.action)"
                  >
                    {{
                      confirmingReview.action === 'approve' ? t.list.approve_confirm_yes : t.list.reject_confirm_yes
                    }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingReview = null"
                  >
                    {{ t.common.cancel }}
                  </button>
                </div>
              </td>
            </tr>

            <!-- 删除二次确认（绑定中删除被 40902 拒绝时 toast 服务端明细） -->
            <tr v-if="confirmingDeleteId === row.id" class="border-t border-line">
              <td colspan="9" class="px-4 py-2">
                <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                  <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.list.delete_confirm_text }}</span>
                  <button
                    type="button"
                    class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
                    :disabled="deleting"
                    @click="confirmDelete(row)"
                  >
                    {{ deleting ? t.list.deleting : t.list.delete_confirm_yes }}
                  </button>
                  <button
                    type="button"
                    class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                    @click="confirmingDeleteId = null"
                  >
                    {{ t.common.cancel }}
                  </button>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </template>
  </CatalogShell>
</template>
