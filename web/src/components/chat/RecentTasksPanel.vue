<script setup lang="ts">
/**
 * 最近任务栏（2026-09-06 三栏新建对话改版：左栏）。
 * - 数据源=会话历史（chat store sessions，与 /dev/history 历史会话页同源同契约）
 * - 点击=直接打开该会话续聊（openSession，历史会话页同款语义）；选中高亮跟随右栏
 *   执行面板所展示的会话（默认最近一条）
 * - 「查看全部」→ /dev/history（历史会话管理页保留：重命名/置顶/删除仍走原页）
 * - 滚动加载沿用 chat.loadMoreSessions（每页 20，置顶优先 + updated_at 倒序）
 * - 收缩态（2026-09-07 拍板）：默认收成 48px 竖条，点击展开 / 栏头按钮收起；
 *   收缩不阻会话拉取（右栏执行面板默认选中仍依赖 sessions 就绪）
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useChatStore } from '../../stores/chat'
import chatTexts from './texts.json'
import type { ChatSessionSummary } from '../../types'

const props = defineProps<{
  selectedId: number | null
  /** 2026-10-03 方案 A：企业应用态通用智能体条目放开最近任务——只列该 agent 的
   *  本人会话（agent_code 精确过滤）；缺省=开发态全量（行为零变化） */
  agentFilter?: string
}>()
const emit = defineEmits<{ open: [summary: ChatSessionSummary] }>()

const chat = useChatStore()
const router = useRouter()
const listRef = ref<HTMLElement | null>(null)
const collapsed = ref(true)

/** 应用条目过滤态：列表按 agent_code 收窄 + 隐藏「查看全部」（/dev/history 挂 menu:dev，业务用户不可达） */
const visibleSessions = computed(() =>
  props.agentFilter ? chat.sessions.filter(s => s.agent_code === props.agentFilter) : chat.sessions,
)

/** 时间分组（第 3 期外壳）：置顶优先，其余按 今天 / 前 7 天 / 更早（自然日口径，空组不渲染） */
function dayDiff(iso: string): number {
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return Number.MAX_SAFE_INTEGER
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.floor((today.getTime() - new Date(t).setHours(0, 0, 0, 0)) / 86400000)
}

const groupedSessions = computed(() => {
  const pinned = visibleSessions.value.filter((s) => s.is_pinned)
  const rest = visibleSessions.value
    .filter((s) => !s.is_pinned)
    .map((s) => ({ s, d: dayDiff(s.updated_at) }))
  const pick = (test: (d: number) => boolean) => rest.filter((r) => test(r.d)).map((r) => r.s)
  const buckets = [
    { label: chatTexts.recent.group_pinned, items: pinned },
    { label: chatTexts.recent.group_today, items: pick((d) => d <= 0) },
    { label: chatTexts.recent.group_week, items: pick((d) => d > 0 && d < 7) },
    { label: chatTexts.recent.group_earlier, items: pick((d) => d >= 7) },
  ]
  return buckets.filter((b) => b.items.length > 0)
})

/** 相对时间（与历史会话页同口径，UI 框架层常量，A2 扫描白名单豁免项） */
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

function onScroll(): void {
  const el = listRef.value
  if (!el) return
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 60) {
    chat.loadMoreSessions()
  }
}

onMounted(() => {
  if (!chat.sessionsLoaded && !chat.sessionsLoading) {
    chat.fetchSessions().catch(() => {})
  }
})
</script>

<template>
  <!-- 收缩态（默认）：48px 竖条，点击展开 -->
  <div v-if="collapsed" class="recent-tasks-col hidden w-12 shrink-0 flex-col items-center border-r border-line bg-side pt-4 lg:flex">
    <button
      type="button"
      title="展开最近任务"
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
      ><path d="M9 6l6 6-6 6" /></svg>
      <span class="text-[12px] leading-none [writing-mode:vertical-rl]">最近任务</span>
    </button>
  </div>

  <!-- 展开态：248px 完整栏 -->
  <div v-else class="recent-tasks-col hidden w-[248px] shrink-0 flex-col border-r border-line bg-side lg:flex">
    <!-- 栏头：收起钮 + 标题 + 查看全部 -->
    <div class="flex h-12 shrink-0 items-center justify-between pl-3 pr-3">
      <div class="flex items-center">
        <button
          type="button"
          title="收起"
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
          ><path d="M15 6l-6 6 6 6" /></svg>
        </button>
        <div class="text-[15px] font-semibold text-ink">最近任务</div>
      </div>
      <button
        v-if="!agentFilter"
        type="button"
        class="rounded-control px-2 py-1 text-[12px] text-ink-faint transition-colors hover:bg-primary-light hover:text-primary"
        @click="router.push('/dev/history')"
      >
        查看全部
      </button>
    </div>

    <!-- 列表（滚动加载） -->
    <div ref="listRef" class="min-h-0 flex-1 overflow-y-auto px-2.5 pb-3" @scroll.passive="onScroll">
      <div v-if="chat.sessionsLoading && !chat.sessionsLoaded" class="py-10 text-center text-[13px] text-ink-faint">
        加载中…
      </div>

      <div v-else-if="chat.sessionsLoaded && visibleSessions.length === 0" class="px-3 py-10 text-center text-[13px] leading-6 text-ink-faint">
        暂无历史任务
        <br />发起对话后在此展示
      </div>

      <template v-else>
        <div v-for="grp in groupedSessions" :key="grp.label">
          <div class="px-3 pb-1 pt-3 text-[11px] font-semibold tracking-[0.4px] text-ink-faint">
            {{ grp.label }}
          </div>
          <button
            v-for="s in grp.items"
            :key="s.id"
            type="button"
            class="mb-0.5 block w-full rounded-[10px] px-3 py-2.5 text-left transition-colors duration-150"
            :class="selectedId === s.id ? 'bg-primary-light' : 'hover:bg-primary-light'"
            @click="emit('open', s)"
          >
            <div class="flex items-center gap-1.5">
              <svg
                v-if="s.is_pinned"
                viewBox="0 0 24 24"
                class="h-3 w-3 shrink-0 text-primary"
                fill="currentColor"
              ><path d="M14 3l7 7-3 1-4 8-2-2 4-8 1-3-3-3zM5 21l6-6" /></svg>
              <span class="min-w-0 flex-1 truncate text-[13px] font-medium text-ink">{{ s.title }}</span>
              <span
                v-if="s.source === 'task'"
                class="shrink-0 rounded-full bg-primary-light px-1.5 py-px text-[10px] font-medium text-primary"
              >
                {{ chatTexts.task.badge }}
              </span>
            </div>
            <div class="mt-1 flex items-center gap-1.5 text-[11px] text-ink-faint">
              <span class="min-w-0 truncate">{{ s.agent_name }}</span>
              <span class="shrink-0">·</span>
              <span class="shrink-0">{{ s.message_count }} 条</span>
              <span class="shrink-0">·</span>
              <span class="shrink-0">{{ relativeTime(s.updated_at) }}</span>
            </div>
          </button>
        </div>

        <div v-if="chat.sessionsLoading && chat.sessionsLoaded" class="py-2 text-center text-[11px] text-ink-faint">
          加载中…
        </div>
      </template>
    </div>
  </div>
</template>
