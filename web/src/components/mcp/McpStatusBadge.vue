<script setup lang="ts">
/**
 * MCP 服务状态徽标（迭代 10 T21，PRD §7.5）：unconfigured 灰 / connected 绿 / error 红。
 */
import { computed } from 'vue'
import type { McpServerStatus } from '../../types'
import { mcpTexts } from './mcpShared'

const props = defineProps<{
  status: McpServerStatus
}>()

const t = mcpTexts

const label = computed(() => {
  if (props.status === 'connected') return t.list.status_connected
  if (props.status === 'error') return t.list.status_error
  return t.list.status_unconfigured
})

const cls = computed(() => {
  if (props.status === 'connected') return 'bg-[#ecfdf3] text-[#12805c]'
  if (props.status === 'error') return 'bg-[#fef2f2] text-[#c0342b]'
  return 'bg-muted text-ink-faint'
})
</script>

<template>
  <span class="rounded-full px-2 py-0.5 text-[11px] font-medium" :class="cls">{{ label }}</span>
</template>
