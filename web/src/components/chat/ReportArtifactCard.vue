<script setup lang="ts">
/**
 * artifact 报告产物「入口卡」（2026-09-08 save_report 工具链 kind='report'；2026-09-14 扩 format=md；
 * 2026-10-14 第 4 期：正文列只留入口，420px 内嵌 iframe 预览移交给右侧 CanvasPanel 分屏）
 * - 点卡片主体 = 在画布中打开（移动端不分屏，回落为新窗口全屏直开）
 * - 次操作条：新窗口打开 / 下载报告（.html/.md）/ 发布为网页小程序（webapp:manage 可见）
 * - live 拉取中骨架 / 错误态重试（与 ArtifactTableCard 同一套 ArtifactUi 状态机）
 * 动作实现统一在 useReportActions（画布头共用）。文案来自 texts.json（UI 框架层常量）。
 */
import { useChatStore, artifactErrorText, type ArtifactUi } from '../../stores/chat'
import { useIsMobile } from '../../composables/useIsMobile'
import { useReportActions } from './useReportActions'
import texts from './texts.json'

const props = defineProps<{ artifact: ArtifactUi; messageLocalId: number }>()

const chat = useChatStore()
const { isMobile } = useIsMobile()
const t = texts.report
const c = texts.canvas
const retryLabel = texts.artifact.load_failed_retry

const actions = useReportActions(() => ({
  id: props.artifact.id,
  title: props.artifact.title,
  html: props.artifact.data?.html ?? '',
  md: props.artifact.data?.md ?? '',
  ready: props.artifact.state === 'ready',
}))

/** 入口卡主操作：桌面开画布；移动端沿用新窗口直开（画布不分屏） */
function openEntry(): void {
  if (isMobile.value) actions.openInNewWindow()
  else chat.openCanvas(props.artifact.id)
}

function onRetry(): void {
  chat.retryArtifact(props.messageLocalId, props.artifact.id)
}
</script>

<template>
  <div class="overflow-hidden rounded-card border border-line bg-white">
    <!-- 主体（点击=在画布中打开）：图标 + 标题 + 徽标 + 右侧入口提示 -->
    <button
      v-if="artifact.state === 'ready'"
      type="button"
      class="flex w-full items-center gap-2 px-3 py-2.5 text-left transition-colors hover:bg-primary-light"
      :title="c.entry_hint"
      @click="openEntry"
    >
      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-primary" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
        <path d="M14 2v6h6M9 13h6M9 17h6" />
      </svg>
      <span class="min-w-0 truncate text-[13px] font-medium text-ink">{{ artifact.title }}</span>
      <span class="shrink-0 rounded-full bg-primary-light px-2 py-0.5 text-[11px] font-medium text-primary">{{ actions.isMd.value ? t.badge_md : t.badge }}</span>
      <span class="ml-auto flex shrink-0 items-center gap-1 text-[12px] text-primary">
        {{ c.open }}
        <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h13M13 6l6 6-6 6" /></svg>
      </span>
    </button>

    <!-- 加载骨架（live 路径全量拉取中）：非可点主体 -->
    <div v-else-if="artifact.state === 'loading'" class="flex flex-col gap-2 px-3 py-3">
      <div class="text-[12px] text-ink-faint">{{ artifact.title }} · {{ t.loading }}</div>
      <div class="h-6 animate-pulse rounded bg-sidebar"></div>
      <div class="h-6 animate-pulse rounded bg-sidebar"></div>
    </div>

    <!-- 错误态（40301 无点 / 40401 归属，按 code 分支）+ 重试 -->
    <div v-else class="flex items-center gap-3 px-3 py-3 text-[12px] text-[#c0342b]">
      <span class="flex-1">{{ artifactErrorText(artifact.errorCode ?? -1) }}</span>
      <button
        type="button"
        class="shrink-0 rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
        @click="onRetry"
      >
        {{ retryLabel }}
      </button>
    </div>

    <!-- 次操作条（就绪时）：新窗口 / 下载 / 发布 -->
    <div v-if="artifact.state === 'ready' && actions.hasBody.value" class="flex items-center gap-1.5 border-t border-line px-3 py-1.5">
      <span class="min-w-0 flex-1 truncate text-[11px] text-ink-faint">{{ c.entry_hint }}</span>
      <button
        type="button"
        class="shrink-0 rounded-control px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:bg-primary-light hover:text-ink"
        @click="actions.openInNewWindow"
      >{{ t.open_new_window }}</button>
      <button
        type="button"
        class="shrink-0 rounded-control px-2 py-0.5 text-[11px] text-ink-secondary transition-colors hover:bg-primary-light hover:text-ink"
        @click="actions.download"
      >{{ actions.isMd.value ? t.download_md : t.download }}</button>
      <button
        v-if="actions.canPublish.value"
        type="button"
        class="shrink-0 rounded-control bg-primary px-2 py-0.5 text-[11px] font-medium text-white transition-colors hover:bg-primary-hover"
        :title="t.publish_hint"
        @click="actions.publish"
      >{{ t.publish }}</button>
    </div>
  </div>
</template>
