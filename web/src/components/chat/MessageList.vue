<script setup lang="ts">
/**
 * 消息流容器（PRD 5.2/5.4）：
 * - 滚动跟随：新 delta 到达时若用户在底部则跟随；用户上翻暂停跟随并出现「回到底部」浮钮
 * - 上拉加载更早：滚动近顶部且有更早消息时分页加载（before_seq），prepend 后保持滚动位置
 * 「回到底部」「加载更早的消息…」为 UI 框架层常量（A2 扫描白名单豁免项，非目录元数据）。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useChatStore } from '../../stores/chat'
import type { ChatUiMessage, ToolCallUi } from '../../stores/chat'
import GenProgress from './GenProgress.vue'
import MessageBubble from './MessageBubble.vue'
import ToolActivity from './ToolActivity.vue'

const chat = useChatStore()

/** 渲染行：连续的 tool 消息合并为一个工具活动组（第 2 期对话面改版，替代逐条独立气泡块） */
type RenderRow =
  | { kind: 'msg'; key: number; msg: ChatUiMessage }
  | { kind: 'tools'; key: string; calls: ToolCallUi[] }

const rows = computed<RenderRow[]>(() => {
  const out: RenderRow[] = []
  for (const m of chat.messages) {
    if (m.role === 'tool' && m.toolCall) {
      const prev = out[out.length - 1]
      if (prev && prev.kind === 'tools') prev.calls.push(m.toolCall)
      else out.push({ kind: 'tools', key: `tools-${m.localId}`, calls: [m.toolCall] })
    } else {
      out.push({ kind: 'msg', key: m.localId, msg: m })
    }
  }
  return out
})

const listRef = ref<HTMLElement | null>(null)
/** 是否跟随滚动（用户在底部时 true；上翻暂停） */
const follow = ref(true)
const showBackBottom = ref(false)

const NEAR_BOTTOM_PX = 80
const NEAR_TOP_PX = 40

function scrollToBottom(smooth = false): void {
  nextTick(() => {
    const el = listRef.value
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  })
}

// 新消息追加（发送/回放）→ 底部跟随
watch(
  () => chat.messages.length,
  () => {
    if (follow.value) scrollToBottom()
  },
)

// 流式文本增长（50ms 合帧 flush 后 text 变长）→ 底部跟随
watch(
  () => {
    const last = chat.messages[chat.messages.length - 1]
    return last ? last.text.length : 0
  },
  () => {
    if (follow.value) scrollToBottom()
  },
)

// 工具轮间隙提示行出现/消失（round 事件）→ 底部跟随
watch(
  () => chat.roundNo,
  () => {
    if (follow.value) scrollToBottom()
  },
)

function onScroll(): void {
  const el = listRef.value
  if (!el) return
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX
  follow.value = nearBottom
  showBackBottom.value = !nearBottom
  // 上拉加载更早消息（保持滚动位置：prepend 后补偿高度差）
  if (el.scrollTop < NEAR_TOP_PX && chat.hasMoreMessages && !chat.loadingOlder) {
    const prevHeight = el.scrollHeight
    const prevTop = el.scrollTop
    chat.loadOlderMessages().then(() =>
      nextTick(() => {
        el.scrollTop = prevTop + (el.scrollHeight - prevHeight)
      }),
    )
  }
}

function backToBottom(): void {
  follow.value = true
  showBackBottom.value = false
  scrollToBottom(true)
}

onMounted(() => {
  scrollToBottom()
})
</script>

<template>
  <div class="relative min-h-0 flex-1">
    <div
      ref="listRef"
      class="h-full overflow-y-auto px-1 pb-2 pt-1 [scrollbar-gutter:stable_both-edges]"
      @scroll.passive="onScroll"
    >
      <!-- 消息列与输入卡同宽（chat-col 令牌：860 / ChatGPT 版式 768；画布打开时由 ChatHome
           在根上设 --chat-col-w:560px 一并收窄），mx-auto 中线对齐（both-edges 抵消滚动条占位） -->
      <div class="chat-col mx-auto flex w-full flex-col gap-4">
        <!-- 上拉加载指示（有更早消息时） -->
        <div v-if="chat.loadingOlder" class="py-1 text-center text-[12px] text-ghost">
          加载更早的消息…
        </div>
        <!-- 回合分组渲染（迭代 4 D4-7 布局 user → tool… → assistant）：
             连续 tool 行→一条工具活动行（第 2 期对话面改版），其余→气泡 -->
        <template v-for="row in rows" :key="row.key">
          <ToolActivity v-if="row.kind === 'tools'" :calls="row.calls" />
          <MessageBubble v-else :message="row.msg" />
        </template>
        <!-- 生成进度条（2026-09-12）：阶段标签 + 进度宽度 + 已用时计时——
             事件驱动轮流态（GenProgress 组件内自算），替换原 round 间隙三点提示 -->
        <GenProgress />
      </div>
    </div>

    <!-- 「回到底部」浮钮（上翻暂停跟随时出现） -->
    <button
      v-if="showBackBottom"
      type="button"
      title="回到底部"
      class="absolute bottom-4 left-1/2 flex h-9 w-9 -translate-x-1/2 items-center justify-center rounded-full border border-line bg-white text-ink-secondary shadow-pop transition-colors hover:text-primary"
      @click="backToBottom"
    >
      <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14M5 12l7 7 7-7" /></svg>
    </button>
  </div>
</template>
