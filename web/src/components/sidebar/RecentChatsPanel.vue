<script setup lang="ts">
/**
 * 侧栏「最近」段（第 10 期，设计稿 P02/P03）：会话历史并入主侧栏，按
 * 置顶 / 今天 / 前 7 天 / 更早 分组（与最近任务栏同一自然日口径）。
 * 设计稿把「最近任务栏与历史页合并为同一处」——ChatGPT 皮下侧栏即会话列表，
 * 不再另起一列（RecentTasksPanel 在该皮下由 main.css 隐藏）。
 * 数据源=chat store sessions（与 /dev/history 同源）；点击=openSession 直开。
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { chatErrorText, useChatStore } from '../../stores/chat'
import { useToast } from '../../composables/useToast'
import { ApiError } from '../../api/http'
import chatTexts from '../chat/texts.json'
import type { ChatSessionSummary } from '../../types'

const chat = useChatStore()
const router = useRouter()
const toast = useToast()
// 第 17 期：默认收缩（用户拍板）——只露出「最近」组头，点击展开列表
const open = ref(false)
const listRef = ref<HTMLElement | null>(null)

function dayDiff(iso: string): number {
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return Number.MAX_SAFE_INTEGER
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  return Math.floor((today.getTime() - new Date(t).setHours(0, 0, 0, 0)) / 86400000)
}

/** 空组不渲染；组内保持服务端顺序（置顶优先 + updated_at 倒序） */
const groups = computed(() => {
  const pinned = chat.sessions.filter((s) => s.is_pinned)
  const rest = chat.sessions
    .filter((s) => !s.is_pinned)
    .map((s) => ({ s, d: dayDiff(s.updated_at) }))
  const pick = (test: (d: number) => boolean) => rest.filter((r) => test(r.d)).map((r) => r.s)
  return [
    { label: chatTexts.recent.group_pinned, items: pinned },
    { label: chatTexts.recent.group_today, items: pick((d) => d <= 0) },
    { label: chatTexts.recent.group_week, items: pick((d) => d > 0 && d < 7) },
    { label: chatTexts.recent.group_earlier, items: pick((d) => d >= 7) },
  ].filter((g) => g.items.length > 0)
})

/** 侧栏一行只放标题（ChatGPT 侧栏口径：无副标行），整段最多 20 行，其余走历史页 */
const shown = computed(() => groups.value.map((g) => ({ label: g.label, items: g.items.slice(0, 20) })))

function onScroll(): void {
  const el = listRef.value
  if (!el) return
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 60) chat.loadMoreSessions()
}

async function onOpen(s: ChatSessionSummary): Promise<void> {
  chat.previewMode = false
  try {
    await chat.openSession(s.id)
    void router.push('/chat')
  } catch (e) {
    toast.show(e instanceof ApiError ? chatErrorText(e.code) : chatErrorText(-1), 'error')
  }
}

onMounted(() => {
  if (!chat.sessionsLoaded && !chat.sessionsLoading) chat.fetchSessions().catch(() => {})
})
</script>

<template>
  <div v-if="groups.length > 0" class="mb-1.5">
    <div class="flex cursor-pointer items-center justify-between" @click="open = !open">
      <span class="text-[12px] font-semibold text-ink-faint">{{ chatTexts.recent.section }}</span>
      <span class="text-[11px] text-ink-faint">{{ open ? '▼' : '▶' }}</span>
    </div>
    <div
      v-show="open"
      ref="listRef"
      class="mt-1 max-h-[46vh] overflow-y-auto"
      @scroll.passive="onScroll"
    >
      <div v-for="grp in shown" :key="grp.label">
        <div class="px-1 pb-1 pt-2 text-[11px] font-semibold tracking-[0.4px] text-ink-faint">
          {{ grp.label }}
        </div>
        <button
          v-for="s in grp.items"
          :key="s.id"
          type="button"
          class="mb-0.5 block w-full truncate rounded-lg px-2 py-1.5 text-left text-nav transition-colors duration-150"
          :class="chat.sessionId === s.id ? 'nav-item-active' : 'text-ink-secondary hover:bg-primary-light'"
          :title="s.title"
          @click="onOpen(s)"
        >
          {{ s.title }}
        </button>
      </div>
    </div>
  </div>
</template>
