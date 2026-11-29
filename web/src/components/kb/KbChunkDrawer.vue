<script setup lang="ts">
/**
 * chunk 预览抽屉（迭代 7，PRD §7.3；契约 §7.3 GET /kb/docs/{doc_id}/chunks）。
 * - 标题「分块预览 · {文件名}（共 N 块）」；列表：#seq / 内容(等宽字体，前 300 字+展开全文) / token 数 / 来源定位
 * - 纯文本展示（{{ }} 插值默认转义），不做文件在线渲染（范围红线；防注入零渲染）
 * 文案全部来自 texts.json。
 */
import { ref, watch } from 'vue'
import { ApiError } from '../../api/http'
import { listKbChunks } from '../../api/kb'
import { kbChunkMetaText, kbErrorText, kbTexts } from './kbShared'
import { fmtInt } from '../../utils/format'
import type { KbChunk, KbDoc } from '../../types'

const props = defineProps<{
  doc: KbDoc
}>()

const emit = defineEmits<{
  close: []
}>()

const t = kbTexts

const chunks = ref<KbChunk[]>([])
const total = ref(0)
const loading = ref(false)
const errorCode = ref<number | null>(null)
/** 展开全文的 chunk id 集合 */
const expanded = ref<Set<number>>(new Set())

const CONTENT_PREVIEW_LEN = 300

async function fetchChunks(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const res = await listKbChunks(props.doc.id, 1, 200)
    chunks.value = res.items
    total.value = res.total
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

watch(
  () => props.doc.id,
  () => {
    expanded.value = new Set()
    void fetchChunks()
  },
  { immediate: true },
)

function isExpanded(id: number): boolean {
  return expanded.value.has(id)
}

function toggleExpand(id: number): void {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function onClose(): void {
  emit('close')
}
</script>

<template>
  <!-- 遮罩 + 右侧抽屉（宽版 560px：等宽内容预览需要更大行宽） -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer drawer--wide">
    <!-- 头部：分块预览 · {文件名}（共 N 块） -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="min-w-0 flex-1 truncate text-title text-ink">
        {{ t.chunks.title_prefix }}{{ doc.file_name }}{{ t.chunks.title_total_prefix }}{{ fmtInt(total) }}{{ t.chunks.title_total_suffix }}
      </div>
      <button
        type="button"
        class="ml-3 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 列表体 -->
    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div v-if="loading" class="py-16 text-center text-body text-ink-faint">{{ t.common.loading }}</div>

      <div v-else-if="errorCode !== null" class="flex flex-col items-center py-16">
        <div class="text-body text-ink-secondary">{{ kbErrorText(errorCode) }}</div>
        <button
          type="button"
          class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="fetchChunks"
        >
          {{ t.common.retry }}
        </button>
      </div>

      <div v-else-if="chunks.length === 0" class="py-20 text-center text-body text-ink-faint">
        {{ t.chunks.empty }}
      </div>

      <div v-else class="flex flex-col gap-3">
        <div
          v-for="chunk in chunks"
          :key="chunk.id"
          class="rounded-card border border-line p-3"
        >
          <!-- 行头：#seq + token 数 + 来源定位 -->
          <div class="flex items-center gap-3 text-[11px] text-ink-faint">
            <span class="font-mono font-medium text-ink-secondary">{{ t.chunks.col_seq }}{{ chunk.seq }}</span>
            <span>{{ t.chunks.col_token_count }} {{ fmtInt(chunk.token_count) }}</span>
            <span class="flex-1"></span>
            <span>{{ t.chunks.col_meta }} {{ kbChunkMetaText(chunk.meta) }}</span>
          </div>
          <!-- 内容（等宽字体，前 300 字+展开全文；纯文本零渲染） -->
          <div class="mt-2 whitespace-pre-wrap break-all font-mono text-[12px] leading-5 text-ink">
            {{ isExpanded(chunk.id) ? chunk.content : chunk.content.slice(0, CONTENT_PREVIEW_LEN) }}
          </div>
          <button
            v-if="chunk.content.length > CONTENT_PREVIEW_LEN"
            type="button"
            class="mt-1 text-[11px] text-primary hover:underline"
            @click="toggleExpand(chunk.id)"
          >
            {{ isExpanded(chunk.id) ? t.common.collapse : t.chunks.expand_full }}
          </button>
        </div>
      </div>
    </div>
  </aside>
</template>
