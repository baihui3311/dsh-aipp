<script setup lang="ts">
/**
 * 简版系统监控页（迭代 5，/dev/monitor；D5-10 + PRD 拍板③）：
 * 健康卡（版本/运行时长/db/redis 状态与延迟徽标）+ 核心表行数快照表 + 手动刷新。
 * db/redis 任一 down → 红徽标且 latency 显示「—」（接口仍 200，监控页须可见故障）。
 * 迭代 7（PRD §7.4，契约 §7.6）：+「知识库与嵌入」区块——嵌入模型三态徽标（就绪/未下载/加载失败）/
 * 平台分块总量/各库明细/管道队列计数；总量 >8 万出容量提示条（N7）。
 */
import { computed, onMounted, ref } from 'vue'
import { getSystemStatus } from '../api/admin'
import { ApiError } from '../api/http'
import { adminErrorText, adminTexts } from '../components/admin/adminShared'
import { kbTexts } from '../components/kb/kbShared'
import { fmtDateTime, fmtInt, splitUptime } from '../utils/format'
import type { SystemStatusOut } from '../types'
import PageHead from '../components/page/PageHead.vue'

const t = adminTexts
const kbt = kbTexts

const data = ref<SystemStatusOut | null>(null)
const loading = ref(false)
const errorCode = ref<number | null>(null)

/** 平台分块总量容量提示阈值（PRD §7.1/N7：>8 万提示规划升级） */
const KB_CAPACITY_HINT_THRESHOLD = 80000

async function fetchData(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    data.value = await getSystemStatus()
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

const uptimeText = computed(() => {
  if (!data.value) return ''
  const { days, hours, minutes } = splitUptime(data.value.uptime_seconds)
  return `${days}${t.monitor.uptime_day}${hours}${t.monitor.uptime_hour}${minutes}${t.monitor.uptime_minute}`
})

/** 表名展示顺序（与契约 7.5 tables 键同域；中文标签 texts.monitor.table_labels） */
const tableRows = computed(() => {
  if (!data.value) return [] as Array<{ key: string; label: string; count: number }>
  const labels = t.monitor.table_labels as Record<string, string>
  return Object.entries(data.value.tables).map(([key, count]) => ({
    key,
    label: labels[key] ?? key,
    count,
  }))
})

function statusBadgeClass(status: string): string {
  return status === 'up' ? 'bg-[#ecfdf3] text-[#12805c]' : 'bg-[#fef2f2] text-[#c0342b]'
}

/** 嵌入模型三态（PRD §7.4：● 就绪 / ○ 未下载 / ▲ 加载失败） */
function embeddingBadgeClass(status: string): string {
  if (status === 'ready') return 'bg-[#ecfdf3] text-[#12805c]'
  if (status === 'load_failed') return 'bg-[#fef2f2] text-[#c0342b]'
  return 'bg-[#fffaeb] text-[#b25e09]'
}

function embeddingStatusText(status: string): string {
  const map: Record<string, string> = {
    ready: kbt.monitor.model_ready,
    not_downloaded: kbt.monitor.model_not_downloaded,
    load_failed: kbt.monitor.model_load_failed,
  }
  return map[status] ?? status
}

onMounted(() => {
  void fetchData()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="t.monitor.title" :desc="t.monitor.subtitle">
      <button
        v-if="errorCode === null"
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
        :disabled="loading"
        @click="fetchData"
      >
        {{ t.common.refresh }}
      </button>
    </PageHead>

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <div v-if="loading && data === null" class="py-16 text-center text-body text-ink-faint">
          {{ t.common.loading }}
        </div>

        <div
          v-else-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ adminErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchData"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else-if="data">
          <!-- 健康卡行：版本 / 运行时长 / db / redis -->
          <div class="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <div class="rounded-card border border-line bg-white p-4">
              <div class="text-[12px] text-ink-faint">{{ t.monitor.card_version }}</div>
              <div class="mt-1 font-mono text-[18px] font-semibold text-ink">{{ data.version }}</div>
            </div>
            <div class="rounded-card border border-line bg-white p-4">
              <div class="text-[12px] text-ink-faint">{{ t.monitor.card_uptime }}</div>
              <div class="mt-1 text-[15px] font-semibold text-ink">{{ uptimeText }}</div>
            </div>
            <div class="rounded-card border border-line bg-white p-4">
              <div class="text-[12px] text-ink-faint">{{ t.monitor.card_db }}</div>
              <div class="mt-1 flex items-center gap-2">
                <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(data.db.status)">
                  {{ data.db.status === 'up' ? t.monitor.status_up : t.monitor.status_down }}
                </span>
                <span class="text-[12px] text-ink-secondary">
                  {{ data.db.latency_ms === null ? t.monitor.latency_na : `${data.db.latency_ms}${t.monitor.latency_unit}` }}
                </span>
              </div>
            </div>
            <div class="rounded-card border border-line bg-white p-4">
              <div class="text-[12px] text-ink-faint">{{ t.monitor.card_redis }}</div>
              <div class="mt-1 flex items-center gap-2">
                <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="statusBadgeClass(data.redis.status)">
                  {{ data.redis.status === 'up' ? t.monitor.status_up : t.monitor.status_down }}
                </span>
                <span class="text-[12px] text-ink-secondary">
                  {{ data.redis.latency_ms === null ? t.monitor.latency_na : `${data.redis.latency_ms}${t.monitor.latency_unit}` }}
                </span>
              </div>
            </div>
          </div>

          <!-- 核心表行数快照 -->
          <div class="rounded-card border border-line">
            <div class="flex items-center justify-between border-b border-line bg-sidebar px-4 py-2.5">
              <div class="text-[13px] font-medium text-ink">{{ t.monitor.tables_title }}</div>
              <div class="text-[11px] text-ink-faint">{{ t.monitor.generated_at }}{{ fmtDateTime(data.generated_at) }}</div>
            </div>
            <table class="tbl w-full border-collapse text-[13px]">
              <thead>
                <tr class="text-left text-[12px] text-ink-secondary">
                  <th class="px-4 py-2 font-medium">{{ t.monitor.col_table }}</th>
                  <th class="text-right px-4 py-2 font-medium">{{ t.monitor.col_rows }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in tableRows" :key="row.key" class="border-t border-line">
                  <td class="px-4 py-2">
                    <span class="text-ink">{{ row.label }}</span>
                    <span class="ml-2 font-mono text-[11px] text-ink-faint">{{ row.key }}</span>
                  </td>
                  <td class="text-right px-4 py-2 text-ink">{{ fmtInt(row.count) }}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <!-- 知识库与嵌入（迭代 7，PRD §7.4；knowledge 区块缺失=后端未升级，不渲染） -->
          <div v-if="data.knowledge" class="rounded-card border border-line">
            <div class="border-b border-line bg-sidebar px-4 py-2.5">
              <div class="text-[13px] font-medium text-ink">{{ kbt.monitor.block_title }}</div>
            </div>
            <div class="flex flex-col gap-3 px-4 py-3">
              <!-- 容量提示条（平台 chunk 总量 >8 万，N7） -->
              <div
                v-if="data.knowledge.total_chunks > KB_CAPACITY_HINT_THRESHOLD"
                class="rounded-control border border-[#f4d06f] bg-[#fffaeb] px-3 py-2 text-[12px] text-[#b25e09]"
              >
                {{ kbt.monitor.capacity_hint }}
              </div>

              <!-- 嵌入模型三态 + 平台分块总量 + 管道队列 -->
              <div class="grid grid-cols-1 gap-3 lg:grid-cols-3">
                <div class="rounded-card border border-line p-3">
                  <div class="text-[12px] text-ink-faint">{{ kbt.monitor.model_label }}</div>
                  <div class="mt-1 flex items-center gap-2">
                    <span
                      class="rounded-full px-2 py-0.5 text-[11px] font-medium"
                      :class="embeddingBadgeClass(data.knowledge.embedding_model.status)"
                    >
                      {{ embeddingStatusText(data.knowledge.embedding_model.status) }}
                    </span>
                    <span class="text-[12px] text-ink-secondary">
                      {{ data.knowledge.embedding_model.model }}{{ kbt.monitor.model_dims_sep }}{{ fmtInt(data.knowledge.embedding_model.dims) }}{{ kbt.monitor.model_dims_suffix }}
                    </span>
                  </div>
                  <div v-if="data.knowledge.embedding_model.error" class="mt-1 text-[11px] text-[#c0342b]">
                    {{ data.knowledge.embedding_model.error }}
                  </div>
                </div>
                <div class="rounded-card border border-line p-3">
                  <div class="text-[12px] text-ink-faint">{{ kbt.monitor.total_chunks_label }}</div>
                  <div class="mt-1 text-[18px] font-semibold text-ink">{{ fmtInt(data.knowledge.total_chunks) }}</div>
                </div>
                <div class="rounded-card border border-line p-3">
                  <div class="text-[12px] text-ink-faint">{{ kbt.monitor.queue_label }}</div>
                  <div class="mt-1 text-[13px] text-ink">
                    {{ kbt.monitor.queue_pending }}{{ fmtInt(data.knowledge.queue.pending) }}{{ kbt.monitor.queue_parsing }}{{ fmtInt(data.knowledge.queue.parsing) }}
                  </div>
                </div>
              </div>

              <!-- 各库明细（库名 · 文档数 · chunk 数） -->
              <div>
                <div class="text-[12px] text-ink-faint">{{ kbt.monitor.bases_label }}</div>
                <div v-if="data.knowledge.bases.length === 0" class="mt-1 text-[12px] text-ink-faint">
                  {{ kbt.monitor.bases_empty }}
                </div>
                <div v-else class="mt-1 flex flex-col gap-1">
                  <div
                    v-for="b in data.knowledge.bases"
                    :key="b.id"
                    class="flex items-center gap-2 text-[12px]"
                  >
                    <span class="text-ink">{{ b.name }}</span>
                    <span class="text-ink-faint">
                      {{ kbt.monitor.bases_doc_sep }}{{ fmtInt(b.doc_count) }}{{ kbt.monitor.bases_chunk_sep }}{{ fmtInt(b.chunk_count) }}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
