<script setup lang="ts">
/**
 * 消息气泡（PRD 5.2）：
 * - 用户右对齐深色气泡（纯文本）；助手左对齐浅色气泡（无头像，极简风），头部显示当前智能体名
 *   （名称来自元数据 catalog.currentAgent，禁硬编码）
 * - 助手消息 Markdown 渲染（markdown-it + DOMPurify，D2-10），代码块工具条带复制钮（事件委托）
 * - 加载中三点跳动（loading）；流式尾部光标块（streaming，第 2 期对话面）；中断标记「已停止生成」灰字（读消息 truncated）
 * - 错误卡片（PRD 5.5 文案按 code 分支）+「重发」钮（原 input 重走）
 * - admin + 开发模式调试悬浮（tokens/耗时/model，R2-15；demo 业务用户不可见）
 * 「已停止生成」「重发」「已复制」等为 UI 框架层常量（A2 扫描白名单豁免项，非目录元数据）。
 */
import { computed, ref } from 'vue'
import { ApiError } from '../../api/http'
import { chatErrorText, useChatStore, type ChatUiMessage } from '../../stores/chat'
import { useAuthStore } from '../../stores/auth'
import { useCatalogStore } from '../../stores/catalog'
import { useToast } from '../../composables/useToast'
import { renderMarkdown } from '../../utils/markdown'
import ArtifactTableCard from './ArtifactTableCard.vue'
import ReportArtifactCard from './ReportArtifactCard.vue'
import MessageSkillAction from './MessageSkillAction.vue'
import { MESSAGE_CARD_RENDERERS } from './messageRenderers'

const props = defineProps<{ message: ChatUiMessage }>()

const chat = useChatStore()
const auth = useAuthStore()
const catalog = useCatalogStore()
const toast = useToast()

const isUser = computed(() => props.message.role === 'user')
/** 迭代 10（§7.12 R10-08）：msg_type 卡片渲染分发——经 messageRenderers 注册位取组件（不直挂 ConfirmCard） */
const cardRenderer = computed(() =>
  !isUser.value && props.message.confirm !== null
    ? (MESSAGE_CARD_RENDERERS[props.message.msgType] ?? null)
    : null,
)
/** 助手名：当前智能体元数据（目录选中 / 会话详情同步，禁硬编码） */
const agentName = computed(() => catalog.currentAgent?.name ?? '')
/**
 * R5-14/D5-13② 空气泡守卫：气泡壳渲染前置条件 = 加载态/有文本/错误卡片。
 * 空文本 assistant 行（停止后零 delta 占位、或后端为锚定 artifact 落库的空文本回放行，D4-6④）
 * 不渲染空壳——只保留下方 artifact 卡片与「已停止生成」标记。
 */
const showShell = computed(
  () =>
    props.message.status === 'loading' ||
    props.message.text.length > 0 ||
    props.message.status === 'error',
)
const html = computed(() => (isUser.value ? '' : renderMarkdown(props.message.text)))
const errorText = computed(() =>
  props.message.errorCode !== null ? chatErrorText(props.message.errorCode) : '',
)

/** R2-15：admin 且开发模式可见调试悬浮；业务用户（demo）任何情况不可见 */
const isAdmin = computed(() => auth.user?.roles.some((r) => r.code === 'r_admin') ?? false)
const showDebug = computed(
  () =>
    import.meta.env.DEV &&
    isAdmin.value &&
    !isUser.value &&
    (props.message.model !== null ||
      props.message.tokensIn !== null ||
      props.message.tokensOut !== null ||
      props.message.latencyMs !== null),
)

/** 代码块复制（事件委托：命中 data-copy-code 钮 → 复制同块 code 文本） */
function onBubbleClick(e: MouseEvent): void {
  const btn = (e.target as HTMLElement).closest('[data-copy-code]')
  if (!btn) return
  const codeEl = btn.closest('.md-codeblock')?.querySelector('code')
  const text = codeEl?.textContent ?? ''
  if (text.length === 0) return
  copyText(text)
}

function copyText(text: string, doneLabel = '代码已复制'): void {
  const done = (): void => toast.show(doneLabel, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => legacyCopy(text, done))
  } else {
    legacyCopy(text, done)
  }
}

/** 剪贴板 API 不可用兜底（非安全上下文） */
function legacyCopy(text: string, done: () => void): void {
  const ta = document.createElement('textarea')
  ta.value = text
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  try {
    document.execCommand('copy')
    done()
  } catch {
    // 复制失败静默（不影响主流程）
  } finally {
    document.body.removeChild(ta)
  }
}

function onResend(): void {
  chat.resend(props.message.localId)
}

/**
 * 回答操作条（第 10 期，设计稿 P04）：完成态助手回答下方常显 复制 / 重新生成 / 导出。
 * 「评价（赞/踩）」按设计稿也在这一排，但落库要 chat_message 加 rating 字段（DDL +
 * 接口 + 审计），本批不做——放个不写库的按钮是假动作。
 */
const canAct = computed(
  () => props.message.status === 'done' && props.message.text.trim().length > 0 && !chat.taskReplay,
)
const actionMeta = computed(() => {
  const ms = props.message.latencyMs
  if (ms === null || ms === undefined) return ''
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`
})
function onCopyAnswer(): void {
  copyText(props.message.text, '已复制')
}
function onRegenerate(): void {
  chat.resend(props.message.localId)
}
function onExportMd(): void {
  const blob = new Blob([props.message.text], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `回答-${props.message.seq ?? props.message.localId}.md`
  a.click()
  URL.revokeObjectURL(url)
}

/** 编辑重发（2026-09-11 rewind 对照）：仅已落库会话 + 完成态 + 可发送语境（回放/下线/生成中隐藏） */
const rewinding = ref(false)
const canRewind = computed(
  () =>
    props.message.status === 'done' &&
    chat.sessionId !== null &&
    !chat.busy &&
    !chat.sessionOffline &&
    !chat.taskReplay,
)
async function onRewind(): Promise<void> {
  if (rewinding.value) return
  rewinding.value = true
  try {
    await chat.rewindTo(props.message.seq)
  } catch (e) {
    toast.show(e instanceof ApiError ? chatErrorText(e.code) : chatErrorText(-1), 'error')
  } finally {
    rewinding.value = false
  }
}
</script>

<template>
  <!-- 用户消息：右对齐深色气泡，纯文本 + 附件 chip 行（2026-09-07 附件功能，元数据回显）；
       悬浮显现「编辑重发」（2026-09-11 rewind 对照：撤回该轮并回填输入框） -->
  <div v-if="isUser" class="group flex justify-end">
    <div class="max-w-[78%]">
      <div
        class="whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-body leading-[1.7] text-white"
      >
        {{ message.text }}
      </div>
      <div
        v-if="message.attachments && message.attachments.length > 0"
        class="mt-1 flex flex-wrap justify-end gap-1.5"
      >
        <span
          v-for="(a, i) in message.attachments"
          :key="`${a.filename}-${i}`"
          class="user-attach-chip"
          :title="a.filename.endsWith('/') ? `${a.filename}（目录引用，未上传内容）` : a.image ? `${a.filename}（图片，视觉输入）` : a.refOnly ? `${a.filename}（文件引用，未上传内容）` : `${a.filename}（${a.chars} 字符）`"
        >
          <svg viewBox="0 0 24 24" class="h-3 w-3 shrink-0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" /></svg>
          <span class="max-w-[200px] truncate">{{ a.filename }}</span>
        </span>
      </div>
      <div v-if="canRewind" class="mt-1 flex justify-end opacity-0 transition-opacity group-hover:opacity-100">
        <button
          type="button"
          class="rounded px-1 py-0.5 text-[11px] text-ink-faint transition-colors hover:text-primary"
          :disabled="rewinding"
          @click="onRewind"
        >
          编辑重发
        </button>
      </div>
    </div>
  </div>

  <!-- 助手消息：左对齐浅色气泡（空文本非加载/错误态不渲染壳，R5-14 守卫） -->
  <div v-else class="flex justify-start">
    <!-- w-full：回复块右缘贴消息列容器最右（2026-09-07 拍板） -->
    <div class="w-full">
      <!-- 头部：当前智能体名（元数据） -->
      <div v-if="agentName && (showShell || message.artifacts.length > 0)" class="mb-1 px-1 text-[12px] text-ink-faint">{{ agentName }}</div>

      <div
        v-if="showShell"
        class="rounded-2xl rounded-bl-md bg-sidebar px-4 py-3 text-body leading-[1.7] text-ink"
        @click="onBubbleClick"
      >
        <!-- 加载中：三点跳动（PRD 5.3） -->
        <div v-if="message.status === 'loading'" class="flex items-center gap-1.5 px-1 py-1.5">
          <span class="loading-dot" />
          <span class="loading-dot loading-dot-2" />
          <span class="loading-dot loading-dot-3" />
        </div>

        <!-- Markdown 渲染（DOMPurify 消毒后 v-html，D2-10）；流式尾部光标块（第 2 期对话面，1s 闪烁） -->
        <template v-else-if="message.text.length > 0">
          <div class="md-body" v-html="html" />
          <span v-if="message.status === 'streaming'" class="stream-caret" aria-hidden="true"></span>
        </template>

        <!-- 错误卡片（PRD 5.5 文案 + 重发钮） -->
        <div
          v-if="message.status === 'error'"
          class="mt-2 flex items-center gap-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2.5"
        >
          <span class="flex-1 text-[13px] text-[#c0342b]">{{ errorText }}</span>
          <button
            type="button"
            class="shrink-0 rounded-control bg-[#c0342b] px-3 py-1 text-[12px] font-medium text-white transition-colors hover:bg-[#c0342b]"
            @click.stop="onResend"
          >
            重发
          </button>
        </div>
      </div>

      <!-- 迭代 10（§7.12 R10-08）：msg_type='confirm' 确认卡片（注册位分发，T20；卡片行无文本气泡壳） -->
      <component
        :is="cardRenderer"
        v-if="cardRenderer && message.confirm"
        :content="message.confirm"
        :message-id="message.id"
      />

      <!-- 迭代 4 D4-8：回合内 artifact 卡（live 摘要+拉取 / 回放内嵌直渲，随助手消息流渲染）；
           2026-09-08 按 kind 分派：'report' → HTML 报告卡（iframe 预览+下载），其余 → 表格卡 -->
      <div v-if="message.artifacts.length > 0" class="mt-2 flex flex-col gap-2">
        <template v-for="a in message.artifacts" :key="a.id">
          <ReportArtifactCard
            v-if="a.kind === 'report'"
            :artifact="a"
            :message-local-id="message.localId"
          />
          <ArtifactTableCard v-else :artifact="a" :message-local-id="message.localId" />
        </template>
      </div>

      <!-- 中断标记（读消息 truncated，刷新后一致，共享约定 11） -->
      <div v-if="message.truncated" class="mt-1 px-1 text-[12px] text-ghost">已停止生成</div>

      <!-- 回答操作条（第 10 期 P04）：常显在回答下方，非 hover 才出 -->
      <div v-if="canAct" class="mt-1.5 flex items-center gap-0.5 px-1">
        <button
          type="button"
          class="msg-action-btn"
          title="复制"
          @click="onCopyAnswer"
        >
          <svg viewBox="0 0 24 24" class="h-[15px] w-[15px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2" /><path d="M5 15V5a2 2 0 0 1 2-2h10" /></svg>
        </button>
        <button
          type="button"
          class="msg-action-btn"
          title="重新生成"
          :disabled="chat.busy"
          @click="onRegenerate"
        >
          <svg viewBox="0 0 24 24" class="h-[15px] w-[15px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7" /><path d="M3 4v5h5" /></svg>
        </button>
        <button
          type="button"
          class="msg-action-btn"
          title="导出 Markdown"
          @click="onExportMd"
        >
          <svg viewBox="0 0 24 24" class="h-[15px] w-[15px]" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12" /><path d="M7 10l5 5 5-5" /><path d="M4 21h16" /></svg>
        </button>
        <span v-if="actionMeta" class="ml-1.5 truncate text-[11px] text-ghost">{{ actionMeta }}</span>
      </div>

      <!-- 迭代 10 R10-18：消息操作区「保存为技能」（T19 自承载件，仅本行挂载；渲染行为零改动） -->
      <MessageSkillAction :message="message" />

      <!-- admin 开发模式调试悬浮（R2-15；demo 不可见） -->
      <div v-if="showDebug" class="mt-1 px-1 text-[10px] leading-4 text-ghost">
        <div>
          <span>{{ message.model ?? '—' }}</span>
          <span class="mx-1">·</span>
          <span>in {{ message.tokensIn ?? '—' }} / out {{ message.tokensOut ?? '—' }} tokens</span>
          <span class="mx-1">·</span>
          <span>{{ message.latencyMs ?? '—' }} ms</span>
        </div>
        <!-- C-2 usage 帧：每轮真实用量明细（流内 usage 事件累积，仅直播回合有） -->
        <div v-for="ru in message.roundUsage ?? []" :key="ru.round">
          <span>轮 {{ ru.round }}：in {{ ru.tokensIn }} / out {{ ru.tokensOut }}{{ ru.estimated ? '（估算）' : '' }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 回答操作条钮（第 10 期 P04）：无边框小图标钮，hover 才出灰底 */
.msg-action-btn {
  @apply rounded-lg p-1.5 text-ink-faint transition-colors hover:bg-primary-light hover:text-ink disabled:cursor-not-allowed disabled:opacity-40;
}

/* 用户气泡附件 chip（2026-09-07：元数据回显，浅灰胶囊右对齐） */
.user-attach-chip {
  @apply inline-flex items-center gap-1 rounded-full border border-line bg-white px-2 py-0.5 text-[11px] leading-4 text-ink-secondary;
}

/* 加载中三点跳动（PRD 5.3） */
.loading-dot {
  @apply h-1.5 w-1.5 rounded-full bg-ghost;
  animation: dotBounce 1.2s ease-in-out infinite;
}
.loading-dot-2 {
  animation-delay: 0.15s;
}
.loading-dot-3 {
  animation-delay: 0.3s;
}
@keyframes dotBounce {
  0%,
  60%,
  100% {
    transform: translateY(0);
    opacity: 0.5;
  }
  30% {
    transform: translateY(-4px);
    opacity: 1;
  }
}

/* 流式光标块（第 2 期对话面：ChatGPT 式 1s 方块闪烁，随末字尾随） */
.stream-caret {
  display: inline-block;
  width: 7px;
  height: 1.05em;
  margin-left: 3px;
  vertical-align: -2px;
  background: currentColor;
  animation: caretBlink 1s steps(2, start) infinite;
}
@keyframes caretBlink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .stream-caret {
    animation: none;
  }
}

/* Markdown 渲染样式（v-html 内容需 :deep；Apple 浅色体系一致） */
.md-body {
  @apply break-words;
}
.md-body :deep(p) {
  @apply my-2;
}
.md-body :deep(p:first-child) {
  @apply mt-0;
}
.md-body :deep(p:last-child) {
  @apply mb-0;
}
.md-body :deep(h1),
.md-body :deep(h2),
.md-body :deep(h3),
.md-body :deep(h4) {
  @apply mb-1.5 mt-3 font-semibold text-ink;
}
.md-body :deep(h1) {
  @apply text-[17px];
}
.md-body :deep(h2) {
  @apply text-[16px];
}
.md-body :deep(h3) {
  @apply text-[15px];
}
.md-body :deep(ul) {
  @apply my-2 list-disc pl-5;
}
.md-body :deep(ol) {
  @apply my-2 list-decimal pl-5;
}
.md-body :deep(li) {
  @apply my-0.5;
}
.md-body :deep(strong) {
  @apply font-semibold;
}
.md-body :deep(a) {
  @apply text-primary underline;
}
.md-body :deep(blockquote) {
  @apply my-2 border-l-[3px] border-line pl-3 text-ink-secondary;
}
.md-body :deep(hr) {
  @apply my-3 border-line;
}
.md-body :deep(code) {
  @apply rounded bg-primary-soft px-1 py-0.5 text-[12.5px];
  font-family: 'SF Mono', Menlo, Consolas, monospace;
}
.md-body :deep(table) {
  @apply my-2 w-full border-collapse text-[13px];
}
.md-body :deep(th),
.md-body :deep(td) {
  @apply border border-line px-2.5 py-1.5 text-left;
}
.md-body :deep(th) {
  @apply bg-primary-soft font-semibold;
}
/* 代码块（工具条 + 复制钮） */
.md-body :deep(.md-codeblock) {
  @apply my-2 overflow-hidden rounded-control border border-line bg-white;
}
.md-body :deep(.md-codebar) {
  @apply flex items-center justify-between border-b border-line bg-primary-soft px-3 py-1;
}
.md-body :deep(.md-code-lang) {
  @apply text-[11px] text-ink-faint;
}
.md-body :deep(.md-code-copy) {
  @apply rounded px-1.5 py-0.5 text-[11px] text-ink-secondary transition-colors hover:bg-white hover:text-primary;
}
.md-body :deep(.md-pre) {
  @apply overflow-x-auto p-3 text-[12.5px] leading-[1.6];
}
.md-body :deep(.md-pre code) {
  @apply bg-transparent p-0;
}
</style>
