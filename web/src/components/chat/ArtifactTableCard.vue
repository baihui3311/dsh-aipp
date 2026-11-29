<script setup lang="ts">
/**
 * artifact 表格卡（迭代 4 PRD 5.2/D4；契约 §7.6，kind='data_table' 执行口径 D4-14）：
 * - 标题栏（表格标题=视图/模板中文名 + 行数徽标 + 「复制 CSV」按钮 P1 R4-12）
 * - 表格区：列头=列名（tooltip 来自列元数据 data_type）；>20 行卡片内局部滚动不撑爆消息流
 * - truncated 黄色提示条「已按上限截断，仅显示前 100 行」（与迭代 3 预览弹窗同文案）
 * - NULL 灰字「—」；datetime（ISO 8601 UTC）转本地时区；长文本省略 + 悬浮全文
 * - 0 行空表 + 「查询无结果」；状态栏「共 N 行 · 查询耗时 Xms」（耗时缺省则省略该段）
 * - 加载骨架（live 路径拉取中）/ 错误态按 code 分支 + 重试
 * 复制 CSV：表头 + 当前行，逗号/引号/换行转义，BOM 前缀供 Excel 打开无乱码（R4-12）。
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { computed, ref } from 'vue'
import { artifactErrorText, useChatStore, type ArtifactUi } from '../../stores/chat'
import { useToast } from '../../composables/useToast'
import { exportArtifactFile, type ExportFormat } from '../../api/chat'
import { ApiError } from '../../api/http'
import texts from './texts.json'
import type { ArtifactColumn, DsPreviewRow } from '../../types'

const props = defineProps<{ artifact: ArtifactUi; messageLocalId: number }>()

const chat = useChatStore()
const toast = useToast()
const t = texts

// ---------- 导出四格式（迭代 11：后端内存生成，fetch+blob 字节保真下载） ----------
const EXPORT_ITEMS: { fmt: ExportFormat; label: string }[] = [
  { fmt: 'html', label: t.artifact.export_html },
  { fmt: 'xlsx', label: t.artifact.export_xlsx },
  { fmt: 'docx', label: t.artifact.export_docx },
  { fmt: 'pptx', label: t.artifact.export_pptx },
]
const exporting = ref(false)

async function doExport(fmt: ExportFormat): Promise<void> {
  if (exporting.value) return
  exporting.value = true
  try {
    await exportArtifactFile(props.artifact.id, fmt)
    toast.show(t.artifact.export_success, 'success')
  } catch (err) {
    toast.show(err instanceof ApiError ? err.message : t.artifact.export_failed, 'error')
  } finally {
    exporting.value = false
  }
}

/** 局部滚动阈值（PRD 5.2：行数 >20 时卡片内滚动） */
const SCROLL_ROWS = 20
const scrollable = computed(() => (props.artifact.data?.rows.length ?? 0) > SCROLL_ROWS)

/** ISO 8601 日期时间识别（契约：datetime 序列化为 ISO 8601 UTC） */
const ISO_DT_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?$/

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

function columnTip(col: ArtifactColumn): string {
  return col.data_type
}

// ---------- 复制 CSV（R4-12 P1：表头 + 当前行；粘贴 Excel 行列对齐） ----------
function csvEscape(v: string | number | boolean | null): string {
  if (v === null) return ''
  const s = cellText(v)
  if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`
  return s
}

function buildCsv(): string {
  const data = props.artifact.data
  if (!data) return ''
  const header = data.columns.map((c) => csvEscape(c.name)).join(',')
  const lines = data.rows.map((row: DsPreviewRow) => row.map(csvEscape).join(','))
  // ﻿ BOM 前缀：Excel 直接打开 UTF-8 无乱码
  return `﻿${[header, ...lines].join('\r\n')}`
}

function copyCsv(): void {
  const text = buildCsv()
  if (text.length === 0) return
  const done = (): void => toast.show(t.artifact.copied, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => legacyCopy(text, done))
  } else {
    legacyCopy(text, done)
  }
}

/** 剪贴板 API 不可用兜底（非安全上下文） */
function legacyCopy(text: string, done: () => void): void {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  try {
    document.execCommand('copy')
    done()
  } catch {
    // 复制失败静默（不影响主流程）
  } finally {
    document.body.removeChild(ta)
  }
}

function onRetry(): void {
  chat.retryArtifact(props.messageLocalId, props.artifact.id)
}
</script>

<template>
  <div class="overflow-hidden rounded-card border border-line bg-white">
    <!-- 标题栏：标题 + 行数徽标 + 复制 CSV -->
    <div class="flex items-center gap-2 border-b border-line bg-sidebar px-3 py-2">
      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="M3 9h18M9 9v11M15 9v11" />
      </svg>
      <span class="min-w-0 truncate text-[13px] font-medium text-ink">{{ artifact.title }}</span>
      <span class="shrink-0 rounded-full bg-primary-light px-2 py-0.5 text-[11px] font-medium text-primary">
        {{ artifact.rowCount }}{{ t.artifact.rows_badge_unit }}
      </span>
      <div class="flex-1"></div>
      <button
        v-if="artifact.state === 'ready' && (artifact.data?.rows.length ?? 0) > 0"
        type="button"
        class="shrink-0 rounded-control border border-line bg-white px-2 py-1 text-[11px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="copyCsv"
      >
        {{ t.artifact.copy_csv }}
      </button>
    </div>

    <!-- 截断黄条（与迭代 3 预览弹窗同文案，T04 验收 1） -->
    <div
      v-if="artifact.truncated"
      class="border-b border-[#fde68a] bg-[#fffbeb] px-3 py-1.5 text-[12px] text-[#b25e09]"
    >
      {{ t.artifact.truncated_tip }}
    </div>

    <!-- 加载骨架（live 路径全量拉取中） -->
    <div v-if="artifact.state === 'loading'" class="flex flex-col gap-2 px-3 py-3">
      <div class="text-[12px] text-ink-faint">{{ t.artifact.loading }}</div>
      <div class="h-6 animate-pulse rounded bg-sidebar"></div>
      <div class="h-6 animate-pulse rounded bg-sidebar"></div>
      <div class="h-6 animate-pulse rounded bg-sidebar"></div>
    </div>

    <!-- 错误态（40301 无点 / 40401 归属，按 code 分支）+ 重试 -->
    <div
      v-else-if="artifact.state === 'error'"
      class="flex items-center gap-3 px-3 py-3 text-[12px] text-[#c0342b]"
    >
      <span class="flex-1">{{ artifactErrorText(artifact.errorCode ?? -1) }}</span>
      <button
        type="button"
        class="shrink-0 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="onRetry"
      >
        {{ t.artifact.load_failed_retry }}
      </button>
    </div>

    <template v-else-if="artifact.data">
      <!-- 表格区（>20 行局部滚动，不撑爆消息流） -->
      <div class="overflow-auto" :class="scrollable ? 'max-h-[320px]' : ''">
        <table class="w-full border-collapse text-[12px]">
          <thead class="sticky top-0 bg-white">
            <tr class="border-b border-line text-left">
              <th
                v-for="col in artifact.data.columns"
                :key="col.name"
                class="whitespace-nowrap px-2.5 py-2 font-medium text-ink"
                :title="columnTip(col)"
              >
                {{ col.name }}
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, ri) in artifact.data.rows" :key="ri" class="border-b border-line/60">
              <td
                v-for="(cell, ci) in row"
                :key="ci"
                class="max-w-[220px] truncate whitespace-nowrap px-2.5 py-1.5"
                :class="isNullCell(cell) ? 'text-ink-faint' : 'text-ink'"
                :title="isNullCell(cell) ? '' : cellText(cell)"
              >
                {{ isNullCell(cell) ? t.artifact.null_text : cellText(cell) }}
              </td>
            </tr>
          </tbody>
        </table>
        <!-- 0 行空表（PRD 5.2：卡片正常渲染空表 + 「查询无结果」） -->
        <div v-if="artifact.data.rows.length === 0" class="py-8 text-center text-[12px] text-ink-faint">
          {{ t.artifact.empty_rows }}
        </div>
      </div>

      <!-- 状态栏：共 N 行 · 查询耗时 Xms（耗时缺省则省略）+ 导出四格式（迭代 11） -->
      <div class="flex items-center gap-1 border-t border-line px-3 py-1.5 text-[11px] text-ink-faint">
        <span class="shrink-0">
          {{ t.artifact.status_rows }}{{ artifact.data.row_count }}{{ t.artifact.status_rows_unit }}
          <template v-if="artifact.latencyMs !== null">
            {{ t.artifact.status_latency }}{{ artifact.latencyMs }}{{ t.artifact.latency_unit }}
          </template>
        </span>
        <div class="flex-1"></div>
        <template v-if="exporting">
          <span class="shrink-0">{{ t.artifact.export_label }}…</span>
        </template>
        <template v-else>
          <button
            v-for="item in EXPORT_ITEMS"
            :key="item.fmt"
            type="button"
            class="shrink-0 rounded px-1.5 py-0.5 text-[11px] text-ink-faint transition-colors hover:bg-primary-light hover:text-primary"
            @click="doExport(item.fmt)"
          >
            {{ item.label }}
          </button>
        </template>
      </div>
    </template>
  </div>
</template>
