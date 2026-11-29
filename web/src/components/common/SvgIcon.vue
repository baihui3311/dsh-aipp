<script setup lang="ts">
/**
 * 元数据图标渲染器：icon_svg 为库内 SVG 内部元素标记（<path/>…），
 * 本组件统一包裹 viewBox="0 0 24 24" 与线性描边样式（原型 .icon-svg 口径）。
 * 注：内容来自平台受管元数据（非用户输入），故使用 v-html 直渲。
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    svg: string | null
    size?: number
    strokeWidth?: number
  }>(),
  {
    size: 16,
    strokeWidth: 1.8,
  },
)

const hasIcon = computed(() => typeof props.svg === 'string' && props.svg.length > 0)
</script>

<template>
  <svg
    v-if="hasIcon"
    viewBox="0 0 24 24"
    :width="size"
    :height="size"
    fill="none"
    stroke="currentColor"
    :stroke-width="strokeWidth"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    v-html="props.svg"
  />
  <!-- 无图标元数据时渲染占位圆点，保持布局对齐 -->
  <span
    v-else
    class="inline-block h-1.5 w-1.5 rounded-full bg-current opacity-30"
    aria-hidden="true"
  />
</template>
