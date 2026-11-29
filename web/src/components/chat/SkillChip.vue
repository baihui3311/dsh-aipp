<script setup lang="ts">
/**
 * 技能 chip（迭代 10，D10-21 @唤起；T17 空壳先行 D10-25⑧，T19 填充）：
 * - 输入区 @候选浮层选中后挂技能 chip（候选源 api/skill.ts listSkillCandidates，闸=agent:chat）
 * - 未授权技能不出候选（skill:{code}:use 且 enabled 且 approved，mock 权限矩阵 A2 验收点）
 * - chip 与文本一致性（D10-21②）：chip 由文本中已识别 @code 派生（InputCard 对候选集校验），
 *   移除 chip = 删文本 token，发送时后端解析同一文本，天然不发散
 * 渲染接线：经 ./messageRenderers.ts 注册表命名导出（输入区组件归 T19 独占接线）。
 * 文案全部来自 ./texts-skill.json（独立文件不动 chat/texts.json，串行链避让）。
 */
import texts from './texts-skill.json'
import type { SkillCandidate } from '../../types'

defineProps<{ skill: SkillCandidate }>()

const emit = defineEmits<{
  remove: []
}>()

const t = texts.chip
</script>

<template>
  <span
    class="inline-flex items-center gap-1 rounded-full border border-primary/40 bg-primary-light px-2.5 py-1 text-[12px] text-primary"
    :title="skill.description ?? skill.code"
  >
    <svg viewBox="0 0 24 24" class="h-3 w-3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l3 7h7l-5.5 4 2 7L12 16l-6.5 4 2-7L2 9h7z" /></svg>
    <span class="font-medium">{{ skill.name }}</span>
    <!-- 实测 43 个候选里 42 个 name 与 code 同名，同名时不再重复写一遍 @code -->
    <span v-if="skill.name !== skill.code" class="text-[11px] opacity-70">{{ t.prefix }}{{ skill.code }}</span>
    <button
      type="button"
      class="ml-0.5 flex h-3.5 w-3.5 items-center justify-center rounded-full transition-colors hover:bg-primary hover:text-white"
      :title="t.remove_title"
      @click="emit('remove')"
    >
      <svg viewBox="0 0 24 24" class="h-2.5 w-2.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
    </button>
  </span>
</template>
