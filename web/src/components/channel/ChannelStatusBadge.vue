<script setup lang="ts">
/**
 * 模型通道状态徽标（迭代 10 T23，PRD §7.5b）：active 绿 / disabled 灰 / error 红。
 */
import { computed } from 'vue'
import type { ModelChannelStatus } from '../../types'
import { channelTexts } from './channelShared'

const props = defineProps<{
  status: ModelChannelStatus
}>()

const t = channelTexts

const label = computed(() => {
  if (props.status === 'active') return t.list.status_active
  if (props.status === 'error') return t.list.status_error
  return t.list.status_disabled
})

const cls = computed(() => {
  if (props.status === 'active') return 'bg-[#ecfdf3] text-[#12805c]'
  if (props.status === 'error') return 'bg-[#fef2f2] text-[#c0342b]'
  return 'bg-muted text-ink-faint'
})
</script>

<template>
  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="cls">{{ label }}</span>
</template>
