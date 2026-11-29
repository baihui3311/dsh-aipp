<script setup lang="ts">
/**
 * 功能页页头（2026-10-14 第 5 期页面模板，设计稿合并版 P08/P09 口径）：
 * 统一「标题 + 强制一行说明 + 计数 + 右靠操作区」。改版前 40 个视图各拼
 * `flex items-center gap-3 border-b px-6 py-4`，且多数页没有说明行。
 * 插槽：默认（=右靠操作区，与 `actions` 二选一）、`meta`（标题右侧计数/徽标）、
 * `back`（详情页返回按钮，排在标题左侧）。
 * 标题字号走 `text-title` 令牌（紧凑版式 18px / ChatGPT 版式 20px）；
 * 版式差异全在 main.css 的 `.page-head` 皮肤规则里（紧凑=单行等高条带下缘发丝线、说明与标题同行，
 * ChatGPT=标题在上说明在下、去分隔线加大上留白），组件只出一份 DOM。
 */
defineProps<{ title: string; desc?: string }>()
</script>

<template>
  <header class="page-head">
    <div class="page-head__row">
      <slot name="back" />
      <div class="page-head__title">
        <div class="text-title truncate text-ink">{{ title }}</div>
        <div v-if="desc" class="page-head__desc truncate text-[12.5px] text-ink-secondary">{{ desc }}</div>
      </div>
      <slot name="meta" />
      <div class="flex-1"></div>
      <div class="page-head__actions">
        <slot name="actions">
          <slot />
        </slot>
      </div>
    </div>
    <div v-if="$slots.tabs" class="page-head__tabs">
      <slot name="tabs" />
    </div>
  </header>
</template>
