<script setup lang="ts">
/** 主标题区（原型 .chat-header：品牌 LOGO + 标语，UI 框架文本） */
import BrandLogo from '../brand/BrandLogo.vue'
import { useLocaleStore } from '../../stores/locale'

const localeStore = useLocaleStore()
</script>

<template>
  <div class="mb-8 text-center">
    <BrandLogo :size="56" class="mb-4" />
    <div class="text-[28px] font-bold tracking-[1px] text-ink">{{ localeStore.t('main', 'welcome_title', 'AI智能驱动 AI数字员工') }}</div>
    <div class="mt-1.5 text-body text-ink-faint">{{ localeStore.t('main', 'welcome_sub', '让智能体成为你的数字生产力') }}</div>
  </div>
</template>
