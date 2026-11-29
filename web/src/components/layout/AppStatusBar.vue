<script setup lang="ts">
/**
 * 底部状态栏（2026-09-06 千问办公客户端形态参考）。
 * 左：后端 /health 连接状态（绿点=正常/红点=异常，30s 轮询）；
 * 右：版权署名（2026-09-17 应要求由版本号改为 Copyright © 2026 佰汇技术）。
 * origin 同源直取，BS/CS 通用。探测逻辑走 useHealthStatus 共享单例。
 */
import { useHealthStatus } from '../../composables/useHealthStatus'
import { useLocaleStore } from '../../stores/locale'

const localeStore = useLocaleStore()

const { online } = useHealthStatus()
const origin = window.location.origin
</script>

<template>
  <footer
    class="flex h-7 shrink-0 items-center justify-between border-t border-line bg-white px-3 text-[11px] text-ink-faint"
  >
    <div class="flex items-center gap-1.5">
      <span
        class="h-1.5 w-1.5 rounded-full"
        :class="online.value ? 'bg-[#34c759]' : 'bg-[#ff3b30]'"
      />
      <span>{{ online.value ? localeStore.t('main', 'status_connected', '服务已连接') : localeStore.t('main', 'status_disconnected', '服务连接异常') }}</span>
      <span class="text-ghost">·</span>
      <span>{{ origin }}</span>
    </div>
    <div class="flex items-center gap-1.5">
      <span>Copyright © 2026 佰汇技术</span>
    </div>
  </footer>
</template>
