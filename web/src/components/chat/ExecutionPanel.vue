<script setup lang="ts">
/**
 * 执行面板（2026-09-06 三栏新建对话改版：右栏）。
 * - 展示最近任务栏联动选中会话的执行摘要：
 *   执行进程（工具调用步骤）/ 产出物（结构化产物，随会话归档，可供知识库引用）/ 调用的技能
 * - 数据=GET /chat/sessions/{id}/messages 最近 50 条回放聚合（只读直连，不写 chat store，
 *   不影响当前对话状态）；回放口径 assistant 行内嵌 artifacts（D4-8）
 * - @code 词元口径与后端 D10-21 同源；打开会话入口在左栏（点击历史会话直接打开）
 * - 收缩态（2026-09-10）：右上角按钮向右收成 48px 竖条，点击竖条展开；
 *   组件内实现，欢迎/预览/会话三态全部生效；收缩不阻会话消息回放
 */
import { computed, ref, watch } from 'vue'
import { getSessionMessages } from '../../api/chat'
import { doneDisplayOf } from '../../stores/chat'
import chatTexts from './texts.json'
import type {
  ArtifactOut,
  ChatMessageContent,
  ChatMessageOut,
  ChatSessionSummary,
  ToolCallContent,
} from '../../types'

const props = defineProps<{ session: ChatSessionSummary | null; refreshKey?: number }>()
/** 收缩态上提到父级（第 3 期外壳）：会话头「详情」chip 与栏头收起钮共用同一开关 */
const collapsed = defineModel<boolean>('collapsed', { default: false })

const loading = ref(false)
const loadError = ref(false)
const msgs = ref<ChatMessageOut[]>([])

async function load(): Promise<void> {
  const s = props.session
  msgs.value = []
  loadError.value = false
  if (s === null) return
  loading.value = true
  try {
    const page = await getSessionMessages(s.id, undefined, 50)
    msgs.value = page.items
  } catch {
    loadError.value = true
  } finally {
    loading.value = false
  }
}

// 会话切换或轮次完成（refreshKey 递增，2026-09-07 对话态保留右栏）都重放聚合
watch(
  () => [props.session?.id, props.refreshKey ?? 0],
  () => {
    void load()
  },
  { immediate: true },
)

/** 工具调用步骤（tool 行消息；正序展示最近 8 条，超出一并给总数） */
const steps = computed(() => {
  const out: {
    key: number
    phase: 'ok' | 'error'
    display: string
    rowCount: number | null
    latencyMs: number | null
  }[] = []
  for (const m of msgs.value) {
    if (m.role !== 'tool') continue
    const c = m.content as ToolCallContent
    out.push({
      key: m.id,
      phase: c.status === 'ok' ? 'ok' : 'error',
      display: doneDisplayOf(c.display),
      rowCount: c.row_count,
      latencyMs: c.latency_ms,
    })
  }
  return out
})
const stepsShown = computed(() => steps.value.slice(-8))

/** 产出物（assistant 行内嵌 artifacts，回放原子性口径） */
const artifacts = computed<ArtifactOut[]>(() => {
  const out: ArtifactOut[] = []
  for (const m of msgs.value) {
    if (m.role !== 'assistant' || !m.artifacts) continue
    out.push(...m.artifacts)
  }
  return out
})

/** 调用的技能：user 消息文本中的 @code 词元（词边界，与后端 D10-21 解析同源） */
const SKILL_RE = /@([a-z0-9][a-z0-9-]{0,49})(?![\w-])/g
const skillCodes = computed<string[]>(() => {
  const seen = new Set<string>()
  for (const m of msgs.value) {
    if (m.role !== 'user') continue
    const text = (m.content as ChatMessageContent).text ?? ''
    for (const match of text.matchAll(SKILL_RE)) {
      const idx = match.index ?? 0
      if (idx > 0 && /[\w-]/.test(text[idx - 1] ?? '')) continue
      seen.add(match[1] ?? '')
    }
  }
  seen.delete('')
  return [...seen]
})

/** 工具名 → 调用次数（技能之外的工具调用概览，「等」覆盖项） */
const toolCounts = computed(() => {
  const counts = new Map<string, number>()
  for (const m of msgs.value) {
    if (m.role !== 'tool') continue
    const c = m.content as ToolCallContent
    counts.set(c.tool, (counts.get(c.tool) ?? 0) + 1)
  }
  return [...counts.entries()].map(([tool, count]) => ({ tool, count }))
})

/** 相对时间（与最近任务栏同口径） */
function relativeTime(iso: string): string {
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const diff = Date.now() - t
  if (diff < 60 * 1000) return '刚刚'
  if (diff < 60 * 60 * 1000) return `${Math.floor(diff / (60 * 1000))} 分钟前`
  if (diff < 24 * 60 * 60 * 1000) return `${Math.floor(diff / (60 * 60 * 1000))} 小时前`
  if (diff < 7 * 24 * 60 * 60 * 1000) return `${Math.floor(diff / (24 * 60 * 60 * 1000))} 天前`
  const d = new Date(t)
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
</script>

<template>
  <!-- 收缩态：48px 竖条（贴右缘），点击展开 -->
  <div
    v-if="collapsed"
    class="hidden w-12 shrink-0 flex-col items-center border-l border-line bg-white pt-4 xl:flex"
  >
    <button
      type="button"
      title="展开执行面板"
      class="flex flex-col items-center gap-2 rounded-control px-1.5 py-2.5 text-ink-faint transition-colors hover:bg-primary-light hover:text-primary"
      @click="collapsed = false"
    >
      <svg
        viewBox="0 0 24 24"
        class="h-4 w-4"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
      ><path d="M15 6l-6 6 6 6" /></svg>
      <span class="text-[12px] leading-none [writing-mode:vertical-rl]">执行面板</span>
    </button>
  </div>

  <!-- 展开态：300px 完整栏 -->
  <div v-else class="hidden w-[300px] shrink-0 flex-col border-l border-line bg-white xl:flex">
    <!-- 栏头：执行面板标题 + 右上角向右收缩 -->
    <div class="flex h-12 shrink-0 items-center pl-5 pr-3">
      <div class="text-[15px] font-semibold text-ink">执行面板</div>
      <div class="flex-1"></div>
      <button
        type="button"
        title="收起执行面板"
        class="rounded-control p-1.5 text-ink-faint transition-colors hover:bg-primary-light hover:text-ink"
        @click="collapsed = true"
      >
        <svg
          viewBox="0 0 24 24"
          class="h-4 w-4"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        ><path d="M9 6l6 6-6 6" /></svg>
      </button>
    </div>

    <!-- 未选中/无会话空态 -->
    <div
      v-if="session === null"
      class="px-5 py-10 text-center text-[13px] leading-6 text-ink-faint"
    >
      暂无执行记录
      <br />发起对话或选择最近任务后，这里展示执行进程、产出物与调用的技能
    </div>

    <template v-else>
      <!-- 选中会话概要 -->
      <div class="mx-3 mb-1 shrink-0 rounded-[12px] bg-primary-light px-3.5 py-3">
        <div class="flex items-center gap-1.5">
          <span class="min-w-0 flex-1 truncate text-[13px] font-semibold text-ink">{{ session.title }}</span>
          <span
            v-if="session.source === 'task'"
            class="shrink-0 rounded-full bg-primary-light px-1.5 py-px text-[10px] font-medium text-primary"
          >
            {{ chatTexts.task.badge }}
          </span>
        </div>
        <div class="mt-1 flex items-center gap-1.5 text-[11px] text-ink-faint">
          <span class="min-w-0 truncate">{{ session.agent_name }}</span>
          <span class="shrink-0">·</span>
          <span class="shrink-0">{{ session.message_count }} 条消息</span>
          <span class="shrink-0">·</span>
          <span class="shrink-0">{{ relativeTime(session.updated_at) }}</span>
        </div>
      </div>

      <!-- 内容区（滚动） -->
      <div class="min-h-0 flex-1 overflow-y-auto px-4 pb-3">
        <!-- 加载中 / 失败 -->
        <div v-if="loading" class="py-10 text-center text-[13px] text-ink-faint">加载中…</div>
        <div v-else-if="loadError" class="py-10 text-center">
          <div class="text-[13px] text-ink-faint">执行记录加载失败</div>
          <button
            type="button"
            class="mt-2 text-[12px] text-primary hover:underline"
            @click="load()"
          >
            点击重试
          </button>
        </div>

        <template v-else>
          <!-- 执行进程 -->
          <div class="mt-2 mb-1 text-[12px] font-semibold text-ink-secondary">执行进程</div>
          <div
            v-if="steps.length === 0"
            class="rounded-[10px] border border-dashed border-line px-3 py-3 text-[12px] text-ink-faint"
          >
            本会话未调用工具，模型直接作答
          </div>
          <div v-else class="flex flex-col gap-1.5">
            <div
              v-for="step in stepsShown"
              :key="step.key"
              class="flex items-start gap-2 rounded-[10px] border border-line px-3 py-2"
            >
              <svg
                v-if="step.phase === 'ok'"
                viewBox="0 0 24 24"
                class="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#12805c]"
                fill="none"
                stroke="currentColor"
                stroke-width="2.5"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M20 6 9 17l-5-5" />
              </svg>
              <svg
                v-else
                viewBox="0 0 24 24"
                class="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#c0342b]"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
              >
                <circle cx="12" cy="12" r="9" />
                <path d="M12 8v4M12 16h.01" />
              </svg>
              <div class="min-w-0 flex-1">
                <div class="truncate text-[12px] text-ink">{{ step.display }}</div>
                <div v-if="step.rowCount !== null || step.latencyMs !== null" class="mt-0.5 text-[11px] text-ink-faint">
                  <span v-if="step.rowCount !== null">{{ step.rowCount }} 行</span>
                  <span v-if="step.rowCount !== null && step.latencyMs !== null"> · </span>
                  <span v-if="step.latencyMs !== null">{{ step.latencyMs }}ms</span>
                </div>
              </div>
            </div>
            <div v-if="steps.length > stepsShown.length" class="text-center text-[11px] text-ink-faint">
              仅展示最近 {{ stepsShown.length }} 次调用
            </div>
          </div>

          <!-- 产出物 -->
          <div class="mt-4 mb-1 text-[12px] font-semibold text-ink-secondary">产出物</div>
          <div
            v-if="artifacts.length === 0"
            class="rounded-[10px] border border-dashed border-line px-3 py-3 text-[12px] text-ink-faint"
          >
            本会话无结构化产物
          </div>
          <div v-else class="flex flex-col gap-1.5">
            <div
              v-for="a in artifacts"
              :key="a.id"
              class="flex items-center gap-2 rounded-[10px] border border-line px-3 py-2"
            >
              <svg
                viewBox="0 0 24 24"
                class="h-3.5 w-3.5 shrink-0 text-primary"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
              ><rect x="4" y="3" width="16" height="18" rx="2" /><path d="M8 8h8M8 12h8M8 16h5" /></svg>
              <span class="min-w-0 flex-1 truncate text-[12px] text-ink">{{ a.title }}</span>
              <span class="shrink-0 text-[11px] text-ink-faint">{{ a.row_count }} 行</span>
              <span
                v-if="a.truncated"
                class="shrink-0 rounded-full bg-[#fff7e6] px-1.5 py-px text-[10px] font-medium text-[#b25e09]"
              >截断</span>
            </div>
            <div class="px-1 text-[11px] leading-5 text-ink-faint">结构化产物随会话归档，可供知识库引用</div>
          </div>

          <!-- 调用的技能 -->
          <div class="mt-4 mb-1.5 text-[12px] font-semibold text-ink-secondary">调用的技能</div>
          <div
            v-if="skillCodes.length === 0 && toolCounts.length === 0"
            class="rounded-[10px] border border-dashed border-line px-3 py-3 text-[12px] text-ink-faint"
          >
            未调用技能
          </div>
          <div v-else class="flex flex-wrap gap-1.5">
            <span
              v-for="code in skillCodes"
              :key="`skill-${code}`"
              class="rounded-full bg-primary-light px-2.5 py-1 text-[11px] font-medium text-primary"
            >
              @{{ code }}
            </span>
            <span
              v-for="tc in toolCounts"
              :key="`tool-${tc.tool}`"
              class="rounded-full border border-line px-2.5 py-1 text-[11px] text-ink-secondary"
            >
              {{ tc.tool }}<template v-if="tc.count > 1"> ×{{ tc.count }}</template>
            </span>
          </div>

          <!-- 聚合口径说明 -->
          <div class="mt-4 px-1 text-center text-[11px] text-ink-faint">基于最近 50 条消息聚合</div>
        </template>
      </div>
    </template>
  </div>
</template>
