<script setup lang="ts">
/**
 * 检索测试台面板（迭代 7，PRD §7.2 检索测试台标签页；契约 §7.4 POST /kb/search）。
 * - 输入框 + 检索按钮；top_k 固定 6（契约默认）
 * - 结果卡片：#排名 / 内容摘要(前 200 字+展开) / 来源(文档名 · 第 n 块) / 向量分·关键词分·融合分（[0,1]）
 * - degraded=true → 降级提示条「嵌入模型未就绪，当前仅关键词检索」；零结果 → 空态文案（200 空 items 非错误）
 * 文案全部来自 texts.json。
 */
import { ref } from 'vue'
import { searchKb } from '../../api/kb'
import { kbTexts, kbToastText } from './kbShared'
import { useToast } from '../../composables/useToast'
import type { KbSearchResult } from '../../types'

const props = defineProps<{
  baseId: number
}>()

const toast = useToast()
const t = kbTexts

const query = ref('')
const searching = ref(false)
const searched = ref(false)
const degraded = ref(false)
const tookMs = ref(0)
const items = ref<KbSearchResult[]>([])
/** 展开全文的 chunk_id 集合 */
const expanded = ref<Set<number>>(new Set())

const SUMMARY_PREVIEW_LEN = 200

async function onSearch(): Promise<void> {
  const q = query.value.trim()
  if (q === '') {
    toast.show(t.search.v_query_required, 'info')
    return
  }
  if (searching.value) return
  searching.value = true
  try {
    const res = await searchKb({ base_ids: [props.baseId], query: q, top_k: 6 })
    items.value = res.items
    degraded.value = res.degraded
    tookMs.value = res.took_ms
    searched.value = true
    expanded.value = new Set()
  } catch (e) {
    // 40001（库已停用/参数非法）等服务端明细直显；其余按 code 分支
    toast.show(kbToastText(e), 'error')
  } finally {
    searching.value = false
  }
}

function isExpanded(id: number): boolean {
  return expanded.value.has(id)
}

function toggleExpand(id: number): void {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function scoreText(score: number): string {
  return score.toFixed(2)
}
</script>

<template>
  <div class="flex flex-col gap-3">
    <!-- 输入行 -->
    <div class="flex items-center gap-2">
      <input
        v-model="query"
        type="text"
        maxlength="500"
        :placeholder="t.search.input_placeholder"
        class="flex-1 rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
        @keyup.enter="onSearch"
      />
      <button
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="searching"
        @click="onSearch"
      >
        {{ searching ? t.search.searching : t.search.button }}
      </button>
    </div>

    <!-- 降级提示条（degraded=true 时，PRD §7.2） -->
    <div
      v-if="searched && degraded"
      class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-4 py-2.5 text-[12px] text-[#b25e09]"
    >
      {{ t.search.degraded_banner }}
    </div>

    <!-- 初始提示 -->
    <div v-if="!searched" class="py-12 text-center text-body text-ink-faint">
      {{ t.search.initial_hint }}
    </div>

    <!-- 空态（零命中=200 空 items 非错误，契约 §7.4） -->
    <div v-else-if="items.length === 0" class="py-12 text-center text-body text-ink-faint">
      {{ t.search.empty }}
    </div>

    <!-- 结果卡片（#排名 / 摘要 / 来源 / 三列得分） -->
    <template v-else>
      <div class="text-[11px] text-ink-faint">{{ t.search.took_prefix }}{{ tookMs }}{{ t.search.took_suffix }}</div>
      <div
        v-for="(item, idx) in items"
        :key="item.chunk_id"
        class="rounded-card border border-line p-4"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0 flex-1">
            <!-- 排名 + 来源（文档名 · 第 n 块；seq 0 基，展示 1 基同 D7-18 注入口径） -->
            <div class="flex flex-wrap items-center gap-2 text-[11px] text-ink-faint">
              <span class="font-mono font-medium text-ink-secondary">#{{ idx + 1 }}</span>
              <span>
                {{ t.search.source_prefix }}{{ item.doc_name }}{{ t.search.source_seq_prefix }}{{ item.seq + 1 }}{{ t.search.source_seq_suffix }}
              </span>
            </div>
            <!-- 内容摘要（前 200 字+展开） -->
            <div class="mt-2 whitespace-pre-wrap break-all text-[13px] leading-6 text-ink">
              {{ isExpanded(item.chunk_id) ? item.content : item.content.slice(0, SUMMARY_PREVIEW_LEN) }}
            </div>
            <button
              v-if="item.content.length > SUMMARY_PREVIEW_LEN"
              type="button"
              class="mt-1 text-[11px] text-primary hover:underline"
              @click="toggleExpand(item.chunk_id)"
            >
              {{ isExpanded(item.chunk_id) ? t.common.collapse : t.search.expand_full }}
            </button>
          </div>

          <!-- 三列得分（[0,1] 归一值，PRD §7.2） -->
          <div class="flex shrink-0 flex-col gap-1 text-right">
            <div class="text-[11px] text-ink-faint">
              {{ t.search.score_vector }} <span class="font-mono text-[12px] text-ink">{{ scoreText(item.vector_score) }}</span>
            </div>
            <div class="text-[11px] text-ink-faint">
              {{ t.search.score_keyword }} <span class="font-mono text-[12px] text-ink">{{ scoreText(item.keyword_score) }}</span>
            </div>
            <div class="text-[11px] text-ink-faint">
              {{ t.search.score_fused }} <span class="font-mono text-[12px] font-semibold text-primary">{{ scoreText(item.fused_score) }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
