<script setup lang="ts">
/**
 * 新建配置键抽屉（迭代 10 T21，契约 §7.6 POST /configs）。
 * - 分组编码/配置键/值类型/配置值/描述；重键 40901 与 40001 服务端校验按 code 内联红字
 * - json 类型本地 JSON.parse 预校验；保存成功 toast + 通知父级刷新
 * 版式同 KbBaseFormDrawer（遮罩 + 右侧 aside）。
 */
import { reactive, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createConfig } from '../../api/sysconfig'
import { useToast } from '../../composables/useToast'
import type { ConfigValueType } from '../../types'
import ConfigValueField from './ConfigValueField.vue'
import { sysconfigTexts, sysconfigToastText } from './sysconfigShared'

const emit = defineEmits<{
  close: []
  saved: []
}>()

const toast = useToast()
const t = sysconfigTexts

const VALUE_TYPES: ConfigValueType[] = ['string', 'int', 'bool', 'json']

interface FormState {
  group_code: string
  cfg_key: string
  value_type: ConfigValueType
  cfg_value: string
  description: string
}

const form = reactive<FormState>({
  group_code: '',
  cfg_key: '',
  value_type: 'string',
  cfg_value: '',
  description: '',
})
const fieldError = ref('')
const saving = ref(false)

/** 前端预校验（首条错误文案或 null）；json 本地解析失败直接拦截 */
function validate(): string | null {
  if (form.group_code.trim() === '') return t.drawer.v_group_required
  if (form.cfg_key.trim() === '') return t.drawer.v_key_required
  if (form.cfg_value.trim() === '') return t.drawer.v_value_required
  if (form.value_type === 'json') {
    try {
      JSON.parse(form.cfg_value)
    } catch {
      return t.view.json_invalid
    }
  }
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
    await createConfig({
      group_code: form.group_code.trim(),
      cfg_key: form.cfg_key.trim(),
      cfg_value: form.cfg_value,
      value_type: form.value_type,
      ...(form.description.trim() !== '' ? { description: form.description.trim() } : {}),
    })
    toast.show(t.drawer.create_success, 'success')
    emit('saved')
    emit('close')
  } catch (e) {
    // 40901 重键 / 40001 服务端校验：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? sysconfigTexts.errors['40901'] : e.message
    } else {
      toast.show(sysconfigToastText(e), 'error')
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
  <!-- 遮罩 + 右侧抽屉（同 KbBaseFormDrawer 版式） -->
  <div class="fixed inset-0 z-40 bg-black/30" @click="onClose"></div>
  <aside class="drawer">
    <!-- 头部 -->
    <div class="flex items-center justify-between border-b border-line px-5 py-4">
      <div class="text-title text-ink">{{ t.drawer.title }}</div>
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
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_group }}</span>
          <input
            v-model="form.group_code"
            type="text"
            maxlength="50"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.group_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_key }}</span>
          <input
            v-model="form.cfg_key"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.key_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_type }}</span>
          <select
            v-model="form.value_type"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary"
          >
            <option v-for="vt in VALUE_TYPES" :key="vt" :value="vt">{{ vt }}</option>
          </select>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_value }}</span>
          <ConfigValueField v-model="form.cfg_value" :value-type="form.value_type" />
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_description }}</span>
          <textarea
            v-model="form.description"
            rows="3"
            maxlength="200"
            :placeholder="t.drawer.description_placeholder"
            class="resize-none rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          ></textarea>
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
