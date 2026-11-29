<script setup lang="ts">
/** 迭代 1 未实现模块统一占位（头部 Tab 后两项 / dev 各菜单 / sys 各页） */
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const pathText = computed(() => route.fullPath)
</script>

<template>
  <div class="flex flex-1 flex-col items-center justify-center gap-4 overflow-y-auto p-10 text-center">
    <div class="flex h-14 w-14 items-center justify-center rounded-2xl bg-primary-light text-primary">
      <svg
        viewBox="0 0 24 24"
        class="h-7 w-7"
        fill="none"
        stroke="currentColor"
        stroke-width="1.8"
        stroke-linecap="round"
        stroke-linejoin="round"
      >
        <path d="M12 2v4M12 18v4M4.9 4.9l2.8 2.8M16.3 16.3l2.8 2.8M2 12h4M18 12h4M4.9 19.1l2.8-2.8M16.3 7.7l2.8-2.8" />
      </svg>
    </div>
    <div>
      <p class="text-title text-ink">模块建设中</p>
      <p class="mt-2 text-body text-ink-secondary">该模块将于后续迭代交付，当前为骨架占位页。</p>
      <p class="mt-1 text-[12px] text-ink-faint">{{ pathText }}</p>
    </div>
  </div>
</template>
