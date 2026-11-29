<script setup lang="ts">
/**
 * 工具活动行（2026-10-14 第 2 期对话面改版，设计稿合并版 P03/P04）：
 * 连续多次工具调用聚合为一行「{在途 display | 已完成 N 个步骤} · N 项 · M 行 [实时/完成]」，
 * 展开逐条明细（ToolCallBlock 行，各自可再展开调用详情）。替换改版前「每次调用一个独立气泡块」。
 * 展开策略：有在途调用自动摊开（看得到实时进度），全部结束后自动收起（不占正文视线）；
 * 用户手动点过则以手动态为准（manual 记忆本次会话内该组的开关）。
 * 文案全部来自 texts.json（UI 框架层常量）。
 */
import { computed, ref } from 'vue'
import type { ToolCallUi } from '../../stores/chat'
import ToolCallBlock from './ToolCallBlock.vue'
import texts from './texts.json'

const props = defineProps<{ calls: ToolCallUi[] }>()

const t = texts
const manual = ref<boolean | null>(null)

const running = computed(() => props.calls.find((c) => c.phase === 'running') ?? null)
const failedCount = computed(() => props.calls.filter((c) => c.phase === 'error').length)
const stoppedCount = computed(() => props.calls.filter((c) => c.phase === 'stopped').length)
const rowCount = computed(() =>
  props.calls.reduce((sum, c) => sum + (c.rowCount ?? 0), 0),
)

/** 标题：在途用服务端 display（已含「正在…名称…」），收尾用中性「已完成 N 个步骤」 */
const title = computed(() =>
  running.value !== null ? running.value.display : t.activity.done_title.replace('{n}', String(props.calls.length)),
)

const summary = computed(() => {
  const parts = [`${props.calls.length}${t.activity.unit_items}`]
  if (rowCount.value > 0) parts.push(`${rowCount.value.toLocaleString('en-US')}${t.activity.unit_rows}`)
  const text = t.activity.rows_prefix + parts.join(' · ')
  if (failedCount.value > 0) return text + t.activity.fail_suffix.replace('{k}', String(failedCount.value))
  if (stoppedCount.value > 0) return text + t.activity.stopped_suffix
  return text
})

const open = computed(() => manual.value ?? running.value !== null)

function toggle(): void {
  manual.value = !open.value
}
</script>

<template>
  <div class="w-full">
    <button
      type="button"
      class="flex w-full items-center gap-2 rounded-control px-1 py-1 text-left text-[13px] transition-colors hover:bg-primary-light"
      :title="open ? t.activity.collapse_title : t.activity.expand_title.replace('{n}', String(calls.length))"
      :aria-expanded="open"
      @click="toggle"
    >
      <svg
        viewBox="0 0 24 24"
        class="h-3.5 w-3.5 shrink-0 text-ink-faint transition-transform duration-200"
        :class="open ? 'rotate-90' : ''"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        stroke-linejoin="round"
      >
        <path d="m9 6 6 6-6 6" />
      </svg>
      <span class="min-w-0 shrink truncate font-medium text-ink">{{ title }}</span>
      <span class="min-w-0 flex-1 truncate text-ink-faint">{{ summary }}</span>
      <span
        class="shrink-0 rounded-full border px-1.5 py-[1px] text-[11px] leading-4"
        :class="failedCount > 0 ? 'border-[#f5c2c7] text-[#c0342b]' : running ? 'border-line text-ink-secondary' : 'border-line text-ink-faint'"
      >
        {{ running ? t.activity.tag_live : t.activity.tag_done }}
      </span>
    </button>

    <div v-if="open" class="ml-[13px] mt-0.5 border-l border-line pl-2">
      <ToolCallBlock v-for="call in calls" :key="call.toolCallId" :call="call" />
    </div>
  </div>
</template>
