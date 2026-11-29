<script setup lang="ts">
/**
 * 视图预览弹窗（PRD 5.3；契约 7.3 preview）。
 * - 行数选择 20/50/100（默认 20）→ 表格渲染（列头=字段名+类型，tooltip 来自注册列元数据）
 * - 加载态：表格骨架屏 +「取消」按钮（AbortController 中止，PRD 5.3）
 * - truncated=true → 黄色提示条「已按上限截断，仅显示前 100 行」
 * - 错误卡片：50401 熔断 / 42901 限流（按 code 分支，PRD 5.4）+ 重试
 * - NULL 灰字；datetime（ISO 8601 UTC）转本地时区显示；底部状态栏「返回 N 行 · 耗时 Xms」
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed } from 'vue'
import { dsErrorText, useDatasourceStore, type PreviewLimit } from '../../stores/datasource'
import texts from './texts.json'
import type { DsPreviewRow, DsViewColumn } from '../../types'

const store = useDatasourceStore()
const t = texts

const LIMITS: readonly PreviewLimit[] = [20, 50, 100]

const data = computed(() => store.previewData)

/** ISO 8601 日期时间识别（预览契约：datetime 序列化为 ISO 8601 UTC） */
const ISO_DT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$/

/** 列头 tooltip：类型 + 可空（来自注册列元数据快照，PRD 5.3） */
function columnTip(col: DsViewColumn): string {
  const meta = store.previewView?.columns?.find((c) => c.name === col.name)
  const nullable =
    meta?.is_nullable === true
      ? t.preview.col_nullable_yes
      : meta?.is_nullable === false
        ? t.preview.col_nullable_no
        : null
  return nullable !== null ? `${col.data_type} · ${nullable}` : col.data_type
}

function isNullCell(v: unknown): boolean {
  return v === null
}

/** 单元格显示值：datetime ISO → 本地时区；布尔/数字原样；null 由模板灰字渲染 */
function cellText(v: string | number | boolean | null): string {
  if (v === null) return ''
  if (typeof v === 'string' && ISO_DT_RE.test(v)) {
    const ts = new Date(v).getTime()
    if (!Number.isNaN(ts)) return new Date(ts).toLocaleString()
  }
  return String(v)
}

function onPickLimit(limit: PreviewLimit): void {
  if (store.previewLoading || limit === store.previewLimit) return
  void store.runPreview(limit)
}

function onRun(): void {
  if (store.previewLoading) return
  void store.runPreview()
}

function onClose(): void {
  store.closePreview()
}

/** 骨架屏行数（固定 6 行占位，与列数对齐由模板循环） */
const SKELETON_ROWS = 6
</script>

<template>
  <!-- 遮罩 + 居中弹窗 -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <div
    class="fixed left-1/2 top-1/2 z-50 flex max-h-[82vh] w-[880px] max-w-[94vw] -translate-x-1/2 -translate-y-1/2 flex-col rounded-card bg-white shadow-pop"
  >
    <!-- 头部：标题 + 视图标识 + 关闭 -->
    <div class="flex items-center gap-3 border-b border-line px-5 py-4">
      <span class="text-title text-ink">{{ t.preview.title }}</span>
      <span v-if="store.previewView" class="truncate text-[12px] text-ink-faint">
        {{ store.previewView.display_name }}（{{ store.previewView.view_name }}）
      </span>
      <span v-else-if="store.previewTableName" class="truncate font-mono text-[12px] text-ink-faint">
        {{ store.previewTableName }}
      </span>
      <div class="flex-1"></div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 控制条：行数选择 + 查询/取消 -->
    <div class="flex items-center gap-3 border-b border-line px-5 py-3">
      <span class="text-[12px] text-ink-secondary">{{ t.preview.limit_label }}</span>
      <div class="flex overflow-hidden rounded-control border border-line">
        <button
          v-for="l in LIMITS"
          :key="l"
          type="button"
          class="px-3 py-1.5 text-[12px] transition-colors"
          :class="
            store.previewLimit === l
              ? 'bg-primary text-white'
              : 'bg-white text-ink-secondary hover:bg-sidebar'
          "
          :disabled="store.previewLoading"
          @click="onPickLimit(l)"
        >
          {{ l }}
        </button>
      </div>
      <div class="flex-1"></div>
      <button
        v-if="store.previewLoading"
        type="button"
        class="rounded-control border border-line bg-white px-4 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-[#c0342b] hover:text-[#c0342b]"
        @click="store.cancelPreview()"
      >
        {{ t.preview.btn_cancel_query }}
      </button>
      <button
        v-else
        type="button"
        class="rounded-control bg-primary px-4 py-1.5 text-[12px] font-medium text-white transition-colors hover:bg-primary-hover"
        @click="onRun"
      >
        {{ t.preview.btn_run }}
      </button>
    </div>

    <!-- 截断提示条（服务端强制 100 行上限，R3-07） -->
    <div
      v-if="data?.truncated"
      class="border-b border-[#fde68a] bg-[#fffbeb] px-5 py-2 text-[12px] text-[#b25e09]"
    >
      {{ t.preview.truncated_tip }}
    </div>

    <!-- 内容区 -->
    <div class="min-h-[240px] flex-1 overflow-auto px-5 py-3">
      <!-- 加载骨架屏 -->
      <div v-if="store.previewLoading" class="flex flex-col gap-2">
        <div class="text-[12px] text-ink-faint">{{ t.preview.loading }}</div>
        <div v-for="r in SKELETON_ROWS" :key="r" class="flex gap-2">
          <div class="h-6 flex-1 animate-pulse rounded bg-sidebar"></div>
          <div class="h-6 flex-1 animate-pulse rounded bg-sidebar"></div>
          <div class="h-6 flex-1 animate-pulse rounded bg-sidebar"></div>
          <div class="h-6 flex-1 animate-pulse rounded bg-sidebar"></div>
        </div>
      </div>

      <!-- 错误卡片（50401 熔断 / 42901 限流 / 其他错误码，按 code 分支） -->
      <div
        v-else-if="store.previewErrorCode !== null"
        class="flex flex-col items-center rounded-card border border-[#f5c2c7] bg-[#fef2f2] py-12"
      >
        <div class="text-body font-medium text-[#c0342b]">{{ t.preview.error_title }}</div>
        <div class="mt-2 text-[13px] text-[#c0342b]">{{ dsErrorText(store.previewErrorCode) }}</div>
        <button
          type="button"
          class="mt-4 rounded-control border border-line bg-white px-4 py-1.5 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
          @click="onRun"
        >
          {{ t.preview.btn_retry }}
        </button>
      </div>

      <!-- 空数据 -->
      <div v-else-if="data && data.rows.length === 0" class="py-12 text-center text-[13px] text-ink-faint">
        {{ t.preview.empty_rows }}
      </div>

      <!-- 结果表格 -->
      <table v-else-if="data" class="w-full border-collapse text-[12px]">
        <thead class="sticky top-0 bg-white">
          <tr class="border-b border-line text-left">
            <th
              v-for="col in data.columns"
              :key="col.name"
              class="whitespace-nowrap px-2 py-2 font-medium text-ink"
              :title="columnTip(col)"
            >
              {{ col.name }}
              <span class="ml-1 font-normal text-ink-faint">{{ col.data_type }}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(row, ri) in data.rows" :key="ri" class="border-b border-line/60">
            <td
              v-for="(cell, ci) in (row as DsPreviewRow)"
              :key="ci"
              class="whitespace-nowrap px-2 py-1.5"
              :class="isNullCell(cell) ? 'italic text-ink-faint' : 'text-ink'"
            >
              {{ isNullCell(cell) ? t.preview.null_text : cellText(cell) }}
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 底部状态栏：返回 N 行 · 耗时 Xms -->
    <div class="flex items-center border-t border-line px-5 py-2.5 text-[12px] text-ink-faint">
      <span v-if="data && !store.previewLoading">
        {{ t.preview.status_rows }}{{ data.row_count }}{{ t.preview.status_rows_unit
        }}{{ t.preview.status_latency }}{{ data.latency_ms }}{{ t.preview.status_latency_unit }}
      </span>
      <div class="flex-1"></div>
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-1.5 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
        @click="onClose"
      >
        {{ t.preview.btn_close }}
      </button>
    </div>
  </div>
</template>
