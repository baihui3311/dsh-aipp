<script setup lang="ts">
/**
 * 定时任务整页详情（2026-10-16 能力目录改版，设计稿 §3-2 `/dev/cron/:id`，只读）。
 * 现网该模块只有列表 + 编辑抽屉 + 独立历史页，无对象详情——本视图补齐「不点编辑就能读完一个任务」。
 * 数据源：GET /tasks/{id}（单任务全量）+ GET /tasks/{id}/runs（概览取最近 5 条、运行历史页签分页取全量），
 * 均为现网既有端点，零新增请求。
 * 只读口径：编辑仍唤起列表页同一张 TaskFormDrawer（抽屉 420 不动，改动最小=就地内嵌挂载，
 * 保存后回刷本页）；立即运行沿用「将以你的身份立即执行一次」二次确认 + 轮询终态 toast 的现网语义，
 * 确认条从卡/行下挪到内容区顶部。删除后回列表（运行历史保留，D6-16）。
 * 运行历史独立路由 /dev/cron/:id/runs 保留为「在新页面打开」，避免深链失效（§3-2 脚注口径）。
 * 文案全部来自 components/task/texts.json 的 detail/catalog/runs 段。
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { deleteTask, getTask, listTaskRuns, runTask, toggleTask } from '../api/task'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import RowMenu, { type RowMenuItem } from '../components/common/RowMenu.vue'
import TablePager from '../components/common/TablePager.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import { fmtDateTime, fmtInt } from '../utils/format'
import { runStatusText, scheduleText, taskErrorText } from '../components/task/taskShared'
import TaskFormDrawer from '../components/task/TaskFormDrawer.vue'
import texts from '../components/task/texts.json'
import type { TaskItem, TaskRunItem } from '../types'

const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const toast = useToast()
const t = texts
const d = t.detail

const taskId = computed(() => Number(route.params.id))

const item = ref<TaskItem | null>(null)
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = [
  { key: 'overview', label: d.tab_overview },
  { key: 'prompt', label: d.tab_prompt },
  { key: 'schedule', label: d.tab_schedule },
  { key: 'runs', label: d.tab_runs },
]

// ---------- 运行历史（概览取最近 5 条，页签分页取全量） ----------
const recentRuns = ref<TaskRunItem[]>([])
const runs = ref<TaskRunItem[]>([])
const runsTotal = ref(0)
const runsPage = ref(1)
const runsSize = ref(10)
const runsLoading = ref(false)
const expandedErrors = ref<Record<number, boolean>>({})
const openingSessionId = ref<number | null>(null)

async function fetchRuns(): Promise<void> {
  runsLoading.value = true
  try {
    const data = await listTaskRuns(taskId.value, runsPage.value, runsSize.value)
    runs.value = data.items
    runsTotal.value = data.total
  } catch (e) {
    // 历史拉取失败不阻断详情：页签内空态兜（错误面板只由主接口驱动）
    toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    runsLoading.value = false
  }
}

function onRunsPage(page: number, size: number): void {
  runsPage.value = page
  runsSize.value = size
  void fetchRuns()
}

// ---------- 主接口 ----------
async function fetchOne(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    item.value = await getTask(taskId.value)
    const data = await listTaskRuns(taskId.value, 1, 5)
    recentRuns.value = data.items
    await fetchRuns()
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    errorText.value = code === BIZ.NOT_FOUND ? d.not_found : taskErrorText(code)
  } finally {
    loading.value = false
  }
}

// ---------- 启停（与列表同口径：即时动作，40001 上限固定文案） ----------
const toggling = ref(false)
async function onToggle(): Promise<void> {
  const task = item.value
  if (!task || toggling.value) return
  toggling.value = true
  try {
    await toggleTask(task.id, !task.enabled)
    toast.show(task.enabled ? t.page.toggle_success_disabled : t.page.toggle_success_enabled, 'success')
    await fetchOne()
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST && !task.enabled) {
      toast.show(t.page.limit_toast, 'error')
    } else {
      toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
    await fetchOne().catch(() => {})
  } finally {
    toggling.value = false
  }
}

// ---------- 立即运行（确认语义/文案/留痕与列表完全一致，仅承载位置不同） ----------
const confirmRun = ref(false)
const confirmDelete = ref(false)
const runId = ref<number | null>(null)
const POLL_INTERVAL_MS = 1500
const POLL_MAX_TIMES = 60
const pollTimers = new Set<number>()

async function startRun(): Promise<void> {
  confirmRun.value = false
  try {
    const started = await runTask(taskId.value)
    runId.value = started.run_id
    pollRun(started.run_id, 0)
  } catch (e) {
    // 40903 同 code 不同 message：按 code+场景固定文案（任务分解-迭代6 §7.1）
    toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

function pollRun(currentRunId: number, count: number): void {
  const timer = window.setTimeout(() => {
    pollTimers.delete(timer)
    void (async () => {
      try {
        const page = await listTaskRuns(taskId.value, 1, 5)
        const run = page.items.find((r) => r.id === currentRunId)
        if (run && run.status !== 'running') {
          finishRun(run.status)
          return
        }
      } catch {
        // 轮询失败不打断：继续到上限后静默收尾
      }
      if (count + 1 >= POLL_MAX_TIMES) {
        finishRun(null)
        return
      }
      pollRun(currentRunId, count + 1)
    })()
  }, POLL_INTERVAL_MS)
  pollTimers.add(timer)
}

function finishRun(status: string | null): void {
  runId.value = null
  if (status === 'success') toast.show(t.page.run_success, 'success')
  else if (status === 'error') toast.show(t.page.run_failed, 'error')
  else if (status === 'timeout') toast.show(t.page.run_timeout, 'error')
  void fetchOne().catch(() => {})
}

// ---------- 编辑（就地内嵌现网抽屉）/ 删除 ----------
const drawerOpen = ref(false)
const deleting = ref(false)

async function doDelete(): Promise<void> {
  const task = item.value
  if (!task || deleting.value) return
  deleting.value = true
  try {
    await deleteTask(task.id)
    toast.show(t.page.delete_success, 'success')
    void router.push('/dev/cron')
  } catch (e) {
    deleting.value = false
    confirmDelete.value = false
    toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
  }
}

const heroMenu: RowMenuItem[] = [
  { key: 'runs_page', label: d.op_menu_runs },
  { key: 'delete', label: d.op_menu_delete, danger: true },
]

function onHeroMenu(key: string): void {
  if (key === 'runs_page') void router.push(`/dev/cron/${taskId.value}/runs`)
  else if (key === 'delete') confirmDelete.value = true
}

function back(): void {
  void router.push('/dev/cron')
}

// ---------- 展示辅助 ----------
const statusTags = computed<CatalogTag[]>(() => {
  const task = item.value
  if (!task) return []
  if (task.disabled_reason === 'owner_disabled') {
    return [{ text: t.page.owner_disabled_badge, tone: 'err' }]
  }
  return [{ text: task.enabled ? t.catalog.status_enabled : t.catalog.status_disabled, tone: task.enabled ? 'ok' : 'muted' }]
})

const subtitle = computed(() => {
  const task = item.value
  if (!task) return ''
  return d.hero_sub
    .replace('{kind}', task.kind === 'collect' ? d.hero_kind_collect : d.hero_kind_chat)
    .replace('{app}', task.app_display_name ?? task.agent_code ?? t.catalog.card_sub_none)
    .replace('{schedule}', scheduleText(task.schedule_type, task.schedule_json))
    .replace('{next}', task.enabled && task.next_run_at ? fmtDateTime(task.next_run_at) : d.hero_next_none)
    .replace('{updated}', fmtDateTime(task.updated_at))
})

function nextRunText(task: TaskItem): string {
  return task.enabled && task.next_run_at ? fmtDateTime(task.next_run_at) : t.page.next_run_none
}

function lastRunText(task: TaskItem): string {
  if (!task.last_run) return t.page.last_run_none
  return `${runStatusText(task.last_run.status)} · ${fmtDateTime(task.last_run.started_at)}`
}

function statusBadgeClass(status: string): string {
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

function triggerText(trigger: string): string {
  return trigger === 'manual' ? t.runs.trigger_manual : t.runs.trigger_schedule
}

function latencyText(ms: number | null): string {
  if (ms === null) return t.runs.latency_none
  return `${(ms / 1000).toFixed(1)}${t.runs.latency_unit}`
}

function tokensText(run: TaskRunItem): string {
  if (run.tokens_in === null || run.tokens_out === null) return t.runs.tokens_none
  return `${fmtInt(run.tokens_in)} / ${fmtInt(run.tokens_out)}`
}

function artifactsText(run: TaskRunItem): string {
  if (run.artifact_count === null) return t.runs.artifact_none
  return `${run.artifact_count}${t.runs.artifact_unit}`
}

const ERROR_SUMMARY_MAX = 80

function errorSummaryOf(run: TaskRunItem): string {
  const raw = run.error_summary ?? ''
  if (expandedErrors.value[run.id] || raw.length <= ERROR_SUMMARY_MAX) return raw
  return `${raw.slice(0, ERROR_SUMMARY_MAX)}…`
}

/** 「查看会话」→ 系统会话只读回放（与运行历史页同口径，D6-16 悬挂会话灰显） */
async function openSession(run: TaskRunItem): Promise<void> {
  if (run.session_id === null || openingSessionId.value !== null) return
  openingSessionId.value = run.session_id
  try {
    await chat.openTaskSession(run.session_id)
    void router.push('/chat')
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.NOT_FOUND) {
      toast.show(t.runs.session_open_failed, 'error')
    } else {
      toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    openingSessionId.value = null
  }
}

onMounted(fetchOne)
onBeforeUnmount(() => {
  pollTimers.forEach((timer) => window.clearTimeout(timer))
  pollTimers.clear()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden">
    <CatalogDetail
      :title="item?.name ?? '—'"
      :subtitle="subtitle"
      :status-tags="statusTags"
      :icon-path="item && item.kind === 'collect' ? CAT_ICON.task : CAT_ICON.agent"
      :icon-class="item && item.kind === 'collect' ? CAT_ICON_CLASS.task : CAT_ICON_CLASS.agent"
      :tabs="tabs"
      :back-label="d.back"
      :loading="loading"
      :loading-text="t.page.loading"
      :error-text="errorText"
      v-model:tab="tab"
      @back="back"
      @retry="fetchOne"
    >
      <!-- hero 操作组：立即运行（需确认）+ 编辑（现网抽屉）+ 查看历史 + ···（新页面打开历史/删除） -->
      <template #actions>
        <template v-if="item">
          <button
            type="button"
            class="cat-btn cat-btn--dark"
            :disabled="runId !== null"
            @click="confirmRun = true"
          >
            {{ runId !== null ? t.page.running : d.op_run }}
          </button>
          <button type="button" class="cat-btn" @click="drawerOpen = true">{{ d.op_edit }}</button>
          <button type="button" class="cat-btn" @click="tab = 'runs'">{{ d.op_history }}</button>
          <span v-if="item.enabled" class="inline-flex"><button type="button" class="cat-btn" @click="onToggle">{{ t.catalog.op_disable }}</button></span>
          <span v-else class="inline-flex"><button type="button" class="cat-btn" @click="onToggle">{{ t.catalog.op_enable }}</button></span>
          <span class="inline-flex"><RowMenu :items="heroMenu" @select="onHeroMenu" /></span>
        </template>
      </template>

      <template #content>
        <!-- 危险/需确认动作统一内联确认条（§1 定稿，禁 window.confirm） -->
        <div v-if="confirmRun" class="cat-confirm mb-3">
          <span class="flex-1">{{ t.page.run_confirm_text }}</span>
          <button type="button" class="rounded-control bg-primary px-3 py-1 text-[12px] font-medium text-white hover:bg-primary-hover" @click="startRun">
            {{ t.page.run_confirm_yes }}
          </button>
          <button type="button" class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar" @click="confirmRun = false">
            {{ t.page.run_confirm_no }}
          </button>
        </div>
        <div v-else-if="confirmDelete" class="cat-confirm mb-3">
          <span class="flex-1">{{ t.page.delete_confirm_text }}</span>
          <button
            type="button"
            class="rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white disabled:opacity-60"
            :disabled="deleting"
            @click="doDelete"
          >
            {{ deleting ? t.page.deleting : t.page.delete_confirm_yes }}
          </button>
          <button type="button" class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary hover:bg-sidebar" @click="confirmDelete = false">
            {{ t.page.delete_confirm_no }}
          </button>
        </div>

        <template v-if="item">
          <!-- 概览：执行提示词 + 最近 5 次运行（§2-2 首页签=元信息+描述+最重要一张关系表） -->
          <template v-if="tab === 'overview'">
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_prompt }}<span>{{ d.sec_prompt_hint }}</span></div>
              <div class="cat-sec__b" :class="{ 'text-ink-faint': !item.input_text }">
                {{ item.input_text || d.sec_prompt_empty }}
              </div>
            </div>
            <div v-if="item.kind === 'collect'" class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_collect }}</div>
              <div class="cat-sec__b">
                <p class="text-[12px] text-ink-faint">{{ d.sec_collect_note }}</p>
                <ul class="mt-2 flex flex-col gap-1 font-mono text-[12px]">
                  <li>{{ d.kv_webapp }}：{{ item.webapp_id !== null ? d.id_prefix.replace('{id}', String(item.webapp_id)) : '—' }}</li>
                  <li>{{ d.kv_datasource }}：{{ item.datasource_id !== null ? d.id_prefix.replace('{id}', String(item.datasource_id)) : '—' }}</li>
                  <li>{{ d.kv_view }}：{{ item.view_id !== null ? d.id_prefix.replace('{id}', String(item.view_id)) : '—' }}</li>
                  <li>{{ d.kv_file }}：{{ item.collect_file ?? '—' }}</li>
                </ul>
              </div>
            </div>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_recent_runs }}<span>{{ d.sec_recent_runs_hint }}</span></div>
              <div class="cat-sec__b">
                <div v-if="recentRuns.length === 0" class="text-ink-faint">{{ d.sec_recent_runs_empty }}</div>
                <table v-else class="tbl w-full border-collapse text-[12px]">
                  <thead>
                    <tr class="text-left text-[11px] text-ink-faint">
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_trigger }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_started_at }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_latency }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_tokens }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_status }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_artifacts }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="run in recentRuns" :key="run.id" class="border-t border-line">
                      <td class="px-2 py-1.5 text-ink-secondary">{{ triggerText(run.trigger) }}</td>
                      <td class="px-2 py-1.5 font-mono text-ink-secondary">{{ fmtDateTime(run.started_at) }}</td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ latencyText(run.latency_ms) }}</td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ tokensText(run) }}</td>
                      <td class="px-2 py-1.5">
                        <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(run.status)">
                          {{ runStatusText(run.status) }}
                        </span>
                      </td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ artifactsText(run) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </template>

          <!-- 执行提示词：全文只读（保留换行，变量说明随行提示） -->
          <div v-else-if="tab === 'prompt'" class="cat-sec">
            <div class="cat-sec__h">{{ d.sec_prompt }}<span>{{ d.sec_prompt_hint }}</span></div>
            <div class="cat-sec__b font-mono text-[12px] leading-[1.75] whitespace-pre-wrap" :class="{ 'text-ink-faint': !item.input_text }">
              {{ item.input_text || d.sec_prompt_empty }}
            </div>
          </div>

          <!-- 调度：人话 + 原始参数 + 服务端回写的下次执行 -->
          <template v-else-if="tab === 'schedule'">
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.sec_schedule }}</div>
              <div class="cat-sec__b">
                <div class="text-[15px] font-medium text-ink">{{ scheduleText(item.schedule_type, item.schedule_json) }}</div>
                <p class="mt-2 text-[12px] text-ink-faint">{{ d.sec_schedule_next }}：{{ nextRunText(item) }}</p>
                <p class="mt-1 font-mono text-[11.5px] text-ink-faint">
                  {{ item.schedule_type }} · {{ JSON.stringify(item.schedule_json) }}
                </p>
              </div>
            </div>
            <div class="cat-sec">
              <div class="cat-sec__h">{{ d.kv_last_run }}</div>
              <div class="cat-sec__b">{{ lastRunText(item) }}</div>
            </div>
          </template>

          <!-- 运行历史：现网整表口径（触发/开始/结束/状态/耗时/tokens/产物/错误摘要/查看会话） -->
          <div v-else class="cat-sec">
            <div class="cat-sec__h">
              {{ d.sec_runs }}<span>{{ t.runs.desc }}</span>
            </div>
            <div class="cat-sec__b">
              <div class="mb-2 flex items-center gap-2">
                <span class="text-[12px] text-ink-faint">{{ runsTotal }} {{ d.runs_total_suffix }}</span>
                <span class="flex-1"></span>
                <button type="button" class="cat-btn" @click="router.push(`/dev/cron/${taskId}/runs`)">{{ d.runs_open_new }}</button>
              </div>
              <div v-if="runs.length === 0" class="py-6 text-center text-[13px] text-ink-faint">{{ t.runs.empty }}</div>
              <div v-else class="overflow-x-auto">
                <table class="tbl w-full border-collapse text-[12px]">
                  <thead>
                    <tr class="text-left text-[11px] text-ink-faint">
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_trigger }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_started_at }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_finished_at }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_status }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_latency }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_tokens }}</th>
                      <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_artifacts }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_error }}</th>
                      <th class="px-2 py-1.5 font-medium">{{ t.runs.col_actions }}</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="run in runs" :key="run.id" class="border-t border-line align-top">
                      <td class="px-2 py-1.5 text-ink-secondary">{{ triggerText(run.trigger) }}</td>
                      <td class="px-2 py-1.5 font-mono text-ink-secondary">{{ fmtDateTime(run.started_at) }}</td>
                      <td class="px-2 py-1.5 font-mono text-ink-faint">{{ run.finished_at ? fmtDateTime(run.finished_at) : t.runs.latency_none }}</td>
                      <td class="px-2 py-1.5">
                        <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(run.status)">
                          {{ runStatusText(run.status) }}
                        </span>
                        <div v-if="run.status === 'missed'" class="mt-0.5 text-[11px] text-ink-faint">{{ t.runs.missed_note }}</div>
                      </td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ latencyText(run.latency_ms) }}</td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ tokensText(run) }}</td>
                      <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ artifactsText(run) }}</td>
                      <td class="max-w-[240px] px-2 py-1.5 text-ink-secondary">
                        <template v-if="run.error_summary">
                          <span class="break-all">{{ errorSummaryOf(run) }}</span>
                          <button
                            v-if="run.error_summary.length > ERROR_SUMMARY_MAX"
                            type="button"
                            class="ml-1 text-[11px] text-primary"
                            @click="expandedErrors[run.id] = !expandedErrors[run.id]"
                          >
                            {{ expandedErrors[run.id] ? t.runs.error_collapse : t.runs.error_expand }}
                          </button>
                        </template>
                        <span v-else class="text-ink-faint">{{ t.runs.latency_none }}</span>
                      </td>
                      <td class="px-2 py-1.5">
                        <button
                          type="button"
                          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                          :disabled="run.session_id === null || openingSessionId !== null"
                          @click="openSession(run)"
                        >
                          {{ run.session_id === null ? t.runs.session_cleaned : t.runs.btn_view_session }}
                        </button>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div v-if="runsTotal > runsSize" class="mt-2">
                <TablePager
                  :total="runsTotal"
                  :page="runsPage"
                  :size="runsSize"
                  :loading="runsLoading"
                  :size-options="[10, 20, 50]"
                  @change="onRunsPage"
                />
              </div>
            </div>
          </div>
        </template>
      </template>

      <!-- 右信息栏：标识 / 状态 / 时间 / 目标（§2-2 固定放法） -->
      <template #aside>
        <div v-if="item" class="cat-kv">
          <div>
            <div class="cat-kv__k">{{ d.kv_id }}</div>
            <div class="cat-kv__v font-mono">{{ d.id_prefix.replace('{id}', String(item.id)) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_kind }}</div>
            <div class="cat-kv__v">{{ item.kind === 'collect' ? d.hero_kind_collect : d.hero_kind_chat }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_app }}</div>
            <div class="cat-kv__v">{{ item.app_display_name ?? t.catalog.card_sub_none }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_agent_code }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ item.agent_code ?? '—' }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_schedule }}</div>
            <div class="cat-kv__v">{{ scheduleText(item.schedule_type, item.schedule_json) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_next_run }}</div>
            <div class="cat-kv__v font-mono text-[12px]">{{ nextRunText(item) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_last_run }}</div>
            <div class="cat-kv__v text-[12px]">{{ lastRunText(item) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_created }}</div>
            <div class="cat-kv__v text-[12px]">{{ fmtDateTime(item.created_at) }}</div>
          </div>
          <div>
            <div class="cat-kv__k">{{ d.kv_updated }}</div>
            <div class="cat-kv__v text-[12px]">{{ fmtDateTime(item.updated_at) }}</div>
          </div>
          <div v-if="item.disabled_reason">
            <div class="cat-kv__k">{{ d.kv_disabled_reason }}</div>
            <div class="cat-kv__v text-[12px]">{{ item.disabled_reason === 'owner_disabled' ? t.page.owner_disabled_badge : item.disabled_reason }}</div>
          </div>
        </div>
      </template>
    </CatalogDetail>

    <!-- 编辑抽屉：与列表页同一张表单（校验文案、保存并启用/存草稿全保留），保存后回刷详情 -->
    <TaskFormDrawer
      v-if="drawerOpen"
      mode="edit"
      :task="item"
      @close="drawerOpen = false"
      @saved="fetchOne"
    />
  </div>
</template>
