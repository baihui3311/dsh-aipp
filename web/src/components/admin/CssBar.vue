<script setup lang="ts">
/**
 * 行内 CSS 条形图（迭代 5 用量统计页复用，PRD D2：纯 Tailwind 宽度条，零图表库依赖）。
 * max 行为 100% 宽度；value=0 渲染 1px 占位刻度保持列对齐。
 */
import { computed } from 'vue'

const props = withDefaults(defineProps<{ value: number; max: number }>(), { value: 0, max: 0 })

const widthPct = computed(() => {
  if (props.max <= 0 || props.value <= 0) return 0
  return Math.max(2, Math.round((props.value / props.max) * 100))
})
</script>

<template>
  <div class="flex items-center gap-2">
    <div class="h-1.5 w-20 overflow-hidden rounded-full bg-primary-soft">
      <div class="h-full rounded-full bg-primary/70" :style="{ width: `${widthPct}%` }" />
    </div>
  </div>
</template>
