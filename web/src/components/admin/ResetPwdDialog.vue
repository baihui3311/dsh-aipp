<script setup lang="ts">
/**
 * 管理员重置密码对话框（迭代 5，PRD §5 用户页）：
 * 策略提示文案实时拉取（describePwdPolicy 动态拼装）；40001 行内展示服务端 message
 * （文案含当前策略描述，契约 7.1/D5-2 特许）；重置成功提示会话失效与强制改密语义。
 */
import { ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { resetUserPassword } from '../../api/user'
import { useToast } from '../../composables/useToast'
import type { AdminUserOut } from '../../types'
import { adminErrorText, adminTexts } from './adminShared'

const props = defineProps<{
  user: AdminUserOut
  /** 密码策略描述句（由 describePwdPolicy 动态拼装） */
  policyText: string
}>()
const emit = defineEmits<{ close: []; done: [] }>()

const t = adminTexts
const toast = useToast()

const newPassword = ref('')
const inlineError = ref('')
const saving = ref(false)

async function onConfirm(): Promise<void> {
  if (saving.value) return
  if (newPassword.value === '') {
    inlineError.value = t.users.v_password_required
    return
  }
  saving.value = true
  inlineError.value = ''
  try {
    await resetUserPassword(props.user.id, newPassword.value)
    toast.show(t.users.reset_success, 'success')
    emit('done')
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      // 弱密码违反当前策略：行内展示服务端动态文案（含策略描述，D5-2）
      inlineError.value = e.message
    } else {
      toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-6" @click.self="emit('close')">
    <div class="w-full max-w-[420px] rounded-card bg-white p-5 shadow-pop">
      <div class="text-body font-medium text-ink">{{ t.users.pwd_dialog_title }}</div>
      <div class="mt-1 text-[13px] text-ink-secondary">
        {{ t.users.pwd_dialog_target_prefix }}{{ user.name }}（{{ user.username }}）{{ t.users.pwd_dialog_target_suffix }}
      </div>

      <div class="mt-4">
        <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.users.field_new_password }}</label>
        <input
          v-model="newPassword"
          type="password"
          autocomplete="new-password"
          class="w-full rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary"
        />
        <div class="mt-1 text-[11px] text-ink-faint">{{ t.users.pwd_policy_prefix }}{{ policyText }}</div>
        <div v-if="inlineError" class="mt-1 text-[12px] text-[#c0342b]">{{ inlineError }}</div>
      </div>

      <div class="mt-2 text-[12px] text-ink-faint">{{ t.users.pwd_effect_note }}</div>

      <div class="mt-4 flex justify-end gap-2">
        <button
          type="button"
          class="rounded-control border border-line bg-white px-4 py-1.5 text-[13px] text-ink-secondary transition-colors hover:bg-sidebar"
          @click="emit('close')"
        >
          {{ t.common.cancel }}
        </button>
        <button
          type="button"
          class="rounded-control bg-primary px-4 py-1.5 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
          :disabled="saving"
          @click="onConfirm"
        >
          {{ saving ? t.common.saving : t.common.confirm }}
        </button>
      </div>
    </div>
  </div>
</template>
