<script setup lang="ts">
/**
 * 消息操作区「保存为技能」（迭代 10，US-7/R10-18 P1；契约 §7.4 POST /skills/draft-from-message，闸=skill:manage）。
 * 自承载组件：入口行 + 草稿对话框一体（UI 与逻辑全在本件，MessageBubble 仅一行挂载，串行链避让）。
 * 入口可见条件：assistant 文本消息且已落库（id 非空）且终态（done/stopped）——本地临时行/加载态不出入口。
 * 权限口径：入口不设前端隐藏（闸在服务端 + mock 权限矩阵）；40301 按 code 分支 toast 文案。
 * 草稿口径（拍板：草稿不落库，技能资产唯一入口=上传三道闸）：对话框展示 draft_skill_md，
 * 提供 复制 / 下载 .md，引导另存打包 zip 后走「技能管理」页上传流。
 * 文案全部来自 ./texts-skill.json（独立文件不动 chat/texts.json，串行链避让）。
 */
import { computed, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { draftSkillFromMessage } from '../../api/skill'
import { useToast } from '../../composables/useToast'
import texts from './texts-skill.json'
import type { ChatUiMessage } from '../../stores/chat'

const props = defineProps<{ message: ChatUiMessage }>()

const toast = useToast()
const t = texts.draft

/** 入口可见：assistant + 已落库 + 终态 + 有文本（R10-18 仅 assistant 消息可沉淀，服务端同口径） */
const visible = computed(
  () =>
    props.message.role === 'assistant' &&
    props.message.id !== null &&
    (props.message.status === 'done' || props.message.status === 'stopped') &&
    props.message.text.length > 0,
)

const dialogOpen = ref(false)
const name = ref('')
const description = ref('')
const submitting = ref(false)
const fieldError = ref('')
/** 生成成功的草稿正文（非空即展示草稿区） */
const draft = ref('')

function openDialog(): void {
  name.value = ''
  description.value = ''
  fieldError.value = ''
  draft.value = ''
  dialogOpen.value = true
}

function closeDialog(): void {
  dialogOpen.value = false
}

function toastByCode(e: unknown): void {
  if (e instanceof ApiError) {
    if (e.code === BIZ.FORBIDDEN) {
      toast.show(t.err_40301, 'error')
      return
    }
    if (e.code === BIZ.NOT_FOUND) {
      toast.show(t.err_40401, 'error')
      return
    }
  }
  toast.show(t.err_fallback, 'error')
}

async function submit(): Promise<void> {
  if (submitting.value || props.message.id === null) return
  submitting.value = true
  fieldError.value = ''
  try {
    const res = await draftSkillFromMessage({
      message_id: props.message.id,
      ...(name.value.trim() !== '' ? { name: name.value.trim() } : {}),
      ...(description.value.trim() !== '' ? { description: description.value.trim() } : {}),
    })
    draft.value = res.draft_skill_md
  } catch (e) {
    // 40001 name 非法：内联服务端场景明细（按 code 分支）；40301/40401/其余 toast
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      fieldError.value = e.message
    } else {
      toastByCode(e)
    }
  } finally {
    submitting.value = false
  }
}

function copyDraft(): void {
  const done = (): void => toast.show(t.copied, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(draft.value).then(done).catch(() => toast.show(t.err_fallback, 'error'))
  } else {
    const ta = document.createElement('textarea')
    ta.value = draft.value
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    try {
      document.execCommand('copy')
      done()
    } catch {
      toast.show(t.err_fallback, 'error')
    } finally {
      document.body.removeChild(ta)
    }
  }
}

/** 下载 .md（Blob + 临时 a；文件名 SKILL-{message_id}.md，另存打包走上传流） */
function downloadDraft(): void {
  const blob = new Blob([draft.value], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = `${t.download_name_prefix}${props.message.id ?? ''}.md`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}
</script>

<template>
  <!-- 消息操作区入口行（仅可见条件渲染，布局与「已停止生成」标记同层级） -->
  <div v-if="visible" class="mt-1 px-1">
    <button
      type="button"
      class="rounded-control px-1.5 py-0.5 text-[12px] text-ink-faint transition-colors hover:bg-sidebar hover:text-primary"
      @click="openDialog"
    >
      {{ t.entry }}
    </button>
  </div>

  <!-- 草稿对话框（遮罩 + 居中卡片） -->
  <template v-if="dialogOpen">
    <div class="fixed inset-0 z-40 bg-black/20" @click="closeDialog"></div>
    <div
      class="fixed left-1/2 top-1/2 z-50 flex w-[560px] max-w-[92vw] -translate-x-1/2 -translate-y-1/2 flex-col rounded-card border border-line bg-white shadow-pop"
    >
      <div class="flex items-center gap-2 border-b border-line px-5 py-3.5">
        <span class="text-title text-ink">{{ t.dialog_title }}</span>
        <span class="flex-1"></span>
        <button
          type="button"
          class="rounded-control px-2 py-1 text-[12px] text-ink-secondary hover:bg-sidebar hover:text-primary"
          @click="closeDialog"
        >
          ✕
        </button>
      </div>

      <div class="flex max-h-[70vh] flex-col gap-3 overflow-y-auto px-5 py-4">
        <!-- 参数区（草稿生成前） -->
        <template v-if="draft === ''">
          <label class="flex flex-col gap-1 text-[12px] text-ink-secondary">
            {{ t.field_name }}
            <input
              v-model="name"
              type="text"
              :placeholder="t.name_placeholder"
              class="rounded-control border border-line px-3 py-2 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
          <label class="flex flex-col gap-1 text-[12px] text-ink-secondary">
            {{ t.field_description }}
            <input
              v-model="description"
              type="text"
              :placeholder="t.description_placeholder"
              class="rounded-control border border-line px-3 py-2 text-[13px] text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
            />
          </label>
          <div v-if="fieldError !== ''" class="text-[12px] text-[#c0342b]">{{ fieldError }}</div>
        </template>

        <!-- 草稿区（生成成功：展示 + 复制/下载 + 上传流引导） -->
        <template v-else>
          <div class="text-[12px] font-medium text-ink-secondary">{{ t.draft_title }}</div>
          <textarea
            :value="draft"
            readonly
            class="h-56 w-full resize-none rounded-control border border-line bg-sidebar px-3 py-2 font-mono text-[12px] leading-relaxed text-ink outline-none"
          ></textarea>
          <div class="rounded-control border border-line bg-primary-light px-3 py-2 text-[12px] text-ink-secondary">
            {{ t.draft_hint }}
          </div>
        </template>
      </div>

      <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
        <template v-if="draft === ''">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="closeDialog"
          >
            {{ t.cancel }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
            :disabled="submitting"
            @click="submit"
          >
            {{ submitting ? t.submitting : t.submit }}
          </button>
        </template>
        <template v-else>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="copyDraft"
          >
            {{ t.copy }}
          </button>
          <button
            type="button"
            class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="downloadDraft"
          >
            {{ t.download }}
          </button>
          <button
            type="button"
            class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover"
            @click="closeDialog"
          >
            {{ t.done }}
          </button>
        </template>
      </div>
    </div>
  </template>
</template>
