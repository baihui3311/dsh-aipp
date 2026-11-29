<script setup lang="ts">
/**
 * 品牌 LOGO（2026-09-17 换标批次）：M10 CLOUD 组合标图标版。
 * 双版本同画幅随主题切换：默认近黑墨标 / logo-blue 彩标（main.css 显隐规则）。
 * withText 时右侧渲染「M10 Agent」文字（颜色跟随 text-ink）。
 */
import iconInk from '../../assets/brand-icon-ink.png'
import iconColor from '../../assets/brand-icon-color.png'

withDefaults(defineProps<{ size?: number; withText?: boolean; textClass?: string }>(), {
  size: 24,
  withText: false,
  textClass: '',
})
</script>

<template>
  <span class="inline-flex items-center" :style="{ height: `${size}px` }">
    <img :src="iconInk" alt="M10" class="brand-icon-ink shrink-0" :style="{ height: `${size}px` }" />
    <img :src="iconColor" alt="M10" class="brand-icon-color shrink-0" :style="{ height: `${size}px` }" />
    <span v-if="withText" class="ml-2 font-bold tracking-[0.3px]" :class="textClass" :style="{ fontSize: `${Math.round(size * 0.58)}px` }">M10 Agent</span>
  </span>
</template>
