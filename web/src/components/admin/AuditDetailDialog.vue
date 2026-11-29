<script setup lang="ts">
/**
 * 审计 detail_json 格式化弹层（迭代 5，PRD 5.2/D3）：
 * 等宽字体 + 2 空格缩进 + 可复制；detail_json 非合法 JSON 时原样展示（接口返全量原文不截断）。
 */
import { computed } from 'vue'
import { useToast } from '../../composables/useToast'
import { adminTexts } from './adminShared'

const props = defineProps<{ detailJson: string }>()
const emit = defineEmits<{ close: [] }>()

const t = adminTexts
const toast = useToast()

/** 格式化原文（缩进 2；解析失败原样返回） */
const pretty = computed(() => {
  try {
    return JSON.stringify(JSON.parse(props.detailJson), null, 2)
  } catch {
    return props.detailJson
  }
})

function onCopy(): void {
  const done = (): void => toast.show(t.common.copied, 'success')
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(pretty.value).then(done).catch(() => legacyCopy(done))
  } else {
    legacyCopy(done)
  }
}

/** 剪贴板 API 不可用兜底（非安全上下文） */
function legacyCopy(done: () => void): void {
  const ta = document.createElement('textarea')
  ta.value = pretty.value
  ta.style.position = 'fixed'
  ta.style.opacity = '0'
  document.body.appendChild(ta)
  ta.select()
  try {
    document.execCommand('copy')
    done()
  } catch {
    // 复制失败静默
  } finally {
    document.body.removeChild(ta)
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-6" @click.self="emit('close')">
    <div class="flex max-h-[80vh] w-full max-w-[640px] flex-col rounded-card bg-white shadow-pop">
      <div class="flex items-center justify-between border-b border-line px-5 py-3">
        <div class="text-body font-medium text-ink">{{ t.audit.detail_title }}</div>
        <div class="flex items-center gap-2">
          <button
            type="button"
            class="rounded-control border border-line bg-white px-3 py-1 text-[12px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="onCopy"
          >
            {{ t.common.copy }}
          </button>
          <button
            type="button"
            class="rounded-control px-2 py-1 text-[12px] text-ink-secondary transition-colors hover:bg-sidebar"
            @click="emit('close')"
          >
            {{ t.common.close }}
          </button>
        </div>
      </div>
      <pre
        class="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-all px-5 py-4 font-mono text-[12.5px] leading-[1.7] text-ink"
      >{{ pretty }}</pre>
    </div>
  </div>
</template>
