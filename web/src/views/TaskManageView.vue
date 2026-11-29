<script setup lang="ts">
/**
 * 调度任务列表页（迭代 6，路由 /dev/cron 静态路由仅登录校验；PRD 5.4）。
 * 2026-10-16 能力目录改版（设计稿 §3-1）：换成 CatalogShell + CatalogCard 标准目录页——
 * 卡片墙（默认）+ 表格（可切，同一份数据）+ 搜索 / 状态页签 / 类型筛选 / 排序 / TablePager
 * （现网这四项全无），整页只读详情见 CronDetailView。
 * 原能力一项不减：抽屉表单与校验文案、启停（第 21 个 40001 上限 toast）、立即运行二次确认 +
 * 行内轮询终态 toast（40903 按 code+场景固定文案）、历史、删除二次确认（运行历史保留）、
 * 首接口 40301 越权错误面板、限流重试。
 * 操作分层（§1 定稿）：卡上只留「立即运行」+ ···（编辑/历史/删除）；确认语义与文案未动，
 * 只是承载位置从「行下」变成「卡下」（#foot 插槽），表格视图仍走行下。
 * 文案全部来自 components/task/texts.json（UI 框架层常量）。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { deleteTask, listTaskRuns, listTasks, runTask, toggleTask } from '../api/task'
import CatalogCard, { type CatalogTag } from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import { useCatalog, byDateDesc, type CatalogOptionDef } from '../composables/useCatalog'
import { useCatalogStore } from '../stores/catalog'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import { runStatusText, scheduleText, taskErrorText } from '../components/task/taskShared'
import texts from '../components/task/texts.json'
import TaskFormDrawer from '../components/task/TaskFormDrawer.vue'
import type { RowMenuItem } from '../components/common/RowMenu.vue'
import type { TaskItem, TaskListOut } from '../types'

const router = useRouter()
const catalog = useCatalogStore()
const toast = useToast()
const t = texts
const c = t.catalog

const items = ref<TaskItem[]>([])
const enabledCount = ref(0)
const maxEnabled = ref(20)
const loading = ref(false)
const loaded = ref(false)
const loadErrorCode = ref<number | null>(null)

// 抽屉态
const drawerOpen = ref(false)
const drawerMode = ref<'create' | 'edit'>('create')
const editingTask = ref<TaskItem | null>(null)

// 行内/卡内操作态
const confirmingRunId = ref<number | null>(null)
const confirmingDeleteId = ref<number | null>(null)
const deletingId = ref<number | null>(null)
const togglingId = ref<number | null>(null)
/** 立即运行进行中的任务 → run_id（行内 loading + 轮询终态） */
const runningMap = ref<Record<number, number>>({})

const POLL_INTERVAL_MS = 1500
const POLL_MAX_TIMES = 60
const pollTimers = new Set<number>()

function applyList(data: TaskListOut): void {
  items.value = data.items
  enabledCount.value = data.enabled_count
  maxEnabled.value = data.max_enabled
}

async function fetchList(): Promise<void> {
  loading.value = true
  loadErrorCode.value = null
  try {
    applyList(await listTasks())
    loaded.value = true
  } catch (e) {
    loadErrorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

// ---------- 启停开关 ----------
async function onToggle(task: TaskItem): Promise<void> {
  if (togglingId.value !== null) return
  const target = !task.enabled
  togglingId.value = task.id
  try {
    await toggleTask(task.id, target)
    toast.show(target ? t.page.toggle_success_enabled : t.page.toggle_success_disabled, 'success')
    await fetchList()
  } catch (e) {
    // 40001 上限场景（第 21 个启用任务）：按契约固定文案；其余按 code 分支
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST && target) {
      toast.show(t.page.limit_toast, 'error')
    } else {
      toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
    await fetchList().catch(() => {})
  } finally {
    togglingId.value = null
  }
}

// ---------- 立即运行（二次确认 → 行内 loading → 轮询终态 toast） ----------
async function confirmRun(task: TaskItem): Promise<void> {
  confirmingRunId.value = null
  try {
    const started = await runTask(task.id)
    runningMap.value = { ...runningMap.value, [task.id]: started.run_id }
    pollRun(task.id, started.run_id, 0)
  } catch (e) {
    // 40903 同 code 不同 message：前端按 code+场景固定文案（任务分解-迭代6 §7.1）
    toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

function pollRun(taskId: number, runId: number, count: number): void {
  const timer = window.setTimeout(() => {
    pollTimers.delete(timer)
    void (async () => {
      try {
        const page = await listTaskRuns(taskId, 1, 5)
        const run = page.items.find((r) => r.id === runId)
        if (run && run.status !== 'running') {
          finishRun(taskId, run.status)
          return
        }
      } catch {
        // 轮询失败不打断：继续到上限后静默收尾
      }
      if (count + 1 >= POLL_MAX_TIMES) {
        finishRun(taskId, null)
        return
      }
      pollRun(taskId, runId, count + 1)
    })()
  }, POLL_INTERVAL_MS)
  pollTimers.add(timer)
}

function finishRun(taskId: number, status: string | null): void {
  const next = { ...runningMap.value }
  delete next[taskId]
  runningMap.value = next
  if (status === 'success') toast.show(t.page.run_success, 'success')
  else if (status === 'error') toast.show(t.page.run_failed, 'error')
  else if (status === 'timeout') toast.show(t.page.run_timeout, 'error')
  void fetchList().catch(() => {})
}

// ---------- 删除（二次确认；运行历史保留，D6-16） ----------
async function confirmDelete(task: TaskItem): Promise<void> {
  if (deletingId.value !== null) return
  deletingId.value = task.id
  try {
    await deleteTask(task.id)
    confirmingDeleteId.value = null
    toast.show(t.page.delete_success, 'success')
    await fetchList()
  } catch (e) {
    toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    deletingId.value = null
  }
}

// ---------- 编辑/历史 ----------
function openCreate(): void {
  drawerMode.value = 'create'
  editingTask.value = null
  confirmingRunId.value = null
  confirmingDeleteId.value = null
  drawerOpen.value = true
}

function openEdit(task: TaskItem): void {
  drawerMode.value = 'edit'
  editingTask.value = task
  confirmingRunId.value = null
  confirmingDeleteId.value = null
  drawerOpen.value = true
}

function goRuns(task: TaskItem): void {
  router.push(`/dev/cron/${task.id}/runs`)
}

function openDetail(task: TaskItem): void {
  confirmingRunId.value = null
  confirmingDeleteId.value = null
  void router.push(`/dev/cron/${task.id}`)
}

// ---------- 展示辅助 ----------
function lastRunBadgeClass(status: string): string {
  switch (status) {
    case 'success':
      return 'bg-[#ecfdf3] text-[#12805c]'
    case 'error':
      return 'bg-[#fef2f2] text-[#c0342b]'
    case 'timeout':
      return 'bg-[#fffbeb] text-[#b25e09]'
    case 'running':
      return 'bg-primary-light text-primary'
    default:
      return 'bg-muted text-ink-faint'
  }
}

function kindBadge(task: TaskItem): CatalogTag {
  return task.kind === 'collect'
    ? { text: t.page.kind_collect_badge, tone: 'info' }
    : { text: t.page.kind_chat_badge, tone: 'muted' }
}

/** 副行=目标应用（服务端 app_display_name 已按 entry→agent→webapp 回落装配） */
function targetName(task: TaskItem): string {
  return task.app_display_name ?? task.agent_code ?? c.card_sub_none
}

/** 描述=执行提示词首行（§3-1：现网列表完全不显示提示词，这是新增可见信息）；采集任务无提示词改述采集目标 */
function cardDesc(task: TaskItem): string {
  const line = (task.input_text ?? '')
    .split('\n')
    .map((l) => l.trim())
    .find((l) => l !== '')
  if (line) return line
  if (task.kind === 'collect') {
    return c.desc_collect.replace('{file}', task.collect_file ?? c.collect_file_default)
  }
  return c.desc_none
}

function cardTags(task: TaskItem): CatalogTag[] {
  return [kindBadge(task), { text: scheduleText(task.schedule_type, task.schedule_json), mono: true }]
}

function cardMeta(task: TaskItem): string[] {
  const next =
    task.enabled && task.next_run_at
      ? c.meta_next_run.replace('{time}', fmtDateTime(task.next_run_at))
      : c.meta_next_run_none
  const last = task.last_run ? c.meta_last_run.replace('{status}', runStatusText(task.last_run.status)) : c.meta_last_run_none
  return [next, last]
}

/** 右上状态位：owner_disabled 徽标进状态位（§3-1「创建者已停用，自动关闭」） */
function cardStatus(task: TaskItem): { text: string; tone: CatalogTag['tone'] } {
  if (task.disabled_reason === 'owner_disabled') {
    return { text: t.page.owner_disabled_badge, tone: 'err' }
  }
  return {
    text: task.enabled ? c.status_enabled : c.status_disabled,
    tone: task.enabled ? 'ok' : 'muted',
  }
}

const cardMenu: RowMenuItem[] = [
  { key: 'edit', label: c.menu_edit },
  { key: 'runs', label: c.menu_runs },
  { key: 'delete', label: c.menu_delete, danger: true },
]

function onCardMenu(key: string, task: TaskItem): void {
  if (key === 'edit') openEdit(task)
  else if (key === 'runs') goRuns(task)
  else if (key === 'delete') confirmingDeleteId.value = task.id
}

// ---------- 目录外壳状态（搜索/页签/类型/排序/视图/分页一处收口） ----------
/** 下次运行排序哨兵：停用与未排期一律沉底 */
const NEXT_RUN_FAR = '9999-12-31T23:59:59Z'
function nextRunKey(task: TaskItem): string {
  return task.enabled && task.next_run_at ? task.next_run_at : NEXT_RUN_FAR
}

const { keyword, tab, filter, sort, view, page, size, paged, total, tabCounts, sortDefs, tabs } = useCatalog<TaskItem>(
  items,
  {
    text: (task) =>
      `${task.name} ${task.input_text ?? ''} ${task.app_display_name ?? ''} ${task.agent_code ?? ''} ${task.collect_file ?? ''}`,
    tabs: [
      { key: '', label: c.tab_all },
      { key: 'enabled', label: c.tab_enabled },
      { key: 'disabled', label: c.tab_disabled },
      { key: 'failed', label: c.tab_failed },
    ],
    // 一个任务只归一个页签（计数相加恒等于「全部」）：失败优先，避免最近失败的启用任务被埋
    tabOf: (task) => {
      const s = task.last_run?.status
      if (s === 'error' || s === 'timeout') return 'failed'
      return task.enabled ? 'enabled' : 'disabled'
    },
    filterOf: (task) => task.kind,
    sorts: [
      { key: 'next', label: c.sort_next_run, cmp: (a, b) => nextRunKey(a).localeCompare(nextRunKey(b)) },
      { key: 'updated', label: c.sort_updated, cmp: byDateDesc((task) => task.updated_at) },
    ],
    defaultSort: 'next',
    defaultView: 'card',
    storageKey: 'tasks',
  },
)

const filterOptions = computed<CatalogOptionDef[]>(() => [
  { value: '', label: c.filter_type_all },
  { value: 'chat', label: c.filter_type_chat },
  { value: 'collect', label: c.filter_type_collect },
])

const meta = computed(() =>
  loaded.value
    ? c.meta_count.replace('{enabled}', String(enabledCount.value)).replace('{max}', String(maxEnabled.value)).replace('{total}', String(items.value.length))
    : '',
)

const emptyText = computed(() => (items.value.length === 0 ? t.page.empty : c.empty_filtered))

onMounted(() => {
  void fetchList()
  // 任务表单应用下拉数据（catalog 可见 published 条目；已缓存则零请求）
  catalog.fetchCatalog().catch(() => {})
})

onBeforeUnmount(() => {
  pollTimers.forEach((timer) => window.clearTimeout(timer))
  pollTimers.clear()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden">
    <CatalogShell
      :title="t.page.title"
      :desc="t.page.subtitle"
      :meta="meta"
      :search-placeholder="c.search_placeholder"
      :tabs="tabs"
      :tab-counts="tabCounts"
      :filter-options="filterOptions"
      :filter-label="c.filter_type_all"
      :sort-options="sortDefs.map((s) => ({ value: s.key, label: s.label }))"
      :loading="loading"
      :loading-text="t.page.loading"
      :error-text="loadErrorCode !== null ? taskErrorText(loadErrorCode) : ''"
      :retry-text="t.page.retry"
      :empty="paged.length === 0"
      :empty-text="emptyText"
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
          class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
          @click="openCreate"
        >
          {{ t.page.new_button }}
        </button>
      </template>

      <!-- 卡片墙（默认视图）：图标=类型 / 名称=任务名 / 副行=目标应用 / 描述=提示词首行 / 标签=类型+调度 / meta=下次运行·最近结果 / 右上=启用开关 -->
      <template #cards>
        <CatalogCard
          v-for="task in paged"
          :key="task.id"
          :name="task.name"
          :sub="targetName(task)"
          :desc="cardDesc(task)"
          :icon-path="task.kind === 'collect' ? CAT_ICON.task : CAT_ICON.agent"
          :icon-class="task.kind === 'collect' ? CAT_ICON_CLASS.task : CAT_ICON_CLASS.agent"
          :tags="cardTags(task)"
          :meta="cardMeta(task)"
          :status="cardStatus(task).text"
          :status-tone="cardStatus(task).tone"
          :switch-on="task.enabled"
          :switch-disabled="togglingId !== null"
          :switch-title="task.enabled ? c.op_disable : c.op_enable"
          :actions="[
            {
              key: 'run',
              label: runningMap[task.id] !== undefined ? t.page.running : t.page.btn_run,
              disabled: runningMap[task.id] !== undefined,
            },
          ]"
          :menu="cardMenu"
          :detail-label="catalogTexts.detail"
          @open="openDetail(task)"
          @toggle="onToggle(task)"
          @action="confirmingRunId = task.id"
          @menu="(k: string) => onCardMenu(k, task)"
        >
          <!-- 立即运行确认条（文案与语义同改版前，仅承载位置从行下→卡下） -->
          <div
            v-if="confirmingRunId === task.id"
            class="mt-2 flex flex-wrap items-center gap-2 rounded-control border border-[#fde68a] bg-[#fffbeb] px-3 py-2 text-[12px] text-[#b25e09]"
            @click.stop
          >
            <span class="flex-1">{{ t.page.run_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white hover:bg-primary-hover"
              @click="confirmRun(task)"
            >
              {{ t.page.run_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirmingRunId = null"
            >
              {{ t.page.run_confirm_no }}
            </button>
          </div>
          <!-- 删除确认条（危险动作统一内联确认条，§1 定稿） -->
          <div v-else-if="confirmingDeleteId === task.id" class="cat-confirm mt-2" @click.stop>
            <span class="flex-1">{{ t.page.delete_confirm_text }}</span>
            <button
              type="button"
              class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
              :disabled="deletingId === task.id"
              @click="confirmDelete(task)"
            >
              {{ deletingId === task.id ? t.page.deleting : t.page.delete_confirm_yes }}
            </button>
            <button
              type="button"
              class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
              @click="confirmingDeleteId = null"
            >
              {{ t.page.delete_confirm_no }}
            </button>
          </div>
        </CatalogCard>
      </template>

      <!-- 表格视图：改版前那张表整体搬进来，七列一列不减，确认条仍并行下 -->
      <template #table>
        <table class="tbl w-full border-collapse text-[13px]">
          <thead>
            <tr class="border-b border-line text-left text-[12px] text-ink-faint">
              <th class="px-3 py-2 font-medium">{{ t.page.col_name }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_app }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_schedule }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_enabled }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_next_run }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_last_run }}</th>
              <th class="px-3 py-2 font-medium">{{ t.page.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="task in paged" :key="task.id">
              <tr class="border-b border-line align-top">
                <td class="px-3 py-2.5">
                  <button
                    type="button"
                    class="font-medium text-ink hover:text-primary"
                    @click="openDetail(task)"
                  >
                    {{ task.name }}
                  </button>
                  <span
                    v-if="task.disabled_reason === 'owner_disabled'"
                    class="mt-1 inline-block rounded-full bg-[#fef2f2] px-2 py-0.5 text-[11px] text-[#c0342b]"
                  >
                    {{ t.page.owner_disabled_badge }}
                  </span>
                </td>
                <td class="px-3 py-2.5 text-ink-secondary">
                  <span
                    class="mr-1.5 inline-block rounded-full px-2 py-0.5 text-[11px] font-medium"
                    :class="task.kind === 'collect' ? 'bg-primary-light text-primary' : 'bg-muted text-ink-faint'"
                  >{{ task.kind === 'collect' ? t.page.kind_collect_badge : t.page.kind_chat_badge }}</span>
                  {{ task.app_display_name ?? task.agent_code ?? '—' }}
                </td>
                <td class="px-3 py-2.5 text-ink-secondary">{{ scheduleText(task.schedule_type, task.schedule_json) }}</td>
                <td class="px-3 py-2.5">
                  <button
                    type="button"
                    role="switch"
                    :aria-checked="task.enabled"
                    class="relative h-5 w-9 rounded-full transition-colors disabled:opacity-50"
                    :class="task.enabled ? 'bg-primary' : 'bg-line-strong'"
                    :disabled="togglingId === task.id"
                    @click="onToggle(task)"
                  >
                    <span
                      class="absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-all"
                      :class="task.enabled ? 'left-[18px]' : 'left-0.5'"
                    />
                  </button>
                </td>
                <td class="px-3 py-2.5 text-[12px] text-ink-faint">
                  {{ task.enabled && task.next_run_at ? fmtDateTime(task.next_run_at) : t.page.next_run_none }}
                </td>
                <td class="px-3 py-2.5">
                  <template v-if="task.last_run">
                    <span
                      class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                      :class="lastRunBadgeClass(task.last_run.status)"
                    >
                      {{ runStatusText(task.last_run.status) }}
                    </span>
                    <div class="mt-0.5 text-[11px] text-ink-faint">{{ fmtDateTime(task.last_run.started_at) }}</div>
                  </template>
                  <span v-else class="text-[12px] text-ink-faint">{{ t.page.last_run_none }}</span>
                </td>
                <td class="px-3 py-2.5">
                  <div class="flex flex-wrap items-center gap-1">
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="openEdit(task)"
                    >
                      {{ t.page.btn_edit }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                      :disabled="runningMap[task.id] !== undefined"
                      @click="confirmingRunId = task.id"
                    >
                      <template v-if="runningMap[task.id] !== undefined">{{ t.page.running }}</template>
                      <template v-else>{{ t.page.btn_run }}</template>
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                      @click="goRuns(task)"
                    >
                      {{ t.page.btn_runs }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-[#c0342b]"
                      @click="confirmingDeleteId = task.id"
                    >
                      {{ t.page.btn_delete }}
                    </button>
                  </div>
                </td>
              </tr>
              <!-- 立即运行二次确认行 -->
              <tr v-if="confirmingRunId === task.id" class="border-b border-line">
                <td colspan="7" class="px-3 py-2">
                  <div class="flex items-center gap-3 rounded-control border border-[#fde68a] bg-[#fffbeb] px-3 py-2">
                    <span class="flex-1 text-[12px] text-[#b25e09]">{{ t.page.run_confirm_text }}</span>
                    <button
                      type="button"
                      class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white hover:bg-primary-hover"
                      @click="confirmRun(task)"
                    >
                      {{ t.page.run_confirm_yes }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                      @click="confirmingRunId = null"
                    >
                      {{ t.page.run_confirm_no }}
                    </button>
                  </div>
                </td>
              </tr>
              <!-- 删除二次确认行 -->
              <tr v-if="confirmingDeleteId === task.id" class="border-b border-line">
                <td colspan="7" class="px-3 py-2">
                  <div class="flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2">
                    <span class="flex-1 text-[12px] text-[#c0342b]">{{ t.page.delete_confirm_text }}</span>
                    <button
                      type="button"
                      class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white hover:bg-[#c0342b] disabled:opacity-60"
                      :disabled="deletingId === task.id"
                      @click="confirmDelete(task)"
                    >
                      {{ deletingId === task.id ? t.page.deleting : t.page.delete_confirm_yes }}
                    </button>
                    <button
                      type="button"
                      class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar"
                      @click="confirmingDeleteId = null"
                    >
                      {{ t.page.delete_confirm_no }}
                    </button>
                  </div>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </template>
    </CatalogShell>

    <!-- 新建/编辑抽屉（改版不动：详情只读，编辑仍走这里） -->
    <TaskFormDrawer
      v-if="drawerOpen"
      :mode="drawerMode"
      :task="editingTask"
      @close="drawerOpen = false"
      @saved="fetchList"
    />
  </div>
</template>
