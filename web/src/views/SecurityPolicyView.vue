<script setup lang="ts">
/**
 * 策略页（迭代 5，/sys/security 点亮；PRD 5.3 + 契约 7.4）：
 * - 卡片① 密码策略表单（最小长度/复杂度三开关/历史 N 次预留/有效期天数/锁定阈值与时长，
 *   行内范围校验红字禁保存；保存即生效 toast「策略已生效，仅对新设/修改的密码生效」）
 * - 卡片② 会话数据清理（保留天数随卡片①同表保存；最近执行时间；预览清理 dry-run 三计数结果条；
 *   立即清理 PurgeConfirmDialog 二次确认 + 结果回显；40903 冲突提示；按钮 loading 禁重复）
 * - 权限降级：无 policy:manage 表单只读禁保存；无 session:purge 清理按钮置灰（R5-08，业务期分工预留）
 * - 生效说明：「仅新密码生效，不追溯存量」（PRD D4/US-8）
 */
import { computed, onMounted, ref } from 'vue'
import { getPolicy, purgeSessions, putPolicy } from '../api/admin'
import { ApiError, BIZ } from '../api/http'
import PurgeConfirmDialog from '../components/admin/PurgeConfirmDialog.vue'
import { adminErrorText, adminTexts } from '../components/admin/adminShared'
import { useToast } from '../composables/useToast'
import { useAuthStore } from '../stores/auth'
import { fmtDateTime } from '../utils/format'
import type { PurgeResult, SecurityPolicyIn } from '../types'
import PageHead from '../components/page/PageHead.vue'

const t = adminTexts
const toast = useToast()
const auth = useAuthStore()

/** 表单模型（全字段，PUT 全字段替换契约） */
const form = ref<SecurityPolicyIn>({
  pwd_min_length: 8,
  pwd_require_upper: true,
  pwd_require_lower: true,
  pwd_require_digit: true,
  pwd_history_count: 0,
  pwd_expire_days: 0,
  login_fail_threshold: 5,
  login_lock_seconds: 600,
  session_retention_days: 30,
})
const purgeLastRunAt = ref<string | null>(null)
const loading = ref(true)
const errorCode = ref<number | null>(null)
const saving = ref(false)
const fieldErrors = ref<Record<string, string>>({})

const preview = ref<PurgeResult | null>(null)
const previewing = ref(false)
const confirmOpen = ref(false)
const executing = ref(false)
const lastResult = ref<PurgeResult | null>(null)

const canManage = computed(() => auth.hasPerm('policy:manage'))
const canPurge = computed(() => auth.hasPerm('session:purge'))

/** 行内范围校验（与 CHECK 同域；越界红字禁保存，PRD 5.3） */
function validate(): boolean {
  const errors: Record<string, string> = {}
  const f = form.value
  const intIn = (n: number, min: number, max: number): boolean => Number.isInteger(n) && n >= min && n <= max
  if (!intIn(f.pwd_min_length, 8, 64)) errors.pwd_min_length = t.policy.v_min_length
  if (!intIn(f.pwd_history_count, 0, 24)) errors.pwd_history_count = t.policy.v_history
  if (!intIn(f.pwd_expire_days, 0, 365)) errors.pwd_expire_days = t.policy.v_expire
  if (!intIn(f.login_fail_threshold, 3, 10)) errors.login_fail_threshold = t.policy.v_fail
  if (!intIn(f.login_lock_seconds, 60, 3600)) errors.login_lock_seconds = t.policy.v_lock
  if (!intIn(f.session_retention_days, 7, 365)) errors.session_retention_days = t.policy.v_retention
  fieldErrors.value = errors
  return Object.keys(errors).length === 0
}

const formValid = computed(() => {
  const f = form.value
  const intIn = (n: number, min: number, max: number): boolean => Number.isInteger(n) && n >= min && n <= max
  return (
    intIn(f.pwd_min_length, 8, 64) &&
    intIn(f.pwd_history_count, 0, 24) &&
    intIn(f.pwd_expire_days, 0, 365) &&
    intIn(f.login_fail_threshold, 3, 10) &&
    intIn(f.login_lock_seconds, 60, 3600) &&
    intIn(f.session_retention_days, 7, 365)
  )
})

async function fetchPolicy(): Promise<void> {
  loading.value = true
  errorCode.value = null
  try {
    const p = await getPolicy()
    form.value = {
      pwd_min_length: p.pwd_min_length,
      pwd_require_upper: p.pwd_require_upper,
      pwd_require_lower: p.pwd_require_lower,
      pwd_require_digit: p.pwd_require_digit,
      pwd_history_count: p.pwd_history_count,
      pwd_expire_days: p.pwd_expire_days,
      login_fail_threshold: p.login_fail_threshold,
      login_lock_seconds: p.login_lock_seconds,
      session_retention_days: p.session_retention_days,
    }
    purgeLastRunAt.value = p.purge_last_run_at
  } catch (e) {
    errorCode.value = e instanceof ApiError ? e.code : -1
  } finally {
    loading.value = false
  }
}

async function onSave(): Promise<void> {
  if (saving.value || !canManage.value || !validate()) return
  saving.value = true
  try {
    const p = await putPolicy({ ...form.value })
    purgeLastRunAt.value = p.purge_last_run_at
    toast.show(t.policy.save_success, 'success')
  } catch (e) {
    if (e instanceof ApiError && e.code === BIZ.BAD_REQUEST) {
      // 服务端范围校验行内明细（与前端同域，双保险）
      fieldErrors.value = { form: e.message }
    } else {
      toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
    }
  } finally {
    saving.value = false
  }
}

/** 预览清理（dry-run 三计数结果条；预告数=实际删除数由服务端同目标集函数保证，D5-7） */
async function onPreview(): Promise<void> {
  if (previewing.value || !canPurge.value) return
  previewing.value = true
  try {
    preview.value = await purgeSessions(true)
  } catch (e) {
    toast.show(adminErrorText(e instanceof ApiError ? e.code : -1), 'error')
  } finally {
    previewing.value = false
  }
}

function onAskExecute(): void {
  if (!canPurge.value || executing.value) return
  // 二次确认弹窗展示 dry-run 计数（无预览时先预览一次，保证确认窗有计数）
  if (preview.value === null) {
    void onPreview().then(() => {
      if (preview.value !== null) confirmOpen.value = true
    })
  } else {
    confirmOpen.value = true
  }
}

async function onConfirmExecute(): Promise<void> {
  if (executing.value) return
  executing.value = true
  try {
    lastResult.value = await purgeSessions(false)
    confirmOpen.value = false
    preview.value = null
    purgeLastRunAt.value = lastResult.value.executed_at
    toast.show(
      `${t.purge.result_prefix}${lastResult.value.sessions}${t.purge.result_messages}${lastResult.value.messages}${t.purge.result_artifacts}${lastResult.value.artifacts}`,
      'success',
    )
  } catch (e) {
    const code = e instanceof ApiError ? e.code : -1
    // 40903：清理执行中重复触发（purge:lock 冲突，D5-8）
    toast.show(adminErrorText(code), 'error')
  } finally {
    executing.value = false
  }
}

onMounted(() => {
  void fetchPolicy()
})
</script>

<template>
  <div class="flex flex-1 flex-col overflow-hidden bg-white">
    <PageHead :title="t.policy.title" :desc="t.policy.desc" />

    <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
      <div class="flex w-full flex-col gap-4">
        <div v-if="loading" class="py-16 text-center text-body text-ink-faint">{{ t.common.loading }}</div>

        <div
          v-else-if="errorCode !== null"
          class="flex flex-col items-center rounded-card border border-line bg-sidebar py-16"
        >
          <div class="text-body text-ink-secondary">{{ adminErrorText(errorCode) }}</div>
          <button
            type="button"
            class="mt-4 rounded-control border border-line bg-white px-5 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary"
            @click="fetchPolicy"
          >
            {{ t.common.retry }}
          </button>
        </div>

        <template v-else>
          <!-- 卡片① 密码策略 -->
          <div class="rounded-card border border-line bg-white p-5">
            <div class="mb-4 text-body font-medium text-ink">{{ t.policy.card_pwd }}</div>

            <!-- 最小长度 -->
            <div class="mb-4">
              <label class="mb-1 block text-[13px] text-ink-secondary">
                {{ t.policy.field_min_length }}
                <span class="ml-1 text-[11px] text-ink-faint">{{ t.policy.field_min_length_hint }}</span>
              </label>
              <input
                v-model.number="form.pwd_min_length"
                type="number"
                min="8"
                max="64"
                :disabled="!canManage"
                class="w-32 rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
              />
              <div v-if="fieldErrors.pwd_min_length" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.pwd_min_length }}</div>
            </div>

            <!-- 复杂度三开关 -->
            <div class="mb-4">
              <label class="mb-1 block text-[13px] text-ink-secondary">{{ t.policy.field_complexity }}</label>
              <div class="flex items-center gap-4">
                <label class="flex items-center gap-1.5 text-body text-ink" :class="canManage ? 'cursor-pointer' : 'opacity-60'">
                  <input v-model="form.pwd_require_upper" type="checkbox" class="h-3.5 w-3.5 accent-primary" :disabled="!canManage" />
                  {{ t.policy.require_upper }}
                </label>
                <label class="flex items-center gap-1.5 text-body text-ink" :class="canManage ? 'cursor-pointer' : 'opacity-60'">
                  <input v-model="form.pwd_require_lower" type="checkbox" class="h-3.5 w-3.5 accent-primary" :disabled="!canManage" />
                  {{ t.policy.require_lower }}
                </label>
                <label class="flex items-center gap-1.5 text-body text-ink" :class="canManage ? 'cursor-pointer' : 'opacity-60'">
                  <input v-model="form.pwd_require_digit" type="checkbox" class="h-3.5 w-3.5 accent-primary" :disabled="!canManage" />
                  {{ t.policy.require_digit }}
                </label>
              </div>
            </div>

            <!-- 历史 N 次（预留字段本期不启用，PRD D4） -->
            <div class="mb-4">
              <label class="mb-1 block text-[13px] text-ink-secondary">
                {{ t.policy.field_history }}
                <span class="ml-1 text-[11px] text-ink-faint">{{ t.policy.field_history_hint }}</span>
              </label>
              <input
                v-model.number="form.pwd_history_count"
                type="number"
                min="0"
                max="24"
                disabled
                class="w-32 rounded-control border border-line bg-sidebar px-3 py-2 text-body text-ink-faint outline-none"
              />
              <div v-if="fieldErrors.pwd_history_count" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.pwd_history_count }}</div>
            </div>

            <!-- 有效期天数 -->
            <div class="mb-4">
              <label class="mb-1 block text-[13px] text-ink-secondary">
                {{ t.policy.field_expire }}
                <span class="ml-1 text-[11px] text-ink-faint">{{ t.policy.field_expire_hint }}</span>
              </label>
              <input
                v-model.number="form.pwd_expire_days"
                type="number"
                min="0"
                max="365"
                :disabled="!canManage"
                class="w-32 rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
              />
              <div v-if="fieldErrors.pwd_expire_days" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.pwd_expire_days }}</div>
            </div>

            <!-- 登录失败锁定 -->
            <div class="mb-4">
              <label class="mb-1 block text-[13px] text-ink-secondary">
                {{ t.policy.field_lock }}
                <span class="ml-1 text-[11px] text-ink-faint">{{ t.policy.lock_hint }}</span>
              </label>
              <div class="flex items-center gap-1 text-body text-ink">
                <span>{{ t.policy.lock_prefix }}</span>
                <input
                  v-model.number="form.login_fail_threshold"
                  type="number"
                  min="3"
                  max="10"
                  :disabled="!canManage"
                  class="w-20 rounded-control border border-line px-2 py-1.5 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
                />
                <span>{{ t.policy.lock_mid }}</span>
                <input
                  v-model.number="form.login_lock_seconds"
                  type="number"
                  min="60"
                  max="3600"
                  :disabled="!canManage"
                  class="w-24 rounded-control border border-line px-2 py-1.5 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
                />
                <span>{{ t.policy.lock_suffix }}</span>
              </div>
              <div v-if="fieldErrors.login_fail_threshold" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.login_fail_threshold }}</div>
              <div v-if="fieldErrors.login_lock_seconds" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.login_lock_seconds }}</div>
            </div>

            <!-- 生效说明（PRD D4：仅新密码生效不追溯） -->
            <div class="mb-4 rounded-control border border-line bg-sidebar px-3 py-2 text-[12px] text-ink-secondary">
              {{ t.policy.effect_note }}
            </div>

            <div v-if="fieldErrors.form" class="mb-3 rounded-control border border-[#f5c2c7] bg-[#fef2f2] px-3 py-2 text-[12px] text-[#c0342b]">
              {{ fieldErrors.form }}
            </div>

            <div class="flex items-center gap-3">
              <button
                type="button"
                class="rounded-control bg-primary px-5 py-2 text-[13px] font-medium text-white transition-colors hover:bg-primary-hover disabled:opacity-60"
                :disabled="saving || !canManage || !formValid"
                @click="onSave"
              >
                {{ saving ? t.common.saving : t.common.save }}
              </button>
              <span v-if="!canManage" class="text-[12px] text-ink-faint">{{ t.policy.no_perm_hint }}</span>
            </div>
          </div>

          <!-- 卡片② 会话数据清理 -->
          <div class="rounded-card border border-line bg-white p-5">
            <div class="mb-4 text-body font-medium text-ink">{{ t.purge.card_title }}</div>

            <!-- 保留天数（随卡片①同表保存） -->
            <div class="mb-3">
              <label class="mb-1 block text-[13px] text-ink-secondary">
                {{ t.purge.field_retention }}
                <span class="ml-1 text-[11px] text-ink-faint">{{ t.purge.retention_hint }}</span>
              </label>
              <div class="flex items-center gap-1 text-body text-ink">
                <input
                  v-model.number="form.session_retention_days"
                  type="number"
                  min="7"
                  max="365"
                  :disabled="!canManage"
                  class="w-28 rounded-control border border-line px-3 py-2 text-body text-ink outline-none transition-colors focus:border-primary disabled:bg-sidebar disabled:text-ink-faint"
                />
                <span>{{ t.purge.retention_unit }}</span>
              </div>
              <div v-if="fieldErrors.session_retention_days" class="mt-1 text-[12px] text-[#c0342b]">{{ fieldErrors.session_retention_days }}</div>
            </div>

            <!-- 最近执行（GET /security/policy 的 purge_last_run_at，§7.4 零新接口） -->
            <div class="mb-4 text-[12px] text-ink-faint">
              {{ t.purge.last_run }}
              <span class="text-ink-secondary">{{ purgeLastRunAt ? fmtDateTime(purgeLastRunAt) : t.common.never }}</span>
            </div>

            <!-- 预览 / 执行 -->
            <div class="flex items-center gap-2">
              <button
                type="button"
                class="rounded-control border border-line bg-white px-4 py-2 text-[13px] text-ink-secondary transition-colors hover:border-primary hover:text-primary disabled:opacity-50"
                :disabled="previewing || executing || !canPurge"
                @click="onPreview"
              >
                {{ previewing ? t.purge.preview_loading : t.purge.preview_button }}
              </button>
              <button
                type="button"
                class="rounded-control bg-[#c0342b] px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-[#c0342b] disabled:opacity-60"
                :disabled="executing || !canPurge"
                @click="onAskExecute"
              >
                {{ executing ? t.purge.executing : t.purge.execute_button }}
              </button>
              <span v-if="!canPurge" class="text-[12px] text-ink-faint">{{ t.purge.no_perm_hint }}</span>
            </div>

            <!-- dry-run 结果条 -->
            <div
              v-if="preview !== null"
              class="mt-3 rounded-control border border-line bg-sidebar px-3 py-2.5 text-[13px] text-ink-secondary"
            >
              {{ t.purge.preview_result_prefix }}{{ preview.sessions }}{{ t.purge.preview_result_messages }}{{ preview.messages
              }}{{ t.purge.preview_result_artifacts }}{{ preview.artifacts }}
              <span class="text-ink-faint">{{ t.purge.preview_result_note }}</span>
            </div>
          </div>
        </template>
      </div>
    </div>

    <!-- 清理二次确认（dry-run 计数 + 物理删除不可恢复） -->
    <PurgeConfirmDialog
      v-if="confirmOpen && preview !== null"
      :sessions="preview.sessions"
      :messages="preview.messages"
      :artifacts="preview.artifacts"
      :executing="executing"
      @confirm="onConfirmExecute"
      @cancel="confirmOpen = false"
    />
  </div>
</template>
