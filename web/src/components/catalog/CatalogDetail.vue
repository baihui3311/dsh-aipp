<script setup lang="ts">
/**
 * 整页详情外壳（2026-10-16 能力目录改版，设计稿 §1「详情」层 + §2-2 anatomy）：
 * hero（返回 + 大图标 + 名称 + 状态徽 + 一行元信息 + 操作组）→ 页签 → 左内容 / 右信息栏。
 *
 * 只读口径：详情不提供编辑控件，「编辑」按钮只负责唤起各模块现有抽屉（420/560 不动）；
 * 目标是「不点编辑就能读完一个对象」。
 */
import { watchEffect } from 'vue'
import type { CatalogTabDef } from '../../composables/useCatalog'
import type { CatalogTone } from './CatalogCard.vue'
import SvgIcon from '../common/SvgIcon.vue'

const props = withDefaults(
  defineProps<{
    title: string
    subtitle?: string
    statusTags?: { text: string; tone?: CatalogTone }[]
    icon?: string | null
    iconPath?: string
    iconClass?: string
    tabs?: CatalogTabDef[]
    backLabel?: string
    loading?: boolean
    loadingText?: string
    errorText?: string
    /** 右信息栏宽度是否收窄（无页签、单列内容少的页用） */
    dense?: boolean
  }>(),
  { loading: false, loadingText: '加载中…', dense: false },
)

const emit = defineEmits<{ back: []; retry: [] }>()

const tab = defineModel<string>('tab', { default: '' })

watchEffect(() => {
  const keys = props.tabs?.map((t) => t.key) ?? []
  if (keys.length && !keys.includes(tab.value)) tab.value = keys[0]
})

const TONE: Record<CatalogTone, string> = {
  muted: 'bg-sidebar text-ink-secondary',
  ok: 'bg-[#ecfdf3] text-[#12805c]',
  warn: 'bg-[#fffaeb] text-[#b25e09]',
  err: 'bg-[#fef2f2] text-[#c0342b]',
  info: 'bg-[#eff6ff] text-[#157eec]',
  skill: 'bg-[#f7f0fd] text-[#6b3fd4]',
  ink: 'bg-ink text-white',
}
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <!-- hero -->
    <div class="cat-hero">
      <button type="button" class="cat-back" @click="emit('back')">‹ {{ backLabel ?? '返回' }}</button>
      <span class="cat-hero__ic" :class="iconClass">
        <slot name="icon">
          <svg v-if="iconPath" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path :d="iconPath" /></svg>
          <SvgIcon v-else :svg="icon ?? null" :size="22" />
        </slot>
      </span>
      <div class="cat-hero__t">
        <div class="cat-hero__nm">
          <span class="truncate">{{ title }}</span>
          <span v-for="(s, i) in statusTags ?? []" :key="i" class="cat-tag" :class="TONE[s.tone ?? 'muted']">{{ s.text }}</span>
        </div>
        <div v-if="subtitle" class="cat-hero__sub">{{ subtitle }}</div>
      </div>
      <div class="cat-hero__acts">
        <slot name="actions" />
      </div>
    </div>

    <!-- 页签 -->
    <div v-if="tabs?.length" class="cat-tabs">
      <button
        v-for="tb in tabs"
        :key="tb.key"
        type="button"
        class="cat-tabs__b"
        :class="{ 'is-on': tab === tb.key }"
        @click="tab = tb.key"
      >{{ tb.label }}</button>
    </div>

    <!-- 左内容 / 右信息栏 -->
    <div class="cat-scroll min-h-0 flex-1 overflow-y-auto">
      <div v-if="loading" class="cat-state">{{ loadingText }}</div>
      <div v-else-if="errorText" class="cat-state cat-state--err">
        <div>{{ errorText }}</div>
        <button type="button" class="cat-btn" @click="emit('retry')">重试</button>
      </div>
      <div v-else class="cat-split" :class="{ 'cat-split--dense': dense }">
        <div class="cat-split__main"><slot name="content" /></div>
        <aside class="cat-split__aside"><slot name="aside" /></aside>
      </div>
    </div>
  </div>
</template>
