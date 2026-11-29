<script setup lang="ts">
/**
 * 产物画布（2026-10-14 第 4 期，设计稿合并版 P05）：报告/看板不再以 420px iframe 内联在正文列，
 * 改为右侧分屏画布——左列自动收窄可继续对话迭代，画布头带版本导航与 预览/源码 两态。
 * 版本 = 同一会话内按消息顺序排列的报告产物（save_report 每次产一件，天然成版本序列，零后端改动）；
 * 「数据」态（第 8 期补齐）：表格产物直接展开后端行集，报告产物取自身 HTML 内嵌的 <table> 并标注来源。
 * iframe 沿用 sandbox="allow-same-origin"（脚本全禁即天然 XSS 防线不变）。
 * 文案来自 texts.json（UI 框架层常量）。
 */
import { computed, ref, watch } from 'vue'
import { artifactErrorText, useChatStore, type ArtifactUi } from '../../stores/chat'
import { useReportActions } from './useReportActions'
import { extractTables } from './artifactTables'
import texts from './texts.json'

interface CanvasVersion {
  artifact: ArtifactUi
  messageLocalId: number
}

const props = defineProps<{ versions: CanvasVersion[]; index: number }>()
const emit = defineEmits<{ 'update:index': [number]; close: [] }>()

const t = texts.canvas
const tr = texts.report
const chat = useChatStore()

const current = computed<CanvasVersion | null>(
  () => props.versions[props.index] ?? props.versions[props.versions.length - 1] ?? null,
)
const artifact = computed(() => current.value?.artifact ?? null)

const actions = useReportActions(() => ({
  id: artifact.value?.id ?? 0,
  title: artifact.value?.title ?? '',
  html: artifact.value?.data?.html ?? '',
  md: artifact.value?.data?.md ?? '',
  ready: artifact.value?.state === 'ready',
}))

const tab = ref<'preview' | 'data' | 'source'>('preview')
const sourceText = computed(() =>
  actions.isMd.value ? (artifact.value?.data?.md ?? '') : (artifact.value?.data?.html ?? ''),
)

/**
 * 「数据」态（第 8 期，设计稿 P05 三态补齐）：报告产物没有独立的行集接口，
 * 这里取报告 HTML 内嵌的 <table> 还原成表格（解析逻辑与全屏看板页共用），
 * 并在表上方标注来源，避免被误读成"数据库原始行"。报告里没有表格就不出这个页签。
 */
const dataTables = computed(() =>
  artifact.value?.state === 'ready' ? extractTables(artifact.value.data?.html ?? '') : [],
)
const dataRowCount = computed(() => dataTables.value.reduce((n, x) => n + x.rows.length, 0))

// 版本切换后若新产物没有数据态，退回预览，避免停在空白页签
watch(dataTables, (v) => {
  if (v.length === 0 && tab.value === 'data') tab.value = 'preview'
})

const atFirst = computed(() => props.index <= 0)
const atLast = computed(() => props.index >= props.versions.length - 1)

function go(step: number): void {
  const next = props.index + step
  if (next < 0 || next >= props.versions.length) return
  emit('update:index', next)
}

function onRetry(): void {
  if (!current.value) return
  chat.retryArtifact(current.value.messageLocalId, current.value.artifact.id)
}
</script>

<template>
  <aside v-if="artifact" class="flex min-w-0 flex-1 flex-col border-l border-line bg-white">
    <!-- 画布头：标题 + 版本导航 + 预览/源码 + 新窗口/发布/关闭 -->
    <div class="flex h-12 shrink-0 items-center gap-2 border-b border-line px-3">
      <svg viewBox="0 0 24 24" class="h-4 w-4 shrink-0 text-ink-faint" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
        <path d="M4 19V5M4 15l4-4 3 3 5-6 4 4" />
      </svg>
      <span class="min-w-0 truncate text-[13.5px] font-semibold text-ink" :title="artifact.title">{{ artifact.title }}</span>
      <span
        v-if="versions.length > 1"
        class="ml-1 flex shrink-0 items-center gap-0.5 rounded-full border border-line px-1 py-px text-[11px] text-ink-secondary"
      >
        <button
          type="button"
          class="px-0.5 disabled:opacity-35"
          :title="t.prev_version"
          :disabled="atFirst"
          @click="go(-1)"
        >‹</button>
        v{{ index + 1 }}
        <button
          type="button"
          class="px-0.5 disabled:opacity-35"
          :title="t.next_version"
          :disabled="atLast"
          @click="go(1)"
        >›</button>
      </span>
      <div class="flex-1"></div>

      <div class="flex shrink-0 items-center rounded-control bg-muted p-[2px] text-[12px]">
        <button
          type="button"
          class="rounded-md px-2.5 py-1 transition-colors"
          :class="tab === 'preview' ? 'bg-white font-medium text-ink shadow-sm' : 'text-ink-faint hover:text-ink-secondary'"
          @click="tab = 'preview'"
        >{{ t.tab_preview }}</button>
        <button
          v-if="dataTables.length > 0"
          type="button"
          class="rounded-md px-2.5 py-1 transition-colors"
          :class="tab === 'data' ? 'bg-white font-medium text-ink shadow-sm' : 'text-ink-faint hover:text-ink-secondary'"
          @click="tab = 'data'"
        >{{ t.tab_data }}</button>
        <button
          type="button"
          class="rounded-md px-2.5 py-1 transition-colors"
          :class="tab === 'source' ? 'bg-white font-medium text-ink shadow-sm' : 'text-ink-faint hover:text-ink-secondary'"
          @click="tab = 'source'"
        >{{ t.tab_source }}</button>
      </div>

      <button
        v-if="artifact.state === 'ready' && actions.hasBody.value"
        type="button"
        class="shrink-0 rounded-control border border-line px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="actions.openInNewWindow"
      >{{ tr.open_new_window }}</button>
      <button
        v-if="actions.canPublish.value"
        type="button"
        class="shrink-0 rounded-control bg-primary px-2 py-1 text-[11px] font-medium text-white transition-colors hover:bg-primary-hover"
        :title="tr.publish_hint"
        @click="actions.publish"
      >{{ tr.publish }}</button>
      <button
        type="button"
        class="shrink-0 rounded-control p-1.5 text-ink-faint transition-colors hover:bg-primary-light hover:text-ink"
        :title="t.close"
        @click="emit('close')"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
      </button>
    </div>

    <!-- 画布体 -->
    <div v-if="artifact.state === 'loading'" class="flex flex-1 flex-col gap-3 p-5">
      <div class="text-[12px] text-ink-faint">{{ tr.loading }}</div>
      <div class="h-8 animate-pulse rounded bg-sidebar"></div>
      <div class="h-8 animate-pulse rounded bg-sidebar"></div>
      <div class="h-40 animate-pulse rounded bg-sidebar"></div>
    </div>
    <div v-else-if="artifact.state === 'error'" class="flex flex-1 items-center gap-3 p-5 text-[13px] text-[#c0342b]">
      <span class="flex-1">{{ artifactErrorText(artifact.errorCode ?? -1) }}</span>
      <button
        type="button"
        class="shrink-0 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="onRetry"
      >{{ texts.artifact.load_failed_retry }}</button>
    </div>
    <template v-else>
      <iframe
        v-if="tab === 'preview' && !actions.isMd.value"
        :srcdoc="artifact.data?.html ?? ''"
        sandbox="allow-same-origin"
        class="min-h-0 w-full flex-1 border-0 bg-white"
        :title="artifact.title"
      ></iframe>
      <div
        v-else-if="tab === 'preview'"
        class="canvas-md min-h-0 flex-1 overflow-y-auto px-6 py-5"
        v-html="actions.mdPreviewHtml.value"
      ></div>
      <!-- 数据态：表格产物用后端行集，报告产物取内嵌 <table>（来源在表上方标注） -->
      <div v-else-if="tab === 'data'" class="canvas-data min-h-0 flex-1 overflow-auto px-5 py-4">
        <div class="mb-2 text-[11.5px] text-ink-faint">
          {{ t.data_note_html }}{{ dataTables.length }}{{ t.data_table_unit }}{{ dataRowCount }} 行（取自报告自身，非数据库原始行）
        </div>
        <div
          v-for="(tb, ti) in dataTables"
          :key="ti"
          class="mb-4 overflow-hidden rounded-card border border-line"
        >
          <table class="w-full border-collapse text-[12.5px]">
            <thead>
              <tr class="bg-sidebar">
                <th
                  v-for="(c, ci) in tb.columns"
                  :key="ci"
                  class="whitespace-nowrap border-b border-line px-3 py-2 text-left font-medium text-ink-secondary"
                >{{ c }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, ri) in tb.rows" :key="ri" class="border-b border-line/60 last:border-b-0">
                <td
                  v-for="(cell, ci) in row"
                  :key="ci"
                  class="whitespace-nowrap px-3 py-2 text-ink"
                  :class="/^-?[\d.,%]+\s*[^\d.,%\s]*$/.test(cell) ? 'text-right tabular-nums' : ''"
                >{{ cell }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <pre
        v-else
        class="m-0 min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-all bg-sidebar px-6 py-5 font-mono text-[12px] leading-6 text-ink-secondary"
        :title="t.source_hint"
      >{{ sourceText }}</pre>
    </template>
  </aside>
</template>

<style scoped>
/* 画布内 md 排版（与报告卡 md 预览同口径的放宽版：画布宽度大，字号上一档） */
.canvas-md {
  @apply break-words text-[15px] leading-[1.75] text-ink;
}
.canvas-md :deep(p) {
  @apply my-2.5;
}
.canvas-md :deep(h1),
.canvas-md :deep(h2),
.canvas-md :deep(h3),
.canvas-md :deep(h4) {
  @apply mb-2 mt-4 font-semibold text-ink;
}
.canvas-md :deep(h1) {
  @apply text-[19px];
}
.canvas-md :deep(h2) {
  @apply text-[17px];
}
.canvas-md :deep(ul) {
  @apply my-2 list-disc pl-5;
}
.canvas-md :deep(ol) {
  @apply my-2 list-decimal pl-5;
}
.canvas-md :deep(table) {
  @apply my-3 w-full border-collapse text-[13px];
}
.canvas-md :deep(th),
.canvas-md :deep(td) {
  @apply border border-line px-2.5 py-1.5 text-left;
}
.canvas-md :deep(th) {
  @apply bg-primary-soft font-semibold;
}
.canvas-md :deep(code) {
  @apply rounded bg-primary-soft px-1 py-0.5 text-[12.5px];
  font-family: 'SF Mono', Menlo, Consolas, monospace;
}
.canvas-md :deep(blockquote) {
  @apply my-2 border-l-[3px] border-line pl-3 text-ink-secondary;
}
.canvas-md :deep(a) {
  @apply text-primary underline;
}
</style>
