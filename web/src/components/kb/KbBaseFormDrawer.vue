<script setup lang="ts">
/**
 * 知识库新建/编辑抽屉（迭代 7，PRD §7.1；契约 §7.2）。
 * - 名称 1..100（同租户唯一，重名 40901 按 code 内联红字）；描述 ≤500
 * - embedding_model 服务端固定 bge-m3 只读预留（契约 §7.2）
 * - 40001 内联明细（服务端校验口径）；其余错误码 toast
 * 文案全部来自 texts.json（UI 框架层常量，JSON 豁免硬编码扫描同 mock 数据口径）。
 */
import { reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createKbBase, updateKbBase } from '../../api/kb'
import { useToast } from '../../composables/useToast'
import { kbTexts, kbToastText } from './kbShared'
import type { KbBase } from '../../types'

const props = defineProps<{
  /** 编辑态回填（null=新建） */
  base: KbBase | null
}>()

const emit = defineEmits<{
  close: []
  saved: [KbBase]
}>()

const toast = useToast()
const t = kbTexts

interface FormState {
  name: string
  description: string
}

const form = reactive<FormState>({ name: '', description: '' })
const fieldError = ref('')
const saving = ref(false)
const isEdit = ref(false)

// 抽屉打开时初始化表单（编辑态回填名称与描述）
watch(
  () => props.base,
  (base) => {
    isEdit.value = base !== null
    form.name = base?.name ?? ''
    form.description = base?.description ?? ''
    fieldError.value = ''
  },
  { immediate: true },
)

/** 保存前前端校验（PRD §7.1：名称唯一 1..100、描述 ≤500），返回首条错误文案或 null */
function validate(): string | null {
  const name = form.name.trim()
  if (name.length === 0) return t.drawer.v_name_required
  if (name.length > 100) return t.drawer.v_name_max
  if (form.description.length > 500) return t.drawer.v_description_max
  return null
}

async function submit(): Promise<void> {
  const err = validate()
  if (err !== null) {
    fieldError.value = err
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    const payload = {
      name: form.name.trim(),
      description: form.description.trim(),
    }
    let saved: KbBase
    if (isEdit.value && props.base) {
      saved = await updateKbBase(props.base.id, payload)
      toast.show(t.drawer.update_success, 'success')
    } else {
      saved = await createKbBase(payload)
      toast.show(t.drawer.create_success, 'success')
    }
    emit('saved', saved)
    emit('close')
  } catch (e) {
    // 40901 重名 / 40001 服务端校验：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? kbTexts.errors['40901'] : e.message
    } else {
      toast.show(kbToastText(e), 'error')
    }
  } finally {
    saving.value = false
  }
}

function onClose(): void {
  if (saving.value) return
  emit('close')
}
</script>

<template>
  <!-- 遮罩 + 右侧抽屉（同 DatasourceFormDrawer 版式） -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">{{ isEdit ? t.drawer.title_edit : t.drawer.title_create }}</div>
      <button
        type="button"
        class="flex h-8 w-8 items-center justify-center rounded-full text-ink-faint transition-colors hover:bg-sidebar hover:text-ink"
        @click="onClose"
      >
        <svg viewBox="0 0 24 24" class="h-4 w-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12" /></svg>
      </button>
    </div>

    <!-- 表单体 -->
    <div class="min-h-0 flex-1 overflow-y-auto px-5 py-4">
      <div class="flex flex-col gap-4">
        <!-- 名称（唯一，40901 按 code 内联） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.name_hint }}</span>
        </label>

        <!-- 描述（≤500） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_description }}</span>
          <textarea
            v-model="form.description"
            rows="4"
            maxlength="500"
            :placeholder="t.drawer.description_placeholder"
            class="resize-none rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
        </label>

        <!-- 嵌入模型（服务端固定 bge-m3，只读预留，契约 §7.2） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_embedding_model }}</span>
          <input
            type="text"
            value="bge-m3"
            disabled
            class="rounded-control border border-line bg-sidebar px-3 py-2 font-mono text-body text-ink-faint outline-none"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.embedding_model_hint }}</span>
        </label>

        <!-- 内联错误（首条；40901/40001 按 code 分支） -->
        <div v-if="fieldError" class="text-[12px] text-[#c0342b]">{{ fieldError }}</div>
      </div>
    </div>

    <!-- 底部操作 -->
    <div class="flex items-center justify-end gap-2 border-t border-line px-5 py-3">
      <button
        type="button"
        class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
        :disabled="saving"
        @click="onClose"
      >
        {{ t.common.cancel }}
      </button>
      <button
        type="button"
        class="rounded-control bg-primary px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
        :disabled="saving"
        @click="submit"
      >
        {{ saving ? t.common.saving : t.common.save }}
      </button>
    </div>
  </aside>
</template>
