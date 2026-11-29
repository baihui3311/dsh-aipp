<script setup lang="ts">
/**
 * API 密钥签发抽屉（迭代 10 T22，契约 §7.8；版式同 McpFormDrawer）。
 * - scope=权限点多选（数据源=当前用户持有权限点，契约「⊆创建人实时权限」前端镜像预约束）
 * - 过期时间留空=永不过期；签发成功后明文一次性展示归父页（本抽屉只抛 issued 事件）
 * - 40901 重名 / 40001 服务端校验（scope 越权）按 code 内联红字；其余错误码 toast
 */
import { reactive, ref } from 'vue'
import { ApiError, BIZ } from '../../api/http'
import { createApiKey } from '../../api/apikey'
import { useToast } from '../../composables/useToast'
import { useAuthStore } from '../../stores/auth'
import type { ApiKeyCreatedOut } from '../../types'
import { apikeyTexts, apikeyToastText } from './apikeyShared'

const emit = defineEmits<{
  close: []
  issued: [payload: ApiKeyCreatedOut]
}>()

const toast = useToast()
const auth = useAuthStore()
const t = apikeyTexts

interface FormState {
  name: string
  expireLocal: string
  scope: string[]
}

const form = reactive<FormState>({ name: '', expireLocal: '', scope: [] })
const fieldError = ref('')
const saving = ref(false)

/** scope 候选=当前用户持有权限点（菜单点 menu:* 无 API 语义，剔除） */
const scopeOptions = [...auth.permissions].filter((c) => !c.startsWith('menu:')).sort()

function toggleScope(code: string): void {
  const idx = form.scope.indexOf(code)
  if (idx >= 0) {
    form.scope.splice(idx, 1)
  } else {
    form.scope.push(code)
  }
}

async function submit(): Promise<void> {
  if (form.name.trim() === '') {
    fieldError.value = t.drawer.v_name_required
    return
  }
  saving.value = true
  fieldError.value = ''
  try {
    const out = await createApiKey({
      name: form.name.trim(),
      scope: [...form.scope],
      expire_at: form.expireLocal === '' ? null : new Date(form.expireLocal).toISOString(),
    })
    toast.show(t.drawer.create_success, 'success')
    emit('issued', out)
    emit('close')
  } catch (e) {
    // 40901 重名 / 40001 服务端校验（scope 越权等）：内联红字（按 code 分支）；其余错误码 toast
    if (e instanceof ApiError && (e.code === BIZ.CONFLICT_UNIQUE || e.code === BIZ.BAD_REQUEST)) {
      fieldError.value = e.code === BIZ.CONFLICT_UNIQUE ? apikeyTexts.errors['40901'] : e.message
    } else {
      toast.show(apikeyToastText(e), 'error')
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
      <div class="text-title text-ink">{{ t.drawer.title_create }}</div>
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
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_name }}</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.name_hint }}</span>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_expire }}</span>
          <input
            v-model="form.expireLocal"
            type="datetime-local"
            class="rounded-control border border-line px-3 py-2 text-body text-ink outline-none focus:border-primary focus:ring-2 focus:ring-primary/20"
          />
          <span class="text-[11px] text-ink-faint">{{ t.drawer.expire_hint }}</span>
        </label>

        <div class="flex flex-col gap-1">
          <span class="text-[12px] font-medium text-ink-secondary">{{ t.drawer.field_scope }}</span>
          <div class="max-h-56 overflow-y-auto rounded-control border border-line px-3 py-2">
            <label
              v-for="code in scopeOptions"
              :key="code"
              class="flex cursor-pointer items-center gap-2 py-1 text-[13px] text-ink"
            >
              <input
                type="checkbox"
                class="h-3.5 w-3.5 accent-primary"
                :checked="form.scope.includes(code)"
                @change="toggleScope(code)"
              />
              <span class="font-mono text-[12px]">{{ code }}</span>
            </label>
          </div>
          <span class="text-[11px] text-ink-faint">{{ t.drawer.scope_hint }}</span>
          <span v-if="form.scope.length === 0" class="text-[11px] text-[#b25e09]">
            {{ t.drawer.scope_empty_warning }}
          </span>
        </div>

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
