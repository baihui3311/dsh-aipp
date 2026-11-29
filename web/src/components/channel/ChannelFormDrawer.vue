<script setup lang="ts">
/**
 * 模型通道新建/编辑抽屉（迭代 10 T23，PRD §7.5b，契约 §7.11；版式同 McpFormDrawer）。
 * - 编辑态 code 只读（保存后不可改）；provider 下拉 + base_url（仅 http/https）+ 模型名
 * - 密钥密文零回显：新建必填 / 编辑留空=不修改（缺省=保持，后端 DPAPI 重加密）
 * - 40901 重码 / 40001 服务端校验按 code 内联红字；其余错误码 toast
 */
import { reactive, ref, watch } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createModelChannel, updateModelChannel } from '../../api/channel'
import { useToast } from '../../composables/useToast'
import type { ModelChannelItem } from '../../types'
import { channelTexts, channelToastText } from './channelShared'

const props = defineProps<{
  /** 编辑态回填（null=新建） */
  channel: ModelChannelItem | null
}>()

const emit = defineEmits<{
  close: []
  saved: []
}>()

const toast = useToast()
const t = channelTexts

const CODE_PATTERN = /^[a-z0-9][a-z0-9-]{1,49}$/

interface FormState {
  code: string
  name: string
  provider: string
  base_url: string
  model_name: string
  api_key: string
  /** R-codex-fix B-2：空串=平台口径（null）；填写=毫秒整数（1000-600000） */
  stream_idle_timeout_ms: string
  /** R-codex-fix B-2：空串=平台口径（null=默认重试 1 次）；填写=0-4 整数 */
  request_max_retries: string
}

const form = reactive<FormState>({
  code: '', name: '', provider: 'deepseek', base_url: '', model_name: '', api_key: '',
  stream_idle_timeout_ms: '', request_max_retries: '',
})
const fieldError = ref('')
const saving = ref(false)
const isEdit = ref(false)

// 抽屉打开时初始化表单（编辑态密钥恒为空显——不填不改，密文零回显）
watch(
  () => props.channel,
  (channel) => {
    isEdit.value = channel !== null
    form.code = channel?.code ?? ''
    form.name = channel?.name ?? ''
    form.provider = channel?.provider ?? 'deepseek'
    form.base_url = channel?.base_url ?? ''
    form.model_name = channel?.model_name ?? ''
    form.api_key = ''
    form.stream_idle_timeout_ms = channel?.stream_idle_timeout_ms != null ? String(channel.stream_idle_timeout_ms) : ''
    form.request_max_retries = channel?.request_max_retries != null ? String(channel.request_max_retries) : ''
    fieldError.value = ''
  },
  { immediate: true },
)

/** 前端预校验（首条错误文案或 null） */
function validate(): string | null {
  if (!isEdit.value) {
    if (form.code.trim() === '') return t.drawer.v_code_required
    if (!CODE_PATTERN.test(form.code.trim())) return t.drawer.v_code_pattern
  }
  if (form.name.trim() === '') return t.drawer.v_name_required
  if (form.provider.trim() === '') return t.drawer.v_provider_required
  if (form.base_url.trim() === '') return t.drawer.v_base_url_required
  if (!/^https?:\/\//.test(form.base_url.trim())) return t.drawer.v_base_url_scheme
  if (form.model_name.trim() === '') return t.drawer.v_model_required
  if (!isEdit.value && form.api_key.trim() === '') return t.drawer.v_key_required
  const timeout = form.stream_idle_timeout_ms.trim()
  if (timeout !== '' && (!/^\d+$/.test(timeout) || Number(timeout) < 1000 || Number(timeout) > 600000)) {
    return t.drawer.v_stream_timeout_range
  }
  const retries = form.request_max_retries.trim()
  if (retries !== '' && (!/^\d+$/.test(retries) || Number(retries) > 4)) {
    return t.drawer.v_retries_range
  }
  return null
}

/** 调优参数载荷：空串→null（编辑态须显式携带以支持重置），填写→整数 */
function tuningPayload() {
  const timeout = form.stream_idle_timeout_ms.trim()
  const retries = form.request_max_retries.trim()
  return {
    stream_idle_timeout_ms: timeout === '' ? null : Number(timeout),
    request_max_retries: retries === '' ? null : Number(retries),
  }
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
    if (isEdit.value && props.channel) {
      await updateModelChannel(props.channel.id, {
        name: form.name.trim(),
        base_url: form.base_url.trim(),
        model_name: form.model_name.trim(),
        // 密钥：留空=缺省不变；填写=重置（code/provider 契约未开放编辑）
        ...(form.api_key.trim() !== '' ? { api_key: form.api_key.trim() } : {}),
        // 调优参数（B-2）：显式携带——空=重置平台口径，填=设定
        ...tuningPayload(),
      })
      toast.show(t.drawer.update_success, 'success')
    } else {
      await createModelChannel({
        code: form.code.trim(),
        name: form.name.trim(),
        provider: form.provider.trim(),
        base_url: form.base_url.trim(),
        model_name: form.model_name.trim(),
        api_key: form.api_key.trim(),
        ...tuningPayload(),
      })
      toast.show(t.drawer.create_success, 'success')
    }
    emit('saved')
    emit('close')
  } catch (e) {
    // 40901 重码 / 40001 服务端校验：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? channelTexts.errors['40901'] : e.message
    } else {
      toast.show(channelToastText(e), 'error')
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
  <!-- 遮罩 + 右侧抽屉（同 McpFormDrawer 版式） -->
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
        <!-- 编码（编辑态只读） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_code }}</span>
          <input
            v-model="form.code"
            type="text"
            maxlength="50"
            :disabled="isEdit"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.code_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- Provider 下拉（PRD §7.5b） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_provider }}</span>
          <select
            v-model="form.provider"
            :disabled="isEdit"
            class="rounded-control border border-line bg-white px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20 disabled:bg-sidebar disabled:text-ink-faint"
          >
            <option v-for="p in t.providers" :key="p.value" :value="p.value">{{ p.label }}</option>
          </select>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_base_url }}</span>
          <input
            v-model="form.base_url"
            type="text"
            maxlength="300"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.base_url_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_model }}</span>
          <input
            v-model="form.model_name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.model_hint }}</span>
        </label>

        <!-- 密钥（密文零回显；新建必填 / 编辑留空=不修改） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">
            {{ t.drawer.field_key }}
            <span v-if="isEdit" class="ml-1 text-[11px] text-ink-faint">
              {{ props.channel?.has_key ? t.drawer.key_configured : t.drawer.key_not_configured }}
            </span>
          </span>
          <input
            v-model="form.api_key"
            type="password"
            maxlength="512"
            autocomplete="new-password"
            :placeholder="isEdit ? t.drawer.key_placeholder_edit : t.drawer.key_placeholder_create"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
        </label>

        <!-- 调优参数（R-codex-fix B-2；留空=平台口径） -->
        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_stream_timeout }}</span>
          <input
            v-model="form.stream_idle_timeout_ms"
            type="text"
            inputmode="numeric"
            placeholder="平台默认"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.stream_timeout_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_retries }}</span>
          <input
            v-model="form.request_max_retries"
            type="text"
            inputmode="numeric"
            placeholder="默认重试 1 次"
            class="rounded-control border border-line px-3 py-2 font-mono text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.retries_hint }}</span>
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
