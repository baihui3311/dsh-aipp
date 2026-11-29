<script setup lang="ts">
/**
 * 单条运行整页详情（2026-10-16 流水页目录改版，设计稿 CG11，路由 /dev/tasks/runs/:id）。
 * 只读：本页不放「立即执行该任务」——写动作只有一个入口，仍留在定时任务详情 /dev/cron/:id 与列表 RowMenu，
 * 避免从历史里点出一次新运行。
 * 取数（首屏 2 请求，无 N+1）：GET /tasks/runs/{id}（B4 单读，深链/刷新不依赖那一行是否还在列表当前页）
 * + GET /tasks/{task_id}/runs?size=8（现成端点，同任务最近 8 次一次拿完）。
 * 页签＝概览 / 执行留痕（会话只读回放，复用 SessionReplay，与历史会话详情同一件）/ 错误。
 * 列表页撤掉的 tokens 与产物在详情元数据保留，并写清空值原因（采集链路不调模型 / 0 个）。
 * 错误摘要全表最长 84 字（列宽 500），故全文直出，不做展开/收起。
 * 「执行留痕」页签内的会话消息按挂载才取数（点页签才发那 1 请求），不计进首屏。
 * 文案全部来自 components/task/texts.json（detail 段 run_* / catalog 段 runs_*）。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, BIZ } from '../api/http'
import { getRun, listTaskRuns } from '../api/task'
import CatalogDetail from '../components/catalog/CatalogDetail.vue'
import type { CatalogTag } from '../components/catalog/CatalogCard.vue'
import SessionReplay from '../components/chat/SessionReplay.vue'
import { CAT_ICON, CAT_ICON_CLASS } from '../components/catalog/catalogShared'
import { useChatStore } from '../stores/chat'
import { useToast } from '../composables/useToast'
import { fmtDateTime } from '../utils/format'
import {
  artifactsText,
  latencyText,
  runLatencyText,
  runStatusText,
  runStatusTone,
  statusBadgeClass,
  taskErrorText,
  timeRangeText,
  tokensText,
  triggerText,
} from '../components/task/taskShared'
import texts from '../components/task/texts.json'
import type { TaskRunGlobalItem, TaskRunItem } from '../types'

const t = texts
const c = t.catalog
const d = t.detail

const route = useRoute()
const router = useRouter()
const chat = useChatStore()
const toast = useToast()

const runId = computed(() => Number(route.params.id))
const item = ref<TaskRunGlobalItem | null>(null)
const recent = ref<TaskRunItem[]>([])
const loading = ref(true)
const errorText = ref('')
const tab = ref('overview')

const tabs = computed(() => [
  { key: 'overview', label: d.run_tab_overview },
  { key: 'trace', label: item.value?.session_id ? d.run_tab_trace_with.replace('{id}', String(item.value.session_id)) : d.run_tab_trace },
  { key: 'error', label: d.run_tab_error },
])

/** 单读 + 同任务最近 8 次（第二条依赖第一条回到的 task_id，同一批 loading 内串行） */
async function fetchAll(): Promise<void> {
  loading.value = true
  errorText.value = ''
  try {
    const run = await getRun(runId.value)
    item.value = run
    recent.value = []
    try {
      const page = await listTaskRuns(run.task_id, 1, 8)
      recent.value = page.items
    } catch {
      // 最近 8 次拉不到不阻断详情：概览小节空态兜（错误面板只由主接口驱动）
    }
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    errorText.value = code === BIZ.NOT_FOUND ? d.run_not_found : taskErrorText(code)
  } finally {
    loading.value = false
  }
}

onMounted(() => void fetchAll())
watch(runId, () => void fetchAll())

function back(): void {
  void router.push('/dev/tasks')
}

/** 同任务其它运行：整页换对象（route 变 → watch 重取），不退到列表 */
function openRun(id: number): void {
  if (id !== runId.value) void router.push(`/dev/tasks/runs/${id}`)
}

/** 该任务全部运行：任务名随 query 带过去，历史页标题就不用再单读一次 GET /tasks/{id} */
function goAllRuns(): void {
  const run = item.value
  if (!run) return
  void router.push({ path: `/dev/cron/${run.task_id}/runs`, query: { name: run.task_name } })
}

const title = computed(() => {
  const run = item.value
  if (!run) return ''
  return d.run_title.replace('{task}', run.task_name).replace('{id}', String(run.id))
})

const subtitle = computed(() => {
  const run = item.value
  if (!run) return ''
  return d.run_hero_sub
    .replace('{time}', timeRangeText(run.started_at, run.finished_at))
    .replace('{latency}', runLatencyText(run))
    .replace('{task}', d.id_prefix.replace('{id}', String(run.task_id)))
})

const statusTags = computed<CatalogTag[]>(() => {
  const run = item.value
  if (!run) return []
  const tags: CatalogTag[] = [
    { text: runStatusText(run.status), tone: runStatusTone(run.status) },
    { text: triggerText(run.trigger) },
  ]
  if (run.task_enabled === false) tags.push({ text: d.run_task_disabled_flag, tone: 'warn' })
  return tags
})

/** 「这一次运行做了什么」：按 status/trigger 给一句人话（任务种类接口不回，故 041 口径单独一行讲清） */
const didText = computed(() => {
  const run = item.value
  if (!run) return ''
  const start = fmtDateTime(run.started_at)
  const fill = (tpl: string) =>
    tpl.replace('{trigger}', triggerText(run.trigger)).replace('{start}', start).replace('{end}', run.finished_at ? fmtDateTime(run.finished_at) : c.runs_time_ongoing)
  if (run.status === 'missed') return d.run_did_missed.replace('{start}', start)
  if (run.status === 'running') return d.run_did_running
  if (run.status === 'error') return fill(d.run_did_error)
  if (run.status === 'timeout') return fill(d.run_did_timeout)
  return fill(d.run_did_success)
})

const sessionNote = computed(() => {
  const run = item.value
  if (!run) return ''
  return run.session_id === null
    ? d.run_did_no_session
    : d.run_did_session.replace('{id}', String(run.session_id))
})

const tokensValue = computed(() => {
  const run = item.value
  if (!run) return ''
  const text = tokensText(run)
  return text === t.runs.tokens_none ? d.run_kv_tokens_none : text
})

const artifactsValue = computed(() => {
  const run = item.value
  if (!run) return ''
  return run.artifact_count === null || run.artifact_count === 0
    ? d.run_kv_artifacts_zero
    : artifactsText(run)
})

const sessionValue = computed(() => {
  const run = item.value
  if (!run) return ''
  return run.session_id === null ? c.runs_no_session : d.run_kv_session_ok.replace('{id}', String(run.session_id))
})

/** 查看会话：与列表行同原语（chat.openTaskSession → /chat 只读回放）；NULL 不给按钮、不发请求 */
const opening = ref(false)
async function openSession(): Promise<void> {
  const run = item.value
  if (!run || run.session_id === null || opening.value) return
  opening.value = true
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
    opening.value = false
  }
}
</script>

<template>
  <CatalogDetail
    :title="title"
    :subtitle="subtitle"
    :status-tags="statusTags"
    :icon-path="CAT_ICON.task"
    :icon-class="item && (item.status === 'error' || item.status === 'timeout') ? 'text-[#c0342b]' : CAT_ICON_CLASS.task"
    :tabs="tabs"
    :back-label="d.run_back"
    :loading="loading"
    :loading-text="t.page.loading"
    :error-text="errorText"
    v-model:tab="tab"
    @back="back"
    @retry="fetchAll"
  >
    <!-- hero 操作组：只读三件（查看会话 / 该任务全部运行 / 定时任务详情），不放任何写动作 -->
    <template #actions>
      <template v-if="item">
        <button
          v-if="item.session_id !== null"
          type="button"
          class="cat-btn cat-btn--dark"
          :disabled="opening"
          @click="openSession"
        >
          {{ d.run_op_session }}
        </button>
        <span v-else class="cat-tag bg-sidebar text-ink-secondary">{{ c.runs_no_session }}</span>
        <button type="button" class="cat-btn" @click="goAllRuns">
          {{ d.run_op_all_runs }}
        </button>
        <button type="button" class="cat-btn" @click="router.push(`/dev/cron/${item.task_id}`)">
          {{ d.run_op_task_detail }}
        </button>
      </template>
    </template>

    <template #content>
      <!-- 概览：这一次运行做了什么 + 同任务最近 8 次 -->
      <template v-if="tab === 'overview' && item">
        <div class="cat-sec">
          <div class="cat-sec__h">{{ d.run_sec_did }}</div>
          <div class="cat-sec__b">
            <p>{{ didText }}</p>
            <p class="mt-1.5">{{ sessionNote }}</p>
            <p class="mt-1.5 text-[12px] text-ink-faint">{{ d.run_did_collect_note }}</p>
          </div>
        </div>
        <div class="cat-sec">
          <div class="cat-sec__h">
            {{ d.run_sec_recent }}<span>{{ d.run_sec_recent_hint }}</span>
          </div>
          <div class="cat-sec__b">
            <div v-if="recent.length === 0" class="text-ink-faint">{{ d.run_sec_recent_empty }}</div>
            <table v-else class="tbl w-full border-collapse text-[12px]">
              <thead>
                <tr class="text-left text-[11px] text-ink-faint">
                  <th class="px-2 py-1.5 font-medium">{{ d.run_col_run }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.runs.col_started_at }}</th>
                  <th class="px-2 py-1.5 font-medium">{{ t.runs.col_status }}</th>
                  <th class="px-2 py-1.5 text-right font-medium">{{ t.runs.col_latency }}</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in recent"
                  :key="row.id"
                  class="border-t border-line"
                  :class="row.id === item.id ? 'bg-sidebar' : ''"
                >
                  <td class="px-2 py-1.5">
                    <button type="button" class="font-mono text-primary hover:underline" @click="openRun(row.id)">
                      {{ d.id_prefix.replace('{id}', String(row.id)) }}
                    </button>
                    <span v-if="row.id === item.id" class="cat-tag ml-1 bg-muted text-ink-faint">{{ d.run_current_flag }}</span>
                  </td>
                  <td class="px-2 py-1.5 font-mono text-ink-secondary">{{ fmtDateTime(row.started_at) }}</td>
                  <td class="px-2 py-1.5">
                    <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(row.status)">
                      {{ runStatusText(row.status) }}
                    </span>
                  </td>
                  <td class="px-2 py-1.5 text-right font-mono text-ink-secondary">{{ runLatencyText(row) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </template>

      <!-- 执行留痕：同一件只读回放（SessionReplay），NULL 时给说明不给空壳 -->
      <template v-else-if="tab === 'trace' && item">
        <SessionReplay v-if="item.session_id !== null" :session-id="item.session_id" :banner="d.run_trace_banner" />
        <div v-else class="cat-state">{{ d.run_trace_none }}</div>
      </template>

      <!-- 错误：全文直出（最长 84 字，不做展开/收起） -->
      <template v-else-if="tab === 'error' && item">
        <div v-if="item.error_summary" class="cat-sec">
          <div class="cat-sec__h">
            {{ d.run_sec_error }}<span>{{ d.run_sec_error_note }}</span>
          </div>
          <div class="cat-sec__b break-words font-mono text-[12px] leading-[1.7] text-[#c0342b]">
            {{ item.error_summary }}
          </div>
        </div>
        <div v-else class="cat-state">{{ d.run_error_none }}</div>
      </template>
    </template>

    <!-- 右信息栏：列表撤掉的 tokens / 产物在这里给全，并写清空值原因 -->
    <template #aside>
      <div v-if="item" class="cat-kv">
        <div>
          <div class="cat-kv__k">{{ d.run_kv_run }}</div>
          <div class="cat-kv__v font-mono">{{ d.id_prefix.replace('{id}', String(item.id)) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_task }}</div>
          <div class="cat-kv__v font-mono">
            <button type="button" class="text-primary hover:underline" @click="goAllRuns">
              {{ d.id_prefix.replace('{id}', String(item.task_id)) }}
            </button>
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_trigger }}</div>
          <div class="cat-kv__v">{{ triggerText(item.trigger) }}（{{ item.trigger }}）</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_time }}</div>
          <div class="cat-kv__v font-mono text-[12px]">
            {{ fmtDateTime(item.started_at) }}
            <br />
            {{ item.finished_at ? fmtDateTime(item.finished_at) : c.runs_time_ongoing }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_latency }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ latencyText(item.latency_ms) }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_tokens }}</div>
          <div class="cat-kv__v font-mono text-[12px]" :class="{ 'font-normal text-ink-faint': tokensValue === d.run_kv_tokens_none }">
            {{ tokensValue }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_artifacts }}</div>
          <div class="cat-kv__v font-mono text-[12px]" :class="{ 'font-normal text-ink-faint': artifactsValue === d.run_kv_artifacts_zero }">
            {{ artifactsValue }}
          </div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_session }}</div>
          <div class="cat-kv__v font-mono text-[12px]">{{ sessionValue }}</div>
        </div>
        <div>
          <div class="cat-kv__k">{{ d.run_kv_task_state }}</div>
          <div class="cat-kv__v">{{ item.task_enabled === false ? c.status_disabled : c.status_enabled }}</div>
        </div>
      </div>
    </template>
  </CatalogDetail>
</template>
