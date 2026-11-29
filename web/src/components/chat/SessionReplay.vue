<script setup lang="ts">
/**
 * 会话只读回放件（2026-10-16 流水页目录改版）：历史会话详情与运行记录详情共用。
 *
 * 为什么不另写一套气泡：MessageList / MessageBubble / ToolActivity 内部读 useChatStore()，
 * 不是纯 props 组件（气泡还要 auth/catalog 取头像与智能体名）。抽成无 store 的展示件要动
 * 整个对话链路的回归面，所以这里复用 store 的既有回放管线 openTaskSession()。
 *
 * 护栏（设计稿 §9.1 R2）：openSession 头一行就是 discardActive()，会丢弃正在生成的会话。
 * 因此 phase 非 idle（正在流式/在途工具）时**不加载**，只显提示与重试；用户点了重试也
 * 只在回到 idle 后才真正加载。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { ApiError } from '../../api/http'
import { chatErrorText, useChatStore } from '../../stores/chat'
import type { ChatSessionDetail } from '../../types'
import MessageList from './MessageList.vue'

const props = defineProps<{
  sessionId: number
  /** 横幅文案（历史会话＝只读回放；任务运行＝执行留痕） */
  banner?: string
  /** 调用方已取到的会话详情：透传给回放管线，省掉第二次 GET /sessions/{id} */
  preload?: ChatSessionDetail | null
}>()

const chat = useChatStore()
const loading = ref(false)
const failedText = ref('')
/** 当前另有会话正在生成 → 不劫持（护栏态） */
const busy = ref(false)

const ready = computed(() => !loading.value && failedText.value === '' && !busy.value && chat.sessionId === props.sessionId)

async function load(): Promise<void> {
  if (loading.value) return
  failedText.value = ''
  if (chat.phase !== 'idle') {
    busy.value = true
    return
  }
  busy.value = false
  loading.value = true
  try {
    await chat.openTaskSession(props.sessionId, props.preload ?? undefined)
  } catch (e) {
    failedText.value = e instanceof ApiError ? chatErrorText(e.code) : '回放加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

onMounted(() => void load())
watch(() => props.sessionId, () => void load())
</script>

<template>
  <div class="flex min-h-0 flex-1 flex-col">
    <div
      v-if="busy"
      class="cat-state cat-state--err"
    >
      <div>当前对话正在生成中，为避免打断它，这里先不加载历史消息</div>
      <button type="button" class="cat-btn" @click="load">已生成完，重试加载</button>
    </div>
    <div v-else-if="loading" class="cat-state">回放加载中…</div>
    <div v-else-if="failedText" class="cat-state cat-state--err">
      <div>{{ failedText }}</div>
      <button type="button" class="cat-btn" @click="load">重试</button>
    </div>
    <template v-else>
      <div
        class="shrink-0 rounded-control border border-line bg-sidebar px-3 py-2 text-[12px] text-ink-secondary"
      >
        {{ banner ?? '只读回放 · 输入区已隐藏' }}
      </div>
      <div v-if="!ready && chat.sessionId !== props.sessionId" class="cat-state">
        该会话不在当前上下文，请重试
      </div>
      <MessageList v-else />
    </template>
  </div>
</template>
