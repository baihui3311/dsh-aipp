<script setup lang="ts">
/**
 * 单任务运行历史页（迭代 6，路由 /dev/cron/:id/runs，PRD 5.5）。
 * 2026-10-16 流水页目录改版：与运行记录中心同一套外壳、同一份列口径（CG09 收列口径照搬），
 * 差别只在数据源——GET /tasks/{id}/runs 只吃 page/size（le=100），没有 status/trigger/q/order 参数，
 * 也没有 counts。所以本页不渲染页签/搜索/排序下拉（没有后端能力就不做假筛选，客户端只能筛当前页
 * 那种「筛选」比不筛更坏），只留视图切换 + 分页器；全量历史仍靠服务端翻页逐页可达（最大任务约 319 次）。
 * 单条详情走 /dev/tasks/runs/:id（B4 单读），本页只给入口。
 * 文案全部来自 components/task/texts.json。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { getTask, listTaskRuns } from '../api/task'
import { useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import CatalogCard from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import {
  useCatalogServer,
  type CatalogServerPage,
  type CatalogServerParams,
} from '../composables/useCatalogServer'
import {
  runCardFields,
  runLatencyText,
  runStatusText,
  statusBadgeClass,
  taskErrorText,
  timeRangeText,
  triggerText,
} from '../components/task/taskShared'
import texts from '../components/task/texts.json'
import type { TaskRunItem } from '../types'

const t = texts
const c = t.catalog
const d = t.detail
const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const toast = useToast()

const taskId = computed(() => Number(route.params.id))

/** 标题里的任务名：内部入口用 query 带名（零请求）；深链/刷新回落 GET /tasks/{id} 单读一次 */
const taskName = ref(typeof route.query.name === 'string' ? route.query.name : '')
const nameResolved = computed(() => taskName.value !== '')

async function loadName(): Promise<void> {
  if (nameResolved.value) return
  try {
    const task = await getTask(taskId.value)
    taskName.value = task.name
  } catch {
    // 取不到任务名不阻断列表：标题回落 #id（列表接口同样按 owner 闸，真越权时由列表错误面板兜）
  }
}

/** 该端点只吃 page/size：q/tab/filter/sort 四个状态位本页没有对应控件，也不假装在前端算 */
async function fetchPage(p: CatalogServerParams): Promise<CatalogServerPage<TaskRunItem>> {
  const data = await listTaskRuns(taskId.value, p.page, p.size)
  return { items: data.items, total: data.total }
}

const state = useCatalogServer<TaskRunItem>({
  fetch: fetchPage,
  defaultView: 'table',
  defaultSize: 20,
  sizes: [20, 48, 100],
  // 与中心页 / 任务列表页各自独立：三页的排序键与档位不同，同键会互相灌值
  storageKey: 'tasksRuns',
})

const { view, page, size, items, total, loading, loaded, errorCode, refresh } = state
const { sizes } = state

const title = computed(() => `${t.runs.title_prefix}${taskName.value || d.id_prefix.replace('{id}', String(taskId.value))}`)
const meta = computed(() => (loaded.value ? c.runs_meta_total.replace('{total}', String(total.value)) : ''))
const errorText = computed(() => (errorCode.value === null ? '' : taskErrorText(errorCode.value)))
const isEmpty = computed(() => loaded.value && items.value.length === 0)

function goDetail(run: TaskRunItem): void {
  void router.push(`/dev/tasks/runs/${run.id}`)
}

/** 「会话」→ 系统会话只读回放（横幅 + 输入区隐藏）；session_id 为 NULL 的行不给按钮、不发请求 */
const openingSessionId = ref<number | null>(null)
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

function back(): void {
  void router.push('/dev/cron')
}

// 态机只在状态变更时取数：首屏由页面自己发那 1 请求（任务名单读仅在入口没带名字时补一次）
onMounted(() => {
  void loadName()
  void refresh()
})

// 同组件实例在 /dev/cron/A/runs ↔ /dev/cron/B/runs 间复用：换任务必须重取标题与首页
watch(taskId, () => {
  taskName.value = typeof route.query.name === 'string' ? route.query.name : ''
  void loadName()
  void refresh()
})
</script>

<template>
  <CatalogShell
    :title="title"
    :desc="c.runs_subtitle_one"
    :meta="meta"
    :loading="loading"
    :loading-text="t.runs.loading"
    :error-text="errorText"
    :retry-text="t.runs.retry"
    :empty="isEmpty"
    :empty-text="t.runs.empty"
    :total="total"
    :sizes="sizes"
    v-model:view="view"
    v-model:page="page"
    v-model:size="size"
    @retry="refresh"
  >
    <template #back>
      <button
        type="button"
        class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-line text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        :title="t.runs.btn_back"
        @click="back"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M12 19l-7-7 7-7" /></svg>
      </button>
    </template>

    <template #actions>
      <button type="button" class="cat-btn" :disabled="loading" @click="refresh">
        {{ t.runs.retry }}
      </button>
    </template>

    <!-- 卡片视图：与中心页同一份 runCardFields 映射（任务名来自本页标题） -->
    <template #cards>
      <CatalogCard
        v-for="run in items"
        :key="run.id"
        v-bind="runCardFields(run, taskName || d.id_prefix.replace('{id}', String(taskId)))"
        :icon-path="CAT_ICON.task"
        :icon-class="run.status === 'error' || run.status === 'timeout' ? 'text-[#c0342b]' : CAT_ICON_CLASS.task"
        :actions="[{ key: 'detail', label: catalogTexts.detail }]"
        :detail-label="catalogTexts.detail"
        @open="goDetail(run)"
        @action="goDetail(run)"
      />
    </template>

    <!-- 表格视图（默认）：中心页去掉「任务」列，其余同一口径 -->
    <template #table>
      <div class="overflow-x-auto">
        <table class="tbl w-full min-w-[760px] border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="w-16 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.runs.col_trigger }}</th>
              <th class="whitespace-nowrap px-4 py-2.5 font-medium">{{ c.runs_col_time }}</th>
              <th class="w-24 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.runs.col_status }}</th>
              <th class="w-20 text-right whitespace-nowrap px-4 py-2.5 font-medium">{{ t.runs.col_latency }}</th>
              <th class="w-40 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.runs.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="run in items"
              :key="run.id"
              class="border-t border-line align-top"
              :class="run.status === 'missed' ? 'text-ink-faint' : run.status === 'error' ? 'bg-[#fef2f2]' : ''"
            >
              <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">{{ triggerText(run.trigger) }}</td>
              <td class="whitespace-nowrap px-4 py-2.5 font-mono text-[12px]">{{ timeRangeText(run.started_at, run.finished_at) }}</td>
              <td class="whitespace-nowrap px-4 py-2.5">
                <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(run.status)">
                  {{ runStatusText(run.status) }}
                </span>
                <div v-if="run.status === 'missed'" class="mt-0.5 text-[11px]">{{ t.runs.missed_note }}</div>
              </td>
              <td class="text-right px-4 py-2.5 font-mono text-[12px]">{{ runLatencyText(run) }}</td>
              <td class="px-4 py-2.5">
                <div class="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="goDetail(run)"
                  >
                    {{ run.error_summary ? c.runs_op_detail_error : catalogTexts.detail }}
                  </button>
                  <button
                    v-if="run.session_id !== null"
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary disabled:opacity-50"
                    :disabled="openingSessionId !== null"
                    @click="openSession(run)"
                  >
                    {{ c.runs_op_session }}
                  </button>
                  <span v-else class="text-[11px] text-ink-faint">{{ c.runs_no_session }}</span>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </CatalogShell>
</template>
