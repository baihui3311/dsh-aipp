<script setup lang="ts">
/**
 * 会话清理二次确认弹窗（迭代 5，PRD 5.3 卡片②/D5-8）：
 * 展示 dry-run 计数 + 「物理删除不可恢复」警示；执行中按钮 loading 禁重复点击。
 */
import { adminTexts } from './adminShared'

defineProps<{
  sessions: number
  messages: number
  artifacts: number
  executing: boolean
}>()
const emit = defineEmits<{ confirm: []; cancel: [] }>()

const t = adminTexts
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-6" @click.self="emit('cancel')">
    <div class="w-full max-w-[440px] rounded-card bg-white p-5 shadow-pop">
      <div class="text-body font-medium text-ink">{{ t.purge.confirm_title }}</div>
      <div class="mt-3 rounded-control border border-line bg-sidebar px-3 py-2.5 text-[13px] text-ink-secondary">
        {{ t.purge.confirm_counts_prefix }}{{ sessions }}{{ t.purge.confirm_counts_messages }}{{ messages
        }}{{ t.purge.confirm_counts_artifacts }}{{ artifacts }}
      </div>
      <div class="mt-2 text-[12px] text-[#c0342b]">{{ t.purge.confirm_warning }}</div>
      <div class="mt-4 flex justify-end gap-2">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
          :disabled="executing"
          @click="emit('cancel')"
        >
          {{ t.common.cancel }}
        </button>
        <button
          type="button"
          class="rounded-control bg-[#c0342b] px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-[#c0342b] disabled:opacity-60"
          :disabled="executing"
          @click="emit('confirm')"
        >
          {{ executing ? t.purge.executing : t.purge.confirm_yes }}
        </button>
      </div>
    </div>
  </div>
</template>
