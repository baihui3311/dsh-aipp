<script setup lang="ts">
/**
 * 工具调用行（2026-10-14 第 2 期对话面改版；迭代 4 PRD 5.1/D7、契约 §7.3 语义不变）：
 * 由「与消息同级的独立气泡块」改为 ToolActivity 活动行内的一条明细行——
 * - running：转圈 + display（「正在查询 {名称}…」，服务端组串）+「执行中…」
 * - ok：「已查询 {名称} · {row_count} 行 · {latency}ms」，点击展开 工具名/参数键值/行数/耗时/截断黄字
 * - error：红色「查询失败：{服务端一句话原因}」，展开见失败原因全文/失败对象/失败查询语句
 *   （三者均由服务端组装回传，前端不按 code 拼文案，无堆栈）
 * - stopped：置灰 + 「已停止」
 * 展开态为组件实例级（每组每行独立）。文案全部来自 texts.json（UI 框架层常量）。
 */
import { computed, ref } from 'vue'
import {
  doneDisplayOf,
  failureBriefOf,
  toolFailureText,
  type ToolCallUi,
} from '../../stores/chat'
import texts from './texts.json'

const props = defineProps<{ call: ToolCallUi }>()

const t = texts
const expanded = ref(false)

/** 参数键值摘要（args 已服务端脱敏：值 ≤50 字符，无凭据无行内容，D4-11） */
const argEntries = computed(() =>
  Object.entries(props.call.args).map(([key, value]) => ({
    key,
    value: value === null ? 'null' : typeof value === 'object' ? JSON.stringify(value) : String(value),
  })),
)

const doneTitle = computed(() => {
  const c = props.call
  const parts = [doneDisplayOf(c.display)]
  if (c.rowCount !== null) parts.push(`${c.rowCount}${t.tool.done_rows_unit}`)
  if (c.latencyMs !== null) parts.push(`${c.latencyMs}${t.tool.latency_unit}`)
  return parts.join(' · ')
})

/** 标题行：查询失败 + 服务端一句话原因（完整原因与失败语句见展开详情） */
const failureTitle = computed(() =>
  props.call.error !== null
    ? `${t.tool.failed_prefix}${failureBriefOf(props.call.error)}`
    : t.tool.err_fallback,
)

/** 展开详情：失败原因（全文）/ 失败对象 / 失败语句，缺项不渲染 */
const failureRows = computed(() => {
  const error = props.call.error
  const rows = [
    { label: t.tool.label_err_reason, value: error ? toolFailureText(error) : t.tool.err_fallback, mono: false },
    { label: t.tool.label_err_target, value: error?.target ?? '', mono: true },
    { label: t.tool.label_err_stmt, value: error?.statement ?? '', mono: true },
  ]
  return rows.filter((row) => row.value.trim() !== '')
})

const isError = computed(() => props.call.phase === 'error')

function toggle(): void {
  if (props.call.phase === 'ok' || props.call.phase === 'error') {
    expanded.value = !expanded.value
  }
}
</script>

<template>
  <div class="py-[2px]">
    <!-- 在途行：转圈 + display + 执行中 -->
    <div
      v-if="call.phase === 'running'"
      class="flex items-center gap-2 px-1 py-[3px] text-[12.5px] text-ink-secondary"
    >
      <svg
        viewBox="0 0 24 24"
        class="h-3.5 w-3.5 shrink-0 animate-spin text-primary"
        fill="none"
        stroke="currentColor"
        stroke-width="2.5"
        stroke-linecap="round"
      >
        <path d="M21 12a9 9 0 1 1-6.2-8.56" />
      </svg>
      <span class="min-w-0 flex-1 truncate">{{ call.display }}</span>
      <span class="shrink-0 text-ink-faint">{{ t.activity.running_hint }}</span>
    </div>

    <!-- 中断行：冻结 + 「已停止」 -->
    <div
      v-else-if="call.phase === 'stopped'"
      class="flex items-center gap-2 px-1 py-[3px] text-[12.5px] text-ink-faint"
    >
      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
        <rect x="6" y="6" width="12" height="12" rx="2" />
      </svg>
      <span class="min-w-0 flex-1 truncate">{{ call.display }}</span>
      <span class="shrink-0">{{ t.tool.stopped }}</span>
    </div>

    <!-- 完成/失败行：标题行 + 可展开明细 -->
    <template v-else>
      <button
        type="button"
        class="flex w-full items-center gap-2 rounded-md px-1 py-[3px] text-left text-[12.5px] transition-colors"
        :class="isError ? 'text-[#c0342b] hover:bg-[#fde8e8]' : 'text-ink-secondary hover:bg-primary-light'"
        :title="expanded ? t.tool.collapse_title : t.tool.expand_title"
        @click="toggle"
      >
        <svg
          v-if="!isError"
          viewBox="0 0 24 24"
          class="h-3.5 w-3.5 shrink-0 text-[#12805c]"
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
          class="h-3.5 w-3.5 shrink-0 text-[#c0342b]"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
        >
          <circle cx="12" cy="12" r="9" />
          <path d="M12 8v4M12 16h.01" />
        </svg>
        <span class="min-w-0 flex-1 truncate" :class="isError ? 'font-medium' : ''">
          {{ isError ? failureTitle : doneTitle }}
        </span>
        <svg
          viewBox="0 0 24 24"
          class="h-3 w-3 shrink-0 text-ink-faint transition-transform duration-200"
          :class="expanded ? 'rotate-180' : ''"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>

      <!-- 明细：工具名 / 参数键值 / 行数 / 耗时 / 截断黄字 / 失败三要素 -->
      <div
        v-if="expanded"
        class="ml-5 mt-1 rounded-control border px-3 py-2 text-[12px] leading-6"
        :class="isError ? 'border-[#f5c2c7] bg-[#fef2f2]' : 'border-line bg-white'"
      >
        <div class="flex gap-2">
          <span class="shrink-0 text-ink-faint">{{ t.tool.label_tool }}</span>
          <span class="font-mono text-ink">{{ call.tool }}</span>
        </div>
        <div v-if="argEntries.length > 0" class="flex gap-2">
          <span class="shrink-0 text-ink-faint">{{ t.tool.label_args }}</span>
          <div class="min-w-0 flex-1">
            <div v-for="arg in argEntries" :key="arg.key" class="truncate">
              <span class="font-mono text-ink-secondary">{{ arg.key }}</span>
              <span class="text-ink-faint"> = </span>
              <span class="font-mono text-ink">{{ arg.value }}</span>
            </div>
          </div>
        </div>
        <template v-if="call.phase === 'ok'">
          <div class="flex gap-2">
            <span class="shrink-0 text-ink-faint">{{ t.tool.label_rows }}</span>
            <span class="text-ink">{{ call.rowCount ?? 0 }}</span>
          </div>
          <div class="flex gap-2">
            <span class="shrink-0 text-ink-faint">{{ t.tool.label_latency }}</span>
            <span class="text-ink">{{ call.latencyMs ?? 0 }}{{ t.tool.latency_unit }}</span>
          </div>
          <div v-if="call.truncated" class="font-medium text-[#b25e09]">{{ t.tool.truncated }}</div>
        </template>
        <template v-else>
          <div v-for="row in failureRows" :key="row.label" class="flex gap-2">
            <span class="shrink-0 text-ink-faint">{{ row.label }}</span>
            <span
              class="min-w-0 flex-1"
              :class="row.mono ? 'break-all font-mono text-ink' : 'font-medium text-[#c0342b]'"
            >{{ row.value }}</span>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>
