<script setup lang="ts">
/**
 * 自绘窗控（2.1.67）：最小化 / 最大化切换 / 关闭——系统 titleBarOverlay 移除后
 * 由页面绘制（仅桌面客户端渲染；浏览器无 window.m10Window 不渲染，由调用方闸）。
 * 样式对齐 Windows 窗控：46px 整块、悬停灰底；关闭悬停红底白叉。
 * props.close=false 可不渲染关闭钮（网页小程序全屏页用，退出走左上「返回」）。
 */
const props = withDefaults(defineProps<{ close?: boolean; maximize?: boolean }>(), {
  close: true,
  maximize: true,
})

type WinApi = { minimize: () => void; maximizeToggle: () => void; close: () => void }
const api = (window as unknown as { m10Window?: WinApi }).m10Window
const hasApi = typeof api !== 'undefined' && api !== null
function minimize(): void {
  api?.minimize()
}
function maximizeToggle(): void {
  api?.maximizeToggle()
}
function close(): void {
  api?.close()
}
</script>

<template>
  <!-- eslint-disable-next-line vue/no-v-if-with-v-for -->
  <div v-if="hasApi" class="flex h-full shrink-0 items-stretch">
    <button
      type="button"
      title="最小化"
      class="flex w-[46px] items-center justify-center text-ink-secondary transition-colors hover:bg-black/10 hover:text-ink"
      @click="minimize"
    >
      <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
        <path d="M5 12h14" />
      </svg>
    </button>
    <button
      v-if="props.maximize"
      type="button"
      title="最大化 / 还原"
      class="flex w-[46px] items-center justify-center text-ink-secondary transition-colors hover:bg-black/10 hover:text-ink"
      @click="maximizeToggle"
    >
      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5" fill="none" stroke="currentColor" stroke-width="1.6">
        <rect x="5.5" y="5.5" width="13" height="13" rx="1" />
      </svg>
    </button>
    <button
      v-if="props.close"
      type="button"
      title="关闭"
      class="flex w-[46px] items-center justify-center text-ink-secondary transition-colors hover:bg-[#e81123] hover:text-white"
      @click="close"
    >
      <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
        <path d="M6 6l12 12M18 6L6 18" />
      </svg>
    </button>
  </div>
</template>
