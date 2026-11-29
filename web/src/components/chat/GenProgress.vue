<script setup lang="ts">
/**
 * 生成进度条（2026-09-12）：对话流中的产出物生成进度 + 时间进度。
 * - 数据源=轮流态（chat-stream 事件驱动）：turnStartedAt 计时起点 / turnToolRunning·Count
 *   工具计数 / turnReportPhase 产出物阶段（save_report 启动或 report 工件到达）/ roundNo 轮间隙
 * - 阶段标签优先级：产出物生成 > 采集数据（在途工具）> 分析查询结果（roundNo≥2 静默轮）> 思考中
 * - 进度宽度：LLM 生成无真实百分比——事件驱动（每完成一工具 +7%，上限 60%）+ 产出物阶段
 *   按已用时渐近爬升（62→94%），宽度为节奏指示非完成度承诺；done 即随 busy 假消失
 * - 已用时：1s 节拍器仅生成中运行（busy 假→真启动 / 真→假停止）
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useChatStore } from '../../stores/chat'

const chat = useChatStore()
const now = ref(Date.now())
let timer: number | null = null

watch(
  () => chat.busy,
  (busy) => {
    if (busy) {
      now.value = Date.now()
      if (timer === null) {
        timer = window.setInterval(() => {
          now.value = Date.now()
        }, 1000)
      }
    } else if (timer !== null) {
      window.clearInterval(timer)
      timer = null
    }
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  if (timer !== null) window.clearInterval(timer)
})

const elapsedSec = computed(() => {
  if (chat.turnStartedAt === null) return 0
  return Math.max(0, Math.floor((now.value - chat.turnStartedAt) / 1000))
})

/** mm:ss（≥1h 升 h:mm:ss） */
const elapsedText = computed(() => {
  const s = elapsedSec.value
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const pad = (n: number): string => String(n).padStart(2, '0')
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`
})

const phaseLabel = computed(() => {
  if (chat.turnReportPhase) return '正在生成产出物…'
  if (chat.turnToolRunning > 0) return '正在采集数据…'
  if (chat.roundNo >= 2) return '正在分析查询结果…'
  return '正在思考…'
})

const phaseHint = computed(() => {
  if (!chat.turnReportPhase && chat.turnToolCount > 0) return `已完成 ${chat.turnToolCount} 项查询`
  return ''
})

const pct = computed(() => {
  if (chat.turnReportPhase) {
    return Math.min(94, 62 + 32 * (1 - Math.exp(-elapsedSec.value / 120)))
  }
  return Math.min(60, 6 + chat.turnToolCount * 7)
})
</script>

<template>
  <!-- 生成中状态行（第 2 期对话面改版）：由「独立气泡块 + 转圈」改为正文流内的一行流光态
       （火花图标 + 流光阶段文案 + 已用时）+ 2px 节奏线，与设计稿 P03 一致 -->
  <div v-if="chat.busy && chat.turnStartedAt !== null" class="w-full">
    <div class="flex items-center gap-2 px-1 py-1">
      <svg viewBox="0 0 24 24" class="h-3.5 w-3.5 shrink-0 text-primary" fill="currentColor">
        <path d="M12 3.2l1.9 4.9 4.9 1.9-4.9 1.9L12 16.8l-1.9-4.9-4.9-1.9 4.9-1.9z" />
        <path d="M18.6 15.4l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z" />
      </svg>
      <span class="phase-shimmer text-[13px] font-medium">{{ phaseLabel }}</span>
      <span v-if="phaseHint !== ''" class="text-[12px] text-ink-faint">{{ phaseHint }}</span>
      <span class="min-w-4 flex-1"></span>
      <span class="shrink-0 font-mono text-[12px] tabular-nums text-ink-faint">
        已用时 {{ elapsedText }}
      </span>
    </div>
    <div class="mx-1 h-[2px] overflow-hidden rounded-full bg-primary-soft">
      <div
        class="h-full rounded-full bg-primary transition-[width] duration-700 ease-out"
        :style="{ width: `${pct}%` }"
      ></div>
    </div>
  </div>
</template>

<style scoped>
/* 思考中文本流光（设计稿 §组件规范：1.6s 线性扫过）；不支持 background-clip:text 时退回实色 */
.phase-shimmer {
  color: rgb(var(--c-ink-secondary));
}
@supports ((-webkit-background-clip: text) or (background-clip: text)) {
  .phase-shimmer {
    background-image: linear-gradient(
      90deg,
      rgb(var(--c-ink-faint)) 0%,
      rgb(var(--c-ink)) 45%,
      rgb(var(--c-ink-faint)) 90%
    );
    background-size: 220% 100%;
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
    animation: shimmerText 1.6s linear infinite;
  }
}
@keyframes shimmerText {
  0% {
    background-position: 130% 0;
  }
  100% {
    background-position: -130% 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .phase-shimmer {
    animation: none;
  }
}
</style>
