<script setup lang="ts">
/**
 * 任务运行记录中心（路由 /dev/tasks 静态路由仅登录校验；顶栏「任务中心」同页承载）。
 * 2026-10-16 流水页目录改版（设计稿 CG09/CG10）：CatalogShell + useCatalogServer 服务端态机，
 * 默认表格视图——数字密集的流水页，列对齐替眼睛干活（卡片墙仍给，切换只换渲染器不换数据）。
 *
 * 为什么必须走服务端态机：本页 5397 行，后端单页上限写死 le=100，客户端全量态机在这里
 * 只能看到前 100 条还假装是全部。所以页签/下拉/搜索/排序/计数全部交给 GET /tasks/runs（B2）：
 * tab→status、filter→trigger、keyword→q（任务名 LIKE，态机内置 300ms 防抖）、sort→order、
 * counts→页签数字（与列表同 WHERE、不含 status 维度，所以点页签数字不消失）。
 *
 * 列从 10 收到 6（CG09 实测口径，不是审美）：任务 / 触发 / 开始·结束 / 状态 / 耗时 / 操作。
 * - tokens 撤列：task_run 6360 行里 6358 行 tokens_in 为 NULL（99.97% 是「—」），只在详情元数据给；
 * - 产物撤列：artifact_count > 0 的行 0 条，同理；
 * - 错误摘要撤列：error_summary 全表最长 84 字，现网「首 80 字 + 展开」的展开按钮几乎永不出现，
 *   状态徽「失败」即入口，全文进详情页看。
 * - 开始/结束并进一格；只有 running 行需要单独表达「还没结束」。
 *
 * 「错过」行整行灰（沿用现网）；session_id 为 NULL（5397 条里 81.3%，9 条失败行全为 NULL）
 * 的行灰显「无留痕会话」——按钮按存在性渲染，不发请求、不弹 40401。
 * 页头计数只说 5397（=本人 owner 能 join 到任务的行），不说表里的 6360（963 行属已删除任务，D6-16）。
 * 文案全部来自 components/task/texts.json。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { listAllRuns } from '../api/task'
import { useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import CatalogCard from '../components/catalog/CatalogCard.vue'
import CatalogShell from '../components/catalog/CatalogShell.vue'
import { CAT_ICON, CAT_ICON_CLASS, catalogTexts } from '../components/catalog/catalogShared'
import type { CatalogOptionDef } from '../composables/useCatalog'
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
import type { TaskRunGlobalItem } from '../types'

const t = texts
const c = t.catalog
const router = useRouter()
const chat = useChatStore()
const toast = useToast()

/** 态机参数 → 后端 query（sort 只认 started_asc，其余含未持久化的脏值一律回落最新在前） */
async function fetchPage(p: CatalogServerParams): Promise<CatalogServerPage<TaskRunGlobalItem>> {
  const data = await listAllRuns({
    status: p.tab || undefined,
    trigger: p.filter || undefined,
    q: p.q || undefined,
    order: p.sort === 'started_asc' ? 'started_asc' : 'started_desc',
    page: p.page,
    size: p.size,
  })
  // counts 是具名 interface（无索引签名），展开成匿名对象才能落进态机的 Record<string, number>
  return { items: data.items, total: data.total, counts: data.counts ? { ...data.counts } : undefined }
}

const state = useCatalogServer<TaskRunGlobalItem>({
  fetch: fetchPage,
  tabs: [
    { key: '', label: catalogTexts.all },
    { key: 'success', label: t.status.success },
    { key: 'error', label: t.status.error },
    { key: 'timeout', label: t.status.timeout },
    { key: 'missed', label: t.status.missed },
    { key: 'running', label: t.status.running },
  ],
  sortOptions: [
    { value: 'started_desc', label: c.runs_sort_newest },
    { value: 'started_asc', label: c.runs_sort_oldest },
  ],
  defaultSort: 'started_desc',
  defaultView: 'table',
  defaultSize: 20,
  sizes: [20, 48, 100],
  // 不与定时任务列表页（storageKey 'tasks'）同键：两页排序键与每页档位不同，
  // 共用会把任务列表的 sort/view 灌进流水页（反之亦然）。
  storageKey: 'tasksCenter',
})

const { keyword, tab, filter, sort, view, page, size, items, total, tabCounts, loading, loaded, errorCode, refresh } = state
const { tabs, sortOptions, sizes } = state

/** counts 不含 status 维度，相加恒等于「全部」——页头计数与页签数字不随翻页/切页签漂移 */
const countsTotal = computed(() => Object.values(tabCounts.value).reduce((sum, n) => sum + n, 0))
const shellTabCounts = computed<Record<string, number>>(() => ({ ...tabCounts.value, '': countsTotal.value }))
const meta = computed(() =>
  loaded.value
    ? c.runs_meta
        .replace('{total}', String(countsTotal.value))
        .replace('{error}', String(tabCounts.value.error ?? 0))
        .replace('{missed}', String(tabCounts.value.missed ?? 0))
    : '',
)

const filterOptions: CatalogOptionDef[] = [
  { value: '', label: t.center.filter_all_trigger },
  { value: 'schedule', label: t.center.trigger_schedule },
  { value: 'manual', label: t.center.trigger_manual },
]

const errorText = computed(() => (errorCode.value === null ? '' : taskErrorText(errorCode.value)))
const isEmpty = computed(() => loaded.value && items.value.length === 0)
const emptyText = computed(() => (total.value === 0 ? t.center.empty : c.runs_empty_filtered))

function goDetail(run: TaskRunGlobalItem): void {
  void router.push(`/dev/tasks/runs/${run.id}`)
}

function goTaskRuns(run: TaskRunGlobalItem): void {
  void router.push({ path: `/dev/cron/${run.task_id}/runs`, query: { name: run.task_name } })
}

/** 「会话」→ 系统会话只读回放（chat.openTaskSession：顶部横幅 + 输入区隐藏，PRD 5.5） */
const openingSessionId = ref<number | null>(null)
async function openSession(run: TaskRunGlobalItem): Promise<void> {
  if (run.session_id === null || openingSessionId.value !== null) return
  openingSessionId.value = run.session_id
  try {
    await chat.openTaskSession(run.session_id)
    void router.push('/chat')
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.NOT_FOUND) {
      toast.show(t.center.session_open_failed, 'error')
    } else {
      toast.show(taskErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    openingSessionId.value = null
  }
}

function detailLabel(run: TaskRunGlobalItem): string {
  return run.error_summary ? c.runs_op_detail_error : catalogTexts.detail
}

// 态机只在状态变更时取数，首屏由页面自己发那 1 请求（与 useCatalog 页面同写法）
onMounted(() => {
  void refresh()
})
</script>

<template>
  <CatalogShell
    :title="t.center.title"
    :desc="c.runs_subtitle"
    :meta="meta"
    :search-placeholder="c.runs_search_placeholder"
    :tabs="tabs"
    :tab-counts="shellTabCounts"
    :filter-label="t.center.filter_all_trigger"
    :filter-options="filterOptions"
    :sort-options="sortOptions"
    :loading="loading"
    :loading-text="t.center.loading"
    :error-text="errorText"
    :retry-text="t.center.retry"
    :empty="isEmpty"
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
    @retry="refresh"
  >
    <template #actions>
      <button
        type="button"
        class="cat-btn"
        :disabled="loading"
        @click="refresh"
      >
        {{ t.center.retry }}
      </button>
    </template>

    <!-- 卡片视图（CG10）：同一份数据的另一个渲染器，非默认 -->
    <template #cards>
      <CatalogCard
        v-for="run in items"
        :key="run.id"
        v-bind="runCardFields(run, run.task_name)"
        :icon-path="CAT_ICON.task"
        :icon-class="run.status === 'error' || run.status === 'timeout' ? 'text-[#c0342b]' : CAT_ICON_CLASS.task"
        :actions="[{ key: 'detail', label: catalogTexts.detail }]"
        :detail-label="catalogTexts.detail"
        @open="goDetail(run)"
        @action="goDetail(run)"
      />
    </template>

    <!-- 表格视图（默认）：6 列，数字列右对齐走 .tbl 皮肤口径 -->
    <template #table>
      <div class="overflow-x-auto">
        <table class="tbl w-full min-w-[880px] border-collapse text-[13px]">
          <thead>
            <tr class="bg-sidebar text-left text-[12px] text-ink-secondary">
              <th class="whitespace-nowrap px-4 py-2.5 font-medium">{{ t.center.col_task }}</th>
              <th class="w-16 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.center.col_trigger }}</th>
              <th class="whitespace-nowrap px-4 py-2.5 font-medium">{{ c.runs_col_time }}</th>
              <th class="w-24 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.center.col_status }}</th>
              <th class="w-20 text-right whitespace-nowrap px-4 py-2.5 font-medium">{{ t.center.col_latency }}</th>
              <th class="w-44 whitespace-nowrap px-4 py-2.5 font-medium">{{ t.center.col_actions }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="run in items"
              :key="run.id"
              class="border-t border-line align-top"
              :class="run.status === 'missed' ? 'text-ink-faint' : run.status === 'error' ? 'bg-[#fef2f2]' : ''"
            >
              <td class="px-4 py-2.5">
                <button type="button" class="text-left text-primary hover:underline" @click="goTaskRuns(run)">
                  {{ run.task_name }}
                </button>
              </td>
              <td class="whitespace-nowrap px-4 py-2.5 text-ink-secondary">{{ triggerText(run.trigger) }}</td>
              <td class="whitespace-nowrap px-4 py-2.5 font-mono text-[12px]">{{ timeRangeText(run.started_at, run.finished_at) }}</td>
              <td class="whitespace-nowrap px-4 py-2.5">
                <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(run.status)">
                  {{ runStatusText(run.status) }}
                </span>
                <div v-if="run.status === 'missed'" class="mt-0.5 text-[11px]">{{ t.center.missed_note }}</div>
              </td>
              <td class="text-right px-4 py-2.5 font-mono text-[12px]">{{ runLatencyText(run) }}</td>
              <td class="px-4 py-2.5">
                <div class="flex flex-wrap items-center gap-1">
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="goDetail(run)"
                  >
                    {{ detailLabel(run) }}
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
                  <button
                    type="button"
                    class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
                    @click="goTaskRuns(run)"
                  >
                    {{ c.runs_op_task_runs }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </CatalogShell>
</template>
