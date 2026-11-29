<script setup lang="ts">
/**
 * 专家 chip（迭代 10，D10-22 会话级专家绑定；T22 实装）：
 * - 输入区专家选择器选中后挂 chip（候选源 api/expert.ts listExpertOptions，闸=agent:chat，仅 active 出候选）
 * - 与 SkillChip 的文本派生不同：专家 chip 由 chat store 绑定态驱动（会话级持久，chat_session.expert_id）
 * - 契约无解绑语义（payload null=继承非解绑）：待生效选择（pending）可移除；
 *   已绑定（bound）不可移除仅可切换——removable 由 InputCard 按 store 态计算
 * 渲染接线：经 ./messageRenderers.ts 注册表命名导出（SkillChip 同先例）。
 * 文案全部来自 ./texts-expert.json（独立文件不动 chat/texts.json，串行链避让）。
 */
import texts from './texts-expert.json'
import type { ExpertOption } from '../../types'

defineProps<{
  expert: ExpertOption
  /** true=待生效选择可移除；false=已绑定仅可切换（契约无解绑） */
  removable: boolean
}>()

const emit = defineEmits<{
  remove: []
}>()

const t = texts.chip
</script>

<template>
  <span
    class="inline-flex items-center gap-1 rounded-full border border-[#e5d4f5] bg-[#f7f0fd] px-2.5 py-1 text-[12px] text-[#6b3fd4]"
    :title="`${t.prefix} · ${expert.code}`"
  >
    <svg viewBox="0 0 24 24" class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 4v6c0 5-3.5 8-8 10-4.5-2-8-5-8-10V6l8-4z" /></svg>
    <span class="font-medium">{{ expert.name }}</span>
    <span class="text-[11px] opacity-70">{{ expert.code }}</span>
    <button
      v-if="removable"
      type="button"
      class="ml-0.5 flex h-3.5 w-3.5 items-center justify-center rounded-full transition-colors hover:bg-[#6b3fd4] hover:text-white"
      :title="t.remove_title"
      @click="emit('remove')"
    >
      <svg viewBox="0 0 24 24" class="h-2.5 w-2.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
    </button>
    <svg v-else viewBox="0 0 24 24" class="ml-0.5 h-3 w-3 opacity-60" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" :title="t.bound_title"><rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
  </span>
</template>
