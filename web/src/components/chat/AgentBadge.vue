<script setup lang="ts">
/**
 * 当前智能体徽标行（脉冲圆点动效；名称来自目录/会话元数据，禁硬编码）。
 * 「历史」时钟入口已去除（2026-09-21 拍板）；历史会话仍可经左栏最近任务与 /dev/history 页回溯。
 */
import { computed } from 'vue'
import { useCatalogStore } from '../../stores/catalog'

const catalog = useCatalogStore()
const agentName = computed(() => catalog.currentAgent?.name ?? '')
</script>

<template>
  <div class="relative mx-auto mb-5 flex w-full max-w-[680px] items-center justify-center">
    <!-- 当前智能体徽标（选中/会话续聊后展示） -->
    <div
      v-if="catalog.currentAgent"
      class="flex items-center gap-2 rounded-full border border-line bg-primary-light px-4 py-1.5 text-[13px] font-medium text-ink"
    >
      <span class="h-2 w-2 animate-pulse-dot rounded-full bg-primary" />
      <span>{{ agentName }}</span>
    </div>
  </div>
</template>
