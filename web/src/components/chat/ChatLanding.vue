<script setup lang="ts">
/**
 * 对话空态落地页（第 10 期，设计稿 P02）：居中大字问候 + 一行副标 + 输入卡插槽 + 建议 chips。
 * 输入卡由 ChatHome 经默认插槽塞进来（复用同一件 InputCard，不另写一份 Composer）。
 * chips 点击=回填输入框（不直接发送）——本稿四条建议跨技能与数据源，直接发会有一半打在
 * 用户没有的能力上，回填让用户改一句再发更稳。
 * 文案来自 components/chat/texts.json 的 landing 块（UI 框架层常量）。
 */
import chatTexts from './texts.json'

const emit = defineEmits<{ pick: [text: string] }>()
const t = chatTexts.landing
</script>

<template>
  <div class="flex w-full flex-col">
    <div class="chat-col mx-auto w-full text-center">
      <div class="text-[28px] font-bold leading-[1.3] tracking-[-.3px] text-ink">{{ t.greeting }}</div>
      <div class="mt-2 text-[14px] text-ink-faint">{{ t.sub }}</div>
    </div>
    <div class="mt-6 w-full shrink-0">
      <slot />
    </div>
    <div class="chat-col mx-auto mt-1 flex w-full flex-wrap items-center justify-center gap-2">
      <button
        v-for="c in t.chips"
        :key="c"
        type="button"
        class="rounded-full border border-line px-3.5 py-1.5 text-[13px] text-ink-secondary transition-colors hover:border-line-strong hover:text-ink"
        :title="t.chip_note"
        @click="emit('pick', c)"
      >
        {{ c }}
      </button>
    </div>
  </div>
</template>
